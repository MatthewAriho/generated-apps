// LiftLog frontend. Vanilla JS + inline handlers, matching the house style of
// the other apps in this repo.
//
// Note: the Tailscale Funnel strips the /liftlog prefix before requests reach
// the backend, but the browser needs it — hence the prefixed API base.
const API = "/liftlog/api";

let state = {
  tab: "library",
  summary: null,
  exercises: [],
  exercise: null,
  formula: "epley",
  metric: "e1rm",
  // Persisted: a chart style is a standing preference, not a per-visit choice.
  chartType: localStorage.getItem("ll_chart") || "bar",
  unit: "lb",
  volMode: "group",
  volGroup: null,
  volExercise: null,
};

let _chart = null;

async function api(path, opts) {
  const r = await fetch(`${API}/${path}`, opts);
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: r.statusText }));
    throw new Error(err.detail || r.statusText);
  }
  return r.json();
}

function esc(s) { const d = document.createElement("div"); d.textContent = s ?? ""; return d.innerHTML; }
function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3200);
}

document.getElementById("tabs").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab");
  if (!btn) return;
  state.tab = btn.dataset.tab;
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b === btn));
  render();
});

async function boot() {
  try {
    state.summary = await api("summary");
    const ex = await api("exercises");
    state.exercises = ex.exercises;
    if (!state.exercise && state.exercises.length) state.exercise = state.exercises[0].exercise;
    document.getElementById("subtitle").textContent =
      state.summary.sets ? `${state.summary.sets} sets · ${state.summary.exercises} exercises` : "no data yet";
  } catch (e) { toast(e.message); }
  render();
}

function render() {
  const p = document.getElementById("panel");
  if (state.tab === "import") return renderImport(p);
  if (!state.summary || !state.summary.sets) {
    p.innerHTML = `<div class="empty">No training data yet.<br><br>
      Go to <b>Import</b> and upload an .xlsx export of your workbook.</div>`;
    return;
  }
  if (state.tab === "library") return renderLibrary(p);
  if (state.tab === "prs") return renderPRs(p);
  if (state.tab === "blocks") return renderBlocks(p);
  if (state.tab === "volume") return renderVolume(p);
}

function renderLibrary(p) {
  const s = state.summary;
  let html = "";
  // Data parsed before the unit fix records pounds as kilos, so it would now
  // display ~2.2x too high. Say so on the screen rather than quietly serving
  // wrong numbers that look plausible.
  if (s.stale_import) {
    html += `<div class="card stale">
      <b>Re-import needed</b>
      <div class="muted">This library was parsed by an older version that read
      your pounds as kilograms, so every weight here reads about 2.2× too high.
      Go to Import and upload your workbooks again.</div>
    </div>`;
  }
  html += `<div class="card">
    <div class="row"><span class="muted">Sets</span><span class="big">${s.sets}</span></div>
    <div class="row"><span class="muted">Exercises</span><span>${s.exercises}</span></div>
    <div class="row"><span class="muted">Mesocycles</span><span>${s.mesocycles.length}</span></div>
    ${s.date_range ? `<div class="row"><span class="muted">Range</span><span>${s.date_range[0]} → ${s.date_range[1]}</span></div>` : ""}
    ${s.sheet_1rm_formula
      ? `<div class="row"><span class="muted">Sheet 1RM formula</span><span class="pill good">${s.sheet_1rm_formula}</span></div>`
      : (s.sheet_1rm_samples
          ? `<div class="row"><span class="muted">Sheet 1RM</span><span class="pill">RPE-based / custom</span></div>` : "")}
  </div>`;

  const card = (e, primary) => `
    <div class="card${primary ? " primary" : ""}" style="cursor:pointer"
         onclick="openExercise('${esc(e.exercise).replace(/'/g,"\\'")}')">
      <div class="row">
        <div><div>${primary ? '<span class="star">\u2605</span> ' : ""}${esc(e.exercise)}</div>
             <div class="muted">${esc(e.group)} · ${e.mesocycles} block${e.mesocycles===1?"":"s"}</div></div>
        <span class="pill${primary ? " good" : ""}">${e.sets} sets</span>
      </div></div>`;

  // The competition lifts lead, always. They're what the programme is built
  // around, and ranking purely by set count buries them under accessories that
  // are trained for higher volume by design.
  const primaries = state.exercises.filter(e => e.is_primary);
  const rest = state.exercises.filter(e => !e.is_primary);
  if (primaries.length) {
    html += `<h3>Competition lifts</h3>`;
    html += primaries.map(e => card(e, true)).join("");
  }
  html += `<h3>Most trained</h3>`;
  html += rest.slice(0, 20).map(e => card(e, false)).join("");
  p.innerHTML = html;
}

