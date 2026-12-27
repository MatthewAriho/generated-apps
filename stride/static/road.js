/* Gym's drawings: a winding road with one stretch for each set, and the body
   with the muscles a workout uses. */
"use strict";

function road(done, total, { w = 350, h = 74, wide = 22, label = `${done} of ${total} done` } = {}) {
  const N = 160, pts = [], far = [0];
  for (let i = 0; i <= N; i++) {
    const t = i / N;
    pts.push([wide / 2 + 4 + t * (w - wide - 8), h / 2 - (h / 2 - wide / 2 - 3) * Math.cos(t * Math.PI * 3)]);
    if (i) far.push(far[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]));
  }
  const length = far[N], got = total ? Math.min(1, done / total) * length : 0;
  const i = Math.max(1, far.findIndex((d) => d >= got - .01)), f = Math.min(1, (got - far[i - 1]) / (far[i] - far[i - 1]));
  const [x, y] = [0, 1].map((k) => (pts[i - 1][k] + f * (pts[i][k] - pts[i - 1][k])).toFixed(1));
  const d = `M${pts.map((p) => p.map((n) => n.toFixed(1)).join(" ")).join("L")}`;
  return `<svg class="road" viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(label)}"><path class="todo" d="${d}" stroke-width="${wide}"/>
    ${got ? `<path class="done" d="${d}" stroke-width="${wide}" stroke-dasharray="${got.toFixed(1)} ${(length + 50).toFixed(0)}"/>` : ""}
    <path class="lane" d="${d}" stroke-width="${Math.max(1.5, wide * .1).toFixed(1)}" stroke-dasharray="${wide * .42} ${wide * .5}"/>
    <circle cx="${x}" cy="${y}" r="${(wide * .42).toFixed(1)}"/></svg>`;
}

function body(front, main, also) {
  const cls = (n) => (main.includes(n) ? "main" : also.includes(n) ? "also" : "");
  const el = (n, x, y, rx, ry, a = 0) => cls(n) && `<ellipse class="${cls(n)}" cx="${x}" cy="${y}" rx="${rx}" ry="${ry}" transform="rotate(${a} ${x} ${y})"/>`;
  const pa = (n, d) => cls(n) && `<path class="${cls(n)}" d="${d}"/>`;
  const half = `<path d="M74.500 38L86 40C101 42 109 47 111 60L105 92L99 116C99 128 104 138 105 152L74.500 160Z"/>
    <path class="limb" d="M107 58L115 100L121 142" stroke-width="15"/><path class="limb" d="M91 156L92 212" stroke-width="27"/><path class="limb" d="M92 214L91 274" stroke-width="18"/><ellipse cx="94" cy="283" rx="10" ry="6"/>${front
    ? el("front shoulders", 105, 56, 8.5, 10, -15) + pa("chest", "M76.500 50L93 49C100 54 101 68 95 74C88 78 80 77 76.500 73Z") + el("biceps", 111.5, 82, 5.5, 13, -11) + el("forearms", 118, 122, 5, 14, -8)
      + [82, 97, 112].map((y) => pa("abs", `M76.500 ${y}H87C88.500 ${y} 89 ${y + 1} 89 ${y + 2}V${y + 11}C89 ${y + 12.5} 88 ${y + 13} 87 ${y + 13}H76.500Z`)).join("") + pa("abs", "M76.500 127H89L82 146L76.500 150Z") + el("quads", 92, 186, 10, 27)
    : pa("upper back", "M76.500 42L93 47L90 70L76.500 84Z") + el("rear shoulders", 105, 56, 8.5, 10, -15) + el("triceps", 111.5, 82, 5.5, 13, -11) + pa("lats", "M93 70L104 74L98 106L86 116L79 92Z")
      + pa("lower back", "M76.500 98L83 118L87 132L76.500 134Z") + el("glutes", 89, 148, 12, 12) + el("hamstrings", 92, 190, 10, 24) + el("calves", 91.5, 234, 8, 17)}`;
  return `<svg class="figure" viewBox="25 0 100 292" aria-hidden="true"><circle cx="75" cy="19" r="14"/><path d="M69 28H81V42H69Z"/><g>${half}</g><g transform="translate(150 0) scale(-1 1)">${half}</g></svg>`;
}
const bodies = (m) => (m.main.length ? `<div class="bodies"><div>${body(true, m.main, m.also)}${body(false, m.main, m.also)}</div>
  <p><i class="main"></i><span><b>Mainly</b> ${esc(m.main.join(", "))}</span></p>${m.also.length ? `<p><i class="also"></i><span><b>Also</b> ${esc(m.also.join(", "))}</span></p>` : ""}</div>` : "");
