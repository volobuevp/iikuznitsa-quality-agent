"""Etapa 2.5 (GLM): draft answers from retrieval hits, plus 2.8 fallbacks.

The drafter never sees the corpus directly: it receives only the SearchHit
fragments and must either answer from them, ask one clarifying question, or
declare the corpus insufficient. Retry policy lives here (etapa 2.8): one
attempt, at most one retry on any gateway error, beyond that the draft is
unavailable — the orchestrator escalates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from backend.llm.gateway import LLMError

ANSWER = "ANSWER"
AMBIGUOUS = "AMBIGUOUS"
INSUFFICIENT = "INSUFFICIENT"
_KINDS = (ANSWER, AMBIGUOUS, INSUFFICIENT)

DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["kind", "answer", "clarify_question", "source_ids", "quotes"],
    "properties": {
        "kind": {"type": "string", "enum": list(_KINDS)},
        "answer": {"type": "string"},
        "clarify_question": {"type": "string"},
        "source_ids": {"type": "array", "items": {"type": "string"}},
        "quotes": {"type": "array", "items": {"type": "string"}},
    },
}

_SYSTEM = (
    "Ты — ассистент по корпоративным регламентам проекта внедрения. "
    "Отвечай на русском, формально и кратко. Достоверность важнее полноты."
)

_HITS_LIMIT = 8


@dataclass(frozen=True)
class DraftResult:
    kind: str
    answer: str = ""
    clarify_question: str = ""
    source_ids: tuple[str, ...] = field(default_factory=tuple)
    quotes: tuple[str, ...] = field(default_factory=tuple)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0


class DraftUnavailable(RuntimeError):
    """LLM did not produce a structurally valid draft after one retry."""


def _fragment_block(hits: Sequence) -> str:
    parts = []
    for index, hit in enumerate(hits):
        header = (
            f"Фрагмент {index + 1} | id={hit.chunk_id} | "
            f"{hit.document_title} [{hit.directorate}/{hit.stage}] | "
            f"§{hit.section} стр. {hit.page_start}-{hit.page_end}"
        )
        if hit.conflict_group:
            header += f" | ВНИМАНИЕ: известное противоречие ({hit.conflict_group})"
        parts.append(f"{header}\n{hit.text}")
    return "\n\n".join(parts)


def _build_prompt(question: str, hits, feedback: str | None = None) -> str:
    block = _fragment_block(hits)
    parts = [
        "Фрагменты корпоративных регламентов:",
        block,
        "",
        f"Вопрос сотрудника: {question}",
        "",
        "Правила:",
        "1. kind=ANSWER, если хотя бы один фрагмент содержит правило, прямо отвечающее на вопрос; "
        "формулировки фрагментов могут отличаться от вопроса. Ответ 3–5 строк, только факты из фрагментов.",
        "2. kind=AMBIGUOUS, если фрагменты дают разные ответы в зависимости от недостающих данных пользователя "
        "(управление, этап, тип оценки/сделки), ИЛИ если прямого числа/срока во фрагментах нет, "
        "но похожие правила существуют. В clarify_question задай ОДИН уточняющий вопрос.",
        "3. kind=INSUFFICIENT только когда ПРЕДМЕТ вопроса отсутствует во всех фрагментах. "
        "Расплывчатая формулировка — это не INSUFFICIENT: выбери AMBIGUOUS или ответь по самому близкому правилу с источником.",
        "4. source_ids — только id использованных фрагментов из списка выше; "
        "quotes — дословные подстроки этих фрагментов, подтверждающие ответ; цитируй больше, а не меньше.",
        "5. Если управление (ТД/ИБ/ДБРЦТ) уже указано в вопросе или в уточнении — не спрашивай его повторно.",
        "6. Для запроса перечня процедур объединяй подтверждённые положения нескольких §§ выбранного управления; "
        "многосоставный ответ сам по себе не является AMBIGUOUS.",
    ]
    if feedback:
        parts.append(
            "КОНТРОЛЬНАЯ ПОМЕТКА: предыдущая попытка отклонена — "
            f"{feedback}. Повтори: цитаты — дословные подстроки фрагментов, "
            "добавь источники для каждого утверждения."
        )
    parts.append('Ответ верни строго JSON по схеме.')
    return "\n\n".join(parts)


def _sanitize(
    data: dict[str, Any],
    valid_ids: set[str],
    *,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: int = 0,
) -> DraftResult | None:
    kind = data.get("kind")
    if kind not in _KINDS:
        return None
    if kind == INSUFFICIENT:
        return DraftResult(
            kind=INSUFFICIENT,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
        )
    source_ids = tuple(sid for sid in data.get("source_ids", []) if sid in valid_ids)
    quotes = tuple(q for q in data.get("quotes", []) if isinstance(q, str) and q.strip())
    if kind == ANSWER and (not source_ids or not quotes):
        return None  # ANSWER without evidence must not exist
    return DraftResult(
        kind=kind,
        answer=(data.get("answer") or "").strip(),
        clarify_question=(data.get("clarify_question") or "").strip(),
        source_ids=source_ids,
        quotes=quotes,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        latency_ms=latency_ms,
    )


class Drafter:
    def __init__(self, gateway: Any) -> None:
        self._gateway = gateway

    def _call_json(self, prompt: str) -> LLMResult:
        return self._gateway.generate_json(
            prompt, DRAFT_SCHEMA, system=_SYSTEM, temperature=0.0
        )

    def draft(self, question: str, hits: Sequence, feedback: str | None = None) -> DraftResult:
        hits = tuple(hits)[:_HITS_LIMIT]
        if not hits:
            return DraftResult(kind=INSUFFICIENT)  # nothing to draft from, no LLM call
        prompt = _build_prompt(question, hits, feedback)
        valid_ids = {hit.chunk_id for hit in hits}
        last_error: str = ""
        for _attempt in range(2):  # initial attempt + at most one retry (etapa 2.8)
            try:
                result = self._call_json(prompt)
            except LLMError as exc:
                last_error = f"LLM недоступна: {exc}"
                continue
            sanitized = _sanitize(
                (result.data or {}),
                valid_ids,
                prompt_tokens=result.usage.prompt_tokens,
                completion_tokens=result.usage.completion_tokens,
                latency_ms=result.latency_ms,
            )
            if sanitized is not None:
                return sanitized
            last_error = "модель не дала структурно проверяемый черновик"
        raise DraftUnavailable(last_error)
