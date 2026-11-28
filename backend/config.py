from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> None:
    """Загружает простой .env, не перезаписывая переменные окружения."""
    env_path = path or PROJECT_ROOT / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


@dataclass(frozen=True)
class Settings:
    ollama_host: str
    ollama_model: str
    ollama_api_key: str | None
    ollama_timeout_seconds: float
    regulations_db: Path
    runtime_db: Path
    max_question_length: int

    @classmethod
    def from_env(cls) -> "Settings":
        load_env()
        return cls(
            ollama_host=os.getenv("OLLAMA_HOST", "http://localhost:11434"),
            ollama_model=os.getenv("OLLAMA_MODEL", "deepseek-v4.1-flash:cloud"),
            ollama_api_key=os.getenv("OLLAMA_API_KEY") or None,
            ollama_timeout_seconds=float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "40")),
            regulations_db=PROJECT_ROOT / os.getenv("REGULATIONS_DB", ".runtime/regulations.db"),
            runtime_db=PROJECT_ROOT / os.getenv("RUNTIME_DB", ".runtime/runtime.db"),
            max_question_length=int(os.getenv("MAX_QUESTION_LENGTH", "2000")),
        )
