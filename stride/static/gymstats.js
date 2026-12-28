/* Gym's side of Progress: lifts, blocks and muscles. Every number and sentence comes
   from the server (core/gymstats.py); this places them. */
"use strict";

const progOf = () => localStorage.getItem("stride-progress") || "runs";
const gymTab = () => localStorage.getItem("stride-gymtab") || "lifts";
const progSeg = () => `<div style="padding-top:8px">${seg("Progress in", "prog", [["runs", "Runs"], ["gym", "Gym"], ["body", "Body"]], progOf())}</div>`;
const gymTabs = () => `<div class="subtabs" role="group" aria-label="Show">${[["lifts", "Lifts"], ["blocks", "Blocks"], ["muscles", "Muscles"]].map(([k, n]) => `<button data-act="gym-tab" data-v="${k}" aria-pressed="${gymTab() === k}">${n}</button>`).join("")}</div>`;
ACT.prog = (el) => { localStorage.setItem("stride-progress", el.dataset.v); SCREENS.progress.draw(); SCREENS.progress.load(); };
ACT["gym-tab"] = (el) => { localStorage.setItem("stride-gymtab", el.dataset.v); gymProgress.draw(); gymProgress.load(); };

const joinDots = (ps) => (ps.length ? `M${ps.map((p) => p.map((n) => n.toFixed(1)).join(" ")).join("L")}` : "");
const topOf = (x, size = 30) => (x?.big ? `<p class="big" style="font-size:${size}px">${esc(x.big)}</p><p class="soft" style="margin-top:6px">${esc(x.sub)}</p>` : "");
const oneOf = (l) => line(l.name, l.sub, `${l.best ? `<strong>${esc(l.best)}</strong>` : ""}${chev()}`, "lift", `data-name="${esc(l.name)}"`);
// Even steps for a scale that holds lo to hi: [from, to, step].
function scale(lo, hi, most = 4) {
  const step = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500].find((s) => (Math.ceil(hi / s) - Math.floor(lo / s)) <= most) || 1000;
  const a = Math.floor(lo / step) * step;
  return [a, Math.max(a + step, Math.ceil(hi / step) * step), step];
}
const rungs = ([a, b, step], y, left, right) => { let g = ""; for (let v = a; v <= b; v += step) g += `<path d="M${left} ${y(v).toFixed(1)}H${right}" stroke="var(--line)"/><text x="${left - 6}" y="${(y(v) + 4).toFixed(1)}" text-anchor="end">${v}</text>`; return g; };

// Drag along a chart, or use the arrow keys, to choose one of its points.
function dragAlong(el, count, at, pick) {
  el.addEventListener("pointerdown", (e) => { el.setPointerCapture(e.pointerId); pick(at(e.clientX)); });
  el.addEventListener("pointermove", (e) => { if (el.hasPointerCapture(e.pointerId)) pick(at(e.clientX)); });
  el.addEventListener("keydown", (e) => {
    const by = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, Home: -count, End: count }[e.key];
    if (by) { e.preventDefault(); pick(Math.max(0, Math.min(count - 1, +el.getAttribute("aria-valuenow") + by))); }
  });
}

