/* Stride's screens. Everything worked out (times, splits, trends) comes from the server. */
"use strict";

Object.assign(ICONS, {
  edit: '<path d="M4 20l1-4.5L16.5 4l3.500 3.500L8.500 19z"/>',
  cal: '<rect x="4" y="5.500" width="16" height="14.500" rx="2"/><path d="M4 10h16M8.500 3.500v4M15.500 3.500v4"/>',
  bar: '<path d="M3 12h18M6.500 7v10M17.500 7v10M4 9.500v5M20 9.500v5"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4l1.4-1.4M17 7l1.4-1.4"/>',
  timer: '<circle cx="12" cy="13.500" r="7.500"/><path d="M12 9.500v4l2.500 1.500M9.500 3h5M18 6.500l1.500 1.500"/>',
  run: '<circle cx="14.500" cy="4.800" r="1.900"/><path d="M6 10.500l4-2.500 4 1.500-2.500 5 3.500 2.500-1 4.500M11 15l-2 2.500H5M14 9.500l2 2.500h3"/>',
  trend: '<path d="M4 17l5-5 4 3 7-8M15 7h5v5"/>', minus: '<path d="M5 12h14"/>',
  pause: '<path d="M9 5v14M15 5v14"/>', play: '<path d="M8 5l11 7-11 7z" fill="currentColor"/>',
  skip: '<path d="M6 5l9 7-9 7zM18.500 5v14"/>', prev: '<path d="M18 5l-9 7 9 7zM5.500 5v14"/>',
  sync: '<path d="M19.500 12a7.500 7.500 0 01-13.300 4.800M4.500 12a7.500 7.500 0 0113.300-4.800M18 3.500v4h-4M6 20.500v-4h4"/>',
  lock: '<rect x="5.500" y="10.500" width="13" height="9.500" rx="2"/><path d="M8.500 10.500V8a3.500 3.500 0 017 0v2.500"/>',
});
const TABS = [["today", "Today", "sun"], ["plan", "Plan", "cal"], ["runs", "Runs", "run"], ["gym", "Gym", "bar"], ["progress", "Progress", "trend"]];
const band = (title, inner, { pushed = false, buttons = "" } = {}) => `<section class="head">${pushed
  ? header(title, buttons, { pushed }).replace('class="top pushed"', 'class="top pushed band"') : header(title, buttons)}${inner ? `<div class="in">${inner}</div>` : ""}</section>`;
const chev = () => icon("chev", 18);

// ── Plan ────────────────────────────────────────────────────────────────────
let plan = null, planWeek = null;
SCREENS.plan = {
  draw() {
    const add = iconButton("plus", "Add a plan", "add-plan");
    if (!plan) return setView(`${band("Plan", "", { buttons: add })}<main class="body" id="body"></main>`);
    if (plan.none) return setView(`${band("Plan", "", { buttons: add })}<main class="body" id="body">${empty("No plan yet", "Paste your running plan and tick it off week by week.", button("Add a plan", "add-plan"))}</main>`);
    const p = plan, arrow = (by, label, off) => `<button class="ib" data-act="week" data-by="${by}" aria-label="${label}"${off ? " disabled" : ""}>${icon(by < 0 ? "back" : "chev", 22)}</button>`;
    setView(`${band("Plan", `<div class="lapbox">${lap(Array(p.weeks).fill([1, 1]), { at: p.at, thick: 14, h: 104, label: "Weeks done" })}<div><strong style="font-size:26px;font-weight:800">${esc(p.title)}</strong>${p.sub ? `<span class="soft" style="font-size:15px;margin-top:4px">${esc(p.sub)}</span>` : ""}</div></div>`, { buttons: add })}
      <div class="weekbar">${arrow(-1, "The week before", !p.week)}<button data-act="this-week" aria-label="Back to this week"><strong>${esc(p.dates)}</strong><span class="sub">${p.current ? "This week" : esc(p.number)}</span></button>${arrow(1, "The week after", p.week === p.weeks - 1)}</div>
      <main class="body" id="body">${this.html()}</main>`);
  },
  html() {
    if (!plan.days.length) return empty("Nothing planned this week");
    return `<div class="pad">${plan.days.map((d) => `<section class="day${d.today ? " today" : ""}"><h2>${d.day}${d.today ? '<span class="sub">today</span>' : ""}</h2><div>${d.items.map((i) => `<div class="task"><span class="what">${icon(i.kind === "gym" ? "bar" : "run", 20)}</span>
      <span class="name">${esc(i.title)}${i.sub ? `<span class="sub">${esc(i.sub)}</span>` : ""}${i.timer ? `<button class="go" data-act="plan-timer" data-key="${esc(i.key)}">Start the timer</button>` : ""}${i.workout ? `<button class="go" data-act="gym-day" data-i="${i.workout.i}" data-week="${i.workout.week}">See the workout</button>` : ""}</span>
      <button class="tick" role="checkbox" data-act="tick" data-key="${esc(i.key)}" aria-checked="${i.done}" aria-label="${esc(`${i.title}, ${d.day}`)}"><i>${icon("check", 18, 2.6)}</i></button></div>`).join("")}</div></section>`).join("")}</div>`;
  },
  async load() {
    const want = planWeek;
    try {
      const p = await api(`plan${want === null ? "" : `?week=${want}`}`);
      if (want !== planWeek) return;
      plan = p;
      if (shown() === "plan") { const y = $("#body").scrollTop; this.draw(); $("#body").scrollTop = y; }
    } catch (e) { if (!plan) setBody("plan", failed(e, "again")); else problem(e); }
  },
};
ACT.week = async (el) => {
  const by = el.dataset.by;
  planWeek = Math.min(plan.weeks - 1, Math.max(0, (planWeek ?? plan.week) + +by));
  await SCREENS.plan.load();
  $(`.weekbar [data-by="${by}"]`)?.focus({ preventScroll: true });
};
ACT["this-week"] = () => { planWeek = null; SCREENS.plan.load(); };
let _ticking = Promise.resolve();
ACT.tick = (el) => {
  const { key } = el.dataset, item = plan.days.flatMap((d) => d.items).find((i) => i.key === key), done = !item.done;
  item.done = done;
  el.setAttribute("aria-checked", done);
  // One after another, so quick ticks can't overtake each other.
  _ticking = _ticking.then(() => api("plan/tick", "POST", { key, done })).then(() => SCREENS.plan.load())
    .then(() => $(`[data-act=tick][data-key="${key}"]`)?.focus({ preventScroll: true }))
    .catch((e) => { item.done = !done; if (shown() === "plan") SCREENS.plan.draw(); problem(e); });
};
ACT["plan-timer"] = async (el) => { try { begin((await api("plan/timer", "POST", { key: el.dataset.key })).id); } catch (e) { problem(e); } };

