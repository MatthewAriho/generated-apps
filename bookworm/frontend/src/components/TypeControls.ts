/** Font, size, spacing and paper: the same rows in Settings and inside a book. */
import { $, ACT, esc, icon, seg } from "../family";
import { analytics } from "../api";
import { DEFAULT_MARGINS, DEFAULT_PREFS, FONT_CHOICES, PACER, keepTarget, knownTarget, loadPrefs, pacerSpeed, savePrefs, type ReaderMargins, type ReaderPrefs } from "../readerPrefs";

const SPACING: [string, string][] = [["1.4", "Tight"], ["1.7", "Normal"], ["2", "Loose"]];
/** Step size and limits for everything with a minus and a plus. */
const STEPS: Record<string, { by: number; min: number; max: number }> = {
  size: { by: 10, min: 60, max: 200 }, para: { by: 0.2, min: 0, max: 2 },
  top: { by: 4, min: 0, max: 80 }, bottom: { by: 4, min: 0, max: 80 },
  left: { by: 4, min: 0, max: 120 }, right: { by: 4, min: 0, max: 120 },
};

const valueOf = (p: ReaderPrefs, what: string): number =>
  what === "size" ? p.fontSize : what === "para" ? p.paragraphSpacing : p.margins[what as keyof ReaderMargins];
const shown = (what: string, v: number) => what === "size" ? `${v}%` : what === "para" ? v.toFixed(1) : `${v} px`;

const line = (name: string, control: string, fold = false) => `<div class="row${fold ? " fold" : ""}"><span class="name">${name}</span>${control}</div>`;
const stepper = (p: ReaderPrefs, name: string, what: string, less = "−", more = "+") => line(name,
  `<div class="step" role="group" aria-label="${name}"><button type="button" data-act="type-step" data-what="${what}" data-dir="-1" aria-label="Less">${less}</button>
   <output id="type-${what}">${shown(what, valueOf(p, what))}</output><button type="button" data-act="type-step" data-what="${what}" data-dir="1" aria-label="More">${more}</button></div>`);
const choice = (name: string, id: string, options: [string, string][], now: string) =>
  line(name, `<div id="${id}">${seg(name, "type-set", options, now, "", `data-what="${id}"`)}</div>`, true);

export function typeRows(p: ReaderPrefs): string {
  return `<div class="rows" id="type-controls">
    ${line("Font", `<select id="type-font" aria-label="Font">${FONT_CHOICES.map((f) =>
      `<option value="${esc(f.value)}"${f.value === p.fontFamily ? " selected" : ""}>${esc(f.label)}</option>`).join("")}</select>${icon("chev", 16)}`)}
    ${stepper(p, "Text size", "size", "A−", "A+")}
    ${choice("Line spacing", "type-lh", SPACING, String(p.lineHeight))}
    ${choice("Page", "type-theme", [["light", "White"], ["sepia", "Sepia"], ["dark", "Black"]], p.theme)}
    ${choice("Move by", "type-mode", [["scroll", "Scrolling"], ["pages", "Turning pages"]], p.readingMode)}
    <details><summary class="row"><span class="name">Margins and alignment</span>${icon("chev", 16)}</summary>
      ${choice("Alignment", "type-align", [["left", "Left"], ["justify", "Both edges"]], p.textAlign)}
      ${stepper(p, "Between paragraphs", "para")}
      ${stepper(p, "Top margin", "top")}${stepper(p, "Bottom margin", "bottom")}${stepper(p, "Left margin", "left")}${stepper(p, "Right margin", "right")}
    </details><div id="pacer-rows">${pacerRows(p)}</div></div>`;
}

