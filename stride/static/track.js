/* Draws a session as one lap of a running track. Every part keeps its share of
   the lap, thick where it's hard. `at` is how many seconds have been done. */
"use strict";

function lap(parts, { w = 350, h = 116, thick = 18, at = 0, label = "The session as one lap" } = {}) {
  const r = (h - thick) / 2, left = thick / 2 + r, right = Math.max(left, w - thick / 2 - r), low = h - thick / 2, high = thick / 2;
  const round = 2 * (right - left) + 2 * Math.PI * r;
  const d = `M${(left + right) / 2} ${low}H${right}A${r} ${r} 0 0 0 ${right} ${high}H${left}A${r} ${r} 0 0 0 ${left} ${low}H${(left + right) / 2}`;
  const gap = Math.min(3, round * 0.2 / parts.length);
  const scale = (round - gap * parts.length) / parts.reduce((n, p) => n + p[0], 0);
  const piece = (from, length, cls, width) =>
    `<path class="${cls}" d="${d}" stroke-width="${width}" stroke-dasharray="${length.toFixed(2)} ${(round + 50).toFixed(0)}" stroke-dashoffset="${(-from).toFixed(2)}"/>`;
  let from = 0, start = 0, out = "";
  for (const [seconds, hard] of parts) {
    const length = seconds * scale, width = hard ? thick : thick * 0.45;
    const done = Math.min(1, Math.max(0, (at - start) / seconds));
    out += piece(from, length, done === 1 ? "done" : "todo", width);
    if (done > 0 && done < 1) out += piece(from, length * done, "now", width);
    from += length + gap;
    start += seconds;
  }
  return `<svg class="lap" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(label)}">${out}</svg>`;
}
