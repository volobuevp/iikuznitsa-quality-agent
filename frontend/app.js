import { askStream, createSession, health, metrics } from "./api.js";

const log = document.getElementById("chat-log");
const form = document.getElementById("ask-form");
const input = document.getElementById("question");
const send = document.getElementById("send");
const statusLine = document.getElementById("status");
const latencyLine = document.getElementById("latency");
const modelBadge = document.getElementById("model-badge");
const metricsGrid = document.getElementById("metrics-grid");

let sessionId = null;
let busy = false;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function scrollDown() {
  log.lastElementChild?.scrollIntoView({ behavior: "smooth", block: "end" });
}

function addUser(text) {
  const node = el("div", "msg user", text);
  log.append(node);
  scrollDown();
}

function sourceCard(source) {
  const card = el("div", "source");
  const head = el("div", "head");
  const [firstPage, lastPage] = (source.pages || "").split("-");
  const pages = lastPage && lastPage === firstPage ? firstPage : (source.pages || "");
  head.textContent = `${source.document || "Документ"} · § ${source.section || "—"} · стр. ${pages || "—"}`;
  card.append(head);
  if (source.quote) card.append(el("p", "quote", `«${source.quote}»`));
  return card;
}

function addAnswer(event) {
  const kind = (event.event || "").toLowerCase();
  const node = el("div", "msg assistant");
  const title = {
    answered: "Ответ по регламенту",
    faq_hit: "Ответ из подтверждённой базы знаний",
    clarify: "Нужно уточнение",
    choices: "Возможные варианты",
    escalated: "Передано службе качества",
    failed: "Не удалось получить проверенный ответ",
    error: "Ошибка",
  }[kind] || "Ответ";
  node.append(el("h3", null, title));

  if (event.text) node.append(el("p", null, event.text));

  if (event.sources?.length) {
    const sources = el("div", "sources");
    event.sources.forEach((source) => sources.append(sourceCard(source)));
    node.append(sources);
  }

  if (event.conflict_groups?.length) {
    node.append(el("div", "ticket", `Противоречие в регламенте: ${event.conflict_groups.join(", ")}. Передано на повторный анализ Quality.`));
  }

  if (kind === "faq_hit") {
    node.append(el("div", "faq-note", "Из базы знаний: повторный вопрос решён без вызова LLM."));
  }

  if (event.clarifications_left !== undefined && kind === "clarify") {
    node.append(el("div", "notice", `Осталось уточнений: ${event.clarifications_left}`));
  }

  if (event.choice_texts?.length) {
    const choices = el("div", "choices");
    event.choice_texts.forEach((choice) => {
      const button = el("button", null, choice);
      button.type = "button";
      button.addEventListener("click", () => sendQuestion(choice, true));
      choices.append(button);
    });
    node.append(choices);
  }

  if (event.ticket) {
    const ticket = el("div", "ticket");
    ticket.append(el("strong", "number", `Обращение ${event.ticket}`));
    ticket.append(el("div", null, "Письмо службы качества зафиксировано в журнале (тестовый режим). Ответ эксперта вернётся в Quality-кабинет."));
    node.append(ticket);
  }

  log.append(node);
  scrollDown();
}

async function refreshMetrics() {
  try {
    const data = await metrics();
    const cards = [
      ["Проверенных ответов", data.verified_answers],
      ["Сэкономлено часов", data.saved_hours],
      ["Повторов без LLM", data.faq_reuses],
      ["Обращений открыто", data.tickets_open],
      ["Токенов LLM", (data.llm_tokens?.prompt_tokens ?? 0) + (data.llm_tokens?.completion_tokens ?? 0)],
      ["Стоимость, ₽", Number(data.llm_tokens?.cost_rub ?? 0).toFixed(2)],
    ];
    metricsGrid.replaceChildren(
      ...cards.map(([label, value]) => {
        const card = el("div", "metric");
        card.append(el("b", null, String(value)));
        card.append(el("span", null, label));
        return card;
      })
    );
  } catch (error) {
    console.warn("metrics", error);
  }
}

async function sendQuestion(text, fromChoice = false) {
  const question = (text ?? input.value).trim();
  if (!question || busy) return;
  busy = true;
  send.disabled = true;
  statusLine.textContent = "думаю…";
  if (!fromChoice) input.value = "";
  addUser(question);
  const started = performance.now();

  try {
    if (!sessionId) sessionId = await createSession();
    const final = await askStream(sessionId, question, (event) => {
      if (event.event === "received") statusLine.textContent = "ищу в регламентах и проверяю ответ…";
    });
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    latencyLine.textContent = `ответ за ${seconds} с`;
    statusLine.textContent = "готов";
    if (final) addAnswer(final);
    else addAnswer({ event: "error", text: "Поток завершился без события." });
    refreshMetrics();
  } catch (error) {
    statusLine.textContent = "ошибка";
    addAnswer({ event: "error", text: error.message });
  } finally {
    busy = false;
    send.disabled = false;
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendQuestion();
});

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendQuestion();
  }
});

document.getElementById("examples").addEventListener("click", (event) => {
  if (event.target.tagName === "BUTTON") sendQuestion(event.target.textContent, true);
});

health()
  .then((data) => {
    const chunks = data.index?.chunks;
    modelBadge.textContent = chunks ? `${data.model} · ${chunks} фрагм.` : data.model;
    modelBadge.classList.add(data.index?.exists ? "ok" : "warn");
  })
  .catch(() => {
    modelBadge.textContent = "API недоступен";
    modelBadge.classList.add("warn");
  });

refreshMetrics();
