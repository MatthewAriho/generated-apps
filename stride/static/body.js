// Progress, Body: weight, body fat, sleep and resting heart rate. The server words and works out everything.
const bods = {};            // one answer for each measure
let bodAll = "";            // the measure whose older readings are shown
const bodyOf = () => localStorage.getItem("stride-body") || "weight";
const bodyHere = () => shown() === "progress" && progOf() === "body";
const bodyNote = (text) => { const n = $("#b-note"); n.className = "note bad"; n.textContent = text; n.scrollIntoView({ block: "nearest" }); };
const bodyKeys = { weight: [["dot", "Weigh-ins"], ["line", "Week’s average"]], fat: [["dot", "Readings"], ["line", "Week’s average"]], sleep: [["area", "Your usual night"]], pulse: [["dot", "Nights"], ["line", "Week’s average"], ["area", "Your usual range"]] };

const bodyPage = {
  draw() {
    const of = bodyOf(), b = bods[of], tabs = b?.tabs || Object.values(bods)[0]?.tabs;
    const kept = $("#body .picks")?.scrollLeft || 0;
    const page = (top, html, below = "") => {
      setView(`${band("Progress", top, { buttons: iconButton("plus", "Add your weight", "weigh") })}<main class="body" id="body"><div class="pad" style="padding-bottom:14px">${progSeg()}${tabs ? `<div class="picks" style="margin-top:12px">${tabs.map(([k, n]) => `<button data-act="body-of" data-v="${k}" aria-pressed="${k === of}">${esc(n)}</button>`).join("")}</div>` : ""}${html}</div>${below}</main>`);
      const row = $("#body .picks"), on = row && $("[aria-pressed=true]", row);
      if (on) { row.scrollLeft = kept; const r = on.getBoundingClientRect(); if (r.right > innerWidth - 20) row.scrollLeft += r.right - innerWidth + 20; else if (r.left < 20) row.scrollLeft += r.left - 20; }
    };
    if (!b) return page("", "");
    const others = b.others.length ? group("Latest week", b.others.map((o) => `<button class="row" data-act="body-of" data-v="${o.key}"><span class="name">${esc(o.name)}<span class="sub">${esc(o.sub)}</span></span><strong>${esc(o.value)}</strong>${chev()}</button>`)) : "";
    const wrong = b.problem ? `<p class="note bad">${esc(b.problem)}</p>` : "", scales = of === "weight" || of === "fat";
    if (!b.any) return page("", `${wrong}${scales
      ? empty(of === "weight" ? "No weigh-ins yet" : "No body fat yet", b.withings ? "They come in from Withings by themselves. You can also type them in." : "Connect Withings and your readings come in by themselves, or type them in.", `<div class="btns stack">${button("Add your weight", "weigh")}${b.withings ? "" : button("Connect Withings", "withings", "")}</div>`)
      : empty(of === "sleep" ? "No nights yet" : "No heart rate yet", b.heard ? "Your phone has reached Stride, but hasn’t sent any nights yet." : "A free app on your phone can send what your watch records.", `<div class="btns">${button(b.heard ? "Check the steps" : "Set up your phone", "phone")}</div>`)}`, others);
    const many = b.points.length > 1, spans = of === "sleep" ? [[14, "2 weeks"], [91, "3 months"], [365, "1 year"]] : [[91, "3 months"], [365, "1 year"], [0, "All"]];
    page(`<p class="big" style="font-size:30px">${esc(b.big)}</p><p class="soft" style="margin-top:6px">${esc(b.sub)}</p>`,
      `${wrong}${many ? `<div class="told" id="told"></div><div class="zoom" id="zoom" role="slider" tabindex="0" aria-label="Day by day" aria-valuemin="0" aria-valuemax="${b.points.length - 1}"></div>
        <div class="keyed">${[...bodyKeys[of].filter(([k]) => k !== "area" || b.usual), ...(of === "sleep" ? [] : [["dots", "No readings"]])].map(([k, n]) => `<span><i class="k-${k}"></i>${n}</span>`).join("")}</div>
        <div class="strip-of" id="strip-of" aria-hidden="true"></div><div class="spans" role="group" aria-label="How much to show">${spans.map(([d, n]) => `<button data-act="body-span" data-v="${d}">${n}</button>`).join("")}</div>` : ""}`,
      `${others}${b.months.map((m) => group(m.name, m.rows.map((r) => r.typed
        ? `<button class="row" data-act="weigh" data-id="${esc(r.id)}"><span class="name">${esc(r.day)}<span class="sub">${esc(r.sub)}</span></span><strong>${esc(r.value)}</strong>${chev()}</button>`
        : `<div class="row"><span class="name">${esc(r.day)}${r.sub ? `<span class="sub">${esc(r.sub)}</span>` : ""}</span><strong>${esc(r.value)}</strong></div>`))).join("")}
      ${b.more ? `<div class="pad"><button class="go" data-act="body-older">Show ${plural(b.more, "older reading")}</button></div>` : ""}`);
    if (many) BodyZoom.start(b);
  },
  async load() {
    const of = bodyOf(), ask = () => api(`body?of=${of}&every=${bodAll === of}`);
    const got = (b) => { bods[of] = b; if (bodyHere() && bodyOf() === of) { const y = $("#body")?.scrollTop || 0; this.draw(); $("#body").scrollTop = y; } };
    try {
      got(await ask());
      if (bods[of].withings && (await api("body/sync?auto=true", "POST")).asked) got(await ask());
    } catch (e) { if (!bods[of] && bodyHere()) setBody("progress", failed(e, "again")); else if (bodyHere()) problem(e); }
  },
};
ACT["body-of"] = (el) => { localStorage.setItem("stride-body", el.dataset.v); bodAll = ""; BodyZoom.from = null; bodyPage.draw(); $("#body").scrollTop = 0; bodyPage.load(); };
ACT["body-span"] = (el) => { const d = +el.dataset.v; if (d) BodyZoom.view(BodyZoom.to - d, BodyZoom.to); else BodyZoom.view(BodyZoom.first, BodyZoom.last); };

