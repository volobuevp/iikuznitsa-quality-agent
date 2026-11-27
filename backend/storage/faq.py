"""FAQ confirmed by quality experts: save, exact lookup, FTS search."""

from __future__ import annotations

import uuid

from backend.retrieval.text_normalization import build_match_query, normalize_text, tokenize
from backend.storage.conversations import utcnow
from backend.storage.database import RuntimeDatabase
from backend.storage.models import FaqEntry


class FaqStore:
    def __init__(self, database: RuntimeDatabase) -> None:
        self.database = database

    def save(
        self,
        question: str,
        answer: str,
        *,
        document_id: str = "",
        section: str = "",
        page: int | None = None,
        ticket_id: str | None = None,
        source: str = "expert",
        relation: str = "supplement",
        author: str = "quality",
        namespace: str = "global",
        connection=None,
    ) -> FaqEntry:
        if relation not in ("supplement", "conflict"):
            raise ValueError(f"Неизвестный relation: {relation}")
        entry = FaqEntry(
            id=uuid.uuid4().hex,
            question=question,
            question_norm=normalize_text(question),
            answer=answer,
            document_id=document_id,
            section=section,
            page=page,
            source=source,
            namespace=namespace,
            relation=relation,
            author=author,
            ticket_id=ticket_id,
            usage_count=0,
            created_at=utcnow(),
            last_used_at=None,
        )

        def insert(conn) -> FaqEntry:
            conn.execute(
                "INSERT INTO faq (id, question, question_norm, answer, document_id, section,"
                " page, source, namespace, relation, author, ticket_id, usage_count, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)",
                (
                    entry.id,
                    entry.question,
                    entry.question_norm,
                    entry.answer,
                    entry.document_id,
                    entry.section,
                    entry.page,
                    entry.source,
                    entry.namespace,
                    entry.relation,
                    entry.author,
                    entry.ticket_id,
                    entry.created_at,
                ),
            )
            return entry

        if connection is not None:
            return insert(connection)
        with self.database.transaction() as conn:
            return insert(conn)

    def upsert(
        self,
        question: str,
        answer: str,
        *,
        document_id: str = "",
        section: str = "",
        page: int | None = None,
        ticket_id: str | None = None,
        relation: str = "supplement",
        author: str = "quality",
        source: str = "expert",
        namespace: str = "global",
        connection=None,
    ) -> FaqEntry:
        """Последний ответ Quality по вопросу становится актуальным.

        Счётчик повторов (usage_count) сохраняется: история повторных
        обращений не теряется при уточнении ответа.
        """
        if relation not in ("supplement", "conflict"):
            raise ValueError(f"Неизвестный relation: {relation}")

        def run(conn) -> FaqEntry:
            existing = conn.execute(
                "SELECT * FROM faq WHERE question_norm = ? AND namespace = ?",
                (normalize_text(question), namespace),
            ).fetchone()
            if existing is None:
                return self.save(
                    question,
                    answer,
                    document_id=document_id,
                    section=section,
                    page=page,
                    ticket_id=ticket_id,
                    relation=relation,
                    author=author,
                    source=source,
                    namespace=namespace,
                    connection=conn,
                )
            conn.execute(
                "UPDATE faq SET answer = ?, document_id = ?, section = ?, page = ?,"
                " relation = ?, author = ?, source = ?, ticket_id = ?, created_at = ?"
                " WHERE id = ?",
                (
                    answer,
                    document_id,
                    section,
                    page,
                    relation,
                    author,
                    source,
                    ticket_id,
                    utcnow(),
                    existing["id"],
                ),
            )
            row = conn.execute("SELECT * FROM faq WHERE id = ?", (existing["id"],)).fetchone()
            return _faq(row)

        if connection is not None:
            return run(connection)
        with self.database.transaction() as conn:
            return run(conn)

    def find_exact(self, question: str, *, namespace: str = "global") -> FaqEntry | None:
        connection = self.database.connect()
        try:
            row = connection.execute(
                "SELECT * FROM faq WHERE question_norm = ? AND namespace = ?",
                (normalize_text(question), namespace),
            ).fetchone()
        finally:
            connection.close()
        return _faq(row) if row else None

    def search(self, question: str, limit: int = 3, *, namespace: str = "global") -> tuple[FaqEntry, ...]:
        match = build_match_query(tokenize(question), operator="AND")
        if not match:
            return ()
        connection = self.database.connect()
        try:
            rows = connection.execute(
                "SELECT f.* FROM faq_fts JOIN faq f ON f.rowid = faq_fts.rowid"
                " WHERE faq_fts MATCH ? AND f.namespace = ?"
                " ORDER BY bm25(faq_fts) ASC LIMIT ?",
                (match, namespace, limit),
            ).fetchall()
        finally:
            connection.close()
        return tuple(_faq(row) for row in rows)

    def bump_usage(self, faq_id: str, *, connection=None) -> None:
        def update(conn) -> None:
            conn.execute(
                "UPDATE faq SET usage_count = usage_count + 1, last_used_at = ? WHERE id = ?",
                (utcnow(), faq_id),
            )

        if connection is not None:
            update(connection)
            return
        with self.database.transaction() as conn:
            update(conn)

    def list(self, limit: int = 50, *, namespace: str | None = None) -> tuple[FaqEntry, ...]:
        connection = self.database.connect()
        try:
            if namespace is None:
                rows = connection.execute(
                    "SELECT * FROM faq ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM faq WHERE namespace = ?"
                    " ORDER BY created_at DESC, rowid DESC LIMIT ?",
                    (namespace, limit),
                ).fetchall()
        finally:
            connection.close()
        return tuple(_faq(row) for row in rows)


def _faq(row) -> FaqEntry:
    return FaqEntry(
        row["id"],
        row["question"],
        row["question_norm"],
        row["answer"],
        row["document_id"],
        row["section"],
        row["page"],
        row["source"],
        row["namespace"],
        row["relation"],
        row["author"],
        row["ticket_id"],
        row["usage_count"],
        row["created_at"],
        row["last_used_at"],
    )
