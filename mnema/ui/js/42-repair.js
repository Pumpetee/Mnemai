// Авторемонт: кнопка всегда в правом нижнем углу, модалка выбора мастера и запуска диагностики.
const REPAIR_ACCESS = [
  "чтение логов и файлов",
  "снимок экрана",
  "диагностические команды",
  "правка кода Mnemai",
  "запись отчёта в «00 Inbox/Ремонт»",
];

let REPAIR_MASTERS = [],
  REPAIR_NOTE = "",
  REPAIR_SORT = { key: "coding", dir: -1 }, // клик по шапке: сортировка по колонке
  REPAIR_PROV = "", // фильтр по провайдеру ("" — все)
  REPAIR_MASTER = "";

function repairBtnHTML() {
  return `<button id="repairbtn" class="repairbtn" title="${tr("Авторемонт")}" aria-label="${tr("Авторемонт")}">${ic("wrench")}</button>`;
}

function repairClose() {
  const m = $("#repairm");
  if (m) m.remove();
}

// деньги для таблицы мастеров: «$8», «$8.50», «$0.075»
function fmtUsd(v) {
  const n = Number(v) || 0;
  if (n <= 0) return "$0";
  return n >= 10 ? `$${Math.round(n)}` : n >= 1 ? `$${n.toFixed(2)}` : `$${n.toFixed(3)}`;
}

function repairBatch(name, model) {
  // «:batch» — отдельный дешёвый вариант: показать как обычно, но мелким серым
  const ref = String(model || "");
  const shown = String(name || "");
  if (ref.endsWith(":batch")) return { base: shown, batch: true };
  const i = shown.indexOf(":batch");
  return i > 0 ? { base: shown.slice(0, i), batch: true } : { base: shown, batch: false };
}

function repairPrice(m) {
  const pin = Number(m.price_in) || 0,
    pout = Number(m.price_out) || 0;
  if (pin + pout <= 0) return tr("бесплатно");
  return `${tr("вход")} ${fmtUsd(pin)} · ${tr("выход")} ${fmtUsd(pout)}`;
}

const REPAIR_COLS = [
  ["name", "Мастер", ""],
  ["class", "Класс", ""],
  ["engineering", "Coding", "Coding (engineering): насколько модель сильна в кодовых задачах (Artificial Analysis)"],
  ["intelligence", "IQ", "Общий интеллект (Artificial Analysis)"],
  ["price", "Цена за 1M", "вход · выход, $ за 1M токенов"],
];
const REPAIR_CLASS_ORDER = { top: 4, strong: 3, medium: 2, cheap: 1 };

function repairMastersShown() {
  const list = REPAIR_MASTERS.filter((m) => !REPAIR_PROV || m.provider === REPAIR_PROV);
  const key = REPAIR_SORT.key,
    dir = REPAIR_SORT.dir;
  const value = (m) => {
    if (key === "name") return repairBatch(m.name, m.model).base.toLowerCase();
    if (key === "class") return REPAIR_CLASS_ORDER[m.class] || 0;
    if (key === "price") return Number(m.price_in) + Number(m.price_out);
    return Number(m[key]) || 0;
  };
  return list.sort((a, b) => {
    const va = value(a),
      vb = value(b);
    const c = typeof va === "string" ? va.localeCompare(vb) : va - vb;
    return c * dir || (a.model < b.model ? -1 : 1);
  });
}

