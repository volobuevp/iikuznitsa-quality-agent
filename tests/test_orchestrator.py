"""Etapa 3.1–3.3, 3.6–3.7 tests: state flow, clarifications, conflicts, FAQ repeat."""

from __future__ import annotations

from backend.agent.drafter import ANSWER, AMBIGUOUS, INSUFFICIENT, DraftResult
from backend.agent.verifier import SourceRef, VerificationResult
from backend.orchestrator import (
    KIND_ANSWERED,
    KIND_CHOICES,
    KIND_CLARIFY,
    KIND_ESCALATED,
    KIND_FAQ,
    Orchestrator,
)
from backend.retrieval.service import SearchHit
from backend.storage.database import RuntimeDatabase

QUESTION = "За сколько дней готовится расчёт?"
TEXT = "Расчёт готовится 5 рабочих дней после получения ТКП."
QUOTE = "Расчёт готовится 5 рабочих дней"


def _hit(
    chunk_id: str = "doc_dbrtst:10.1",
    directorate: str = "DBRCT",
    stage: str = "project",
    section: str = "10.1",
    text: str = TEXT,
    conflict: str | None = None,
) -> SearchHit:
    return SearchHit(
        chunk_id=chunk_id,
        document_id=chunk_id.split(":")[0],
        document_title="ДБРЦТ",
        directorate=directorate,
        stage=stage,
        section=section,
        section_title="Сроки",
        text=text,
        page_start=5,
        page_end=5,
        conflict_group=conflict,
        rank=-1.0,
        score=1.0,
        match_mode="and",
    )


def _source_ref(hit: SearchHit, quote: str) -> SourceRef:
    return SourceRef(
        chunk_id=hit.chunk_id,
        document_title=hit.document_title,
        directorate=hit.directorate,
        stage=hit.stage,
        section=hit.section,
        page_start=hit.page_start,
        page_end=hit.page_end,
        quote=quote,
    )


class _FixedService:
    def __init__(self, hits) -> None:
        self.hits = tuple(hits)

    def search(self, question, **kwargs):
        return self.hits


class _Stubs:
    def __init__(self):
        self.drafter_questions = []
        self.drafts: list[DraftResult] = []
        self.verifications: list[VerificationResult] = []
        self.drafter_stub = None
        self.verifier_stub = None

    def remember_draft(self, draft: DraftResult) -> None:
        self.drafts.append(draft)

    def verifier_result(self, result):
        self.verifications.append(result)


def _orchestrator_with(stubs: _Stubs, tmp_path, hits=()):
    class _Drafter:
        def draft(self, question, given, feedback=None):
            stubs.drafter_questions.append((question, feedback))
            return stubs.drafts.pop(0)

    class _Verifier:
        def verify(self, question, draft, given):
            return stubs.verifications.pop(0)

    class _Agent(Orchestrator):
        pass

    stubs.drafter_stub = _Drafter()
    stubs.verifier_stub = _Verifier()
    database = RuntimeDatabase(tmp_path / "runtime.db")
    database.ensure_schema()  # как и у DeepSeek в test_runtime_store: идемпотентно
    agent = _Agent(database, _FixedService(hits), stubs.drafter_stub, stubs.verifier_stub)
    return agent


def session_messages(agent: Orchestrator, session):
    return agent._conversations.messages(session)


def test_direct_answer(tmp_path):
    stubs = _Stubs()
    hit = _hit(section="10.1")
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer="Расчёт готовится 5 рабочих дней.",
                    source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(
        VerificationResult(True, "Расчёт готовится 5 рабочих дней.",
                           sources=(_source_ref(hit, QUOTE),))
    )
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit,))
    session = agent.create_session()
    outcome = agent.ask(session, QUESTION)
    assert outcome.kind == KIND_ANSWERED
    assert "5 рабочих дней" in outcome.text
    assert outcome.sources[0].section == "10.1"
    messages = session_messages(agent, session)
    assert messages[-1].role == "assistant"
    assert messages[0].content == QUESTION


def test_clarify_composite_reaches_drafter(tmp_path):
    """После уточнения drafter видит исходный вопрос И ответ пользователя."""
    stubs = _Stubs()
    hit = _hit()
    stubs.remember_draft(
        DraftResult(kind=AMBIGUOUS, clarify_question="Для какого управления: ТД, ИБ или ДБРЦТ?")
    )
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer="Ответ", source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(True, "Ответ", sources=(_source_ref(hit, QUOTE),)))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit,))
    session = agent.create_session()

    agent.ask(session, "Как быстро назначат РП?")
    assert len(stubs.drafter_questions) == 1
    agent.ask(session, "в ДБРЦТ")

    second = stubs.drafter_questions[1][0]
    assert "Как быстро назначат РП?" in second  # исходный вопрос сохранён
    assert "в ДБРЦТ" in second                  # ответ пользователя передан

    # raw-ответ в истории, служебный композит в неё не попадает
    messages = session_messages(agent, session)
    assert messages[-2].content == "в ДБРЦТ"

    # счёт уточнений: только meta kind=CLARIFY, обычный ответ не тратит лимит
    assert agent._clarifications_used(session) == 1


