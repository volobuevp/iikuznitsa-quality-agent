import { expertLesson, qualityDb, qualityFaq, qualityMailbox, qualityPulse, qualityTickets } from "./api.js";

const REASON_LABELS = {
  "": "не указана",
  missing_regulation: "регламент неполный",
  conflicting_regulation: "противоречие",
  training_need: "обучение",
  retrieval_error: "ошибка поиска",
};

const tableHost = document.getElementById("tickets-table");
const mailboxHost = document.getElementById("mailbox-table");
const faqHost = document.getElementById("faq-table");
const expertPanel = document.getElementById("expert-panel");
const expertForm = document.getElementById("expert-form");
const expertStatus = document.getElementById("expert-status");
const statusFilter = document.getElementById("status-filter");

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function table(headers, rows) {
  const node = el("table");
  const head = el("tr");
  headers.forEach((header) => head.append(el("th", null, header)));
  node.append(head);
  rows.forEach((cells) => {
    const row = el("tr");
    cells.forEach((cell) => {
      const td = el("td");
      if (cell instanceof Node) td.append(cell);
      else td.textContent = cell ?? "";
      row.append(td);
    });
    node.append(row);
  });
  return node;
}

async function loadTickets() {
  tableHost.replaceChildren(el("p", "notice", "Загрузка…"));
  try {
    const tickets = await qualityTickets(statusFilter.value);
    if (!tickets.length) {
      tableHost.replaceChildren(el("p", "notice", "Обращений пока нет. Задайте вопрос вне регламентов в чате."));
      return;
    }
    const rows = tickets.map((ticket) => {
      const action = el("button", null, "Ответить");
      action.type = "button";
      action.addEventListener("click", () => openExpert(ticket));
      return [
        ticket.number,
        el("span", ticket.status === "open" ? "status-open" : "status-answered",
          ticket.status === "open" ? "открыто" : "отвечено"),
        ticket.department || "—",
        REASON_LABELS[ticket.reason_code] || ticket.reason_code || "—",
        ticket.question,
        action,
      ];
    });
    tableHost.replaceChildren(
      table(["№", "Статус", "Управление", "Причина", "Вопрос", ""], rows)
    );
  } catch (error) {
    tableHost.replaceChildren(el("p", "notice", `Не удалось загрузить: ${error.message}`));
  }
}

