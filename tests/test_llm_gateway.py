from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import ollama
import pytest

from backend.config import Settings
from backend.llm.gateway import (
    LLMConnectionError,
    LLMHTTPError,
    LLMInvalidResponse,
    LLMRateLimitError,
    LLMTimeoutError,
    OllamaGateway,
)

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}


class FakeClient:
    def __init__(self, content: str | None = None, error: BaseException | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[dict] = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            message=SimpleNamespace(content=self.content),
            prompt_eval_count=11,
            eval_count=7,
            model=kwargs["model"],
        )


def _gateway(client: FakeClient) -> OllamaGateway:
    settings = Settings(
        ollama_host="http://localhost:11434",
        ollama_model="glm-5.3-flash:cloud",
        ollama_api_key=None,
        ollama_timeout_seconds=40,
        regulations_db=Path(".runtime/regulations.db"),
        runtime_db=Path(".runtime/runtime.db"),
        max_question_length=2000,
    )
    return OllamaGateway(settings=settings, client=client)


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://localhost:11434/api/chat")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


def test_generate_json_sends_schema_and_parses_answer() -> None:
    client = FakeClient('{"answer": "5 рабочих дней"}')

    result = _gateway(client).generate_json("Сколько дней?", SCHEMA, system="Только по регламенту")

    call = client.calls[0]
    assert call["format"] == SCHEMA
    assert call["options"] == {"temperature": 0.0, "seed": 0}
    assert call["model"] == "glm-5.3-flash:cloud"
    assert call["messages"][0] == {"role": "system", "content": "Только по регламенту"}
    assert result.data == {"answer": "5 рабочих дней"}
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (11, 7)
    assert result.usage.total_tokens == 18
    assert result.latency_ms >= 0


def test_generate_text_has_no_schema_and_no_parsed_data() -> None:
    client = FakeClient("просто текст")

    result = _gateway(client).generate_text("Привет")

    assert client.calls[0]["format"] is None
    assert result.data is None
    assert result.content == "просто текст"


@pytest.mark.parametrize("content", ["не json", "[]", ""])
def test_invalid_payloads_raise(content: str) -> None:
    with pytest.raises(LLMInvalidResponse):
        _gateway(FakeClient(content)).generate_json("Вопрос", SCHEMA)


def test_code_fenced_json_is_unwrapped() -> None:
    fenced = '```json\n{"answer": "7"}\n```'
    result = _gateway(FakeClient(fenced)).generate_json("Вопрос", SCHEMA)
    assert result.data == {"answer": "7"}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (httpx.ConnectError("refused"), LLMConnectionError),
        (httpx.ReadTimeout("slow"), LLMTimeoutError),
        (_status_error(429), LLMRateLimitError),
        (_status_error(500), LLMHTTPError),
        (ollama.ResponseError("model not found", 404), LLMHTTPError),
    ],
)
def test_transport_errors_are_mapped(error: BaseException, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        _gateway(FakeClient(error=error)).generate_json("Вопрос", SCHEMA)


def test_http_error_keeps_status_code() -> None:
    with pytest.raises(LLMHTTPError) as info:
        _gateway(FakeClient(error=_status_error(503))).generate_json("Вопрос", SCHEMA)
    assert info.value.status_code == 503


@pytest.mark.live
def test_live_smoke_against_ollama() -> None:
    if os.getenv("OLLAMA_LIVE") != "1":
        pytest.skip("Установите OLLAMA_LIVE=1 для живого smoke-теста")
    gateway = OllamaGateway()
    result = gateway.generate_json(
        "Сколько дней в неделе? Верни JSON.", SCHEMA
    )
    # Облачные модели не гарантируют схему, поэтому проверяем только связность.
    assert result.data is not None
    assert result.usage.prompt_tokens > 0
    assert result.usage.completion_tokens > 0
