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

## Запуск стенда

```powershell
# демо-индекс (синтетический корпус) и демо-данные
.\venv\Scripts\python.exe -m scripts.build_index --source .runtime\demo_corpus --db .runtime\demo_regulations.db
.\venv\Scripts\python.exe -m scripts.seed_demo --db .runtime\demo_runtime.db --reset
$env:REGULATIONS_DB=".runtime\demo_regulations.db"; $env:RUNTIME_DB=".runtime\demo_runtime.db"
.\venv\Scripts\python.exe -m uvicorn server.api:app --port 7860
```

Чат: http://127.0.0.1:7860/ui/ · Quality-кабинет: http://127.0.0.1:7860/ui/quality.html · OpenAPI: http://127.0.0.1:7860/docs

Браузерный смоук (headless Chrome, скриншоты в папку «Скриншоты»):

```powershell
node scripts/ui_smoke.mjs http://127.0.0.1:7860
```

## Документация

- [Архитектура](docs/architecture.md)
- [Описание продукта](docs/product.md)
- [Модели и тариф](docs/models.md)
- [Экономика эксплуатации](docs/economics.md)
- [Сторонние компоненты](docs/third-party.md)
- [Отчёт по тестам](docs/test-report.md)

## Структура

```
backend/config.py      настройки
backend/document/      DOCX → секции → чанки, метаданные
backend/retrieval/     индекс, нормализация, BM25, RetrievalService
backend/llm/           Ollama gateway
backend/storage/       runtime.db: диалоги, тикеты, FAQ, usage
server/api.py          FastAPI: чат, поток, эксперты, метрики
server/quality_api.py  Quality-кабинет: обращения, переписка, база знаний
frontend/              чат и Quality-кабинет (HTML/CSS/JS без сборки)
scripts/build_index.py сборка индекса из папки DOCX
scripts/seed_demo.py  демонстрационные данные для «Пульса качества»
scripts/quality_pulse.py  отчёт: управления, причины, три решения
scripts/ui_smoke.mjs  браузерный смоук и скриншоты
tests/                 pytest (+ синтетические DOCX без зависимостей)
```
