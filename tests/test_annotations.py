"""Etapa 1.2 tests: name metadata, long-section splitting, conflict tags."""

from __future__ import annotations

import sqlite3

from backend.document.annotations import (
    CONFLICT_GROUPS,
    parse_document_annotated,
    resolve_document_profile,
    SECTION_CHAR_LIMIT,
)
from backend.document.docx_reader import read_document
from backend.document.models import DocumentInfo
from backend.retrieval.regulations_repository import RegulationsRepository
from tests.docx_factory import make_docx, p


def _info(path, *, directorate="", stage=""):
    return DocumentInfo(
        document_id="doc",
        title=path.stem,
        directorate=directorate,
        stage=stage,
        path=path,
    )


def test_resolve_document_profile_real_names():
    assert resolve_document_profile("Организация проектной деятельности Тех дирекции.docx") == ("TD", "project")
    assert resolve_document_profile("Пресейловая деятельность Дирекции ИБ.docx") == ("IB", "presale")
    assert resolve_document_profile("Проектная деятельность ДБРЦТ.docx") == ("DBRCT", "project")
    assert resolve_document_profile("Проектная деятельность Дирекции ИБ.docx") == ("IB", "project")


def test_resolve_document_profile_unknown_name_is_empty():
    assert resolve_document_profile("Какой-то заметки синопсис.docx") == ("", "")
    assert resolve_document_profile("Пресейл без упоминаний.docx") == ("", "")


def test_short_section_stays_single_chunk(tmp_path):
    path = make_docx(tmp_path, "дбрцт проект.docx", p("1. Раздел") + p("Условие короткого пункта."))
    parsed = parse_document_annotated(_info(path, directorate="DBRCT", stage="project"))
    assert [chunk.id for chunk in parsed.chunks] == ["doc:1"]


def test_long_section_splits_on_paragraph_boundary(tmp_path):
    filler = "".join(
        p(f"Строка условия в длинном разделе, позиция {index:02d}, " + "содержание пункта " * 6)
        for index in range(24)
    )
    path = make_docx(tmp_path, "проектная деятельность дбрцт.docx", p("1. Длинный раздел") + filler)
    parsed = parse_document_annotated(_info(path, directorate="DBRCT", stage="project"))

    ids = [chunk.id for chunk in parsed.chunks]
    assert len(ids) >= 2  # a >1200-char section must split
    assert ids[0] == "doc:1"  # first part keeps the base id
    assert ids[1:] == [f"doc:1#p{index}" for index in range(2, len(ids) + 1)]
    assert all(len(chunk.text) and chunk.text for chunk in parsed.chunks)
    assert all(
        len(chunk.text) <= SECTION_CHAR_LIMIT + 200  # one-block overshoot is allowed
        for chunk in parsed.chunks
    )
    # No content lost: every source line survives across the parts.
    rejoined = "\n".join(chunk.text for chunk in parsed.chunks)
    raw = read_document(path)
    assert rejoined == "\n".join(block.text for block in raw.blocks)
    # Provenance stays inside the section's page range.
    assert all(chunk.page_start >= 1 for chunk in parsed.chunks)
    assert all(chunk.page_end >= chunk.page_start for chunk in parsed.chunks)
    # Ordinals stay ordered.
    assert [chunk.ordinal for chunk in parsed.chunks] == list(range(len(ids)))


def test_split_page_range_tracks_break(tmp_path):
    body = p("1. Раздел") + (
        p("Строка " + "наполнение " * 60)
    )
    path = make_docx(tmp_path, "просто документ.docx", body)
    parsed = parse_document_annotated(_info(path))
    assert parsed.chunks[0].page_start == 1


def test_conflict_groups_tagged_for_dbrct(tmp_path):
    body = "".join(p(f"{n}. Раздел {n}") for n in ("8.4", "8.5", "10.1", "10.2.1")) + p("Обычный текст.")
    path = make_docx(tmp_path, "проектная деятельность дбрцт.docx", body)
    parsed = parse_document_annotated(_info(path, directorate="DBRCT", stage="project"))

    by_section = {chunk.section: chunk.conflict_group for chunk in parsed.chunks}
    expected_groups = {group.group_id for group in CONFLICT_GROUPS}
    assert by_section["8.4"] in expected_groups
    assert by_section["8.5"] == by_section["8.4"]  # one shared group, not each own
    assert by_section["10.1"] in expected_groups
    assert by_section["10.2.1"] == by_section["10.1"]
    assert by_section["8.4"] != by_section["10.1"]  # separate topics


def test_conflict_group_not_applied_to_other_directorates(tmp_path):
    path = make_docx(tmp_path, "проектная деятельность дбрцт.docx", p("8.4. Раздел") + p("Обычный текст."))
    parsed = parse_document_annotated(_info(path, directorate="TD", stage="project"))
    assert all(chunk.conflict_group is None for chunk in parsed.chunks)


def test_chunks_with_conflict_group_survive_repository_roundtrip(tmp_path):
    path = make_docx(tmp_path, "проектная деятельность дбрцт.docx", p("8.4. Раздел") + p("Обычный текст."))
    parsed = parse_document_annotated(_info(path, directorate="DBRCT", stage="project"))
    db = tmp_path / "regulations.db"
    RegulationsRepository.rebuild(db, [parsed])

    with sqlite3.connect(db) as connection:
        rows = connection.execute(
            "SELECT section, conflict_group FROM chunks ORDER BY ordinal"
        ).fetchall()
    assert rows == [("8.4", parsed.chunks[0].conflict_group)]
    assert rows[0][1] is not None
