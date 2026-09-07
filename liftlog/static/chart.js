/* Progression chart: bar, line or area, with pan and pinch/wheel zoom.
 *
 * Windowed rather than transformed: zooming changes how many points are drawn,
 * not a CSS scale on the whole series. That keeps bar widths, labels and stroke
 * weights readable at every zoom level — a scaled SVG turns 3px bars into 30px
 * blocks and hairline strokes into slabs — and it stays cheap with 90+ weeks of
 * data because only the visible slice is ever in the DOM.
 */
(function (global) {
  "use strict";

  const MIN_VISIBLE = 4;

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  function niceTicks(min, max, count) {
    if (!isFinite(min) || !isFinite(max) || max <= min) return [min, max];
    const span = max - min;
    const step = Math.pow(10, Math.floor(Math.log10(span / count)));
    const err = (span / count) / step;
    const mult = err >= 7.5 ? 10 : err >= 3 ? 5 : err >= 1.5 ? 2 : 1;
    const s = step * mult;
    const out = [];
    for (let v = Math.ceil(min / s) * s; v <= max + 1e-9; v += s) out.push(v);
    return out.length >= 2 ? out : [min, max];
  }

  function LiftChart(host, options) {
    this.host = host;
    this.opts = Object.assign({ type: "bar", unit: "lb", label: "" }, options);
    this.points = [];
    this.visible = 0;      // 0 => all
    this.start = 0;
    this._drag = null;
    this._pinch = null;
    this._bind();
  }

  LiftChart.prototype.setData = function (points) {
    this.points = points || [];
    // Default to the most RECENT window: the last few months is what a lifter
    // actually looks at, and opening on 2024 would need a pan every time.
    const total = this.points.length;
    this.visible = total > 26 ? 26 : total;
    this.start = Math.max(0, total - this.visible);
    this.draw();
  };

  LiftChart.prototype.setType = function (type) {
    this.opts.type = type;
    this.draw();
  };

  LiftChart.prototype._window = function () {
    const total = this.points.length;
    const visible = clamp(this.visible || total, MIN_VISIBLE, Math.max(MIN_VISIBLE, total));
    const start = clamp(Math.round(this.start), 0, Math.max(0, total - visible));
    return { start: start, end: Math.min(total, start + visible), visible: visible };
  };

  LiftChart.prototype.draw = function () {
    const total = this.points.length;
    if (!total) { this.host.innerHTML = '<div class="empty">No data.</div>'; return; }

    const win = this._window();
    const slice = this.points.slice(win.start, win.end);
    const W = 1000, H = 300, padL = 52, padR = 10, padT = 12, padB = 34;
    const plotW = W - padL - padR, plotH = H - padT - padB;

    const values = slice.map(p => (p.value == null ? null : p.value));
    const present = values.filter(v => v != null);
    if (!present.length) { this.host.innerHTML = '<div class="empty">No data in view.</div>'; return; }

    // Y axis starts near the data, not at zero: a 20 lb change on a 400 lb lift
    // is invisible on a zero-based axis, and that change is the whole point.
    let lo = Math.min.apply(null, present), hi = Math.max.apply(null, present);
    const pad = (hi - lo) * 0.15 || Math.max(1, hi * 0.05);
    lo = Math.max(0, lo - pad); hi = hi + pad;

    const n = slice.length;
    const x = i => padL + (n === 1 ? plotW / 2 : (i * plotW) / (n - 1));
    const bandW = plotW / Math.max(1, n);
    const y = v => padT + plotH - ((v - lo) / (hi - lo || 1)) * plotH;

    const ticks = niceTicks(lo, hi, 4);
    let svg = `<svg class="lc-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(this.opts.label)}">`;
    for (const t of ticks) {
      svg += `<line class="lc-grid" x1="${padL}" x2="${W - padR}" y1="${y(t).toFixed(1)}" y2="${y(t).toFixed(1)}"/>`;
      svg += `<text class="lc-ylabel" x="${padL - 8}" y="${(y(t) + 4).toFixed(1)}" text-anchor="end">${Math.round(t)}</text>`;
    }

    const type = this.opts.type;
    if (type === "bar") {
      slice.forEach((p, i) => {
        if (p.value == null) return;
        const bw = Math.max(2, bandW * 0.68);
        const cx = padL + bandW * i + (bandW - bw) / 2;
        const top = y(p.value);
        svg += `<rect class="lc-bar${p.carried ? " lc-carried" : ""}" x="${cx.toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1, padT + plotH - top).toFixed(1)}"><title>${esc(p.week_start)}: ${p.value}${esc(this.opts.unit)}${p.carried ? " (carried forward)" : ""}</title></rect>`;
      });
    } else {
      // A gap in the data breaks the line rather than being bridged: drawing
      // straight through a month off would show progress that never happened.
      let d = "", open = false;
      slice.forEach((p, i) => {
        if (p.value == null) { open = false; return; }
        d += (open ? "L" : "M") + x(i).toFixed(1) + " " + y(p.value).toFixed(1) + " ";
        open = true;
      });
      if (type === "area") {
        const first = slice.findIndex(p => p.value != null);
        let lastIdx = -1;
        slice.forEach((p, i) => { if (p.value != null) lastIdx = i; });
        if (first >= 0 && lastIdx >= 0) {
          svg += `<path class="lc-area" d="${d}L ${x(lastIdx).toFixed(1)} ${(padT + plotH).toFixed(1)} L ${x(first).toFixed(1)} ${(padT + plotH).toFixed(1)} Z"/>`;
        }
      }
      svg += `<path class="lc-line" d="${d.trim()}"/>`;
      slice.forEach((p, i) => {
        if (p.value == null) return;
        svg += `<circle class="lc-dot${p.carried ? " lc-carried" : ""}" cx="${x(i).toFixed(1)}" cy="${y(p.value).toFixed(1)}" r="4"><title>${esc(p.week_start)}: ${p.value}${esc(this.opts.unit)}${p.carried ? " (carried forward)" : ""}</title></circle>`;
      });
    }
    svg += `</svg>`;

    const first = slice[0], last = slice[n - 1];
    this.host.innerHTML =
      `<div class="lc-plot">${svg}</div>
       <div class="lc-meta">
         <span>${esc(first.week_start)}</span>
         <span class="muted">${win.start + 1}–${win.end} of ${total} weeks</span>
         <span>${esc(last.week_start)}</span>
       </div>`;
  };

  // ── interaction ──────────────────────────────────────────────────────────

  LiftChart.prototype._bind = function () {
    const el = this.host;
    const self = this;

    el.addEventListener("pointerdown", function (e) {
      if (self._pinch) return;
      el.setPointerCapture(e.pointerId);
      self._drag = { x: e.clientX, start: self.start };
      el.classList.add("lc-dragging");
    });

    el.addEventListener("pointermove", function (e) {
      if (!self._drag || self._pinch) return;
      const win = self._window();
      const perPoint = el.clientWidth / Math.max(1, win.visible);
      // Drag right => go back in time, like a map.
      self.start = self._drag.start - (e.clientX - self._drag.x) / perPoint;
      self.draw();
    });

    const end = function (e) {
      if (self._drag) {
        el.classList.remove("lc-dragging");
        try { el.releasePointerCapture(e.pointerId); } catch (_) {}
        self._drag = null;
      }
    };
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);

    el.addEventListener("wheel", function (e) {
      e.preventDefault();
      self.zoomBy(e.deltaY > 0 ? 1.15 : 1 / 1.15);
    }, { passive: false });

    // Pinch. Two touches only; anything else falls through to the pan handler.
    el.addEventListener("touchstart", function (e) {
      if (e.touches.length === 2) {
        self._drag = null;
        self._pinch = {
          dist: self._touchDist(e.touches),
          visible: self._window().visible,
          start: self.start,
        };
      }
    }, { passive: true });

    el.addEventListener("touchmove", function (e) {
      if (!self._pinch || e.touches.length !== 2) return;
      e.preventDefault();
      const ratio = self._touchDist(e.touches) / (self._pinch.dist || 1);
      const total = self.points.length;
      const next = clamp(Math.round(self._pinch.visible / ratio), MIN_VISIBLE, total);
      // Keep the window centred where the fingers are, so pinching zooms into
      // what you're looking at rather than jumping to the start.
      const centre = self._pinch.start + self._pinch.visible / 2;
      self.visible = next;
      self.start = centre - next / 2;
      self.draw();
    }, { passive: false });

    el.addEventListener("touchend", function (e) {
      if (e.touches.length < 2) self._pinch = null;
    });

    el.addEventListener("dblclick", function () { self.reset(); });
  };

  LiftChart.prototype._touchDist = function (touches) {
    const dx = touches[0].clientX - touches[1].clientX;
    const dy = touches[0].clientY - touches[1].clientY;
    return Math.hypot(dx, dy);
  };

  LiftChart.prototype.zoomBy = function (factor) {
    const total = this.points.length;
    const win = this._window();
    const next = clamp(Math.round(win.visible * factor), MIN_VISIBLE, total);
    const centre = win.start + win.visible / 2;
    this.visible = next;
    this.start = centre - next / 2;
    this.draw();
  };

  LiftChart.prototype.reset = function () {
    this.visible = this.points.length;
    this.start = 0;
    this.draw();
  };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  global.LiftChart = LiftChart;
})(window);