// ── Progress, Gym ───────────────────────────────────────────────────────────
const strong = {};
let find = "";
const gymProgress = {
  draw() {
    const t = gymTab(), s = strong[t], none = empty("Nothing to show yet", "Your lifts show here after your first workout.");
    setView(`${band("Progress", topOf(s, t === "lifts" && s?.main.length ? 44 : 30))}<main class="body" id="body"><div class="pad">${progSeg()}${gymTabs()}${!s ? "" : !s.any ? none : this[t](s)}</div></main>`);
  },
  lifts(s) {
    return `${s.chart ? `<h2>${esc(s.main.map((m, i) => (i ? m.short.toLowerCase() : m.short)).join(", ").replace(/, (\w+)$/, " and $1"))}</h2><p class="sub">Best estimated max in each block, in ${s.unit}</p>${this.three(s.chart)}` : ""}
      ${s.main.length ? `<div class="rows" style="margin-top:12px">${s.main.map((m, i) => `<button class="row line" data-act="lift" data-name="${esc(m.name)}"><i class="hue hue${i}"></i><span class="name">${esc(m.name)}<span class="sub">${esc(m.best)}</span></span><strong>${esc(m.now)}</strong>${chev()}</button>`).join("")}</div>` : ""}
      ${s.lifts.length ? `<h2>All lifts</h2><input class="find" id="find-lift" type="search" placeholder="Find a lift" aria-label="Find a lift" autocomplete="off" value="${esc(find)}">
        <p class="sub" style="margin:10px 0 6px">The latest first, with your best estimated max</p><div class="rows" id="lifts-found">${this.found()}</div>` : ""}`;
  },
  found() {
    const words = find.toLowerCase().split(/\s+/).filter(Boolean), l = strong.lifts.lifts.filter((x) => words.every((w) => x.name.toLowerCase().includes(w)));
    return l.length ? l.map(oneOf).join("") : '<p class="row sub">No lift by that name</p>';
  },
  three(c) {
    const all = c.lines.flatMap((l) => l.points), x0 = Math.min(...all.map((p) => p[0])), x1 = Math.max(...all.map((p) => p[0])), sc = scale(Math.min(...all.map((p) => p[1])), Math.max(...all.map((p) => p[1]))), H = 200;
    const X = (d) => 40 + (x1 > x0 ? (d - x0) / (x1 - x0) : 0) * 226, Y = (m) => H - 24 - (m - sc[0]) / (sc[1] - sc[0]) * (H - 36), lines = c.lines.map((l, i) => ({ ...l, i })).filter((l) => l.points.length);
    // Names sit by the ends of their lines, moved apart where they'd touch.
    let under = -99;
    const at = [...lines].sort((a, b) => b.points[b.points.length - 1][1] - a.points[a.points.length - 1][1]).reduce((o, l) => { under = Math.max(Y(l.points[l.points.length - 1][1]) + 5, under + 18); return { ...o, [l.i]: under }; }, {});
    return `<svg class="plain" viewBox="0 0 350 ${H}" role="img" aria-label="${esc(lines.map((l) => `${l.name} ${l.points[0][1]} to ${l.points[l.points.length - 1][1]}`).join(", "))}">${rungs(sc, Y, 40, 270)}
      ${lines.map((l) => { const [d, m] = l.points[l.points.length - 1]; return `<g class="hue${l.i}"><path class="run" d="${joinDots(l.points.map(([a, b]) => [X(a), Y(b)]))}"/><circle cx="${X(d)}" cy="${Y(m)}" r="5"/></g><text class="lab" x="${X(d) + 11}" y="${at[l.i]}">${esc(l.name)}</text>`; }).join("")}
      <text x="40" y="${H - 4}">${esc(c.from)}</text><text x="270" y="${H - 4}" text-anchor="end">${esc(c.to)}</text></svg>`;
  },
  // The road goes back in time: a stop for each block.
  blocks(s) {
    const tall = s.blocks.map((b) => (b.small ? 52 : 100)), H = tall.reduce((a, b) => a + b, 0);
    let y = 0, d = "M45 -4", px = 45, py = -4;
    const stops = tall.map((h, i) => { const c = y + h / 2; y += h; return [i % 2 ? 24 : 66, c]; });
    for (const [x, c] of [...stops, [45, H + 4]]) { const m = (py + c) / 2; d += `C${px} ${m} ${x} ${m} ${x} ${c}`; px = x; py = c; }
    return `<div class="way"><svg class="road" style="height:${H}px" viewBox="0 0 90 ${H}" aria-hidden="true"><path class="done" d="${d}" stroke-width="20"/><path class="lane" d="${d}" stroke-width="2" stroke-dasharray="9 10"/>${stops.map(([x, c], i) => `<circle cx="${x}" cy="${c}" r="${s.blocks[i].small ? 5 : 9}"/>`).join("")}</svg>
      <div>${s.blocks.map((b, i) => `<button style="min-height:${tall[i]}px;height:${tall[i]}px" data-act="gym-block" data-id="${esc(b.id)}"><b>${esc(b.name)}</b>${b.small ? "" : `<span class="sub">${esc(b.sub)}</span>`}${b.best && !b.small ? `<span class="yet">${esc(b.best)}</span>` : ""}</button>`).join("")}</div></div>`;
  },
  muscles(s) {
    return `<div class="bodymap" role="img" aria-label="${esc(s.muscles.map((m) => `${m.name}: ${m.sets}`).join(", "))}">${shaded(true, s.muscles)}${shaded(false, s.muscles)}</div>
      <p class="shades sub"><span>Sets a week</span>${["1 to 4", "5 to 9", "10 to 14", "15 or more"].map((t, i) => `<span><i class="deep${i + 1}"></i>${t}</span>`).join("")}</p>
      <h2>Each muscle</h2><div class="rows">${s.muscles.map((m) => line(m.name, m.text, `<span class="val">${esc(m.sets)}</span>${chev()}`, "muscle", `data-name="${esc(m.key)}"`)).join("")}</div>`;
  },
  async load() {
    const t = gymTab(), ours = () => shown() === "progress" && progOf() === "gym" && gymTab() === t;
    try {
      const was = JSON.stringify(strong[t]);
      strong[t] = await api(`gym/${t === "lifts" ? "progress" : t}`);
      if (ours() && JSON.stringify(strong[t]) !== was) { const y = $("#body").scrollTop; this.draw(); $("#body").scrollTop = y; }
    } catch (e) { if (!strong[t] && ours()) problem(e, () => this.load()); }
  },
};
document.addEventListener("input", (e) => { if (e.target.id === "find-lift") { find = e.target.value; $("#lifts-found").innerHTML = gymProgress.found(); } });
// The body with each muscle as dark as its sets, and each a button.
function shaded(front, ms) {
  const marks = (side) => ms.filter((m) => m.shade).map((m) => {
    const all = body(front, [m.key], []).match(/<(ellipse|path) class="main"[^>]*>/g) || [];  // the left half, then the right
    return all.slice(0, all.length / 2).map((x) => x.replace('class="main"', `class="deep${m.shade}" data-act="muscle" data-name="${esc(m.key)}"`)).join("");
  }).join("");
  return body(front, [], []).replace("</g><g transform", () => `${marks()}</g><g transform`).replace(/<\/g><\/svg>$/, () => `${marks()}</g></svg>`);
}

