"""Etapa 3.8 tests: CLI over the real pipeline — direct -> refusal -> expert -> FAQ."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.document.models import DocumentInfo
from backend.orchestrator import Orchestrator
from backend.retrieval.regulations_repository import RegulationsRepository
from backend.retrieval.service import RetrievalService
from backend.storage.database import RuntimeDatabase
from backend.agent.drafter import Drafter
from backend.agent.verifier import Verifier
from backend.llm.gateway import LLMResult, LLMUsage
import scripts.agent_cli as cli
from tests.docx_factory import make_docx, p

DOCUMENT_TEXT = p("1. Расчёты") + p("1.1. Расчёт готовится 5 рабочих дней после получения ТКП.")
QUESTION = "За сколько дней готовится расчёт?"


def _answer_result():
    payload = {
        "kind": "ANSWER",
        "answer": "Расчёт готовится 5 рабочих дней.",
        "clarify_question": "",
        "source_ids": ["a:1.1"],
        "quotes": ["Расчёт готовится 5 рабочих дней"],
    }
    return LLMResult(content="", data=payload, usage=LLMUsage(10, 20), latency_ms=1, model="mock")


def _insufficient_result():
    payload = {"kind": "INSUFFICIENT", "answer": "", "clarify_question": "", "source_ids": [], "quotes": []}
    return LLMResult(content="", data=payload, usage=LLMUsage(10, 5), latency_ms=1, model="mock")


class ScriptedGateway:
    """Chooses the draft by the question inside the prompt; verdict always SUPPORTED."""

    def __init__(self, answers: list[LLMResult] | None = None):
        self.answers = list(answers or [])
        self.draft_calls = 0
        self.verdict_calls = 0

    def generate_json(self, prompt, schema, *, system=None, temperature=0.0):
        if '"SUPPORTED", "UNSUPPORTED"' in prompt or '"verdict"' in prompt:
            self.verdict_calls += 1
            return LLMResult(
                content="", data={"verdict": "SUPPORTED", "reason": "ok"},
                usage=LLMUsage(5, 2), latency_ms=1, model="mock",
            )
        self.draft_calls += 1
        if self.answers:
            return self.answers.pop(0)
        if "премия" in prompt or "Премия" in prompt:
            return _insufficient_result()
        if QUESTION in prompt:
            return _answer_result()
        return _insufficient_result()


@pytest.fixture
def environment(tmp_path, monkeypatch):
    """Real FTS index + real storage + scripted LLM, wired through the CLI factory."""
    source = make_docx(tmp_path, "a", DOCUMENT_TEXT)
    db = tmp_path / "regulations.db"
    from backend.document.annotations import parse_document_annotated

    parsed = parse_document_annotated(
        DocumentInfo("a", "a", "", "", source),  # type: ignore[arg-type]
    )
    RegulationsRepository.rebuild(db, [parsed])

    database = RuntimeDatabase(tmp_path / "runtime.db")
    database.ensure_schema()
    orchestrator = Orchestrator(
        database, RetrievalService(db), Drafter(ScriptedGateway()), Verifier(ScriptedGateway())
    )
    monkeypatch.setattr(cli, "build_components", lambda settings=None: orchestrator)
    return cli, orchestrator


def test_cli_direct_question_shows_answer_with_sources(environment, capsys):
    cli_cls, orchestrator = environment
    exit_code = cli_cls.main(["--ask", QUESTION])
    output = capsys.readouterr().out
    assert exit_code == 0
    assert "✅" in output and "5 рабочих дней" in output
    assert "§1.1, стр." in output
    assert "«Расчёт готовится 5 рабочих дней»" in output
    # The real FTS index fed the drafter: one draft call, verdict on the verifier's gateway.
    assert orchestrator._drafter._gateway.draft_calls == 1
    assert orchestrator._verifier._gateway.verdict_calls == 1


def test_cli_full_loop_escalation_expert_faq_repeat(environment, capsys):
    cli_cls, orchestrator = environment
    state = {"session": orchestrator.create_session(), "ticket_id": None}

    cli_cls._resolve_cli(orchestrator, state, "когда премия?")
    out1 = capsys.readouterr().out
    assert "Тикет:" in out1

    cli_cls._resolve_cli(orchestrator, state, "!эксперт Премия не предусмотрена регламентом.")
    out2 = capsys.readouterr().out
    assert "добавлен в базу знаний" in out2

    cli_cls._resolve_cli(orchestrator, state, "!сессия")
    cli_cls._resolve_cli(orchestrator, state, "когда премия?")
    out3 = capsys.readouterr().out
    assert "Подтверждено экспертом" in out3
    # Zero LLM in the whole loop: empty hits short-circuit to INSUFFICIENT, the
    # repeat resolves from FAQ — drafter's gateway never fires.
    assert orchestrator._drafter._gateway.draft_calls == 0


def test_cli_json_output(environment, capsys):
    cli_cls, orchestrator = environment
    cli_cls.main(["--ask", QUESTION, "--json"])
    import json

    payload = json.loads(capsys.readouterr().out)
    assert payload["kind"] == "ANSWERED"
    assert payload["sources"][0]["section"] == "1.1"
    assert payload["sources"][0]["pages"] == "1-1"