window.openExercise = function (name) {
  state.exercise = name;
  state.tab = "prs";
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("active", b.dataset.tab === "prs"));
  render();
};

async function renderPRs(p) {
  const opts = state.exercises.map(e =>
    `<option value="${esc(e.exercise)}"${e.exercise === state.exercise ? " selected" : ""}>${esc(e.exercise)}</option>`).join("");
  const formulae = (state.summary.formulae || []).filter(f => f !== "rpe").map(f =>
    `<option value="${f}"${f === state.formula ? " selected" : ""}>${f}</option>`).join("");

  p.innerHTML = `
    <div class="field"><label>Exercise</label>
      <select onchange="setExercise(this.value)">${opts}</select></div>
    <div class="field"><label>1RM formula</label>
      <select onchange="setFormula(this.value)">${formulae}</select></div>
    <div id="pr-body"><div class="empty">Loading…</div></div>`;

  try {
    const [prs, prog] = await Promise.all([
      api(`prs?exercise=${encodeURIComponent(state.exercise)}&formula=${state.formula}`),
      api(`progression?exercise=${encodeURIComponent(state.exercise)}&formula=${state.formula}&metric=${state.metric}`),
    ]);
    let html = "";
    if (prs.is_primary) {
      html += `<div class="primary-banner">Competition lift</div>`;
    }
    if (prs.best_estimated_1rm) {
      const b = prs.best_estimated_1rm;
      html += `<div class="card">
        <div class="muted">Best estimated 1RM</div>
        <div class="big accent">${b.estimated_1rm}<span class="unit">${esc(b.unit)}</span> <span class="muted" style="font-size:.8rem">from ${b.weight}${esc(b.unit)}×${b.reps}</span></div>
        <div class="muted">${b.achieved_on}${b.mesocycle ? " · " + esc(b.mesocycle) : ""}</div>
      </div>`;
    }
    html += `<h3>Personal records</h3>`;
    const keys = Object.keys(prs.records);
    if (!keys.length) html += `<div class="empty">No sets at 1–6 reps for this lift.</div>`;
    for (const k of keys) {
      const r = prs.records[k];
      html += `<div class="card"><div class="row">
        <div><div><b>${k}RM</b> — ${r.weight}${r.unit}</div>
             <div class="muted">${r.achieved_on}${r.mesocycle ? " · " + esc(r.mesocycle) : ""}</div></div>
        <div style="text-align:right">
          <div class="accent">${r.estimated_1rm}</div>
          ${r.improvement ? `<div class="pill good">+${r.improvement}</div>` : ""}
        </div></div></div>`;
    }

    const pts = prog.points;
    if (pts.length) {
      html += `<h3>Weekly progression</h3><div class="card">
        <div class="chart-types">
          ${["bar", "line", "area"].map(ty =>
            `<button class="chip${state.chartType === ty ? " active" : ""}"
                     onclick="setChartType('${ty}')">${ty}</button>`).join("")}
          <button class="chip" onclick="_chart && _chart.reset()">reset</button>
        </div>
        <div id="chart-host" class="lc"></div>
        <div class="muted" style="margin-top:.4rem">
          Drag across the chart to read any week · pinch or use +/&minus; to zoom ·
          slider to scroll · double-tap to reset. Faded points are weeks with no
          logged sets, carried forward.
        </div>
      </div>`;
    }
    document.getElementById("pr-body").innerHTML = html;
    const host = document.getElementById("chart-host");
    if (host && pts.length) {
      _chart = new LiftChart(host, {
        type: state.chartType, unit: prog.unit || state.unit,
        label: `${state.exercise} weekly estimated 1RM`,
      });
      _chart.setData(pts);
    }
  } catch (e) {
    document.getElementById("pr-body").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
}

window.setChartType = function (v) {
  state.chartType = v;
  localStorage.setItem("ll_chart", v);
  document.querySelectorAll(".chart-types .chip").forEach(b =>
    b.classList.toggle("active", b.textContent.trim() === v));
  if (_chart) _chart.setType(v);
};

window.setExercise = function (v) { state.exercise = v; render(); };
window.setFormula = function (v) { state.formula = v; render(); };

async function renderBlocks(p) {
  p.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    const data = await api("mesocycles");
    let html = `<h3>Mesocycles</h3>`;
    for (const m of data.mesocycles) {
      const groups = Object.entries(m.by_group);
      const total = groups.reduce((n, [, v]) => n + v, 0) || 1;
      html += `<div class="card">
        <div class="row"><div><b>${esc(m.mesocycle)}</b>
          <div class="muted">${m.start || "?"} → ${m.end || "?"}</div></div>
          <span class="pill">${m.working_sets} sets</span></div>
        <div style="margin-top:.5rem">
          ${groups.slice(0, 6).map(([g, n]) => `
            <div style="margin-bottom:.3rem">
              <div class="row" style="border:0;padding:0;margin:0">
                <span class="muted">${esc(g)}</span><span class="muted">${n}</span></div>
              <div class="bar"><span style="width:${n / total * 100}%"></span></div>
            </div>`).join("")}
        </div></div>`;
    }
    p.innerHTML = html || `<div class="empty">No mesocycles found.</div>`;
  } catch (e) { p.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
}

function renderImport(p) {
  const s = state.summary || {};
  p.innerHTML = `
    <div class="card">
      <h2>Import a workbook</h2>
      <p class="muted" style="margin-bottom:.7rem">
        Upload an <b>.xlsx</b> export of your training sheet. LiftLog works out each
        tab's layout on its own and reports what it understood.
        Nothing is written back to your sheets.</p>
      <div class="field"><input type="file" id="file" accept=".xlsx,.xlsm"></div>
      <button class="action primary" onclick="doImport()">Import</button>
    </div>
    <div class="card">
      <h2>Settings</h2>
      <div class="field"><label>Weight unit</label>
        <select onchange="setUnit(this.value)">
          ${["lb", "kg"].map(u =>
            `<option value="${u}"${(s.unit || "lb") === u ? " selected" : ""}>${u === "lb" ? "pounds (lb)" : "kilograms (kg)"}</option>`).join("")}
        </select></div>
      ${(s.sources || []).map(src => {
        const a = (s.anchors || {})[src] || {};
        const q = esc(src).replace(/'/g, "\\'");
        return `<div class="field">
          <label>${esc(src)}</label>
          <div class="date-pair">
            <input type="date" value="${esc(a.start || "")}" aria-label="start"
                   onchange="setAnchor('${q}', this.value, null)">
            <span class="muted">to</span>
            <input type="date" value="${esc(a.end || "")}" aria-label="end"
                   onchange="setAnchor('${q}', null, this.value)">
          </div>
        </div>`; }).join("")}
      <div class="field">
        <label>App build</label>
        <div class="row">
          <span class="muted" id="app-build">…</span>
          <button class="action" style="width:auto;padding:.45rem .9rem"
                  id="force-update-btn" onclick="forceUpdate()">Force update</button>
        </div>
      </div>
      <div class="muted" style="margin-bottom:.8rem">If the app looks stale after a
        deploy, force an update — that clears any cached copy and reloads from the
        server.</div>
      <div class="muted">Some workbooks record no dates at all — the ES file has
        none in any cell, tab name or overview. Give the real start and end and
        the blocks are laid out across that span: weeks inside a block are
        known, so the leftover time is spread evenly between blocks as deloads
        and time off. Changing these needs a re-import to take effect.</div>
    </div>
    ${s.sources && s.sources.length ? `<div class="card">
      <div class="muted">Imported</div>
      ${s.sources.map(x => `<div>${esc(x)}</div>`).join("")}
      <div class="muted" style="margin-top:.4rem">${s.imported_at || ""}</div>
      <button class="action" style="margin-top:.6rem" onclick="clearData()">Clear all data</button>
    </div>` : ""}
    <div id="import-result"></div>`;
  showBuild();
}

// Upload with real progress. fetch() cannot report upload progress at all, so
// this is XHR on purpose — on mobile data the upload is a big slice of the wait
// and a spinner that never moves is indistinguishable from a hang.
function uploadWithProgress(file, onProgress) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/import`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body = {};
      try { body = JSON.parse(xhr.responseText); } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(new Error(body.detail || `Upload failed (${xhr.status})`));
    };
    xhr.onerror = () => reject(new Error("Network error during upload"));
    xhr.ontimeout = () => reject(new Error("Upload timed out"));
    xhr.send(form);
  });
}

function importProgressHtml(pct, headline, detail) {
  return `<div class="card">
    <div class="row"><span>${esc(headline)}</span><span class="muted">${pct}</span></div>
    <div class="bar-track"><div class="bar-fill" style="width:${pct}"></div></div>
    ${detail ? `<div class="muted" style="margin-top:.45rem">${esc(detail)}</div>` : ""}
  </div>`;
}

window.doImport = async function () {
  const input = document.getElementById("file");
  if (!input.files.length) return toast("Choose a file first");
  const box = document.getElementById("import-result");
  const file = input.files[0];
  const mb = (file.size / 1e6).toFixed(1);

  try {
    box.innerHTML = importProgressHtml("0%", "Uploading…", `${file.name} · ${mb} MB`);
    const started = await uploadWithProgress(file, (frac) => {
      const pct = `${Math.round(frac * 100)}%`;
      box.innerHTML = importProgressHtml(
        pct, frac < 1 ? "Uploading…" : "Upload complete", `${file.name} · ${mb} MB`);
    });

    // Parsing happens on the server; poll the job. A big workbook takes minutes
    // on the NAS, so the phase and tab name matter more than any percentage.
    const res = await new Promise((resolve, reject) => {
      const tick = async () => {
        let job;
        try { job = await api(`import/${started.job_id}`); }
        catch (e) { return reject(e); }
        if (job.state === "error") return reject(new Error(job.error || "Import failed"));
        if (job.state === "done") return resolve(job.result);
        const pct = job.tabs_total
          ? `${Math.round((job.tabs_done / job.tabs_total) * 100)}%` : "";
        box.innerHTML = importProgressHtml(
          pct || "…",
          job.state === "opening" ? "Opening workbook…" : "Reading tabs…",
          [job.message, job.sets_so_far ? `${job.sets_so_far} sets so far` : ""]
            .filter(Boolean).join(" · "));
        setTimeout(tick, 900);
      };
      tick();
    });
    // A cached older app.js talking to a newer API produced "res.tabs is not
    // iterable" — a type error that reads like a data bug. Name the real cause.
    if (!res || !Array.isArray(res.tabs)) {
      throw new Error(
        "The page is running older code than the server. Reload the page " +
        "(pull down to refresh) and import again.");
    }
    let html = `<div class="card"><div class="row">
      <span>Imported</span><span class="big accent">${res.imported}</span></div>
      <div class="muted">${res.total_sets} sets in library</div></div>
      <h3>Per tab</h3><div class="scroll">`;
    for (const t of res.tabs) {
      const badge = t.status === "imported" ? `<span class="pill good">${t.sets} sets</span>`
                  : `<span class="pill">${t.status}</span>`;
      html += `<div class="card"><div class="row">
        <div><div>${esc(t.tab)}</div>
        <div class="muted">${t.status === "imported"
          ? `${t.weeks} weeks · stride ${t.stride}${t.unperformed ? ` · ${t.unperformed} planned but not done` : ""}`
          : esc(t.reason || (t.notes || []).join("; "))}</div></div>${badge}</div>`;
      // Name the cell so the sheet can be corrected. A silently-dropped set
      // looks identical to one that was never recorded.
      for (const c of t.suspect_cells || []) {
        html += `<div class="muted warn">row ${c.row} · ${esc(c.exercise || "")} — ${esc(c.reason)}</div>`;
      }
      html += `</div>`;
    }
    html += `</div>`;
    // boot() re-renders the whole panel, which rebuilds #import-result empty —
    // so refresh state FIRST, then write the report, or it flashes and vanishes
    // and the user never sees which cells were refused.
    _volData = null;
    await boot();
    document.getElementById("import-result").innerHTML = html;
  } catch (e) {
    document.getElementById("import-result").innerHTML = `<div class="empty">${esc(e.message)}</div>`;
  }
};

window.setUnit = async function (v) {
  try {
    await api("settings", { method: "PUT", headers: { "Content-Type": "application/json" },
                            body: JSON.stringify({ unit: v }) });
    toast(`Showing weights in ${v}`);
    await boot();
  } catch (e) { toast(e.message); }
};

window.setAnchor = async function (source, start, end) {
  try {
    // Only one field changed; keep the other as it is rather than clearing it.
    const current = ((state.summary || {}).anchors || {})[source] || {};
    const next = {
      start: start === null ? (current.start || "") : start,
      end: end === null ? (current.end || "") : end,
    };
    const res = await api("settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ anchors: { [source]: next.start ? next : null } }),
    });
    // Dates are baked into each set at parse time, so saying "saved" without
    // saying "re-import" would leave the screen contradicting the setting.
    toast(res.reimport_required
      ? "Saved — re-import that workbook to apply the new dates"
      : "Saved");
    await boot();
  } catch (e) { toast(e.message); }
};

window.clearData = async function () {
  if (!confirm("Remove all imported sets? Your sheets are untouched.")) return;
  await api("data", { method: "DELETE" });
  toast("Cleared");
  await boot();
};

boot();

// ── Volume vs strength ─────────────────────────────────────────────────────
//
// The first version was a static wall of bars for every group in every block.
// It answered "what did block N look like" — which nobody asks — and made the
// actual question, "is THIS lift going anywhere across blocks", impossible.
// So: pick one thing, see its history.

const GROUP_LABELS = {
  squat: "Squat", bench: "Bench", deadlift: "Deadlift", back: "Back",
  shoulders: "Shoulders", triceps: "Triceps", biceps: "Biceps",
  legs_accessory: "Legs (accessory)", core: "Core", other: "Other",
};
const groupLabel = g => GROUP_LABELS[g] || g;

let _volChart = null;
let _volData = null;

async function renderVolume(p) {
  p.innerHTML = `<div class="empty">Loading…</div>`;
  try {
    if (!_volData) _volData = await api(`volume?formula=${state.formula}`);
  } catch (e) {
    p.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    return;
  }
  if (!_volData.blocks.length) {
    p.innerHTML = `<div class="empty">No blocks yet. Import a workbook first.</div>`;
    return;
  }

  const groups = [...new Set(_volData.blocks.flatMap(b => b.groups.map(g => g.group)))];
  if (!state.volGroup || (state.volMode === "group" && !groups.includes(state.volGroup))) {
    state.volGroup = groups[0];
  }
  const exOpts = state.exercises.map(e =>
    `<option value="${esc(e.exercise)}"${e.exercise === state.volExercise ? " selected" : ""}>${esc(e.exercise)}</option>`).join("");

  let html = "";
  if (_volData.flags.length) {
    html += `<h3>Needs attention</h3>`;
    for (const f of _volData.flags) {
      const d = f.hard_sets - f.previous_hard_sets;
      html += `<div class="card flag ${f.strength_trend}" style="cursor:pointer"
                    onclick="showGroup('${f.group}')">
        <div class="row">
          <div><b>${esc(groupLabel(f.group))}</b>
            <div class="muted">${f.strength_trend === "regressed" ? "Peak fell" : "Peak held flat"}
              — ${f.previous_peak_e1rm} → ${f.peak_e1rm}${esc(_volData.unit)}</div></div>
          <span class="pill${f.unproductive ? " bad" : ""}">${d >= 0 ? "+" : ""}${d} sets</span>
        </div>
        ${f.unproductive ? `<div class="muted warn">Same or more work than the block
          before, with nothing to show for it.</div>` : ""}
      </div>`;
    }
  }

  html += `<h3>History across blocks</h3>
    <div class="card">
      <div class="chart-types" style="margin-bottom:.7rem">
        <button class="chip${state.volMode === "group" ? " active" : ""}" onclick="setVolMode('group')">by muscle group</button>
        <button class="chip${state.volMode === "exercise" ? " active" : ""}" onclick="setVolMode('exercise')">by exercise</button>
      </div>
      <div class="field">
        ${state.volMode === "exercise"
          ? `<select onchange="setVolExercise(this.value)">${exOpts}</select>`
          : `<select onchange="showGroup(this.value)">${groups.map(g =>
              `<option value="${g}"${g === state.volGroup ? " selected" : ""}>${esc(groupLabel(g))}</option>`).join("")}</select>`}
      </div>
      <div id="vol-chart"></div>
      <div class="muted" style="margin-top:.5rem">
        Bars are hard sets, the line is peak estimated 1RM (${esc(_volData.unit)}).
        Drag across to read a block; +/&minus; or pinch to zoom.
      </div>
    </div>
    <div id="vol-table"></div>`;

  p.innerHTML = html;
  await drawVolume();
}

async function drawVolume() {
  const host = document.getElementById("vol-chart");
  if (!host) return;
  let points = [], unit = _volData.unit, title = "";

  if (state.volMode === "exercise") {
    if (!state.volExercise) state.volExercise = state.exercise || (state.exercises[0] || {}).exercise;
    if (!state.volExercise) { host.innerHTML = `<div class="empty">No exercises.</div>`; return; }
    let data;
    try {
      data = await api(`compare?exercise=${encodeURIComponent(state.volExercise)}&formula=${state.formula}`);
    } catch (e) { host.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
    unit = data.unit;
    title = state.volExercise;
    points = data.blocks.map(b => ({
      label: b.start, value: b.peak_e1rm, secondary: b.sets,
      mesocycle: b.mesocycle,
    }));
  } else {
    title = groupLabel(state.volGroup);
    points = _volData.blocks.map(b => {
      const g = b.groups.find(x => x.group === state.volGroup);
      return g ? { label: b.start, value: g.peak_e1rm, secondary: g.hard_sets,
                   mesocycle: b.mesocycle }
               : { label: b.start, value: null, secondary: null, mesocycle: b.mesocycle };
    }).filter(pt => pt.value != null);
  }

  if (!points.length) { host.innerHTML = `<div class="empty">No data for that selection.</div>`; return; }

  if (_volChart) _volChart.destroy();
  host.innerHTML = "";
  _volChart = new LiftChart(host, {
    type: "line", unit, label: `${title} peak 1RM by block`,
    secondaryLabel: "hard sets",
  });
  _volChart.setData(points);

  // A table under the chart, because a trend answers "is it moving" and the
  // numbers answer "by how much" — and the second question always follows.
  const rows = points.map((pt, i) => {
    const prev = points[i - 1];
    const dv = prev && prev.value != null ? pt.value - prev.value : null;
    const ds = prev && prev.secondary != null ? pt.secondary - prev.secondary : null;
    const cls = dv == null ? "" : dv > 0 ? "t-up" : dv < 0 ? "t-regressed" : "t-stagnant";
    return `<div class="row vhist">
      <div><div>${esc(pt.mesocycle || pt.label)}</div>
           <div class="muted">${esc(pt.label)}</div></div>
      <div class="vnums">
        <span title="hard sets">${pt.secondary ?? "—"}${ds ? `<span class="muted"> (${ds > 0 ? "+" : ""}${ds})</span>` : ""}</span>
        <span class="accent">${pt.value}</span>
        <span class="${cls}">${dv == null ? "" : (dv > 0 ? "+" : "") + Math.round(dv)}</span>
      </div></div>`;
  }).reverse().join("");
  document.getElementById("vol-table").innerHTML =
    `<h3>Block by block</h3><div class="card">${rows}</div>`;
}

window.setVolMode = function (m) { state.volMode = m; render(); };
window.setVolExercise = function (v) { state.volExercise = v; drawVolume(); };
window.showGroup = function (g) {
  state.volMode = "group"; state.volGroup = g;
  if (state.tab !== "volume") {
    state.tab = "volume";
    document.querySelectorAll(".tab").forEach(b =>
      b.classList.toggle("active", b.dataset.tab === "volume"));
  }
  render();
};


// ── Force update ───────────────────────────────────────────────────────────
//
// Cached frontend code outliving a deploy has caused several "bugs" that were
// really a stale app.js talking to a newer API. This is the escape hatch.
window.forceUpdate = async function () {
  const btn = document.getElementById("force-update-btn");
  if (btn) { btn.disabled = true; btn.textContent = "Updating…"; }
  try {
    if (window.caches) {
      const keys = await caches.keys();
      await Promise.all(keys.map((k) => caches.delete(k)));
    }
    if (navigator.serviceWorker) {
      const regs = await navigator.serviceWorker.getRegistrations();
      await Promise.all(regs.map((r) => r.unregister()));
    }
    // A plain reload can still be answered from the HTTP cache; a one-shot
    // query parameter guarantees the next document comes from the server.
    const url = new URL(window.location.href);
    url.searchParams.set("fresh", Date.now().toString());
    window.location.replace(url.toString());
  } catch (e) {
    toast(`Update failed: ${e.message}`);
    if (btn) { btn.disabled = false; btn.textContent = "Force update"; }
  }
};

async function showBuild() {
  const el = document.getElementById("app-build");
  if (!el) return;
  try {
    const info = await api("build");
    el.textContent = info.build || "unknown";
  } catch (_) { el.textContent = "unknown"; }
}