// ── One lift over time ──────────────────────────────────────────────────────
let lift = null;
SCREENS.lift = {
  draw() {
    const l = lift, w = l.weeks;
    setView(`${band(l.name, l.now ? `<p class="huge" style="font-size:40px">${esc(l.now)}</p><p class="soft">${esc(l.sub)}</p>` : "", { pushed: true })}<main class="body" id="body">${!l.times ? "" : !l.times.length ? empty("Not done yet", "What you lift shows here after your first workout with it.") : `<div class="pad">
      ${w.length > 1 ? `<div class="told" id="told"></div><div class="zoom" id="zoom" role="slider" tabindex="0" aria-label="Week by week" aria-valuemin="0" aria-valuemax="${w.length - 1}"></div>
        <div class="strip-of" id="strip-of" aria-hidden="true"></div><div class="spans" role="group" aria-label="How much to show">${[[91, "3 months"], [365, "1 year"], [0, "All"]].map(([d, n]) => `<button data-act="lift-span" data-v="${d}">${n}</button>`).join("")}</div>` : ""}
      ${l.now ? `<p class="note">Estimated from ${esc(l.formula === "RPE and reps" ? l.formula : `reps, with ${l.formula}`)}. You can change that in Settings.</p>` : ""}
      ${l.records.some((r) => r.weight) ? `<h2>Records</h2><p class="sub">The heaviest you’ve lifted for 1 to 6 reps</p><div class="rows">${l.records.map((r) => `<div class="row line"><span class="reps">${r.reps}</span><span class="name">${esc(r.weight || "Not done yet")}${r.when ? `<span class="sub">${esc(r.when)}</span>` : ""}</span><span class="val">${esc(r.rpe)}</span></div>`).join("")}</div>` : ""}
      ${l.moved.length ? `<h2>Blocks that moved it most</h2><div class="rows">${l.moved.map((b) => line(b.name, b.when, `<strong>${esc(b.by)}</strong>${chev()}`, "gym-block", `data-id="${esc(b.id)}"`)).join("")}</div>` : ""}
      <h2>${l.times.length === 40 ? "The last 40 times" : "Every time"}</h2><div class="rows">${l.times.map((t) => `<div class="row line"><span class="name">${esc(t.sets)}<span class="sub">${esc(t.when)}</span></span></div>`).join("")}</div></div>`}</main>`);
    if (w?.length > 1) Zoom.start(l);
  },
  async load() {
    const { name } = lift;
    try { const l = await api(`gym/lift?name=${encodeURIComponent(name)}`); if (lift.name === name) { lift = l; if (shown() === "lift") this.draw(); } }
    catch (e) { setBody("lift", failed(e, "again")); }
  },
};
function openLift(name) { lift = { name }; Zoom.from = null; pushPage("lift"); }
ACT.lift = (el) => openLift(el.dataset.name);

