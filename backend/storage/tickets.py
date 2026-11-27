"""Tickets and the demo mailbox."""

from __future__ import annotations

import uuid

from backend.storage.conversations import utcnow
from backend.storage.database import RuntimeDatabase
from backend.storage.models import MailboxMessage, Ticket


class TicketStore:
    def __init__(self, database: RuntimeDatabase) -> None:
        self.database = database

    def open(
        self,
        conversation_id: str,
        question: str,
        reason: str = "",
        *,
        department: str = "",
        reason_code: str = "",
        connection=None,
    ) -> Ticket:
        def insert(conn) -> Ticket:
            count = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            number = f"Q-{count + 1:04d}"
            ticket = Ticket(
                id=uuid.uuid4().hex,
                number=number,
                conversation_id=conversation_id,
                question=question,
                reason=reason,
                status="open",
                created_at=utcnow(),
                answered_at=None,
                department=department,
                reason_code=reason_code,
            )
            conn.execute(
                "INSERT INTO tickets (id, number, conversation_id, question, reason,"
                " department, reason_code, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    ticket.id,
                    ticket.number,
                    ticket.conversation_id,
                    ticket.question,
                    ticket.reason,
                    ticket.department,
                    ticket.reason_code,
                    ticket.status,
                    ticket.created_at,
                ),
            )
            return ticket

        if connection is not None:
            return insert(connection)
        with self.database.transaction() as conn:
            return insert(conn)

    def get(self, ticket_id: str, *, connection=None) -> Ticket | None:
        def fetch(conn) -> Ticket | None:
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            return _ticket(row) if row else None

        if connection is not None:
            return fetch(connection)
        own = self.database.connect()
        try:
            return fetch(own)
        finally:
            own.close()

    def by_number(self, number: str) -> Ticket | None:
        connection = self.database.connect()
        try:
            row = connection.execute("SELECT * FROM tickets WHERE number = ?", (number,)).fetchone()
        finally:
            connection.close()
        return _ticket(row) if row else None

    def list(self, status: str | None = None, limit: int = 50) -> tuple[Ticket, ...]:
        connection = self.database.connect()
        try:
            if status:
                rows = connection.execute(
                    "SELECT * FROM tickets WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM tickets ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
        finally:
            connection.close()
        return tuple(_ticket(row) for row in rows)

    def mark_answered(self, ticket_id: str, *, connection=None) -> str:
        answered_at = utcnow()

        def update(conn) -> str:
            conn.execute(
                "UPDATE tickets SET status = 'answered', answered_at = ? WHERE id = ?",
                (answered_at, ticket_id),
            )
            return answered_at

        if connection is not None:
            return update(connection)
        with self.database.transaction() as conn:
            return update(conn)

    # --------------------------------------------------------------- mailbox
    def add_message(
        self,
        *,
        ticket_id: str | None,
        direction: str,
        from_addr: str,
        to_addr: str,
        cc_addr: str = "",
        subject: str,
        body: str,
        delivery_status: str = "simulated",
        connection=None,
    ) -> MailboxMessage:
        message = MailboxMessage(
            id=uuid.uuid4().hex,
            ticket_id=ticket_id,
            direction=direction,
            from_addr=from_addr,
            to_addr=to_addr,
            cc_addr=cc_addr,
            subject=subject,
            body=body,
            delivery_status=delivery_status,
            created_at=utcnow(),
        )

        def insert(conn) -> MailboxMessage:
            conn.execute(
                "INSERT INTO mailbox (id, ticket_id, direction, from_addr, to_addr, cc_addr,"
                " subject, body, delivery_status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    message.id,
                    message.ticket_id,
                    message.direction,
                    message.from_addr,
                    message.to_addr,
                    message.cc_addr,
                    message.subject,
                    message.body,
                    message.delivery_status,
                    message.created_at,
                ),
            )
            return message

        if connection is not None:
            return insert(connection)
        with self.database.transaction() as conn:
            return insert(conn)

    def mailbox(self, limit: int = 50) -> tuple[MailboxMessage, ...]:
        connection = self.database.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM mailbox ORDER BY created_at DESC, rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        finally:
            connection.close()
        return tuple(_mailbox(row) for row in rows)


def _ticket(row) -> Ticket:
    return Ticket(
        row["id"],
        row["number"],
        row["conversation_id"],
        row["question"],
        row["reason"],
        row["status"],
        row["created_at"],
        row["answered_at"],
        row["department"],
        row["reason_code"],
    )


def _mailbox(row) -> MailboxMessage:
    return MailboxMessage(
        row["id"],
        row["ticket_id"],
        row["direction"],
        row["from_addr"],
        row["to_addr"],
        row["cc_addr"],
        row["subject"],
        row["body"],
        row["delivery_status"],
        row["created_at"],
    )


__all__ = ["TicketStore"]
