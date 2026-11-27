// Тонкий клиент API «Навигатора регламентов». Без сборки и зависимостей.

const BASE = "";

async function jsonFetch(path, options = {}) {
  const response = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = body.detail || detail;
    } catch {
      /* тело не JSON */
    }
    throw new Error(`${response.status}: ${detail}`);
  }
  return response.json();
}

export async function health() {
  return jsonFetch("/health");
}

export async function metrics() {
  return jsonFetch("/metrics");
}

export async function createSession() {
  const data = await jsonFetch("/sessions", { method: "POST" });
  return data.session_id;
}

export async function qualityTickets(status = "") {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return (await jsonFetch(`/quality/tickets${query}`)).tickets;
}

export async function qualityMailbox() {
  return (await jsonFetch("/quality/mailbox")).messages;
}

export async function qualityFaq() {
  return (await jsonFetch("/quality/faq")).faq;
}

export async function qualityPulse(demo = true) {
  const query = `?demo=${demo ? "true" : "false"}`;
  return jsonFetch(`/quality/pulse${query}`);
}

export async function qualityDb() {
  return jsonFetch("/quality/db");
}

export async function expertLesson(payload) {
  return jsonFetch("/quality/expert", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/**
 * NDJSON-поток: каждое событие — отдельная строка JSON.
 * Возвращает финальное событие и передаёт все события в onEvent.
 */
export async function askStream(sessionId, question, onEvent) {
  const response = await fetch("/questions/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId, question }),
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      detail = (await response.json()).detail || detail;
    } catch {
      /* ignore */
    }
    throw new Error(`${response.status}: ${detail}`);
  }
  if (!response.body) throw new Error("Браузер не поддерживает потоковый ответ");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final = null;

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, index).trim();
      buffer = buffer.slice(index + 1);
      if (!line) continue;
      let event;
      try {
        event = JSON.parse(line);
      } catch {
        continue;
      }
      onEvent?.(event);
      if (event.event !== "received") final = event;
    }
  }
  return final;
}

export async function ask(sessionId, question) {
  return jsonFetch("/questions", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId, question }),
  });
}