let paste = { text: "" };
SCREENS["add-plan"] = {
  draw() {
    const f = paste.found;
    setView(`${header("Add a plan", "", { pushed: true })}<main class="body" id="body"><div class="pad">${f ? `
      <p class="big" style="margin-top:8px">${plural(f.weeks, "week")}</p><p class="sub" style="font-size:16px">${facts(plural(f.runs, "run"), f.gym && plural(f.gym, "gym day"))}${f.from ? `, from ${esc(f.from)}` : ""}${f.races.length ? `<br>${f.races.length > 1 ? "Races" : "Race"}: ${esc(f.races.join(", "))}` : ""}</p>
      ${f.needs_start ? '<label class="field">Which week does it start?<input type="date" id="plan-start"></label>' : ""}
      <p class="sub" style="margin-top:14px">Look over a few weeks. If something is wrong, go back and fix the text.</p>
      ${f.list.map((w) => `<section class="wk"><h2>Week ${w.week}</h2><p>${w.days.map(([d, t]) => `<span><b>${d}</b> ${esc(t)}</span>`).join("") || "Nothing"}</p></section>`).join("")}`
      : `<label class="field" style="margin-top:8px">Paste your plan<textarea id="plan-text" rows="11" placeholder="Week 1&#10;Tue: 30 min easy&#10;Sat: 8 km">${esc(paste.text)}</textarea></label>
      <p class="note">The whole document is fine. It looks for a table with a row for each week, or lines like the ones above.</p>
      ${plan && !plan.none ? '<p class="note">This replaces the plan you have. Your ticks stay on their dates.</p>' : ""}`}</div></main>
      <footer class="foot">${f ? button("Go back", "plan-back", "") + button("Use this plan", "plan-save") : button("Open a file", "plan-file", "") + button("Read it", "plan-read")}</footer>`);
  },
  load() {},
};
ACT["add-plan"] = () => { paste = { text: "" }; pushPage("add-plan"); };
ACT["plan-read"] = async (el) => {
  paste.text = $("#plan-text").value;
  el.disabled = true;
  try { paste.found = await api("plan/check", "POST", { text: paste.text }); SCREENS["add-plan"].draw(); }
  catch (e) { el.disabled = false; problem(e); }
};
ACT["plan-back"] = () => { paste.found = null; SCREENS["add-plan"].draw(); };
ACT["plan-save"] = async (el) => {
  el.disabled = true;
  try { await api("plan", "POST", { text: paste.text, start: $("#plan-start")?.value || null }); planWeek = null; await closeLayer(); if (!["today", "plan"].includes(tab)) show("plan"); snack("Plan added"); }
  catch (e) { el.disabled = false; problem(e); }
};
ACT["plan-file"] = () => {
  $("#plan-pick")?.remove();
  document.body.insertAdjacentHTML("beforeend", '<input type="file" id="plan-pick" accept=".txt,.csv,.tsv,.md,text/*" hidden>');
  $("#plan-pick").click();
};

