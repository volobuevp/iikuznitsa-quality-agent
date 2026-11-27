"""Token/latency/cost accounting for the demo and the economics slide."""

from __future__ import annotations

from backend.storage.conversations import utcnow
from backend.storage.database import RuntimeDatabase
from backend.storage.models import UsageSummary


class UsageStore:
    def __init__(self, database: RuntimeDatabase) -> None:
        self.database = database

    def add(
        self,
        *,
        kind: str,
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        latency_ms: int | None = None,
        cost_rub: float | None = None,
        conversation_id: str | None = None,
        connection=None,
    ) -> None:
        row = (
            conversation_id,
            kind,
            model,
            prompt_tokens,
            completion_tokens,
            latency_ms,
            cost_rub,
            utcnow(),
        )

        def insert(conn) -> None:
            conn.execute(
                "INSERT INTO usage_events (conversation_id, kind, model, prompt_tokens,"
                " completion_tokens, latency_ms, cost_rub, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                row,
            )

        if connection is not None:
            insert(connection)
            return
        with self.database.transaction() as conn:
            insert(conn)

    def summary(self) -> UsageSummary:
        connection = self.database.connect()
        try:
            row = connection.execute(
                "SELECT COUNT(*) AS requests,"
                " COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,"
                " COALESCE(SUM(completion_tokens), 0) AS completion_tokens,"
                " COALESCE(SUM(cost_rub), 0) AS cost_rub,"
                " COALESCE(SUM(CASE WHEN cost_rub IS NULL THEN 1 ELSE 0 END), 0) AS missing"
                " FROM usage_events WHERE kind = 'llm'"
            ).fetchone()
        finally:
            connection.close()
        return UsageSummary(
            requests=int(row["requests"]),
            prompt_tokens=int(row["prompt_tokens"]),
            completion_tokens=int(row["completion_tokens"]),
            cost_rub=float(row["cost_rub"]),
            cost_missing_rows=int(row["missing"]),
        )
