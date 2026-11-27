"""Etapa 3.8: end-to-end CLI over the real pipeline.

Runs the full chain — FAQ store, FTS retrieval, glossary, drafter/verifier on
Ollama, escalation mailbox — from the terminal:

    python -m scripts.agent_cli                                   # interactive
    python -m scripts.agent_cli --ask "За сколько готовится расчёт?"

Demo commands inside the interactive loop:

    !эксперт <ответ>   — качество отвечает на последний тикет (etapa 3.6)
    !эксперт --doc=<id> --sec=<§> --page=<n> <ответ>
    !история           — сообщения текущей сессии
    !тикет             — данные последнего тикета
    !сессия            — новая сессия (тот же вопрос -> ответ из FAQ)
    !выход             — завершение

Any unrecognised line is treated as the user's question. Fail-safety of the
pipeline (2.8): if the LLM is unreachable the orchestrator escalates instead
of showing an unverified answer.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.agent.drafter import Drafter
from backend.agent.verifier import Verifier
from backend.config import Settings, load_env
from backend.llm.gateway import OllamaGateway
from backend.orchestrator import AnswerOutcome, Orchestrator
from backend.retrieval.service import RetrievalService
from backend.storage.database import RuntimeDatabase

_KLARIFY_HINT = "Ответь на уточнение или напиши «не знаю» — покажу варианты по регламентам."


def build_components(settings: Settings | None = None) -> Orchestrator:
    """Real pipeline wiring; tests replace the gateway by monkeypatching."""
    settings = settings or _settings()
    database = RuntimeDatabase(settings.runtime_db)
    database.ensure_schema()
    gateway = OllamaGateway(settings)
    return Orchestrator(
        database,
        RetrievalService(settings.regulations_db),
        Drafter(gateway),
        Verifier(gateway),
    )


def _settings() -> Settings:
    load_env()
    return Settings.from_env()


def _print_outcome(outcome: AnswerOutcome) -> None:
    if outcome.kind == "FAQ_HIT":
        print("[Без LLM, база знаний] ✅ Подтверждено экспертом:")
        print(outcome.text)
        return
    if outcome.kind == "CLARIFY":
        print(f"❓ Уточнение: {outcome.text}")
        print(_KLARIFY_HINT)
        return
    if outcome.kind == "CHOICES":
        print(outcome.text)
        for number, variant in enumerate(outcome.choice_texts, start=1):
            print(f"  {number}. {variant}")
        print("  (выберите номер или напишите «не знаю» — перенаправлю в качество)")
        return
    if outcome.kind == "ESCALATED":
        ticket = outcome.ticket
        print(f"📤 {_print_escape(outcome.text)}")
        print(f"   Тикет: {ticket.number} ({ticket.reason}); письмо сохранено в тестовом почтовом ящике.")
        return
    if outcome.kind == "ANSWERED":
        print(f"✅ {outcome.text}")
        for source in outcome.sources:
            print(
                f"   📎 {source.document_title} [{source.directorate}/{source.stage}] "
                f"§{source.section}, стр. {source.page_start}-{source.page_end}"
            )
            print(f"      «{source.quote}»")
        return
    print(f"⚠️ {outcome.kind}: {outcome.text}")


def _print_escape(text: str) -> str:
    return text.replace("\n", " ")


def _resolve_cli(agent: Orchestrator, state: dict, line: str) -> None:
    orchestrator = agent
    if line == "!сессия":
        state["session"] = orchestrator.create_session()
        print("🆕 Новая сессия. Повторите вопрос — он придёт из базы знаний без LLM.")
        return
    if line == "!история":
        for message in orchestrator._conversations.messages(state["session"]):
            print(f"  {message.role}: {_print_escape(message.content)}")
        return
    if line == "!тикет":
        if not state["ticket_id"]:
            print("  Открытых тикетов нет.")
            return
        ticket = orchestrator._escalation.tickets.get(state["ticket_id"])
        print(f"  {ticket.number} [{ticket.status}] {ticket.question}")
        return
    if line.startswith("!эксперт"):
        _expert_flow(orchestrator, state, line)
        return
    outcome = orchestrator.ask(state["session"], line)
    if outcome.ticket is not None:
        state["ticket_id"] = outcome.ticket.id
    _print_outcome(outcome)


def _expert_flow(orchestrator: Orchestrator, state: dict, line: str) -> None:
    if not state["ticket_id"]:
        print("⚠️ Открытого тикета нет — сначала задайте вопрос вне регламентов.")
        return
    answer = line[len("!эксперт"):].strip()
    document_id, section, page = "", "", None
    while answer.startswith("--"):
        token, _, answer = answer.partition(" ")
        if token.startswith("--doc="):
            document_id = token.split("=", 1)[1]
        elif token.startswith("--sec="):
            section = token.split("=", 1)[1]
        elif token.startswith("--page="):
            try:
                page = int(token.split("=", 1)[1])
            except ValueError:
                page = None
    if not answer:
        print("⚠️ Формат: !эксперт [--doc=<id>] [--sec=<§>] [--page=<n>] <ответ эксперта>")
        return
    learned = orchestrator.process_expert_answer(
        state["ticket_id"], answer, document_id=document_id, section=section, page=page
    )
    print(f"🎓 Тикет закрыт, ответ добавлен в базу знаний (id {learned.faq_hit.id[:8]}…).")


def _interactive(agent: Orchestrator) -> int:
    state = {"session": agent.create_session(), "ticket_id": None}
    print("Агент по корпоративным регламентам. Задайте вопрос; «!помощь» — команды, «!выход» — завершить.")
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("!выход", "!quit", "!exit"):
            return 0
        if line in ("!помощь", "!help"):
            print("Вопросы — просто текстом; команды: !эксперт, !сессия, !история, !тикет, !выход")
            continue
        try:
            _resolve_cli(agent, state, line)
        except Exception as error:  # демонстрационный CLI не должен падать
            print(f"⚠️ Ошибка обработки: {error}")


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CLI агента по регламентам (etapa 3.8).")
    parser.add_argument("--ask", help="один вопрос и выход")
    parser.add_argument("--session", help="id существующей сессии для --ask")
    parser.add_argument("--json", action="store_true", help="вывод JSON для скриптов")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_env()
    args = _parse_args(argv)
    settings = _settings()
    agent = build_components(settings)

    if args.ask:
        session = args.session or agent.create_session()
        outcome = agent.ask(session, args.ask)
        if args.json:
            print(json.dumps(_outcome_json(outcome), ensure_ascii=False, indent=1))
        else:
            _print_outcome(outcome)
        return 0
    return _interactive(agent)


def _outcome_json(outcome: AnswerOutcome) -> dict:
    return {
        "kind": outcome.kind,
        "text": outcome.text,
        "sources": [
            {
                "document": s.document_title,
                "directorate": s.directorate,
                "stage": s.stage,
                "section": s.section,
                "pages": f"{s.page_start}-{s.page_end}",
                "quote": s.quote,
            }
            for s in outcome.sources
        ],
        "conflict_groups": list(outcome.conflict_groups),
        "ticket": outcome.ticket.number if outcome.ticket else None,
        "faq_hit": outcome.faq_hit.id if outcome.faq_hit else None,
    }


if __name__ == "__main__":
    raise SystemExit(main())
