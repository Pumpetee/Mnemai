// Схема задачи: несколько ИИ по шагам, с оценкой времени и токенов — и четыре варианта на выбор.
let PLAN_PLANS = [],
  PLAN_TASK = "",
  PLAN_WHO = LS.get("plan_who", "auto"),
  PLAN_MODE = LS.get("plan_mode", "auto"),
  PLAN_RECS = {}; // рекомендованные планировщики по режимам из /api/plan/models

// выбор чипа-режима задаёт, кем подбираются исполнители: preset для _planner
const PLAN_MODE_WHO = {
  auto: "auto",
  cheap: "local",
  normal: "medium",
  quality: "strong",
};

const PLAN_MODES = [
  ["auto", "Автоматическая", "баланс качества и цены", "auto"],
  ["cheap", "Дешёвая", "дешёвые и локальные модели", "coin"],
  ["normal", "Обычная", "среднее качество", "list"],
  ["quality", "Качественная", "упор на качество", "trophy"],
];

function planTokRange(e) {
  const lo = e.tokens_min ?? e.tokens ?? 0,
    hi = e.tokens_max ?? e.tokens ?? 0;
  return lo === hi ? fmtTok(lo, true) : `${fmtTok(lo, true)}–${fmtTok(hi, true)}`;
}

function planSecRange(e) {
  const lo = e.seconds_min ?? e.seconds ?? 0,
    hi = e.seconds_max ?? e.seconds ?? 0;
  return lo === hi ? planSecs(lo) : `${planSecs(lo)}–${planSecs(hi)}`;
}

function planStepsWord(n) {
  const m = n % 10,
    h = n % 100;
  if (h >= 11 && h <= 14) return "шагов";
  return m === 1 ? "шаг" : m >= 2 && m <= 4 ? "шага" : "шагов";
}

function planActionsWord(n) {
  const m = n % 10,
    h = n % 100;
  if (h >= 11 && h <= 14) return "действий";
  return m === 1 ? "действие" : m >= 2 && m <= 4 ? "действия" : "действий";
}

// a step says how it ended: a normal one gets a tick, an empty, timed-out or stopped one — a visible mark
const PLAN_STEP_MARKS = {
  ok: ["check", "готово", "ok"],
  empty: ["x", "нет текста", "bad"],
  timeout: ["clock", "ошибка", "bad"],
  stopped: ["pause", "стоп", "warn"],
  running: ["clock", "идёт", "warn"],
  pending: ["pause", "ждёт", ""],
};

function planStepMark(status) {
  const key = String(status || "").trim();
  return key ? PLAN_STEP_MARKS[key] || ["x", key, "bad"] : null;
}

function planStepStatusHTML(s, mark) {
  const acts = Math.max(0, Math.round(Number(s.actions) || 0));
  const tip = [tr(mark[1]), acts ? `${acts} ${planActionsWord(acts)}` : "", String(s.note || "").trim()]
    .filter(Boolean)
    .join(" · ");
  return `<span class="psts ${mark[2]}" title="${esc(tip)}">${ic(mark[0])}${esc(tr(mark[1]))}</span>`;
}

function planSecs(sec) {
  const s = Math.max(1, Math.round(Number(sec) || 0));
  if (s < 60) return s + " с";
  const m = Math.floor(s / 60),
    r = s % 60;
  return r ? `${m} мин ${r} с` : `${m} мин`;
}

