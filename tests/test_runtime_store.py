from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from backend.storage.conversations import ConversationStore
from backend.storage.database import RuntimeDatabase
from backend.storage.faq import FaqStore
from backend.storage.mail import SIMULATION_NOTE, EscalationService
from backend.storage.runtime_schema import SCHEMA_VERSION
from backend.storage.usage import UsageStore


@pytest.fixture()
def database(tmp_path: Path) -> RuntimeDatabase:
    db = RuntimeDatabase(tmp_path / "runtime.db")
    db.ensure_schema()
    return db


def test_schema_is_created_once(database: RuntimeDatabase) -> None:
    database.ensure_schema()  # идемпотентно
    connection = database.connect()
    try:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()
    assert {"conversations", "messages", "tickets", "mailbox", "faq", "usage_events"} <= tables


def test_conversation_and_messages_roundtrip(database: RuntimeDatabase) -> None:
    store = ConversationStore(database)
    conversation = store.create("demo")

    store.add_message(conversation.id, "user", "Сколько готовится расчёт?")
    store.add_message(conversation.id, "assistant", "Ответ по п. 2.6", '{"stage": "ANSWERED"}')

    assert store.get(conversation.id).status == "active"
    roles = [m.role for m in store.messages(conversation.id)]
    assert roles == ["user", "assistant"]
    assert store.messages(conversation.id)[1].meta_json == '{"stage": "ANSWERED"}'


def test_ticket_numbering_and_status(database: RuntimeDatabase) -> None:
    conversations = ConversationStore(database)
    conversation = conversations.create()
    service = EscalationService(database)

    first, letter = service.escalate(conversation.id, "Вопрос вне регламента", "нет в индексе")
    second, _ = service.escalate(conversation.id, "Второй вопрос", "нет в индексе")

    assert (first.number, second.number) == ("Q-0001", "Q-0002")
    assert first.status == "open"
    assert letter.to_addr == "quality@softline.com"
    assert letter.cc_addr == "user@demo.local"
    assert letter.delivery_status == "simulated"
    assert "Q-0001" in letter.subject and "Q-0001" in letter.body
    assert SIMULATION_NOTE in letter.body


