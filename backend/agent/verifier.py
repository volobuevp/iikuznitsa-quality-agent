"""Etapa 2.6 (GLM): fail-closed verification before any text reaches the user.

Deterministic gate first (sources are among the fragments the drafter saw,
quotes are exact substrings, all numbers in the answer occur in the cited
fragments), then an independent LLM verdict ``SUPPORTED/UNSUPPORTED``. Any
failure, including a failed verdict call, rejects the answer: unverified text
is never shown (etapa 2.8). Sections and pages are attached server-side from
the indexed chunks, never taken from the model's answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence


from backend.agent.drafter import ANSWER, DraftResult
from backend.llm.gateway import LLMError

VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["verdict", "reason"],
    "properties": {
        "verdict": {"type": "string", "enum": ["SUPPORTED", "UNSUPPORTED"]},
        "reason": {"type": "string"},
    },
}

_VERDICT_INSTRUCTION = (
    "Ты — строгая проверяющая модель. Суди только по текстам фрагментов ниже. "
    "Числа и страницы уже проверены программно. "
    "SUPPORTED, если каждое утверждение ответа прямо следует из текста фрагментов. "
    "UNSUPPORTED, если ответ приписывает фрагментам документ/управление/роль/условие, "
    "которых в их тексте нет, обобщает или добавляет правило, срок, число. "
    "Объясни кратко в reason."
)

_NO_EVIDENCE = "ответ без цитат или с несуществующими источниками"
_QUOTE_NOT_EXACT = "цитата не найдена в исходном фрагменте"
_NUMBER_MISMATCH = "в ответе число, отсутствующее в цитируемых фрагментах"
_LLM_UNSUPPORTED = "проверяющая модель отклонила ответ"
_VERIFIER_FAILED = "проверка не могла быть выполнена"

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_WS = re.compile(r"\s+")


def _collapse(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _numbers(text: str) -> set[str]:
    return {match.group(0).replace(",", ".") for match in _NUMBER.finditer(text)}


@dataclass(frozen=True)
class SourceRef:
    chunk_id: str
    document_title: str
    directorate: str
    stage: str
    section: str
    page_start: int
    page_end: int
    quote: str


@dataclass(frozen=True)
class VerificationResult:
    accepted: bool
    answer: str = ""
    sources: tuple[SourceRef, ...] = field(default_factory=tuple)
    reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    used_llm: bool = False


class Verifier:
    def __init__(self, gateway: Any) -> None:
        self._gateway = gateway

    def _sources_for(self, by_id, source_ids, quotes, cited) -> tuple[SourceRef, ...]:
        return tuple(
            SourceRef(
                chunk_id=by_id[sid].chunk_id,
                document_title=by_id[sid].document_title,
                directorate=by_id[sid].directorate,
                stage=by_id[sid].stage,
                section=by_id[sid].section,
                page_start=by_id[sid].page_start,
                page_end=by_id[sid].page_end,
                quote=quote,
            )
            for sid in source_ids
            for quote in quotes
            if _collapse(quote) in cited[sid]
        )

    def verify(self, question: str, draft: DraftResult, hits: Sequence) -> VerificationResult:
        if draft.kind != ANSWER:
            return VerificationResult(False, reason="черновик не содержит ответа")
        if not draft.source_ids or not draft.quotes:
            return VerificationResult(False, reason=_NO_EVIDENCE)

        by_id = {hit.chunk_id: hit for hit in hits}
        unknown = [sid for sid in draft.source_ids if sid not in by_id]
        if unknown:
            return VerificationResult(False, reason=_NO_EVIDENCE)

        cited = {sid: _collapse(by_id[sid].text) for sid in draft.source_ids}
        for quote in draft.quotes:
            if not any(_collapse(quote) in collapsed for collapsed in cited.values()):
                return VerificationResult(False, reason=_QUOTE_NOT_EXACT)

        evidence_numbers: set[str] = set()
        for collapsed in cited.values():
            evidence_numbers |= _numbers(collapsed)
        if _numbers(draft.answer) - evidence_numbers:
            return VerificationResult(False, reason=_NUMBER_MISMATCH)

        # 1.3: LLM-verdict только при неоднозначном исходе. Если ответ целиком
        # дословно содержится в одном из процитированных фрагментов —
        # детерминированный accept без второго вызова модели (цель 5–10 с).
        answer_collapsed = _collapse(draft.answer)
        if any(answer_collapsed in collapsed for collapsed in cited.values()):
            return VerificationResult(
                True,
                answer=draft.answer,
                sources=self._sources_for(by_id, draft.source_ids, draft.quotes, cited),
                used_llm=False,
            )

        verdict, usage, latency_ms = self._verdict(question, draft, hits)
        if verdict is None:
            return VerificationResult(False, reason=_VERIFIER_FAILED)
        usage_kwargs = {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "latency_ms": latency_ms,
        }
        if verdict["verdict"] != "SUPPORTED":
            return VerificationResult(False, reason=_LLM_UNSUPPORTED, **usage_kwargs)

        sources = self._sources_for(by_id, draft.source_ids, draft.quotes, cited)
        return VerificationResult(True, answer=draft.answer, sources=sources, used_llm=True, **usage_kwargs)

    def _verdict(self, question: str, draft: DraftResult, hits=None):
        by_id = {hit.chunk_id: hit for hit in (hits or ())}
        fragments = "\n\n".join(
            f"Фрагмент {sid}:\n{by_id[sid].text}" for sid in draft.source_ids if sid in by_id
        ) or "Цитаты из регламентов:\n" + "\n".join(f"- {q}" for q in draft.quotes)
        prompt = "\n\n".join(
            (
                f"Вопрос: {question}",
                f"Ответ: {draft.answer}",
                "Фрагменты регламентов, на которые ссылается ответ:",
                fragments,
                'Верни JSON: {"verdict": "SUPPORTED" или "UNSUPPORTED", "reason": "..."}',
            )
        )
        from backend.llm.gateway import LLMUsage

        empty = LLMUsage(0, 0)
        best_usage, best_latency = empty, 0
        for _ in range(2):  # initial attempt + exactly one retry (etapa 2.8)
            try:
                result = self._gateway.generate_json(
                    prompt, VERDICT_SCHEMA, system=_VERDICT_INSTRUCTION, temperature=0.0
                )
            except LLMError:
                continue
            best_usage, best_latency = result.usage, result.latency_ms
            if result.data and result.data.get("verdict") in ("SUPPORTED", "UNSUPPORTED"):
                return result.data, best_usage, best_latency
        return None, best_usage, best_latency
