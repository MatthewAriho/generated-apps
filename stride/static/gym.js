/* Gym: your plan for the week, the workout you're doing, and the lifts behind it.
   What to put on the bar, percentages and estimates come from the server. */
"use strict";

const GYM = ["gym-past", "gym", "gym-day", "workout", "lift", "lift-names", "add-gym"];
const _setView = setView;
setView = function (html) {             // eslint-disable-line no-func-assign
  document.documentElement.dataset.tone = GYM.includes(shown()) || (shown() === "progress" && progOf() === "gym") || (shown() === "today" && todayTone() === "gym") ? "gym" : "";
  _setView(html);
};
const line = (name, sub, end, act, data) => `<button class="row line" data-act="${act}" ${data}><span class="name">${esc(name)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span>${end}</button>`;

// ── This week ───────────────────────────────────────────────────────────────
let gym = null, gymWeek = null;
SCREENS.gym = {
  draw() {
    const add = iconButton("plus", "Add a gym plan", "add-gym"), g = gym;
    if (!g) return setView(`${band("Gym", "", { buttons: add })}<main class="body" id="body"></main>`);
    const n = g.next, going = g.going, past = g.recent.length ? `<h2>Done lately</h2><div class="rows">${g.recent.map((r) => line(r.title, r.sub, `<span class="val">${esc(r.when)}</span>`, "open-workout", `data-id="${r.id}"`)).join("")}</div><button class="do" data-act="gym-past">All ${g.past} workouts</button>` : "";
    const old = `<button class="do" data-act="old-gym">Bring in old workouts</button>`;
    const carry = going ? `<button class="btn white" data-act="open-workout" data-id="${going.id}">Carry on</button>` : "";
    if (g.none) return setView(`${band("Gym", going ? `<p class="big">${esc(going.title)}</p><p class="soft" style="margin:4px 0 14px">${plural(going.sets, "set")} done so far</p><div class="btns" style="margin:0">${carry}</div>` : "", { buttons: add })}
      <main class="body" id="body">${past ? `<div class="pad"><button class="do" data-act="add-gym">Add a gym plan</button>${going ? "" : '<button class="do" data-act="free">Start an empty workout</button>'}${old}${past}</div>`
        : empty("No gym plan yet", "Paste your notes or open your spreadsheet. You can also just start and add exercises as you go.", `<div class="btns" style="flex-direction:column;width:100%;max-width:300px">${button("Add a gym plan", "add-gym")}${button("Bring in old workouts", "old-gym", "")}${going ? "" : button("Start an empty workout", "free", "")}</div>`)}</main>`);
    const arrow = (by, label, off) => `<button class="ib" data-act="gym-week" data-by="${by}" aria-label="${label}"${off ? " disabled" : ""}>${icon(by < 0 ? "back" : "chev", 22)}</button>`;
    setView(`${band("Gym", `<p class="big" style="font-size:32px">${esc(going ? going.title : n ? n.title : "All done")}</p>
        <p class="soft" style="margin-top:4px">${going ? `${plural(going.sets, "set")} done so far` : n ? `${plural(n.count, "exercise")}, about ${n.minutes} min${n.today ? ". Today" : ""}` : "That’s everything planned this week"}</p>
        <div class="roadbox">${road(g.did, g.days.length, { label: `${g.did} of ${g.days.length} workouts done this week` })}</div>
        ${going || n ? `<div class="btns" style="margin:0">${carry || `<button class="btn white" data-act="gym-start" data-i="${n.i}">Start workout</button><button class="btn clear" data-act="gym-day" data-i="${n.i}">Look</button>`}</div>` : ""}`, { buttons: add })}
      ${g.weeks > 1 ? `<div class="weekbar">${arrow(-1, "The week before", g.week === 1)}<button data-act="gym-now" aria-label="Back to this week"><strong>Week ${g.week} of ${g.weeks}</strong><span class="sub">${esc(g.dates)}${g.current ? ", this week" : ""}</span></button>${arrow(1, "The week after", g.week === g.weeks)}</div>` : ""}
      <main class="body" id="body"><div class="pad">${g.over ? '<p class="note">This plan has finished.</p><button class="do" data-act="gym-restart">Start it again from this week</button>' : ""}
        <h2>${g.did} of ${plural(g.days.length, "workout")} done</h2><div class="rows">${g.days.map((d) => `<button class="row line" data-act="${d.workout ? "open-workout" : "gym-day"}" data-id="${d.workout}" data-i="${d.i}"><span class="when">${esc(d.day)}</span><span class="name">${esc(d.title)}<span class="sub">${plural(d.count, "exercise")}, about ${d.minutes} min</span></span>${d.workout ? `<span class="ok">${icon("check", 22, 2.6)}</span>` : chev()}</button>`).join("")}</div>
        ${going ? "" : '<button class="do" data-act="free" style="margin-top:6px">Start an empty workout</button>'}${past}${old}</div></main>`);
  },
  async load() {
    const want = gymWeek;
    try {
      const g = await api(`gym${want === null ? "" : `?week=${want}`}`);
      if (want !== gymWeek) return;
      gym = g;
      if (shown() === "gym") { const y = $("#body").scrollTop; this.draw(); $("#body").scrollTop = y; }
    } catch (e) { if (!gym) setBody("gym", failed(e, "again")); else problem(e); }
  },
};
ACT["gym-week"] = async (el) => {
  const { by } = el.dataset;
  gymWeek = Math.min(gym.weeks, Math.max(1, (gymWeek ?? gym.week) + +by));
  await SCREENS.gym.load();
  $(`.weekbar [data-by="${by}"]`)?.focus({ preventScroll: true });
};
ACT["gym-now"] = () => { gymWeek = null; SCREENS.gym.load(); };
ACT["gym-restart"] = async () => { try { await api("gym/restart", "POST", {}); gymWeek = null; SCREENS.gym.load(); } catch (e) { problem(e); } };

