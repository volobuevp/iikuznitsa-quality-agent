"""Etapa 4.1: FastAPI surface over the same orchestrator the CLI uses.

Routes:
* POST /sessions           — new conversation, returns {session_id}
* POST /questions          — question + session_id -> answer envelope
* POST /questions/stream   — same, NDJSON progress: faq/retrieved/drafted/verified/done
* POST /expert             — expert answer closes a ticket and fills the FAQ
* GET  /metrics            — latency/tokens/FAQ reuse (etapa 4.4 fills economics)
* GET  /health             — liveness + index stats

The stream completes even on errors: every terminal state is a final NDJSON
line, so the UI never hangs mid-turn. Thin JSON only; UI files are DeepSeek's
4.2–4.3. Rate limits and question caps arrive with 4.6 (this file stays thin).
"""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agent.drafter import Drafter
from backend.agent.verifier import Verifier
from backend.config import Settings, load_env
from backend.llm.gateway import OllamaGateway
from backend.orchestrator import AnswerOutcome, Orchestrator
from backend.retrieval.regulations_repository import RegulationsRepository
from backend.retrieval.service import RetrievalService
from backend.storage.database import RuntimeDatabase
from server.quality_api import router as quality_router

app = FastAPI(title="Навигатор регламентов — агент", version="0.1.0")
app.include_router(quality_router)

_UI_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _UI_DIR.is_dir():
    app.mount("/ui", StaticFiles(directory=_UI_DIR, html=True), name="ui")


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/ui/")

# 4.6: демо-ограничения. Без сбора реальных email и без жёсткой защиты —
# стенд должен пережить волну посетителей демонстрации.
QUESTIONS_PER_MINUTE_PER_SESSION = 10
# Суточный бюджет токенов: LLM-вызовы сверх бюджета честно выключаются,
# продукт остаётся работоспособен через FAQ и эскалацию.
DAILY_LLM_BUDGET_TOKENS = 200_000


class QuestionIn(BaseModel):
    session_id: str
    question: str = Field(min_length=3, max_length=2_000)


class ExpertIn(BaseModel):
    ticket_id: str
    answer: str = Field(min_length=1)
    document_id: str = ""
    section: str = ""
    page: int | None = None


_STATE: dict[str, object] = {}
_QUESTION_LOGS: dict[str, deque] = defaultdict(deque)


def _guard_session(session_id: str, question: str) -> None:
    """4.6: limits — длина вопроса, темп на сессию, суточный бюджет LLM."""
    settings = _settings_cached()
    if len(question) > settings.max_question_length:
        raise HTTPException(
            422, f"Вопрос длиннее {settings.max_question_length} символов — сократите и повторите"
        )
    now = time.monotonic()
    log = _QUESTION_LOGS[session_id]
    while log and now - log[0] > 60:
        log.popleft()
    if len(log) >= QUESTIONS_PER_MINUTE_PER_SESSION:
        raise HTTPException(
            429, "Слишком много вопросов за минуту — подождите немного и продолжите"
        )
    log.append(now)
    if _tokens_today() > DAILY_LLM_BUDGET_TOKENS:
        raise HTTPException(
            429,
            "Дневной бюджет демо исчерпан: LLM временно выключен, "
            "повторные вопросы работают из базы знаний",
        )


def _tokens_today() -> int:
    database = RuntimeDatabase(_settings_cached().runtime_db)
    if not Path(database.db_path).exists():
        return 0
    connection = database.connect()
    try:
        if not connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='usage_events'"
        ).fetchone():
            return 0
        row = connection.execute(
            "SELECT COALESCE(SUM(prompt_tokens + completion_tokens), 0) FROM usage_events"
            " WHERE created_at >= date('now', '-1 day')"
        ).fetchone()
        return int(row[0])
    finally:
        connection.close()


def _components() -> Orchestrator:
    if "orchestrator" not in _STATE:
        load_env()
        settings = _settings_cached()
        database = RuntimeDatabase(settings.runtime_db)
        database.ensure_schema()
        gateway = OllamaGateway(settings)
        _STATE["orchestrator"] = Orchestrator(
            database,
            RetrievalService(settings.regulations_db),
            Drafter(gateway),
            Verifier(gateway),
        )
    return _STATE["orchestrator"]  # type: ignore[return-value]


def _orchestrator() -> Orchestrator:
    return _components()


def _session_or_404(agent: Orchestrator, session_id: str) -> str:
    if agent._conversations.get(session_id) is None:
        raise HTTPException(404, f"Сессия не найдена: {session_id}")
    return session_id


