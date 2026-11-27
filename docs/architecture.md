# Архитектура

Прототип ИИ-агента поиска ответов по корпоративным регламентам. Всё построено на Python 3.12, стандартной библиотеке и SQLite; единственная модель — через Ollama.

## Слои

```
backend/
  config.py            настройки из .env (Ollama, пути к БД, лимиты)
  document/            DOCX → блоки → секции → чанки
    docx_reader.py     stdlib-парсер OOXML: абзацы, списки, таблицы, страницы
    annotations.py     метаданные (управление/этап), сплит длинных разделов,
                       conflict groups ДБРЦТ
    models.py          DocumentInfo / DocumentChunk / ParsedDocument
  retrieval/           индекс и поиск
    schema.py          DDL regulations.db (внешний FTS5 + триггеры)
    regulations_repository.py  атомарная пересборка и read-only доступ
    text_normalization.py      ё→е, стоп-слова, облегчённый стеммер
    search.py          BM25: AND-проход → OR-fallback, фильтры
    service.py         RetrievalService.search() → SearchHit
  llm/
    gateway.py         один клиент Ollama: JSON Schema, temperature 0,
                       timeout, usage, маппинг ошибок
  storage/             runtime.db
    runtime_schema.py  DDL: conversations, messages, tickets, mailbox, faq, usage
    database.py        соединение, ensure_schema(), транзакции с откатом
    conversations.py   разговоры и сообщения
    tickets.py         тикеты и демо-почта (delivery_status)
    faq.py             FAQ экспертов: точный поиск и FTS
    usage.py           токены/латентность/стоимость
    mail.py            EscalationService: письмо службе качества (simulated)
  report/
    quality_pulse.py   агрегация обращений: управления, причины, три решения
server/
  api.py               FastAPI: sessions/questions/stream/expert/metrics/health
  quality_api.py       панель Quality: tickets, mailbox, FAQ, урок эксперта
frontend/              чат и Quality-кабинет на чистом HTML/CSS/JS (без сборки)
scripts/
  ui_smoke.mjs         браузерный смоук: скриншоты, проверка горизонтального скролла
scripts/build_index.py сборка regulations.db из папки DOCX (локально)
```

Оркестратор, drafter и verifier — зона GLM; они подключаются к перечисленным стыкам, не меняя их. HTTP-слой (`server/api.py`) отдаёт тонкий JSON и NDJSON-поток; UI (`frontend/`) не содержит бизнес-логики.

## Поток запроса (целевой)

1. Пользователь задаёт вопрос → API создаёт сессию.
2. `RetrievalService.search()` находит до N чанков по BM25.
3. Drafter просит модель об ответе **только по найденным фрагментам** (JSON: `ANSWER/AMBIGUOUS/INSUFFICIENT`, source IDs, цитаты).
4. Verifier проверяет fail-closed: источник существует, цитата — подстрока чанка, числа/сроки совпадают; иначе ответ не показывается.
5. Если ответа нет по регламентам — тикет службе качества (`EscalationService.escalate`), письмо сохраняется в `mailbox` как `simulated`.
6. Ответ эксперта сохраняется в FAQ; повторный вопрос решается без LLM (`FaqStore.find_exact`) и без новой эскалации.

## regulations.db

Читается только на чтение, пересобирается атомарно: сборка во временный файл → `os.replace`.

- `documents` — документ, управление, этап, SHA256 источника, число чанков.
- `chunks` — `text` (как в документе, для точных цитат), `text_norm` (для FTS), `section`, `section_title`, страницы, `conflict_group`.
- Атрибуция страниц: разрыв перед первым словом абзаца (Word ставит `lastRenderedPageBreak` первым элементом) относит **весь** абзац к следующей странице; завершающий разрыв страницу не растягивает. Итоговые страницы сверены с `docProps/app.xml` Word (19/10/14/20).
- `chunks_fts` — FTS5 внешнего содержимого по `text_norm` + `section_title_norm`; согласованность держат триггеры `chunks_ai/ad/au`.