// ── Intervals ───────────────────────────────────────────────────────────────
let saved = null;
SCREENS.intervals = {
  draw() {
    if (!saved) return setView(`${band("Intervals", "", { pushed: true, buttons: iconButton("plus", "New session", "new") })}<main class="body" id="body"></main>`);
    const [first, ...rest] = saved, going = Timer.left();
    setView(`${band("Intervals", first ? `<p class="big">${esc(first.title)}</p><div style="height:14px"></div>
        <div class="lapbox">${lap(first.parts)}<div><strong style="font-size:30px;font-weight:800">${esc(first.length)}</strong><span class="soft" style="font-size:14px">${esc(first.hard)}</span></div></div>
        <p class="soft" style="margin:12px 0 14px;font-size:15px">${esc(first.about)}</p>
        <div class="btns" style="margin:0"><button class="btn white" data-act="start" data-id="${first.id}">Start</button><button class="btn clear" data-act="edit" data-id="${first.id}">Change</button></div>` : "",
      { pushed: true, buttons: iconButton("plus", "New session", "new") })}
      <main class="body" id="body">${going ? `<div class="nudge"><button class="do" data-act="carry-on">Carry on with ${esc(going.title)}</button>${iconButton("x", "Don’t carry on", "drop")}</div>` : ""}
      ${!first ? empty("No sessions yet", "Make one and it will tell you when to switch.", button("New session", "new"))
        : `<div class="pad">${rest.length ? `<h2>Your other sessions</h2><div class="rows">${rest.map((s) => `<button class="row line" data-act="edit" data-id="${s.id}"><span class="name">${esc(s.title)}<span class="sub">${esc(s.about)}</span></span><span class="val">${esc(s.length)}</span>${chev()}</button>`).join("")}</div>` : ""}
          <button class="do" data-act="new" style="margin-top:10px">Make another session</button></div>`}</main>`);
  },
  async load() {
    try { saved = (await api("sessions")).sessions; if (shown() === "intervals") this.draw(); }
    catch (e) { if (!saved) setBody("intervals", failed(e, "again")); }
  },
};
ACT.intervals = () => pushPage("intervals");
ACT.again = () => SCREENS[shown()].load();

async function begin(id, at) {
  const end = snack("Getting your session ready", { kind: "work" });
  try { await Timer.open(id, at); end(); await Timer.play(); }
  catch (e) { problem(e, () => begin(id, at)); }
}
ACT.start = (el) => begin(+el.dataset.id);
ACT["carry-on"] = () => { const g = Timer.left(); if (g) begin(g.id, g.at); };
ACT.drop = () => { Timer.forget(); SCREENS[shown()].draw(); };

// ── Making or changing a session ────────────────────────────────────────────
let choices = null, draft = null, asked = 0;
const place = (seconds, none) => {
  const all = none ? [[0, "None"], ...choices.lengths] : choices.lengths;
  return [all, Math.max(0, all.findIndex(([s]) => s === seconds))];
};
const stepper = (label, what, text, low, high) => `<button class="pm" data-act="bump" data-what="${what}" data-by="-1" aria-label="Less ${esc(label)}"${low ? " disabled" : ""}>${icon("minus", 18, 2.2)}</button>
  <b aria-live="polite">${text}</b><button class="pm" data-act="bump" data-what="${what}" data-by="1" aria-label="More ${esc(label)}"${high ? " disabled" : ""}>${icon("plus", 18, 2.2)}</button>`;
