"""«Пульс качества»: агрегация обращений по управлениям и причинам (3.6/3.7).

Модуль только читает runtime.db и раскладывает обращения в три управленческих
решения: обновить регламент, обучить подразделение, исправить поиск. Причина
обращения подтверждается Quality (`reason_code`), автоклассификации нет.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from backend.storage.database import RuntimeDatabase

UNKNOWN_DEPARTMENT = "Не указано"

REASON_LABELS = {
    "missing_regulation": "Ответа нет: регламент неполный",
    "conflicting_regulation": "Противоречие в регламенте",
    "training_need": "Нужно обучение подразделения",
    "retrieval_error": "Ошибка поиска, ответ в регламенте есть",
}

ACTION_BY_REASON = {
    "missing_regulation": "Обновить регламент",
    "conflicting_regulation": "Обновить регламент",
    "training_need": "Обучить подразделение",
    "retrieval_error": "Исправить поиск",
}


@dataclass(frozen=True)
class ReasonRow:
    department: str
    reason_code: str
    reason_label: str
    tickets: int


@dataclass(frozen=True)
class Recommendation:
    action: str
    tickets: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class PulseReport:
    generated_at: str
    since: str | None
    demo: bool
    conversations: int
    questions: int
    tickets_total: int
    tickets_open: int
    tickets_answered: int
    faq_entries: int
    faq_repeats: int
    llm_requests: int
    tokens: int
    cost_rub: float
    cost_missing_rows: int
    rows: tuple[ReasonRow, ...]
    top_questions: tuple[tuple[str, int], ...]
    recommendations: tuple[Recommendation, ...]


def aggregate(database: RuntimeDatabase, *, since: str | None = None, demo: bool = False) -> PulseReport:
    connection = database.connect()
    try:
        params = (since,) if since else ()

        def scalar(sql: str) -> int:
            return int(connection.execute(sql, params).fetchone()[0])

        conversations = int(
            connection.execute(
                "SELECT COUNT(*) FROM conversations"
                + (" WHERE started_at >= ?" if since else ""),
                params,
            ).fetchone()[0]
        )
        questions = scalar(
            "SELECT COUNT(*) FROM messages WHERE role = 'user'"
            + (" AND created_at >= ?" if since else "")
        )
        tickets_total = scalar(
            "SELECT COUNT(*) FROM tickets" + (" WHERE created_at >= ?" if since else "")
        )
        tickets_open = int(
            connection.execute(
                "SELECT COUNT(*) FROM tickets WHERE status = 'open'"
                + (" AND created_at >= ?" if since else ""),
                params,
            ).fetchone()[0]
        )
        tickets_answered = tickets_total - tickets_open
        faq_entries = scalar(
            "SELECT COUNT(*) FROM faq" + (" WHERE created_at >= ?" if since else "")
        )
        faq_repeats = scalar(
            "SELECT COALESCE(SUM(usage_count), 0) FROM faq"
            + (" WHERE created_at >= ?" if since else "")
        )

        usage = connection.execute(
            "SELECT COUNT(*) AS requests, COALESCE(SUM(prompt_tokens + completion_tokens), 0) AS tokens,"
            " COALESCE(SUM(cost_rub), 0) AS cost,"
            " COALESCE(SUM(CASE WHEN cost_rub IS NULL THEN 1 ELSE 0 END), 0) AS missing"
            " FROM usage_events WHERE kind = 'llm'" + (" AND created_at >= ?" if since else ""),
            params,
        ).fetchone()

        rows_sql = (
            "SELECT COALESCE(NULLIF(department, ''), ?) AS department, reason_code,"
            " COUNT(*) AS tickets FROM tickets"
            + (" WHERE created_at >= ?" if since else "")
            + " GROUP BY department, reason_code ORDER BY tickets DESC, department"
        )
        rows = tuple(
            ReasonRow(
                department=row["department"],
                reason_code=row["reason_code"] or "unknown",
                reason_label=REASON_LABELS.get(row["reason_code"], "Причина не указана"),
                tickets=int(row["tickets"]),
            )
            for row in connection.execute(rows_sql, (UNKNOWN_DEPARTMENT, *params))
        )

        top = tuple(
            (row["question"], int(row["usage_count"]))
            for row in connection.execute(
                "SELECT question, usage_count FROM faq WHERE usage_count > 0"
                " ORDER BY usage_count DESC, question LIMIT 5"
            )
        )
    finally:
        connection.close()

    return PulseReport(
        generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        since=since,
        demo=demo,
        conversations=conversations,
        questions=questions,
        tickets_total=tickets_total,
        tickets_open=tickets_open,
        tickets_answered=tickets_answered,
        faq_entries=faq_entries,
        faq_repeats=faq_repeats,
        llm_requests=int(usage["requests"]),
        tokens=int(usage["tokens"]),
        cost_rub=float(usage["cost"]),
        cost_missing_rows=int(usage["missing"]),
        rows=rows,
        top_questions=top,
        recommendations=_recommend(rows),
    )


def _recommend(rows: tuple[ReasonRow, ...]) -> tuple[Recommendation, ...]:
    buckets: dict[str, dict[str, int]] = {}
    for row in rows:
        action = ACTION_BY_REASON.get(row.reason_code)
        if not action:
            continue
        bucket = buckets.setdefault(action, {})
        bucket[row.reason_code] = bucket.get(row.reason_code, 0) + row.tickets
    ordered = sorted(buckets.items(), key=lambda item: (-sum(item[1].values()), item[0]))
    return tuple(
        Recommendation(action=action, tickets=sum(reasons.values()), reasons=tuple(reasons))
        for action, reasons in ordered
    )


def to_dict(report: PulseReport) -> dict:
    return {
        "generated_at": report.generated_at,
        "since": report.since,
        "demo": report.demo,
        "conversations": report.conversations,
        "questions": report.questions,
        "tickets": {
            "total": report.tickets_total,
            "open": report.tickets_open,
            "answered": report.tickets_answered,
        },
        "faq": {"entries": report.faq_entries, "repeats": report.faq_repeats},
        "usage": {
            "llm_requests": report.llm_requests,
            "tokens": report.tokens,
            "cost_rub": report.cost_rub,
            "cost_missing_rows": report.cost_missing_rows,
        },
        "rows": [row.__dict__ for row in report.rows],
        "top_questions": [{"question": q, "times": n} for q, n in report.top_questions],
        "recommendations": [rec.__dict__ for rec in report.recommendations],
    }


def to_markdown(report: PulseReport) -> str:
    lines: list[str] = ["# Пульс качества"]
    if report.demo:
        lines.append("")
        lines.append("> **ДЕМОНСТРАЦИОННЫЕ ДАННЫЕ.** Не являются результатами заказчика.")
    lines.append("")
    period = f"с {report.since}" if report.since else "весь период"
    lines.append(f"Период: {period}. Сформировано: {report.generated_at}.")
    lines.append("")
    lines.append(
        f"Диалогов: {report.conversations}, вопросов: {report.questions}, "
        f"обращений: {report.tickets_total} (открыто {report.tickets_open}), "
        f"подтверждённых FAQ: {report.faq_entries}, повторов без LLM: {report.faq_repeats}."
    )
    lines.append(
        f"LLM-запросов: {report.llm_requests}, токенов: {report.tokens}, "
        f"стоимость: {report.cost_rub:.2f} ₽"
        + (f" (+{report.cost_missing_rows} запросов без тарифа: н/д)" if report.cost_missing_rows else "")
    )
    lines.append("")

    if report.rows:
        lines.append("## Обращения по управлениям и причинам")
        lines.append("")
        lines.append("| Управление | Причина | Обращений |")
        lines.append("|---|---|---:|")
        for row in report.rows:
            lines.append(f"| {row.department} | {row.reason_label} | {row.tickets} |")
        lines.append("")

    if report.top_questions:
        lines.append("## Чаще всего повторяются")
        lines.append("")
        for question, times in report.top_questions:
            lines.append(f"- {question} — {times}×")
        lines.append("")

    lines.append("## Что делать")
    lines.append("")
    if report.recommendations:
        for rec in report.recommendations:
            reasons = ", ".join(REASON_LABELS.get(code, "причина не указана") for code in rec.reasons)
            lines.append(f"- **{rec.action}** — {rec.tickets} обращ. ({reasons})")
    else:
        lines.append("- Обращений с подтверждённой причиной пока нет.")
    return "\n".join(lines) + "\n"


__all__ = ["PulseReport", "aggregate", "to_dict", "to_markdown"]