// ── The pacer ───────────────────────────────────────────────────────────────
function targetLine(p: ReaderPrefs): string {
  const target = knownTarget();
  if (!target) return p.pacerWpm === null ? `<p class="muted">Your target isn’t known yet, so this starts at ${PACER.start}.</p>` : "";
  return p.pacerWpm === null ? `<p class="muted">This is your target from Stats.</p>`
    : `<button type="button" data-act="pacer-target">Use my target, ${target}</button>`;
}
function pacerRows(p: ReaderPrefs): string {
  const wpm = pacerSpeed(p);
  return `${line("Pacer", `<button type="button" class="switch" role="switch" aria-label="Pacer" aria-checked="${p.pacer}" data-act="pacer"><i></i></button>`)}
    ${p.pacer ? `<div class="pace"><div><label for="pacer-wpm">Speed</label><span><strong id="pacer-now">${wpm}</strong> words a minute</span></div>
      <input type="range" id="pacer-wpm" min="${PACER.min}" max="${PACER.max}" step="${PACER.step}" value="${wpm}" />
      <div class="muted" aria-hidden="true"><span>100</span><span>200</span><span>300</span><span>400</span></div>
      <div id="pacer-target">${targetLine(p)}</div></div>
    ${choice("Marker", "type-mark", [["line", "Underline"], ["dot", "Dot"]], p.pacerMark)}` : ""}
    <p class="muted" id="pacer-how">${p.pacer ? "Press play under a book to start. Tap the page to stop. Not for PDFs." : "Moves along under the words at your speed."}</p>`;
}
const redrawPacer = () => { const el = $("#pacer-rows"); if (el) el.innerHTML = pacerRows(loadPrefs()); };

/** Asks the server for the target, and tells an open book if it changed. */
export async function refreshTarget(): Promise<void> {
  try {
    const target = (await analytics.pace()).target?.wpm ?? null;
    if (target === knownTarget()) return;
    keepTarget(target);
    const p = loadPrefs();
    if (p.pacerWpm === null) savePrefs(p);
    if (document.activeElement?.id !== "pacer-wpm") redrawPacer();
  } catch { /* the one from last time will do */ }
}

ACT.pacer = (el) => {
  const on = el.getAttribute("aria-checked") !== "true";
  save({ pacer: on });
  redrawPacer();
  $<HTMLElement>("#pacer-rows .switch")?.focus();
  if (on) refreshTarget();
};
ACT["pacer-target"] = () => { save({ pacerWpm: null }); redrawPacer(); };
document.addEventListener("input", (e) => {
  const el = e.target as HTMLInputElement;
  if (el.id === "pacer-wpm") $("#pacer-now")!.textContent = el.value;
});

/** Saving tells whoever is showing the text: an open book, or the preview. */
function save(patch: Partial<ReaderPrefs>): void { savePrefs({ ...loadPrefs(), ...patch }); }

ACT["type-step"] = (el) => {
  const p = loadPrefs(), what = el.dataset.what!, { by, min, max } = STEPS[what];
  const v = Math.min(max, Math.max(min, Math.round((valueOf(p, what) + by * Number(el.dataset.dir)) * 10) / 10));
  save(what === "size" ? { fontSize: v } : what === "para" ? { paragraphSpacing: v } : { margins: { ...p.margins, [what]: v } });
  $(`#type-${what}`)!.textContent = shown(what, v);
};
ACT["type-set"] = (el) => {
  const v = el.dataset.v!;
  for (const b of el.parentElement!.children) b.setAttribute("aria-pressed", String(b === el));
  const patches: Record<string, Partial<ReaderPrefs>> = {
    "type-lh": { lineHeight: Number(v) }, "type-align": { textAlign: v as ReaderPrefs["textAlign"] },
    "type-theme": { theme: v as ReaderPrefs["theme"] }, "type-mark": { pacerMark: v as ReaderPrefs["pacerMark"] }, "type-mode": { readingMode: v as ReaderPrefs["readingMode"] },
  };
  save(patches[el.dataset.what!]);
};
document.addEventListener("change", (e) => {
  const el = e.target as HTMLSelectElement;
  if (el.id === "type-font") save({ fontFamily: el.value });
  if (el.id === "pacer-wpm") {
    save({ pacerWpm: Number(el.value) });
    $("#pacer-target")!.innerHTML = targetLine(loadPrefs());
  }
});

/** Back to the defaults for the text; the paper, the way of moving and the pacer stay. */
export function resetType(): void {
  const { theme, readingMode, pacer, pacerWpm, pacerMark } = loadPrefs();
  const next = { ...DEFAULT_PREFS, margins: { ...DEFAULT_MARGINS }, theme, readingMode, pacer, pacerWpm, pacerMark };
  savePrefs(next);
  $("#type-controls")!.outerHTML = typeRows(next);
}