def _envelope(outcome: AnswerOutcome) -> dict:
    return {
        "kind": outcome.kind,
        "text": outcome.text,
        "sources": [
            {
                "document": ref.document_title,
                "directorate": ref.directorate,
                "stage": ref.stage,
                "section": ref.section,
                "pages": f"{ref.page_start}-{ref.page_end}",
                "quote": ref.quote,
            }
            for ref in outcome.sources
        ],
        "conflict_groups": list(outcome.conflict_groups),
        "clarifications_left": outcome.clarifications_left,
        "choice_texts": list(outcome.choice_texts),
        "ticket": outcome.ticket.number if outcome.ticket else None,
        "ticket_id": outcome.ticket.id if outcome.ticket else None,
        "faq_hit": outcome.faq_hit.id if outcome.faq_hit else None,
    }


@app.post("/sessions")
def create_session() -> dict:
    agent = _orchestrator()
    session_id = agent.create_session()
    return {"session_id": session_id}


@app.post("/questions")
def ask(payload: QuestionIn) -> dict:
    agent = _orchestrator()
    _session_or_404(agent, payload.session_id)
    _guard_session(payload.session_id, payload.question)
    outcome = agent.ask(payload.session_id, payload.question)
    return _envelope(outcome)


@app.post("/questions/stream")
def ask_stream(payload: QuestionIn) -> StreamingResponse:
    agent = _orchestrator()
    _session_or_404(agent, payload.session_id)
    _guard_session(payload.session_id, payload.question)

    def events():
        yield json.dumps({"event": "received", "question": payload.question}, ensure_ascii=False) + "\n"
        try:
            outcome = agent.ask(payload.session_id, payload.question)
            yield json.dumps({"event": outcome.kind.lower(), **_envelope(outcome)}, ensure_ascii=False) + "\n"
        except Exception as error:  # поток закрывается даже при ошибке (4.1)
            yield json.dumps({"event": "error", "message": str(error)}, ensure_ascii=False) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


@app.post("/expert")
def expert(payload: ExpertIn) -> dict:
    agent = _orchestrator()
    try:
        outcome = agent.process_expert_answer(
            payload.ticket_id,
            payload.answer,
            document_id=payload.document_id,
            section=payload.section,
            page=payload.page,
        )
    except ValueError as error:
        raise HTTPException(404, str(error)) from error
    return {"kind": outcome.kind, "faq_id": outcome.faq_hit.id, "ticket": outcome.ticket.number}


@app.get("/metrics")
def metrics() -> dict:
    agent = _orchestrator()
    database: RuntimeDatabase = agent._conversations.database  # type: ignore[assignment]
    connection = database.connect()
    try:
        conversations_total = connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        faq_total = connection.execute("SELECT COUNT(*) FROM faq").fetchone()[0]
        faq_reused = connection.execute(
            "SELECT COALESCE(SUM(usage_count), 0) FROM faq"
        ).fetchone()[0]
        tickets_open = connection.execute(
            "SELECT COUNT(*) FROM tickets WHERE status = 'open'"
        ).fetchone()[0]
        messages_total = connection.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        verified_answers = connection.execute(
            "SELECT COUNT(*) FROM messages WHERE role = 'assistant' AND meta_json LIKE '%ANSWERED%'"
        ).fetchone()[0]
    finally:
        connection.close()
    # 4.4: консервативная экономия — нижняя граница «30 мин–2 ч на вопрос»,
    # только verified answers; FAQ без LLM считаем отдельно.
    saved_hours = round(verified_answers * 0.5, 1)
    return {
        "conversations": conversations_total,
        "messages": messages_total,
        "verified_answers": verified_answers,
        "saved_hours": saved_hours,
        "saved_hours_basis": "30 мин/вопрос, нижняя граница «30 мин–2 ч», только verified answers",
        "faq_entries": faq_total,
        "faq_reuses": faq_reused,
        "tickets_open": tickets_open,
        "llm_tokens": _llm_tokens_summary(),
    }


def _llm_tokens_summary() -> dict:
    from dataclasses import asdict

    from backend.storage.usage import UsageStore

    summary = UsageStore(RuntimeDatabase(_settings_cached().runtime_db)).summary()
    return asdict(summary)


def _settings_cached():
    if "settings" not in _STATE:
        load_env()
        _STATE["settings"] = Settings.from_env()
    return _STATE["settings"]


@app.get("/health")
def health() -> dict:
    settings = _settings_cached()
    path = Path(settings.regulations_db)
    index: dict = {"exists": path.exists()}
    if index["exists"]:
        try:
            stats = RegulationsRepository(path).stats()
            index.update(
                {"documents": stats.documents, "chunks": stats.chunks}
            )
        except Exception as error:  # pragma: no cover — демо-устойчивость
            index["error"] = str(error)
    return {"ok": True, "model": settings.ollama_model, "index": index}
