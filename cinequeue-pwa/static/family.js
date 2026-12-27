/* Shared by Tally and CineQueue, one identical copy in each: icons, messages,
   sheets, tabs, pushed pages, light/dark and updating. No app logic lives here.
   An app sets TABS, fills in SCREENS and ACT, then calls show("first-tab"). */
"use strict";

const ICONS = {
  gear: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
  filter: '<path d="M4 7h16M7 12h10M10 17h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>', back: '<path d="M15 5l-7 7 7 7"/>', chev: '<path d="M9 5l7 7-7 7"/>',
  more: '<path d="M6 12h.01M12 12h.01M18 12h.01" stroke-width="3"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>', check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4l9 16H3zM12 10v4M12 17h.01"/>', work: '<path d="M12 4a8 8 0 108 8"/>',
  undo: '<path d="M8 5L4 9l4 4M4 9h10a5.5 5.5 0 010 11h-3"/>',
  heart: '<path d="M12 20S4 15 4 9.3A4.3 4.3 0 0112 7a4.3 4.3 0 018 2.3C20 15 12 20 12 20z" fill="currentColor"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  screen: '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M10 8.5l5 2.5-5 2.5zM8 21h8"/>',
  cards: '<rect x="8" y="4" width="12" height="16" rx="2"/><path d="M4 7v11"/>',
  down: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  people: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.5-4 3-6 6.5-6s6 2 6.5 6M16 5a3.5 3.5 0 010 6.5M18 14.5c2 .8 3.2 2.6 3.5 5.5"/>',
  bars: '<path d="M5 20v-7M12 20V5M19 20v-10"/>',
  home: '<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>', list: '<path d="M4 6h16M4 12h16M4 18h10"/>',
  target: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3.5"/>',
  bank: '<path d="M4 10l8-5 8 5zM6 10v7M10 10v7M14 10v7M18 10v7M4 19h16"/>',
};
const icon = (name, size = 24, weight) =>
  `<svg class="i" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"${weight ? ` style="stroke-width:${weight}"` : ""}>${ICONS[name]}</svg>`;
const iconButton = (name, label, act, dot) =>
  `<button type="button" class="ib" data-act="${act}" aria-label="${label}">${icon(name)}${dot ? '<i class="dot"></i>' : ""}</button>`;

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
const $ = (sel, root = document) => root.querySelector(sel);

// ── Taps ────────────────────────────────────────────────────────────────────
// Buttons name what they do with data-act; the app fills in ACT.
const ACT = {};
document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-act]");
  if (el && ACT[el.dataset.act]) ACT[el.dataset.act](el, e);
});

// ── Messages ────────────────────────────────────────────────────────────────
// One at a time. `later` is work that waits until Undo is no longer offered.
let _snack = null;
function snack(text, { kind = "check", action, onAction, later, ms = 5000 } = {}) {
  endSnack();
  const me = _snack = { later };
  $("#snack").innerHTML = `<div class="snack"><div class="${kind === "work" ? "spin" : ""}">${icon(kind, 20, 2.2)}</div>
    <span>${esc(text)}</span>${action ? `<button>${esc(action)}</button>` : ""}</div>`;
  const button = $("#snack button");
  if (button) button.onclick = () => { me.later = null; endSnack(); onAction?.(); };
  if (kind !== "work") me.timer = setTimeout(endSnack, ms);
  return () => { if (_snack === me) endSnack(); };
}
function endSnack() {
  const s = _snack;
  if (!s) return;
  _snack = null;
  clearTimeout(s.timer);
  $("#snack").innerHTML = "";
  s.later?.();
}
// Leaving the app counts as not pressing Undo.
addEventListener("pagehide", endSnack);
const problem = (e, retry) =>
  snack(e.message || String(e), { kind: "warn", ms: 7000, action: retry && "Try again", onAction: retry });

// ── Sheets and pushed pages ─────────────────────────────────────────────────
// Each adds a history entry, so the phone's back gesture closes the top one.
const _layers = [];
function pushLayer(onClose) {
  _layers.push({ onClose });
  history.pushState({ layer: _layers.length }, "");
}
function closeLayer() {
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

function openSheet(title, html, { onClose } = {}) {
  const dialog = $("#sheet");
  dialog.setAttribute("aria-label", title);
  dialog.innerHTML = `<div><div class="sheet-top"><h2>${esc(title)}</h2>${iconButton("x", "Close", "close")}</div>${html}</div>`;
  if (dialog.open) return dialog;
  dialog.showModal();
  dialog.scrollTop = 0;
  pushLayer(() => { dialog.close(); onClose?.(); });
  return dialog;
}
ACT.close = () => closeLayer();
document.addEventListener("DOMContentLoaded", () => {
  const dialog = $("#sheet");
  dialog.addEventListener("cancel", (e) => { e.preventDefault(); closeLayer(); });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) closeLayer(); });
});

// ── Small builders ──────────────────────────────────────────────────────────
const seg = (label, act, options, chosen) =>
  `<div class="seg" role="group" aria-label="${esc(label)}">${options.map(([v, t]) =>
    `<button type="button" data-act="${act}" data-v="${esc(v)}" aria-pressed="${v === chosen}">${esc(t)}</button>`).join("")}</div>`;
const group = (title, rows, after = "") =>
  `<section class="group">${title ? `<h2>${esc(title)}</h2>` : ""}<div class="rows">${rows.join("")}</div>${after}</section>`;
const empty = (title, text = "", button = "") =>
  `<div class="empty"><h2>${esc(title)}</h2>${text ? `<p>${esc(text)}</p>` : ""}${button}</div>`;
