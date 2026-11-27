"""Retrieval service: the seam the drafter (etapa 2.5) consumes.

``search()`` returns immutable ``SearchHit`` objects in deterministic order.
Empty, malformed or symbol-only questions yield an empty tuple instead of an
error, so the caller can decide between clarifying and escalation.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from backend.retrieval.regulations_repository import RegulationsRepository
from backend.retrieval.search import SearchFilters, run_search


@dataclass(frozen=True)
class SearchHit:
    chunk_id: str
    document_id: str
    document_title: str
    directorate: str
    stage: str
    section: str
    section_title: str
    text: str
    page_start: int
    page_end: int
    conflict_group: str | None
    rank: float
    score: float  # -rank, so higher is better
    match_mode: str


class RetrievalService:
    def __init__(self, db_path: str | Path) -> None:
        self.repository = RegulationsRepository(db_path)

    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        filters: SearchFilters | None = None,
    ) -> tuple[SearchHit, ...]:
        if not query or not query.strip():
            return ()
        connection: sqlite3.Connection = self.repository.connect()
        try:
            ranked = run_search(connection, query, limit=limit, filters=filters)
        finally:
            connection.close()
        return tuple(_to_hit(item) for item in ranked)


def _to_hit(item) -> SearchHit:
    row = item.row
    return SearchHit(
        chunk_id=row["id"],
        document_id=row["document_id"],
        document_title=row["document_title"],
        directorate=row["directorate"],
        stage=row["stage"],
        section=row["section"],
        section_title=row["section_title"],
        text=row["text"],
        page_start=row["page_start"],
        page_end=row["page_end"],
        conflict_group=row["conflict_group"],
        rank=item.rank,
        score=-item.rank,
        match_mode=item.match_mode,
    )


__all__ = ["RetrievalService", "SearchHit"]