def test_expert_answer_marks_ticket_answered(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(conversation.id, "Как перенести лицензию?", "нет в индексе")

    letter = service.record_expert_answer(ticket.id, "Перенос — по п. 12.3.")

    assert letter.direction == "in"
    assert "Перенос — по п. 12.3." in letter.body
    answered = service.tickets.get(ticket.id)
    assert answered.status == "answered" and answered.answered_at
    assert len(service.tickets.mailbox()) == 2


def test_faq_exact_match_is_normalized(database: RuntimeDatabase) -> None:
    store = FaqStore(database)
    entry = store.save("Как перенести ЛИЦЕНЗИЮ?", "По п. 12.3 после согласования.")

    found = store.find_exact("как перенести лицензию")
    assert found.id == entry.id
    store.bump_usage(entry.id)
    assert store.find_exact("как перенести лицензию").usage_count == 1
    assert store.find_exact("как перенести лицензию").last_used_at


def test_faq_search_uses_stems(database: RuntimeDatabase) -> None:
    store = FaqStore(database)
    store.save("Как перенести лицензию на другого клиента?", "По п. 12.3.")

    hits = store.search("перенести лицензию")
    assert [h.question for h in hits] == ["Как перенести лицензию на другого клиента?"]


def test_transaction_rolls_back(database: RuntimeDatabase) -> None:
    conversation_id = ConversationStore(database).create().id
    with pytest.raises(RuntimeError):
        with database.transaction() as connection:
            connection.execute(
                "INSERT INTO tickets (id, number, conversation_id, question, created_at)"
                " VALUES ('x', 'Q-9999', ?, 'q', 'now')",
                (conversation_id,),
            )
            raise RuntimeError("boom")

    connection = database.connect()
    try:
        assert connection.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0
    finally:
        connection.close()


def test_usage_summary_keeps_unknown_cost_as_missing(database: RuntimeDatabase) -> None:
    store = UsageStore(database)
    store.add(kind="llm", model="glm", prompt_tokens=100, completion_tokens=20, cost_rub=0.5)
    store.add(kind="llm", model="glm", prompt_tokens=50, completion_tokens=10, cost_rub=None)
    store.add(kind="faq", cost_rub=None)

    summary = store.summary()
    assert summary.requests == 2
    assert summary.prompt_tokens == 150 and summary.completion_tokens == 30
    assert summary.cost_rub == 0.5
    assert summary.cost_missing_rows == 1


def test_v1_database_is_migrated_with_defaults(tmp_path: Path) -> None:
    db_path = tmp_path / "old.db"
    connection = sqlite3.connect(db_path)
    connection.executescript(
        """
        CREATE TABLE faq (
            id TEXT PRIMARY KEY, question TEXT NOT NULL, question_norm TEXT NOT NULL,
            answer TEXT NOT NULL, document_id TEXT NOT NULL DEFAULT '',
            section TEXT NOT NULL DEFAULT '', page INTEGER,
            source TEXT NOT NULL DEFAULT 'expert', ticket_id TEXT,
            usage_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
            last_used_at TEXT
        );
        CREATE TABLE tickets (
            id TEXT PRIMARY KEY, number TEXT NOT NULL UNIQUE, conversation_id TEXT NOT NULL,
            question TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, answered_at TEXT
        );
        INSERT INTO faq (id, question, question_norm, answer, created_at)
        VALUES ('f1', 'Старый вопрос', 'старый вопрос', 'Старый ответ', 'now');
        PRAGMA user_version = 1;
        """
    )
    connection.commit()
    connection.close()

    database = RuntimeDatabase(db_path)
    database.ensure_schema()

    entry = FaqStore(database).find_exact("старый вопрос")
    assert entry is not None
    assert (entry.relation, entry.author) == ("supplement", "quality")
    check = database.connect()
    try:
        assert check.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    finally:
        check.close()


def test_expert_lesson_is_saved_atomically(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(conversation.id, "Как перенести лицензию?", "нет в индексе")

    letter, entry = service.record_expert_lesson(
        ticket.id,
        "Перенос — по п. 12.3, с письменным согласованием.",
        question="Как перенести лицензию?",
        document_id="proektnaya_deyatelnost_dbrct",
        section="12.3",
        page=7,
    )

    assert letter.direction == "in"
    assert service.tickets.get(ticket.id).status == "answered"
    assert (entry.relation, entry.author, entry.ticket_id) == ("supplement", "quality", ticket.id)
    assert (entry.document_id, entry.section, entry.page) == ("proektnaya_deyatelnost_dbrct", "12.3", 7)
    repeat = FaqStore(database).find_exact("как перенести лицензию")
    assert repeat.id == entry.id and repeat.answer.startswith("Перенос")


def test_invalid_relation_rolls_back_everything(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(conversation.id, "Вопрос", "нет в индексе")

    with pytest.raises(ValueError):
        service.record_expert_lesson(ticket.id, "Ответ", relation="invented")

    assert service.tickets.get(ticket.id).status == "open"
    assert len(service.tickets.mailbox()) == 1  # только исходящее
    assert FaqStore(database).list() == ()


def test_conflict_lesson_keeps_regulation_as_norm(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(conversation.id, "Разные сроки?", "противоречие")

    _, entry = service.record_expert_lesson(
        ticket.id,
        "В п. 10.1 и 10.2.1 сроки расходятся.",
        relation="conflict",
        document_id="proektnaya_deyatelnost_dbrct",
        section="10.1",
    )

    assert entry.relation == "conflict"
    assert FaqStore(database).find_exact("разные сроки").relation == "conflict"


def test_repeat_expert_answer_updates_faq_and_keeps_repeats(database: RuntimeDatabase) -> None:
    conversations = ConversationStore(database)
    service = EscalationService(database)
    store = FaqStore(database)

    first_ticket, _ = service.escalate(conversations.create().id, "Как перенести лицензию?", "нет")
    _, first = service.record_expert_lesson(first_ticket.id, "Первый ответ", question="Как перенести лицензию?")
    store.bump_usage(first.id)
    store.bump_usage(first.id)

    second_ticket, _ = service.escalate(conversations.create().id, "Как перенести лицензию?", "нет")
    _, second = service.record_expert_lesson(
        second_ticket.id, "Уточнённый ответ", question="как перенести лицензию"
    )

    entry = store.find_exact("Как перенести лицензию?")
    assert entry.id == first.id
    assert entry.answer == "Уточнённый ответ"
    assert entry.usage_count == 2
    assert entry.ticket_id == second_ticket.id


def test_faq_namespaces_are_isolated(database: RuntimeDatabase) -> None:
    store = FaqStore(database)
    first = store.save("Вопрос про лицензию", "Сессионный ответ", namespace="session-a")
    store.save("Вопрос про лицензию", "Другой ответ", namespace="session-b")

    assert store.find_exact("Вопрос про лицензию", namespace="session-a").answer == "Сессионный ответ"
    assert store.find_exact("Вопрос про лицензию", namespace="session-b").answer == "Другой ответ"
    assert store.find_exact("Вопрос про лицензию", namespace="global") is None

    updated = store.upsert(
        "Вопрос про лицензию", "Уточнено в A", namespace="session-a"
    )
    assert updated.id == first.id
    assert store.find_exact("Вопрос про лицензию", namespace="session-b").answer == "Другой ответ"


def test_expert_lesson_confirms_reason_code(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(
        conversation.id, "Сколько готовится расчёт?", "нет в индексе",
        department="Продажи", reason_code="missing_regulation",
    )

    service.record_expert_lesson(ticket.id, "5 рабочих дней", reason_code="training_need")

    assert service.tickets.get(ticket.id).reason_code == "training_need"


def test_unknown_reason_code_rolls_back_lesson(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(conversation.id, "Вопрос", "нет в индексе")

    with pytest.raises(ValueError):
        service.record_expert_lesson(ticket.id, "Ответ", reason_code="invented")

    assert service.tickets.get(ticket.id).status == "open"
    assert len(service.tickets.mailbox()) == 1
    assert FaqStore(database).list() == ()


def test_conflict_without_source_rolls_back(database: RuntimeDatabase) -> None:
    conversation = ConversationStore(database).create()
    service = EscalationService(database)
    ticket, _ = service.escalate(conversation.id, "Противоречие?", "conflicting_regulation")

    with pytest.raises(ValueError):
        service.record_expert_lesson(ticket.id, "Только одна формулировка", relation="conflict")

    assert service.tickets.get(ticket.id).status == "open"
    assert FaqStore(database).list() == ()