function planLiveElapsed(started) {
  const s = Math.max(0, Math.floor(Date.now() / 1000 - Number(started || 0)));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

let planLiveTimer = null;
function planLiveTicker() {
  // прошедшее время идущего шага тикает раз в секунду, не дожидаясь событий поллинга
  if (planLiveTimer === null) {
    planLiveTimer = setInterval(() => {
      $$(".plive[data-st]").forEach((el) => {
        el.textContent = `${tr("идёт")} ${planLiveElapsed(el.dataset.st)}`;
      });
    }, 1000);
  }
}

const MEMORY_SYSTEM_FILES = ["inbox.md", "profile.md", "rules.md", "10 now.md", "index.md"];

function planDocBadge(d) {
  const name = String(d).split("/").pop().toLowerCase();
  if (name.includes("черновик") || name.includes("draft")) return tr("черновик");
  if (name.endsWith(".xlsx") || name.endsWith(".xlsm")) return tr("таблица");
  return tr("итог");
}

function planDocsHTML(docs, finalDocs) {
  // созданные схемой файлы: имя + бейдж + «папка» (показать в файловом менеджере) + «открыть»
  const list = [...new Set((docs || []).filter(Boolean))].filter(
    (d) => !MEMORY_SYSTEM_FILES.includes(String(d).split("/").pop().toLowerCase()),
  );
  if (!list.length) return "";
  const finalNames = new Set((finalDocs || []).map((d) => String(d).split("/").pop()));
  const summary = finalNames.size
    ? `<div class="pdsum">${ic("file")}${tr("Итог")}: ${[...finalNames].map((n) => `<b>${esc(n)}</b>`).join(" · ")}</div>`
    : "";
  return `<div class="pdocs">${summary}${list
    .map(
      (d) =>
        `<span class="pdrow"><span class="pdname" title="${esc(d)}">${ic("file")}${esc(String(d).split("/").pop() || d)}</span><i class="pdbadge">${planDocBadge(d)}</i><button class="btn sm" data-reveal="${esc(d)}">${ic("folder")}${tr("папка")}</button><button class="btn sm" data-fopen="${esc(d)}">${ic("ext")}${tr("открыть")}</button></span>`,
    )
    .join("")}</div>`;
}

function planCardHTML(plan, inChat) {
  planLiveTicker();
  const steps = plan.steps || [];
  const est = plan.estimate || {};
  const tone = PLAN_MODES.some((m) => m[0] === plan.id) ? plan.id : "auto";
  const nodes = steps
    .map((s, i) => {
      const e = s.est || {},
        a = s.actual,
        mark = planStepMark(s.status);
      const title = `прогноз ${planTokRange(e)} · ${planSecRange(e)}${a ? ` / факт ${fmtTok(a.tokens || 0, true)} · ${planSecs(a.seconds)}` : ""}`;
      const acts = Math.max(0, Math.round(Number(s.actions) || 0));
      const note =
        String(s.note || "").trim() || (mark && mark[2] !== "ok" && acts ? `${acts} ${planActionsWord(acts)}` : "");
      const live =
        s.status === "running" && s.started
          ? `<small class="plive" data-st="${esc(s.started)}">${tr("идёт")} ${planLiveElapsed(s.started)}</small>${
              s.tools === "all"
                ? `<small class="plive">${tr("вызов")} ${Math.min(acts + 1, 4)} ${tr("из")} 4</small>`
                : ""
            }`
          : "";
      return `<div class="pstep${mark ? " " + mark[2] : ""}" title="${esc(title)}"><span class="pnum">${i + 1}</span><span class="pst"><b>${esc(s.role || "Шаг")}</b>${s.mandatory ? `<i class="pman" title="${tr("Обязательный пункт задачи — выполняется отдельным шагом")}">${tr("обязательный")}</i>` : ""}<small>${esc(s.model_name || s.model || "")}</small>${live}${note ? `<small class="pstepnote">${esc(note)}</small>` : ""}</span>${mark ? planStepStatusHTML(s, mark) : ""}<span class="pest">≈ ${planTokRange(e)} · ${planSecRange(e)}</span></div>`;
    })
    .join("");
  const done = plan.actual;
  const running = plan.status === "running" ? `<span class="pstat">${tr("идёт")}</span>` : "";
  // вне чата шаги свёрнуты: компактные чипы (роль · модель · статус · смета), «шаги» разворачивает полные строки
  const stepCompact = steps
    .map((s, i) => {
      const e = s.est || {},
        mark = planStepMark(s.status);
      return `<span class="pstepc" title="${esc(s.instruction || "")}"><i>${i + 1}</i><b>${esc(s.role || "Шаг")}</b><small>${esc(s.model_name || s.model || "")}</small>${mark && mark[2] && mark[2] !== "ok" ? `<em class="${mark[2]}">${tr(mark[1])}</em>` : ""}<span class="pest">≈ ${planSecRange(e)}</span></span>`;
    })
    .join("");
  const stepsBlock = inChat
    ? `<div class="psteps">${nodes}</div>`
    : `<details class="pstepsd"><summary><span class="pslab">${ic("list")}${tr("шаги")} · ${steps.length}</span><span class="pstepsc">${stepCompact}</span></summary><div class="psteps">${nodes}</div></details>`;
  const stopName = {
    empty_step: "шаг не дал текста",
    timeout: "превышен лимит времени",
    owner: "остановлено владельцем",
    restart: "приложение перезапускалось, прогон прерван",
    failed: "ошибка",
  };
  const stopped =
    plan.status === "stopped" || plan.status === "failed"
      ? `<span class="pstat bad"${plan.stop_reason ? ` title="${esc(stopName[plan.stop_reason] || plan.stop_reason)}"` : ""}>${tr(plan.status === "failed" ? "ошибка" : "остановлено")}</span>`
      : "";
  const status = running + stopped;
  const tokens = `${planTokRange(est)}${done ? ` → ${fmtTok(done.tokens || 0, true)}` : ""}`;
  const secs = `${planSecRange(est)}${done ? ` → ${planSecs(done.seconds)}` : ""}`;
  const ctx = plan.context
    ? `<span class="pctx" title="${tr("В план вошли память о тебе и последние сообщения разговора")}">${ic("mem")}${tr("память + история")}</span>`
    : "";
  const remembered = plan.remembered_count
    ? `<span class="pctx" title="${tr("Файлы схемы добавлены в память владельца")}">${ic("mem")}${tr("Добавлено в память")}: ${plan.remembered_count}</span>`
    : "";
  const modeIcon = (PLAN_MODES.find((m) => m[0] === plan.id) || [])[3] || "flow";
  return `<div class="plancard tone-${tone} ${inChat ? "inchat" : ""}" data-plan="${esc(plan.id || "")}">
    <div class="planh"><span class="planbadge">${ic(modeIcon)}${esc(plan.title || "План")}</span><small>${esc(plan.note || "")}</small>${ctx}${remembered}<span class="ptotals"><span class="ptot" title="${tr("прогноз → факт")}">${ic("clock")}${secs}</span><span class="ptot" title="${tr("прогноз → факт")}">${ic("coin")}${tokens}</span>${status}</span></div>
    ${stepsBlock}
    ${planDocsHTML(plan.docs || [], plan.final_docs || [])}
    ${(plan.warnings || []).length ? `<div class="pwarns" style="border:1px solid #f59e0b;border-radius:8px;padding:6px 10px;margin-top:8px;color:#92400e;background:rgba(245,158,11,.08)">${plan.warnings.map((w) => `⚠ ${esc(w)}`).join("<br>")}</div>` : ""}
    ${!inChat && plan.notice ? `<div class="pwhy" style="color:var(--bad,#c2413d)">⚠ ${esc(plan.notice)}</div>` : ""}
    ${!inChat && plan.why ? `<div class="pwhy">${esc(plan.why)}</div>` : ""}
    ${inChat ? "" : `<div class="pfoot"><span class="phint">${tr("Оценка в диапазоне: минимум — если модели ответят коротко, максимум — если разойдутся")}</span>${plan.doc ? `<button class="btn g sm" data-fopen="${esc(plan.doc)}">${ic("file")}${tr("Документ")}</button>` : ""}<button class="btn sm" data-plan-run="${esc(plan.id || "")}">${tr("Запустить")}</button></div>`}
  </div>`;
}

function planProgressKey(p) {
  return [
    p.status || "",
    p.stop_reason || "",
    (p.steps || []).map((s) => `${s.status || ""}:${(s.actual || {}).seconds ?? ""}:${s.actions || 0}`).join(","),
  ].join("|");
}

function updatePlanProgress(p) {
  if (!p || !Array.isArray(p.steps)) return;
  if (window.selectionActive && window.selectionActive()) return; // do not replace the card under a selection
  const key = planProgressKey(p);
  if (CHAT.planKey === key) return;
  CHAT.planKey = key;
  const msgs = $("#msgs");
  const card = $$("#msgs .plancard").pop();
  if (!msgs || !card) return;
  const stick = msgsNearBottom();
  const top = msgs.scrollTop;
  const holder = document.createElement("div");
  holder.innerHTML = planCardHTML(p, true);
  const next = holder.firstElementChild;
  if (!next) return;
  card.replaceWith(next);
  if (stick) scrollEnd();
  else msgs.scrollTop = top; // do not pull the owner out of what he is reading
}

function planModesHTML() {
  return `<div class="pmodes">${PLAN_MODES.map(
    ([v, title, sub, icon]) =>
      `<button type="button" class="pmode ${PLAN_MODE === v ? "on" : ""}" data-pm="${v}"><b>${ic(icon)}${tr(title)}</b><small>${tr(sub)}</small></button>`,
  ).join("")}</div>`;
}

function planClose() {
  const m = $("#planm");
  if (m) m.remove();
}

function planOpen(prefill = "") {
  planClose();
  const pop = document.createElement("div");
  pop.className = "modal planm";
  pop.id = "planm";
  pop.innerHTML = `<div class="card planc">
    <button class="lmx" data-x title="${tr("Закрыть")}">×</button>
    <div class="planhead">
      <span class="planic">${ic("flow")}</span>
      <div class="planht">
        <h2>${tr("Схема задачи")}</h2>
        <p class="hint">${tr("Опиши задачу — Mnemai разложит её на шаги, подберёт ИИ из подключённых и покажет время и токены.")}</p>
      </div>
    </div>
    <div id="planscreen1">
      <div class="planbox">
        <div class="pset"><span class="psetl">${ic("edit")}${tr("Задача")}</span><textarea id="plantask" class="planinp" rows="4" placeholder="${tr("Например: разбери договоры в папке, найди риски и сделай короткий отчёт")}"></textarea></div>
        ${planWhoHTML()}
      </div>
      <div class="planfoot">
        <div class="pset"><span class="psetl">${ic("mem")}${tr("Учтём")}</span><div class="plannote">${ic("mem")}${tr("память и историю разговора")} · ${ic("users")}${tr("исполнителей из подключённых ИИ")}</div></div>
        <div class="planacts">
          <button class="btn l" id="plango">${ic("flow")}<span>${tr("Сгенерировать")}</span></button>
        </div>
      </div>
      <div id="planout" class="pnout"></div>
    </div>
    <div id="planscreen2" hidden>
      <div class="plan2head"><h2>${tr("Шаги и исполнители")}</h2><p class="hint">${tr("Проверь шаги, поправь промт или исполнителя — и запускай.")}</p></div>
      <div id="plansteps" class="pnout"></div>
      <div class="planfoot plan2foot">
        <button class="btn g" id="planback">${ic("left")}<span>${tr("Назад")}</span></button>
        <button class="btn l" id="planlaunch">${ic("flow")}<span>${tr("Запустить")}</span></button>
      </div>
    </div>
  </div>`;
  document.body.appendChild(pop);
  $("[data-x]", pop).onclick = planClose;
  pop.onclick = (e) => {
    if (e.target === pop) planClose();
  };
  $("#plango", pop).onclick = planPropose;
  $("#planback", pop).onclick = planBack;
  $("#planlaunch", pop).onclick = planLaunch;
  planWhoWire(pop);
  loadPlanModels();
  const task = typeof prefill === "string" ? prefill.trim() : "";
  const inp = $("#plantask", pop);
  if (inp && task) inp.value = task; // rebuild from the result card: pre-filled, nothing runs by itself
  setTimeout(() => {
    const f = $("#plantask", pop);
    if (f) f.focus();
  }, 60);
}

function planStepModelChip(step) {
  const rec = (PLAN_RECS || {})[PLAN_MODE];
  const recommended = rec && rec.model === step.model;
  return `<span class="pstepm ${recommended ? "rec" : ""}">${esc(step.model_name || step.model || "")}${recommended ? ` <i>${tr("рекомендована")}</i>` : ""}</span>`;
}

function planSteps2HTML(plan) {
  return (plan.steps || [])
    .map((s, i) => {
      const e = s.est || {};
      return `<details class="pstep2" ${i === 0 ? "open" : ""}>
      <summary><span class="pnum">${i + 1}</span><b>${esc(s.role || "Шаг")}</b>${s.mandatory ? `<i class="pman">${tr("обязательный")}</i>` : ""}${planStepModelChip(s)}<span class="pest">≈ ${planSecRange(e)}</span></summary>
      <div class="pstep2b">
        <textarea class="inp pstepinstr" rows="3" data-step="${i}" disabled>${esc(s.instruction || "")}</textarea>
        <div class="pstep2acts">
          <label>${tr("Исполнитель")}</label>
          <select class="inp" data-sm="${i}">${planModelOptions(s.model)}</select>
          <button class="btn sm" data-pedit="${i}">${tr("изменить")}</button>
          <button class="btn g sm" data-pok="${i}" hidden>${tr("готово")}</button>
        </div>
      </div>
    </details>`;
    })
    .join("");
}

function renderPlanSteps2(plan) {
  const out = $("#plansteps");
  if (!out) return;
  out.innerHTML = planSteps2HTML(plan);
  $$("[data-sm]", out).forEach((sel) => {
    sel.onchange = () => {
      const i = Number(sel.dataset.sm);
      const rows = PLAN_MODELS.length ? PLAN_MODELS : planWhoList();
      const m = rows.find((x) => x.model === sel.value);
      const s = (plan.steps || [])[i];
      if (s && m) {
        s.model = m.model;
        s.model_name = m.name;
        s.provider = m.provider;
        // чип модели в строке обновляется
        const chip = sel.closest(".pstep2").querySelector("summary .pstepm");
        if (chip) chip.outerHTML = planStepModelChip(s);
      }
    };
  });
  $$("[data-pedit]", out).forEach((b) => {
    b.onclick = () => {
      const i = Number(b.dataset.pedit);
      const box = b.closest(".pstep2");
      const ta = $(".pstepinstr", box),
        ok = $("[data-pok]", box);
      if (ta) ta.disabled = false;
      if (ok) ok.hidden = false;
      b.hidden = true;
    };
  });
  $$("[data-pok]", out).forEach((b) => {
    b.onclick = () => {
      const i = Number(b.dataset.pok);
      const box = b.closest(".pstep2");
      const ta = $(".pstepinstr", box),
        ed = $("[data-pedit]", box);
      const s = (plan.steps || [])[i];
      if (s && ta) s.instruction = ta.value.trim();
      if (ta) ta.disabled = true;
      if (ed) ed.hidden = false;
      b.hidden = true;
    };
  });
}

function planBack() {
  $("#planscreen2").hidden = true;
  $("#planscreen1").hidden = false;
}

function planLaunch() {
  const plan = PLAN_PLANS.find((p) => p.id === PLAN_MODE) || PLAN_PLANS[0];
  if (!plan) return toast(tr("Сначала сгенерируй схему"));
  planApply(plan);
}

async function planPropose() {
  const task = ($("#plantask") || {}).value?.trim() || "";
  const out = $("#planout");
  if (!task) return toast(tr("Напиши задачу"));
  const b = $("#plango");
  if (!b || b.disabled) return;
  const was = b.textContent;
  b.disabled = true;
  b.textContent = tr("Подбираю…");
  if (out)
    out.innerHTML = `<div class="planwait"><i class="planspin"></i><span>${tr("Подбираю исполнителей из подключённых ИИ…")}</span></div>`;
  try {
    const r = await post("/api/plan/propose", {
      task,
      chat: CHAT.id || "",
      planner: PLAN_WHO,
      mode: PLAN_MODE,
    });
    PLAN_TASK = task;
    PLAN_PLANS = r.plans || [];
    if (out) out.innerHTML = "";
    // экран 2 в той же карточке: только выбранный режим, без карточек-вариантов
    const chosen = PLAN_PLANS.find((p) => p.id === PLAN_MODE) || PLAN_PLANS[0];
    if (chosen) {
      renderPlanSteps2(chosen);
      $("#planscreen1").hidden = true;
      $("#planscreen2").hidden = false;
    } else if (out) {
      out.innerHTML = `<p class="hint">${tr("Не удалось собрать варианты — попробуй ещё раз.")}</p>`;
    }
  } catch (e) {
    toast(e.message);
    if (out) out.innerHTML = `<p class="hint">${esc(e.message)}</p>`;
  } finally {
    b.disabled = false;
    b.textContent = was;
  }
}

function planWhoList() {
  return (CHAT.providers || [])
    .filter((p) => p.ready)
    .flatMap((p) =>
      (p.models || []).map((m) => ({
        model: p.id + ":" + m.id,
        v: p.id + ":" + m.id,
        pid: p.id,
        name: m.name,
        provider: p.name,
        free: ["local", "ollama", "strata"].includes(p.id),
        tier: ["local", "ollama", "strata"].includes(p.id) ? 1 : 3,
        price_in: 0,
        price_out: 0,
      })),
    );
}

let PLAN_MODELS = [];

function planHasLocal() {
  const models = PLAN_MODELS.length ? PLAN_MODELS : planWhoList();
  return models.some((m) => m.free || ["local", "ollama", "strata"].includes(m.pid));
}

function planWhoLabel() {
  // вручную выбранная модель — показать её; иначе — конкретную рекомендованную модель выбранного режима
  if (PLAN_WHO && !["auto", "strong", "medium", "local"].includes(PLAN_WHO)) {
    const m = PLAN_MODELS.find((x) => x.model === PLAN_WHO) || planWhoList().find((x) => x.v === PLAN_WHO);
    return m ? `${m.name} · ${m.provider}` : PLAN_WHO;
  }
  const rec = (PLAN_RECS || {})[PLAN_MODE];
  if (rec) return `${rec.name} · ${rec.provider}`;
  const mode = PLAN_MODES.find((m) => m[0] === PLAN_MODE);
  return mode ? tr(mode[1]) : tr("Автоматическая");
}

function planWhoHTML() {
  const models = planWhoList();
  if (
    !["auto", "strong", "medium", "local"].includes(PLAN_WHO) &&
    !models.some((m) => m.v === PLAN_WHO) &&
    !PLAN_MODELS.some((m) => m.model === PLAN_WHO)
  )
    PLAN_WHO = "auto";
  const customOn = !["auto", "strong", "medium", "local"].includes(PLAN_WHO);
  return `<div class="planwho">
    <div class="planwhoh"><span>${ic("users")}${tr("Исполнитель")}</span><small>${tr("Режим определяет, кто делает шаги: Mnemai подберёт конкретные модели")}</small></div>
    <div class="planwholine"><b id="planwholabel">${esc(planWhoLabel())}</b> · <a href="#" id="planwhoswitch">${tr("сменить")}</a></div>
    <div class="planwhoopts" id="planwhoopts" hidden>
      ${planModesHTML()}
      <button type="button" class="pwopt pwoptall ${customOn ? "on" : ""}" id="planwhoall"><b>${tr("Все модели")}</b><small id="planwhopick">${esc(planWhoLabel())}</small></button>
    </div>
    <div class="planwhoinfo" id="planwhoinfo"></div>
  </div>`;
}

function planWhoWire(pop) {
  $$("[data-pm]", pop).forEach(
    (b) =>
      (b.onclick = () => {
        PLAN_MODE = b.dataset.pm;
        LS.set("plan_mode", PLAN_MODE);
        PLAN_WHO = PLAN_MODE_WHO[PLAN_MODE] || "auto";
        if (PLAN_WHO === "local" && !planHasLocal()) PLAN_WHO = "auto"; // нет локальных — auto
        LS.set("plan_who", PLAN_WHO);
        $$("[data-pm]", pop).forEach((x) => x.classList.toggle("on", x === b));
        const all = $("#planwhoall", pop);
        if (all) all.classList.remove("on");
        const lbl = $("#planwholabel", pop);
        if (lbl) lbl.textContent = planWhoLabel();
        const pick = $("#planwhopick", pop);
        if (pick) pick.textContent = planWhoLabel();
        const info = $("#planwhoinfo", pop);
        if (info) info.textContent = "";
      }),
  );
  const all = $("#planwhoall", pop);
  if (all) all.onclick = () => planModelPicker();
  const sw = $("#planwhoswitch", pop);
  if (sw)
    sw.onclick = (e) => {
      e.preventDefault();
      const opts = $("#planwhoopts", pop);
      if (opts) opts.hidden = !opts.hidden;
    };
}

async function loadPlanModels() {
  try {
    const r = await api("/api/plan/models");
    PLAN_MODELS = r.models || [];
    PLAN_RECS = r.recommended || {};
    if (!PLAN_RECS.auto && r.recommended_auto) PLAN_RECS.auto = r.recommended_auto; // обратная совместимость
  } catch (e) {
    PLAN_MODELS = [];
    PLAN_RECS = {};
  }
  const pick = $("#planwhopick");
  if (pick) pick.textContent = planWhoLabel();
  const lbl = $("#planwholabel");
  if (lbl) lbl.textContent = planWhoLabel();
}

function planPrice(v) {
  const n = Number(v) || 0;
  if (!n) return "$0";
  return n < 1 ? `$${n.toFixed(2)}` : `$${n.toFixed(2)}`;
}

function planKind(m) {
  if (m.free) return tr("локальная · бесплатно");
  return m.tier >= 3 ? tr("сильная") : m.tier === 2 ? tr("средняя") : tr("дешёвая");
}

function planRole(m) {
  if (m.free) return tr("черновик и проверка");
  return m.tier >= 3 ? tr("план и критика") : m.tier === 2 ? tr("план и шаги") : tr("быстрые шаги");
}

function planModelPicker() {
  const old = $("#planpick");
  if (old) {
    old.remove();
    return;
  }
  const pop = document.createElement("div");
  pop.className = "modal planpick";
  pop.id = "planpick";
  pop.innerHTML = `<div class="card ppcard">
    <button class="lmx" data-x title="${tr("Закрыть")}">×</button>
    <h2>${tr("Планировщик (необязательно)")}</h2>
    <p class="hint">${tr("По умолчанию Mnemai выбирает сам. Здесь можно задать вручную, кто будет подбирать исполнителей шагов; цены — ориентир за 1 млн токенов.")}</p>
    <input class="inp" id="ppsearch" placeholder="${tr("Поиск по модели или провайдеру")}">
    <div class="ppwrap"><table class="pptable"><thead><tr><th>${tr("Модель")}</th><th>${tr("Провайдер")}</th><th>${tr("Вход / 1М")}</th><th>${tr("Выход / 1М")}</th><th>${tr("Хорошо для")}</th><th>${tr("Класс")}</th><th></th></tr></thead><tbody id="pprows"></tbody></table></div>
    <p class="ppnote" id="ppmore"></p>
    <p class="ppnote">${tr("Цены — ориентир по прайсу API; Claude Code по подписке и локальные модели — $0.")}</p>
  </div>`;
  document.body.appendChild(pop);
  const close = () => pop.remove();
  $("[data-x]", pop).onclick = close;
  pop.onclick = (e) => {
    if (e.target === pop) close();
  };
  const rows = PLAN_MODELS.length ? PLAN_MODELS : planWhoList();
  const draw = () => {
    const q = ($("#ppsearch", pop).value || "").trim().toLowerCase();
    const junk = (m) => /preview|:free$|test/i.test(String(m.model || "") + " " + String(m.name || ""));
    const all = rows
      .filter((m) => !q || (m.name + " " + m.provider + " " + m.model).toLowerCase().includes(q))
      .filter((m) => q || !junk(m))
      .sort(
        (a, b) =>
          (b.tier || 0) - (a.tier || 0) ||
          (a.free === b.free ? a.price_in - b.price_in : a.free ? 1 : -1) ||
          a.name.localeCompare(b.name),
      );
    const list = all.slice(0, 60);
    const more = $("#ppmore", pop);
    if (more)
      more.textContent = all.length > 60 ? `${tr("Показаны первые 60 из")} ${all.length} — ${tr("уточни поиск.")}` : "";
    $("#pprows", pop).innerHTML = list.length
      ? list
          .map(
            (m) =>
              `<tr class="${m.model === PLAN_WHO ? "cur" : ""}"><td><b>${esc(m.name)}</b><small>${esc(m.model.split(":").slice(1).join(":"))}</small></td><td>${esc(m.provider)}</td><td>${planPrice(m.price_in)}</td><td>${planPrice(m.price_out)}</td><td>${planRole(m)}</td><td><span class="pptag ${m.free ? "free" : m.tier >= 3 ? "strong" : "cheap"}">${planKind(m)}</span></td><td><button class="btn sm" data-pick="${esc(m.model)}">${m.model === PLAN_WHO ? tr("Выбрана") : tr("Выбрать")}</button></td></tr>`,
          )
          .join("")
      : `<tr><td colspan="7" class="ppempty">${tr("Ничего не нашлось")}</td></tr>`;
    $$("[data-pick]", pop).forEach((b) => {
      b.onclick = () => {
        PLAN_WHO = b.dataset.pick;
        LS.set("plan_who", PLAN_WHO);
        close();
        const main = $("#planwhoopts");
        if (main) {
          // чип режима остаётся выбранным как есть, но метка показывает выбранную модель
          const allb = $("#planwhoall", main);
          if (allb) {
            allb.classList.add("on");
            const lbl = $("#planwhopick", main);
            if (lbl) lbl.textContent = planWhoLabel();
          }
        }
        const info = $("#planwhoinfo");
        if (info) info.textContent = `${tr("Планировщик")}: ${planWhoLabel()}`;
        const lbl2 = $("#planwholabel");
        if (lbl2) lbl2.textContent = planWhoLabel();
      };
    });
  };
  $("#ppsearch", pop).oninput = draw;
  draw();
  $("#ppsearch", pop).focus();
}

function planModelOptions(current) {
  const rows = PLAN_MODELS.length ? PLAN_MODELS : planWhoList();
  return rows
    .map(
      (m) =>
        `<option value="${esc(m.model)}"${m.model === current ? " selected" : ""}>${esc(m.name)} · ${esc(m.provider)}</option>`,
    )
    .join("");
}

async function planApply(plan) {
  plan.task = PLAN_TASK;
  const b = $("#planlaunch");
  if (b) {
    b.disabled = true;
    b.textContent = tr("Запускаю…");
  }
  try {
    CHAT.reading = false;
    const r = await post("/api/plan/run", { chat: CHAT.id || "", plan });
    planClose();
    CHAT.planKey = "";
    if (r.chat) await viewChat(r.chat); // show the plan card with statuses immediately, not only at the end
    CHAT.reading = false;
    scrollEnd();
    poll();
  } catch (e) {
    toast(e.message);
    if (b) {
      b.disabled = false;
      b.textContent = tr("Запустить");
    }
  }
}