const lengthOf = (label, what, seconds, none) => {
  const [all, i] = place(seconds, none);
  return stepper(label, what, all[i][1], i === 0, i === all.length - 1);
};
SCREENS.edit = {
  draw() {
    const p = draft.plan;
    setView(`<section class="head" id="edit-head"></section><main class="body" id="body"><div class="pad">
      <div class="box"><div class="step"><span class="name">Warm-up</span>${lengthOf("warm-up", "warmup", p.warmup, true)}</div></div>
      <div class="box again"><div class="step"><span class="name">Repeat</span>${stepper("repeats", "repeats", `${p.repeats} ×`, p.repeats === 1, p.repeats === choices.max_repeats)}</div>
        ${p.steps.map((s, i) => `<div class="step"><label><select data-kind="${i}" aria-label="What to do in step ${i + 1}">${choices.kinds.map(([k, t]) => `<option value="${k}"${k === s.kind ? " selected" : ""}>${t}</option>`).join("")}</select></label>
          ${p.steps.length > 1 ? `<button class="ib" data-act="less-step" data-i="${i}" aria-label="Remove step ${i + 1}">${icon("x", 18)}</button>` : ""}${lengthOf(`time for step ${i + 1}`, i, s.seconds)}</div>`).join("")}
        ${p.steps.length < choices.max_steps ? '<button class="do" data-act="more-step">Add another step</button>' : ""}</div>
      <div class="box"><div class="step"><span class="name">Cool-down</span>${lengthOf("cool-down", "cooldown", p.cooldown, true)}</div></div>
      <label class="field">Name, if you want one<input id="session-name" maxlength="60" value="${esc(draft.name)}" placeholder="${esc(draft.view?.title || "")}" autocomplete="off"></label>
      ${draft.id ? '<button class="do" data-act="delete-session" style="margin-top:14px">Delete this session</button>' : ""}
      </div></main><footer class="foot">${button("Save", "save-session", "")}${button("Save and start", "save-start")}</footer>`);
    this.top();
  },
  top() {
    const v = draft.view, was = $("#edit-head");
    if (was) was.outerHTML = band(draft.id ? "Change session" : "New session", v ? `<div style="display:flex;align-items:center;gap:16px"><div style="flex:1"><p class="big" style="white-space:nowrap">${esc(v.length)}</p><p class="soft" style="font-size:15px">${esc(v.hard)}</p></div><div style="flex:0 1 180px;min-width:0">${lap(v.parts, { w: 180, h: 74, thick: 12 })}</div></div>` : "", { pushed: true }).replace("<section", '<section id="edit-head"');
    paintStatusBar();
  },
  async load() {
    const n = ++asked;
    try {
      const v = await api("preview", "POST", { plan: draft.plan });
      if (n === asked && shown() === "edit") { draft.view = v; draft.bad = null; this.top(); const f = $("#session-name"); if (f) f.placeholder = v.title; }
    } catch (e) { if (n === asked) { draft.bad = e; problem(e); } }
  },
};
async function edit(session) {
  try { choices = choices || await api("choices"); } catch (e) { return problem(e, () => edit(session)); }
  draft = session ? { id: session.id, name: session.name, plan: structuredClone(session.plan), view: session }
    : { name: "", plan: structuredClone(choices.example) };
  pushPage("edit");
}
function redrawEdit() {
  const y = $("#body").scrollTop, focus = document.activeElement?.dataset;
  const again = focus?.act === "bump" && `[data-what="${focus.what}"][data-by="${focus.by}"]`;
  draft.name = $("#session-name").value;
  SCREENS.edit.draw();
  $("#body").scrollTop = y;
  if (again) $(again)?.focus({ preventScroll: true });
  SCREENS.edit.load();
}
ACT.new = () => edit();
ACT.edit = (el) => edit(saved.find((s) => s.id === +el.dataset.id));
ACT.bump = (el) => {
  const p = draft.plan, { what } = el.dataset, by = +el.dataset.by;
  if (what === "repeats") p.repeats = Math.min(choices.max_repeats, Math.max(1, p.repeats + by));
  else {
    const isStep = /^\d+$/.test(what), owner = isStep ? p.steps[+what] : p, key = isStep ? "seconds" : what;
    const [all, i] = place(owner[key], !isStep);
    owner[key] = all[Math.min(all.length - 1, Math.max(0, i + by))][0];
  }
  redrawEdit();
};
// Holding + or - keeps going.
let _hold = 0;
document.addEventListener("pointerdown", (e) => {
  const b = e.target.closest(".pm");
  if (!b) return;
  const sel = `[data-what="${b.dataset.what}"][data-by="${b.dataset.by}"]`;
  const more = () => { const el = $(sel); if (!el || el.disabled) return; ACT.bump(el); _hold = setTimeout(more, 110); };
  clearTimeout(_hold);
  _hold = setTimeout(more, 500);
});
for (const e of ["pointerup", "pointercancel"]) document.addEventListener(e, () => clearTimeout(_hold));
document.addEventListener("contextmenu", (e) => { if (e.target.closest(".pm")) e.preventDefault(); });
document.addEventListener("change", (e) => {
  if (e.target.dataset?.kind !== undefined) { draft.plan.steps[+e.target.dataset.kind].kind = e.target.value; redrawEdit(); }
  if (e.target.id === "plan-pick" && e.target.files[0]) e.target.files[0].text().then((t) => { $("#plan-text").value = t; });
  if (e.target.id === "runs-file" && e.target.files[0]) importFile(e.target.files[0]);
});
ACT["more-step"] = () => { const s = draft.plan.steps; s.push({ kind: s[s.length - 1].kind === "fast" ? "walk" : "fast", seconds: 60 }); redrawEdit(); };
ACT["less-step"] = (el) => { draft.plan.steps.splice(+el.dataset.i, 1); redrawEdit(); };
async function keepSession(el) {
  el.disabled = true;
  try { return await api("sessions", "POST", { id: draft.id, name: $("#session-name").value, plan: draft.plan }); }
  catch (e) { problem(e); el.disabled = false; return null; }
}
ACT["save-session"] = async (el) => { if (await keepSession(el)) { await closeLayer(); snack("Saved"); } };
ACT["save-start"] = async (el) => { const s = await keepSession(el); if (s) { await closeLayer(); begin(s.id); } };
ACT["delete-session"] = async () => {
  const s = draft;
  try { await api(`sessions/${s.id}`, "DELETE"); } catch (e) { return problem(e); }
  if (Timer.left()?.id === s.id) Timer.forget();
  const old = saved.find((x) => x.id === s.id);
  await closeLayer();
  snack("Deleted", { action: "Undo", onAction: async () => {
    try { await api("sessions", "POST", { id: old.id, name: old.name, plan: old.plan }); SCREENS.intervals.load(); } catch (e) { problem(e); }
  } });
};

