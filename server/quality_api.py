"""Этап 3.3: read/write endpoints for the Quality cabinet.

Отдельный роутер поверх storage-слоя: список обращений, переписка демо-почты,
база знаний и ответ эксперта с пометкой supplement/conflict. Подключается к
`server.api.app` одной строкой `include_router`; логику оркестратора не меняет.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.config import Settings, load_env
from backend.storage.database import RuntimeDatabase
from backend.storage.faq import FaqStore
from backend.storage.mail import EscalationService
from backend.report.quality_pulse import aggregate, to_dict
from backend.storage.tickets import TicketStore

router = APIRouter(prefix="/quality", tags=["quality"])

_STATE: dict[str, RuntimeDatabase] = {}


class ExpertLessonIn(BaseModel):
    ticket_id: str
    answer: str = Field(min_length=1, max_length=5_000)
    relation: str = "supplement"
    reason_code: Literal["", "missing_regulation", "conflicting_regulation", "training_need", "retrieval_error"] = ""
    namespace: str = "global"
    document_id: str = ""
    section: str = ""
    page: int | None = None
    author: str = "quality"


def _database() -> RuntimeDatabase:
    if "db" not in _STATE:
        load_env()
        settings = Settings.from_env()
        database = RuntimeDatabase(settings.runtime_db)
        database.ensure_schema()
        _STATE["db"] = database
    return _STATE["db"]


def _dump_ticket(ticket) -> dict:
    return {
        "id": ticket.id,
        "number": ticket.number,
        "question": ticket.question,
        "reason": ticket.reason,
        "department": ticket.department,
        "reason_code": ticket.reason_code,
        "status": ticket.status,
        "created_at": ticket.created_at,
        "answered_at": ticket.answered_at,
    }


@router.get("/tickets")
def tickets(status: str | None = None, limit: int = 100) -> dict:
    items = TicketStore(_database()).list(status=status, limit=max(1, min(limit, 500)))
    return {"tickets": [_dump_ticket(t) for t in items]}


@router.get("/mailbox")
def mailbox(limit: int = 100) -> dict:
    items = TicketStore(_database()).mailbox(limit=max(1, min(limit, 500)))
    return {
        "messages": [
            {
                "id": m.id,
                "ticket_id": m.ticket_id,
                "direction": m.direction,
                "from": m.from_addr,
                "to": m.to_addr,
                "cc": m.cc_addr,
                "subject": m.subject,
                "body": m.body,
                "status": m.delivery_status,
                "created_at": m.created_at,
            }
            for m in items
        ]
    }


@router.get("/faq")
def faq(limit: int = 100, namespace: str | None = None) -> dict:
    entries = FaqStore(_database()).list(limit=max(1, min(limit, 500)), namespace=namespace)
    return {
        "faq": [
            {
                "id": e.id,
                "question": e.question,
                "answer": e.answer,
                "document_id": e.document_id,
                "section": e.section,
                "page": e.page,
                "relation": e.relation,
                "author": e.author,
                "namespace": e.namespace,
                "ticket_id": e.ticket_id,
                "usage_count": e.usage_count,
                "created_at": e.created_at,
            }
            for e in entries
        ]
    }


@router.post("/expert")
def expert_lesson(payload: ExpertLessonIn) -> dict:
    if payload.relation not in ("supplement", "conflict"):
        raise HTTPException(422, "relation должен быть supplement или conflict")
    database = _database()
    try:
        letter, entry = EscalationService(database).record_expert_lesson(
            payload.ticket_id,
            payload.answer,
            document_id=payload.document_id,
            section=payload.section,
            page=payload.page,
            relation=payload.relation,
            author=payload.author,
            reason_code=payload.reason_code,
            namespace=payload.namespace,
        )
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    return {
        "faq_id": entry.id,
        "relation": entry.relation,
        "namespace": entry.namespace,
        "reason_code": payload.reason_code,
        "mailbox_id": letter.id,
        "ticket_id": payload.ticket_id,
    }


@router.get("/pulse")
def pulse(since: str | None = None, demo: bool = True) -> dict:
    report = aggregate(_database(), since=since, demo=demo)
    return to_dict(report)


@router.get("/db")
def db_status() -> dict:
    database = _database()
    return {"path": str(Path(database.db_path)), "exists": Path(database.db_path).exists()}
