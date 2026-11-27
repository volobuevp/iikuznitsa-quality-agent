"""BM25 search over ``chunks_fts``: exact AND pass, OR fallback, filters.

Ranking is delegated to SQLite FTS5 (``bm25()``, lower is better); ties are
broken by document and ordinal so the same query always yields the same
order, which the demo and tests rely on.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from backend.retrieval.text_normalization import build_match_query, tokenize

MAX_LIMIT = 50

_SELECT = """
SELECT
    c.id, c.document_id, c.section, c.section_title, c.text,
    c.page_start, c.page_end, c.ordinal, c.conflict_group,
    d.title AS document_title, d.directorate, d.stage,
    bm25(chunks_fts) AS rank
FROM chunks_fts
JOIN chunks c ON c.rowid = chunks_fts.rowid
JOIN documents d ON d.document_id = c.document_id
"""

_ORDER = "ORDER BY rank ASC, c.document_id ASC, c.ordinal ASC, c.id ASC"


@dataclass(frozen=True)
class SearchFilters:
    directorate: str | None = None
    stage: str | None = None
    document_id: str | None = None


@dataclass(frozen=True)
class RankedRow:
    row: sqlite3.Row
    rank: float
    match_mode: str  # "and" | "or"


def run_search(
    connection: sqlite3.Connection,
    query: str,
    *,
    limit: int = 8,
    filters: SearchFilters | None = None,
) -> list[RankedRow]:
    tokens = tokenize(query)
    if not tokens:
        return []
    limit = max(1, min(limit, MAX_LIMIT))
    filters = filters or SearchFilters()

    and_query = build_match_query(tokens, operator="AND")
    if and_query:
        rows = _execute(connection, and_query, limit, filters, "and")
        if rows:
            return rows
    or_query = build_match_query(tokens, operator="OR")
    return _execute(connection, or_query, limit, filters, "or") if or_query else []


def _execute(
    connection: sqlite3.Connection,
    match: str,
    limit: int,
    filters: SearchFilters,
    mode: str,
) -> list[RankedRow]:
    clauses = ["chunks_fts MATCH ?"]
    params: list[object] = [match]
    if filters.directorate is not None:
        clauses.append("d.directorate = ?")
        params.append(filters.directorate)
    if filters.stage is not None:
        clauses.append("d.stage = ?")
        params.append(filters.stage)
    if filters.document_id is not None:
        clauses.append("c.document_id = ?")
        params.append(filters.document_id)
    params.append(limit)

    sql = f"{_SELECT} WHERE {' AND '.join(clauses)} {_ORDER} LIMIT ?"
    try:
        rows = connection.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []  # malformed MATCH must never break the request
    return [RankedRow(row=row, rank=float(row["rank"]), match_mode=mode) for row in rows]
