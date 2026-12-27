/* Tally — thin client. Sums, months and categories all come from the API. */
"use strict";

const TABS = [["home", "Home", "home"], ["activity", "Activity", "list"], ["plan", "Plan", "target"],
              ["trends", "Trends", "bars"], ["bank", "Bank", "bank"]];

// ── Helpers ─────────────────────────────────────────────────────────────────
function money(n, digits = 2) {
  const text = Math.abs(n).toLocaleString("en", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  return `${n < 0 ? "−" : ""}$${text}`;
}
// "2026-12-18" is a day on the calendar, not a moment, so no time zone comes in.
const dayDate = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d); };
const shortDay = (iso) => dayDate(iso).toLocaleDateString("en", { month: "short", day: "numeric", year: "numeric" });
function dayName(iso, today) {
  const days = Math.round((dayDate(today) - dayDate(iso)) / 864e5);
  return days === 0 ? "Today" : days === 1 ? "Yesterday"
    : dayDate(iso).toLocaleDateString("en", { weekday: "short", month: "short", day: "numeric",
      ...(iso.slice(0, 4) !== today.slice(0, 4) && { year: "numeric" }) });
}
const field = (label, name, value = "", attrs = "") =>
  `<label class="field">${esc(label)}<input name="${name}" value="${esc(value)}" autocomplete="off" ${attrs}></label>`;
