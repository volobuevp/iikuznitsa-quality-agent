---
title: Navigator Reglamentov
emoji: 🔎
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
---

# Навигатор регламентов

Прототип ИИ-агента поиска ответов по корпоративным регламентам для хакатона «ИИкузница», 26–28 ноября 2026.

Агент отвечает только по документам, честно отказывается, когда ответа нет, задаёт уточняющие вопросы, эскалирует в службу качества и запоминает ответ эксперта (повторный вопрос решается без LLM).

## Что уже работает

- Парсинг DOCX (stdlib): списки, таблицы, вложенные §§, страницы, SHA256.
- Индекс `regulations.db`: FTS5/BM25, атомарная пересборка, триггеры.
- Поиск: нормализация русского текста, стемминг, AND→OR, фильтры управления/этапа.
- Gateway к Ollama: JSON Schema, temperature 0, таймауты, usage, ошибки.
- Runtime-хранилище: диалоги, тикеты, демо-почта, FAQ с FTS, учёт токенов.
- Эскалация: тикет и письмо службе качества (тестовый режим, без реальной отправки).

Drafter/verifier, оркестратор, HTTP-API и UI — в работе.

## Быстрый старт (Windows)

```powershell
cd quality-agent
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
.\venv\Scripts\python.exe -m scripts.build_index --source ..\Регламенты --db .runtime\regulations.db
.\venv\Scripts\python.exe -m pytest
```

Локальный Ollama должен быть запущен и авторизован (`ollama signin`) либо задан `OLLAMA_HOST`/`OLLAMA_API_KEY` для облака. Реальные регламенты в репозиторий не входят; тесты используют синтетические DOCX.

Демо-данные и «Пульс качества»:

```powershell
.\venv\Scripts\python.exe -m scripts.seed_demo --reset
.\venv\Scripts\python.exe -m scripts.quality_pulse --demo
```

Живой тест модели: `$env:OLLAMA_LIVE="1"; .\venv\Scripts\python.exe -m pytest -m live -o addopts=""`.

## Документация

- [Архитектура](docs/architecture.md)
- [Описание продукта](docs/product.md)
- [Модели и тариф](docs/models.md)
- [Сторонние компоненты](docs/third-party.md)
- [Отчёт по тестам](docs/test-report.md)

## Структура

```
backend/config.py      настройки
backend/document/      DOCX → секции → чанки, метаданные
backend/retrieval/     индекс, нормализация, BM25, RetrievalService
backend/llm/           Ollama gateway
backend/storage/       runtime.db: диалоги, тикеты, FAQ, usage
scripts/build_index.py сборка индекса из папки DOCX
scripts/seed_demo.py  демонстрационные данные для «Пульса качества»
scripts/quality_pulse.py  отчёт: управления, причины, три решения
tests/                 pytest (+ синтетические DOCX без зависимостей)
```
