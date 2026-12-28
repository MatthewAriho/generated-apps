/* Today: one day's run and gym together, with the week around it. What counts as
   done, planned or more than usual is worked out by the server. */
"use strict";

let day = null, dayAt = null;      // dayAt is a date, or null for today
const todayTone = () => { const m = day?.main || day?.others?.[0] || day?.extra?.[0]; return m?.kind === "gym" ? "gym" : ""; };

SCREENS.today = {
  draw() {
    const d = day;
    if (!d) return setView(`${band("Today", "")}<main class="body" id="body"></main>`);
    setView(`${band(d.name, "", { buttons: this.arrow(d.before, "back", "The week before") + this.arrow(d.after, "chev", "The week after") })}<main class="body long" id="body"><section class="head"><div class="in">${this.strip(d)}${this.hero(d)}</div></section>${this.html(d)}</main>`);
  },
  arrow: (v, i, label) => iconButton(i, label, "day-week").replace("<button", `<button data-v="${v}"`),
  strip: (d) => `<div class="strip">${d.strip.map((x) =>
    `<button data-act="day" data-v="${x.date}" class="${x.today ? "now" : ""}" aria-pressed="${x.on}" aria-label="${esc(x.label)}"><span>${x.letter}</span><strong>${x.number}</strong><span class="marks">${x.marks.map((m) => `<i class="is-${m.kind}${m.done ? " full" : ""}"></i>`).join("")}</span></button>`).join("")}</div>`,
  hero(d) {
    const m = d.main, did = !m && (d.others.length || d.extra.length), kind = todayTone();
    const art = !m && !did ? "" : kind === "gym" ? `<div class="roadbox">${road(did ? 1 : 0, 1, { label: did ? "Workout done" : "Workout to do" })}</div>`
      : `<div style="margin:14px 0">${lap(m?.parts || [[1, 1]], { h: 74, thick: 16, at: did ? 1e6 : 0, label: did ? "Run done" : "The run as one lap" })}</div>`;
    const go = d.going ? `<button class="btn white" data-act="open-workout" data-id="${d.going.id}">Carry on with ${esc(d.going.title)}</button>`
      : !m || d.ahead ? "" : m.timer ? `<button class="btn white" data-act="plan-timer" data-key="${esc(m.key)}">Start the timer</button><button class="btn clear" data-act="day-tick" data-key="${esc(m.key)}">Done</button>`
      : m.workout ? `<button class="btn white" data-act="gym-start" data-i="${m.workout.i}" data-week="${m.workout.week}">Start workout</button><button class="btn clear" data-act="gym-day" data-i="${m.workout.i}" data-week="${m.workout.week}">Look</button>`
      : `<button class="btn white" data-act="day-tick" data-key="${esc(m.key)}">Mark as done</button>`;
    return `<p class="big" style="font-size:30px">${esc(d.head.title)}</p>${d.head.sub ? `<p class="soft" style="margin-top:4px">${esc(d.head.sub)}</p>` : ""}${art}${go ? `<div class="btns" style="margin:${art ? 0 : 14}px 0 0">${go}</div>` : ""}`;
  },
  recovery(d) {
    const r = d.recovery, w = d.swap;
    if (!r) return "";
    const bar = (x) => (x.at === null ? "" : `<span class="gauge" aria-hidden="true"><i></i><u style="left:${x.at}%"></u></span>`);
    const inside = (x) => `<span class="t"><span>${esc(x.name)}</span><strong>${esc(x.value)}</strong></span>${bar(x)}`;
    return `<h2>Recovery</h2><div class="box recovery"><strong class="says">${esc(r.title)}</strong><p>${esc(r.text)}</p>
      ${w ? `${w.say ? `<p>${esc(w.say)}</p>` : ""}<button class="do" data-act="ease" data-v="${w.on ? "" : 1}">${esc(w.label)}</button>` : ""}
      ${r.rows.map((x) => (x.key ? `<button class="m" data-act="see-body" data-v="${x.key}">${inside(x)}</button>` : `<div class="m">${inside(x)}</div>`)).join("")}
      ${r.band ? '<p class="usual"><i></i>Your usual</p>' : ""}${r.phone ? '<button class="do" data-act="phone">Add sleep and heart rate</button>' : ""}</div>`;
  },
  html(d) {
    const left = Timer.left();
    const item = (x) => `<div class="task"><span class="what">${icon(x.kind === "gym" ? "bar" : "run", 20)}</span>
      <button class="name open-it" ${x.run ? `data-act="open-run" data-run="${esc(JSON.stringify(x.run))}"` : x.id ? `data-act="open-workout" data-id="${x.id}"` : x.workout ? `data-act="gym-day" data-i="${x.workout.i}" data-week="${x.workout.week}"` : "disabled"}>${esc(x.title)}${x.sub ? `<span class="sub">${esc(x.sub)}</span>` : ""}</button>
      ${x.key && !x.id ? `<button class="tick" role="checkbox" data-act="day-tick" data-key="${esc(x.key)}" aria-checked="${x.done}" aria-label="${esc(x.title)}"><i>${icon("check", 18, 2.6)}</i></button>`
        : x.id ? `<span class="ok">${icon("check", 22, 2.6)}</span>` : x.workout ? `<span class="to">${chev()}</span>` : ""}</div>`;
    const cell = (x, unit = "") => (x.of ? `${x.done} of ${x.of}` : `${x.done || "–"}`) + unit, next = (x) => x.of || "–";
    const shown = [["Runs", "run"], ["Km", "km"], ["Gym", "gym"]].filter(([, k]) => d.weeks.some((w) => w[k].done || w[k].of));
    return `${left ? `<div class="nudge"><button class="do" data-act="carry-on">Carry on with ${esc(left.title)}</button>${iconButton("x", "Don’t carry on", "drop")}</div>` : ""}<div class="pad">
      ${d.has.run && d.has.gym ? "" : `<div class="rows" style="margin-top:8px">${d.has.run ? "" : '<button class="row do" data-act="add-plan">Add a running plan</button>'}${d.has.gym ? "" : '<button class="row do" data-act="add-gym">Add a gym plan</button>'}</div>`}
      ${this.recovery(d)}
      ${d.others.length ? `<h2>${d.main ? (d.is_today ? "Also today" : "Also planned") : "Planned"}</h2><div class="tasks">${d.others.map(item).join("")}</div>` : ""}
      ${d.loose ? `<h2>Next in the gym</h2><div class="rows">${line(d.loose.title, d.loose.sub, chev(), "gym-day", `data-i="${d.loose.workout.i}" data-week="${d.loose.workout.week}"`)}</div>` : ""}
      ${d.extra.length ? `<h2>Recorded</h2><div class="tasks">${d.extra.map(item).join("")}</div>` : ""}
      ${d.ahead ? "" : `<h2>How ${d.is_today ? "do" : "did"} you feel?</h2><div class="feel" role="group" aria-label="How you feel">${d.feelings.map(([k, t]) => `<button data-act="feel" data-v="${k}" aria-pressed="${d.feel === k}">${t}</button>`).join("")}</div>`}
      ${d.next.length ? `<h2>Next</h2><div class="rows">${d.next.map((x) => `<button class="row line" data-act="day" data-v="${x.date}"><span class="what">${icon(x.kind === "gym" ? "bar" : "run", 20)}</span><span class="name">${esc(x.title)}${x.sub ? `<span class="sub">${esc(x.sub)}</span>` : ""}</span><span class="val">${x.when}</span></button>`).join("")}</div>` : ""}
      ${shown.length ? `<h2>Week by week</h2><table class="weeks"><thead><tr><td></td>${d.weeks.map((w, i) => `<th scope="col"${i === 1 ? ' class="on"' : ""}>${w.name.replace(" week", "")}</th>`).join("")}</tr></thead><tbody>${shown.map(([n, k]) =>
        `<tr><th scope="row">${n}</th>${d.weeks.map((w, i) => `<td${i === 1 ? ' class="on"' : ""}>${i === 2 ? next(w[k]) : cell(w[k])}</td>`).join("")}</tr>`).join("")}</tbody></table>` : ""}
      <h2>Timer</h2><div class="rows"><button class="row line" data-act="intervals"><span class="name">Interval timer<span class="sub">Your own sessions, with beeps and a voice</span></span>${chev()}</button></div></div>`;
  },
  async load() {
    const want = dayAt;
    try {
      const d = await api(`today${want ? `?day=${want}` : ""}`);
      if (want !== dayAt) return;
      const same = day?.date === d.date;
      day = d;
      if (shown() === "today") { const y = $("#body").scrollTop; this.draw(); if (same) $("#body").scrollTop = y; }
    } catch (e) { if (!day) setBody("today", failed(e, "again")); else problem(e); }
  },
};
const goDay = async (v) => { dayAt = v === day.strip.find((x) => x.today)?.date ? null : v; await SCREENS.today.load(); };
ACT.day = async (el) => { const v = el.dataset.v; await goDay(v); $(`.strip [data-v="${v}"]`)?.focus({ preventScroll: true }); };
// A week along, on the same weekday.
ACT["day-week"] = async (el) => {
  const label = el.getAttribute("aria-label"), i = day.strip.findIndex((x) => x.on), at = new Date(`${el.dataset.v}T12:00:00Z`);
  at.setUTCDate(at.getUTCDate() + i);
  await goDay(at.toISOString().slice(0, 10));
  $(`.head [aria-label="${label}"]`)?.focus({ preventScroll: true });
};
ACT["day-tick"] = async (el) => {
  const { key } = el.dataset, now = [day.main, ...day.others].find((x) => x?.key === key), done = !now.done;
  el.disabled = true;
  try {
    await api("plan/tick", "POST", { key, done });
    await SCREENS.today.load();
    if (done) snack("Marked as done", { action: "Undo", onAction: async () => { try { await api("plan/tick", "POST", { key, done: false }); SCREENS[shown()].load(); } catch (e) { problem(e); } } });
  } catch (e) { el.disabled = false; problem(e); }
};
ACT.feel = async (el) => {
  const v = el.dataset.v, was = day.feel, date = day.date;
  day.feel = was === v ? null : v;
  for (const b of el.parentElement.children) b.setAttribute("aria-pressed", b.dataset.v === day.feel);
  try { await api("feel", "POST", { day: date, feel: day.feel }); await SCREENS.today.load(); $(`.feel [data-v="${v}"]`)?.focus({ preventScroll: true }); }
  catch (e) { if (day.date === date) { day.feel = was; if (shown() === "today") SCREENS.today.draw(); } problem(e); }
};
ACT.ease = async (el) => {
  const on = !!el.dataset.v;
  el.disabled = true;
  const put = async (v) => { await api("today/ease", "POST", { on: v }); await SCREENS.today.load(); };
  try { await put(on); snack(on ? "Eased, for today only" : "Back to the plan", on ? { action: "Undo", onAction: () => put(false).catch(problem) } : undefined); }
  catch (e) { el.disabled = false; problem(e); }
};
ACT["see-body"] = (el) => { localStorage.setItem("stride-body", el.dataset.v); localStorage.setItem("stride-progress", "body"); BodyZoom.from = null; show("progress"); };
// The app can stay open overnight: come back to the new today.
let seenOn = new Date().toDateString();
document.addEventListener("visibilitychange", () => {
  if (document.hidden || shown() !== "today") return;
  if (seenOn !== new Date().toDateString()) { seenOn = new Date().toDateString(); dayAt = null; }
  SCREENS.today.load();
});