const MONEY = 'inputmode="decimal" placeholder="0.00"';
const select = (label, name, options, chosen) =>
  `<label class="field">${esc(label)}<select name="${name}">${options.map(([v, t]) =>
    `<option value="${esc(v)}"${String(v) === String(chosen ?? "") ? " selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
const note = '<p class="note" id="note" role="status"></p>';
const values = (form) => Object.fromEntries([...new FormData(form)].map(([k, v]) => [k, v.trim()]));

// A form in a sheet: `send` does the work, and a problem shows beside the button.
function formSheet(title, html, send) {
  const dialog = openSheet(title, `<form novalidate>${html}</form>`);
  $("form", dialog).onsubmit = async (e) => {
    e.preventDefault();
    const buttons = e.target.querySelectorAll("button");
    buttons.forEach((b) => { b.disabled = true; });
    try { await send(values(e.target)); } catch (err) {
      const n = $("#note", dialog);
      if (n) { n.textContent = err.message; n.classList.add("bad"); }
    }
    buttons.forEach((b) => { b.disabled = false; });
  };
  return dialog;
}
const SAVE = (text = "Save", before = "") => `${note}<div class="btns">${before}<button class="btn main">${text}</button></div>`;
const refresh = () => SCREENS[shown()].load();

let _categories = null;
const categories = async () => (_categories ||= (await api("categories")).categories.map((c) => [c.name, c.name]));

// Things being deleted stay hidden while Undo is still on offer.
const gone = new Set();
async function removeLater(key, text, path, body) {
  await closeLayer();
  gone.add(key);
  refresh();
  const back = () => { gone.delete(key); refresh(); };
  snack(text, { action: "Undo", onAction: back, later: () => {
    api(path, "DELETE", body).then(back).catch((e) => { back(); problem(e); });
  } });
}

// ── One line of money ───────────────────────────────────────────────────────
function line(t, detail) {
  const kind = { income: "in", transfer: "moved" }[t.type] || "";
  return `<button class="line" data-act="edit" data-id="${t.id}"><span><b>${esc(t.description || t.category)}</b>
    <small>${esc(detail ?? (t.category || "Other"))}</small></span><strong class="${kind}">${t.type === "income" ? "+" : ""}${money(t.amount)}</strong></button>`;
}
const kept = (list) => list.filter((t) => !gone.has(`t${t.id}`));

// ── Home ────────────────────────────────────────────────────────────────────
let home = null;
SCREENS.home = {
  draw() {
    setView(`${header("Tally", iconButton("plus", "Add a transaction", "add"))}<main id="body" class="body flush"></main>`);
    drawHome();
  },
  load: () => api("dashboard").then((d) => { home = d; drawHome(); })
    .catch((e) => home ? problem(e) : setBody("home", failed(e, "reload"))),
};
ACT.reload = () => refresh();
function drawHome() {
  const d = home;
  if (!d) return;
  const c = d.compare, recent = kept(d.recent);
  const nothing = !d.recent.length && d.stacks.months.every((m) => !m.coins);
  const words = !c ? "" : c.pct === 0 ? `Level with this point in ${c.month}`
    : `${Math.abs(c.pct)}% ${c.pct < 0 ? "less" : "more"} than at this point in ${c.month}`;
  const top = `<section class="band spent"><p>Spent in ${esc(d.short)}</p>
    <strong class="${d.summary.expense >= 1e5 ? "long" : ""}">${money(d.summary.expense)}</strong>${words ? `<p>${esc(words)}</p>` : ""}
    ${nothing ? "" : `<div class="stacks">${d.stacks.months.map((m) => `<button data-act="monthTrends" data-v="${m.month}"
      ${m.month === d.month ? 'aria-current="true"' : ""} aria-label="${esc(m.label)}, ${money(m.expense, 0)} spent">${"<i></i>".repeat(m.coins)}<span>${esc(m.label)}</span></button>`).join("")}</div>
    <p class="key">Each coin is about ${money(d.stacks.worth, 0)}</p>`}</section>`;
  if (nothing) {
    return setBody("home", top + (d.inbox_set
      ? empty("Nothing here yet", "Sync your bank emails, or add something by hand.", button("Sync now", "sync"))
      : empty("Connect your bank emails", "Tally reads the alerts your bank sends you and adds each purchase here.", button("Connect", "inbox"))));
  }
  setBody("home", `${top}<div class="pad">
    ${d.breakdown.length ? `<h2>This month</h2>${d.breakdown.slice(0, 5).map((b) =>
      `<button class="line" data-act="category" data-v="${esc(b.category)}" data-month="${d.month}"><span><b>${esc(b.category)}</b></span><strong>${money(b.total)}</strong></button>`).join("")}
      ${d.breakdown.length > 5 ? `<button class="link" data-act="monthTrends" data-v="${d.month}">See all ${d.breakdown.length}</button>` : ""}` : ""}
    ${d.summary.income ? `<h2>Money in</h2><div class="line"><span><b>Received</b></span><strong class="in">+${money(d.summary.income)}</strong></div>
      <div class="line"><span><b>${d.summary.balance < 0 ? "Spent beyond that" : "Left after spending"}</b></span><strong>${money(Math.abs(d.summary.balance))}</strong></div>` : ""}
    ${recent.length ? `<h2>Latest</h2>${recent.map((t) => line(t, facts(t.category, dayName(t.date, d.today)))).join("")}` : ""}
    ${d.tips.length ? `<h2>Worth knowing</h2>${d.tips.map((t) => `<div class="tip ${t.severity}">${icon(t.severity === "warn" ? "warn" : "check", 20, 2)}
      <div><b>${esc(t.title)}</b><p>${esc(t.body)}</p></div></div>`).join("")}` : ""}</div>`);
}
ACT.monthTrends = (el) => { trends.month = el.dataset.v; trends.d = null; show("trends"); };
ACT.category = async (el) => {
  const { v, month } = el.dataset;
  if ($("#sheet").open) await closeLayer();
  Object.assign(activity, { type: "expense", category: v, month, search: "", finding: false, d: null });
  show("activity");
};

// ── Activity ────────────────────────────────────────────────────────────────
const KINDS = [["", "All"], ["expense", "Spent"], ["income", "Received"], ["transfer", "Moved"]];
const activity = { type: "", category: "", month: null, search: "", finding: false, months: [], d: null, ask: 0 };
SCREENS.activity = { draw: drawActivity, load: () => loadActivity() };
function drawActivity() {
  const a = activity;
  setView(`${a.finding
    ? `<header class="top band finding"><input class="find" type="search" aria-label="Search" placeholder="Search" value="${esc(a.search)}" enterkeyhint="search">${iconButton("x", "Close search", "findEnd")}</header>`
    : header("Activity", iconButton("search", "Search", "find") + iconButton("plus", "Add a transaction", "add"))}
    <div class="tabs band">${KINDS.map(([v, t]) => `<button data-act="kind" data-v="${v}" aria-pressed="${v === a.type}">${t}</button>`).join("")}</div>
    <main id="body" class="body"></main>`);
  drawList();
}
async function loadActivity(more) {
  const a = activity, ask = ++a.ask;
  try {
    if (!more) {
      a.months = (await api("months")).months;
      // First time in: the newest month there is anything in.
      if (a.month === null) a.month = a.months[0]?.month || "";
    }
    const q = new URLSearchParams({ limit: more ? 100 : Math.max(100, a.d?.transactions.length || 0), offset: more ? a.d.transactions.length : 0 });
    for (const k of ["type", "category", "month", "search"]) if (a[k]) q.set(k, a[k]);
    const d = await api(`transactions?${q}`);
    if (ask !== a.ask) return;                 // a newer question was asked meanwhile
    if (more) d.transactions = [...a.d.transactions, ...d.transactions];
    a.d = d;
    drawList();
  } catch (e) { a.d ? problem(e) : setBody("activity", failed(e, "reload")); }
}
function drawList() {
  const a = activity, d = a.d;
  if (!d) return;
  const known = a.months.some((m) => m.month === a.month);
  const months = [["", "All months"], ...a.months.map((m) => [m.month, m.label]), ...(a.month && !known ? [[a.month, a.month]] : [])];
  const sum = a.type === "income" ? [d.income, "received"] : a.type === "transfer" ? [d.moved, "moved"] : [d.spent, "spent"];
  let last = "";
  const rows = kept(d.transactions).map((t) => {
    const day = t.date === last ? "" : `<h3 class="day">${esc(dayName(t.date, d.today))}</h3>`;
    last = t.date;
    return day + line(t);
  }).join("");
  const filtered = a.search || a.category || a.type;
  setBody("activity", `<div class="pick"><select aria-label="Month" id="monthPick">${months.map(([v, t]) =>
      `<option value="${v}"${v === a.month ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>
    <p>${money(sum[0])}<small>${sum[1]}</small></p></div>
    ${a.category ? `<button class="chip" data-act="allCategories" aria-label="Stop showing only ${esc(a.category)}">${esc(a.category)}${icon("x", 18)}</button>`
      : d.unsorted && !a.search && (!a.type || a.type === "expense") ? `<button class="notice" data-act="sort"><span>${plural(d.unsorted, "purchase needs", "purchases need")} a category</span>${icon("chev", 18)}</button>` : ""}
    <div class="pad">${rows || empty(filtered ? "Nothing matches" : "Nothing here yet", filtered ? "Try another month or filter." : "Sync your bank emails, or add something by hand.")}
    ${d.more ? '<button class="link" data-act="more">Show more</button>' : ""}</div>`);
}
const refilter = (change) => { Object.assign(activity, change, { d: null }); drawActivity(); loadActivity(); };
document.addEventListener("change", (e) => { if (e.target.id === "monthPick") refilter({ month: e.target.value }); });
ACT.kind = (el) => refilter({ type: el.dataset.v, category: "" });
ACT.allCategories = () => refilter({ category: "" });
ACT.sort = () => refilter({ category: "Other", type: "expense" });
ACT.more = (el) => { el.disabled = true; loadActivity(true); };
ACT.find = () => { activity.finding = true; drawActivity(); $(".find").focus(); };
ACT.findEnd = () => refilter({ finding: false, search: "" });
let _typing;
document.addEventListener("input", (e) => {
  if (!e.target.matches(".find")) return;
  activity.search = e.target.value.trim();
  clearTimeout(_typing);
  _typing = setTimeout(() => loadActivity(), 250);
});

// ── Adding and editing ──────────────────────────────────────────────────────
const TYPES = [["expense", "Spent"], ["income", "Received"], ["transfer", "Moved"]];
ACT.add = () => entrySheet();
ACT.edit = async (el) => {
  try { entrySheet(await api(`transactions/${el.dataset.id}`)); } catch (e) { problem(e); }
};
async function entrySheet(t) {
  let cats, events, today;
  try {
    [cats, { events }, today] = await Promise.all([categories(), api("events"), t ? null : api("dashboard").then((d) => d.today)]);
  } catch (e) { return problem(e); }
  const type = t?.type || "expense";
  const dialog = formSheet(t ? "Edit" : "Add", `${seg("Kind", "entryType", TYPES, type)}<input type="hidden" name="type" value="${type}">
    ${field("Amount", "amount", t ? t.amount.toFixed(2) : "", MONEY)}
    ${field("Description", "description", t?.description, 'autocapitalize="sentences"')}
    ${select("Category", "category", cats, t ? t.category || "Other" : "Other")}
    ${field("Date", "date", t?.date || today, 'type="date"')}
    ${events.length ? select("Event", "event_id", [["", "None"], ...events.map((e) => [e.id, e.name])], t?.event_id) : ""}
    ${SAVE(t ? "Save" : "Add", t ? `<button type="button" class="btn bad" data-act="deleteEntry" data-id="${t.id}">Delete</button>` : "")}`,
  async (v) => {
    if ("event_id" in v) v.event_id ||= null;
    const r = await api(t ? `transactions/${t.id}` : "transactions", t ? "PUT" : "POST", v);
    await closeLayer();
    snack(t ? "Saved" : `Added under ${r.category}`);
    refresh();
  });
  // Suggest a category from the description, until one is picked by hand.
  let picked = !!t, timer;
  const form = $("form", dialog);
  form.category.onchange = () => { picked = true; };
  form.description.oninput = () => {
    clearTimeout(timer);
    if (picked || form.type.value !== "expense" || form.description.value.trim().length < 3) return;
    timer = setTimeout(async () => {
      const r = await api("transactions/classify", "POST", { description: form.description.value }).catch(() => null);
      if (r && !picked && form.isConnected) form.category.value = r.category;
    }, 500);
  };
}
ACT.entryType = (el) => {
  for (const b of el.parentElement.children) b.setAttribute("aria-pressed", b === el);
  const form = el.closest("form"), was = form.category.value, type = form.type.value = el.dataset.v;
  const usual = { income: "Salary / Income", transfer: "Transfer", expense: "Other" };
  if (Object.values(usual).includes(was)) form.category.value = usual[type];
};
ACT.deleteEntry = (el) => removeLater(`t${el.dataset.id}`, "Deleted", `transactions/${el.dataset.id}`);

// ── Plan: budgets, goals, events ────────────────────────────────────────────
const PLANS = { budgets: ["Budgets", "Add a budget"], goals: ["Goals", "Add a goal"], events: ["Events", "Add an event"] };
const plan = { part: "budgets", month: "", budgets: null, goals: null, events: null };
SCREENS.plan = { draw: drawPlan, load: loadPlan };
function monthBar(d, act, total, detail) {
  return `<div class="month band"><button class="ib" data-act="${act}" data-v="${d.prev}" aria-label="Earlier month">${icon("back")}</button>
    <span>${esc(d.label)}<strong>${total}</strong>${detail ? esc(detail) : ""}</span>
    <button class="ib" data-act="${act}" data-v="${d.next || ""}" aria-label="Later month"${d.next ? "" : " disabled"}>${icon("chev")}</button></div>`;
}
function drawPlan() {
  setView(`${header("Plan", iconButton("plus", PLANS[plan.part][1], "addPlan"))}
    <div class="tabs band">${Object.entries(PLANS).map(([id, [t]]) => `<button data-act="part" data-v="${id}" aria-pressed="${id === plan.part}">${t}</button>`).join("")}</div>
    <main id="body" class="body flush"></main>`);
  drawPart();
}
async function loadPlan() {
  const part = plan.part, month = plan.month;
  try {
    const d = await api(part === "budgets" ? `budgets?month=${month}` : part);
    if (part === "budgets" && month !== plan.month) return;
    plan[part] = d;
    if (part === plan.part) drawPart();
  } catch (e) { plan[part] ? problem(e) : setBody("plan", failed(e, "reload")); }
}
ACT.part = (el) => { plan.part = el.dataset.v; drawPlan(); loadPlan(); };
ACT.planMonth = (el) => { plan.month = el.dataset.v; loadPlan(); };
ACT.addPlan = () => ({ budgets: () => budgetSheet(), goals: goalSheet, events: eventSheet })[plan.part]();
const drawPart = () => plan[plan.part] && { budgets: drawBudgets, goals: drawGoals, events: drawEvents }[plan.part](plan[plan.part]);

function drawBudgets(d) {
  const list = d.status.filter((b) => !gone.has(`b${d.month}${b.category}`));
  const left = d.budget - d.spent;
  setBody("plan", monthBar(d, "planMonth", list.length ? money(Math.abs(left)) : "No budgets",
      list.length ? left < 0 ? `over your ${money(d.budget, 0)} limit` : `left of ${money(d.budget, 0)}` : "")
    + (list.length ? `<div class="pad">${list.map((b) => {
      const words = b.state === "over" ? `Over by ${money(-b.remaining)}`
        : `${money(b.remaining)} left${b.forecast > b.budget ? `, on course for ${money(b.forecast, 0)}` : ""}`;
      return `<button class="bar" data-act="budget" data-v="${esc(b.category)}"><span><span>${esc(b.category)}</span><span>${money(b.spent, 0)} of ${money(b.budget, 0)}</span></span>
        <span class="track ${b.state}"><i style="width:${Math.min(b.pct * 100, 100)}%"></i></span><small class="${b.state === "over" ? "bad" : ""}">${words}</small></button>`;
    }).join("")}</div>`
      : empty("Set a limit for a category", "Tally shows how much of it is left as the month goes on.",
        d.can_copy ? button(`Copy from ${d.prev_label.split(" ")[0]}`, "copyBudgets") : button("Add a budget", "addPlan"))));
}
ACT.copyBudgets = async () => {
  const d = plan.budgets;
  try {
    const r = await api("budgets/copy", "POST", { from_month: d.prev, to_month: d.month });
    snack(`Copied ${plural(r.copied, "budget")}`);
    loadPlan();
  } catch (e) { problem(e); }
};
ACT.budget = (el) => budgetSheet(plan.budgets.status.find((b) => b.category === el.dataset.v));
async function budgetSheet(b) {
  const d = plan.budgets;
  if (!d) return;
  const used = new Set(d.status.map((s) => s.category));
  let cats = [];
  try { if (!b) cats = (await categories()).filter(([c]) => !used.has(c) && !["Transfer", "Salary / Income", "Freelance"].includes(c)); } catch (e) { return problem(e); }
  formSheet(b ? b.category : "New budget", `${b ? `<p class="note">${money(b.spent)} spent in ${esc(d.label)}.</p>` : select("Category", "category", cats)}
    ${field("Limit for the month", "amount", b ? b.budget.toFixed(2) : "", MONEY)}
    ${b ? `<button type="button" class="link" data-act="category" data-v="${esc(b.category)}" data-month="${d.month}">See the purchases</button>` : ""}
    ${SAVE("Save", b ? `<button type="button" class="btn bad" data-act="deleteBudget" data-v="${esc(b.category)}">Remove</button>` : "")}`,
  async (v) => {
    await api("budgets", "POST", { month: d.month, category: b?.category, ...v });
    await closeLayer();
    snack("Budget saved");
    refresh();
  });
}
ACT.deleteBudget = (el) => {
  const body = { month: plan.budgets.month, category: el.dataset.v };
  removeLater(`b${body.month}${body.category}`, "Budget removed", "budgets", body);
};

const coins = (pct) => `<span class="coins" role="img" aria-label="${pct} percent saved">${
  Array.from({ length: 10 }, (_, i) => `<i${i < Math.floor(pct / 10) ? ' class="on"' : ""}></i>`).join("")}</span>`;
function drawGoals({ goals }) {
  const list = goals.filter((g) => !gone.has(`g${g.id}`));
  setBody("plan", list.length ? `<div class="pad">${list.map((g) =>
    `<button class="bar goal" data-act="goal" data-id="${g.id}"><span><span>${esc(g.name)}</span><span>${g.pct}%</span></span>${coins(g.pct)}
      <small>${g.completed ? `Done. ${money(g.saved)} saved` : `${money(g.saved)} of ${money(g.target)}${g.deadline ? `, by ${shortDay(g.deadline)}` : ""}`}</small></button>`).join("")}</div>`
    : empty("Saving for something?", "Give it a name and an amount, then add to it as you go.", button("Add a goal", "addPlan")));
}
const goalSheet = () => formSheet("New goal", `${field("Name", "name", "", 'autocapitalize="sentences"')}${field("Amount to reach", "target", "", MONEY)}
  ${field("Saved so far", "saved", "", MONEY)}${field("Finish by (optional)", "deadline", "", 'type="date"')}${SAVE("Add")}`, async (v) => {
  await api("goals", "POST", v);
  await closeLayer();
  snack("Goal added");
  refresh();
});
ACT.goal = (el) => {
  const g = plan.goals.goals.find((x) => x.id === +el.dataset.id);
  formSheet(g.name, `${coins(g.pct)}<p class="note">${money(g.saved)} saved. ${g.left ? `${money(g.left)} to go.` : "You got there."}</p>
    ${field("Add money", "amount", "", MONEY)}
    ${SAVE("Add", `<button type="button" class="btn bad" data-act="deleteGoal" data-id="${g.id}">Delete</button>`)}`, async (v) => {
    const r = await api(`goals/${g.id}/deposit`, "POST", v);
    await closeLayer();
    snack(r.completed ? `${g.name} is fully saved` : `Added to ${g.name}`);
    refresh();
  });
};
ACT.deleteGoal = (el) => removeLater(`g${el.dataset.id}`, "Goal deleted", `goals/${el.dataset.id}`);

const span = (e) => e.start_date === e.end_date ? shortDay(e.start_date) : `${shortDay(e.start_date)} to ${shortDay(e.end_date)}`;
function drawEvents({ events }) {
  const list = events.filter((e) => !gone.has(`e${e.id}`));
  setBody("plan", list.length ? `<div class="pad">${list.map((e) =>
    `<button class="line" data-act="event" data-id="${e.id}"><span><b>${esc(e.name)}</b><small>${esc(span(e))}</small></span><strong>${money(e.summary.total)}</strong></button>`).join("")}</div>`
    : empty("A trip or a big night?", "Group its purchases to see what the whole thing cost.", button("Add an event", "addPlan")));
}
const eventSheet = () => formSheet("New event", `${field("Name", "name", "", 'autocapitalize="sentences"')}${field("Starts", "start_date", "", 'type="date"')}
  ${field("Ends", "end_date", "", 'type="date"')}${field("Collect purchases that mention (optional)", "location_keyword", "", 'placeholder="Montreal"')}
  <p class="note">You can also pick the event when you edit a purchase.</p>${SAVE("Add")}`, async (v) => {
  await api("events", "POST", { ...v, end_date: v.end_date || v.start_date });
  await closeLayer();
  snack("Event added");
  refresh();
});
ACT.event = async (el) => {
  let e;
  try { e = await api(`events/${el.dataset.id}`); } catch (err) { return problem(err); }
  const list = kept(e.transactions);
  openSheet(e.name, `<p class="muted">${esc(span(e))}</p><p class="note"><b>${money(e.summary.total)}</b> spent across ${plural(e.summary.count, "transaction")}.</p>
    ${list.map((t) => line(t, facts(t.category, shortDay(t.date)))).join("") || '<p class="note">Nothing in it yet. Open a purchase and choose this event.</p>'}
    <div class="btns"><button class="btn bad" data-act="deleteEvent" data-id="${e.id}">Delete event</button></div>`);
};
ACT.deleteEvent = (el) => removeLater(`e${el.dataset.id}`, "Event deleted. Its purchases stay", `events/${el.dataset.id}`);

// ── Trends ──────────────────────────────────────────────────────────────────
const trends = { month: "", d: null };
SCREENS.trends = { draw: () => { setView(`${header("Trends")}<main id="body" class="body flush"></main>`); drawTrends(); }, load: loadTrends };
async function loadTrends() {
  const month = trends.month;
  try {
    const d = await api(`trends?month=${month}`);
    if (month !== trends.month) return;
    trends.d = d;
    drawTrends();
  } catch (e) { trends.d ? problem(e) : setBody("trends", failed(e, "reload")); }
}
ACT.trendsMonth = (el) => { trends.month = el.dataset.v; loadTrends(); };
function drawTrends() {
  const d = trends.d;
  if (!d) return;
  setBody("trends", monthBar(d, "trendsMonth", money(d.total), d.income ? `${money(d.income)} received` : "")
    + (d.breakdown.length ? `<div class="pad"><h2>By category</h2>${d.breakdown.map((b) =>
      `<button class="bar" data-act="category" data-v="${esc(b.category)}" data-month="${d.month}"><span><span>${esc(b.category)}</span><span>${money(b.total)}</span></span>
        <span class="track"><i style="width:${b.pct}%"></i></span></button>`).join("")}</div>`
      : `<div class="pad"><h2>Nothing spent in ${esc(d.label)}</h2></div>`)
    + (d.recurring.length ? `<div class="pad"><h2>Repeats every month</h2>${d.recurring.map((r) =>
      `<div class="line"><span><b>${esc(r.description)}</b><small>${esc(facts(r.category, r.times > 1 && `about ${r.times} times a month`))}</small></span><strong>${money(r.per_month)}</strong></div>`).join("")}</div>` : ""));
}

// ── Bank ────────────────────────────────────────────────────────────────────
const bank = { accounts: null, status: null, progress: null };
SCREENS.bank = { draw: () => { setView(`${header("Bank")}<main id="body" class="body"></main>`); drawBank(); }, load: () => loadBank() };
const loadBank = () => Promise.all([api("bank/accounts"), api("bank/status")])
  .then(([a, s]) => { bank.accounts = a.accounts; bank.status = s; drawBank(); })
  .catch((e) => bank.accounts ? problem(e) : setBody("bank", failed(e, "reload")));
function accountValue(a) {
  if (a.balance === null) return "Set balance";
  return a.is_card ? (a.balance < 0 ? `${money(-a.balance)} owed` : a.balance > 0 ? `${money(a.balance)} in credit` : "Nothing owed") : money(a.balance);
}
function drawBank() {
  const { accounts, status: s, progress: p } = bank;
  if (!accounts) return;
  if (s.state === "missing" && !accounts.length) {
    return setBody("bank", empty("Connect your bank emails", "Tally reads the alerts your bank sends you and adds each purchase here. It never signs in to your bank.", button("Connect", "inbox")));
  }
  const when = s.last_sync ? `Last synced ${ago(s.last_sync)}` : "Not synced yet";
  setBody("bank", `${p ? `<div class="syncing"><p>${p.total ? `Read ${p.scanned} of ${plural(p.total, "email")}` : "Opening your inbox"}</p>
      <span class="track" role="progressbar" aria-label="Sync" aria-valuenow="${Math.round(p.pct || 0)}"><i style="width:${p.pct || 0}%"></i></span></div>`
    : `<p class="pad ${s.state === "error" ? "bad" : "muted"}">${esc(s.state === "error" ? s.error : when)}</p>`}
    <button class="btn main act" data-act="${s.state === "missing" ? "inbox" : "sync"}"${p ? " disabled" : ""}>${s.state === "missing" ? "Connect your inbox" : p ? "Syncing" : "Sync now"}</button>
    <div style="height:28px"></div>
    ${accounts.length ? group("Accounts", accounts.map((a) => `<button class="row" data-act="account" data-id="${a.id}"><span class="name">${esc(a.account_name || a.bank_name)}</span>
      <span class="val">${accountValue(a)}</span>${icon("chev", 16)}</button>`), "<p>Bank emails never include a balance. Set it once and Tally keeps count from there.</p>") : ""}
    ${s.state === "missing" ? "" : group("Emails", [`<button class="row" data-act="inbox"><span class="name">Email inbox</span>${icon("chev", 16)}</button>`,
      `<button class="row" data-act="backfill"><span class="name">Get older purchases</span>${icon("chev", 16)}</button>`])}`);
}
ACT.account = (el) => {
  const a = bank.accounts.find((x) => x.id === +el.dataset.id), set = a.balance !== null;
  formSheet(a.account_name || a.bank_name, `${set ? `<p class="note">${accountValue(a)}, counted on from ${shortDay(a.balance_anchor_date)}.</p>` : ""}
    ${field(a.is_card ? "What you owe now" : "Balance now", a.is_card ? "owed" : "balance", set ? (a.is_card ? -a.balance : a.balance).toFixed(2) : "", 'inputmode="text" placeholder="0.00"')}
    ${SAVE("Save", `<button type="button" class="btn bad" data-act="askRemoveAccount" data-id="${a.id}">Remove</button>`)}`, async (v) => {
    await api(`bank/accounts/${a.id}/balance`, "POST", v);
    await closeLayer();
    snack("Balance saved");
    refresh();
  });
};
ACT.askRemoveAccount = (el) => {
  const a = bank.accounts.find((x) => x.id === +el.dataset.id);
  openSheet(`Remove ${a.account_name || a.bank_name}?`, `<p class="note">Its transactions go too. The next sync brings back the ones your bank emailed you, without the changes you made to them.</p>
    <div class="btns">${button("Keep it", "close", "")}${button("Remove", "removeAccount", "main bad", `data-id="${a.id}"`)}</div>`);
};
ACT.removeAccount = async (el) => {
  el.disabled = true;
  try { await api(`bank/accounts/${el.dataset.id}`, "DELETE"); } catch (e) { el.disabled = false; return problem(e); }
  await closeLayer();
  snack("Account removed");
  refresh();
};

ACT.backfill = () => openSheet("Get older purchases", `<p class="note">Reads your bank’s alerts from further back. Nothing is added twice. A year can take a few minutes.</p>
  <div class="group"><div class="rows">${[[90, "Last 3 months"], [180, "Last 6 months"], [365, "Last year"], [1095, "Last 3 years"]].map(([d, t]) =>
    `<button class="row do" data-act="syncBack" data-v="${d}">${t}</button>`).join("")}</div></div>`);
ACT.syncBack = async (el) => { await closeLayer(); sync(+el.dataset.v); };
ACT.sync = () => sync();
async function sync(days) {
  if (bank.progress) return;
  bank.progress = { pct: 0 };
  drawBank();
  if (shown() !== "bank") snack("Reading your bank emails", { kind: "work" });
  const timer = setInterval(async () => {
    const p = await api("bank/ingest/progress").catch(() => null);
    if (p?.running && bank.progress) { bank.progress = p; drawBank(); }
  }, 800);
  let done;
  try {
    const r = await api("bank/ingest", "POST", days ? { lookback_days: days } : {});
    done = () => snack(r.added ? `Added ${plural(r.added, "transaction")}` : "Nothing new");
  } catch (e) { done = () => problem(e, () => sync(days)); }
  clearInterval(timer);
  bank.progress = null;
  done();
  activity.d = null;
  refresh();
}

// ── Settings ────────────────────────────────────────────────────────────────
const setup = { v: null, status: null };
SCREENS.settings = {
  draw: () => { setView(`${header("Settings", "", { pushed: true })}<main id="body" class="body"></main>`); drawSettings(); },
  load: () => loadSetup().then(drawSettings).catch(problem),
};
const loadSetup = async () => { [setup.v, setup.status] = await Promise.all([api("settings"), api("bank/status")]); };
const setRow = (name, value, act, bad) =>
  `<button class="row" data-act="${act}"><span class="name">${name}</span><span class="val${bad ? " bad" : ""}">${esc(value)}</span>${icon("chev", 16)}</button>`;
const doRow = (name, act, bad) => `<button class="row do${bad ? " bad" : ""}" data-act="${act}">${name}</button>`;
function drawSettings() {
  const { v, status: s } = setup;
  if (!v) return;
  const state = { missing: "Not set up", new: "Not checked yet", ok: "Connected", error: "Needs a look" }[s.state];
  setBody("settings", group("Your bank", [setRow("Email inbox", state, "inbox", s.state === "error"),
      setRow("Look back", plural(+v.imap_lookback_days || 30, "day"), "lookback"), ...(s.state === "missing" ? [] : [doRow("Sync now", "sync")])])
    + group("App", [themeRow(), setRow("Sort with Gemini", v.gemini_api_key ? "On" : "Off", "gemini"), ...appRows()])
    + group("Your data", [setRow("Cloud backup", !v.cloud_api_key ? "Not set up" : v.cloud_backed_up_at ? ago(v.cloud_backed_up_at) : "Ready", "cloud"),
      doRow("Export a copy", "export"), doRow("Restore from a copy", "restore"),
      doRow(v.demo ? "Remove demo data" : "Load demo data", "demo"), doRow("Erase everything", "askErase", true)]));
}
const secret = (label, name, saved) => field(label, name, "", `type="password" autocomplete="new-password" placeholder="${saved ? "Saved. Type to replace it" : ""}"`);
// An empty secret means "keep the saved one".
const save = (v, ...secrets) => api("settings", "POST", Object.fromEntries(Object.entries(v).filter(([k, x]) => x || !secrets.includes(k))));

ACT.inbox = async () => {
  try { await loadSetup(); } catch (e) { return problem(e); }
  const { v, status: s } = setup;
  formSheet("Email inbox", `<p class="note">Tally reads your Scotiabank alerts and nothing else. It never changes your mail. Gmail needs an app password, not your normal one: turn on 2-step verification, then make one at myaccount.google.com/apppasswords.</p>
    ${field("Email address", "imap_user", v.imap_user, 'type="email" autocapitalize="none" spellcheck="false"')}${secret("App password", "imap_app_password", v.imap_app_password)}
    ${field("Mail server", "imap_host", v.imap_host, 'inputmode="url" autocapitalize="none" spellcheck="false"')}${field("Mailbox", "imap_mailbox", v.imap_mailbox, 'autocapitalize="none" spellcheck="false"')}
    ${SAVE("Save and check")}`, async (x) => {
    $("#note").classList.remove("bad");
    $("#note").textContent = "Checking";
    await save({ ...x, imap_host: x.imap_host || "imap.gmail.com", imap_mailbox: x.imap_mailbox || "INBOX" }, "imap_app_password");
    await api("bank/check", "POST");
    await closeLayer();
    snack("Your inbox is connected", { action: "Sync now", onAction: () => sync() });
    refresh();
  });
  if (s.state === "error") { $("#note").textContent = s.error; $("#note").classList.add("bad"); }
};
ACT.lookback = () => formSheet("Look back", `<p class="note">How far back each sync reads. A longer look is slower. Nothing is added twice.</p>
  ${field("Days", "imap_lookback_days", setup.v.imap_lookback_days, 'inputmode="numeric"')}${SAVE()}`, async (x) => {
  await save(x);
  await closeLayer();
  snack("Saved");
  refresh();
});
ACT.gemini = () => formSheet("Sort with Gemini", `<p class="note">When you add something Tally can’t place, it sends the description to Google’s Gemini to pick a category. Bank emails are never sent. Keys are free at aistudio.google.com.</p>
  ${secret("API key", "gemini_api_key", setup.v.gemini_api_key)}${SAVE("Save", setup.v.gemini_api_key ? '<button type="button" class="btn" data-act="geminiOff">Turn off</button>' : "")}`, async (x) => {
  if (!x.gemini_api_key) throw new Error("Paste a key first.");
  await save(x);
  await closeLayer();
  snack("Gemini is on");
  refresh();
});
ACT.geminiOff = async () => {
  try { await save({ gemini_api_key: "" }); } catch (e) { return problem(e); }
  await closeLayer();
  snack("Gemini is off");
  refresh();
};

ACT.cloud = () => {
  const { v } = setup;
  formSheet("Cloud backup", `<p class="note">Keeps a copy of your transactions and plans at jsonbin.io, a separate company. It is private to your key but not encrypted.</p>
    ${secret("JSONBin key", "cloud_api_key", v.cloud_api_key)}${field("Bin ID", "cloud_bin_id", v.cloud_bin_id, 'placeholder="Filled in after the first backup" autocapitalize="none" spellcheck="false"')}
    ${SAVE("Back up now", v.cloud_bin_id ? '<button type="button" class="btn" data-act="cloudRestore">Restore</button>' : "")}`, async (x) => {
    await save(x, "cloud_api_key");
    await api("cloud/backup", "POST");
    await closeLayer();
    snack("Backed up");
    refresh();
  });
};
const restored = (r) => snack(r.transactions ? `Restored ${plural(r.transactions, "transaction")}` : "Restored. No transactions were missing");
ACT.cloudRestore = async (el) => {
  el.disabled = true;
  try {
    await save(values(el.closest("form")), "cloud_api_key");
    const r = await api("cloud/restore", "POST");
    await closeLayer();
    restored(r);
    refresh();
  } catch (e) { el.disabled = false; $("#note").textContent = e.message; $("#note").classList.add("bad"); }
};
ACT.export = async () => {
  try {
    const d = await api("data/export");
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" })),
      download: `tally-${d.exported_at.slice(0, 10)}.json` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    snack("Copy saved to your downloads");
  } catch (e) { problem(e); }
};
ACT.restore = () => {
  const pick = Object.assign(document.createElement("input"), { type: "file", accept: ".json,application/json" });
  pick.onchange = async () => {
    try {
      let copy;
      try { copy = JSON.parse(await pick.files[0].text()); } catch { throw new Error("That file is not a Tally copy."); }
      restored(await api("data/import", "POST", copy));
      refresh();
    } catch (e) { problem(e); }
  };
  pick.click();
};
ACT.demo = async (el) => {
  const remove = setup.v.demo;
  el.disabled = true;
  try { await api("data/demo", remove ? "DELETE" : "POST"); } catch (e) { problem(e); }
  snack(remove ? "Demo data removed" : "Demo data loaded");
  refresh();
};
ACT.askErase = () => openSheet("Erase everything?", `<p class="note">Every transaction, account, budget, goal and event goes for good. Your inbox and other settings stay.</p>
  ${button("Export a copy first", "export", "full")}<div class="btns">${button("Keep it all", "close", "")}${button("Erase", "erase", "main bad")}</div>`);
ACT.erase = async (el) => {
  el.disabled = true;
  try { await api("data/clear", "POST", {}); } catch (e) { el.disabled = false; return problem(e); }
  home = activity.d = trends.d = plan.budgets = plan.goals = plan.events = bank.accounts = null;
  await closeLayer();
  snack("Everything is erased");
  refresh();
};

// ── Start ───────────────────────────────────────────────────────────────────
show("home");
