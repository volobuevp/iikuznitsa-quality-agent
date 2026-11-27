"""Single orchestrator: the only decision layer over retrieval/LLM/storage.

Order of states: RECEIVED -> RETRIEVED -> CLARIFYING (max 2) -> DRAFTED ->
VERIFIED -> ANSWERED / ESCALATED / CHOICES / FAILED. FAQ hits (3.7) answer
instantly with zero LLM tokens. Known ДБРЦТ conflicts (3.3) never resolve
automatically: both norms stay in the answer and a quality ticket opens.
Free-form agents are forbidden by design — this file is the only state
machine.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Sequence

from backend.agent.drafter import (
    AMBIGUOUS,
    ANSWER,
    INSUFFICIENT,
    Drafter,
    DraftResult,
    DraftUnavailable,
)
from backend.agent.verifier import SourceRef, Verifier
from backend.document.annotations import CONFLICT_GROUPS
from backend.retrieval.service import RetrievalService, SearchHit
from backend.storage.conversations import ConversationStore
from backend.storage.database import RuntimeDatabase
from backend.storage.faq import FaqStore
from backend.storage.mail import EscalationService
from backend.storage.models import FaqEntry, Ticket
from backend.storage.usage import UsageStore

MAX_CLARIFICATIONS = 2
CHOICES_LIMIT = 3

KIND_FAQ = "FAQ_HIT"
KIND_ANSWERED = "ANSWERED"
KIND_CLARIFY = "CLARIFY"
KIND_CHOICES = "CHOICES"
KIND_ESCALATED = "ESCALATED"
KIND_FAILED = "FAILED"

_REJECTION_TEXT = (
    "В регламентах ответа нет — недостоверную информацию давать не буду. "
    "Вопрос направлен в службу качества; ответ добавим в базу знаний."
)

# 3.5: закрытый перечень причин обращения, подтверждаемых Quality.
REASON_CODE_VALUES = (
    "missing_regulation",
    "conflicting_regulation",
    "training_need",
    "retrieval_error",
)
_REASON_CODE_VALUES = REASON_CODE_VALUES


@dataclass(frozen=True)
class AnswerOutcome:
    kind: str
    text: str = ""
    sources: tuple[SourceRef, ...] = field(default_factory=tuple)
    conflict_groups: tuple[str, ...] = field(default_factory=tuple)
    clarifications_left: int = 0
    ticket: Ticket | None = None
    faq_hit: FaqEntry | None = None
    choice_texts: tuple[str, ...] = field(default_factory=tuple)


class Orchestrator:
    def __init__(
        self,
        database: RuntimeDatabase,
        retrieval: RetrievalService,
        drafter: Drafter,
        verifier: Verifier,
    ) -> None:
        self._conversations = ConversationStore(database)
        self._faq = FaqStore(database)
        self._escalation = EscalationService(database)
        self._usage = UsageStore(database)
        self._retrieval = retrieval
        self._drafter = drafter
        self._verifier = verifier

    # ------------------------------------------------------------------- API
    def create_session(self, user_label: str = "demo") -> str:
        return self._conversations.create(user_label).id

    def ask(self, conversation_id: str, question: str) -> AnswerOutcome:
        faq = self._faq.find_exact(question)
        if faq is not None and faq.source == "expert" and faq.relation == "supplement":
            # 2.4: повторный вопрос без LLM, но с пометкой Quality и ссылкой на регламент.
            self._faq.bump_usage(faq.id)
            outcome = AnswerOutcome(
                kind=KIND_FAQ,
                text=f"[Дополнено Quality] {faq.answer}",
                conflict_groups=(),
                faq_hit=faq,
                sources=self._faq_sources(faq),
            )
            self._remember(conversation_id, question, outcome, outcome.text)
            return outcome
        if faq is not None and faq.relation == "conflict":
            # 2.5/4.9: противоречие не возвращается как обычный экспертный ответ —
            # обе формулировки + повторный анализ Quality, нормой остаётся регламент.
            ticket, letter = self._escalation.escalate(
                conversation_id, question, reason=f"conflict-recheck:{faq.id}"
            )
            outcome = AnswerOutcome(
                kind=KIND_ESCALATED,
                text=(
                    f"[Противоречие регламента]\n{faq.answer}\n\n"
                    "Автоматического приоритета у эксперта нет: нормой остаётся действующий "
                    "регламент, вопрос повторно направлен в Quality."
                ),
                ticket=ticket,
                faq_hit=faq,
            )
            self._remember(conversation_id, question, outcome, outcome.text)
            return outcome

        # 3.2: после уточнения drafter/verifier/тикет видят полный контекст
        # (исходный вопрос + уточнение), история пользователя хранит raw-ответ.
        effective_question = self._composite_after_clarify(conversation_id, question)
        hits = self._retrieve(effective_question)
        return self._route(conversation_id, effective_question, hits, raw_question=question)

    def _faq_sources(self, faq) -> tuple[SourceRef, ...]:
        """2.4: FAQ-дополнение указывает на регламент, к которому оно привязано."""
        if not (faq.document_id or faq.section or faq.page):
            return ()
        return (
            SourceRef(
                chunk_id=f"{faq.document_id}:{faq.section}" if faq.document_id else faq.id,
                document_title=faq.document_id or "FAQ Quality",
                directorate="",
                stage="",
                section=faq.section,
                page_start=faq.page or 0,
                page_end=faq.page or 0,
                quote=faq.answer[:200],
            ),
        )

    def process_expert_answer(
        self,
        ticket_id: str,
        expert_answer: str,
        *,
        document_id: str = "",
        section: str = "",
        page: int | None = None,
        relation: str = "supplement",
        author: str = "quality",
        reason_code: str | None = None,
    ) -> AnswerOutcome:
        """3.6/3.5: ответ эксперта атомарно закрывает тикет, пишет письмо и FAQ;
        `reason_code` здесь — подтверждение качества причины обращения."""
        ticket = self._escalation.tickets.get(ticket_id)
        if ticket is None:
            raise ValueError(f"Тикет не найден: {ticket_id}")
        letter, entry = self._escalation.record_expert_lesson(
            ticket_id,
            expert_answer,
            document_id=document_id,
            section=section,
            page=page,
            relation=relation,
            author=author,
        )
        if reason_code is not None:
            self._confirm_reason_code(ticket_id, reason_code)
        kind = "LEARNED" if relation == "supplement" else "CONFLICT_LEARNED"
        return AnswerOutcome(kind=kind, text=entry.answer, ticket=ticket, faq_hit=entry)

    def _confirm_reason_code(self, ticket_id: str, reason_code: str) -> None:
        """3.5: Quality подтверждает причину обращения тикета (UPDATE в транзакции)."""
        if reason_code and reason_code not in _REASON_CODE_VALUES:
            raise ValueError(f"Неизвестная причина обращения: {reason_code}")
        if not reason_code:
            return
        database = self._conversations.database
        with database.transaction() as connection:
            connection.execute(
                "UPDATE tickets SET reason_code = ? WHERE id = ?",
                (reason_code, ticket_id),
            )

    # ------------------------------------------------------------- internals
    def _log_llm_usage(self, draft) -> None:
        if not (draft.prompt_tokens or draft.completion_tokens or draft.latency_ms):
            return  # короткое замыкание без LLM — в экономике счётчик не трогаем
        self._usage.add(
            kind="llm",
            prompt_tokens=draft.prompt_tokens,
            completion_tokens=draft.completion_tokens,
            latency_ms=draft.latency_ms,
        )

    def _log_verifier_usage(self, verified) -> None:
        if verified.prompt_tokens or verified.completion_tokens or verified.latency_ms:
            self._usage.add(
                kind="llm",
                prompt_tokens=verified.prompt_tokens,
                completion_tokens=verified.completion_tokens,
                latency_ms=verified.latency_ms,
            )

    _CONSIDER_PREFIXES = ("учти ещё", "учтите ещё", "также учти")

    def _composite_after_clarify(self, conversation_id: str, question: str) -> str:
        """3.2/1.5: after our clarify question, fold the user's reply into the original.

        ``Вопрос (уточнение: <clarify> — <reply>)`` — so retrieval and the drafter
        see the full context, while the stored user message stays the raw reply.
        «Учти ещё …» после ответа складывается с последним вопросом пользователя.
        """
        messages = self._conversations.messages(conversation_id)
        if not messages or messages[-1].role != "assistant":
            return question
        try:
            meta = json.loads(messages[-1].meta_json or "{}")
        except json.JSONDecodeError:
            meta = {}
        previous = next((m.content for m in reversed(messages[:-1]) if m.role == "user"), "")
        lowered = question.lower().strip()
        if meta.get("kind") == KIND_ANSWERED and lowered.startswith(self._CONSIDER_PREFIXES):
            if lowered.startswith("учтите ещё"):
                addition = question[len("учтите ещё"):].strip(" :,;—-")
            elif lowered.startswith("учти ещё"):
                addition = question[len("учти ещё"):].strip(" :,;—-")
            else:
                addition = question[len("также учти"):].strip(" :,;—-")
            if previous and addition:
                # 1.5: дополнительное условие проверяется источником так же строго.
                return f"{previous} (дополнительное условие: {addition})"
        if meta.get("kind") != KIND_CLARIFY:
            return question
        if not previous:
            return question
        return f"{previous} (уточнение: {messages[-1].content} — {question})"

    def _retrieve(self, question: str) -> tuple[SearchHit, ...]:
        hits = self._retrieval.search(question)
        if hits:
            return hits
        from backend.agent.glossary import augment_query

        augmented = augment_query(question)
        if augmented and augmented != question:
            hits = self._retrieval.search(augmented)
        return hits

    def _route(
        self,
        conversation_id: str,
        question: str,
        hits: Sequence[SearchHit],
        raw_question: str | None = None,
    ) -> AnswerOutcome:
        raw_question = raw_question or question
        try:
            draft = self._drafter.draft(question, hits)
        except DraftUnavailable:
            return self._escalate(
                conversation_id, question, reason="llm_unavailable", raw_question=raw_question
            )
        self._log_llm_usage(draft)

        if draft.kind == INSUFFICIENT and hits:
            # 2.3 fallback: one retry with glossary-expanded search before giving up.
            from backend.agent.glossary import augment_query

            augmented = augment_query(question)
            if augmented and augmented != question:
                retry_hits = self._retrieval.search(augmented)
                if retry_hits and any(h.chunk_id not in {x.chunk_id for x in hits} for h in retry_hits):
                    try:
                        draft = self._drafter.draft(augmented, retry_hits)
                    except DraftUnavailable:
                        draft = DraftResult(kind=INSUFFICIENT)
                    else:
                        self._log_llm_usage(draft)
                        if draft.kind != INSUFFICIENT:
                            hits = tuple(retry_hits)

        if draft.kind == INSUFFICIENT:
            return self._escalate(
                conversation_id, question, reason="no_regulation_match", raw_question=raw_question
            )
        if draft.kind == AMBIGUOUS:
            used = self._clarifications_used(conversation_id)
            if used >= MAX_CLARIFICATIONS:
                return self._choices(conversation_id, raw_question, question, hits)
            outcome = AnswerOutcome(
                kind=KIND_CLARIFY,
                text=draft.clarify_question,
                clarifications_left=MAX_CLARIFICATIONS - used - 1,
            )
            self._remember(conversation_id, raw_question, outcome, outcome.text)
            return outcome

        verified = self._verifier.verify(question, draft, hits)
        self._log_verifier_usage(verified)
        if not verified.accepted and verified.reason == "цитата не найдена в исходном фрагменте":
            # 1.2: один предметный retry с текстом ошибки; повторный сбой -> эскалация.
            try:
                draft = self._drafter.draft(
                    question, hits, feedback="цитаты не совпали дословно с фрагментами"
                )
            except DraftUnavailable:
                draft = DraftResult(kind=INSUFFICIENT)
            else:
                self._log_llm_usage(draft)
                verified = self._verifier.verify(question, draft, hits)
                self._log_verifier_usage(verified)
        if not verified.accepted:
            return self._escalate(
                conversation_id, question, reason=verified.reason or "verification_failed",
                raw_question=raw_question,
            )

        groups = self._conflict_groups(verified.sources)
        text = verified.answer
        if groups:
            text = f"{text}\n\n{_conflict_notice(groups)}"
            ticket = self._escalation.escalate(
                conversation_id, question, reason="conflict:" + ";".join(groups)
            )[0]
            outcome = AnswerOutcome(
                kind=KIND_ANSWERED,
                text=text,
                sources=verified.sources,
                conflict_groups=groups,
                ticket=ticket,
            )
            self._remember(conversation_id, raw_question, outcome, text)
            return outcome

        outcome = AnswerOutcome(
            kind=KIND_ANSWERED, text=text, sources=verified.sources, conflict_groups=()
        )
        self._remember(conversation_id, raw_question, outcome, text)
        return outcome

    def _choices(
        self, conversation_id: str, raw_question: str, question: str, hits: Sequence[SearchHit]
    ) -> AnswerOutcome:
        """Two clarifications exhausted: sourced variants, no averaging, no invention."""
        del question  # варианты уже подобраны retrieval'ом по композиту
        chosen = tuple(hits)[:CHOICES_LIMIT]
        variants = [
            (f"{hit.document_title} [{hit.directorate}/{hit.stage}] "
             f"§{hit.section}, стр. {hit.page_start}-{hit.page_end}: {hit.text}")
            for hit in chosen
        ]
        text = "Однозначно ответить не смог. Варианты по регламентам — уточните применимый:"
        outcome = AnswerOutcome(
            kind=KIND_CHOICES, text=text, choice_texts=tuple(variants)
        )
        self._remember(conversation_id, raw_question, outcome, text)
        return outcome

    def _escalate(
        self, conversation_id: str, question: str, reason: str, raw_question: str | None = None
    ) -> AnswerOutcome:
        raw_question = raw_question or question
        ticket, letter = self._escalation.escalate(conversation_id, question, reason=reason)
        outcome = AnswerOutcome(kind=KIND_ESCALATED, text=_REJECTION_TEXT, ticket=ticket)
        self._remember(conversation_id, raw_question, outcome, _REJECTION_TEXT)
        return outcome

    def _remember(
        self, conversation_id: str, question: str, outcome: AnswerOutcome, text: str
    ) -> None:
        self._conversations.add_message(conversation_id, "user", question)
        meta = {
            "kind": outcome.kind,
            "conflict_groups": list(outcome.conflict_groups),
            "faq_id": outcome.faq_hit.id if outcome.faq_hit else None,
            "ticket_number": outcome.ticket.number if outcome.ticket else None,
        }
        self._conversations.add_message(conversation_id, "assistant", text, meta_json=json.dumps(meta))

    def _clarifications_used(self, conversation_id: str) -> int:
        count = 0
        for message in self._conversations.messages(conversation_id):
            if message.role != "assistant":
                continue
            try:
                meta = json.loads(message.meta_json or "{}")
            except json.JSONDecodeError:
                continue
            if meta.get("kind") == KIND_CLARIFY:
                count += 1
        return count

    def _conflict_groups(self, sources: Sequence[SourceRef]) -> tuple[str, ...]:
        groups: set[str] = set()
        for ref in sources:
            for group in CONFLICT_GROUPS:
                if group.directorate == ref.directorate and ref.section in group.sections:
                    groups.add(group.group_id)
        return tuple(sorted(groups))


def _conflict_notice(groups: tuple[str, ...]) -> str:
    notes = [group.topic for group in CONFLICT_GROUPS if group.group_id in groups]
    joined = "; ".join(notes) if notes else ", ".join(groups)
    return (
        "Внимание: разделы в противоречии друг с другом "
        f"({joined}). Автоматический выбор не сделан — вопрос передан в службу качества."
    )