// ── Every workout ───────────────────────────────────────────────────────────
let gpast = null;
SCREENS["gym-past"] = {
  draw() {
    const m = gpast?.months;
    setView(`${band("All workouts", "", { pushed: true, buttons: iconButton("plus", "Bring in old workouts", "old-gym") })}<main class="body" id="body">${!m ? "" : !m.length ? empty("No workouts yet")
      : `<div class="pad"><div class="rows" style="margin-top:10px">${line("Lift names", gpast.names ? `${plural(gpast.names, "pair")} that may be one lift` : "Join or split the names a lift goes by", chev(), "lift-names", "")}</div>${m.map((x) => `<div class="month"><h2>${esc(x.label)}</h2><span class="sub">${plural(x.workouts.length, "workout")}</span></div><div class="rows">${x.workouts.map((r) =>
        line(r.title, facts(r.names, r.sub), `<span class="val">${esc(r.when)}</span>`, "open-workout", `data-id="${r.id}"`)).join("")}</div>`).join("")}</div>`}</main>`);
  },
  async load() {
    try { gpast = await api("gym/past"); if (shown() === "gym-past") { const y = $("#body").scrollTop; this.draw(); $("#body").scrollTop = y; } } catch (e) { if (!gpast) setBody("gym-past", failed(e, "again")); else problem(e); }
  },
};
ACT["gym-past"] = () => pushPage("gym-past");

// ── What lifts are called ────────────────────────────────────────────────────
let lnames = null;
SCREENS["lift-names"] = {
  draw() {
    const n = lnames;
    setView(`${band("Lift names", "", { pushed: true })}<main class="body" id="body">${!n ? "" : !n.lifts.length ? empty("No lifts yet") : `<div class="pad">
      ${n.ask.length ? `<h2>Are these one lift?</h2><p class="sub">Joined, their history and records count together. You can split them again.</p>${n.ask.map((p, i) => `<section class="box pair"><p><b>${esc(p.a.name)}</b> <span class="sub">${plural(p.a.sets, "set")}</span></p><p><b>${esc(p.b.name)}</b> <span class="sub">${plural(p.b.sets, "set")}</span></p>
        <div class="btns">${button("Keep apart", "pair", "", `data-i="${i}" data-k="apart"`)}${button("Join", "pair", "main", `data-i="${i}" data-k="join"`)}</div></section>`).join("")}` : ""}
      ${n.lifts.length > 1 ? `<div class="btns">${button("Join two lifts", "join-two", "")}</div>` : ""}
      ${n.joined.length ? `<h2>Joined</h2><p class="sub">Tap one to split a name off.</p><div class="rows">${n.joined.map((g, i) => line(g.name, `Also ${g.names.slice(1).map((x) => x.name).join(", ")}`, `<span class="val">${plural(g.sets, "set")}</span>${chev()}`, "joined", `data-i="${i}"`)).join("")}</div>` : ""}</div>`}</main>`);
  },
  async load() { try { lnames = await api("gym/names"); if (shown() === "lift-names") this.draw(); } catch (e) { if (!lnames) setBody("lift-names", failed(e, "again")); else problem(e); } },
};
async function rename(change, said) {
  const y = $("#body")?.scrollTop || 0;
  lnames = await api("gym/names", "POST", change);
  if (gpast) gpast.names = lnames.ask.length;
  if (shown() === "lift-names") { SCREENS["lift-names"].draw(); $("#body").scrollTop = y; }
  snack(said);
}
ACT["lift-names"] = () => pushPage("lift-names");
ACT.pair = async (el) => {
  const p = lnames.ask[+el.dataset.i], { k } = el.dataset;
  el.disabled = true;
  try { await rename({ [k]: [p.a.key, p.b.key] }, k === "join" ? "Joined" : "Kept apart"); } catch (e) { el.disabled = false; problem(e); }
};
ACT.joined = (el) => {
  const g = lnames.joined[+el.dataset.i];
  openSheet(g.name, `<div class="rows" style="margin-top:14px">${g.names.map((x) => `<div class="row line"><span class="name">${esc(x.name)}<span class="sub">${plural(x.sets, "set")}</span></span><button class="do side" data-act="split" data-name="${esc(x.name)}">Split off</button></div>`).join("")}</div>`);
};
ACT.split = async (el) => { el.disabled = true; try { await rename({ split: el.dataset.name }, "Split off"); await closeLayer(); } catch (e) { el.disabled = false; problem(e); } };
ACT["join-two"] = () => {
  const all = [...lnames.lifts].sort((a, b) => a.name.localeCompare(b.name)).map((x) => `<option value="${esc(x.key)}">${esc(x.name)}</option>`).join("");
  openSheet("Join two lifts", `<label class="field">Keep this name<select id="join-a">${all}</select></label><label class="field">Join this to it<select id="join-b">${all}</select></label><div class="btns">${button("Join", "join-these")}</div>`);
};
ACT["join-these"] = async (el) => { el.disabled = true; try { await rename({ join: [$("#join-a").value, $("#join-b").value] }, "Joined"); await closeLayer(); } catch (e) { el.disabled = false; problem(e); } };

// ── One planned day ─────────────────────────────────────────────────────────
let gday = null;
SCREENS["gym-day"] = {
  draw() {
    const d = gday, ready = !!d.exercises;
    setView(`${band(ready ? d.title : "Workout", ready ? `<p class="big" style="font-size:30px">${plural(d.exercises.length, "exercise")}</p><p class="soft" style="margin-top:4px">About ${d.minutes} min</p>` : "", { pushed: true })}
      <main class="body" id="body">${ready ? `<div class="pad">${bodies(d)}<div class="rows plain">${d.exercises.map((e) =>
        line(e.name, facts(e.plan, e.note), `<span class="val">${esc(e.load)}</span>${chev()}`, "lift", `data-name="${esc(e.name)}"`)).join("")}</div></div>` : ""}</main>
      ${ready ? `<footer class="foot">${d.workout ? button("Open what you did", "open-workout", "", `data-id="${d.workout}"`) : ""}${button(d.workout ? "Do it again" : "Start workout", "gym-start", "main", `data-i="${d.i}" data-week="${d.week}"`)}</footer>` : ""}`);
  },
  async load() {
    const { i, week } = gday;
    try { const d = await api(`gym/day?day=${i}&week=${week}`); if (gday.i === i) { gday = d; if (shown() === "gym-day") this.draw(); } }
    catch (e) { if (!gday.exercises) setBody("gym-day", failed(e, "again")); else problem(e); }
  },
};
ACT["gym-day"] = (el) => { gday = { i: +el.dataset.i, week: +(el.dataset.week || gym?.week || 1) }; pushPage("gym-day"); };
ACT["gym-start"] = async (el) => {
  el.disabled = true;
  try { await openWorkout(await api("gym/start", "POST", { day: +el.dataset.i, week: +(el.dataset.week || gym?.week || 1) })); } catch (e) { el.disabled = false; problem(e); }
};
ACT.free = async (el) => { el.disabled = true; try { await openWorkout(await api("gym/start", "POST", {})); } catch (e) { el.disabled = false; problem(e); } };
ACT["open-workout"] = async (el) => { try { await openWorkout(await api(`gym/workouts/${el.dataset.id}`)); } catch (e) { problem(e); } };