// The chart you can drag and zoom. Days are whole numbers; `from` to `to` is what's in view.
const Zoom = {
  from: null, to: 0, at: 0, LEFT: 38, WIDE: 312, LEAST: 42,
  start(l) {
    this.l = l; this.p = l.weeks;
    this.first = this.p[0].day - 7; this.last = Math.max(this.p[this.p.length - 1].day + 10, this.first + this.LEAST);
    if (this.from === null) { this.from = this.first; this.to = this.last; this.at = this.p.length - 1; }
    this.at = Math.min(this.at, this.p.length - 1);
    this.view(this.from, this.to);
    this.wire();
  },
  x(day) { return this.LEFT + (day - this.from) / (this.to - this.from) * this.WIDE; },
  day(px, el) { const r = el.getBoundingClientRect(); return this.from + ((px - r.left) / r.width * 350 - this.LEFT) / this.WIDE * (this.to - this.from); },
  view(a, b) {
    const w = Math.max(this.LEAST, Math.min(b - a, this.last - this.first));
    this.from = Math.max(this.first, Math.min(a, this.last - w)); this.to = this.from + w;
    const seen = this.p.map((q, i) => i).filter((i) => this.p[i].day >= this.from && this.p[i].day <= this.to);
    if (seen.length && !seen.includes(this.at)) this.at = seen[seen.length - 1];
    this.draw(seen);
  },
  draw(seen = this.p.map((q, i) => i).filter((i) => this.p[i].day >= this.from && this.p[i].day <= this.to)) {
    const { p, at } = this, c = p[at], X = (d) => this.x(d), use = (seen.length ? seen : [at]).map((i) => p[i].max), sc = scale(Math.min(...use), Math.max(...use)), Y = (m) => 184 - (m - sc[0]) / (sc[1] - sc[0]) * 172, wide = this.to - this.from, end = this.LEFT + this.WIDE;
    let on = "", off = "", marks = "";
    p.forEach((q, i) => { if (!i) return; const d = joinDots([[X(p[i - 1].day), Y(p[i - 1].max)], [X(q.day), Y(q.max)]]); if (q.day - p[i - 1].day > 28) off += d; else on += d; });
    const few = wide < 140;
    this.l.blocks.forEach((b, i) => {
      if (b.to < this.from || b.from > this.to) return;
      const a = Math.max(this.LEFT, X(b.from)), z = Math.min(end, X(b.to));
      marks += `<rect x="${a.toFixed(1)}" y="189" width="${Math.max(1.5, z - a - 1.5).toFixed(1)}" height="6" rx="2" class="${i === c.block ? "on" : ""}"/>${few && z - a > b.name.length * 7.4 ? `<text x="${((a + z) / 2).toFixed(1)}" y="212" text-anchor="middle">${esc(b.name)}</text>` : ""}`;
    });
    if (!few) {
      const each = wide > 1500 ? 12 : wide > 420 ? 6 : 3, d = new Date((this.from - 719163) * 864e5);
      for (d.setUTCDate(1), d.setUTCMonth(d.getUTCMonth() + 1); ; d.setUTCMonth(d.getUTCMonth() + 1)) {
        const day = d / 864e5 + 719163, m = d.getUTCMonth();
        if (day > this.to) break;
        if (m % each === 0 && X(day) > this.LEFT + 8 && X(day) < end - 24) marks += `<text x="${X(day).toFixed(1)}" y="212" text-anchor="middle">${"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ")[m]}${m ? "" : ` ${d.getUTCFullYear()}`}</text>`;
      }
    }
    const here = c.day >= this.from && c.day <= this.to;
    $("#zoom").innerHTML = `<svg viewBox="0 0 350 216"><clipPath id="inside"><rect x="${this.LEFT}" y="0" width="${this.WIDE}" height="188"/></clipPath>${rungs(sc, Y, this.LEFT, end)}<g class="marks-of">${marks}</g><g clip-path="url(#inside)"><path class="run gap" d="${off}"/><path class="run" d="${on}"/></g>
      ${wide < 420 ? seen.map((i) => `<circle cx="${X(p[i].day).toFixed(1)}" cy="${Y(p[i].max).toFixed(1)}" r="3.5"/>`).join("") : ""}${here ? `<path d="M${X(c.day).toFixed(1)} 6V186" stroke="var(--ink)"/><circle class="now" cx="${X(c.day).toFixed(1)}" cy="${Y(c.max).toFixed(1)}" r="6"/>` : ""}</svg>`;
    $("#zoom").setAttribute("aria-valuenow", at);
    $("#zoom").setAttribute("aria-valuetext", `${c.when}, ${c.max} ${this.l.unit}, ${c.from}`);
    $("#told").innerHTML = `<b>${c.max} ${this.l.unit}</b><span class="sub">${esc(c.when)}</span><span>${esc(c.from)}</span><span class="sub">${esc(this.l.blocks[c.block].name)}</span>`;
    const lo = Math.min(...p.map((q) => q.max)), hi = Math.max(...p.map((q) => q.max)), sx = (d) => (d - this.first) / (this.last - this.first) * 346 + 2, a = sx(this.from), z = sx(this.to);
    $("#strip-of").innerHTML = `<svg viewBox="0 0 350 48"><path class="faint" d="${joinDots(p.map((q) => [sx(q.day), 39 - (hi > lo ? (q.max - lo) / (hi - lo) : .5) * 30]))}"/><rect x="${a.toFixed(1)}" y="1.5" width="${(z - a).toFixed(1)}" height="45" rx="8"/>${[a + 6, z - 6].map((x) => `<path class="grip" d="M${x.toFixed(1)} 17V31"/>`).join("")}</svg>`;
    document.querySelectorAll(".spans button").forEach((b) => b.setAttribute("aria-pressed", Math.abs((+b.dataset.v || this.last - this.first) - wide) < 1));
  },
  wire() {
    const z = $("#zoom"), strip = $("#strip-of"), down = new Map();
    let pinch = null, held = null;
    const near = (px) => { const d = this.day(px, z); let best = this.at, far = Infinity; this.p.forEach((q, i) => { const e = Math.abs(q.day - d); if (q.day >= this.from && q.day <= this.to && e < far) { far = e; best = i; } }); return best; };
    const pick = (i) => { if (i === this.at) return; this.at = i; const d = this.p[i].day, w = this.to - this.from; if (d < this.from || d > this.to) this.view(d - w / 2, d + w / 2); else this.draw(); };
    dragAlong(z, this.p.length, near, (i) => { if (down.size < 2 && !pinch) pick(i); });
    z.addEventListener("pointerdown", (e) => { down.set(e.pointerId, e.clientX); if (down.size === 2) { const [a, b] = down.values(); pinch = { day: this.day((a + b) / 2, z), apart: Math.max(24, Math.abs(a - b)), wide: this.to - this.from }; } });
    z.addEventListener("pointermove", (e) => {
      if (!down.has(e.pointerId)) return;
      down.set(e.pointerId, e.clientX);
      if (!pinch || down.size < 2) return;
      const [a, b] = down.values(), w = Math.max(this.LEAST, Math.min(this.last - this.first, pinch.wide * pinch.apart / Math.max(24, Math.abs(a - b)))), r = z.getBoundingClientRect(), f = (((a + b) / 2 - r.left) / r.width * 350 - this.LEFT) / this.WIDE;
      this.view(pinch.day - f * w, pinch.day - f * w + w);
    });
    const up = (e) => { down.delete(e.pointerId); if (!down.size) pinch = null; };
    z.addEventListener("pointerup", up); z.addEventListener("pointercancel", up);
    z.addEventListener("wheel", (e) => { if (!e.ctrlKey && Math.abs(e.deltaX) >= Math.abs(e.deltaY)) return; e.preventDefault(); const d = this.day(e.clientX, z), k = e.deltaY > 0 ? 1.15 : .87; this.view(d - (d - this.from) * k, d + (this.to - d) * k); }, { passive: false });
    // The strip: its ends zoom, and between them it moves.
    strip.addEventListener("pointerdown", (e) => {
      strip.setPointerCapture(e.pointerId);
      const r = strip.getBoundingClientRect(), per = (this.last - this.first) / r.width, d = this.first + (e.clientX - r.left) * per, a = Math.abs(d - this.from), b = Math.abs(d - this.to);
      held = { x: e.clientX, per, from: this.from, to: this.to, end: Math.min(a, b) < 22 * per ? (a < b ? "from" : "to") : "" };
      if (!held.end && (d < this.from || d > this.to)) { const w = this.to - this.from; this.view(d - w / 2, d + w / 2); held.from = this.from; held.to = this.to; }
    });
    strip.addEventListener("pointermove", (e) => {
      if (!held) return;
      const by = (e.clientX - held.x) * held.per;
      if (held.end === "from") this.view(Math.max(this.first, Math.min(held.from + by, held.to - this.LEAST)), held.to);
      else if (held.end) this.view(held.from, Math.min(this.last, Math.max(held.to + by, held.from + this.LEAST)));
      else this.view(held.from + by, held.to + by);
    });
    for (const t of ["pointerup", "pointercancel"]) strip.addEventListener(t, () => { held = null; });
  },
};
ACT["lift-span"] = (el) => { const d = +el.dataset.v; if (d) Zoom.view(Zoom.to - d, Zoom.to); else Zoom.view(Zoom.first, Zoom.last); };