def test_answer_does_not_burn_clarify_budget(tmp_path):
    stubs = _Stubs()
    hit = _hit()
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer="Ответ", source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(True, "Ответ", sources=(_source_ref(hit, QUOTE),)))
    stubs.remember_draft(DraftResult(kind=AMBIGUOUS, clarify_question="Для какого управления?"))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit,))
    session = agent.create_session()
    assert agent.ask(session, "За сколько готовится расчёт?").kind == "ANSWERED"
    outcome = agent.ask(session, "а по ИБ?")  # уточнение после ответа — бюджет не потрачен
    assert outcome.kind == "CLARIFY"
    assert outcome.clarifications_left == 1


def test_two_clarifications_then_choices(tmp_path):
    stubs = _Stubs()
    hit = _hit()
    stubs.remember_draft(DraftResult(kind=AMBIGUOUS, clarify_question="Для какого управления: ТД или ИБ?"))
    stubs.remember_draft(DraftResult(kind=AMBIGUOUS, clarify_question="Какой тип оценки: бюджетная?"))
    stubs.remember_draft(DraftResult(kind=AMBIGUOUS, clarify_question="Ещё вопрос?"))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit,))
    session = agent.create_session()

    first = agent.ask(session, QUESTION)
    assert first.kind == KIND_CLARIFY
    assert first.clarifications_left == 1  # two clarifications allowed (3.2)

    second = agent.ask(session, "не знаю")
    assert second.kind == KIND_CLARIFY
    assert second.clarifications_left == 0

    third = agent.ask(session, "не знаю")
    assert third.kind == KIND_CHOICES
    assert third.choice_texts
    assert session_messages(agent, session)[0].content == QUESTION


def test_insufficient_escalates_ticket_and_letter(tmp_path):
    stubs = _Stubs()
    stubs.remember_draft(DraftResult(kind=INSUFFICIENT))
    agent = _orchestrator_with(stubs, tmp_path, hits=())
    session = agent.create_session()
    outcome = agent.ask(session, "когда премия?")
    assert outcome.kind == KIND_ESCALATED
    assert outcome.ticket.number.startswith("Q-")
    mailbox = agent._escalation.tickets.mailbox()
    assert mailbox[0].delivery_status == "simulated"


def test_conflict_marks_answer_and_escalates(tmp_path):
    stubs = _Stubs()
    hit = _hit(section="10.1", conflict="DBRCT:project-creation-10.1-vs-10.2.1")
    other = _hit(chunk_id="doc_dbrtst:10.2.1", section="10.2.1",
                 text="Проект создаётся после согласования сметы.",
                 conflict="DBRCT:project-creation-10.1-vs-10.2.1")
    answer_text = "Проект создаётся в течение 1 рабочего дня; по 10.2.1 — после согласования сметы."
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer=answer_text,
                    source_ids=("doc_dbrtst:10.1", "doc_dbrtst:10.2.1"), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(True, answer_text, sources=(
        _source_ref(hit, QUOTE),
        _source_ref(other, QUOTE),
    )))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit, other))
    session = agent.create_session()
    outcome = agent.ask(session, "Когда создаётся проект?")

    assert outcome.kind == KIND_ANSWERED
    assert outcome.conflict_groups == ("DBRCT:project-creation-10.1-vs-10.2.1",)
    assert "Автоматический выбор не сделан" in outcome.text
    assert outcome.ticket is not None
    assert outcome.ticket.reason.startswith("conflict:")


def test_expert_answer_fills_faq_and_repeat_is_instant(tmp_path):
    stubs = _Stubs()
    stubs.remember_draft(DraftResult(kind=INSUFFICIENT))
    agent = _orchestrator_with(stubs, tmp_path, hits=())
    session = agent.create_session()
    escalated = agent.ask(session, "Можно ли начать работы без договора?")
    assert escalated.kind == KIND_ESCALATED

    learned = agent.process_expert_answer(
        escalated.ticket.id,
        "Можно при гарантийном письме и согласовании Директора направления.",
        document_id="doc_dbrtst",
        section="8.4",
        page=5,
    )
    assert learned.kind == "LEARNED"

    new_session = agent.create_session()
    repeat = agent.ask(new_session, "Можно ли начать работы без договора?")
    assert repeat.kind == KIND_FAQ
    assert repeat.faq_hit.source == "expert"
    # Zero LLM on the repeat: the only draft call was the very first escalation.
    assert stubs.drafter_questions == [("Можно ли начать работы без договора?", None)]


