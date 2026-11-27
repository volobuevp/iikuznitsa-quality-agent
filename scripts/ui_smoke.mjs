// Браузерный смоук демо-стенда через headless Chrome + CDP.
// Пишем скриншоты в C:\Users\user\myai\Скриншоты, проверяем горизонтальный скролл.
//
//   node scripts/ui_smoke.mjs [baseUrl]

import { spawn } from "node:child_process";
import { mkdir, rm } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import os from "node:os";

const BASE = process.argv[2] || "http://127.0.0.1:7860";
const CHROME = "C:/Program Files/Google/Chrome/Application/chrome.exe";
const SHOTS = "C:/Users/user/myai/Скриншоты";
const PROFILE = path.join(os.tmpdir(), "nav-smoke-profile");
const PORT = 9223;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function cdpTargets() {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const targets = await response.json();
      const page = targets.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
      if (page) return page;
    } catch {
      /* chrome ещё поднимается */
    }
    await sleep(250);
  }
  throw new Error("CDP не ответил");
}

function connect(url) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(url);
    const pending = new Map();
    let nextId = 1;
    socket.addEventListener("message", (event) => {
      const payload = JSON.parse(event.data);
      if (payload.id && pending.has(payload.id)) {
        const { resolve: done, reject: fail } = pending.get(payload.id);
        pending.delete(payload.id);
        payload.error ? fail(new Error(JSON.stringify(payload.error))) : done(payload.result);
      }
    });
    socket.addEventListener("error", reject);
    socket.addEventListener("open", () =>
      resolve({
        send(method, params = {}) {
          return new Promise((done, fail) => {
            const id = nextId += 1;
            pending.set(id, { resolve: done, reject: fail });
            socket.send(JSON.stringify({ id, method, params }));
          });
        },
        close: () => socket.close(),
      })
    );
  });
}

async function evaluate(session, expression) {
  const result = await session.send("Runtime.evaluate", {
    expression,
    awaitPromise: true,
    returnByValue: true,
  });
  return result.result?.value;
}

async function shot(session, name) {
  await mkdir(SHOTS, { recursive: true });
  const { data } = await session.send("Page.captureScreenshot", { format: "png" });
  const file = path.join(SHOTS, name);
  await import("node:fs/promises").then((fs) => fs.writeFile(file, Buffer.from(data, "base64")));
  return file;
}

async function layout(session) {
  return evaluate(
    session,
    `(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      horizontalScroll: document.documentElement.scrollWidth > window.innerWidth + 1,
      messages: document.querySelectorAll('.msg').length,
      lastTitle: document.querySelector('.msg.assistant:last-child h3')?.textContent || null
    }))()`
  );
}

async function waitForAnswer(session, before, timeoutMs = 90_000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    const state = await layout(session);
    if (state.messages > before + 1 || state.lastTitle) return state;
    await sleep(1000);
  }
  return layout(session);
}

const chrome = spawn(CHROME, [
  "--headless=new",
  "--disable-gpu",
  "--no-first-run",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${PROFILE}`,
  "--window-size=1366,900",
  "about:blank",
]);

const report = { base: BASE, checks: {} };
try {
  const target = await cdpTargets();
  const session = await connect(target.webSocketDebuggerUrl);
  await session.send("Page.enable");
  await session.send("Runtime.enable");

  // 1. Чат: desktop
  await session.send("Page.navigate", { url: `${BASE}/ui/` });
  await sleep(2500);
  const desktop = await layout(session);
  report.checks.desktop_layout = desktop;
  report.checks.desktop_shot = await shot(session, "nav-2026-11-27-ui-desktop.png");

  // 2. Живой вопрос (синтетический корпус)
  const before = desktop.messages;
  await evaluate(
    session,
    `(() => { const input = document.getElementById('question'); input.value = 'Сколько готовится расчёт трудозатрат?'; document.getElementById('ask-form').requestSubmit(); return true; })()`
  );
  const answered = await waitForAnswer(session, before);
  report.checks.answer_state = answered;
  report.checks.answer_shot = await shot(session, "nav-2026-11-27-ui-answer.png");

  // 3. Mobile
  await session.send("Emulation.setDeviceMetricsOverride", {
    width: 390, height: 844, deviceScaleFactor: 2, mobile: true,
  });
  await session.send("Page.reload");
  await sleep(2500);
  const mobile = await layout(session);
  report.checks.mobile_layout = mobile;
  report.checks.mobile_shot = await shot(session, "nav-2026-11-27-ui-mobile.png");

  // 4. Quality-кабинет
  await session.send("Emulation.clearDeviceMetricsOverride");
  await session.send("Emulation.setDeviceMetricsOverride", {
    width: 1366, height: 900, deviceScaleFactor: 1, mobile: false,
  });
  await session.send("Page.navigate", { url: `${BASE}/ui/quality.html` });
  await sleep(2500);
  const quality = await evaluate(
    session,
    `(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      horizontalScroll: document.documentElement.scrollWidth > window.innerWidth + 1,
      ticketRows: document.querySelectorAll('#tickets-table tr').length,
      firstTicket: document.querySelector('#tickets-table tr:nth-child(2) td:nth-child(1)')?.textContent || null
    }))()`
  );
  report.checks.quality = quality;
  report.checks.quality_shot = await shot(session, "nav-2026-11-27-ui-quality.png");

  // 5. Пульс качества
  await evaluate(
    session,
    `(() => { document.querySelector('button[data-tab="pulse"]').click(); return true; })()`
  );
  await sleep(1200);
  const pulse = await evaluate(
    session,
    `(() => ({
      bannerVisible: !document.getElementById('pulse-banner').hidden,
      recommendation: document.querySelector('#pulse-actions .ticket strong')?.textContent || null,
      rows: document.querySelectorAll('#pulse-table tr').length,
      horizontalScroll: document.documentElement.scrollWidth > window.innerWidth + 1
    }))()`
  );
  report.checks.pulse = pulse;
  report.checks.pulse_shot = await shot(session, "nav-2026-11-27-ui-pulse.png");

  session.close();
} catch (error) {
  report.error = String(error);
} finally {
  chrome.kill();
  if (existsSync(PROFILE)) await rm(PROFILE, { recursive: true, force: true }).catch(() => {});
}

console.log(JSON.stringify(report, null, 2));
