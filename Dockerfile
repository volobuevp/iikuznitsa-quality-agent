FROM python:3.12-slim

RUN useradd -m -u 1000 user
WORKDIR /app

COPY --chown=user requirements.txt requirements.txt
RUN pip install --no-cache-dir --upgrade -r requirements.txt

COPY --chown=user . /app
RUN mkdir -p /data && chown user:user /data

ENV PYTHONUNBUFFERED=1 \
    REGULATIONS_DB=/data/regulations.db \
    RUNTIME_DB=/data/runtime.db \
    OLLAMA_HOST=https://ollama.com \
    OLLAMA_MODEL=deepseek-v4.1-flash:cloud

EXPOSE 7860
USER user

CMD ["sh", "-c", "python -m scripts.build_index --source demo/corpus --db \"$REGULATIONS_DB\" --corpus synthetic && python -m scripts.seed_demo --db \"$RUNTIME_DB\" --reset && uvicorn server.api:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1"]