function repairMastersHTML() {
  if (!REPAIR_MASTERS.length) {
    return `<p class="hint">${esc(REPAIR_NOTE || tr("Мастера нет: подключи любой ИИ в настройках."))}</p><button class="btn g sm" id="rmtosettings">${ic("gear")}${tr("Настройки → ИИ и модели")}</button>`;
  }
  // фильтр по провайдеру: только те, кто реально есть в списке
  const provs = [...new Set(REPAIR_MASTERS.map((m) => m.provider))];
  const chips =
    provs.length > 1
      ? `<div class="rprovs">${[["", tr("Все")], ...provs.map((p) => [p, p])]
          .map(
            ([v, l]) => `<button class="rprov ${REPAIR_PROV === v ? "on" : ""}" data-rp="${esc(v)}">${esc(l)}</button>`,
          )
          .join("")}</div>`
      : "";
  const rows = repairMastersShown();
  if (!rows.length) return `${chips}<p class="hint">${tr("По этому фильтру никого нет")}</p>`;
  const note = REPAIR_NOTE ? `<p class="hint" style="margin:0 0 8px">${esc(REPAIR_NOTE)}</p>` : "";
  const head = REPAIR_COLS.map(([key, label, tip]) => {
    const on = REPAIR_SORT.key === key;
    const arrow = on ? (REPAIR_SORT.dir > 0 ? " ↑" : " ↓") : "";
    return `<th class="rth${on ? " on" : ""}" data-rs="${key}" title="${esc(tip ? tr(tip) : tr("сортировать"))}">${tr(label)}${arrow}</th>`;
  }).join("");
  return `${note}${chips}<div class="rtwrap"><table class="rtable">
    <thead><tr>${head}</tr></thead>
    <tbody>${rows
      .map((m) => {
        const b = repairBatch(m.name, m.model);
        return `<tr class="${REPAIR_MASTER === m.model ? "on" : ""}" data-rm="${esc(m.model)}" title="${tr("выбрать мастером")}">
        <td class="rname"><b>${esc(b.base)}${b.batch ? `<small class="rbatch">:batch</small>` : ""}</b><small>${esc(m.provider)}</small></td>
        <td>${esc(m.class || "—")}</td>
        <td>${m.engineering ? Math.round(m.engineering) : "—"}</td>
        <td>${m.intelligence ? Math.round(m.intelligence) : "—"}</td>
        <td class="rprice"><span>${tr("вход")} ${fmtUsd(Number(m.price_in) || 0)}</span><span>${tr("выход")} ${fmtUsd(Number(m.price_out) || 0)}</span></td>
      </tr>`;
      })
      .join("")}</tbody>
  </table></div>`;
}

function repairOpen() {
  repairClose();
  const pop = document.createElement("div");
  pop.className = "modal repairm";
  pop.id = "repairm";
  pop.innerHTML = `<div class="card rcard">
    <button class="lmx" data-x title="${tr("Закрыть")}">×</button>
    <div class="rhead"><span class="ric">${ic("wrench")}</span><div><h2>${tr("Авторемонт")}</h2><p class="hint">${tr("Соберём снимок экрана и логи — мастер найдёт причину и предложит исправление")}</p></div></div>
    <div class="rsec"><span class="rlbl">${ic("users")}${tr("Мастер")}</span><div id="rmasters"><i class="planspin"></i></div></div>
    <div class="rsec"><span class="rlbl">${ic("list")}${tr("Что собрать")}</span>
      <div class="rchecks">
        <label class="rcheck"><input type="checkbox" id="rc-logs" checked><span>${tr("Логи приложения (app.log)")}</span></label>
        <label class="rcheck"><input type="checkbox" id="rc-journal" checked><span>${tr("Журнал за сегодня")}</span></label>
        <label class="rcheck"><input type="checkbox" id="rc-screen" checked><span>${tr("Снимок экрана")}</span></label>
        <label class="rcheck"><input type="checkbox" id="rc-errors" checked><span>${tr("Последние ошибки в чатах")}</span></label>
        <label class="rcheck"><input type="checkbox" id="rc-procs" checked><span>${tr("Процессы и память")}</span></label>
      </div>
    </div>
    <div class="rsec"><span class="rlbl">${ic("shield")}${tr("Доступы мастера")}</span>
      <div class="raccess">${REPAIR_ACCESS.map((a) => `<span>${ic("check")}${tr(a)}</span>`).join("")}</div>
      <label class="rcheck rask"><input type="checkbox" id="rc-ask" checked><span>${tr("Спрашивать перед каждым действием")}</span></label>
    </div>
    <div class="ract">
      <span class="rstate" id="rstate"></span>
      <button class="btn l" id="rstart">${ic("wrench")}<span>${tr("Начать ремонт")}</span></button>
    </div>
  </div>`;
  document.body.appendChild(pop);
  $("[data-x]", pop).onclick = repairClose;
  pop.onclick = (e) => {
    if (e.target === pop) repairClose();
  };
  const draw = () => {
    $("#rmasters", pop).innerHTML = repairMastersHTML();
    $$("[data-rm]", pop).forEach((b) => {
      b.onclick = () => {
        REPAIR_MASTER = b.dataset.rm;
        draw();
      };
    });
    $$("[data-rs]", pop).forEach(
      (th) =>
        (th.onclick = () => {
          const key = th.dataset.rs;
          if (REPAIR_SORT.key === key) REPAIR_SORT = { key, dir: -REPAIR_SORT.dir };
          else REPAIR_SORT = { key, dir: key === "name" ? 1 : -1 };
          draw();
        }),
    );
    $$("[data-rp]", pop).forEach(
      (b) =>
        (b.onclick = () => {
          REPAIR_PROV = b.dataset.rp;
          draw();
        }),
    );
    const gs = $("#rmtosettings", pop);
    if (gs)
      gs.onclick = () => {
        repairClose();
        go("settings"); // владельцу нужно подключить ИИ, который видит картинки
      };
  };
  loadRepairMasters(draw);
  $("#rstart", pop).onclick = () => repairStart(pop);
}