// ── Runs ────────────────────────────────────────────────────────────────────
let list = null, syncing = false, sortBy = "new";
const getRuns = `<div class="btns" style="flex-direction:column;width:100%;max-width:300px">${button("Connect Strava", "strava")}${button("Bring in a file", "import", "")}</div>`;
SCREENS.runs = {
  draw() {
    setView(`${band("Runs", "", { buttons: iconButton("timer", "Interval timer", "intervals") + iconButton("sync", "Check Strava for new runs", "sync") })}<main class="body" id="body">${this.html()}</main>`);
  },
  html() {
    if (!list) return "";
    if (!list.months.length) return list.problem && !syncing ? empty("Strava isn’t sharing your runs", list.problem, button("Bring in a file", "import")) : list.strava ? empty(syncing ? "Getting your runs" : "No runs yet", syncing ? "The first time takes a minute." : "Runs you record on Strava show up here.")
      : empty("Your runs go here", "They come from Strava by themselves, or from a file.", getRuns);
    return `<div class="pad">${seg("Order", "sort", [["new", "Newest"], ["fast", "Fastest"], ["long", "Longest"]], sortBy)}${list.months.map((m) => `<div class="month"><h2>${esc(m.label)}</h2><span class="sub">${m.km} km</span></div><div class="rows">${m.runs.map((r) =>
      `<button class="row line" data-act="run" data-id="${esc(r.id)}"><span class="name">${esc(r.name)}<span class="sub">${facts(esc(r.day), r.time, r.heart && `heart ${r.heart}`)}</span></span>
       <strong>${r.km} km<span class="sub">${r.pace} per km</span></strong></button>`).join("")}</div>`).join("")}</div>`;
  },
  async load() {
    try { list = await api(`runs?sort=${sortBy}`); setBody("runs", this.html()); } catch (e) { if (!list) setBody("runs", failed(e, "again")); }
  },
};
async function sync(auto) {
  if (syncing) return;
  syncing = true;
  const end = auto ? null : snack("Checking Strava", { kind: "work" });
  if (shown() === "runs") setBody("runs", SCREENS.runs.html());
  try {
    const r = await api(`strava/sync${auto ? "?auto=true" : ""}`, "POST");
    syncing = false;
    if (r.asked && ["today", "plan", "runs", "progress"].includes(shown())) SCREENS[shown()].load();
    if (!auto) snack(r.new ? `${plural(r.new, "new run")}` : "No new runs");
  } catch (e) {
    syncing = false; end?.();
    if (shown() === "runs") await SCREENS.runs.load();
    // The empty page already says why.
    if ((!auto || shown() === "runs") && !(shown() === "runs" && list?.problem && !list.months.length)) problem(e, () => sync());
  }
  if (shown() === "runs") setBody("runs", SCREENS.runs.html());
}
ACT.sort = (el) => { sortBy = el.dataset.v; SCREENS.runs.load(); };
ACT.sync = () => (list && !list.strava ? ACT.strava() : sync());

let one = null, by = "", show_ = "pace", part = null;
SCREENS.run = {
  draw() {
    const r = one;
    setView(`${band(r.name, "", { pushed: true })}<main class="body long" id="body"><section class="head"><div class="in"><p class="huge">${r.km} km</p><p class="soft">${esc(r.day)}</p>
        ${r.facts ? `<div class="facts">${r.facts.map(([k, v]) => `<span><strong>${v}</strong><span class="soft">${k}</span></span>`).join("")}</div>` : ""}</div></section>${!r.facts ? '<p class="note pad">Loading the splits</p>' : `
      ${r.chart?.map ? routeMap(r.chart.map) : ""}${r.chart ? plot(r.chart) : ""}<div class="pad">
        ${r.choices.length ? `<h2>Splits</h2><div class="picks" role="group" aria-label="Splits">${r.choices.map(([v, t]) => `<button data-act="by" data-v="${v}" aria-pressed="${v === r.by}">${t}</button>`).join("")}</div>` : ""}
        ${r.title ? `<h2>${esc(r.title)}</h2>` : ""}
        ${r.summary?.length ? `<div class="rows">${r.summary.map((x) => `<div class="row line"><span class="name">${x.name}<span class="sub">${x.sub}</span></span><strong>${x.pace}<span class="sub">per km</span></strong></div>`).join("")}</div>` : ""}
        ${r.bars.length ? `<div id="splits">${r.bars.map((b, i) => `<button class="split${b.best ? " best" : ""}${b.soft ? " soft" : ""}${r.by === "intervals" ? " named" : ""}" data-act="part" data-i="${i}" aria-expanded="false"><span>${b.name}</span><span class="bar"><i style="width:${b.width}%"></i></span><strong>${b.pace}</strong></button>`).join("")}</div><p class="note">Longer bars are faster. Tap one to see it on the chart.</p>`
          : `<p class="note${r.note ? " bad" : ""}">${esc(r.note || (r.choices.length ? "It’s too short to split." : "There are no splits for this one."))}</p>`}
        ${r.choices.length ? `<button class="do" data-act="say-intervals" data-on="${!r.intervals}">${r.intervals ? "This wasn’t an interval run" : "Show intervals for this run"}</button>` : ""}
        ${r.source === "file" ? '<button class="do" data-act="delete-run">Delete this run</button>' : ""}</div>`}</main>`);
    const chosen = $(".picks [aria-pressed=true]");
    if (chosen) chosen.parentNode.scrollLeft = chosen.offsetLeft - 60;
    if (r.chart) startPlot(r);
  },
  async load() {
    const id = one.id;
    try {
      const r = await api(`runs/${encodeURIComponent(id)}?by=${by}&show=${show_}`);
      if (one?.id !== id || shown() !== "run") return;
      const y = $("#body").scrollTop;
      one = r; part = null; this.draw(); $("#body").scrollTop = y;
    } catch (e) { problem(e, () => SCREENS.run.load()); }
  },
};
ACT.run = (el) => { one = list.months.flatMap((m) => m.runs).find((r) => r.id === el.dataset.id); by = ""; pushPage("run"); };
ACT["open-run"] = (el) => { one = JSON.parse(el.dataset.run); by = ""; pushPage("run"); };
ACT.by = (el) => { by = el.dataset.v; SCREENS.run.load(); };
ACT["say-intervals"] = async (el) => {
  const on = el.dataset.on === "true";
  el.disabled = true;
  try { await api(`runs/${encodeURIComponent(one.id)}/intervals`, "POST", { on }); by = ""; await SCREENS.run.load(); if (on) $(".picks")?.scrollIntoView({ block: "center" }); }
  catch (e) { el.disabled = false; problem(e); }
};
ACT.show = (el) => { show_ = el.dataset.v; SCREENS.run.load(); };
ACT.part = (el) => {
  const i = +el.dataset.i, on = part !== i;
  $("#splits .open")?.remove();
  document.querySelectorAll("#splits [aria-expanded=true]").forEach((b) => b.setAttribute("aria-expanded", "false"));
  part = on ? i : null;
  if (on) {
    el.setAttribute("aria-expanded", "true");
    el.insertAdjacentHTML("afterend", `<div class="open facts">${one.bars[i].facts.map(([k, v]) => `<span><strong>${v}</strong><span class="sub">${k}</span></span>`).join("")}</div>`);
  }
  one.mark?.(on ? one.bars[i] : null);
};
ACT["delete-run"] = async () => { try { await api(`runs/${encodeURIComponent(one.id)}`, "DELETE"); await closeLayer(); snack("Deleted"); } catch (e) { problem(e); } };

