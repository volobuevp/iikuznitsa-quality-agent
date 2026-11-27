# Отчёт по тестам

Дата: 27.11.2026. Запуск: `.\venv\Scripts\python.exe -m pytest` в папке `quality-agent`.

## Итог

- **66 passed, 1 skipped** в DeepSeek-зоне (skip — живой вызов модели, маркер `live`).
- Полный mock-контур 27.11 (после правок GLM): 120 passed, 2 теста в работе у GLM (2.4 «Дополнено Quality» и 1.5 «Учти ещё…»).
- Полный набор репозитория включает зоны GLM (оркестратор, drafter, verifier); их статус ведёт GLM-сессия.
- Живой smoke отдельно: `OLLAMA_LIVE=1 pytest -m live -o addopts=""` — **1 passed**.
- Реальный индекс: 4 документа, 717 чанков; число страниц каждого документа совпало с метаданными Word (`docProps/app.xml`): 19 / 10 / 14 / 20.

## Покрытие по модулям

| Файл тестов | Что проверяется |
|---|---|
| `test_docx_reader.py` | абзац, начинающийся с `lastRenderedPageBreak`, целиком относится к следующей странице (54 таких абзаца в 4 документах; ДБРЦТ 10.2.1 = стр. 6, как в Word), завершающий разрыв не растягивает страницу; вложенные §§ и уровни, буллеты, таблица «строка → ячейки», абзац с разрывом страницы (page_start/page_end), стабильные ID и SHA256 при повторном разборе, «2026 год» не становится пунктом |
| `test_annotations.py` | метаданные по имени файла, сплит длинного раздела по абзацам, conflict groups |
| `test_regulations_repository.py` | счётчики и FTS после сборки, синхронизация триггеров при UPDATE/DELETE, атомарная замена БД, сохранение прежнего индекса при ошибке (дубликат document_id) |
| `test_glossary.py` (дополнено DeepSeek) | полный официальный глоссарий (ЗНП, РТЗ, ГИП, ПА, КСП/ИСУП, ОПЭ, НМЦК, УПД, SS/TSS/SLA/NDA/RFI/FTE), «по» не расширяется как предлог |
| `test_retrieval.py` | нормализация и токены, AND-проход, OR-fallback, ё в обе стороны, префикс/стемминг, фильтры управления и этапа, детерминированный порядок, пустой и битый ввод, кавычки в запросе не исполняются, limit |
| `test_api_load.py` | 200 mocked-запросов к `/questions`, NDJSON-поток завершается терминальным событием, burst 10 сессий, rate limit 429 после лимита |
| `test_quality_pulse.py` | агрегация по управлениям и причинам, три рекомендации, плашка демо-данных только по флагу, стабильная форма JSON |
| `test_llm_gateway.py` | schema и temperature/seed, разбор fenced JSON, невалидный ответ, маппинг ошибок; **guard контура**: real/legacy + облако → `LLMContourError`, synthetic → разрешено, отсутствие индекса не блокирует |
| `test_runtime_store.py` | схема v4 и миграции v1→v2→v3→v4; namespace FAQ изолирует сессии; подтверждение reason_code Quality атомарно, неизвестная причина → откат; атомарный урок эксперта (тикет+письмо+FAQ), откат при неверном `relation`, `conflict` фиксируется отдельно, схема идемпотентна, диалоги и сообщения, нумерация тикетов Q-0001/Q-0002, письмо (кому/CC/simulated/пометка), ответ эксперта переводит тикет в answered, FAQ: нормализованный точный поиск, счётчик использования, FTS-поиск, откат транзакции, «н/д» стоимости отдельно от 0 ₽ |

## Не покрыто (по состоянию на 27.11)

- Живой прогон UI на реальной модели — `scripts/ui_smoke.mjs` (headless Chrome, скриншоты в `Скриншоты`), не входит в pytest.
- End-to-end сценарий direct → clarify → refusal → ticket → expert → repeat (9.1–9.11) — требует оркестратора.
- Проверки fail-closed verifier (2.6, 2.7) и adversarial review — зона GLM/Kimi.
- Браузерный smoke UI — после 4.2.

## Воспроизведение

```powershell
cd quality-agent
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\venv\Scripts\python.exe -m pytest
$env:OLLAMA_LIVE="1"; .\venv\Scripts\python.exe -m pytest -m live -o addopts=""
```
