from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import httpx
import ollama
import pytest

from backend.config import Settings
from backend.llm.gateway import (
    LLMConnectionError,
    LLMContourError,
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
        ollama_model="deepseek-v4.1-flash:cloud",
        ollama_api_key=None,
        ollama_timeout_seconds=40,
        regulations_db=Path("index-not-built.db"),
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
    assert call["model"] == "deepseek-v4.1-flash:cloud"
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


def _make_index(path: Path, corpus: str | None) -> Path:
    from backend.retrieval.schema import DDL

    connection = sqlite3.connect(path)
    connection.executescript(DDL)
    if corpus:
        connection.execute("INSERT INTO index_meta (key, value) VALUES ('corpus', ?)", (corpus,))
    connection.commit()
    connection.close()
    return path


def _cloud_settings(index: Path) -> Settings:
    return Settings(
        ollama_host="http://localhost:11434",
        ollama_model="deepseek-v4.1-flash:cloud",
        ollama_api_key=None,
        ollama_timeout_seconds=40,
        regulations_db=index,
        runtime_db=index.with_name("runtime.db"),
        max_question_length=2000,
    )


def test_real_corpus_with_public_cloud_is_refused(tmp_path: Path) -> None:
    index = _make_index(tmp_path / "real.db", "real")
    with pytest.raises(LLMContourError, match="real|реальный"):
        OllamaGateway(settings=_cloud_settings(index), client=FakeClient("{}"))


def test_legacy_index_without_marker_is_treated_as_real(tmp_path: Path) -> None:
    index = _make_index(tmp_path / "legacy.db", None)
    with pytest.raises(LLMContourError):
        OllamaGateway(settings=_cloud_settings(index), client=FakeClient("{}"))


def test_synthetic_corpus_may_use_cloud(tmp_path: Path) -> None:
    index = _make_index(tmp_path / "demo.db", "synthetic")
    gateway = OllamaGateway(settings=_cloud_settings(index), client=FakeClient('{"answer": "ok"}'))
    assert gateway.generate_json("Вопрос", SCHEMA).data == {"answer": "ok"}


def test_local_model_may_use_real_corpus(tmp_path: Path) -> None:
    index = _make_index(tmp_path / "real.db", "real")
    settings = Settings(
        ollama_host="http://localhost:11434",
        ollama_model="qwen3.5-4b",
        ollama_api_key=None,
        ollama_timeout_seconds=40,
        regulations_db=index,
        runtime_db=index.with_name("runtime.db"),
        max_question_length=2000,
    )
    OllamaGateway(settings=settings, client=FakeClient("{}"))


def test_missing_index_does_not_block_cloud(tmp_path: Path) -> None:
    settings = _cloud_settings(tmp_path / "absent.db")
    OllamaGateway(settings=settings, client=FakeClient("{}"))


@pytest.mark.live
def test_live_smoke_against_ollama(tmp_path: Path) -> None:
    if os.getenv("OLLAMA_LIVE") != "1":
        pytest.skip("Установите OLLAMA_LIVE=1 для живого smoke-теста")
    settings = _cloud_settings(_make_index(tmp_path / "demo.db", "synthetic"))
    gateway = OllamaGateway(settings=settings)
    result = gateway.generate_json(
        "Сколько дней в неделе? Верни JSON.", SCHEMA
    )
    # Облачные модели не гарантируют схему, поэтому проверяем только связность.
    assert result.data is not None
    assert result.usage.prompt_tokens > 0
    assert result.usage.completion_tokens > 0