// The lift chart's dragging and zooming, with a day for each point.
const BodyZoom = {
  ...Zoom, LEAST: 14,
  start(b) {
    this.b = b; this.p = b.points;
    const all = this.p[this.p.length - 1].day, fresh = this.from === null, moved = !fresh && this.newest !== all;
    const edge = b.of === "sleep" ? .5 : 1;  // half a day each side is one whole bar
    this.first = this.p[0].day - edge; this.last = Math.max(all + edge, this.first + this.LEAST); this.newest = all;
    if (fresh || moved) { this.to = this.last; this.from = this.last - (b.of === "sleep" ? 14 : 91); this.at = this.p.length - 1; }
    this.at = Math.min(this.at, this.p.length - 1);
    this.view(this.from, this.to);
    this.wire();
  },
  draw() {
    const { p, at, b } = this, c = p[at], X = (d) => this.x(d), wide = this.to - this.from, end = this.LEFT + this.WIDE, night = b.of === "sleep";
    const seen = p.filter((q) => q.day >= this.from && q.day <= this.to), use = seen.length ? seen : [c];
    const vals = use.flatMap((q) => (night ? [q.from, q.to] : [q.y, q.avg])).concat(b.usual || []), lo = Math.min(...vals), hi = Math.max(...vals);
    const sc = night ? [Math.floor(lo / 3) * 3, Math.ceil(hi / 3) * 3, 3] : scale(lo, hi), T = 12, B = 184;
    const Y = (v) => (night ? T + (v - sc[0]) / (sc[1] - sc[0]) * (B - T) : B - (v - sc[0]) / (sc[1] - sc[0]) * (B - T));
    const clock = (v) => `${String((v + 12) % 24).padStart(2, "0")}:00`;
    let grid = "", days = "", marks = "";
    for (let v = sc[0]; v <= sc[1]; v += sc[2]) grid += `<path d="M${this.LEFT} ${Y(v).toFixed(1)}H${end}" stroke="var(--line)"/><text x="${this.LEFT - 5}" y="${(Y(v) + 4).toFixed(1)}" text-anchor="end">${night ? clock(v) : b.of === "fat" ? `${v}%` : v}</text>`;
    // Days while they fit, then months.
    const date = (day) => new Date((day - 719163) * 864e5), MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");
    if (wide <= 45) { const step = wide <= 16 ? 3 : 7; for (let d = Math.floor(this.to - .5); d > this.from; d -= step) if (X(d) > this.LEFT + 14 && X(d) < end - 4) days += `<text x="${X(d).toFixed(1)}" y="206" text-anchor="middle">${date(d).getUTCDate()} ${MON[date(d).getUTCMonth()]}</text>`; }
    else { const each = wide > 1500 ? 12 : wide > 700 ? 6 : wide > 200 ? 3 : 1; for (let d = Math.ceil(this.from); d < this.to; d++) { const t = date(d), m = t.getUTCMonth(); if (t.getUTCDate() === 1 && m % each === 0 && X(d) > this.LEFT + 8 && X(d) < end - 16) days += `<text x="${X(d).toFixed(1)}" y="206" text-anchor="middle">${MON[m]}${m ? "" : ` ${t.getUTCFullYear()}`}</text>`; } }
    if (b.usual) marks += `<rect class="usual" x="${this.LEFT}" width="${this.WIDE}" y="${Math.min(Y(b.usual[0]), Y(b.usual[1])).toFixed(1)}" height="${Math.abs(Y(b.usual[0]) - Y(b.usual[1])).toFixed(1)}" rx="3"/>`;
    if (night) {
      const w = Math.max(1.2, Math.min(16, this.WIDE / wide * .72));
      marks += use.map((q) => `<rect class="night${q === c ? " on" : ""}" x="${(X(q.day) - w / 2).toFixed(1)}" width="${w.toFixed(1)}" y="${Y(q.from).toFixed(1)}" height="${Math.max(2, Y(q.to) - Y(q.from)).toFixed(1)}" rx="${(w / 2).toFixed(1)}"/>`).join("");
    } else {
      let on = "", off = "";
      p.forEach((q, i) => { if (!i || q.day < this.from - 60 && p[i + 1]?.day < this.from) return; const d = joinDots([[X(p[i - 1].day), Y(p[i - 1].avg)], [X(q.day), Y(q.avg)]]); if (q.day - p[i - 1].day > 10) off += d; else on += d; });
      if (wide < 420) marks += use.map((q) => `<circle class="each" cx="${X(q.day).toFixed(1)}" cy="${Y(q.y).toFixed(1)}" r="3"/>`).join("");
      marks += `<path class="run gap" d="${off}"/><path class="run" d="${on}"/>`;
    }
    const here = c.day >= this.from && c.day <= this.to && !night;
    $("#zoom").innerHTML = `<svg viewBox="0 0 350 210"><clipPath id="inside"><rect x="${this.LEFT - 4}" y="0" width="${this.WIDE + 8}" height="188"/></clipPath>${grid}${days}<g clip-path="url(#inside)">${marks}</g>${here ? `<path d="M${X(c.day).toFixed(1)} 6V186" stroke="var(--ink)"/><circle class="now" cx="${X(c.day).toFixed(1)}" cy="${Y(c.avg).toFixed(1)}" r="6"/>` : ""}</svg>`;
    $("#zoom").setAttribute("aria-valuenow", at);
    $("#zoom").setAttribute("aria-valuetext", `${c.when}, ${c.told}, ${c.about}`);
    $("#told").innerHTML = `<b>${esc(c.told)}</b><span class="sub">${esc(c.when)}</span><span>${esc(c.about)}</span>`;
    const low = Math.min(...p.map((q) => q.avg)), high = Math.max(...p.map((q) => q.avg)), sx = (d) => (d - this.first) / (this.last - this.first) * 346 + 2, l = sx(this.from), r = sx(this.to);
    $("#strip-of").innerHTML = `<svg viewBox="0 0 350 48"><path class="faint" d="${joinDots(p.map((q) => [sx(q.day), 39 - (high > low ? (q.avg - low) / (high - low) : .5) * 30]))}"/><rect x="${l.toFixed(1)}" y="1.5" width="${(r - l).toFixed(1)}" height="45" rx="8"/>${[l + 6, r - 6].map((x) => `<path class="grip" d="M${x.toFixed(1)} 17V31"/>`).join("")}</svg>`;
    document.querySelectorAll(".spans button").forEach((el) => el.setAttribute("aria-pressed", Math.abs((+el.dataset.v || this.last - this.first) - wide) < 1));
  },
};