// ── Progress ────────────────────────────────────────────────────────────────
let prog = null;
SCREENS.progress = {
  draw() {
    if (progOf() === "gym") return gymProgress.draw();
    if (progOf() === "body") return bodyPage.draw();
    if (!prog) return setView(`${band("Progress", "")}<main class="body" id="body"></main>`);
    if (!prog.any) return setView(`${band("Progress", "")}<main class="body" id="body"><div class="pad">${progSeg()}</div>${empty("Nothing to show yet", "Your weekly distance and speed show here once your runs are in.", prog.strava ? "" : getRuns)}</main>`);
    const s = prog.speed, now = prog.weeks[prog.weeks.length - 1].km;
    const left = prog.plan && prog.plan.km > now, most = Math.max(prog.most, left ? prog.plan.km : 0), tall = (km) => most ? Math.round(km / most * 84) : 0;
    setView(`${band("Progress", s ? `<p class="big">${esc(s.title)}</p><p class="soft" style="margin-top:6px">${esc(s.text)}</p>`
      : `<p class="big">${prog.this} km this week</p>${prog.usual ? `<p class="soft" style="margin-top:6px">Your last four weeks averaged ${prog.usual} km</p>` : ""}`)}
      <main class="body" id="body"><div class="pad">${progSeg()}${s ? this.speed(s) : ""}
      <h2>Distance each week</h2><p class="sub">${left ? `Kilometres. This week ${prog.this} of about ${prog.plan.km} planned` : "Kilometres, by the Monday each week starts"}</p>
      <div class="bybars">${prog.weeks.map((w) => `<div class="${w.now ? "on" : ""}"><strong>${w.km ? Math.round(w.km * 10) / 10 : ""}</strong><span class="col${w.now && left ? " to-do" : ""}" style="height:${tall(w.now && left ? prog.plan.km : w.km)}px"><i style="height:${tall(w.km)}px"></i></span><span class="sub">${esc(w.label).replace(" ", "<br>")}</span></div>`).join("")}</div>
      <div class="rows" style="margin-top:14px"><div class="row"><span class="name">This week</span><strong>${prog.this} km, ${plural(prog.runs_this_week, "run")}</strong></div>
        ${prog.plan?.due ? `<div class="row"><span class="name">Planned runs done</span><strong>${prog.plan.done} of ${prog.plan.due}</strong></div>` : ""}
        ${prog.longest ? `<div class="row"><span class="name">Longest in eight weeks</span><strong>${prog.longest} km</strong></div>` : ""}</div>
      ${s ? "" : '<p class="note">Your speed shows here after three weeks of runs with a heart rate.</p>'}</div></main>`);
  },
  speed(s) {
    const xs = s.points.map((p) => p.at), secs = s.points.map((p) => p.sec);
    const lo = Math.min(...secs), hi = Math.max(...secs), x0 = Math.min(...xs), x1 = Math.max(...xs);
    const pt = (p) => [8 + (p.at - x0) / (x1 - x0) * 284, 26 + (hi > lo ? (p.sec - lo) / (hi - lo) : .5) * 62];
    const pts = s.points.map(pt), [ex, ey] = pts[pts.length - 1], [sx, sy] = pts[0], last = s.points[s.points.length - 1];
    const text = (x, y, t, anchor) => `<text x="${x}" y="${y}" text-anchor="${anchor}" fill="var(--ink)" font-size="15" font-weight="700">${t}</text>`;
    return `<h2>Pace at a heart rate of ${s.heart}</h2><p class="sub">Minutes per km, higher is faster</p>
      <svg class="chart" viewBox="0 0 350 112" role="img" aria-label="${esc(`${s.points[0].pace} per km in the week of ${s.points[0].label}, ${last.pace} in the week of ${last.label}`)}">
      <path d="M0 104H350" stroke="var(--line)"/><path d="M${pts.map((p) => p.map((n) => n.toFixed(1)).join(" ")).join("L")}" stroke="var(--accent)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="${ex}" cy="${ey}" r="6" fill="var(--accent)" stroke="var(--bg)" stroke-width="2"/>${text(sx - 6, sy - 12, s.points[0].pace, "start")}${text(ex + 13, ey + 5, last.pace, "start")}</svg>
      <div class="ends sub" style="width:86%"><span>${esc(s.points[0].label)}</span><span>${esc(last.label)}</span></div>`;
  },
  async load() {
    if (progOf() === "gym") return gymProgress.load();
    if (progOf() === "body") return bodyPage.load();
    try { prog = await api("progress"); if (shown() === "progress" && progOf() === "runs") this.draw(); } catch (e) { if (!prog) setBody("progress", failed(e, "again")); }
  },
};