function openExpert(ticket) {
  expertPanel.hidden = false;
  document.getElementById("expert-title").textContent = `Ответ эксперта · ${ticket.number}`;
  document.getElementById("expert-question").textContent = ticket.question;
  expertForm.elements.ticket_id.value = ticket.id;
  expertForm.elements.answer.value = "";
  expertStatus.textContent = "";
  expertForm.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function loadMailbox() {
  mailboxHost.replaceChildren(el("p", "notice", "Загрузка…"));
  try {
    const messages = await qualityMailbox();
    if (!messages.length) {
      mailboxHost.replaceChildren(el("p", "notice", "Переписки пока нет."));
      return;
    }
    const rows = messages.map((message) => [
      message.direction === "out" ? "→ Quality" : "← эксперт",
      `${message.from} → ${message.to}${message.cc ? ` (копия: ${message.cc})` : ""}`,
      message.subject,
      message.status === "simulated" ? "тестовый режим" : message.status,
      message.created_at,
    ]);
    mailboxHost.replaceChildren(table(["Направление", "Адреса", "Тема", "Доставка", "Создано"], rows));
  } catch (error) {
    mailboxHost.replaceChildren(el("p", "notice", `Не удалось загрузить: ${error.message}`));
  }
}

async function loadFaq() {
  faqHost.replaceChildren(el("p", "notice", "Загрузка…"));
  try {
    const entries = await qualityFaq();
    if (!entries.length) {
      faqHost.replaceChildren(el("p", "notice", "База знаний пуста — ответы экспертов появятся здесь."));
      return;
    }
    const rows = entries.map((entry) => [
      entry.question,
      entry.answer,
      entry.relation === "conflict" ? "противоречие" : "дополнение",
      entry.author,
      entry.document_id ? `§ ${entry.section || "—"}${entry.page ? `, стр. ${entry.page}` : ""}` : "—",
      String(entry.usage_count),
    ]);
    faqHost.replaceChildren(
      table(["Вопрос", "Ответ", "Тип", "Автор", "Источник", "Повторов"], rows)
    );
  } catch (error) {
    faqHost.replaceChildren(el("p", "notice", `Не удалось загрузить: ${error.message}`));
  }
}

async function loadPulse() {
  const summary = document.getElementById("pulse-summary");
  const actions = document.getElementById("pulse-actions");
  const tableHost2 = document.getElementById("pulse-table");
  const topHost = document.getElementById("pulse-top");
  summary.replaceChildren(el("p", "notice", "Загрузка…"));
  try {
    const pulse = await qualityPulse(true);
    document.getElementById("pulse-banner").hidden = !pulse.demo;

    const tiles = el("div", "metrics-grid");
    [
      ["Обращений", pulse.tickets.total],
      ["Открыто", pulse.tickets.open],
      ["Подтверждённых FAQ", pulse.faq.entries],
      ["Повторов без LLM", pulse.faq.repeats],
      ["Токенов LLM", Number(pulse.usage.tokens).toLocaleString("ru-RU")],
      ["Стоимость, ₽", Number(pulse.usage.cost_rub).toFixed(2)],
    ].forEach(([label, value]) => {
      const tile = el("div", "metric");
      tile.append(el("b", null, String(value)));
      tile.append(el("span", null, label));
      tiles.append(tile);
    });
    summary.replaceChildren(tiles);

    actions.replaceChildren(el("h3", null, "Что делать"));
    if (!pulse.recommendations.length) {
      actions.append(el("p", "notice", "Обращений с подтверждённой причиной пока нет."));
    }
    pulse.recommendations.forEach((rec) => {
      const card = el("div", "ticket");
      card.append(el("strong", null, `${rec.action} — ${rec.tickets} обращ.`));
      card.append(el("div", null, rec.reasons.map((r) => REASON_LABELS[r] || r).join(", ")));
      actions.append(card);
    });

    tableHost2.replaceChildren(
      table(
        ["Управление", "Причина", "Обращений"],
        pulse.rows.map((row) => [row.department, row.reason_label, String(row.tickets)])
      )
    );

    if (pulse.top_questions.length) {
      topHost.replaceChildren(el("h3", null, "Чаще всего повторяются"));
      const list = el("ul");
      pulse.top_questions.forEach((item) => {
        list.append(el("li", null, `${item.question} — ${item.times}×`));
      });
      topHost.append(list);
    }
  } catch (error) {
    summary.replaceChildren(el("p", "notice", `Не удалось построить отчёт: ${error.message}`));
  }
}

expertForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(expertForm);
  const page = form.get("page");
  if (form.get("relation") === "conflict" && (!form.get("document_id") || !form.get("section"))) {
    expertStatus.textContent = "Для противоречия укажите документ и пункт — иначе пользователь увидит неполный набор формулировок.";
    return;
  }
  expertStatus.textContent = "сохраняю…";
  try {
    const result = await expertLesson({
      ticket_id: form.get("ticket_id"),
      answer: form.get("answer"),
      relation: form.get("relation"),
      reason_code: form.get("reason_code") || "",
      author: form.get("author") || "quality",
      document_id: form.get("document_id") || "",
      section: form.get("section") || "",
      page: page ? Number(page) : null,
    });
    expertStatus.textContent = `Сохранено: FAQ ${result.relation}, тикет закрыт.`;
    expertPanel.hidden = true;
    await Promise.all([loadTickets(), loadMailbox(), loadFaq()]);
  } catch (error) {
    expertStatus.textContent = `Ошибка: ${error.message}`;
  }
});

document.getElementById("reload").addEventListener("click", loadTickets);
statusFilter.addEventListener("change", loadTickets);

document.getElementById("tabs").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-tab]");
  if (!button) return;
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b === button));
  const tab = button.dataset.tab;
  for (const name of ["tickets", "mailbox", "faq", "pulse"]) {
    document.getElementById(`tab-${name}`).hidden = name !== tab;
  }
  if (tab === "mailbox") loadMailbox();
  if (tab === "faq") loadFaq();
  if (tab === "pulse") loadPulse();
});

qualityDb()
  .then((data) => {
    const badge = document.getElementById("db-badge");
    const fileName = data.path.split(String.fromCharCode(92)).join("/").split("/").pop();
    badge.textContent = `база: ${fileName}`;
    badge.classList.add("ok");
  })
  .catch(() => {});

loadTickets();