def test_faq_supplement_repeat_is_marked_quality(tmp_path):
    """2.4: повторный вопрос без LLM — с пометкой Quality и ссылкой на регламент."""
    stubs = _Stubs()
    hit = _hit()
    stubs.remember_draft(DraftResult(kind=INSUFFICIENT))
    agent = _orchestrator_with(stubs, tmp_path, hits=())
    session = agent.create_session()
    escalated = agent.ask(session, "когда премия?")
    assert escalated.kind == KIND_ESCALATED
    learned = agent.process_expert_answer(
        escalated.ticket.id, "Премия не предусмотрена.",
        document_id="doc_dbrtst", section="18", page=5,
    )
    assert learned.kind == "LEARNED"

    repeat = agent.ask(agent.create_session(), "когда премия?")
    assert repeat.kind == KIND_FAQ
    assert "[Дополнено Quality]" in repeat.text
    assert repeat.sources, "FAQ-дополнение обязано нести ссылку на регламент"
    assert repeat.sources[0].section == "18"


def test_faq_conflict_never_answered_as_expert(tmp_path):
    """2.5/4.9: conflict-запись не возвращается как обычный FAQ_HIT."""
    stubs = _Stubs()
    stubs.remember_draft(DraftResult(kind=INSUFFICIENT))
    agent = _orchestrator_with(stubs, tmp_path, hits=())
    session = agent.create_session()
    escalated = agent.ask(session, "какой срок старта без договора?")
    agent.process_expert_answer(
        escalated.ticket.id, "Норма 8.4 требует договора; норма 8.5 допускает письмо.",
        document_id="doc_dbrtst", section="8.4", page=5,
        relation="conflict", reason_code="conflicting_regulation",
    )
    new_session = agent.create_session()
    outcome = agent.ask(new_session, "какой срок старта без договора?")
    assert outcome.kind != KIND_FAQ
    assert outcome.kind == KIND_ESCALATED
    assert outcome.ticket is not None
    assert outcome.ticket.reason.startswith("conflict-recheck:")
    assert "нормой остаётся" in outcome.text
    assert "8.4" in outcome.text  # обе формулировки сохранены
    # причина обращения подтверждена Quality (3.5)
    row = agent._conversations.database.connect().execute(
        "SELECT reason_code FROM tickets WHERE id = ?", (escalated.ticket.id,)
    ).fetchone()
    assert row[0] == "conflicting_regulation"


def test_quote_rejection_gets_one_targeted_retry(tmp_path):
    """1.2: verifier отклонил цитату -> drafter повторяет с текстом ошибки, не эскалация."""
    stubs = _Stubs()
    hit = _hit()
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer="Ответ", source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(False, reason="цитата не найдена в исходном фрагменте"))
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer=QUOTE, source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(True, QUOTE, sources=(_source_ref(hit, QUOTE),)))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit,))
    session = agent.create_session()
    outcome = agent.ask(session, QUESTION)
    assert outcome.kind == KIND_ANSWERED
    assert len(stubs.drafter_questions) == 2
    feedback = stubs.drafter_questions[1][1]
    assert feedback and "дословно" in feedback


def test_consider_more_folds_into_previous_question(tmp_path):
    """1.5: «Учти ещё …» после ответа проверяется источником на базе исходного вопроса."""
    stubs = _Stubs()
    hit = _hit()
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer="Ответ", source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(True, "Ответ", sources=(_source_ref(hit, QUOTE),)))
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer=QUOTE, source_ids=("doc_dbrtst:10.1",), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(True, QUOTE, sources=(_source_ref(hit, QUOTE),)))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit,))
    session = agent.create_session()
    agent.ask(session, QUESTION)
    agent.ask(session, "Учти ещё: работа по гарантийному письму")

    composite = stubs.drafter_questions[1][0]
    assert QUESTION in composite
    assert "гарантийному письму" in composite
    assert "(дополнительное условие:" in composite


def test_cross_regulation_mix_is_rejected_to_quality(tmp_path):
    """1.8/4.8: смешение двух регламентов — fail-closed, никаких ответов наружу."""
    stubs = _Stubs()
    hit_a = _hit(chunk_id="doc_dbrtst:8.4", section="8.4")
    hit_b = _hit(chunk_id="doc_ib:10.1", section="10.1", text="ИБ: проект создаётся после сметы.")
    stubs.remember_draft(
        DraftResult(kind=ANSWER, answer="Смешанный ответ",
                    source_ids=("doc_dbrtst:8.4", "doc_ib:10.1"), quotes=(QUOTE,))
    )
    stubs.verifier_result(VerificationResult(False, reason="проверяющая модель отклонила ответ"))
    agent = _orchestrator_with(stubs, tmp_path, hits=(hit_a, hit_b))
    session = agent.create_session()
    outcome = agent.ask(session, "смешанный вопрос про ТД и ДБРЦТ")
    assert outcome.kind == KIND_ESCALATED
    assert "Смешанный" not in outcome.text
