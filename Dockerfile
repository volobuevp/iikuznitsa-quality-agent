FROM python:3.12-slim

RUN useradd -m -u 1000 user
WORKDIR /app

COPY --chown=user requirements.txt requirements.txt
RUN pip install --no-cache-dir --upgrade -r requirements.txt

COPY --chown=user . /app
RUN mkdir -p /data && chown user:user /data

ENV PYTHONUNBUFFERED=1 \
    REGULATIONS_DB=/data/regulations.db \
    RUNTIME_DB=/data/runtime.db

EXPOSE 7860
USER user

CMD ["uvicorn", "backend.api.app:app", "--host", "0.0.0.0", "--port", "7860", "--workers", "1"]
