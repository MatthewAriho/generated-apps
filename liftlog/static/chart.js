/* Progression chart: bar, line or area, with pan, zoom and a scrubber.
 *
 * Drawn in REAL PIXELS, measured from the host element. The previous version
 * used a fixed 1000x300 viewBox with preserveAspectRatio="none", which stretched
 * everything non-uniformly into the actual ~380px width — squashing the axis
 * labels horizontally and thinning the strokes. Axis text can't be made to look
 * right inside a distorted coordinate system, so the coordinate system is the
 * fix.
 *
 * Windowed rather than transformed: zooming changes how many points are drawn,
 * not a CSS scale, so bar widths and label sizes stay constant and only the
 * visible slice is ever in the DOM.
 */
(function (global) {
  "use strict";

  const MIN_VISIBLE = 3;
  const PAD = { l: 44, r: 12, t: 10, b: 26 };

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function niceTicks(min, max, count) {
    if (!isFinite(min) || !isFinite(max) || max <= min) return [min];
    const span = max - min;
    const step = Math.pow(10, Math.floor(Math.log10(span / count)));
    const err = (span / count) / step;
    const mult = err >= 7.5 ? 10 : err >= 3 ? 5 : err >= 1.5 ? 2 : 1;
    const s = step * mult;
    const out = [];
    for (let v = Math.ceil(min / s) * s; v <= max + 1e-9; v += s) out.push(v);
    return out.length >= 2 ? out : [min, max];
  }

  const labelOf = p => p.label != null ? p.label : (p.week_start || "");

  function LiftChart(host, options) {
    this.host = host;
    this.opts = Object.assign(
      { type: "bar", unit: "", label: "", secondaryLabel: "", primaryLabel: "" },
      options);
    this.points = [];
    this.visible = 0;
    this.start = 0;
    this.selected = null;     // index into `points`, or null
    this._drag = null;
    this._pinch = null;
    this._build();
  }

  LiftChart.prototype._build = function () {
    this.host.classList.add("lc");
    this.host.innerHTML =
      `<div class="lc-readout" data-lc="readout"></div>
       <div class="lc-plot" data-lc="plot"></div>
       <div class="lc-controls">
         <button class="lc-btn" data-lc="out" aria-label="Zoom out">&minus;</button>
         <input class="lc-range" data-lc="range" type="range" min="0" max="0" value="0"
                aria-label="Scroll through time">
         <button class="lc-btn" data-lc="in" aria-label="Zoom in">+</button>
       </div>
       <div class="lc-meta" data-lc="meta"></div>`;
    this.el = {};
    for (const n of ["readout", "plot", "range", "meta", "in", "out"]) {
      this.el[n] = this.host.querySelector(`[data-lc="${n}"]`);
    }
    this._bind();
  };

  LiftChart.prototype.setData = function (points) {
    this.points = points || [];
    const total = this.points.length;
    // Open on the most recent stretch: that's what a lifter looks at first, and
    // starting fully zoomed out on 139 weeks makes every point unreadable.
    this.visible = total > 20 ? 20 : total;
    this.start = Math.max(0, total - this.visible);
    this.selected = total ? total - 1 : null;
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
    return { start, end: Math.min(total, start + visible), visible };
  };

  LiftChart.prototype.draw = function () {
    const total = this.points.length;
    if (!total) {
      this.el.plot.innerHTML = '<div class="empty">No data.</div>';
      this.el.meta.textContent = "";
      return;
    }

    const W = Math.max(240, this.el.plot.clientWidth || this.host.clientWidth || 320);
    const H = Math.max(160, this.el.plot.clientHeight || 200);
    const plotW = W - PAD.l - PAD.r;
    const plotH = H - PAD.t - PAD.b;

    const win = this._window();
    // Keep the readout describing something you can actually see. Panning or
    // zooming away from the selected point otherwise left the numbers above the
    // chart referring to a date nowhere on it.
    if (this.selected != null && (this.selected < win.start || this.selected >= win.end)) {
      this.selected = clamp(this.selected, win.start, win.end - 1);
    }
    const slice = this.points.slice(win.start, win.end);
    const present = slice.map(p => p.value).filter(v => v != null);
    if (!present.length) {
      this.el.plot.innerHTML = '<div class="empty">No data in view.</div>';
      return;
    }

    const secondary = slice.some(p => p.secondary != null);
    let lo = Math.min.apply(null, present), hi = Math.max.apply(null, present);
    // Not zero-based: a 20 lb move on a 400 lb lift is the whole point and
    // vanishes on a zero-based axis.
    const pad = (hi - lo) * 0.15 || Math.max(1, hi * 0.05);
    lo = Math.max(0, lo - pad); hi = hi + pad;

    const n = slice.length;
    const band = plotW / n;
    const cx = i => PAD.l + band * (i + 0.5);
    const y = v => PAD.t + plotH - ((v - lo) / (hi - lo || 1)) * plotH;

    let secMax = 0;
    if (secondary) {
      secMax = Math.max.apply(null, slice.map(p => p.secondary || 0)) || 1;
    }

    let svg = `<svg class="lc-svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"
                    role="img" aria-label="${esc(this.opts.label)}">`;

    for (const t of niceTicks(lo, hi, 4)) {
      const ty = y(t);
      svg += `<line class="lc-grid" x1="${PAD.l}" x2="${W - PAD.r}" y1="${ty.toFixed(1)}" y2="${ty.toFixed(1)}"/>`
           + `<text class="lc-ylabel" x="${PAD.l - 6}" y="${(ty + 3.5).toFixed(1)}" text-anchor="end">${Math.round(t)}</text>`;
    }

    // Secondary series (e.g. hard sets) sits behind, on its own scale, as a
    // faint bar — it answers "how much work" while the line answers "how strong".
    if (secondary) {
      slice.forEach((p, i) => {
        if (p.secondary == null) return;
        const h = (p.secondary / secMax) * plotH * 0.55;
        const bw = Math.max(2, band * 0.55);
        svg += `<rect class="lc-sec" x="${(cx(i) - bw / 2).toFixed(1)}" y="${(PAD.t + plotH - h).toFixed(1)}"
                      width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2"/>`;
      });
    }

    const type = this.opts.type;
    if (type === "bar") {
      slice.forEach((p, i) => {
        if (p.value == null) return;
        const bw = Math.max(2, band * 0.62);
        const top = y(p.value);
        svg += `<rect class="lc-bar${p.carried ? " lc-carried" : ""}" rx="2"
                      x="${(cx(i) - bw / 2).toFixed(1)}" y="${top.toFixed(1)}"
                      width="${bw.toFixed(1)}" height="${Math.max(1, PAD.t + plotH - top).toFixed(1)}"/>`;
      });
    } else {
      // A gap breaks the line rather than being bridged: drawing straight
      // through a month off would show progress that never happened.
      let d = "", open = false, first = -1, last = -1;
      slice.forEach((p, i) => {
        if (p.value == null) { open = false; return; }
        if (first < 0) first = i;
        last = i;
        d += (open ? "L" : "M") + cx(i).toFixed(1) + " " + y(p.value).toFixed(1) + " ";
        open = true;
      });
      if (type === "area" && first >= 0) {
        svg += `<path class="lc-area" d="${d}L ${cx(last).toFixed(1)} ${(PAD.t + plotH).toFixed(1)} `
             + `L ${cx(first).toFixed(1)} ${(PAD.t + plotH).toFixed(1)} Z"/>`;
      }
      svg += `<path class="lc-line" d="${d.trim()}"/>`;
      if (n <= 60) {
        slice.forEach((p, i) => {
          if (p.value == null) return;
          svg += `<circle class="lc-dot${p.carried ? " lc-carried" : ""}" cx="${cx(i).toFixed(1)}" cy="${y(p.value).toFixed(1)}" r="3"/>`;
        });
      }
    }

    // Selection marker: a crosshair on the scrubbed point.
    const sel = this.selected;
    if (sel != null && sel >= win.start && sel < win.end) {
      const i = sel - win.start, p = slice[i];
      svg += `<line class="lc-cursor" x1="${cx(i).toFixed(1)}" x2="${cx(i).toFixed(1)}" y1="${PAD.t}" y2="${PAD.t + plotH}"/>`;
      if (p.value != null) {
        svg += `<circle class="lc-pick" cx="${cx(i).toFixed(1)}" cy="${y(p.value).toFixed(1)}" r="5.5"/>`;
      }
    }

    // X labels: first, middle and last only. More than that overlaps at any
    // width a phone has.
    const xlab = (i, anchor) => {
      const t = labelOf(slice[i]);
      return `<text class="lc-xlabel" x="${clamp(cx(i), PAD.l, W - PAD.r).toFixed(1)}" y="${H - 8}" text-anchor="${anchor}">${esc(t)}</text>`;
    };
    svg += xlab(0, "start");
    if (n > 2) svg += xlab(Math.floor(n / 2), "middle");
    if (n > 1) svg += xlab(n - 1, "end");

    svg += `</svg>`;
    this.el.plot.innerHTML = svg;

    this.el.range.max = String(Math.max(0, total - win.visible));
    this.el.range.value = String(win.start);
    this.el.range.disabled = total <= win.visible;
    this.el.meta.textContent =
      `${labelOf(slice[0])} – ${labelOf(slice[n - 1])} · showing ${win.visible} of ${total}`;

    this._drawReadout();
  };

  LiftChart.prototype._drawReadout = function () {
    const p = this.selected != null ? this.points[this.selected] : null;
    if (!p) { this.el.readout.innerHTML = ""; return; }
    const u = esc(this.opts.unit);
    const bits = [];
    bits.push(`<span class="lc-r-val">${p.value == null ? "—" : p.value}<span class="lc-r-u">${u}</span></span>`);
    bits.push(`<span class="lc-r-date">${esc(labelOf(p))}</span>`);
    if (p.secondary != null) {
      bits.push(`<span class="lc-r-sec">${p.secondary} ${esc(this.opts.secondaryLabel || "sets")}</span>`);
    }
    if (p.mesocycle) bits.push(`<span class="lc-r-meso">${esc(p.mesocycle)}</span>`);
    if (p.carried) bits.push(`<span class="lc-r-carried">carried forward</span>`);
    this.el.readout.innerHTML = bits.join("");
  };

  // ── interaction ──────────────────────────────────────────────────────────

  LiftChart.prototype._indexAt = function (clientX) {
    const rect = this.el.plot.getBoundingClientRect();
    const win = this._window();
    const plotW = rect.width - PAD.l - PAD.r;
    const rel = clamp(clientX - rect.left - PAD.l, 0, plotW);
    const i = Math.floor((rel / plotW) * win.visible);
    return clamp(win.start + i, 0, this.points.length - 1);
  };

  LiftChart.prototype._bind = function () {
    const self = this;
    const plot = this.el.plot;

    // Scrub: press and drag anywhere on the plot to read off values. This is
    // the primary gesture, because "what was this point?" is asked far more
    // often than "let me pan".
    const scrub = (e) => {
      self.selected = self._indexAt(e.clientX);
      self.draw();
    };
    // Pinch is built on POINTER events, not touch events.
    //
    // The first attempt listened for touchstart/touchmove and never fired:
    // Chrome delivered pointerdown for each finger but no TouchEvent at all.
    // Pointer events are the unified modern API, they arrive reliably, and one
    // code path then covers touch, pen and mouse. `touch-action: none` on the
    // plot (see CSS) is still required, or the browser claims the gesture as
    // page zoom before any of this runs.
    const pointers = new Map();
    const spread = () => {
      const [a, b] = [...pointers.values()];
      return Math.hypot(a.x - b.x, a.y - b.y);
    };

    plot.addEventListener("pointerdown", (e) => {
      plot.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) {
        self._drag = null;
        const win = self._window();
        self._pinch = { dist: spread() || 1, visible: win.visible, start: win.start };
      } else if (pointers.size === 1) {
        self._drag = { x: e.clientX, start: self.start };
        scrub(e);
      }
    });

    plot.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (pointers.size >= 2 && self._pinch) {
        const ratio = spread() / self._pinch.dist;
        const total = self.points.length;
        const next = clamp(Math.round(self._pinch.visible / ratio), MIN_VISIBLE, total);
        // Keep the window centred where the fingers are, so a pinch zooms into
        // what you're looking at rather than jumping to the start.
        const centre = self._pinch.start + self._pinch.visible / 2;
        self.visible = next;
        self.start = centre - next / 2;
        self.draw();
        return;
      }
      if (self._drag) scrub(e);
    });

    const release = (e) => {
      pointers.delete(e.pointerId);
      try { plot.releasePointerCapture(e.pointerId); } catch (_) {}
      if (pointers.size < 2) self._pinch = null;
      if (pointers.size === 0) self._drag = null;
    };
    plot.addEventListener("pointerup", release);
    plot.addEventListener("pointercancel", release);

    plot.addEventListener("wheel", (e) => {
      e.preventDefault();
      self.zoomBy(e.deltaY > 0 ? 1.2 : 1 / 1.2);
    }, { passive: false });

    plot.addEventListener("dblclick", () => self.reset());

    // Explicit controls. Pinch is unreliable across browsers and impossible
    // with one hand; buttons and a slider always work.
    this.el.in.addEventListener("click", () => self.zoomBy(1 / 1.5));
    this.el.out.addEventListener("click", () => self.zoomBy(1.5));
    this.el.range.addEventListener("input", () => {
      self.start = Number(self.el.range.value);
      self.draw();
    });

    if (global.ResizeObserver) {
      this._ro = new ResizeObserver(() => self.draw());
      this._ro.observe(this.el.plot);
    }
  };

  LiftChart.prototype.zoomBy = function (factor) {
    const total = this.points.length;
    const win = this._window();
    const next = clamp(Math.round(win.visible * factor), MIN_VISIBLE, total);
    // Zoom around the selected point when there is one, so the thing you're
    // inspecting stays put.
    const focus = (this.selected != null && this.selected >= win.start
                   && this.selected < win.end)
      ? this.selected : win.start + win.visible / 2;
    this.visible = next;
    this.start = focus - next / 2;
    this.draw();
  };

  LiftChart.prototype.reset = function () {
    this.visible = this.points.length;
    this.start = 0;
    this.draw();
  };

  LiftChart.prototype.destroy = function () {
    if (this._ro) this._ro.disconnect();
  };

  global.LiftChart = LiftChart;
})(window);
