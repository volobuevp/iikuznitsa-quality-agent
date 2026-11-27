from __future__ import annotations

from pathlib import Path

import pytest

from backend.report.quality_pulse import UNKNOWN_DEPARTMENT, aggregate, to_dict, to_markdown
from backend.storage.conversations import ConversationStore
from backend.storage.database import RuntimeDatabase
from backend.storage.mail import EscalationService


@pytest.fixture()
def database(tmp_path: Path) -> RuntimeDatabase:
    db = RuntimeDatabase(tmp_path / "runtime.db")
    db.ensure_schema()
    return db


def _seed(database: RuntimeDatabase) -> None:
    conversations = ConversationStore(database)
    service = EscalationService(database)
    cases = [
        ("Вопрос про агентский договор", "Продажи", "missing_regulation"),
        ("Ещё вопрос про договор", "Продажи", "missing_regulation"),
        ("Как назначают РП?", "Дирекция ИБ", "training_need"),
        ("Вопрос без управления", "", "retrieval_error"),
    ]
    for question, department, code in cases:
        conversation = conversations.create("demo")
        ticket, _ = service.escalate(
            conversation.id, question, code, department=department, reason_code=code
        )
        if code != "retrieval_error":
            service.record_expert_lesson(ticket.id, "Ответ эксперта", question=question)


def test_aggregate_groups_by_department_and_reason(database: RuntimeDatabase) -> None:
    _seed(database)

    report = aggregate(database)

    assert (report.tickets_total, report.tickets_open, report.tickets_answered) == (4, 1, 3)
    assert report.faq_entries == 3
    pairs = {(row.department, row.reason_code, row.tickets) for row in report.rows}
    assert ("Продажи", "missing_regulation", 2) in pairs
    assert ("Дирекция ИБ", "training_need", 1) in pairs
    assert (UNKNOWN_DEPARTMENT, "retrieval_error", 1) in pairs

    actions = {rec.action: rec.tickets for rec in report.recommendations}
    assert actions["Обновить регламент"] == 2
    assert actions["Обучить подразделение"] == 1
    assert actions["Исправить поиск"] == 1


def test_markdown_marks_demo_data_explicitly(database: RuntimeDatabase) -> None:
    _seed(database)

    demo = to_markdown(aggregate(database, demo=True))
    assert "ДЕМОНСТРАЦИОННЫЕ ДАННЫЕ" in demo
    assert "Обновить регламент" in demo

    real = to_markdown(aggregate(database))
    assert "ДЕМОНСТРАЦИОННЫЕ ДАННЫЕ" not in real


def test_dict_shape_is_stable(database: RuntimeDatabase) -> None:
    _seed(database)
    payload = to_dict(aggregate(database, since="2000-01-01"))

    assert payload["tickets"] == {"total": 4, "open": 1, "answered": 3}
    assert payload["recommendations"][0]["action"] == "Обновить регламент"
    assert "rows" in payload and "usage" in payload