// ── The workout ─────────────────────────────────────────────────────────────
// Every change shows at once and waits in line until the server has it, so a
// gym with no signal loses nothing.
const LINE = "stride-gym-line";
let work = null, openEx = null, lineUp = JSON.parse(localStorage.getItem(LINE) || "[]"), sending = false, again = 0, pressed = false, late = false;
const keepLine = () => localStorage.setItem(LINE, JSON.stringify(lineUp));
addEventListener("pointerdown", () => { pressed = true; }, true);
for (const e of ["pointerup", "pointercancel"]) addEventListener(e, () => setTimeout(() => { pressed = false; if (late) { late = false; redraw(); } }), true);

async function openWorkout(w) {
  if (page === "gym-day") await closeLayer();
  if (lineUp.length) { await send(); if (!lineUp.length) w = await api(`gym/workouts/${w.id}`); }
  work = w; openEx = null;
  api("settings").then((c) => { conf = c; }).catch(() => {});
  pushPage("workout");
  const top = _layers[_layers.length - 1], back = top.onClose;
  top.onClose = () => { Rest.stop(); back(); window.strideReload?.(); };
}
function change(c, soon = 0) {
  lineUp.push({ id: work.id, c });
  keepLine();
  clearTimeout(again);
  again = setTimeout(send, soon);
}
async function send() {
  if (sending || !lineUp.length) return;
  sending = true;
  const id = lineUp[0].id, n = lineUp.findIndex((x) => x.id !== id), mine = lineUp.slice(0, n < 0 ? lineUp.length : n);
  try {
    const w = await api(`gym/workouts/${id}`, "POST", { changes: mine.map((x) => x.c) });
    lineUp = lineUp.slice(mine.length);
    if (work?.id === id && !lineUp.length) { work = w; redraw(); }
  } catch (e) {
    if (/^Couldn’t reach/.test(e.message)) { sending = false; clearTimeout(again); again = setTimeout(send, 8000); return; }
    lineUp = lineUp.slice(mine.length);
    problem(e);
    try { if (work?.id === id) { work = await api(`gym/workouts/${id}`); redraw(); } } catch { /* it shows what it had */ }
  }
  keepLine();
  sending = false;
  if (lineUp.length) send();
}
addEventListener("online", send);
if (lineUp.length) send();

// Drawn again without losing the place, or what's being typed.
function redraw() {
  if (shown() !== "workout") return;
  if (pressed) { late = true; return; }
  const y = $("#body").scrollTop, at = document.activeElement, id = at?.closest("#view") && at.id, text = at?.value, spot = id && at.tagName === "INPUT" && at.type === "text" && [at.selectionStart, at.selectionEnd];
  SCREENS.workout.draw();
  $("#body").scrollTop = y;
  const el = id && document.getElementById(id);
  if (!el) return;
  if (text !== undefined && el.tagName === "INPUT") el.value = text;
  el.focus({ preventScroll: true });
  if (spot && el.type === "text") el.setSelectionRange(...spot);
}

