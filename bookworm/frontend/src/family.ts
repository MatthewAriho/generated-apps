/** The shared app shell, as in static/family.js in Tally and CineQueue: icons,
 *  messages, sheets, headers and tabs. styles/family.css is the identical file.
 *  Bookworm is bundled and moves between screens by address, so this side is its own. */

const ICONS: Record<string, string> = {
  gear: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', back: '<path d="M15 5l-7 7 7 7"/>', chev: '<path d="M9 5l7 7-7 7"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>', check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4l9 16H3zM12 10v4M12 17h.01"/>', work: '<path d="M12 4a8 8 0 108 8"/>',
  down: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  people: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.5-4 3-6 6.5-6s6 2 6.5 6M16 5a3.5 3.5 0 010 6.5M18 14.5c2 .8 3.2 2.6 3.5 5.5"/>',
  bars: '<path d="M5 20v-7M12 20V5M19 20v-10"/>', list: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  books: '<path d="M5 4h4v16H5zM9 4h4v16H9zM14.5 5l4-1 3 15.5-4 1z"/>',
  compass: '<circle cx="12" cy="12" r="8.5"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>',
  play: '<path d="M8 5l11 7-11 7z" fill="currentColor"/>', pause: '<path d="M8.5 5.5v13M15.5 5.5v13" stroke-width="3.4"/>',
  mark: '<path d="M7 4h10v16l-5-4-5 4z"/>',
  type: '<path d="M3 18L8 6l5 12M5 14h6M14 18l3.5-8 3.5 8M15.3 15.5h4.4"/>',
  star: '<path d="M12 4l2.5 5.2 5.7.8-4.1 4 1 5.7L12 17l-5.1 2.7 1-5.7-4.1-4 5.7-.8z" fill="currentColor"/>',
};
export const icon = (name: string, size = 24, weight?: number) =>
  `<svg class="i" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"${weight ? ` style="stroke-width:${weight}"` : ""}>${ICONS[name]}</svg>`;
export const iconButton = (name: string, label: string, act: string) =>
  `<button type="button" class="ib" data-act="${act}" aria-label="${label}">${icon(name)}</button>`;

const ESC: Record<string, string> = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s: unknown) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
export const $ = <T extends HTMLElement = HTMLElement>(sel: string, root: ParentNode = document) => root.querySelector<T>(sel);

// ── Taps: buttons name what they do with data-act ───────────────────────────
type Act = (el: HTMLElement, e: Event) => unknown;
export const ACT: Record<string, Act> = {};
document.addEventListener("click", (e) => {
  const el = (e.target as Element).closest?.<HTMLElement>("[data-act]");
  if (el) ACT[el.dataset.act!]?.(el, e);
});

// ── Messages: one at a time. `later` waits until Undo is no longer offered ──
interface Snack { kind?: "check" | "warn" | "work"; action?: string; onAction?: () => unknown; later?: () => unknown; ms?: number }
let _snack: { later?: () => unknown; timer?: number } | null = null;
export function snack(text: string, { kind = "check", action, onAction, later, ms = 5000 }: Snack = {}): () => void {
  endSnack();
  const me: NonNullable<typeof _snack> = (_snack = { later });
  $("#snack")!.innerHTML = `<div class="snack"><div class="${kind === "work" ? "spin" : ""}">${icon(kind, 20, 2.2)}</div>
    <span>${esc(text)}</span>${action ? `<button type="button">${esc(action)}</button>` : ""}</div>`;
  const b = $("#snack button");
  if (b) b.onclick = () => { me.later = undefined; endSnack(); onAction?.(); };
  if (kind !== "work") me.timer = window.setTimeout(endSnack, ms);
  return () => { if (_snack === me) endSnack(); };
}
export function endSnack(): void {
  const s = _snack;
  if (!s) return;
  _snack = null;
  clearTimeout(s.timer);
  $("#snack")!.innerHTML = "";
  s.later?.();
}
addEventListener("pagehide", endSnack);
export const problem = (e: unknown, retry?: () => unknown) =>
  void snack(e instanceof Error ? e.message : String(e),
    { kind: "warn", ms: 7000, action: retry && "Try again", onAction: retry });

// ── Sheets: each adds a history entry, so the back gesture closes it ────────
const _layers: { onClose: () => void; closed?: () => void }[] = [];
export function closeLayer(): Promise<void> {
  if (!_layers.length) return Promise.resolve();
  return new Promise((done) => {
    _layers[_layers.length - 1].closed = done;
    history.back();
  });
}
addEventListener("popstate", () => {
  const top = _layers.pop();
  top?.onClose();
  top?.closed?.();
});
export function openSheet(title: string, html: string): HTMLDialogElement {
  const dialog = $<HTMLDialogElement>("#sheet")!;
  dialog.setAttribute("aria-label", title);
  dialog.innerHTML = `<div><div class="sheet-top"><h2>${esc(title)}</h2>${iconButton("x", "Close", "close")}</div>${html}</div>`;
  dialog.scrollTop = 0;
  if (dialog.open) return dialog;
  dialog.showModal();
  dialog.scrollTop = 0;
  _layers.push({ onClose: () => dialog.close() });
  history.pushState({ layer: _layers.length }, "");
  return dialog;
}
ACT.close = () => closeLayer();
{
  const dialog = $<HTMLDialogElement>("#sheet")!;
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); closeLayer(); });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) closeLayer(); });
}
let _confirmed: (() => unknown) | null = null;
export function confirmSheet(title: string, text: string, yes: string, then: () => unknown): void {
  _confirmed = then;
  openSheet(title, `<p class="note">${esc(text)}</p><div class="btns">${button("Cancel", "close", "")}${button(yes, "confirmed")}</div>`);
}
ACT.confirmed = async () => { await closeLayer(); _confirmed?.(); _confirmed = null; };

