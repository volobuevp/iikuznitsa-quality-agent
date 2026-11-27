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

## Быстрый старт (Windows)

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Локальный Ollama должен быть запущен и авторизован через `ollama signin`. Реальные регламенты не входят в репозиторий; публичные тесты используют только синтетические документы.

Подробные инструкции, архитектура, ограничения и экономика будут добавлены по мере реализации.