const current = () => {
  const i = openEx ?? work.now?.[0] ?? null, e = work.exercises[i];
  return e ? [i, Math.max(-1, e.sets.findIndex((s) => !s.done))] : [null, -1];
};
SCREENS.workout = {
  draw() {
    const w = work, [i] = current();
    setView(`<section class="head">${header(w.title, "", { pushed: true }).replace("top pushed", "top pushed band")}<div class="in roadhead"><div><p class="big" style="font-size:30px;white-space:nowrap">${w.done} of ${w.total}</p><p class="soft" style="font-size:15px">sets done${w.finished ? `, ${esc(w.when)}` : ""}</p></div><div>${road(w.done, w.total, { w: 190, h: 56, wide: 16, label: `${w.done} of ${w.total} sets done` })}</div></div></section>
      <main class="body" id="body"><div class="pad">
        ${w.exercises.map((e, n) => (n === i ? this.card(e, n) : this.row(e, n))).join("")}
        ${w.exercises.length ? "" : '<p class="note">Add the first exercise and it will have three sets to fill in.</p>'}
        <button class="do" data-act="add-ex" style="margin-top:6px">Add an exercise</button>
        ${w.finished ? "" : `<div class="btns" style="margin-top:10px">${button("Finish workout", "finish", w.done && w.done === w.total ? "main" : "")}</div>`}
        <button class="do" data-act="bin-workout" style="margin-top:6px">Delete this workout</button></div></main><div id="rest"></div>`);
    Rest.draw();
  },
  row: (e, n) => e.over
    ? `<button class="ex over" data-act="ex" data-e="${n}">${icon("check", 20, 2.6)}<span class="name">${esc(e.name)}</span><span class="sub">${esc(e.short)}</span></button>`
    : `<button class="ex" data-act="ex" data-e="${n}"><span class="name">${esc(e.name)}<span class="sub">${esc(e.plan || plural(e.sets.length, "set"))}</span></span>${chev()}</button>`,
  card(e, n) {
    const next = e.sets.findIndex((s) => !s.done), step = work.step;
    const box = (s, j, f, value, unit, label, mode) => `<label class="fill${j === next && f !== "rpe" ? " on" : ""}"><input id="f-${n}-${j}-${f}" type="text" inputmode="${mode}" autocomplete="off" enterkeyhint="done" data-e="${n}" data-s="${j}" data-f="${f}" value="${esc(value)}" aria-label="${label}, ${s.n === "Warm up" ? "warm-up" : `set ${s.n}`}" placeholder="–"><span>${unit}</span></label>`;
    return `<section class="card"><div class="card-top"><h2>${esc(e.name)}</h2>${iconButton("more", `More for ${esc(e.name)}`, "ex-more")}</div>
      ${e.plan ? `<p class="sub">${esc(e.plan)}</p>` : ""}${e.note ? `<p class="sub">${esc(e.note)}</p>` : ""}${e.last ? `<p class="sub">${esc(e.last)}</p>` : ""}
      ${e.sets.map((s, j) => `${s.say ? `<p class="say">${esc(s.say)}</p>` : ""}<div class="set${s.done ? " done" : ""}"><span class="n">${s.n}</span>${box(s, j, "w", s.w, work.unit, "Weight", "decimal")}${box(s, j, "r", s.r, s.unit, s.unit === "s" ? "Seconds" : "Reps", "numeric")}${box(s, j, "rpe", s.rpe, "RPE", "RPE, if you want", "decimal")}
        <button class="did" id="t-${n}-${j}" role="checkbox" aria-checked="${s.done}" data-act="did" data-e="${n}" data-s="${j}" aria-label="${s.n === "Warm up" ? "Warm-up" : `Set ${s.n}`} done">${icon("check", 22, 2.6)}</button></div>`).join("")}
      ${next >= 0 ? `<div class="quick">${[["w", -step, `−${step} ${work.unit}`], ["w", step, `+${step} ${work.unit}`], ["r", -1, e.sets[next].unit === "s" ? "−5 s" : "−1 rep"], ["r", 1, e.sets[next].unit === "s" ? "+5 s" : "+1 rep"]].map(([f, by, t], k) => `<button id="q-${k}" data-act="nudge" data-e="${n}" data-s="${next}" data-f="${f}" data-by="${by}">${t}</button>`).join("")}</div>` : ""}
      ${e.max ? `<p class="say">Estimated one-rep max today: <b>${esc(e.max)}</b></p>` : ""}
      <label class="field">Or type it your way<input id="way-${n}" type="text" data-way="${n}" value="${esc(e.text)}" placeholder="135x5/185x5(8)/x5(9)" autocomplete="off" autocapitalize="off" spellcheck="false" enterkeyhint="done"></label></section>`;
  },
  load() {},
};
ACT.ex = (el) => { const n = +el.dataset.e; openEx = n; SCREENS.workout.draw(); $(".card")?.scrollIntoView({ block: "nearest" }); };
const shownSet = (e, s) => ({ w: $(`#f-${e}-${s}-w`).value, r: $(`#f-${e}-${s}-r`).value, rpe: $(`#f-${e}-${s}-rpe`).value });
ACT.did = (el) => {
  const e = +el.dataset.e, s = +el.dataset.s, set = work.exercises[e].sets[s], now = shownSet(e, s);
  if (!set.done && !now.r.trim()) { $(`#f-${e}-${s}-r`).focus(); return snack(set.unit === "s" ? "How many seconds?" : "How many reps?", { kind: "warn" }); }
  Object.assign(set, now, { done: !set.done });
  work.done += set.done ? 1 : -1;
  const ex = work.exercises[e];
  ex.over = ex.sets.every((x) => x.done);
  // The next exercise opens by itself once this one is finished.
  openEx = ex.over && set.done ? null : e;
  if (openEx === null) { const n = work.exercises.findIndex((x) => !x.over); work.now = n < 0 ? null : [n, 0]; }
  change({ e, s, ...now, unit: work.unit, done: set.done });
  if (set.done && !work.finished && work.done < work.total) Rest.start(set.rest); else Rest.stop();
  pressed = false;
  redraw();
};
ACT.nudge = (el) => {
  const { f, by } = el.dataset, e = +el.dataset.e, s = +el.dataset.s, set = work.exercises[e].sets[s], input = $(`#f-${e}-${s}-${f}`);
  const v = Math.max(0, (parseFloat(input.value.replace(",", ".")) || 0) + +by * (f === "r" && set.unit === "s" ? 5 : 1));
  input.value = set[f] = String(Math.round(v * 100) / 100 || (f === "r" ? 0 : ""));
  change({ e, s, [f]: set[f], unit: work.unit }, 700);
};
document.addEventListener("change", (ev) => {
  const d = ev.target.dataset || {};
  if (d.f && d.s !== undefined) {
    const e = +d.e, s = +d.s;
    work.exercises[e].sets[s][d.f] = ev.target.value;
    // A moment later, so pressing the tick straight after isn't lost to a redraw.
    change({ e, s, [d.f]: ev.target.value, unit: work.unit }, 500);
  }
  if (d.way !== undefined && ev.target.value.trim()) { openEx = +d.way; change({ e: +d.way, text: ev.target.value }, 100); }
  if (ev.target.id === "gym-pick" && ev.target.files[0]) gymFile(ev.target.files[0]);
  if (ev.target.id === "gym-tab") { gpaste.tab = +ev.target.value; SCREENS["add-gym"].draw(); }
});
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.closest?.(".card")) e.target.blur(); });
document.addEventListener("focusin", (e) => { if (e.target.dataset?.f && e.target.tagName === "INPUT") e.target.select(); });