const button = (text, act, cls = "main", data = "") =>
  `<button type="button" class="btn ${cls}" data-act="${act}" ${data}>${esc(text)}</button>`;

// ── Light and dark ──────────────────────────────────────────────────────────
// Every app here shares one address, and so one localStorage: the key names the app.
const APP = location.pathname.split("/")[1];
const themeChoice = () => localStorage.getItem(`${APP}-theme`) || "auto";
const _dark = matchMedia("(prefers-color-scheme: dark)");
function applyTheme() {
  const c = themeChoice();
  document.documentElement.dataset.theme = c === "auto" ? (_dark.matches ? "dark" : "light") : c;
  paintStatusBar();
}
function setTheme(c) { localStorage.setItem(`${APP}-theme`, c); applyTheme(); }
_dark.addEventListener("change", applyTheme);
// The phone's status bar continues whatever colour the page has at the top.
function paintStatusBar() {
  const top = $(".top.band") ? "--band" : "--bg";
  $('meta[name="theme-color"]').content = getComputedStyle(document.documentElement).getPropertyValue(top).trim();
}

const themeRow = () => `<div class="row"><span class="name">Theme</span>${
  seg("Theme", "theme", [["auto", "Auto"], ["light", "Light"], ["dark", "Dark"]], themeChoice())}</div>`;
ACT.theme = (el) => {
  setTheme(el.dataset.v);
  for (const b of el.parentElement.children) b.setAttribute("aria-pressed", b === el);
};

// ── Installing and updating ─────────────────────────────────────────────────
let _install = null;
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); _install = e; });
ACT.install = async (el) => { _install.prompt(); await _install.userChoice; _install = null; el.remove(); };

// Clearing the cache AND removing the worker is the only reliable way out of a
// stale copy from inside the app. Only this app's own: its neighbours at the
// same address keep theirs.
ACT.update = async () => {
  snack("Updating", { kind: "work" });
  try {
    navigator.serviceWorker?.controller?.postMessage("clear-cache");
    await Promise.all((await caches.keys()).filter((k) => k.startsWith(`${APP}-`)).map((k) => caches.delete(k)));
    const regs = await navigator.serviceWorker.getRegistrations();
    await Promise.all(regs.filter((r) => new URL(r.scope).pathname.startsWith(`/${APP}`)).map((r) => r.unregister()));
    // A plain reload can still be answered from the HTTP cache.
    const url = new URL(location.href);
    url.searchParams.set("fresh", Date.now());
    location.replace(url);
  } catch { problem(new Error("Couldn’t update the app."), ACT.update); }
};

const appRows = () => [
  _install ? '<button class="row do" data-act="install">Add to home screen</button>' : "",
  '<button class="row do" data-act="update">Update the app</button>'].filter(Boolean);

// ── Talking to the app's server ─────────────────────────────────────────────
const API = `/${APP}/api`;
async function api(path, method = "GET", body) {
  let r;
  try {
    r = await fetch(`${API}/${path}`, {
      method, keepalive: method !== "GET",      // still sent if the app is being closed
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body && JSON.stringify(body),
    });
  } catch { throw new Error(`Couldn’t reach ${document.title}.`); }
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Something went wrong.");
  return data;
}

const facts = (...xs) => xs.filter(Boolean).join(", ");
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
function ago(iso) {
  const min = Math.round((Date.now() - new Date(iso)) / 60000);
  if (!iso || isNaN(min)) return "";
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  if (min < 60 * 24) return `${Math.round(min / 60)} h ago`;
  const days = Math.round(min / 1440);
  return days === 1 ? "yesterday" : days < 30 ? `${days} days ago`
    : new Date(iso).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });
}

// ── Moving around ───────────────────────────────────────────────────────────
let tab = "";               // the tab underneath
let page = null;            // a pushed page on top of it, such as settings
const shown = () => page || tab;
const SCREENS = {};         // name -> { draw(), load(), snack: where messages go }

function header(title, buttons = "", { pushed = false } = {}) {
  return pushed
    ? `<header class="top pushed">${iconButton("back", "Back", "close")}<h1>${esc(title)}</h1>${buttons}</header>`
    : `<header class="top band"><h1>${esc(title)}</h1>${buttons}${iconButton("gear", "Settings", "settings")}</header>`;
}

function setView(html) {
  $("#view").innerHTML = html;
  $("#nav").hidden = !!page;
  $("#snack").className = page ? "low" : SCREENS[tab].snack || "";
  paintStatusBar();
}
// Redraw the scrolling part only, so the header and scroll position stay put.
function setBody(name, html) {
  if (shown() === name && $("#body")) $("#body").innerHTML = html;
}

function show(name) {
  tab = name;
  $("#nav").innerHTML = TABS.map(([id, label, i]) =>
    `<button data-act="tab" data-v="${id}"${id === tab ? ' aria-current="page"' : ""}>${icon(i, 23)}${label}</button>`).join("");
  SCREENS[name].draw();
  SCREENS[name].load();
}
ACT.tab = (el) => {
  if (el.dataset.v === tab) return $("#body")?.scrollTo({ top: 0, behavior: "smooth" });
  show(el.dataset.v);
};
function pushPage(name) {
  const under = page;
  page = name;
  pushLayer(() => { page = under; const s = SCREENS[shown()]; s.draw(); s.load(); });
  SCREENS[name].draw();
  SCREENS[name].load();
}
ACT.settings = () => pushPage("settings");

// ── Failing ─────────────────────────────────────────────────────────────────
const failed = (e, act) => empty("That didn’t load", e.message, button("Try again", act));