// ── Small builders ──────────────────────────────────────────────────────────
export const seg = (label: string, act: string, options: [string, string][], chosen: string | null, cls = "", data = "") =>
  `<div class="seg ${cls}" role="group" aria-label="${esc(label)}">${options.map(([v, t]) =>
    `<button type="button" data-act="${act}" data-v="${esc(v)}" ${data} aria-pressed="${v === chosen}">${esc(t)}</button>`).join("")}</div>`;
export const press = (el: HTMLElement) => {
  for (const b of el.parentElement!.children) b.setAttribute("aria-pressed", String(b === el));
};
export const group = (title: string, rows: string[], after = "") =>
  `<section class="group">${title ? `<h2>${esc(title)}</h2>` : ""}<div class="rows">${rows.join("")}</div>${after}</section>`;
export const row = (name: string, value: string, act: string) =>
  `<button type="button" class="row" data-act="${act}"><span class="name">${esc(name)}</span><span class="val">${esc(value)}</span>${icon("chev", 16)}</button>`;
export const doRow = (name: string, act: string) => `<button type="button" class="row do" data-act="${act}">${esc(name)}</button>`;
export const fact = (name: string, value: string | number) =>
  `<div class="row"><span class="name">${esc(name)}</span><span class="val">${esc(value)}</span></div>`;
export const empty = (title: string, text = "", btn = "") =>
  `<div class="empty"><h2>${esc(title)}</h2>${text ? `<p>${esc(text)}</p>` : ""}${btn}</div>`;
export const button = (text: string, act: string, cls = "main", data = "") =>
  `<button type="button" class="btn ${cls}" data-act="${act}" ${data}>${esc(text)}</button>`;
export const loading = () => `<div class="loading" role="status" aria-label="Loading"><div class="spin">${icon("work", 28)}</div></div>`;
export const failed = (e: unknown, act: string) =>
  empty("That didn’t load", e instanceof Error ? e.message : "Something went wrong.", button("Try again", act));

/** How far through a book, as a worm on its way to an apple. */
export function worm(pct: number): string {
  const w = 350, apple = w - 14, x = Math.max(30, Math.round((w - 34) * Math.min(100, pct) / 100));
  const n = Math.max(1, Math.round((x - 10) / 22)), step = (x - 10) / n;
  let d = "M10 24";
  for (let i = 0; i < n; i++) d += i % 2 ? ` l${step.toFixed(1)} 0` : ` q${(step / 2).toFixed(1)} -13 ${step.toFixed(1)} 0`;
  return `<svg class="worm" role="img" aria-label="${Math.round(pct)}% read" viewBox="0 0 ${w} 34" fill="none" stroke-linecap="round" stroke-linejoin="round">
    <path class="track" d="M8 30H${w - 6}" stroke-width="2"/><circle class="apple" cx="${apple}" cy="21" r="8"/><path class="track" d="M${apple} 13q0-5 4-7" stroke-width="2"/>
    <path d="${d}" stroke="currentColor" stroke-width="9"/><circle cx="${x}" cy="21" r="8" fill="currentColor"/><circle class="eye" cx="${x + 3}" cy="19" r="1.8"/></svg>`;
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const facts = (...xs: (string | null | undefined | false)[]) => xs.filter(Boolean).join(", ");
/** The server's times are UTC without saying so; read bare, they'd be taken as local. */
export const when = (iso: string) => new Date(/Z|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
export function ago(iso: string): string {
  const min = Math.round((Date.now() - when(iso).getTime()) / 60000);
  if (isNaN(min)) return "";
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  if (min < 60 * 24) return `${Math.round(min / 60)} h ago`;
  const days = Math.round(min / 1440);
  return days === 1 ? "yesterday" : days < 30 ? `${days} days ago`
    : when(iso).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });
}

// ── The page ────────────────────────────────────────────────────────────────
export function header(title: string, buttons = "", { pushed = false } = {}): string {
  return pushed
    ? `<header class="top pushed">${iconButton("back", "Back", "leave")}<h1>${esc(title)}</h1>${buttons}</header>`
    : `<header class="top band"><h1>${esc(title)}</h1>${buttons}${iconButton("gear", "Settings", "settings")}</header>`;
}
export function setView(html: string): void {
  $("#view")!.innerHTML = html;
  paintStatusBar();
}
/** The phone's status bar continues whatever colour the page has at the top. */
export function paintStatusBar(): void {
  const top = $("#view .band") ? "--band" : "--bg";
  $<HTMLMetaElement>('meta[name="theme-color"]')!.content =
    getComputedStyle($("#reader-page") ?? document.documentElement).getPropertyValue(top).trim();
}