ACT["ex-more"] = () => {
  const [i] = current(), e = work.exercises[i];
  openSheet(e.name, `<div class="rows" style="margin-top:14px"><button class="row do" data-act="ex-do" data-k="add">Add a set</button>${e.sets.length > 1 ? '<button class="row do" data-act="ex-do" data-k="drop">Take the last set off</button>' : ""}
    <button class="row do" data-act="ex-past">Past times</button><button class="row do" data-act="ex-do" data-k="remove">Take it out of this workout</button></div>`);
};
ACT["ex-do"] = async (el) => {
  const [i] = current(), k = el.dataset.k;
  await closeLayer();
  openEx = k === "remove" ? null : i;
  change({ e: i, [k]: true });
};
ACT["ex-past"] = async () => { const { name } = work.exercises[current()[0]]; await closeLayer(); openLift(name); };
ACT["add-ex"] = () => { openSheet("Add an exercise", `<label class="field">Exercise<input id="ex-name" maxlength="80" autocomplete="off" enterkeyhint="done" placeholder="Barbell row"></label><div class="btns">${button("Add it", "ex-add")}</div>`); $("#ex-name").focus(); };
ACT["ex-add"] = async () => {
  const name = $("#ex-name").value.trim();
  if (!name) return $("#ex-name").focus();
  await closeLayer();
  openEx = work.exercises.length;
  change({ add_exercise: name });
};
ACT.finish = async (el) => {
  el.disabled = true;
  const { id } = work;
  try {
    if (lineUp.length) await send();
    if (lineUp.length) throw new Error("Couldn’t reach Stride. Your sets are kept on this phone until it can.");
    const r = await api(`gym/workouts/${id}/finish`, "POST", {});
    plan = null;
    await closeLayer();
    snack(`Workout saved: ${r.sub}`);
  } catch (e) { el.disabled = false; problem(e); }
};
ACT["bin-workout"] = async () => {
  const { id } = work;
  lineUp = lineUp.filter((x) => x.id !== id);
  keepLine();
  try { await api(`gym/workouts/${id}`, "DELETE"); } catch (e) { return problem(e); }
  await closeLayer();
  snack("Deleted", { action: "Undo", onAction: async () => { try { await api("gym/undelete", "POST", {}); SCREENS[shown()].load(); } catch (e) { problem(e); } } });
};

// Resting. It beeps when it's time, over any music.
const Rest = (() => {
  let until = 0, tick = 0, sound = null, awake = null;
  const left = () => Math.max(0, Math.ceil((until - Date.now()) / 1000));
  const beep = (at, high) => {
    const o = sound.createOscillator(), g = sound.createGain(), t = sound.currentTime + at;
    o.frequency.value = high ? 1175 : 880;
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.5, t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + (high ? 0.7 : 0.18));
    o.connect(g).connect(sound.destination); o.start(t); o.stop(t + 0.8);
  };
  function draw() {
    const el = $("#rest");
    if (!el) return;
    if (!until) { el.innerHTML = ""; return; }
    const n = left(), text = `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`;
    if (!$("#rest-time")) el.innerHTML = `<div class="rest"><span>Rest <strong id="rest-time"></strong></span><button data-act="rest-more">+30 s</button><button data-act="rest-skip">Skip</button></div>`;
    $("#rest-time").textContent = text;
  }
  function step() {
    if (left()) return draw();
    // Come back to long after it ended: no beep for that.
    if (Date.now() - until < 3000) { if (sound && conf?.beeps !== false) { beep(0); beep(0.25); beep(0.5, true); } navigator.vibrate?.([200, 100, 400]); }
    stop();
  }
  function start(seconds) {
    until = Date.now() + seconds * 1000;
    try { sound = sound || new AudioContext(); sound.resume(); } catch { sound = null; }
    navigator.wakeLock?.request("screen").then((l) => { if (until) { awake?.release(); awake = l; } else l.release(); }).catch(() => {});
    clearInterval(tick);
    tick = setInterval(step, 250);
    draw();
  }
  function stop() { until = 0; clearInterval(tick); awake?.release(); awake = null; draw(); }
  return { start, stop, draw, more: () => { until += 30000; draw(); } };
})();
ACT["rest-more"] = () => Rest.more();
ACT["rest-skip"] = () => Rest.stop();

// ── One lift over time ──────────────────────────────────────────────────────
let lift = null;
SCREENS.lift = {
  draw() {
    const l = lift;
    setView(`${band(l.name, l.now ? `<p class="huge" style="font-size:40px">${l.now} ${l.unit}</p><p class="soft">Estimated one-rep max</p>` : "", { pushed: true })}<main class="body" id="body">${!l.times ? "" : !l.times.length ? empty("Not done yet", "What you lift shows here after your first workout with it.")
      : `<div class="pad">${l.points.length > 1 ? this.chart(l) : ""}${l.heaviest ? `<h2>Heaviest</h2><p>${esc(l.heaviest)}</p>` : ""}
        <h2>Every time</h2><div class="rows">${l.times.map((t) => `<div class="row line"><span class="name">${esc(t.sets)}<span class="sub">${esc(t.when)}</span></span></div>`).join("")}</div></div>`}</main>`);
  },
  chart(l) {
    const day = (p) => +new Date(p.date), xs = l.points.map(day), ys = l.points.map((p) => p.max), x0 = xs[0], x1 = xs[xs.length - 1], lo = Math.min(...ys), hi = Math.max(...ys);
    const pts = l.points.map((p) => [8 + (x1 > x0 ? (day(p) - x0) / (x1 - x0) : .5) * 290, 88 - (hi > lo ? (p.max - lo) / (hi - lo) : .5) * 58]);
    const [[sx, sy], [ex, ey]] = [pts[0], pts[pts.length - 1]], first = l.points[0], last = l.points[l.points.length - 1];
    const text = (x, y, t) => `<text x="${x}" y="${y}" fill="var(--ink)" font-size="15" font-weight="700">${t}</text>`;
    return `<h2>Estimated one-rep max</h2><svg class="chart" viewBox="0 0 350 112" role="img" aria-label="${esc(`${first.max} ${l.unit} on ${first.label}, ${last.max} on ${last.label}`)}"><path d="M0 104H350" stroke="var(--line)"/>
      <path d="M${pts.map((p) => p.map((n) => n.toFixed(1)).join(" ")).join("L")}" stroke="var(--accent)" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><circle cx="${ex}" cy="${ey}" r="6" fill="var(--accent)" stroke="var(--bg)" stroke-width="2"/>
      ${text(sx - 6, sy - 12, first.max)}${text(ex + 13, ey + 5, last.max)}</svg><div class="ends sub" style="width:88%"><span>${esc(first.label)}</span><span>${esc(last.label)}</span></div>`;
  },
  async load() {
    const { name } = lift;
    try { const l = await api(`gym/lift?name=${encodeURIComponent(name)}`); if (lift.name === name) { lift = l; if (shown() === "lift") this.draw(); } }
    catch (e) { setBody("lift", failed(e, "again")); }
  },
};
function openLift(name) { lift = { name }; pushPage("lift"); }
ACT.lift = (el) => openLift(el.dataset.name);

