"""Etapa 2.6 tests: fail-closed verifier — fabricated sources never survive."""

from __future__ import annotations

from backend.agent.drafter import ANSWER, INSUFFICIENT, DraftResult
from backend.agent.verifier import Verifier
from backend.llm.gateway import (
    LLMInvalidResponse,
    LLMResult,
    LLMRateLimitError,
    LLMUsage,
)
from backend.retrieval.service import SearchHit

QUESTION = "За сколько дней готовится расчёт?"
TEXT = "Расчёт готовится 5 рабочих дней после получения ТКП."
QUOTE = "Расчёт готовится 5 рабочих дней"
ANSWER_TEXT = "Расчёт готовится 5 рабочих дней."

VERDICT_SCHEMA_HINT = "verdict"


def _hit(chunk_id: str = "a:1.1", text: str = TEXT, conflict: str | None = None) -> SearchHit:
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
        conflict_group=conflict,
        rank=-1.5,
        score=1.5,
        match_mode="and",
    )


def _draft(*, kind=ANSWER, answer=ANSWER_TEXT, ids=("a:1.1",), quotes=(QUOTE,), clarify=""):
    return DraftResult(kind=kind, answer=answer, clarify_question=clarify, source_ids=ids, quotes=quotes)


class VerdictGateway:
    """Only used for the verdict call; records calls, supports scripted outcomes."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0
        self.prompts = []

    def generate_json(self, prompt, schema, *, system=None, temperature=0.0):
        self.calls += 1
        self.prompts.append(prompt)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return LLMResult(content="", data=outcome, usage=LLMUsage(1, 1), latency_ms=1, model="mock")


def _supported():
    return {"verdict": "SUPPORTED", "reason": "подтверждено цитатой"}


def _unsupported():
    return {"verdict": "UNSUPPORTED", "reason": "нет в цитатах"}


def test_accepts_fully_supported_answer():
    gateway = VerdictGateway([_supported()])
    result = Verifier(gateway).verify(QUESTION, _draft(), [_hit()])
    assert result.accepted is True
    assert result.answer == ANSWER_TEXT
    source = result.sources[0]
    # Sections/pages come server-side from the indexed chunk, not from the model.
    assert (source.section, source.page_start, source.page_end) == ("1.1", 5, 5)
    assert gateway.calls == 1


def test_rejects_invented_source_id():
    gateway = VerdictGateway([AssertionError("не должен вызываться")])
    result = Verifier(gateway).verify(QUESTION, _draft(ids=("фабрикант:8.4",)), [_hit()])
    assert result.accepted is False
    assert "без цитат или с несуществующими" in result.reason
    assert gateway.calls == 0


def test_rejects_altered_quote():
    gateway = VerdictGateway([AssertionError("не должен вызываться")])
    result = Verifier(gateway).verify(
        QUESTION, _draft(quotes=("Расчет готовится 10 рабочих дней",)), [_hit()]
    )
    assert result.accepted is False
    assert result.reason == "цитата не найдена в исходном фрагменте"
    assert gateway.calls == 0


def test_rejects_invented_number():
    gateway = VerdictGateway([AssertionError("не должен вызываться")])
    result = Verifier(gateway).verify(QUESTION, _draft(answer="Готовится 10 рабочих дней."), [_hit()])
    assert result.accepted is False
    assert result.reason == "в ответе число, отсутствующее в цитируемых фрагментах"
    assert gateway.calls == 0


def test_rejects_on_unsupported_verdict():
    gateway = VerdictGateway([_unsupported()])
    result = Verifier(gateway).verify(QUESTION, _draft(), [_hit()])
    assert result.accepted is False
    assert result.reason == "проверяющая модель отклонила ответ"


def test_rejects_when_verifier_unreachable():
    gateway = VerdictGateway([LLMRateLimitError("429"), LLMRateLimitError("429")])
    result = Verifier(gateway).verify(QUESTION, _draft(), [_hit()])
    assert result.accepted is False
    assert result.reason == "проверка не могла быть выполнена"
    assert gateway.calls == 2  # verdict retried exactly once, then fail closed


def test_verifier_recovers_from_one_bad_verdict_payload():
    gateway = VerdictGateway([LLMInvalidResponse("мусор"), _supported()])
    result = Verifier(gateway).verify(QUESTION, _draft(), [_hit()])
    assert result.accepted is True
    assert gateway.calls == 2


def test_rejects_non_answer_draft():
    gateway = VerdictGateway([AssertionError("не должен вызываться")])
    draft = _draft(kind=INSUFFICIENT, answer="", ids=(), quotes=())
    result = Verifier(gateway).verify(QUESTION, draft, [])
    assert result.accepted is False
    assert gateway.calls == 0


def test_sources_quote_multiplicity_stays_bounded():
    """A quote only attaches to the source it actually belongs to."""
    other = _hit(chunk_id="b:2.1", text="Смета создаётся через 3 рабочих дня.")
    gateway = VerdictGateway([_supported()])
    result = Verifier(gateway).verify(QUESTION, _draft(ids=("a:1.1", "b:2.1")), [_hit(), other])
    assert result.accepted is True
    assert [ref.chunk_id for ref in result.sources] == ["a:1.1"]
