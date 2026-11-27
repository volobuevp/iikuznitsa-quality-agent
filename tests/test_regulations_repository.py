from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.document.docx_reader import parse_document
from backend.document.models import DocumentInfo
from backend.retrieval.regulations_repository import RegulationsRepository
from backend.retrieval.schema import SCHEMA_VERSION
from tests import docx_factory as f


def _document(tmp_path: Path, name: str, body: str, document_id: str):
    path = f.make_docx(tmp_path, f"{name}.docx", body)
    return parse_document(DocumentInfo(document_id, name, "ТД", "проект", path))


def _fts_ids(repo: RegulationsRepository, query: str) -> list[str]:
    connection = repo.connect()
    try:
        rows = connection.execute(
            "SELECT c.id FROM chunks_fts f JOIN chunks c ON c.rowid = f.rowid"
            " WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts)",
            (query,),
        ).fetchall()
        return [row["id"] for row in rows]
    finally:
        connection.close()


def test_rebuild_reports_counts_and_indexes_text(tmp_path: Path) -> None:
    db = tmp_path / "regulations.db"
    docs = [
        _document(tmp_path, "a", f.p("1. Сроки") + f.p("1.1. Расчёт готовится 5 дней"), "a"),
        _document(tmp_path, "b", f.p("1. Премия") + f.p("1.1. Премия не предусмотрена"), "b"),
    ]

    stats = RegulationsRepository.rebuild(db, docs)

    assert stats.documents == 2
    assert stats.chunks == 4
    assert stats.chunks_by_document == {"a": 2, "b": 2}
    repo = RegulationsRepository(db)
    assert repo.schema_version() == SCHEMA_VERSION
    assert _fts_ids(repo, '"расчет"') == ["a:1.1"]


def test_triggers_keep_fts_in_sync(tmp_path: Path) -> None:
    db = tmp_path / "regulations.db"
    docs = [_document(tmp_path, "a", f.p("1. Глава") + f.p("1.1. Старый текст"), "a")]
    RegulationsRepository.rebuild(db, docs)
    repo = RegulationsRepository(db)

    write = sqlite3.connect(db)
    try:
        write.execute(
            "UPDATE chunks SET text = 'Новый текст про лицензию',"
            " text_norm = 'новый текст про лицензию',"
            " section_title = 'Пункт', section_title_norm = 'пункт'"
            " WHERE id = 'a:1.1'"
        )
        write.commit()
        write.execute("DELETE FROM chunks WHERE id = 'a:1'")
        write.commit()
    finally:
        write.close()

    assert _fts_ids(repo, '"старый"') == []
    assert _fts_ids(repo, '"лицензию"') == ["a:1.1"]
    assert _fts_ids(repo, '"глава"') == []


def test_rebuild_is_atomic_and_replaces_previous_index(tmp_path: Path) -> None:
    db = tmp_path / "regulations.db"
    db.write_bytes(b"not a database")
    docs = [_document(tmp_path, "a", f.p("1. Глава") + f.p("1.1. Текст"), "a")]

    RegulationsRepository.rebuild(db, docs)

    assert RegulationsRepository(db).stats().chunks == 2
    assert list(tmp_path.glob("*.tmp-*")) == []


def test_duplicate_document_id_keeps_previous_index(tmp_path: Path) -> None:
    db = tmp_path / "regulations.db"
    good = _document(tmp_path, "good", f.p("1. Глава") + f.p("1.1. Текст"), "same")
    other = _document(tmp_path, "other", f.p("1. Другое"), "same")
    RegulationsRepository.rebuild(db, [good])
    before = db.read_bytes()

    with pytest.raises(ValueError, match="same"):
        RegulationsRepository.rebuild(db, [good, other])

    assert db.read_bytes() == before
    assert list(tmp_path.glob("*.tmp-*")) == []
