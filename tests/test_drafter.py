"""Etapa 2.5/2.8 tests: drafter decisions, sanitization, one-retry fallbacks."""

from __future__ import annotations

import pytest

from backend.agent.drafter import (
    ANSWER,
    AMBIGUOUS,
    INSUFFICIENT,
    Drafter,
    DraftUnavailable,
    DRAFT_SCHEMA,
)
from backend.llm.gateway import (
    LLMInvalidResponse,
    LLMRateLimitError,
    LLMResult,
    LLMTimeoutError,
    LLMUsage,
)
from backend.retrieval.service import SearchHit

QUESTION = "За сколько дней готовится расчёт?"
TEXT = "Расчёт готовится 5 рабочих дней после получения ТКП."

RAW_RESPONSE = {
    "kind": "ANSWER",
    "answer": "Расчёт готовится 5 рабочих дней после получения ТКП.",
    "clarify_question": "",
    "source_ids": ["a:1.1"],
    "quotes": ["Расчёт готовится 5 рабочих дней"],
}


def _hit(chunk_id: str = "a:1.1", text: str = TEXT) -> SearchHit:
    return SearchHit(
        chunk_id=chunk_id,
        document_id=chunk_id.split(":")[0],
        document_title="ДБРЦТ",
        directorate="DBRCT",
        stage="project",
        section=chunk_id.split(":")[1],
        section_title="Расчёт стоимости",
        text=text,
        page_start=5,
        page_end=5,
        conflict_group=None,
        rank=-1.5,
        score=1.5,
        match_mode="and",
    )


class FakeGateway:
    """Records generate_json calls; each queued outcome is used exactly once."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def generate_json(self, prompt, schema, *, system=None, temperature=0.0):
        assert schema is DRAFT_SCHEMA
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, LLMResult):
            return outcome
        if isinstance(outcome, Exception):
            raise outcome
        return _result(outcome)


def _result(data):
    return LLMResult(content="", data=data, usage=LLMUsage(1, 1), latency_ms=1, model="mock")


def test_drafter_answers_from_hits():
    gateway = FakeGateway([_result(RAW_RESPONSE)])
    draft = Drafter(gateway).draft(QUESTION, [_hit()])
    assert (draft.kind, draft.source_ids, draft.quotes) == (
        ANSWER, ("a:1.1",), ("Расчёт готовится 5 рабочих дней",),
    )
    assert gateway.calls == 1


def test_drafter_rejects_invented_source():
    payload = dict(RAW_RESPONSE, source_ids=["фантик:9.9"])
    gateway = FakeGateway([_result(payload), _result(payload)])
    with pytest.raises(DraftUnavailable):
        Drafter(gateway).draft(QUESTION, [_hit()])
    assert gateway.calls == 2  # structure invalid -> exactly one retry, then unavailable


def test_drafter_empty_hits_no_llm():
    gateway = FakeGateway([AssertionError("не должен вызываться")])
    draft = Drafter(gateway).draft(QUESTION, [])
    assert draft.kind == INSUFFICIENT
    assert gateway.calls == 0


def test_drafter_amibguous_keeps_question():
    payload = {
        "kind": AMBIGUOUS,
        "answer": "",
        "clarify_question": "Для какого управления: ТД или ИБ?",
        "source_ids": ["a:1.1"],
        "quotes": ["Расчёт готовится 5 рабочих дней"],
    }
    draft = Drafter(FakeGateway([_result(payload)])).draft(QUESTION, [_hit()])
    assert draft.kind == AMBIGUOUS
    assert draft.clarify_question.startswith("Для какого управления")


def test_drafter_recovers_from_malformed_json():
    gateway = FakeGateway([LLMInvalidResponse("не JSON"), _result(RAW_RESPONSE)])
    draft = Drafter(gateway).draft(QUESTION, [_hit()])
    assert draft.kind == ANSWER
    assert gateway.calls == 2


def test_drafter_persistent_llm_failure():
    gateway = FakeGateway([LLMRateLimitError("429"), LLMRateLimitError("429")])
    with pytest.raises(DraftUnavailable):
        Drafter(gateway).draft(QUESTION, [_hit()])
    assert gateway.calls == 2  # no more than one retry


def test_drafter_timeout_then_success():
    gateway = FakeGateway([LLMTimeoutError("timeout"), _result(RAW_RESPONSE)])
    draft = Drafter(gateway).draft(QUESTION, [_hit()])
    assert draft.kind == ANSWER