// ── Bringing a plan in ──────────────────────────────────────────────────────
let gpaste = { text: "" };
SCREENS["add-gym"] = {
  draw() {
    if (gpaste.old) return this.old();
    const f = gpaste.found, t = f?.tabs[gpaste.tab];
    const sw = (key, name, sub) => `<div class="row line"><span class="name">${name}<span class="sub">${sub}</span></span><button class="switch" role="switch" data-act="gym-flip" data-key="${key}" aria-label="${name}" aria-checked="${gpaste[key]}"><i></i></button></div>`;
    setView(`${header("Add a gym plan", "", { pushed: true })}<main class="body" id="body"><div class="pad">${f ? `
      <p class="big" style="margin-top:8px;font-size:30px">${plural(t.days.length, "day")}, ${plural(t.exercises, "exercise")}</p><p class="sub" style="font-size:16px">${facts(t.name && esc(t.name), t.weeks > 1 && plural(t.weeks, "week"))}</p>
      ${this.ask(f)}
      ${f.tabs.length > 1 ? `<label class="field">Which part to follow<select id="gym-tab">${f.tabs.map((x, i) => `<option value="${i}"${i === gpaste.tab ? " selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>` : ""}
      ${t.weeks > 1 && gpaste.plan ? `<label class="field">Week 1 starts<input type="date" id="gym-start" value="${esc(gpaste.start ?? t.start ?? "")}"></label>` : ""}
      ${gpaste.text ? `<div class="row" style="margin-top:8px"><span class="name">The weights are in</span>${seg("The weights are in", "gym-unit", [["lb", "lb"], ["kg", "kg"]], t.unit)}</div>` : ""}
      ${f.logged ? `<div class="rows" style="margin-top:12px">${sw("history", "Bring in what you lifted", `${plural(f.logged, "workout")}, ${f.from === f.to ? esc(f.from) : `${esc(f.from)} to ${esc(f.to)}`}`)}${sw("plan", "Use it as your plan", gym && !gym.none ? "Replaces the one you have" : "The days below")}</div>` : gym && !gym.none ? '<p class="note">This replaces the gym plan you have. Your workouts stay.</p>' : ""}
      ${f.undated ? `<p class="note">${plural(f.undated, "workout")} had no date, so what you lifted there is left out. “Bring in old workouts” on the Gym page can add it.</p>` : ""}
      ${f.skipped.length ? `<h2>Couldn’t read</h2>${f.skipped.map((s) => `<p class="sub" style="font-size:15px">${esc(s)}</p>`).join("")}` : ""}
      ${t.days.map((d) => `<h2>${esc(d.title)}${d.week || (d.day && !d.title.startsWith(d.day)) ? `<span class="sub" style="font-weight:400"> ${facts(d.day && !d.title.startsWith(d.day) && esc(d.day), d.week && `week ${d.week}`)}</span>` : ""}</h2><div class="rows">${d.exercises.map((e) => `<div class="row line"><span class="name">${esc(e.name)}<span class="sub">${esc(e.plan)}</span></span><span class="val">${esc(e.load)}</span></div>`).join("")}</div>`).join("")}`
      : `<label class="field" style="margin-top:8px">Paste your plan or your notes<textarea id="gym-text" rows="11" placeholder="Monday&#10;Back squat 255x5(8)/x5(9)&#10;Calf raise 3x12">${esc(gpaste.text)}</textarea></label>
      <p class="note">Put each day on a line, then its exercises. 255x5(8) is 255 for 5 at RPE 8. A table of exercise, sets and effort is fine too, and so is a whole document.</p>
      <p class="note">For a training spreadsheet, open the .xlsx file.</p>`}</div></main>
      <footer class="foot">${f ? button("Go back", "gym-back", "") + button(gpaste.plan ? "Use this plan" : "Bring them in", "gym-save") : button("Open a file", "gym-file", "") + button("Read it", "gym-read")}</footer>`);
  },
  ask: (f) => { const a = f.ask[gpaste.at]; return a ? `<section class="box again" style="padding:12px 14px 14px"><p class="sub">To check: ${gpaste.at + 1} of ${f.ask.length}</p><p><b>${esc(a.exercise)}</b></p><p>You wrote <b>${esc(a.wrote)}</b>. ${a.rpe ? `Is that RPE ${a.rpe}?` : "What RPE was that?"}</p>
        <label class="field" style="margin-top:8px">RPE, or empty for none<input id="fix-rpe" inputmode="decimal" autocomplete="off" value="${a.rpe || ""}"></label><div class="btns" style="margin-top:12px">${button("That’s right", "gym-fix")}</div></section>` : ""; },
  old() {
    const f = gpaste.found, some = f && f.look.length < f.logged;
    if (f?.blocks.length) return this.blocks(f);
    setView(`${header("Old workouts", "", { pushed: true })}<main class="body" id="body"><div class="pad">${f ? `
      <p class="big" style="margin-top:8px;font-size:30px">${f.logged ? plural(f.logged, "workout") : "When was this?"}</p>${f.logged ? `<p class="sub" style="font-size:16px">${plural(f.sets, "set")}, ${f.from === f.to ? esc(f.from) : `${esc(f.from)} to ${esc(f.to)}`}</p>` : ""}
      ${f.note ? `<p class="note">${esc(f.note)}</p>` : ""}
      ${f.undated || gpaste.first ? `<label class="field">Day of the first workout<input type="date" id="old-first" value="${esc(gpaste.first || "")}"></label>
        <p class="note">${f.undated ? `${plural(f.undated, "workout")} ${f.undated === 1 ? "has" : "have"} no date. Give the first one and the rest follow on from it. About right is fine.` : "The other days follow on from this one."}</p>` : f.guessed ? `<p class="note">${plural(f.guessed, "workout")} had no date, so ${f.guessed === 1 ? "its day is" : "their days are"} worked out from the ones around ${f.guessed === 1 ? "it" : "them"}.</p>` : ""}
      ${this.ask(f)}
      ${gpaste.text ? `<div class="row" style="margin-top:8px"><span class="name">The weights are in</span>${seg("The weights are in", "gym-unit", [["lb", "lb"], ["kg", "kg"]], f.tabs[0].unit)}</div>` : ""}
      ${f.skipped.length ? `<h2>Couldn’t read</h2><p class="sub">These lines are left out. Go back to fix them.</p>${f.skipped.map((s) => `<p style="margin-top:6px;overflow-wrap:anywhere">${esc(s)}</p>`).join("")}` : ""}
      ${some ? '<p class="note">Here are the first and last few, to check.</p>' : ""}
      ${f.look.map((d) => `<h2>${esc(d.when)}${d.title ? `<span class="sub" style="font-weight:400"> ${esc(d.title)}</span>` : ""}</h2><div class="rows">${d.exercises.map((e) => `<div class="row line"><span class="name">${esc(e.name)}<span class="sub">${esc(e.sets)}</span></span></div>`).join("")}</div>`).join("")}`
      : `<label class="field" style="margin-top:14px">Paste old notes<textarea id="gym-text" rows="10" placeholder="Monday 16th Oct&#10;Back squat 255x5(8)/x5(9)&#10;&#10;Wednesday&#10;Bench 185x3(8)/x3(8)">${esc(gpaste.text)}</textarea></label>
      <p class="note">As many weeks as you like. Days without a date are worked out from the ones around them.</p><p class="note">For a training spreadsheet, open the .xlsx file.</p>`}</div></main>
      <footer class="foot">${!f ? button("Open a file", "gym-file", "") + button("Read it", "gym-read") : button("Go back", "gym-back", "") + (f.undated ? button("Use this date", "old-date") : button("Bring them in", "gym-save"))}</footer>`);
  },
  // A workbook: what each block holds, and when it was.
  blocks(f) {
    const without = (n, one, why) => (n ? `<p class="note">${plural(n, "set")} ${n === 1 ? "is" : "are"} left out because ${n === 1 ? one : why}.</p>` : ""), first = f.blocks.some((b) => ["after", ""].includes(b.how));
    setView(`${header("Old workouts", "", { pushed: true })}<main class="body" id="body"><div class="pad">
      <p class="big" style="margin-top:8px;font-size:30px">${f.logged ? plural(f.logged, "workout") : f.undated ? "When was this?" : "Nothing chosen"}</p>${f.logged ? `<p class="sub" style="font-size:16px">${plural(f.sets, "set")}, ${esc(f.from)} to ${esc(f.to)}</p>` : ""}
      ${first ? `<label class="field">Week 1 of ${esc(f.blocks.find((b) => ["after", ""].includes(b.how)).name)} started<input type="date" id="old-first" value="${esc(gpaste.first || "")}"></label>
        <p class="note">${f.undated ? `${plural(f.undated, "workout")} ${f.undated === 1 ? "has" : "have"} no date. Blocks without one follow on from this day.` : "Blocks without a date follow on from this day."}</p>` : ""}
      <h2>Blocks</h2><p class="sub">Tap one to change its date or leave it out.</p>
      <div class="rows">${f.blocks.map((b, i) => line(b.name, facts(b.from || "No date yet", plural(b.weeks, "week"), BLOCK_HOW[b.how]), `<span class="val">${b.on ? plural(b.sets, "set") : "Left out"}</span>${chev()}`, "block", `data-i="${i}"`)).join("")}</div>
      ${f.blocks.some((b) => b.on && b.had) ? '<p class="note">Blocks you’ve brought in before are updated, not added again. Workouts you changed in Stride stay as they are.</p>' : ""}
      ${without(f.left_out.reps, "it has no number of reps, like “AMRAP”", "they have no number of reps, like “AMRAP”")}${without(f.left_out.weight, "its weight couldn’t be read", "their weights couldn’t be read")}
      ${f.look.length ? `<h2>A few to check</h2>${f.look.map((d) => `<h3 class="dated">${esc(d.when)}</h3><div class="rows">${d.exercises.map((e) => `<div class="row line"><span class="name">${esc(e.name)}<span class="sub">${esc(e.sets)}</span></span></div>`).join("")}</div>`).join("")}` : ""}</div></main>
      <footer class="foot">${button("Go back", "gym-back", "")}${f.undated ? button("Use this date", "old-date") : button("Bring them in", "gym-save", "main", f.ready ? "" : "disabled")}</footer>`);
  },
  load() {},
};
ACT["old-gym"] = () => { gpaste = { text: "", old: true }; pushPage("add-gym"); };
ACT["old-date"] = async (el) => {
  const day = $("#old-first").value;
  if (!day) { $("#old-first").focus(); return snack("Choose the day first.", { kind: "warn" }); }
  el.disabled = true;
  gpaste.first = day;
  try { if (gpaste.file) await blockChange({ first: day }); else await gymRead(gpaste.found.tabs[0].unit); } catch (e) { gpaste.first = null; el.disabled = false; problem(e); }
};
document.addEventListener("change", (e) => { if (e.target.id === "old-first" && gpaste.first && e.target.value) ACT["old-date"](e.target); });
const BLOCK_HOW = { calendar: "dated by its calendar", year: "year put right", twice: "date shared with another", before: "just before the next", chosen: "your date" };
async function blockChange(change) {
  const y = $("#body")?.scrollTop || 0;
  gpaste.found = await api("gym/dates", "POST", change);
  gpaste.first = gpaste.found.first;
  SCREENS["add-gym"].draw();
  $("#body").scrollTop = y;
}
ACT.block = (el) => {
  const b = gpaste.found.blocks[+el.dataset.i], n = b.left_out;
  openSheet(b.name, `<p class="sub" style="font-size:16px">${facts(plural(b.workouts, "workout"), plural(b.sets, "set"), n.reps && `${n.reps} without reps`, n.weight && `${n.weight} with a weight I couldn’t read`)}</p>
    <label class="field">Week 1 starts<input type="date" id="block-start" value="${esc(b.start || "")}"></label>
    <div class="btns">${button(b.on ? "Leave it out" : "Bring it in", "block-on", "", `data-name="${esc(b.name)}" data-on="${b.on ? "" : 1}"`)}${button("Use this date", "block-date", "main", `data-name="${esc(b.name)}"`)}</div>
    ${b.how === "chosen" ? `<button class="do" data-act="block-date" data-name="${esc(b.name)}" data-clear="1">Go back to the date Stride worked out</button>` : ""}`);
};
ACT["block-on"] = async (el) => { el.disabled = true; try { await blockChange({ name: el.dataset.name, on: !!el.dataset.on }); await closeLayer(); } catch (e) { el.disabled = false; problem(e); } };
ACT["block-date"] = async (el) => {
  const start = el.dataset.clear ? null : $("#block-start").value;
  if (start === "") return $("#block-start").focus();
  el.disabled = true;
  try { await blockChange({ name: el.dataset.name, start }); await closeLayer(); } catch (e) { el.disabled = false; problem(e); }
};
ACT["add-gym"] = () => { gpaste = { text: "" }; pushPage("add-gym"); };
function gymFound(found) {
  Object.assign(gpaste, { found, tab: found.tabs.length - 1, at: 0, fixes: {}, history: found.logged > 0, plan: !gpaste.old, start: undefined });
  if (shown() === "add-gym") SCREENS["add-gym"].draw();
}
async function gymRead(unit) { gymFound(await api("gym/check", "POST", { text: gpaste.text, unit, old: gpaste.old, first: gpaste.first })); }
ACT["gym-read"] = async (el) => { gpaste.text = $("#gym-text").value; el.disabled = true; try { await gymRead(); } catch (e) { el.disabled = false; problem(e); } };
ACT["gym-unit"] = async (el) => { try { await gymRead(el.dataset.v); } catch (e) { problem(e); } };
ACT["gym-back"] = () => { gpaste.found = gpaste.first = gpaste.file = null; SCREENS["add-gym"].draw(); };
ACT["gym-flip"] = (el) => {
  const { key } = el.dataset, y = $("#body").scrollTop;
  gpaste[key] = !gpaste[key];
  gpaste.start = $("#gym-start")?.value ?? gpaste.start;
  if (!gpaste.plan && !gpaste.history) gpaste[key === "plan" ? "history" : "plan"] = true;
  SCREENS["add-gym"].draw();
  $("#body").scrollTop = y;
};
ACT["gym-fix"] = () => {
  gpaste.fixes[gpaste.at] = $("#fix-rpe").value.replace(",", ".");
  gpaste.start = $("#gym-start")?.value ?? gpaste.start;
  gpaste.at += 1;
  SCREENS["add-gym"].draw();
};
ACT["gym-save"] = async (el) => {
  el.disabled = true;
  try {
    const r = await api("gym/save", "POST", { tab: gpaste.tab, start: $("#gym-start")?.value || null, fixes: gpaste.fixes, history: gpaste.history, plan: gpaste.plan });
    gymWeek = null; plan = null;
    await closeLayer();
    if (!page && !["gym", "today"].includes(tab)) show("gym");
    const got = r.added || r.updated;
    snack(facts(gpaste.plan && "Gym plan added", r.added && `${plural(r.added, "workout")} brought in`, r.updated && `${r.updated} updated`) || "You already have all of those",
      got && gpaste.old ? { ms: 9000, action: "Undo", onAction: async () => { try { await api("gym/unimport", "POST", {}); SCREENS[shown()].load(); } catch (e) { problem(e); } } } : {});
  } catch (e) { el.disabled = false; problem(e); }
};
ACT["gym-file"] = () => {
  $("#gym-pick")?.remove();
  document.body.insertAdjacentHTML("beforeend", '<input type="file" id="gym-pick" accept=".xlsx,.txt,.csv,.tsv,.md,text/*" hidden>');
  $("#gym-pick").click();
};
async function gymFile(file) {
  if (!/\.xls[xm]?$/i.test(file.name)) { $("#gym-text").value = await file.text(); return; }
  try { gpaste.text = ""; await readWorkbook(file); } catch (e) { problem(e.message === "Failed to fetch" ? new Error("Couldn’t reach Stride.") : e); }
}
async function readWorkbook(file) {
  const end = snack("Reading the workbook", { kind: "work" });
  try {
    const r = await fetch(`${API}/gym/file?old=${!!gpaste.old}`, { method: "POST", body: file });
    const got = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(got.detail || "That file couldn’t be read.");
    gpaste.file = file;
    gpaste.first = got.first;
    gymFound(got);
  } finally { end(); }
}

// ── Gym's side of Progress ──────────────────────────────────────────────────
let strong = null;
const progOf = () => localStorage.getItem("stride-progress") || "runs";
const progSeg = () => `<div style="padding-top:8px">${seg("Progress in", "prog", [["runs", "Runs"], ["gym", "Gym"]], progOf())}</div>`;
ACT.prog = (el) => { localStorage.setItem("stride-progress", el.dataset.v); SCREENS.progress.draw(); SCREENS.progress.load(); };
const gymProgress = {
  draw() {
    const s = strong;
    if (!s) return setView(`${band("Progress", "")}<main class="body" id="body"><div class="pad">${progSeg()}</div></main>`);
    setView(`${band("Progress", s.any ? `<p class="big" style="font-size:30px">${esc(s.headline || `${plural(s.workouts, "workout")} in 7 days`)}</p><p class="soft" style="margin-top:6px">${s.headline ? "Your best four weeks against the four before" : "Your lifts compare once you’ve trained for a few weeks"}</p>` : "")}
      <main class="body" id="body"><div class="pad">${progSeg()}${!s.any ? empty("Nothing to show yet", "Your lifts show here after your first workout.") : `
        ${s.lifts.length ? `<h2>Estimated one-rep max</h2><div class="rows">${s.lifts.map((l) => line(l.name, l.change, `<strong>${esc(l.max)}</strong>${chev()}`, "lift", `data-name="${esc(l.name)}"`)).join("")}</div>` : '<p class="note">Nothing lifted in the last eight weeks.</p>'}
        ${s.muscles.length ? `<h2>Sets in the last 7 days</h2>${s.muscles.map((m) => `<div class="split wide"><span>${esc(m.name)}</span><span class="bar"><i style="width:${m.width}%"></i></span><strong>${m.sets}</strong></div>`).join("")}` : ""}`}</div></main>`);
  },
  async load() { try { strong = await api("gym/progress"); if (shown() === "progress" && progOf() === "gym") this.draw(); } catch (e) { if (!strong) problem(e, () => this.load()); } },
};