ACT["body-older"] = () => { bodAll = bodyOf(); bodyPage.load(); };
// Weight and body fat come from the same readings: ask for both again.
const weighedAgain = () => { for (const k in bods) if (k !== bodyOf()) delete bods[k]; BodyZoom.newest = null; if (bodyHere()) bodyPage.load(); else if (shown() === "settings") SCREENS.settings.load(); };
ACT["body-sync"] = async () => {
  const end = snack("Asking Withings", { kind: "work" });
  try { const { new: n } = await api("body/sync", "POST"); end(); snack(n ? `Added ${plural(n, "reading")}` : "Nothing new"); } catch (e) { end(); problem(e); }
  weighedAgain();
};
ACT.weigh = (el) => {
  const b = bods[bodyOf()];
  if (!b) return;
  const w = el.dataset.id && b.months.flatMap((m) => m.rows).find((x) => x.id === el.dataset.id);
  openSheet(w ? "Change your weight" : "Add your weight", `<label class="field">Weight in ${b.unit}<input id="b-weight" inputmode="decimal" autocomplete="off" value="${w ? w.number : ""}"></label>
    <label class="field">Body fat %, if you know it<input id="b-fat" inputmode="decimal" autocomplete="off" value="${w ? w.fat_number : ""}"></label>
    <label class="field">Day<input id="b-day" type="date" max="${b.today}" value="${w ? w.date : b.today}"${w ? " disabled" : ""}></label>
    <p class="note" id="b-note"></p><div class="btns">${w ? button("Delete", "weigh-delete", "", `data-id="${esc(w.id)}"`) : ""}${button("Save", "weigh-save")}</div>`);
  if (!w) $("#b-weight").focus();
};
ACT["weigh-save"] = async (el) => {
  el.disabled = true;
  try { await api("body/weight", "POST", { unit: bods[bodyOf()].unit, weight: $("#b-weight").value, fat: $("#b-fat").value, date: $("#b-day").value }); await closeLayer(); snack("Saved"); weighedAgain(); }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT["weigh-delete"] = async (el) => {
  el.disabled = true;
  try { await api(`body/weight/${encodeURIComponent(el.dataset.id)}`, "DELETE"); await closeLayer(); snack("Deleted"); weighedAgain(); }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT.withings = () => openSheet("Connect Withings", `<ol class="steps"><li>Open <a href="https://developer.withings.com/dashboard/" target="_blank" rel="noopener">your Withings developer page</a> and sign in with the account your scale uses.</li>
    <li>Make an application, and choose “Public API integration”. Any name will do.</li>
    <li>For its callback or registered URL, put <b>${esc(location.origin)}/stride/api/withings/callback</b></li><li>Copy its two codes here.</li></ol>
  <button class="do" data-act="copy-address" data-v="withings/callback">Copy that address</button>
  <label class="field">Client ID<input id="w-id" autocomplete="off" autocapitalize="off"></label><label class="field">Client secret<input id="w-secret" type="password" autocomplete="off"></label>
  <p class="note" id="b-note"></p><div class="btns">${button("Continue to Withings", "withings-go")}</div>`);
ACT["copy-address"] = async (el) => {
  try { await navigator.clipboard.writeText(`${location.origin}/stride/api/${el.dataset.v}`); el.textContent = "Copied"; } catch { bodyNote("That couldn’t be copied. Press and hold the address instead."); }
};
ACT["withings-go"] = async (el) => {
  el.disabled = true;
  try { location.href = (await api("body/withings", "POST", { client_id: $("#w-id").value, client_secret: $("#w-secret").value, page: location.origin })).go; }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT["withings-off"] = async () => { try { await api("body/withings", "DELETE"); snack("Disconnected. Your readings are still here."); weighedAgain(); } catch (e) { problem(e); } };
ACT.phone = () => openSheet("Sleep and heart rate from your phone", `<ol class="steps"><li>In Samsung Health, open Settings, Health Connect, and allow sleep and heart rate.</li>
    <li>On your phone, install Life Dashboard from <a href="https://f-droid.org/packages/com.owen282000.lifedashboard/" target="_blank" rel="noopener">F-Droid</a> or <a href="https://github.com/owen282000/life-dashboard-companion-app/releases/latest" target="_blank" rel="noopener">GitHub</a>, where it’s free.</li>
    <li>In its setup, choose Health Connect, then Webhook URL, and put <b>${esc(location.origin)}/stride/api/body/nights</b></li>
    <li>Under What to send, turn on only Sleep and Heart rate. Grant access, and allow reading in the background.</li>
    <li>Tap Sync Now for the last week, then Send history for older nights.</li>
    <li>In your phone’s settings, open Apps, Life Dashboard, Battery, and choose Unrestricted. Otherwise Android stops it.</li></ol>
  <button class="do" data-act="copy-address" data-v="body/nights">Copy that address</button><p class="note" id="b-note"></p>`);