// ── Settings ────────────────────────────────────────────────────────────────
let conf = null;
const toggle = (key, name, sub) => `<div class="row line"><span class="name">${name}<span class="sub">${sub}</span></span><button class="switch" role="switch" data-act="toggle" data-key="${key}" aria-label="${name}" aria-checked="${conf[key]}"><i></i></button></div>`;
SCREENS.settings = {
  draw() {
    setView(`${header("Settings", "", { pushed: true })}<main class="body" id="body">${conf ? `
      ${group("When it’s time to switch", [toggle("beeps", "Beeps", "3, 2, 1, then a long one"), toggle("voice", "Voice", "“Walk, one thirty”"),
        toggle("music", "Keep my music playing", conf.music ? "Keep the screen on while you run" : "Off: works with the screen off, but stops your music")])}
      ${group("Gym", [`<div class="row"><span class="name">Weights</span>${seg("Weights", "unit", [["lb", "lb"], ["kg", "kg"]], conf.unit)}</div>`,
        `<button class="row line" data-act="formula"><span class="name">Estimated max<span class="sub">How it’s worked out, for every lift</span></span><span class="val">${esc(conf.formula.name)}</span>${chev()}</button>`])}
      ${group("Your runs", conf.strava ? [`<div class="row"><span class="name">Strava</span><span class="val">Connected</span></div>`,
          `<div class="row"><span class="name">Last checked</span><span class="val">${conf.synced ? ago(conf.synced) : "never"}</span></div>`,
          '<button class="row do" data-act="sync">Check now</button>', '<button class="row do" data-act="disconnect">Disconnect Strava</button>']
        : ['<button class="row do" data-act="strava">Connect Strava</button>'], conf.problem ? `<p>${esc(conf.problem)}</p>` : "")}
      ${group("", ['<button class="row do" data-act="import">Bring in runs from a file</button>'], "<p>Strava’s activities.csv, Samsung Health’s exercise file, or a table with date, distance in km and time.</p>")}
      ${group("Your weight", conf.withings ? [`<div class="row"><span class="name">Withings</span><span class="val">Connected</span></div>`,
          `<div class="row"><span class="name">Last checked</span><span class="val">${conf.weighed ? ago(conf.weighed) : "never"}</span></div>`,
          '<button class="row do" data-act="body-sync">Check now</button>', '<button class="row do" data-act="withings-off">Disconnect Withings</button>']
        : ['<button class="row do" data-act="withings">Connect Withings</button>'], conf.withings_problem ? `<p>${esc(conf.withings_problem)}</p>` : "")}
      ${group("Sleep and heart rate", [conf.heard ? `<div class="row"><span class="name">Phone last sent</span><span class="val">${ago(conf.heard)}</span></div>` : "", `<button class="row do" data-act="phone">${conf.heard ? "See the steps again" : "Set up your phone"}</button>`].filter(Boolean))}
      ${group("Backups", [`<div class="row"><span class="name">Copy on the NAS<span class="sub">Made each day, and thinned out as they age</span></span><span class="val">${esc(conf.backup || "Not yet")}</span></div>`,
        `<a class="row do" href="${API}/backup" download>Download everything</a>`, '<button class="row do" data-act="restore">Bring back a download</button>'],
        "<p>If the NAS fails, its copies go with it. Keep a download on your computer or in Drive now and then. It opens in Excel too.</p>")}
      ${group("App", [themeRow(), ...appRows()])}` : ""}</main>`);
  },
  async load() { try { conf = await api("settings"); if (shown() === "settings") this.draw(); } catch (e) { if (!conf) setBody("settings", failed(e, "again")); } },
};
ACT.toggle = async (el) => {
  const key = el.dataset.key, want = !conf[key];
  conf[key] = want;
  SCREENS.settings.draw();
  try { await api("settings", "POST", { [key]: want }); } catch (e) { conf[key] = !want; SCREENS.settings.draw(); problem(e); }
};
ACT.strava = () => openSheet("Connect Strava", `<ol class="steps"><li>Open <a href="https://www.strava.com/settings/api" target="_blank" rel="noopener">your Strava API page</a> and make an app. Any name will do.</li>
    <li>For “Authorization Callback Domain”, put <b>${esc(location.hostname)}</b></li><li>Copy its two codes here.</li></ol>
  <label class="field">Client ID<input id="s-id" inputmode="numeric" autocomplete="off"></label><label class="field">Client secret<input id="s-secret" type="password" autocomplete="off"></label>
  <p class="note" id="s-note"></p><div class="btns">${button("Continue to Strava", "strava-go")}</div>
  <p class="note">If Strava answers with “redirect_uri invalid”, use this instead. You can leave the codes empty if you’ve just typed them.</p><button class="do" data-act="strava-anywhere">Connect without the domain</button>`);
