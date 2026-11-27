"""Заполняет runtime.db демонстрационными данными для «Пульса качества».

Все записи помечаются user_label='demodata' и в отчётах идут с явной плашкой
«демонстрационные данные». Ничего не отправляется наружу, LLM не вызывается.

    python -m scripts.seed_demo --days 60 --seed 42
    python -m scripts.seed_demo --reset      # удалить прежние демо-данные
"""

from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings
from backend.storage.conversations import ConversationStore
from backend.storage.database import RuntimeDatabase
from backend.storage.mail import EscalationService
from backend.storage.usage import UsageStore

DEMO_LABEL = "demodata"

# (вопрос, управление, reason_code или None для штатного ответа, ответ)
SCENARIOS = [
    ("Сколько готовится расчёт трудозатрат?", "Продажи", None,
     "Для точных оценок — 5 рабочих дней, для бюджетных — 3 (п. 1.6)."),
    ("Как быстро назначат руководителя проекта?", "Продажи", "training_need",
     "Администратора проекта назначают только на проекты без требований к квалификации (п. 2.6)."),
    ("Кто подписывает агентский договор?", "Продажи", "missing_regulation",
     "В регламентах нет подписи агентского договора — вопрос в Quality."),
    ("Когда пресейл дисквалифицируется?", "Дирекция ИБ", "training_need",
     "Если 3 рабочих дня нет данных от заказчика, пресейл дисквалифицируется (п. 1.3)."),
    ("Что входит в риск-фонд проекта?", "Дирекция ИБ", None,
     "Риск-фонд покрывает только работы до дополнительных соглашений (п. 16.4)."),
    ("Можно ли начать работы без договора?", "Дирекция ИБ", "missing_regulation",
     "Только при гарантийном письме и согласовании директора направления."),
    ("Какие сроки в п. 10.1 и 10.2.1?", "ДБРЦТ", "conflicting_regulation",
     "Пункты противоречат друг другу — решение за Quality."),
    ("Кто согласует ТКП с заказчиком?", "ДБРЦТ", "retrieval_error",
     "Ответ есть в п. 4.2: ТКП согласует SS до передачи в расчёт."),
    ("Сколько действует расчёт?", "ДБРЦТ", None,
     "Срок действия расчётов — до окончания срока действия ТКП (п. 8.2)."),
]

PRICE_INPUT_USD = 0.15 / 1_000_000
PRICE_OUTPUT_USD = 0.50 / 1_000_000
RUB_PER_USD = 90.0


def _reset(database: RuntimeDatabase) -> None:
    with database.transaction() as connection:
        ids = [row[0] for row in connection.execute(
            "SELECT id FROM conversations WHERE user_label = ?", (DEMO_LABEL,)
        )]
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        connection.execute(
            f"DELETE FROM mailbox WHERE ticket_id IN (SELECT id FROM tickets WHERE conversation_id IN ({marks}))",
            ids,
        )
        connection.execute(
            f"DELETE FROM faq WHERE ticket_id IN (SELECT id FROM tickets WHERE conversation_id IN ({marks}))",
            ids,
        )
        connection.execute(f"DELETE FROM tickets WHERE conversation_id IN ({marks})", ids)
        connection.execute(f"DELETE FROM usage_events WHERE conversation_id IN ({marks})", ids)
        connection.execute(f"DELETE FROM conversations WHERE id IN ({marks})", ids)


def main(argv: list[str] | None = None) -> int:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="Демонстрационные данные для «Пульса качества»")
    parser.add_argument("--db", default=str(settings.runtime_db))
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--reset", action="store_true", help="Удалить прежние демо-данные")
    args = parser.parse_args(argv)

    rng = random.Random(args.seed)
    database = RuntimeDatabase(args.db)
    database.ensure_schema()
    if args.reset:
        _reset(database)

    conversations = ConversationStore(database)
    escalation = EscalationService(database)
    usage = UsageStore(database)
    start = datetime.now(timezone.utc) - timedelta(days=args.days)
    stamps: list[tuple[str, str]] = []

    for question, department, reason_code, answer in SCENARIOS:
        for _ in range(rng.randint(2, 8)):
            conversation = conversations.create(DEMO_LABEL)
            conversation_time = start + timedelta(
                days=rng.randint(0, args.days - 1),
                hours=rng.randint(8, 19),
                minutes=rng.randint(0, 59),
            )
            stamps.append((conversation_time.isoformat(timespec="seconds"), conversation.id))

            conversations.add_message(conversation.id, "user", question)
            input_tokens = rng.randint(900, 2500)
            output_tokens = rng.randint(150, 500)
            cost = (input_tokens * PRICE_INPUT_USD + output_tokens * PRICE_OUTPUT_USD) * RUB_PER_USD
            usage.add(
                kind="llm",
                model=settings.ollama_model,
                prompt_tokens=input_tokens,
                completion_tokens=output_tokens,
                latency_ms=rng.randint(1200, 4200),
                cost_rub=round(cost, 4),
                conversation_id=conversation.id,
            )
            if reason_code is None:
                conversations.add_message(conversation.id, "assistant", answer)
            else:
                ticket, _ = escalation.escalate(
                    conversation.id, question, reason_code,
                    department=department, reason_code=reason_code,
                )
                if rng.random() < 0.6:
                    existing = escalation.faq.find_exact(question)
                    if existing is None:
                        escalation.record_expert_lesson(
                            ticket.id, answer, question=question,
                            document_id="demo_regulation", section="—", page=1,
                        )
                    else:
                        escalation.faq.bump_usage(existing.id)
                    usage.add(kind="faq", conversation_id=conversation.id)

    # Даты в прошлое — одним проходом, чтобы «Пульс» показывал период.
    with database.transaction() as connection:
        for stamp, conversation_id in stamps:
            connection.execute(
                "UPDATE conversations SET started_at = ? WHERE id = ?", (stamp, conversation_id)
            )
            connection.execute(
                "UPDATE messages SET created_at = ? WHERE conversation_id = ?", (stamp, conversation_id)
            )
            connection.execute(
                "UPDATE tickets SET created_at = ? WHERE conversation_id = ?", (stamp, conversation_id)
            )
            connection.execute(
                "UPDATE usage_events SET created_at = ? WHERE conversation_id = ?", (stamp, conversation_id)
            )
        connection.execute(
            "UPDATE faq SET usage_count = ABS(RANDOM()) % 15 WHERE ticket_id IN"
            " (SELECT id FROM tickets WHERE conversation_id IN"
            "  (SELECT id FROM conversations WHERE user_label = ?))",
            (DEMO_LABEL,),
        )
        connection.execute("UPDATE faq SET last_used_at = created_at WHERE usage_count > 0")

    print(f"Создано демо-диалогов: {len(stamps)} за {args.days} дней (db={args.db}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