async function loadRepairMasters(done) {
  try {
    const r = await api("/api/repair/masters");
    REPAIR_MASTERS = r.masters || [];
    REPAIR_NOTE = r.note || "";
    if (!REPAIR_MASTER && REPAIR_MASTERS.length) REPAIR_MASTER = REPAIR_MASTERS[0].model; // дефолт — лучший coding
  } catch (e) {
    REPAIR_MASTERS = [];
    toast(e.message);
  }
  if (done) {
    try {
      done();
    } catch (e) {
      // рендер сломался: показываем понятную причину вместо вечного спиннера
      const box = document.getElementById("rmasters");
      if (box)
        box.innerHTML = `<p class="hint">Не удалось показать список мастеров: ${String(e && e.message ? e.message : e)}</p>`;
    }
  }
}

async function repairStart(pop) {
  const state = $("#rstate", pop);
  const b = $("#rstart", pop);
  if (!REPAIR_MASTER) return toast(tr("Нет мастера: подключи модель с инструментами и сильным coding"));
  if (b.disabled) return;
  b.disabled = true;
  const stages = [tr("собираю логи…"), tr("снимок…"), tr("мастер начинает…")];
  let n = 0;
  if (state) state.textContent = stages[n];
  const timer = setInterval(() => {
    n = Math.min(n + 1, stages.length - 1);
    if (state) state.textContent = stages[n];
  }, 900);
  try {
    const collect = {
      logs: !!($("#rc-logs", pop) || {}).checked,
      journal: !!($("#rc-journal", pop) || {}).checked,
      screenshot: !!($("#rc-screen", pop) || {}).checked,
      errors: !!($("#rc-errors", pop) || {}).checked,
      processes: !!($("#rc-procs", pop) || {}).checked,
    };
    const r = await post("/api/repair/start", {
      model: REPAIR_MASTER,
      collect,
      ask_each: !!($("#rc-ask", pop) || {}).checked,
    });
    clearInterval(timer);
    if (state) state.textContent = stages[stages.length - 1];
    repairClose();
    if (r.chat) await viewChat(r.chat); // модалка закрывается — открывается чат ремонта
    scrollEnd();
    poll();
  } catch (e) {
    clearInterval(timer);
    toast(e.message);
    b.disabled = false;
    if (state) state.textContent = "";
  }
}

(function repairInit() {
  const boot = () => {
    if ($("#repairbtn")) return;
    const holder = document.createElement("div");
    holder.innerHTML = repairBtnHTML();
    document.body.appendChild(holder.firstElementChild);
    $("#repairbtn").onclick = repairOpen;
  };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
