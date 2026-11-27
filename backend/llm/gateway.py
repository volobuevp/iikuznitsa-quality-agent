"""Single gateway to Ollama for the whole product.

One client, one model (``Settings.ollama_model``), temperature 0 and an
optional JSON Schema passed as ``format`` so the model answers structurally.
Errors are mapped to a small exception hierarchy; recovery and retry policy
belong to the calling layer (etapa 2.8), not here.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import ollama

from backend.config import Settings
from backend.retrieval.regulations_repository import RegulationsRepository


class LLMError(RuntimeError):
    kind = "llm_error"


class LLMConnectionError(LLMError):
    kind = "connection"


class LLMTimeoutError(LLMError):
    kind = "timeout"


class LLMRateLimitError(LLMError):
    kind = "rate_limit"


class LLMHTTPError(LLMError):
    kind = "http"

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMInvalidResponse(LLMError):
    kind = "invalid_response"


class LLMContourError(LLMError):
    """Нарушение контура: реальный корпус уходит в публичное облако."""


@dataclass(frozen=True)
class LLMUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class LLMResult:
    content: str
    data: dict[str, Any] | None
    usage: LLMUsage
    latency_ms: int
    model: str


def is_public_cloud(settings: Settings) -> bool:
    host = settings.ollama_host.lower()
    return (
        bool(settings.ollama_api_key)
        or "ollama.com" in host
        or settings.ollama_model.lower().endswith(":cloud")
    )


def assert_contour(settings: Settings) -> None:
    """Реальный corpus в публичное облако не уходит никогда (0.9.3).

    Проверка fail-closed: старый индекс без метки корпуса считается реальным.
    Отсутствие индекса не запрещает вызов — отправлять нечего.
    """
    if not is_public_cloud(settings):
        return
    index = Path(settings.regulations_db)
    if not index.exists():
        return
    corpus = RegulationsRepository(index).corpus_mode()
    if corpus != "synthetic":
        raise LLMContourError(
            "Запрещено: реальный корпус регламентов нельзя отправлять в публичное "
            f"облако ({settings.ollama_host}, модель {settings.ollama_model}). "
            "Соберите синтетический демо-индекс (build_index --corpus synthetic) "
            "или подключите локальную модель."
        )


class OllamaGateway:
    def __init__(self, settings: Settings | None = None, client: Any | None = None) -> None:
        self.settings = settings or Settings.from_env()
        assert_contour(self.settings)
        self._client = client or self._build_client()

    def _build_client(self) -> ollama.Client:
        headers = {}
        if self.settings.ollama_api_key:
            headers["Authorization"] = f"Bearer {self.settings.ollama_api_key}"
        return ollama.Client(
            host=self.settings.ollama_host,
            headers=headers or None,
            timeout=self.settings.ollama_timeout_seconds,
        )

    # ------------------------------------------------------------------ calls
    def generate_json(
        self,
        prompt: str,
        schema: dict[str, Any],
        *,
        system: str | None = None,
        temperature: float = 0.0,
    ) -> LLMResult:
        """Asks the model for a JSON object matching ``schema``."""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self._chat(messages, schema, temperature)

    def generate_text(
        self, prompt: str, *, system: str | None = None, temperature: float = 0.0
    ) -> LLMResult:
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return self._chat(messages, None, temperature)

    # -------------------------------------------------------------- internals
    def _chat(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any] | None,
        temperature: float,
    ) -> LLMResult:
        options = {"temperature": temperature, "seed": 0}
        started = time.perf_counter()
        try:
            response = self._client.chat(
                model=self.settings.ollama_model,
                messages=messages,
                format=schema,
                options=options,
                stream=False,
            )
        except ollama.ResponseError as exc:
            raise LLMHTTPError(str(exc), getattr(exc, "status_code", None)) from exc
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(f"Ollama не ответил за {self.settings.ollama_timeout_seconds} с") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 429:
                raise LLMRateLimitError("Ollama вернул 429 (превышен лимит запросов)") from exc
            raise LLMHTTPError(f"Ollama вернул HTTP {status}", status) from exc
        except httpx.HTTPError as exc:
            raise LLMConnectionError(f"Нет связи с Ollama: {exc}") from exc
        latency_ms = int((time.perf_counter() - started) * 1000)

        content = (response.message.content or "").strip()
        if not content:
            raise LLMInvalidResponse("Ollama вернул пустой ответ")
        data = None
        if schema is not None:
            payload = _strip_code_fence(content)
            try:
                data = json.loads(payload)
            except json.JSONDecodeError as exc:
                raise LLMInvalidResponse(f"Ответ не является JSON: {content[:200]!r}") from exc
            if not isinstance(data, dict):
                raise LLMInvalidResponse("Ответ должен быть JSON-объектом")

        return LLMResult(
            content=content,
            data=data,
            usage=LLMUsage(
                prompt_tokens=int(getattr(response, "prompt_eval_count", 0) or 0),
                completion_tokens=int(getattr(response, "eval_count", 0) or 0),
            ),
            latency_ms=latency_ms,
            model=getattr(response, "model", None) or self.settings.ollama_model,
        )


def _strip_code_fence(text: str) -> str:
    """Cloud models sometimes wrap JSON in ```json fences despite ``format``."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    body = stripped[3:]
    if body.lower().startswith("json"):
        body = body[4:]
    if body.rstrip().endswith("```"):
        body = body.rstrip()[:-3]
    return body.strip()


__all__ = [
    "LLMConnectionError",
    "LLMContourError",
    "assert_contour",
    "is_public_cloud",
    "LLMError",
    "LLMHTTPError",
    "LLMInvalidResponse",
    "LLMRateLimitError",
    "LLMResult",
    "LLMTimeoutError",
    "LLMUsage",
    "OllamaGateway",
]
