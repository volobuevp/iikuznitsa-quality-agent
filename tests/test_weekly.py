from pathlib import Path

from backend.report.weekly import weekly_report
from backend.storage.conversations import ConversationStore
from backend.storage.database import RuntimeDatabase
from backend.storage.mail import EscalationService


def test_weekly_report_sections(tmp_path: Path) -> None:
    database = RuntimeDatabase(tmp_path / "r.db")
    database.ensure_schema()
    conversation = ConversationStore(database).create()
    EscalationService(database).escalate(
        conversation.id, "Кто подписывает договор?", "missing_regulation",
        department="Продажи", reason_code="missing_regulation",
    )

    text = weekly_report(database)

    assert "Отчёт за 7 дней" in text
    assert "ДЕМОНСТРАЦИОННЫЕ ДАННЫЕ" in text
    assert "Обновить регламент" in text
    assert "Стоимость" in text
