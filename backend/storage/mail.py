"""Escalation to the quality service and the simulated mailbox (etapa 3.5).

No real SMTP is used: every letter is stored in ``mailbox`` with
``delivery_status = 'simulated'`` and an explicit note in its body, so the
demo never pretends a message was sent.
"""

from __future__ import annotations

import os

from backend.storage.database import RuntimeDatabase
from backend.storage.faq import FaqStore
from backend.storage.models import FaqEntry, MailboxMessage, Ticket
from backend.storage.tickets import TicketStore

QUALITY_EMAIL = os.getenv("QUALITY_EMAIL", "quality@softline.com")
DEMO_CC_EMAIL = os.getenv("DEMO_CC_EMAIL", "user@demo.local")
DEMO_FROM_EMAIL = os.getenv("DEMO_FROM_EMAIL", "navigator@demo.local")

SIMULATION_NOTE = "Тестовый режим демо: письмо не отправлено, сохранено в журнале переписки."

REASON_CODES = (
    "",
    "missing_regulation",
    "conflicting_regulation",
    "training_need",
    "retrieval_error",
)


class EscalationService:
    def __init__(self, database: RuntimeDatabase) -> None:
        self.database = database
        self.tickets = TicketStore(database)
        self.faq = FaqStore(database)

    def escalate(
        self,
        conversation_id: str,
        question: str,
        reason: str,
        *,
        department: str = "",
        reason_code: str = "",
    ) -> tuple[Ticket, MailboxMessage]:
        with self.database.transaction() as connection:
            ticket = self.tickets.open(
                conversation_id,
                question,
                reason,
                department=department,
                reason_code=reason_code,
                connection=connection,
            )
            letter = self.tickets.add_message(
                ticket_id=ticket.id,
                direction="out",
                from_addr=DEMO_FROM_EMAIL,
                to_addr=QUALITY_EMAIL,
                cc_addr=DEMO_CC_EMAIL,
                subject=f"[{ticket.number}] Вопрос вне регламентов",
                body=self._outgoing_body(ticket),
                delivery_status="simulated",
                connection=connection,
            )
        return ticket, letter

    def record_expert_answer(self, ticket_id: str, answer: str) -> MailboxMessage:
        with self.database.transaction() as connection:
            self.tickets.mark_answered(ticket_id, connection=connection)
            ticket = self.tickets.get(ticket_id)
            number = ticket.number if ticket else "Q-????"
            letter = self.tickets.add_message(
                ticket_id=ticket_id,
                direction="in",
                from_addr=QUALITY_EMAIL,
                to_addr=DEMO_FROM_EMAIL,
                cc_addr=DEMO_CC_EMAIL,
                subject=f"Re: [{number}] Вопрос вне регламентов",
                body=answer.strip() + "\n\n" + SIMULATION_NOTE,
                delivery_status="simulated",
                connection=connection,
            )
        return letter

    def record_expert_lesson(
        self,
        ticket_id: str,
        answer: str,
        *,
        question: str | None = None,
        document_id: str = "",
        section: str = "",
        page: int | None = None,
        relation: str = "supplement",
        author: str = "quality",
        reason_code: str = "",
        namespace: str = "global",
    ) -> tuple[MailboxMessage, FaqEntry]:
        """Атомарно: тикет answered, входящее письмо, запись FAQ (2.3).

        relation="conflict" не отменяет действующий регламент: запись лишь
        фиксирует расхождение и уходит на повторный анализ Quality (2.5).
        """
        if reason_code and reason_code not in REASON_CODES:
            raise ValueError(f"Неизвестная причина обращения: {reason_code}")
        if relation == "conflict" and not (document_id and section):
            raise ValueError(
                "Конфликтная запись должна ссылаться на регламент и пункт: "
                "иначе пользователь увидит неполный набор формулировок"
            )
        with self.database.transaction() as connection:
            ticket = self.tickets.get(ticket_id, connection=connection)
            if ticket is None:
                raise ValueError(f"Тикет не найден: {ticket_id}")
            self.tickets.mark_answered(ticket_id, connection=connection)
            if reason_code:
                # 3.5: причину подтверждает Quality — в той же транзакции.
                connection.execute(
                    "UPDATE tickets SET reason_code = ? WHERE id = ?", (reason_code, ticket_id)
                )
            letter = self.tickets.add_message(
                ticket_id=ticket_id,
                direction="in",
                from_addr=QUALITY_EMAIL,
                to_addr=DEMO_FROM_EMAIL,
                cc_addr=DEMO_CC_EMAIL,
                subject=f"Re: [{ticket.number}] Вопрос вне регламентов",
                body=answer.strip() + "\n\n" + SIMULATION_NOTE,
                delivery_status="simulated",
                connection=connection,
            )
            entry = self.faq.upsert(
                question or ticket.question,
                answer.strip(),
                document_id=document_id,
                section=section,
                page=page,
                ticket_id=ticket_id,
                source="expert",
                relation=relation,
                author=author,
                namespace=namespace,
                connection=connection,
            )
        return letter, entry

    @staticmethod
    def _outgoing_body(ticket: Ticket) -> str:
        return (
            f"Тикет: {ticket.number}\n"
            f"Вопрос: {ticket.question}\n\n"
            f"Причина эскалации: {ticket.reason}\n\n"
            "Просим дать ответ со ссылкой на пункт действующего регламента.\n\n"
            f"{SIMULATION_NOTE}"
        )
