"""Read/write access to ``regulations.db``.

``RegulationsRepository.rebuild()`` writes a fresh database next to the target
and swaps it in with ``os.replace`` so a crash leaves the previous index
intact. Readers open the file read-only.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence

from backend.document.models import ParsedDocument
from backend.retrieval.schema import DDL, SCHEMA_VERSION
from backend.retrieval.text_normalization import normalize_text


@dataclass(frozen=True)
class IndexStats:
    path: Path
    documents: int
    chunks: int
    chunks_by_document: dict[str, int]


class RegulationsRepository:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    # ------------------------------------------------------------------ build
    @classmethod
    def rebuild(
        cls,
        db_path: str | Path,
        parsed: Sequence[ParsedDocument],
        *,
        corpus: str = "real",
    ) -> IndexStats:
        target = Path(db_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f"{target.name}.tmp-{os.getpid()}")
        if temp.exists():
            temp.unlink()

        try:
            connection = sqlite3.connect(temp)
            try:
                if corpus not in ("real", "synthetic"):
                    raise ValueError(f"Неизвестный тип корпуса: {corpus}")
                _write_index(connection, parsed, corpus)
            finally:
                connection.close()
            os.replace(temp, target)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        return cls(target).stats()

    # ------------------------------------------------------------------- read
    def connect(self) -> sqlite3.Connection:
        if not self.db_path.exists():
            raise FileNotFoundError(
                f"Индекс регламентов не найден: {self.db_path}. "
                "Соберите его: python -m scripts.build_index "
                "--source <папка_с_docx> --db .runtime/regulations.db"
            )
        connection = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def stats(self) -> IndexStats:
        connection = self.connect()
        try:
            documents = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
            chunks = connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            rows = connection.execute(
                "SELECT document_id, chunk_count FROM documents ORDER BY document_id"
            ).fetchall()
        finally:
            connection.close()
        return IndexStats(
            path=self.db_path,
            documents=documents,
            chunks=chunks,
            chunks_by_document={row["document_id"]: row["chunk_count"] for row in rows},
        )

    def corpus_mode(self) -> str:
        """'real', 'synthetic' или 'unknown' (старый индекс без метки)."""
        connection = self.connect()
        try:
            row = connection.execute(
                "SELECT value FROM index_meta WHERE key = 'corpus'"
            ).fetchone()
        except sqlite3.OperationalError:
            return "unknown"
        finally:
            connection.close()
        return str(row["value"]) if row else "unknown"

    def schema_version(self) -> int:
        connection = self.connect()
        try:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])
        finally:
            connection.close()


def _write_index(
    connection: sqlite3.Connection, parsed: Iterable[ParsedDocument], corpus: str
) -> None:
    connection.executescript(DDL)
    imported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection.execute(
        "INSERT INTO index_meta (key, value) VALUES ('corpus', ?)", (corpus,)
    )

    seen: set[str] = set()
    for document in parsed:
        info = document.info
        if info.document_id in seen:
            raise ValueError(f"Повторяющийся document_id: {info.document_id}")
        seen.add(info.document_id)

        connection.execute(
            "INSERT INTO documents (document_id, title, directorate, stage, source_path,"
            " source_sha256, chunk_count, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                info.document_id,
                info.title,
                info.directorate,
                info.stage,
                str(info.path),
                document.source_sha256,
                len(document.chunks),
                imported_at,
            ),
        )
        connection.executemany(
            "INSERT INTO chunks (id, document_id, section, section_title, section_title_norm,"
            " text, text_norm, page_start, page_end, ordinal, source_sha256, conflict_group)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    chunk.id,
                    chunk.document_id,
                    chunk.section,
                    chunk.section_title,
                    normalize_text(chunk.section_title),
                    chunk.text,
                    normalize_text(chunk.text),
                    chunk.page_start,
                    chunk.page_end,
                    chunk.ordinal,
                    chunk.source_sha256,
                    chunk.conflict_group,
                )
                for chunk in document.chunks
            ],
        )
    connection.commit()


__all__ = ["IndexStats", "RegulationsRepository", "SCHEMA_VERSION"]
