"""Еженедельный Markdown-отчёт руководителю (3.8). Без автоотправки."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.report.quality_pulse import aggregate, to_markdown
from backend.storage.database import RuntimeDatabase
from backend.storage.faq import FaqStore


def weekly_report(database: RuntimeDatabase, *, days: int = 7, demo: bool = True) -> str:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    pulse = aggregate(database, since=since, demo=demo)
    repeats = [(entry.question, entry.usage_count) for entry in FaqStore(database).list(limit=5)]
    lines = [f"# Отчёт за {days} дней", ""]
    if demo:
        lines += ["> **ДЕМОНСТРАЦИОННЫЕ ДАННЫЕ.** Не являются результатами заказчика.", ""]
    lines += [
        f"Период с {since}. Сформировано {pulse.generated_at}. Автоотправки нет.",
        "",
        "## Главное",
        f"- Вопросов: {pulse.questions}, обращений: {pulse.tickets_total} (открыто {pulse.tickets_open}).",
        f"- Повторов без LLM: {pulse.faq_repeats}, записей в базе знаний: {pulse.faq_entries}.",
        "",
        "## Слабые зоны",
    ]
    if pulse.rows:
        for row in pulse.rows[:8]:
            lines.append(f"- {row.department}: {row.reason_label} — {row.tickets}")
    else:
        lines.append("- За период обращений не было.")
    lines += ["", "## Что делать"]
    if pulse.recommendations:
        for rec in pulse.recommendations:
            lines.append(f"- {rec.action} — {rec.tickets} обращ.")
    else:
        lines.append("- Действий не требуется.")
    if repeats:
        lines += ["", "## Частые повторы"]
        for question, times in repeats:
            lines.append(f"- {question} — {times}×")
    lines += ["", "## Стоимость", f"- Токенов LLM: {pulse.tokens}, стоимость: {pulse.cost_rub:.2f} ₽"
              + (f" (+{pulse.cost_missing_rows}: н/д)" if pulse.cost_missing_rows else "")]
    return "\n".join(lines) + "\n"


__all__ = ["weekly_report", "to_markdown"]
