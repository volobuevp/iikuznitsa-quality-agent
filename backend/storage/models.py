"""Domain objects of the runtime store, decoupled from sqlite3.Row."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Conversation:
    id: str
    started_at: str
    user_label: str
    status: str


@dataclass(frozen=True)
class Message:
    id: int
    conversation_id: str
    role: str
    content: str
    meta_json: str | None
    created_at: str


@dataclass(frozen=True)
class Ticket:
    id: str
    number: str
    conversation_id: str
    question: str
    reason: str
    status: str
    created_at: str
    answered_at: str | None
    department: str = ""
    reason_code: str = ""


@dataclass(frozen=True)
class MailboxMessage:
    id: str
    ticket_id: str | None
    direction: str
    from_addr: str
    to_addr: str
    cc_addr: str
    subject: str
    body: str
    delivery_status: str
    created_at: str


@dataclass(frozen=True)
class FaqEntry:
    id: str
    question: str
    question_norm: str
    answer: str
    document_id: str
    section: str
    page: int | None
    source: str
    namespace: str  # "global" для Quality, session id для публичного демо
    relation: str  # "supplement" | "conflict"
    author: str
    ticket_id: str | None
    usage_count: int
    created_at: str
    last_used_at: str | None


@dataclass(frozen=True)
class UsageSummary:
    requests: int
    prompt_tokens: int
    completion_tokens: int
    cost_rub: float
    cost_missing_rows: int  # события без тарифа: их стоимость — «н/д», не 0 ₽
