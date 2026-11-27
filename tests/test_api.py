"""Etapa 4.1 tests: HTTP surface over the same orchestrator (sessions/questions/expert/metrics/health)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import server.api as api
from backend.config import Settings
from backend.orchestrator import Orchestrator
from backend.retrieval.service import RetrievalService
from backend.storage.database import RuntimeDatabase
from backend.agent.drafter import Drafter
from backend.agent.verifier import Verifier
from tests.docx_factory import make_docx, p
from tests.test_agent_cli import QUESTION, ScriptedGateway

DOCUMENT_TEXT = p("1. Расчёты") + p("1.1. Расчёт готовится 5 рабочих дней после получения ТКП.")


@pytest.fixture
def client(tmp_path, monkeypatch):
    source = make_docx(tmp_path, "a", DOCUMENT_TEXT)
    from backend.document.annotations import parse_document_annotated
    from backend.retrieval.regulations_repository import RegulationsRepository

    parsed = parse_document_annotated(DocumentInfo_a(tmp_path, source))
    RegulationsRepository.rebuild(tmp_path / "regulations.db", [parsed])

    database = RuntimeDatabase(tmp_path / "runtime.db")
    database.ensure_schema()
    orchestrator = Orchestrator(
        database,
        RetrievalService(tmp_path / "regulations.db"),
        Drafter(ScriptedGateway()),
        Verifier(ScriptedGateway()),
    )
    settings = Settings(
        ollama_host="",
        ollama_model="mock",
        ollama_api_key=None,
        ollama_timeout_seconds=5,
        regulations_db=tmp_path / "regulations.db",
        runtime_db=tmp_path / "runtime.db",
        max_question_length=2_000,
    )
    monkeypatch.setattr(api, "_STATE", {"orchestrator": orchestrator, "settings": settings})
    return TestClient(api.app)


def DocumentInfo_a(tmp_path, source):
    from backend.document.models import DocumentInfo

    return DocumentInfo("a", "a", "", "", source)


def test_health_and_liveness(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["index"] == {"exists": True, "documents": 1, "chunks": 2}  # preamble + §1.1


def test_session_question_direct_answer(client):
    session = client.post("/sessions").json()["session_id"]
    body = client.post("/questions", json={"session_id": session, "question": QUESTION}).json()
    assert body["kind"] == "ANSWERED"
    assert "5 рабочих дней" in body["text"]
    assert body["sources"][0]["section"] == "1.1"
    assert "quote" in body["sources"][0]
    assert body["ticket"] is None


def test_unknown_session_is_404(client):
    response = client.post("/questions", json={"session_id": "нет", "question": QUESTION})
    assert response.status_code == 404


def test_stream_closes_with_final_event(client):
    session = client.post("/sessions").json()["session_id"]
    response = client.post(
        "/questions/stream", json={"session_id": session, "question": QUESTION}
    )
    assert response.status_code == 200
    lines = [json.loads(line) for line in response.text.strip().splitlines() if line]
    assert lines[0]["event"] == "received"
    finals = [line for line in lines[1:]]
    assert finals and finals[-1]["event"] in {"answered", "escalated", "faq_hit", "clarify", "choices"}


def test_expert_then_faq_repeat_without_llm(client):
    session = client.post("/sessions").json()["session_id"]
    escalated = client.post(
        "/questions", json={"session_id": session, "question": "когда премия?"}
    ).json()
    assert escalated["kind"] == "ESCALATED"

    answered = client.post(
        "/expert",
        json={"ticket_id": escalated["ticket_id"], "answer": "Премия регламентом не предусмотрена."},
    ).json()
    assert answered["kind"] == "LEARNED" and answered["ticket"]

    other = client.post("/sessions").json()["session_id"]
    repeat = client.post(
        "/questions", json={"session_id": other, "question": "когда премия?"}
    ).json()
    assert repeat["kind"] == "FAQ_HIT"


def test_metrics_shape(client):
    session = client.post("/sessions").json()["session_id"]
    client.post("/questions", json={"session_id": session, "question": QUESTION})
    body = client.get("/metrics").json()
    assert {
        "conversations", "messages", "verified_answers", "saved_hours",
        "faq_entries", "faq_reuses", "tickets_open", "llm_tokens",
    } <= set(body)
    assert body["conversations"] >= 1 and body["messages"] >= 2
    assert body["verified_answers"] >= 1
    assert body["saved_hours"] == 0.5  # консервативная нижняя граница
    tokens = body["llm_tokens"]
    # drafter (10+20) + verdict (5+2) — фактические токены из usage-events
    assert tokens["requests"] == 2
    assert tokens["prompt_tokens"] == 15 and tokens["completion_tokens"] == 22
    assert tokens["cost_missing_rows"] == 2  # тариф не подтверждён: «н/д», не 0 ₽


def test_question_length_limit_422(client):
    session = client.post("/sessions").json()["session_id"]
    response = client.post(
        "/questions", json={"session_id": session, "question": "а" * 2001}
    )
    assert response.status_code == 422


def test_rate_limit_429_after_ten_per_minute(client):
    session = client.post("/sessions").json()["session_id"]
    statuses = []
    for _ in range(12):
        response = client.post(
            "/questions", json={"session_id": session, "question": "когда премия?"}
        )
        statuses.append(response.status_code)
    assert statuses.count(429) >= 1  # после 10 вопросов в минуту


def test_daily_budget_429_beyond_limit(client, monkeypatch):
    import server.api as api
    from backend.storage.usage import UsageStore

    orchestrator = api._STATE["orchestrator"]
    UsageStore(orchestrator._conversations.database).add(kind="llm", prompt_tokens=5, completion_tokens=5)
    monkeypatch.setattr(api, "DAILY_LLM_BUDGET_TOKENS", 5)
    session = client.post("/sessions").json()["session_id"]
    response = client.post("/questions", json={"session_id": session, "question": "когда премия?"})
    assert response.status_code == 429
    assert "бюджет" in response.json()["detail"]