// ── One block ───────────────────────────────────────────────────────────────
let block = null;
SCREENS["gym-block"] = {
  draw() {
    const b = block;
    setView(`${band(b.name || "Block", topOf(b), { pushed: true, buttons: b.muscles ? iconButton("edit", "Rename this block", "block-name") : "" })}<main class="body" id="body">${!b.muscles ? "" : `<div class="pad">
      ${b.best.length ? `<h2>Best estimated max</h2>${b.before ? `<p class="sub">In ${b.unit}, and the change from ${esc(b.before)}</p>` : `<p class="sub">In ${b.unit}</p>`}<div class="trio">${b.best.map((x) => `<span><span class="sub">${esc(x.name)}</span><strong>${esc(x.max)}</strong><span class="sub">${esc(x.by)}</span></span>`).join("")}</div>` : ""}
      ${b.moved.length ? `<h2>What moved</h2><p class="sub">Estimated max from its first week to its last, in ${b.unit}</p><div class="rows">${b.moved.map((m) => line(m.name, m.sub, `<strong>${esc(m.by)}</strong>${chev()}`, "lift", `data-name="${esc(m.name)}"`)).join("")}</div>` : ""}
      <h2>Sets a week</h2>${b.before ? `<p class="sub">Next to each, the sets in ${esc(b.before)}</p>` : ""}${b.muscles.map((m) => `<div class="split wide"><span>${esc(m.name)}</span><span class="bar"><i style="width:${m.width}%"></i></span><strong class="pairof">${esc(m.sets)}${b.before ? `<span class="sub">${esc(m.before)}</span>` : ""}</strong></div>`).join("")}</div>`}</main>`);
  },
  async load() { const { id } = block; try { const b = await api(`gym/block?id=${encodeURIComponent(id)}`); if (block.id === id) { block = b; if (shown() === "gym-block") this.draw(); } } catch (e) { setBody("gym-block", failed(e, "again")); } },
};
ACT["gym-block"] = (el) => { block = { id: el.dataset.id }; pushPage("gym-block"); };
ACT["block-name"] = () => { openSheet("Rename this block", `<label class="field">Name<input id="block-named" maxlength="40" autocomplete="off" enterkeyhint="done" value="${esc(block.name)}"></label><p class="note">Leave it empty to go back to the first name.</p><div class="btns">${button("Save", "block-named")}</div>`); $("#block-named").focus(); };
ACT["block-named"] = async (el) => { el.disabled = true; try { block = await api("gym/block", "POST", { id: block.id, name: $("#block-named").value }); await closeLayer(); if (shown() === "gym-block") SCREENS["gym-block"].draw(); for (const k of ["blocks", "muscles"]) delete strong[k]; } catch (e) { el.disabled = false; problem(e); } };