Нормализация применяется одинаково к индексу и к запросу — иначе «расчёт» и «расчет» не встречаются. Оригинальный `text` не меняется: цитаты проверяются подстрокой.

## runtime.db

Живёт между запусками, схема версионируется через `PRAGMA user_version`.

- `conversations`, `messages` — диалог и метаданные шага.
- `tickets` — номер `Q-0001`, причина эскалации, статус.
- `mailbox` — исходящие/входящие письма демо; `delivery_status='simulated'` и пометка в теле «письмо не отправлено».
- `faq` — подтверждённые экспертом ответы: `relation` (`supplement`/`conflict`), `author`, `ticket_id`, `document_id`/`section`/`page`; `question_norm` уникален, FTS `faq_fts` с триггерами. Сохранение урока атомарно: `EscalationService.record_expert_lesson()` в одной транзакции переводит тикет в `answered`, пишет входящее письмо и запись FAQ; `conflict` фиксирует расхождение, но не отменяет действующий регламент.
- Схема версионируется миграциями (`MIGRATIONS` в `runtime_schema.py`), база создаётся сама при первом соединении (`RuntimeDatabase.connect`).
- `usage_events` — токены, латентность, стоимость; `NULL` стоимости означает «н/д», а не 0 ₽.
- `tickets.department` и `tickets.reason_code` — управление и подтверждённая Quality причина (`missing_regulation`, `conflicting_regulation`, `training_need`, `retrieval_error`); «Пульс качества» сворачивает их в три действия: обновить регламент, обучить подразделение, исправить поиск.
- Демо-данные (`scripts/seed_demo.py`) помечаются `user_label='demodata'`; отчёт печатается с плашкой «ДЕМОНСТРАЦИОННЫЕ ДАННЫЕ».

## Retrieval без эмбеддингов

Выбран FTS5/BM25, а не векторная БД: корпус — 4 регламента (717 чанков), запросы короткие и терминологичные, а FTS5 не требует сети, GPU и внешних сервисов. Морфология компенсируется стеммингом запроса и префиксным поиском (`"слово"*`); предметный словарь — этап 2.3.

## Контур данных (guard)

Индекс помечается при сборке: `build_index --corpus real|synthetic` пишет `index_meta.corpus`. `OllamaGateway` на старте вызывает `assert_contour()`: если путь вывода публичный (API-ключ, `ollama.com`, модель `:cloud`), а индекс — реальный корпус или без метки, поднимается `LLMContourError`. Отсутствие индекса вызов не блокирует — отправлять нечего. Так «real corpus + public cloud» невозможен по коду, а не по договорённости.

## LLM gateway

Один клиент `ollama.Client`. Ответ запрашивается с JSON Schema (`format`), но облачная GLM схему **не гарантирует** — поэтому gateway разбирает ```` ```json ````-обёртки и возвращает `LLMResult` (content, data, usage, latency). Ошибки транспорта маппятся в `LLMTimeoutError`, `LLMRateLimitError`, `LLMHTTPError`, `LLMConnectionError`; политика повторной попытки — у вызывающего слоя (2.8).

## Стыки для параллельной разработки

- `backend.document.docx_reader.read_document()` / `iter_sections()` — блоки с номерами страниц (использует `annotations.py`).
- `backend.document.annotations.parse_document_annotated()` — расширенный `ParsedDocument`.
- `backend.retrieval.service.RetrievalService.search(query, limit, filters) -> tuple[SearchHit]`.
- `backend.storage` — ConversationStore, TicketStore, FaqStore, UsageStore, EscalationService.
- HTTP: `POST /sessions`, `POST /questions`, `POST /questions/stream` (NDJSON), `POST /expert`, `GET /metrics`, `GET /health`; панель Quality — `GET /quality/tickets|mailbox|faq`, `POST /quality/expert`. UI живёт на `/ui/`.