ACT.unit = async (el) => {
  const was = conf.unit;
  conf.unit = el.dataset.v;
  SCREENS.settings.draw();
  try { await api("settings", "POST", { unit: conf.unit }); } catch (e) { conf.unit = was; SCREENS.settings.draw(); problem(e); }
};
const stravaCodes = (more) => api("strava/connect", "POST", { client_id: $("#s-id").value, client_secret: $("#s-secret").value, page: location.origin, ...more });
const sheetNote = (text) => { $("#s-note").className = "note bad"; $("#s-note").textContent = text; $("#s-note").scrollIntoView({ block: "nearest" }); };
ACT["strava-anywhere"] = async (el) => {
  el.disabled = true;
  try {
    const { go } = await stravaCodes({ anywhere: true });
    openSheet("Connect Strava", `<ol class="steps"><li><a href="${esc(go)}" target="_blank" rel="noopener">Open Strava</a> and tap Authorize.</li>
        <li>You’ll land on a page that says it can’t be reached. That’s expected.</li><li>Copy that page’s whole address, come back and paste it here.</li></ol>
      <label class="field">The address<input id="s-address" type="url" autocomplete="off" placeholder="http://localhost/stride?state="></label>
      <p class="note" id="s-note"></p><div class="btns">${button("Finish connecting", "strava-paste")}</div>`);
  } catch (e) { el.disabled = false; sheetNote(e.message); }
};
ACT["strava-paste"] = async (el) => {
  el.disabled = true;
  try { await api("strava/paste", "POST", { address: $("#s-address").value }); } catch (e) { el.disabled = false; return sheetNote(e.message); }
  await closeLayer();
  if (page) await closeLayer();
  show("runs");
  sync();
};
ACT["strava-go"] = async (el) => {
  el.disabled = true;
  try { location.href = (await stravaCodes()).go; }
  catch (e) { el.disabled = false; sheetNote(e.message); }
};
ACT.disconnect = async () => {
  try { await api("strava", "DELETE"); snack("Disconnected. Your runs are still here."); list = null; SCREENS.settings.load(); } catch (e) { problem(e); }
};
ACT.import = () => {
  $("#runs-file")?.remove();
  document.body.insertAdjacentHTML("beforeend", '<input type="file" id="runs-file" accept=".csv,text/csv" hidden>');
  $("#runs-file").click();
};
ACT.restore = () => {
  $("#restore-file")?.remove();
  document.body.insertAdjacentHTML("beforeend", '<input type="file" id="restore-file" accept=".zip,application/zip" hidden>');
  $("#restore-file").click();
};
let bringBack = null;
async function sendBackup(sure) {
  const r = await fetch(`${API}/restore?sure=${sure}`, { method: "POST", body: bringBack }).catch(() => { throw new Error("Couldn’t reach Stride."); });
  const got = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(got.detail || "That file couldn’t be read.");
  return got;
}
document.addEventListener("change", async (e) => {
  if (e.target.id !== "restore-file" || !e.target.files[0]) return;
  bringBack = e.target.files[0];
  const end = snack("Reading the file", { kind: "work" });
  try {
    const got = await sendBackup(false);
    end();
    openSheet("Bring back this download?", `<p style="margin-top:12px">Made ${esc(got.made)}, with ${plural(got.workouts, "workout")} and ${plural(got.runs, "run")}.</p>
      <p class="note">It takes the place of what’s here now: ${plural(got.here.workouts, "workout")}, ${plural(got.here.runs, "run")}, your plans and your settings. A copy of those is kept on the NAS first. Strava stays connected.</p>
      <div class="btns">${button("Cancel", "close", "")}${button("Bring it back", "restore-go")}</div>`);
  } catch (x) { end(); problem(x); }
});
ACT["restore-go"] = async (el) => {
  el.disabled = true;
  try { await sendBackup(true); location.replace("/stride/"); } catch (e) { el.disabled = false; problem(e); }
};
async function importFile(file) {
  snack("Reading the file", { kind: "work" });
  try {
    const r = await fetch(`${API}/import`, { method: "POST", body: file });
    const got = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(got.detail || "That file couldn’t be read.");
    snack(got.added ? `Added ${plural(got.added, "run")}` : "You already have all of those");
    SCREENS[shown()].load();
  } catch (e) { problem(e.message === "Failed to fetch" ? new Error("Couldn’t reach Stride.") : e); }
}

// ── Start ───────────────────────────────────────────────────────────────────
// Leaving the timer, by its X or the phone's back, stops the sound and remembers the place.
const _shownBefore = pushPage;
pushPage = function (name) {            // eslint-disable-line no-func-assign
  _shownBefore(name);
  if (name === "timer") { const top = _layers[_layers.length - 1], back = top.onClose; top.onClose = () => { Timer.leave(); back(); window.strideReload?.(); }; }
};
applyTheme();
show("today");
const came = new URLSearchParams(location.search).get("strava"), weighed = new URLSearchParams(location.search).get("withings");
if (came) {
  history.replaceState(null, "", "/stride/");
  if (came === "yes") { show("runs"); sync(); } else problem(new Error("Strava didn’t connect. Check the codes and the callback domain."));
} else if (weighed) {
  history.replaceState(null, "", "/stride/");
  localStorage.setItem("stride-progress", "body");
  show("progress");
  sync(true);
} else sync(true);