// ── One muscle ──────────────────────────────────────────────────────────────
let muscle = null;
SCREENS.muscle = {
  draw() {
    const m = muscle, n = m.blocks?.length;
    setView(`${band(m.name || cap(m.key), topOf(m), { pushed: true })}<main class="body" id="body">${!n ? "" : `<div class="pad"><div class="told" id="told"></div>
      <div class="pairs" id="pairs" role="slider" tabindex="0" aria-label="Block by block" aria-valuemin="0" aria-valuemax="${n - 1}"></div>
      <label class="field">Strength from<select id="muscle-lift">${m.choice.map((c) => `<option${c === m.lift ? " selected" : ""}>${esc(c)}</option>`).join("")}</select></label>
      <p class="note">Drag along the charts to read a block. Strength is the best estimated max in ${m.unit}.</p><h2>Lifts for it</h2><div class="rows">${m.lifts.map(oneOf).join("")}</div></div>`}</main>`);
    if (!n) return;
    const el = $("#pairs"), step = 312 / n;
    this.pick(m.at ?? n - 1);
    dragAlong(el, n, (px) => { const r = el.getBoundingClientRect(); return Math.max(0, Math.min(n - 1, Math.floor(((px - r.left) / r.width * 350 - 38) / step))); }, (i) => { if (i !== m.at) this.pick(i); });
  },
  pick(i) {
    const m = muscle, bs = m.blocks, n = bs.length, step = 312 / n, X = (k) => 38 + step * (k + .5), maxes = bs.map((b) => b.max).filter(Boolean), a = scale(0, Math.max(...bs.map((b) => b.sets), 1), 3), w = Math.min(24, step - 2), r = Math.min(4, w / 2);
    m.at = i;
    const y1 = (v) => 112 - (v - a[0]) / (a[1] - a[0]) * 100, s = maxes.length ? scale(Math.min(...maxes), Math.max(...maxes), 3) : null, y2 = (v) => 112 - (v - s[0]) / (s[1] - s[0]) * 100, dots = bs.map((b, k) => b.max && [X(k), y2(b.max), k]).filter(Boolean);
    $("#told").innerHTML = `<b>${esc(bs[i].name)}</b><span class="sub">${esc(bs[i].when)}</span><span>${esc(bs[i].say)}</span>`;
    $("#pairs").innerHTML = `<h2>Sets a week</h2><svg class="plain" viewBox="0 0 350 118">${rungs(a, y1, 38, 350)}${bs.map((b, k) => { const t = Math.min(112 - r, y1(b.sets)); return b.sets ? `<path class="col${k === i ? " on" : ""}" d="M${(X(k) - w / 2).toFixed(1)} 112V${(t + r).toFixed(1)}q0 -${r} ${r} -${r}h${(w - 2 * r).toFixed(1)}q${r} 0 ${r} ${r}V112Z"/>` : ""; }).join("")}</svg>
      ${s ? `<h2>Strength</h2><svg class="plain" viewBox="0 0 350 118">${rungs(s, y2, 38, 350)}<path d="M${X(i).toFixed(1)} 6V114" stroke="var(--ink)"/><path class="run" d="${joinDots(dots.map((d) => d.slice(0, 2)))}"/>${dots.map(([x, y, k]) => `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${k === i ? 6 : 3.5}"/>`).join("")}</svg>` : ""}`;
    $("#pairs").setAttribute("aria-valuenow", i);
    $("#pairs").setAttribute("aria-valuetext", `${bs[i].name}, ${bs[i].say}`);
  },
  async load() {
    const { key, want } = muscle;
    try { const m = await api(`gym/muscle?name=${encodeURIComponent(key)}&lift=${encodeURIComponent(want || "")}`); if (muscle.key === key && muscle.want === want) { muscle = { ...m, want, at: muscle.at }; if (shown() === "muscle") { const y = $("#body").scrollTop; this.draw(); $("#body").scrollTop = y; } } }
    catch (e) { if (muscle.blocks) problem(e); else setBody("muscle", failed(e, "again")); }
  },
};
const cap = (s) => s[0].toUpperCase() + s.slice(1);
ACT.muscle = (el) => { muscle = { key: el.dataset.name }; pushPage("muscle"); };
document.addEventListener("change", (e) => { if (e.target.id === "muscle-lift") { muscle.want = e.target.value; SCREENS.muscle.load(); } });

// ── How a max is estimated, in Settings ─────────────────────────────────────
ACT.formula = async () => {
  try {
    const f = await api("formulas");
    openSheet("Estimated max", `<p class="sub" style="font-size:15px">Used for every lift in Progress.${f.lift ? ` The numbers are your ${esc(f.lift)} now, in ${f.unit}.` : ""} The weights Stride suggests always go by RPE.</p>
      <div class="rows" style="margin-top:12px">${f.formulas.map((x) => `<button class="row line" data-act="use-formula" data-v="${x.key}" aria-pressed="${x.on}"><span class="chosen">${x.on ? icon("check", 20) : ""}</span><span class="name">${esc(x.name)}<span class="sub">${esc(x.about)}</span></span><strong>${esc(x.max)}</strong></button>`).join("")}</div>`);
  } catch (e) { problem(e); }
};
ACT["use-formula"] = async (el) => {
  try {
    const r = await api("settings", "POST", { formula: el.dataset.v });
    conf = { ...conf, formula: r.formula };
    for (const k in strong) delete strong[k];
    await closeLayer();
    if (shown() === "settings") SCREENS.settings.draw();
    snack(`Estimated with ${r.formula.name}`);
  } catch (e) { problem(e); }
};
