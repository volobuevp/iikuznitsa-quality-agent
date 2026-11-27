"""Conversations and their messages."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from backend.storage.database import RuntimeDatabase
from backend.storage.models import Conversation, Message


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ConversationStore:
    def __init__(self, database: RuntimeDatabase) -> None:
        self.database = database

    def create(self, user_label: str = "demo") -> Conversation:
        conversation = Conversation(
            id=uuid.uuid4().hex,
            started_at=utcnow(),
            user_label=user_label,
            status="active",
        )
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO conversations (id, started_at, user_label, status) VALUES (?, ?, ?, ?)",
                (conversation.id, conversation.started_at, conversation.user_label, conversation.status),
            )
        return conversation

    def get(self, conversation_id: str) -> Conversation | None:
        connection = self.database.connect()
        try:
            row = connection.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
        finally:
            connection.close()
        return _conversation(row) if row else None

    def set_status(self, conversation_id: str, status: str) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE conversations SET status = ? WHERE id = ?", (status, conversation_id)
            )

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        meta_json: str | None = None,
    ) -> Message:
        created_at = utcnow()
        with self.database.transaction() as connection:
            cursor = connection.execute(
                "INSERT INTO messages (conversation_id, role, content, meta_json, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (conversation_id, role, content, meta_json, created_at),
            )
            message_id = int(cursor.lastrowid)
        return Message(message_id, conversation_id, role, content, meta_json, created_at)

    def messages(self, conversation_id: str) -> tuple[Message, ...]:
        connection = self.database.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,)
            ).fetchall()
        finally:
            connection.close()
        return tuple(_message(row) for row in rows)


def _conversation(row) -> Conversation:
    return Conversation(row["id"], row["started_at"], row["user_label"], row["status"])


def _message(row) -> Message:
    return Message(
        row["id"], row["conversation_id"], row["role"], row["content"], row["meta_json"], row["created_at"]
    )
