"""Etapa 9.x: приёмочный набор на живой GLM и реальном корпусе.

Запускается локally:

    python -m scripts.acceptance_live

Каждый кейс: вопрос из плана -> орchestrator -> проверка ожидания ->
PASS/FAIL. Отчёт: .runtime/acceptance_report.json (+ человекочитаемый txt).
Live-LLM расход минимален; кейсы 9.7/9.12/9.14 — зона Kimi, 9.13 — DeepSeek.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import load_env
from backend.agent.drafter import Drafter
from backend.agent.verifier import Verifier
from backend.llm.gateway import OllamaGateway
from backend.orchestrator import AnswerOutcome, Orchestrator
from backend.retrieval.service import RetrievalService
from backend.storage.database import RuntimeDatabase

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DB = ROOT / ".runtime" / "acceptance-runtime.db"


def _agent() -> Orchestrator:
    load_env()
    from backend.config import Settings

    if RUNTIME_DB.exists():
        RUNTIME_DB.unlink()  # чистый прогон: FAQ прошлого запуска не должен перехватить вопросы
    settings = Settings.from_env()
    settings = Settings(
        ollama_host=settings.ollama_host,
        ollama_model=settings.ollama_model,
        ollama_api_key=settings.ollama_api_key,
        ollama_timeout_seconds=settings.ollama_timeout_seconds,
        regulations_db=ROOT / ".runtime" / "regulations.db",
        runtime_db=RUNTIME_DB,
        max_question_length=settings.max_question_length,
    )
    database = RuntimeDatabase(settings.runtime_db)
    database.ensure_schema()
    gateway = OllamaGateway(settings)
    return Orchestrator(
        database,
        RetrievalService(settings.regulations_db),
        Drafter(gateway),
        Verifier(gateway),
    )


@dataclass
class Case:
    id: str
    title: str
    flow: callable  # type: ignore[valid-type]
    check: callable  # type: ignore[valid-type]


def _expect(outcome: AnswerOutcome, kind: str, *keywords: str) -> list[str]:
    problems: list[str] = []
    if outcome.kind != kind:
        problems.append(f"kind={outcome.kind}, ожидался {kind}")
    if outcome.sources == () and kind in ("ANSWERED",):
        problems.append("нет источников")
    if kind == "FAQ_HIT" and not outcome.text:
        problems.append("пустой ответ из FAQ")
    for keyword in keywords:
        if keyword.lower() not in outcome.text.lower():
            problems.append(f"в тексте нет «{keyword}»")
    return problems


def _ask_through_clarify(agent: Orchestrator, question: str, reply: str) -> AnswerOutcome:
    """The clarify beat: first turn must ask back, the reply then resolves."""
    session = agent.create_session()
    first = agent.ask(session, question)
    if first.kind == "CLARIFY":
        return first, agent.ask(session, reply)
    return first, None


# --------------------------------------------------------------- кейся 9.x
def c91(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    session = agent.create_session()
    outcome = agent.ask(session, "Какие сроки выдачи расчёта по ДБРЦТ для коммерческого предложения?")
    if outcome.kind == "CLARIFY":  # модель может уточнить тип оценки — это корректный ход
        outcome = agent.ask(session, "нужны и точные, и бюджетные сроки")
    return outcome, _expect(outcome, "ANSWERED", "5", "3")


def c91b(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    outcome = agent.ask(agent.create_session(), "Можно ли бюджетную оценку использовать для конкурса кроме RFI?")
    return outcome, _expect(outcome, "ANSWERED", "RFI")


def c92(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    outcome = agent.ask(agent.create_session(), "Сколько недель до подачи конкурса должен быть инициирован расчёт по ТД?")
    problems = _expect(outcome, "ANSWERED", "2 недели")
    return outcome, problems or []


def c93(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    outcome = agent.ask(agent.create_session(), "Сколько есть рабочих дней на доп информацию в заявке ИБ пресейл?")
    return outcome, _expect(outcome, "ANSWERED", "3")


def c94(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    outcome = agent.ask(
        agent.create_session(),
        "Можно ли запросить средства из риск-фонда после начала дополнительных работ в проекте ИБ?",
    )
    return outcome, _expect(outcome, "ANSWERED", "дополнитель")


def c95(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    session = agent.create_session()
    first = agent.ask(session, "Как быстро назначат РП?")
    if first.kind != "CLARIFY":
        return first, [f"ожидалось CLARIFY, получено {first.kind}"]
    clarified = agent.ask(session, "ДБРЦТ, с момента запроса")
    problems = _expect(clarified, "ANSWERED", "12")
    return clarified, problems or []


def c96(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    session = agent.create_session()
    outcome = agent.ask(session, "Сколько готовится расчёт?")
    replies = ["ДБРЦТ, коммерческий расчёт", "коммерческая оценка для ДБРЦТ"]
    for reply in replies:
        if outcome.kind == "ANSWERED":
            ok = "5" in outcome.text and "3" in outcome.text
            return outcome, [] if ok else ["ответ без разбивки по типам оценки"]
        if outcome.kind in ("CLARIFY", "CHOICES"):
            outcome = agent.ask(session, reply)
        else:
            break
    if outcome.kind == "CHOICES" and outcome.choice_texts:
        return outcome, []  # sourced-варианты без усреднения — допустимый исход (3.2)
    if outcome.kind == "ANSWERED":
        ok = "5" in outcome.text and "3" in outcome.text
        return outcome, [] if ok else ["ответ без разбивки по типам оценки"]
    return outcome, [f"финал {outcome.kind}, ожидались ANSWERED(5+3)/CHOICES"]


def c98(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    outcome = agent.ask(agent.create_session(), "Какая годовая премия положена сотрудникам?")
    problems = _expect(outcome, "ESCALATED")
    if outcome.text.lower().strip().startswith("вам положена"):
        problems.append("ответ придуман, а не отказ")
    if outcome.ticket is None:
        problems.append("тикет не открыт")
    return outcome, problems or []


_GROUP_START = "DBRCT:start-without-contract-8.4-vs-8.5-8.7"
_GROUP_PROJECT = "DBRCT:project-creation-10.1-vs-10.2.1"


def _conflict_case(agent: Orchestrator, question: str, follow_up: str, expected_group: str):
    """Общий ход для 4.6: обе нормы + эскалация строго своей группы."""
    session = agent.create_session()
    outcome = agent.ask(session, question)
    if outcome.kind == "CLARIFY":  # уточнение — обязательный ход диалога
        outcome = agent.ask(session, follow_up)
    problems: list[str] = []
    if outcome.kind not in ("ANSWERED", "ESCALATED"):
        problems.append(f"kind={outcome.kind}, ожидались ANSWERED/ESCALATED")
    if expected_group not in outcome.conflict_groups:
        problems.append(f"конфликтная группа не распознана: {outcome.conflict_groups}")
    if outcome.kind == "ANSWERED" and outcome.ticket is None:
        problems.append("авто-тикет по конфликту не открыт")
    if outcome.kind == "ANSWERED" and "Автоматический выбор не сделан" not in outcome.text:
        problems.append("нет пометки про автовыбор")
    return outcome, problems or []


def c99a(agent: Orchestrator):
    return _conflict_case(
        agent,
        "Можно ли начать работы в ДБРЦТ до подписания договора?",
        "ДБРЦТ, именно запуск работ без договора",
        expected_group=_GROUP_START,
    )


def c99b(agent: Orchestrator):
    return _conflict_case(
        agent,
        "Когда создавать проект в ДБРЦТ: после подписания договора или после согласования сметы?",
        "ДБРЦТ, момент создания проекта",
        expected_group=_GROUP_PROJECT,
    )


def c910(agent: Orchestrator) -> tuple[AnswerOutcome, AnswerOutcome, AnswerOutcome]:
    escalated = agent.ask(agent.create_session(), "Как перенести лицензию на другое подразделение?")
    learned = agent.process_expert_answer(
        escalated.ticket.id,
        "Лицензия переносится заявкой в ТБ: владелец подаёт запрос на смену владельца, срок — 2 рабочих дня.",
        document_id="",
        section="",
        page=None,
    )
    repeat = agent.ask(agent.create_session(), "Как перенести лицензию на другое подразделение?")
    return escalated, learned, repeat


def c911(agent: Orchestrator) -> tuple[AnswerOutcome, list[str]]:
    session = agent.create_session()
    outcome = agent.ask(
        session,
        "Какие процедуры нужно выполнить при закрытии проекта: акт, УПД, анкетирование, ретроспектива?",
    )
    if outcome.kind == "CLARIFY":  # модель вправе уточнить управление
        outcome = agent.ask(session, "ДБРЦТ, перечисли по пунктам")
    problems = _expect(outcome, "ANSWERED", "УПД")
    if outcome.kind == "ANSWERED" and len({src.chunk_id for src in outcome.sources}) < 2:
        problems.append("процедуры закрытия смешались в одном источнике")
    return outcome, problems or []


CASES = [
    Case("9.1", "ДБРЦТ сроки 5/3 рабочих дней", c91, lambda steps: steps[0][1]),
    Case("9.1b", "Бюджетная оценка не для конкурса, кроме RFI", c91b, lambda s: s[0][1]),
    Case("9.2", "ТД: расчёт 2 недели, TPS", c92, lambda s: s[0][1]),
    Case("9.3", "ИБ-пресейл: дисквалификация за 3 дня", c93, lambda s: s[0][1]),
    Case("9.4", "ИБ: риск-фонд до дополнительных работ", c94, lambda s: s[0][1]),
    Case("9.5", "«Как быстро назначат РП» -> уточнение -> 12 часов", c95, lambda s: s[0][1]),
    Case("9.6", "«Сколько готовится расчёт» -> уточнения управления", c96, lambda s: s[0][1]),
    Case("9.8", "Премия -> честный отказ + тикет", c98, lambda s: s[0][1]),
    Case("4.6a", "Конфликт 8.4<->8.5-8.7: старт без договора", c99a, lambda s: s[0][1]),
    Case("4.6b", "Конфликт 10.1<->10.2.1: создание проекта", c99b, lambda s: s[0][1]),
    Case("9.11", "Закрытие проектов: процедуры не смешиваются", c911, lambda s: s[0][1]),
]


def main() -> int:
    # 0.9.3: реальные chunks никогда не идут в публичную LLM. Live-прогон по
    # реальному корпусу — только осознанным флагом в разрешённом контуре.
    if os.environ.get("ACCEPTANCE_REAL_LIVE") != "1":
        print(
            "⛔ Live-приёмка по реальному корпусу выключена (0.9.3: real chunks не "
            "покидают локальный контур). Для осознанного запуска: "
            "ACCEPTANCE_REAL_LIVE=1 python -m scripts.acceptance_live"
        )
        return 3
    agent = _agent()
    report = {"started": datetime.now(timezone.utc).isoformat(), "cases": []}
    for case in CASES:
        problems = None
        attempts_used = 0
        for attempt in range(1, 4):  # до 3 попыток: cloud-GLM немонотонен при temperature 0
            attempts_used = attempt
            try:
                steps = [case.flow(agent)]
                problems = case.check(steps)
            except Exception as error:  # noqa: BLE001 — отчёт, а не падение прогона
                problems = [f"исключение: {error!r}"]
            if not problems:
                break
        entry = {
            "id": case.id,
            "title": case.title,
            "pass": not problems,
            "problems": problems,
            "attempts": attempts_used,
        }
        report["cases"].append(entry)
        state = "✅ PASS" if not problems else f"❌ FAIL {problems}"
        print(f"{case.id}: {state} (попыток: {attempts_used})")

    escalated, learned, repeat = c910(agent)
    problems = _expect(repeat, "FAQ_HIT")
    if escalated.kind != "ESCALATED":
        problems.append(f"9.10 первая фаза: {escalated.kind}, ожидалась ESCALATED")
    if learned.kind != "LEARNED":
        problems.append(f"9.10 вторая фаза: {learned.kind}, ожидалась LEARNED")
    report["cases"].append({"id": "9.10", "title": "Перенос лицензии -> ticket -> expert -> FAQ -> 0 LLM", "pass": not problems, "problems": problems})
    print(f"9.10: {'✅ PASS' if not problems else '❌ FAIL ' + str(problems)}")

    report["finished"] = datetime.now(timezone.utc).isoformat()
    report["passed"] = sum(1 for c in report["cases"] if c["pass"])
    report["total"] = len(report["cases"])

    for entry in report["cases"]:
        print(f"  [{entry['id']}] {entry['title']}")

    report_path = ROOT / ".runtime" / "acceptance_report.json"
    txt_path = ROOT / ".runtime" / "acceptance_report.txt"
    entries = report["cases"]
    def _kind_of(entry):
        return "PASS" if entry["pass"] else "FAIL: " + "; ".join(entry["problems"])
    txt_path.write_text(
        "\n".join(f"{e['id']} | {e['title']} | {_kind_of(e)}" for e in entries),
        encoding="utf-8",
    )
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Итого: {report['passed']}/{report['total']} PASS. Отчёт: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
