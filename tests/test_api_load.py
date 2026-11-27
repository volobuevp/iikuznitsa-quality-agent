"""4.12: нагрузка на HTTP-поверхность без LLM.

200 mocked-запросов и burst 5–10 — на ScriptedGateway из тестов API.
Живой ограниченный вызов модели отдельно: `OLLAMA_LIVE=1 pytest -m live`.
"""

from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import server.api as api
from tests.test_agent_cli import QUESTION
from tests.test_api import client  # noqa: F401 — фикстура с mocked-оркестратором


def _relax_limits(monkeypatch) -> None:
    monkeypatch.setattr(api, "QUESTIONS_PER_MINUTE_PER_SESSION", 10_000)
    monkeypatch.setattr(api, "DAILY_LLM_BUDGET_TOKENS", 10**9)


def _new_session(client) -> str:
    response = client.post("/sessions")
    assert response.status_code == 200
    return response.json()["session_id"]


def test_200_mocked_questions_are_stable(client, monkeypatch) -> None:
    _relax_limits(monkeypatch)
    session_id = _new_session(client)

    kinds: Counter[str] = Counter()
    for _ in range(200):
        response = client.post("/questions", json={"session_id": session_id, "question": QUESTION})
        assert response.status_code == 200, response.text
        kinds[response.json()["kind"]] += 1

    assert sum(kinds.values()) == 200
    assert kinds["ANSWERED"] == 200


def test_stream_terminates_with_final_event(client, monkeypatch) -> None:
    _relax_limits(monkeypatch)
    session_id = _new_session(client)

    with client.stream(
        "POST", "/questions/stream", json={"session_id": session_id, "question": QUESTION}
    ) as response:
        lines = [line for line in response.iter_lines() if line]

    assert lines, "поток не должен быть пустым"
    first, last = lines[0], lines[-1]
    assert '"event": "received"' in first
    assert '"answered"' in last or '"error"' in last


def test_concurrent_burst_of_ten_sessions(client, monkeypatch) -> None:
    _relax_limits(monkeypatch)
    sessions = [_new_session(client) for _ in range(10)]

    def ask(session_id: str) -> int:
        return client.post(
            "/questions", json={"session_id": session_id, "question": QUESTION}
        ).status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(ask, sessions))

    assert codes == [200] * 10


def test_rate_limit_still_guards_a_session(client, monkeypatch) -> None:
    monkeypatch.setattr(api, "_QUESTION_LOGS", api.defaultdict(api.deque))
    session_id = _new_session(client)

    statuses = [
        client.post("/questions", json={"session_id": session_id, "question": QUESTION}).status_code
        for _ in range(api.QUESTIONS_PER_MINUTE_PER_SESSION + 1)
    ]

    assert statuses[-1] == 429
    assert statuses.count(200) == api.QUESTIONS_PER_MINUTE_PER_SESSION
