import ePub from "epubjs";
import type { Book } from "../api";
import { books as booksApi, progress as progressApi } from "../api";
import { icon, iconButton, paintStatusBar, problem, snack, worm } from "../family";
import { startClock, takeStretch, touchClock } from "../readingClock";
import { applyReaderChrome, readerFoot } from "./readerChrome";
import { typeRows } from "./TypeControls";
import literata from "../styles/fonts/literata-latin-wght-normal.woff2?url";
import {
  DEFAULT_MARGINS, DEFAULT_PREFS, loadPrefs, PAPER, typographyCss,
  type ReaderPrefs,
} from "../readerPrefs";


interface Annotation {
  cfi: string;
  color: string;
  text: string;
  note: string;
  /** Optional attached picture, stored as a downscaled JPEG data URL. */
  image?: string;
}

// Annotations live in localStorage (~5MB per origin), so a raw phone photo
// (3-8MB, and ~33% bigger again once base64-encoded) would blow the quota and
// take every other highlight with it. Downscale hard before storing.
const ANN_IMAGE_MAX_PX = 1024;
const ANN_IMAGE_QUALITY = 0.7;

interface EpubReaderState {
  book: any;
  rendition: any;
  currentCfi: string;
  lastLocationEvent: any;
  toc: { label: string; chapter: number }[];
  saveTimer: ReturnType<typeof setInterval> | null;
  uiTimer: ReturnType<typeof setTimeout> | null;
  prefs: ReaderPrefs;
  annotations: Annotation[];
  pendingCfi: string | null;
  pendingColor: string | null;
  pendingText: string;
  pendingImage: string | null;
  bookId: number;
  totalPages: number;
  locationsReady: boolean;
  // Per-spine-item location counts, so chapter-based progress estimates are
  // weighted by actual chapter length instead of treating every spine item
  // (cover, copyright, 60-page chapter) as equal.
  spineWeights: { counts: number[]; cum: number[]; total: number } | null;
  uiVisible: boolean;
  // Custom paginated mode state
  pageMode: {
    active: boolean;
    container: HTMLElement | null;
    currentPage: number;
    totalPageCount: number;
    chapterIndex: number;
    chapterHtml: string;
    columnWidth: number;
  };
}

const UI_HIDE_DELAY = 3000;

const ANN_COLORS: Record<string, string> = {
  yellow: "rgba(255,210,0,0.45)",
  green:  "rgba(80,200,120,0.4)",
  blue:   "rgba(100,180,240,0.4)",
  pink:   "rgba(255,100,150,0.4)",
};

const state: EpubReaderState = {
  book: null, rendition: null, currentCfi: "", lastLocationEvent: null,
  toc: [], saveTimer: null, uiTimer: null,
  prefs: { ...DEFAULT_PREFS, margins: { ...DEFAULT_MARGINS } },
  annotations: [], pendingCfi: null, pendingColor: null, pendingText: "", pendingImage: null,
  bookId: 0, totalPages: 0, locationsReady: false, spineWeights: null, uiVisible: true,
  pageMode: { active: false, container: null, currentPage: 0, totalPageCount: 0, chapterIndex: 0, chapterHtml: "", columnWidth: 0 },
};

// ─── HTML ────────────────────────────────────────────────────────────────────

export function renderEpubReader(): string {
  const sheetTop = (title: string, closeId = "") =>
    `<div class="sheet-top"><h2>${title}</h2>${iconButton("x", "Close", "").replace("data-act=\"\"", `${closeId ? `id="${closeId}"` : "data-close"}`)}</div>`;
  return `
    <div class="reader-epub-shell" id="epub-viewer"></div>
    ${readerFoot("epub")}
    <div class="reader-overlay" id="reader-overlay"></div>

    <section class="rsheet" id="toc-panel" aria-label="Contents">${sheetTop("Contents")}<div class="rows" id="toc-list"></div></section>
    <section class="rsheet" id="ann-list-panel" aria-label="Highlights">${sheetTop("Highlights")}<div id="ann-list"></div></section>
    <section class="rsheet" id="settings-sheet" aria-label="Text settings">${sheetTop("Text")}<div id="type-slot"></div></section>

    <section class="rsheet" id="go-sheet" aria-label="Go to">${sheetTop("Go to")}
      <form id="go-pct"><label class="field">How far through, in percent<input id="epub-pct-input" inputmode="numeric" autocomplete="off" /></label><button class="btn main">Go</button></form>
      <form id="go-page"><label class="field"><span id="epub-page-label">Page</span><input id="epub-page-input" inputmode="numeric" autocomplete="off" /></label><button class="btn main">Go</button></form>
    </section>

    <div class="annotation-picker" id="annotation-picker" role="group" aria-label="Highlight colour">
      ${["yellow", "green", "blue", "pink"].map((c) => `<button type="button" class="ann-color-btn ${c}" data-color="${c}" aria-label="${c}"></button>`).join("")}
      <button type="button" class="ib" id="ann-remove" aria-label="Cancel">${icon("x")}</button>
    </div>

    <section class="rsheet" id="ann-comment-sheet" aria-label="Note">${sheetTop("Note")}
      <p class="hl"><q id="ann-comment-selected"></q></p>
      <label class="field">Your note<textarea id="ann-comment-input" placeholder="Optional" rows="3"></textarea></label>
      <div class="ann-image-row">
        <button type="button" class="small quiet" id="ann-image-btn">Add a picture</button>
        <input type="file" id="ann-image-input" accept="image/*" hidden />
        <div class="ann-image-preview" id="ann-image-preview" hidden>
          <img id="ann-image-thumb" alt="Your picture" />
          <button type="button" class="small quiet" id="ann-image-remove">Remove</button>
        </div>
      </div>
      <div class="btns"><button type="button" class="btn" id="ann-comment-skip">Skip</button><button type="button" class="btn main" id="ann-comment-save">Save note</button></div>
      <button type="button" class="row do" id="ann-comment-remove">Remove highlight</button>
    </section>`;
}

// ─── epub.js theme ───────────────────────────────────────────────────────────
// Registered on the rendition BEFORE display() so epub.js measures each
// section WITH the theme applied. (Previously we injected a <style> into each
// iframe on the "rendered" event — that reflowed content AFTER epub.js had
// measured it, corrupting the manager's height/position map and causing the
// blank-pages-then-jump behaviour.)

function themeRules() {
  const { theme, margins } = state.prefs;
  const t = PAPER[theme];
  return {
    "html, body": {
      "background": `${t.bg} !important`,
      "margin": "0 !important",
    },
    "body": {
      "color": `${t.fg} !important`,
      "line-height": `${state.prefs.lineHeight} !important`,
      "padding-top": `${margins.top}px !important`,
      "padding-bottom": `${margins.bottom}px !important`,
      "padding-left": `${margins.left}px !important`,
      "padding-right": `${margins.right}px !important`,
      "box-sizing": "border-box !important",
    },
    "*": { "max-width": "100%", "box-sizing": "border-box" },
    "h1,h2,h3,h4,h5,h6": { "color": `${t.fg} !important` },
    // Books ship their own CSS (e.g. `p { color: #222 }`, `.txt { color: #333 }`).
    // A direct declaration on a child ALWAYS beats the colour *inherited* from
    // `body`, so styling only `body`/headings left book text in its original
    // colour — on a dark theme that renders near-invisible ("new background,
    // old text"). This !important rule overrides per-element book colours for
    // every section epub.js renders, including ones rendered AFTER a live
    // theme switch. Colour only => no reflow, so measurement stays intact.
    "body *:not(a):not(.bw-highlight)": { "color": `${t.fg} !important` },
    // Typography from the shared prefs. font-family is only forced when the
    // reader picked one — "" leaves the publisher's own fonts alone.
    "p, div, li, span, body": {
      ...(state.prefs.fontFamily ? { "font-family": `${state.prefs.fontFamily} !important` } : {}),
      "text-align": `${state.prefs.textAlign} !important`,
      ...(state.prefs.textAlign === "justify"
        ? { "hyphens": "auto", "-webkit-hyphens": "auto" } : {}),
    },
    "p": { "margin-bottom": `${state.prefs.paragraphSpacing}em !important` },
    "a": { "color": "#6366f1 !important" },
    ".bw-highlight": { "cursor": "pointer" },
  };
}

// Force the current theme's COLOURS into every rendered section, including
// sections epub.js has pre-rendered off-screen. themes.select() only reliably
// restyles the visible content, so on a live theme switch the adjacent (next)
// page kept its old baked-in text colour while the container background flipped
// — the "half-rendered in two themes" bug. This pushes a managed <style> into
// each section's iframe document. Colours only (no fonts/margins) => no reflow,
// so it does NOT corrupt epub.js's measurement the way injecting on the
// "rendered" event did.
function pushThemeColoursToContents() {
  if (!state.rendition) return;
  const t = PAPER[state.prefs.theme];
  const css =
    `html, body { background: ${t.bg} !important; }\n` +
    `body, body *:not(a):not(.bw-highlight) { color: ${t.fg} !important; }\n` +
    `h1,h2,h3,h4,h5,h6 { color: ${t.fg} !important; }\n` +
    `a { color: #6366f1 !important; }`;
  let contents: any[] = [];
  try { contents = state.rendition.getContents?.() ?? []; } catch { contents = []; }
  contents.forEach((c: any) => {
    try {
      const doc: Document | undefined = c?.document;
      if (!doc || !doc.head) return;
      let el = doc.getElementById("bw-live-theme") as HTMLStyleElement | null;
      if (!el) {
        el = doc.createElement("style");
        el.id = "bw-live-theme";
        doc.head.appendChild(el);
      }
      el.textContent = css;
    } catch {}
  });
}

// Suppress Chrome's native text-selection popup ("Copy | Web search | Share")
// WITHOUT disabling selection — the app still needs the Range to create a
// highlight, so its own colour picker keeps working. The Android/Chrome
// selection menu is invoked through the contextmenu path, so cancelling it
// there kills the "Web search" popup while leaving selection intact. Idempotent
// per document (guarded by __bwNoSelMenu) so re-render doesn't stack listeners.
function suppressNativeSelectionMenu(doc: Document | null | undefined) {
  if (!doc || (doc as any).__bwNoSelMenu) return;
  (doc as any).__bwNoSelMenu = true;
  doc.addEventListener("contextmenu", (e) => e.preventDefault());
  try {
    const s = doc.createElement("style");
    s.textContent =
      "* { -webkit-touch-callout: none !important; }\n" +
      "img { -webkit-user-select: none !important; user-select: none !important; }";
    (doc.head || doc.documentElement).appendChild(s);
  } catch {}
}

function applyRenditionTheme() {
  if (!state.rendition) return;
  const t = PAPER[state.prefs.theme];
  const container = document.getElementById("epub-viewer");
  if (container) container.style.background = t.bg;
  try {
    // Re-registering under the same name replaces the rules; select() pushes
    // the update into already-rendered contents. fontSize() goes through the
    // themes pipeline too, so epub.js re-measures instead of drifting.
    state.rendition.themes.register("bw", themeRules());
    state.rendition.themes.select("bw");
    state.rendition.themes.fontSize(`${state.prefs.fontSize}%`);
  } catch {}
  // Belt-and-suspenders: repaint colours on ALL rendered sections so a
  // pre-rendered next page can't stay in the previous theme.
  pushThemeColoursToContents();
}

// ─── Custom paginated styles (Option B) ─────────────────────────────────────

function applyCustomPageStyles(el: HTMLElement) {
  const { theme, fontSize, margins } = state.prefs;
  const t = PAPER[theme];
  el.style.background = t.bg;
  el.style.color = t.fg;
  el.style.fontSize = `${fontSize}%`;
  el.style.lineHeight = String(state.prefs.lineHeight);
  el.style.textAlign = state.prefs.textAlign;
  if (state.prefs.fontFamily) el.style.fontFamily = state.prefs.fontFamily;
  else el.style.removeProperty("font-family");
  el.style.paddingTop = `${margins.top}px`;
  el.style.paddingBottom = `${margins.bottom}px`;
  el.style.paddingLeft = `${margins.left}px`;
  el.style.paddingRight = `${margins.right}px`;
  // Repaint the viewer container too. applyRenditionTheme() — the only other
  // place that sets it — early-returns when there is no rendition, and pages
  // mode never creates one. So on a live theme switch the container kept the
  // colour it was given at load: text went dark while the surrounding area
  // stayed sepia ("half rendered in both themes").
  const container = document.getElementById("epub-viewer");
  if (container) container.style.background = t.bg;
  applyPagesThemeOverride();
}

// Pages mode renders chapter HTML into the main document and then injects the
// book's own (scoped) CSS via injectEpubStyles(). Setting `color` on the
// container alone is not enough: a book rule like `p { color: #333 }` is a
// direct declaration on the child and beats the container's INHERITED colour,
// so text kept the book's original colour on a themed background. This managed
// !important stylesheet overrides per-element book colours in pages mode — the
// same defect the epub.js path has, fixed there via themeRules().
function applyPagesThemeOverride() {
  const t = PAPER[state.prefs.theme];
  let el = document.getElementById("bw-pages-theme") as HTMLStyleElement | null;
  if (!el) {
    el = document.createElement("style");
    el.id = "bw-pages-theme";
    document.head.appendChild(el);
  }
  el.textContent =
    `.pages-inner, .pages-inner *:not(a):not(.bw-highlight) { color: ${t.fg} !important; }\n` +
    `.pages-inner a { color: #6366f1 !important; }\n` +
    // Figures must fit the column box, or an oversized image blows out the
    // column width and leaves blank pages after it.
    `.pages-inner img, .pages-inner svg { max-width: 100% !important; height: auto !important; }\n` +
    `.pages-inner p, .pages-inner div, .pages-inner li { ${typographyCss(state.prefs)} }\n` +
    `.pages-inner p { margin-bottom: ${state.prefs.paragraphSpacing}em !important; }`;
}

// Text settings, here or on the Settings page, only ever save the preferences;
// this is what puts them on the open book. It must not save them itself: that
// announces a change, which lands back here, round and round until the stack ran
// out, every time a book was opened.
const onPrefsChanged = (e: Event) => {
  const next = (e as CustomEvent).detail as ReaderPrefs | undefined;
  if (!next || (!state.rendition && !state.pageMode.active)) return;
  const newMode = next.readingMode !== state.prefs.readingMode;
  // Take the place down before switching: the two ways of moving note it differently.
  if (newMode) saveProgress(state.bookId).then(() => window.location.reload());
  state.prefs = { ...state.prefs, ...next };
  if (!newMode) applyPrefs();
};
window.addEventListener("reader-prefs:changed", onPrefsChanged);

function applyReaderChromeTheme() {
  applyReaderChrome(state.prefs.theme);
  paintStatusBar();
}

function applyPrefs() {
  // Runs before the mode guard: the bars must retheme even if neither renderer
  // is live yet (e.g. theme changed while the book is still loading).
  applyReaderChromeTheme();
  if (!state.rendition && !state.pageMode.active) return;
  if (state.rendition) applyRenditionTheme();
  if (state.pageMode.active && state.pageMode.container) {
    const inner = state.pageMode.container.querySelector(".pages-inner") as HTMLElement;
    if (inner) {
      applyCustomPageStyles(inner);
      recalcCustomPages();
    }
  }
}

// ─── Progress ────────────────────────────────────────────────────────────────

// Chapter index + fraction-within-chapter → global 0..1 progress.
// Weighted by per-chapter location counts when available, else equal spine
// weighting (the old behaviour, which made progress "jump to 1/3" on books
// with few, unevenly sized spine items).
function chapterProgress(chapterIndex: number, chapterFraction: number): number {
  const numSections = Math.max(1, (state.book?.spine?.spineItems ?? []).length);
  const w = state.spineWeights;
  if (w && w.counts[chapterIndex] != null) {
    return (w.cum[chapterIndex] + chapterFraction * w.counts[chapterIndex]) / w.total;
  }
  return (chapterIndex + chapterFraction) / numSections;
}

function calcProgress(_cfi: string, locationEvent: any): { pct: number; exact: number; page: number | null } {
  let progress: number;

  if (state.pageMode.active) {
    // Custom paginated mode — our own page tracking
    const pm = state.pageMode;
    const chapterFraction = pm.totalPageCount > 0 ? pm.currentPage / pm.totalPageCount : 0;
    progress = chapterProgress(pm.chapterIndex, chapterFraction);
    // A page's share is counted from its top, so the last one never got to 100%.
    const lastChapter = pm.chapterIndex >= (state.book?.spine?.spineItems ?? []).length - 1;
    if (lastChapter && pm.totalPageCount > 0 && pm.currentPage >= pm.totalPageCount - 1) progress = 1;
  } else {
    // Scrolled mode. NOTE: epub.js emits two location events with DIFFERENT
    // payload shapes:
    //   "relocated"       → { start: { cfi, index, displayed, percentage }, end: {...} }
    //   "locationChanged" → { index, href, start: <cfi string>, end, percentage }
    // We subscribe to "relocated", but read both shapes defensively.
    const sIdx = locationEvent?.start?.index ?? locationEvent?.index ?? 0;
    const dp = locationEvent?.start?.displayed?.page ?? 1;
    const dt = Math.max(1, locationEvent?.start?.displayed?.total ?? 1);
    const spineProgress = chapterProgress(sIdx, dp / dt);

    // Prefer epub.js's own locations-based percentage once generate() is done
    const pct_event = locationEvent?.start?.percentage ?? locationEvent?.percentage;
    const useLocations = state.locationsReady && typeof pct_event === "number" && pct_event > 0;
    progress = locationEvent?.atEnd ? 1 : useLocations ? pct_event : spineProgress;
  }

  // The server works out words read from this, so it keeps its decimals.
  const exact = Math.min(100, progress * 100);
  const pct = Math.round(exact);
  const page = state.totalPages > 0
    ? Math.max(1, Math.min(state.totalPages, Math.round(progress * state.totalPages) + 1))
    : null;
  return { pct, exact, page };
}

function updateProgressDisplay(pct: number, page: number | null) {
  const set = (id: string, v: string) => {
    const el = document.getElementById(id) as HTMLInputElement | null;
    if (el && document.activeElement !== el) el.value = v;
  };
  set("epub-pct-input", String(pct));
  set("epub-page-input", page != null ? String(page) : "");
  const pages = document.getElementById("go-page");
  if (pages) pages.hidden = !state.totalPages; // not counted yet
  const label = document.getElementById("epub-page-label");
  if (label) label.textContent = `Page, of ${state.totalPages}`;
  const w = document.getElementById("reader-worm");
  if (w) w.innerHTML = worm(pct);
  const txt = document.getElementById("reader-progress-text");
  if (txt) txt.textContent = page != null ? `${pct}% read, page ${page} of ${state.totalPages}` : `${pct}% read`;
}

/** What the book calls the part being read. */
function chapterName(): string | undefined {
  const at = state.pageMode.active ? state.pageMode.chapterIndex
    : state.lastLocationEvent?.start?.index ?? state.lastLocationEvent?.index ?? -1;
  return state.toc.filter((t) => t.chapter <= at).pop()?.label;
}

/** Go to a share of the whole book, 0 to 1. */
function goTo(share: number) {
  const f = Math.max(0, Math.min(1, share));
  const items = state.book?.spine?.spineItems ?? [];
  if (!state.pageMode.active && state.locationsReady) {
    const cfi = state.book.locations.cfiFromPercentage(f);
    if (cfi) state.rendition?.display(cfi);
    return;
  }
  // By length when it's known, else as if every part were as long.
  const w = state.spineWeights;
  const at = f * (w ? w.total : items.length);
  let chapter = Math.min(items.length - 1, Math.floor(at)), within = at - chapter;
  if (w) {
    chapter = 0;
    w.cum.forEach((c, i) => { if (w.counts[i] && c <= at) chapter = i; });
    within = (at - w.cum[chapter]) / w.counts[chapter];
  }
  if (state.pageMode.active) loadChapter(chapter, undefined, (total) => Math.floor(Math.min(0.999, within) * total));
  else if (items[chapter]) state.rendition?.display(items[chapter].href);
}

// ─── Annotations ─────────────────────────────────────────────────────────────

// Set by the Highlights page when a passage is tapped, so the reader opens at
// that highlight rather than the last-read position. Read-once.
export const JUMP_CFI_KEY = "bookworm_jump_cfi";

function takeJumpCfi(): string | null {
  try {
    const v = sessionStorage.getItem(JUMP_CFI_KEY);
    if (v) sessionStorage.removeItem(JUMP_CFI_KEY);
    return v;
  } catch { return null; }
}

/** Each book's highlights are kept in this browser under this and its id. */
export const ANN_PREFIX = "bookworm_ann_";

function loadAnnotations() {
  try { state.annotations = JSON.parse(localStorage.getItem(`${ANN_PREFIX}${state.bookId}`) ?? "[]"); }
  catch { state.annotations = []; }
}
// Read a picked image file, downscale it to fit ANN_IMAGE_MAX_PX, and return a
// JPEG data URL. Rejects rather than silently storing something oversized.
function compressImageFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("could not read file"));
    reader.onload = () => {
      const img = new Image();
      img.onerror = () => reject(new Error("not a readable image"));
      img.onload = () => {
        const scale = Math.min(1, ANN_IMAGE_MAX_PX / Math.max(img.width, img.height));
        const w = Math.max(1, Math.round(img.width * scale));
        const h = Math.max(1, Math.round(img.height * scale));
        const canvas = document.createElement("canvas");
        canvas.width = w; canvas.height = h;
        const ctx = canvas.getContext("2d");
        if (!ctx) { reject(new Error("no canvas context")); return; }
        ctx.drawImage(img, 0, 0, w, h);
        try { resolve(canvas.toDataURL("image/jpeg", ANN_IMAGE_QUALITY)); }
        catch (e) { reject(e as Error); }
      };
      img.src = String(reader.result);
    };
    reader.readAsDataURL(file);
  });
}

// Returns false if the write was rejected (quota). Attached images make this a
// real possibility, and a silent failure would look like the highlight saved
// when it didn't — so the caller surfaces it.
function saveAnnotations(): boolean {
  try {
    localStorage.setItem(`${ANN_PREFIX}${state.bookId}`, JSON.stringify(state.annotations));
    return true;
  } catch (e) {
    console.warn("[reader] could not save annotations:", e);
    return false;
  }
}
function applyAnnotations() {
  if (state.pageMode.active) { applyPagesAnnotations(); return; }
  if (!state.rendition) return;
  state.annotations.forEach(ann => {
    try {
      state.rendition.annotations.highlight(
        ann.cfi, {}, undefined, "bw-highlight", { fill: ANN_COLORS[ann.color] ?? ANN_COLORS.yellow }
      );
    } catch {}
  });
}

// ─── Pages-mode annotations (Option B has no rendition) ─────────────────────
// Pages mode renders plain DOM, so highlights are text-anchored: an annotation
// created here gets a pseudo-CFI "pages:<chapterIndex>:<occurrence>:<offset>" and is
// re-anchored by finding the nth occurrence of its stored text. Annotations
// created in scroll mode (real CFIs) are mapped by extracting the spine index
// from the CFI's cfiBase and matching their stored text (occurrence 0).
// Limitation: pages-created highlights are not visible in scroll mode, since
// a text anchor can't be converted back to a real CFI.

function annotationChapterIndex(ann: Annotation): number | null {
  const pm = ann.cfi.match(/^pages:(\d+):(\d+)(?::\d+)?$/);
  if (pm) return parseInt(pm[1], 10);
  if (ann.cfi.startsWith("epubcfi(")) {
    const spineItems = state.book?.spine?.spineItems ?? [];
    for (let i = 0; i < spineItems.length; i++) {
      if (spineItems[i].cfiBase && ann.cfi.includes(`${spineItems[i].cfiBase}!`)) return i;
    }
  }
  return null;
}

function annotationOccurrence(ann: Annotation): number {
  const pm = ann.cfi.match(/^pages:(\d+):(\d+)(?::\d+)?$/);
  return pm ? parseInt(pm[2], 10) : 0;
}

function pagesInnerEl(): HTMLElement | null {
  return (state.pageMode.container?.querySelector(".pages-inner") as HTMLElement) ?? null;
}

function clearPagesHighlights(inner: HTMLElement) {
  inner.querySelectorAll("mark.bw-highlight").forEach(m => {
    const parent = m.parentNode;
    if (!parent) return;
    while (m.firstChild) parent.insertBefore(m.firstChild, m);
    parent.removeChild(m);
    parent.normalize();
  });
}

function applyPagesAnnotations() {
  if (!state.pageMode.active) return;
  const inner = pagesInnerEl();
  if (!inner) return;
  clearPagesHighlights(inner);
  for (const ann of state.annotations) {
    if (!ann.text) continue;
    if (annotationChapterIndex(ann) !== state.pageMode.chapterIndex) continue;
    const full = inner.textContent ?? "";
    const occ = annotationOccurrence(ann);
    let idx = -1, from = 0;
    for (let k = 0; k <= occ; k++) {
      idx = full.indexOf(ann.text, from);
      if (idx === -1) break;
      from = idx + 1;
    }
    if (idx === -1) continue;
    wrapTextOffsets(inner, idx, idx + ann.text.length, ann);
  }
}

// Wrap the text between global character offsets [start, end) in <mark>
// elements, splitting per text node so nested element boundaries survive.
function wrapTextOffsets(inner: HTMLElement, start: number, end: number, ann: Annotation) {
  const walker = document.createTreeWalker(inner, NodeFilter.SHOW_TEXT);
  let pos = 0;
  const targets: { node: Text; s: number; e: number }[] = [];
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    const len = node.data.length;
    const s = Math.max(start - pos, 0);
    const e = Math.min(end - pos, len);
    if (s < e) targets.push({ node, s, e });
    pos += len;
    if (pos >= end) break;
  }
  for (const t of targets) {
    try {
      const r = document.createRange();
      r.setStart(t.node, t.s);
      r.setEnd(t.node, t.e);
      const mark = document.createElement("mark");
      mark.className = "bw-highlight";
      mark.dataset.cfi = ann.cfi;
      mark.style.backgroundColor = ANN_COLORS[ann.color] ?? ANN_COLORS.yellow;
      mark.style.color = "inherit";
      r.surroundContents(mark);
    } catch {}
  }
}

// If the user has a live selection inside the pages content, stage it as a
// pending annotation and show the colour picker. Returns true if handled.
function pagesCheckSelection(): boolean {
  if (!state.pageMode.active) return false;
  const inner = pagesInnerEl();
  const sel = document.getSelection();
  if (!inner || !sel || sel.isCollapsed || sel.rangeCount === 0) return false;
  const range = sel.getRangeAt(0);
  if (!inner.contains(range.commonAncestorContainer)) return false;
  const text = sel.toString();
  if (!text.trim()) return false;

  // Which occurrence of this exact text does the selection start at?
  const pre = document.createRange();
  pre.selectNodeContents(inner);
  pre.setEnd(range.startContainer, range.startOffset);
  const startOffset = pre.toString().length;
  const full = inner.textContent ?? "";
  let occ = 0;
  let i = full.indexOf(text);
  while (i !== -1 && i < startOffset) { occ++; i = full.indexOf(text, i + 1); }

  // The offset is what tells two highlights apart: nearly every passage is the
  // first occurrence of its own text, so without it each new highlight in a
  // chapter replaced the last. Older ones have no offset, and are found by text.
  const chapter = state.pageMode.chapterIndex;
  state.pendingCfi = state.annotations.find(a =>
    a.text === text && a.cfi.startsWith("pages:") && annotationChapterIndex(a) === chapter && annotationOccurrence(a) === occ,
  )?.cfi ?? `pages:${chapter}:${occ}:${startOffset}`;
  state.pendingText = text;
  state.pendingColor = null;
  // Same treatment as scroll mode — pages mode selects in the main document.
  captureAndClearSelection(document, sel);
  showUI();
  document.getElementById("annotation-picker")?.classList.add("visible");
  return true;
}

// ─── In-book images (pages mode) ─────────────────────────────────────────────
// Pages mode serialises a section's DOM into the main document, so relative
// image paths ("../images/foo.jpg") resolve against the APP's origin and 404 —
// the book renders as text with broken images. epub.js's own scroll renderer
// substitutes blob URLs for us; here we must do it by hand.
//
// The critical detail: Archive.getBlob() does `url.substr(1)` — it assumes a
// leading slash and looks the rest up as a zip entry. Passing a full
// "http://host/OEBPS/..." URL (as the previous code did) chopped the "h" and
// never matched, and the bare catch swallowed the failure silently.
const blobUrlCache = new Map<string, string>();

// Resolve a relative href against a section path, inside the zip namespace.
// ("OEBPS/text/ch1.xhtml", "../images/a.jpg") -> "OEBPS/images/a.jpg"
function resolveZipPath(baseHref: string, rel: string): string {
  const base = baseHref.replace(/^\//, "");
  const baseDir = base.includes("/") ? base.slice(0, base.lastIndexOf("/") + 1) : "";
  const out: string[] = [];
  for (const part of (baseDir + rel).split("/")) {
    if (!part || part === ".") continue;
    if (part === "..") out.pop();
    else out.push(part);
  }
  return out.join("/");
}

async function epubResourceUrl(section: any, raw: string): Promise<string | null> {
  const archive = state.book?.archive;
  if (!archive) return null;
  const src = raw.split("#")[0].split("?")[0];
  const path = resolveZipPath(String(section?.href ?? section?.url ?? ""), src);
  const cached = blobUrlCache.get(path);
  if (cached) return cached;

  let blob: Blob | null = null;
  try { blob = await archive.getBlob("/" + path); } catch {}
  if (!blob) {
    // Some epubs' manifest paths don't line up with the zip layout; fall back
    // to matching the filename anywhere in the archive.
    try {
      const name = path.split("/").pop();
      const entry = Object.keys(archive.zip?.files ?? {})
        .find(k => k === name || k.endsWith("/" + name));
      if (entry) blob = await archive.getBlob("/" + entry);
    } catch {}
  }
  if (!blob) return null;
  const url = URL.createObjectURL(blob);
  blobUrlCache.set(path, url);
  return url;
}

function releaseBlobUrls() {
  blobUrlCache.forEach(url => { try { URL.revokeObjectURL(url); } catch {} });
  blobUrlCache.clear();
}

// Point every in-chapter image at a blob URL from the archive. Handles both
// <img src> and SVG <image xlink:href>, which some publishers use for figures.
async function fixChapterImages(root: HTMLElement, section: any) {
  const els = Array.from(root.querySelectorAll("img, image")) as Element[];
  for (const el of els) {
    const isSvg = el.tagName.toLowerCase() === "image";
    const raw = (isSvg
      ? el.getAttribute("xlink:href") || el.getAttribute("href")
      : el.getAttribute("src")) ?? "";
    if (!raw || /^(https?:|blob:|data:)/i.test(raw)) continue;
    const url = await epubResourceUrl(section, raw);
    if (!url) continue;
    if (isSvg) {
      el.setAttribute("href", url);
      el.setAttributeNS("http://www.w3.org/1999/xlink", "xlink:href", url);
    } else {
      el.setAttribute("src", url);
      el.removeAttribute("srcset"); // stale relative candidates would win
    }
  }
}

// ─── Pending-selection overlay (Chrome "Web search" popup workaround) ────────
// Android Chrome's text-selection action bar ("Copy | Web search | Share") is
// browser UI: it cannot be filtered, and it is NOT driven by the contextmenu
// event, so preventDefault() does not remove it. It IS tied to the live
// selection though — clearing the selection dismisses it.
//
// So: once epub.js has reported the selection (it debounces until the user
// stops adjusting), we capture the range, paint our own highlight rectangles,
// then clear the native selection. The user still sees what they picked, the
// colour picker works off the captured CFI, and Chrome's bar goes away.
const PENDING_SEL_ID = "bw-pending-sel";

function drawPendingSelection(doc: Document, range: Range) {
  clearPendingSelection(doc);
  try {
    const view = doc.defaultView;
    const sx = view?.scrollX ?? 0;
    const sy = view?.scrollY ?? 0;
    const layer = doc.createElement("div");
    layer.id = PENDING_SEL_ID;
    layer.style.cssText = "position:absolute;top:0;left:0;pointer-events:none;z-index:9998;";
    for (const r of Array.from(range.getClientRects())) {
      if (!r.width || !r.height) continue;
      const box = doc.createElement("div");
      box.style.cssText =
        `position:absolute;left:${r.left + sx}px;top:${r.top + sy}px;` +
        `width:${r.width}px;height:${r.height}px;` +
        `background:rgba(120,170,255,0.35);border-radius:2px;pointer-events:none;`;
      layer.appendChild(box);
    }
    (doc.body || doc.documentElement).appendChild(layer);
  } catch {}
}

function clearPendingSelection(doc?: Document | null) {
  const docs: (Document | null | undefined)[] = [];
  if (doc) docs.push(doc);
  else {
    docs.push(document);
    try { (state.rendition?.getContents?.() ?? []).forEach((c: any) => docs.push(c?.document)); } catch {}
  }
  docs.forEach(d => { try { d?.getElementById(PENDING_SEL_ID)?.remove(); } catch {} });
}

// Capture the live selection's range, show our own overlay for it, then drop
// the native selection so Chrome's action bar dismisses.
function captureAndClearSelection(doc: Document | null | undefined, sel: Selection | null | undefined) {
  try {
    if (!doc || !sel || sel.rangeCount === 0) return;
    const range = sel.getRangeAt(0).cloneRange();
    drawPendingSelection(doc, range);
    sel.removeAllRanges();
  } catch {}
}

function syncPendingImageUI() {
  const wrap = document.getElementById("ann-image-preview");
  const thumb = document.getElementById("ann-image-thumb") as HTMLImageElement | null;
  const btn = document.getElementById("ann-image-btn");
  if (!wrap || !thumb) return;
  if (state.pendingImage) {
    thumb.src = state.pendingImage;
    wrap.hidden = false;
    if (btn) btn.textContent = "Change picture";
  } else {
    thumb.removeAttribute("src");
    wrap.hidden = true;
    if (btn) btn.textContent = "Add a picture";
  }
}

function openPickerForMark(cfi: string) {
  const ann = state.annotations.find(a => a.cfi === cfi);
  if (!ann) return;
  state.pendingCfi = cfi; state.pendingColor = ann.color; state.pendingText = ann.text;
  openCommentSheet();
}

// ─── UI visibility (auto-hide) ───────────────────────────────────────────────

function showUI() {
  touchClock();
  state.uiVisible = true;
  document.getElementById("reader-toolbar")?.classList.remove("ui-hidden");
  document.getElementById("reader-controls")?.classList.remove("ui-hidden");
  resetUiTimer();
}

function hideUI() {
  if (document.querySelector(".rsheet.open")) return;
  if (document.getElementById("annotation-picker")?.classList.contains("visible")) return;
  state.uiVisible = false;
  document.getElementById("reader-toolbar")?.classList.add("ui-hidden");
  document.getElementById("reader-controls")?.classList.add("ui-hidden");
}

function resetUiTimer() {
  if (state.uiTimer) clearTimeout(state.uiTimer);
  state.uiTimer = setTimeout(hideUI, UI_HIDE_DELAY);
}

// ─── Panels ──────────────────────────────────────────────────────────────────

function closeAllPanels() {
  document.querySelectorAll(".rsheet.open").forEach((x) => x.classList.remove("open"));
  document.getElementById("reader-overlay")?.classList.remove("visible");
}
function openPanel(id: string) {
  panelGuardAt = Date.now();
  closeAllPanels(); showUI();
  document.getElementById(id)?.classList.add("open");
  document.getElementById("reader-overlay")?.classList.add("visible");
}
function openToc() { openPanel("toc-panel"); }
function openSettings() {
  document.getElementById("type-slot")!.innerHTML = typeRows(loadPrefs());
  openPanel("settings-sheet");
}
function openAnnList() { renderAnnList(); openPanel("ann-list-panel"); }
function hideAnnotationPicker() {
  document.getElementById("annotation-picker")?.classList.remove("visible");
  state.pendingCfi = null; state.pendingColor = null; state.pendingText = "";
  state.pendingImage = null;
  syncPendingImageUI();
  // Drop the painted selection along with the pending state, else it would
  // linger after the user dismisses the picker.
  clearPendingSelection();
}
// Set whenever a panel/sheet is opened from a touch gesture; the browser's
// synthetic post-tap click would otherwise land on the reader-overlay and
// instantly close what the tap just opened.
let panelGuardAt = 0;

function openCommentSheet() {
  panelGuardAt = Date.now();
  const sel = document.getElementById("ann-comment-selected");
  if (sel) sel.textContent = state.pendingText.length > 120
    ? state.pendingText.slice(0, 120) + "…" : state.pendingText;
  const input = document.getElementById("ann-comment-input") as HTMLTextAreaElement;
  const existing = state.annotations.find(a => a.cfi === state.pendingCfi);
  if (input) input.value = existing?.note ?? "";
  // Editing an existing highlight keeps its picture unless the user removes it.
  state.pendingImage = existing?.image ?? null;
  syncPendingImageUI();
  const known = !!existing;
  document.getElementById("ann-comment-remove")!.hidden = !known;
  document.getElementById("ann-comment-skip")!.textContent = known ? "Cancel" : "Skip";
  sel?.parentElement?.setAttribute("class", `hl ${state.pendingColor ?? ""}`);
  openPanel("ann-comment-sheet");
}

// ─── Annotation commit ───────────────────────────────────────────────────────

function commitAnnotation(note: string) {
  if (!state.pendingCfi || !state.pendingColor) return;
  const { pendingCfi: cfi, pendingColor: color, pendingText: text, pendingImage: image } = state;
  const previous = state.annotations;
  state.annotations = state.annotations.filter(a => a.cfi !== cfi);
  try { state.rendition?.annotations.remove(cfi, "highlight"); } catch {}
  state.annotations.push(image ? { cfi, color, text, note, image } : { cfi, color, text, note });
  if (!saveAnnotations()) {
    // Almost always the localStorage quota, and almost always an attached
    // picture pushing it over. Roll back so the user isn't left believing a
    // highlight was saved, and say which part failed.
    state.annotations = previous;
    saveAnnotations();
    problem(new Error(image
      ? "Couldn’t save it, storage full. Try it without the picture."
      : "Couldn’t save the highlight, storage full."));
    hideAnnotationPicker();
    closeAllPanels();
    return;
  }
  if (state.pageMode.active) {
    applyPagesAnnotations();
    try { document.getSelection()?.removeAllRanges(); } catch {}
  }
  try {
    state.rendition?.annotations.highlight(cfi, {}, undefined, "bw-highlight", { fill: ANN_COLORS[color] });
  } catch {}
  hideAnnotationPicker();
  closeAllPanels();
  resetUiTimer();
}

// ─── Annotations list ────────────────────────────────────────────────────────

function renderAnnList() {
  const list = document.getElementById("ann-list");
  if (!list) return;
  if (!state.annotations.length) {
    list.innerHTML = `<p class="note">None in this book yet. Hold a finger on some words, then pick a colour.</p>`;
    return;
  }
  list.innerHTML = [...state.annotations].reverse().map(ann => `
    <div class="ann-list-item hl ${escHtml(ann.color)}">
      <q>${escHtml(ann.text.length > 160 ? `${ann.text.slice(0, 160)}…` : ann.text)}</q>
      ${ann.note ? `<p>${escHtml(ann.note)}</p>` : ""}
      ${ann.image ? `<img src="${escAttr(ann.image)}" alt="Your picture" />` : ""}
      <div class="ann-list-meta">
        <button type="button" class="ann-list-jump" data-cfi="${escAttr(ann.cfi)}">Go there</button>
        <button type="button" class="ann-list-edit" data-cfi="${escAttr(ann.cfi)}">Edit note</button>
        <button type="button" class="ann-list-delete" data-cfi="${escAttr(ann.cfi)}">Remove</button>
      </div>
    </div>`).join("");
  list.querySelectorAll(".ann-list-jump").forEach(btn =>
    btn.addEventListener("click", () => {
      const cfi = (btn as HTMLElement).dataset.cfi!;
      if (state.pageMode.active) {
        const ann = state.annotations.find(a => a.cfi === cfi);
        const ch = ann ? annotationChapterIndex(ann) : null;
        if (ch != null) {
          loadChapter(ch).then(() => setTimeout(() => {
            const inner = pagesInnerEl();
            const mark = inner
              ? ([...inner.querySelectorAll("mark.bw-highlight")] as HTMLElement[])
                  .find(m => m.dataset.cfi === cfi)
              : undefined;
            if (mark && inner) {
              const page = Math.floor(
                (mark.getBoundingClientRect().left - inner.getBoundingClientRect().left)
                / Math.max(1, state.pageMode.columnWidth)
              );
              setCustomPage(page);
            }
          }, 350));
        }
      } else if (state.rendition) {
        state.rendition.display(cfi);
      }
      closeAllPanels();
    })
  );
  list.querySelectorAll(".ann-list-edit").forEach(btn =>
    btn.addEventListener("click", () => {
      const cfi = (btn as HTMLElement).dataset.cfi!;
      const ann = state.annotations.find(a => a.cfi === cfi);
      if (!ann) return;
      state.pendingCfi = cfi; state.pendingColor = ann.color; state.pendingText = ann.text;
      openCommentSheet();
    })
  );
  list.querySelectorAll(".ann-list-delete").forEach(btn =>
    btn.addEventListener("click", () => {
      const cfi = (btn as HTMLElement).dataset.cfi!;
      state.annotations = state.annotations.filter(a => a.cfi !== cfi);
      saveAnnotations();
      try { state.rendition?.annotations.remove(cfi, "highlight"); } catch {}
      if (state.pageMode.active) applyPagesAnnotations();
      renderAnnList();
    })
  );
}

function escHtml(s: string) {
  return s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}
function escAttr(s: string) { return s.replace(/"/g,"&quot;"); }

// ─── TOC ─────────────────────────────────────────────────────────────────────

async function buildToc() {
  try {
    await state.book.loaded.navigation;
    const toc = state.book.navigation?.toc ?? [];
    const list = document.getElementById("toc-list");
    if (!list) return;
    if (!toc.length) { list.innerHTML = '<p class="note" style="padding-bottom:14px">This book has no contents list.</p>'; return; }
    list.innerHTML = "";
    state.toc = [];
    function renderItems(items: any[], depth = 0) {
      items.forEach((item: any) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "row";
        btn.style.paddingLeft = `${depth * 18}px`;
        const chapter = chapterOf(item.href);
        if (chapter >= 0 && btn) state.toc.push({ label: item.label?.trim() ?? "", chapter });
        btn.textContent = item.label?.trim() ?? "";
        btn.addEventListener("click", () => {
          if (state.pageMode.active) {
            navigateToTocItem(item.href);
          } else {
            state.rendition?.display(item.href);
          }
          closeAllPanels();
        });
        list!.appendChild(btn);
        if (item.subitems?.length) renderItems(item.subitems, depth + 1);
      });
    }
    renderItems(toc);
  } catch {}
}

// ─── Locations (async page count) ────────────────────────────────────────────

async function generateLocations() {
  try {
    await state.book.locations.generate(1024);
    state.totalPages = state.book.locations.length();
    state.locationsReady = true;
    state.spineWeights = buildSpineWeights();
    console.log(`[epub] locations ready: ${state.totalPages} total`);
    // Refresh the display now that we have real weights/percentages
    const { pct, page } = calcProgress(state.currentCfi, state.lastLocationEvent);
    updateProgressDisplay(pct, page);
  } catch (e) { console.warn("[epub] locations.generate failed:", e); }
}

// Count how many generated locations fall inside each spine item. Location
// CFIs look like "epubcfi(/6/8[chap01]!/4/2/1:0)" and each spine item exposes
// its cfiBase ("/6/8[chap01]"), so `cfiBase + "!"` is an unambiguous prefix key.
function buildSpineWeights(): { counts: number[]; cum: number[]; total: number } | null {
  try {
    const locs: string[] = state.book?.locations?._locations ?? [];
    const spineItems: any[] = state.book?.spine?.spineItems ?? [];
    if (!locs.length || !spineItems.length) return null;
    const counts = spineItems.map((s: any) => {
      const key = `${s.cfiBase}!`;
      return locs.reduce((n, l) => n + (l.includes(key) ? 1 : 0), 0);
    });
    const cum: number[] = [];
    let running = 0;
    for (const c of counts) { cum.push(running); running += c; }
    return running > 0 ? { counts, cum, total: running } : null;
  } catch { return null; }
}

// ═══════════════════════════════════════════════════════════════════════════════
// ─── OPTION B: Custom Paginated Renderer ────────────────────────────────────
// Uses epub.js for parsing only. Renders chapter HTML into a non-scrollable
// div with CSS columns. Navigation via CSS transform — no native scroll.
// ═══════════════════════════════════════════════════════════════════════════════

async function initCustomPaginated(bookData: Book, log: (msg: string) => void) {
  const container = document.getElementById("epub-viewer")!;
  container.style.cssText = "position:absolute;inset:0;overflow:hidden;";

  const t = PAPER[state.prefs.theme];
  container.style.background = t.bg;

  // Create the pages wrapper
  const wrapper = document.createElement("div");
  wrapper.className = "pages-wrapper";
  wrapper.style.cssText = "position:absolute;inset:0;overflow:hidden;";
  container.appendChild(wrapper);

  const inner = document.createElement("div");
  inner.className = "pages-inner";
  // NOTE: overflow must be VISIBLE here. The columns overflow inner's 390px
  // box in the inline direction; clipping belongs to .pages-wrapper. With
  // overflow:hidden on inner, the element clips its own columns BEFORE the
  // translateX runs — page 0 renders and every later page is blank.
  inner.style.cssText = `
    height: 100%;
    column-fill: auto;
    box-sizing: border-box;
    overflow: visible;
    transition: transform 0.25s ease;
    word-wrap: break-word;
    overflow-wrap: break-word;
  `;
  wrapper.appendChild(inner);

  // Pages mode renders into the main document, so suppress the native selection
  // menu on the wrapper (scoped — doesn't disable context menus app-wide).
  wrapper.addEventListener("contextmenu", (e) => e.preventDefault());
  inner.style.setProperty("-webkit-touch-callout", "none");

  state.pageMode.active = true;
  state.pageMode.container = wrapper;
  state.pageMode.currentPage = 0;

  applyCustomPageStyles(inner);

  // Determine starting chapter + page
  let startChapter = 0;
  let startPage = 0;
  try {
    const saved = await progressApi.get(bookData.id);
    if (saved?.position) {
      // Positions saved from pages mode: "chapter:X:page:Y"
      const m = saved.position.match(/^chapter:(\d+):page:(\d+)$/);
      if (m) {
        startChapter = parseInt(m[1], 10);
        startPage = parseInt(m[2], 10);
      } else if (saved.position.startsWith("epubcfi(")) {
        // Positions saved from scroll mode: a CFI — map it to a spine section
        state.currentCfi = saved.position;
        const spineItems = state.book.spine?.spineItems ?? [];
        for (let i = 0; i < spineItems.length; i++) {
          const cfiBase = spineItems[i].cfiBase;
          if (cfiBase && state.currentCfi.includes(`${cfiBase}!`)) {
            startChapter = i;
            break;
          }
        }
      }
    }
  } catch {}

  // Highlights-page jump: "pages:<chapter>:<occurrence>" CFIs come from pages
  // mode itself; epubcfi() ones are mapped to their spine section.
  const jumpCfi = takeJumpCfi();
  if (jumpCfi) {
    const pm = jumpCfi.match(/^pages:(\d+):\d+(?::\d+)?$/);
    if (pm) { startChapter = parseInt(pm[1], 10); startPage = 0; }
    else if (jumpCfi.startsWith("epubcfi(")) {
      const spineItems = state.book.spine?.spineItems ?? [];
      for (let i = 0; i < spineItems.length; i++) {
        if (spineItems[i].cfiBase && jumpCfi.includes(`${spineItems[i].cfiBase}!`)) {
          startChapter = i; startPage = 0; break;
        }
      }
    }
  }

  state.pageMode.chapterIndex = startChapter;
  await loadChapter(startChapter, log, startPage);

  // Touch handling for custom pages — simple, no hacks needed.
  // NOTE: a mobile tap fires touchend AND a synthetic click ~300ms later; if
  // both handlers act, the UI toggle fires twice (looks dead) and page turns
  // double-advance. lastTouchNav suppresses the synthetic click.
  let touchStartX = 0, touchStartY = 0, touchStartTime = 0;
  let lastTouchNav = 0;

  const selectionInInner = (): boolean => {
    const sel = document.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) return false;
    return inner.contains(sel.getRangeAt(0).commonAncestorContainer);
  };

  wrapper.addEventListener("touchstart", (e: TouchEvent) => {
    touchStartX = e.touches[0].clientX;
    touchStartY = e.touches[0].clientY;
    touchStartTime = Date.now();
  }, { passive: true });

  wrapper.addEventListener("touchend", (e: TouchEvent) => {
    lastTouchNav = Date.now();

    // Long-press selection ends with a touchend: give the browser a beat to
    // finalize the selection, then offer the highlight picker.
    setTimeout(() => { pagesCheckSelection(); }, 80);

    // Never page/toggle while text is selected
    if (selectionInInner()) return;

    const dx = e.changedTouches[0].clientX - touchStartX;
    const dy = e.changedTouches[0].clientY - touchStartY;
    const dt = Date.now() - touchStartTime;

    // Swipe
    if (dt < 400 && Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy) * 2) {
      if (dx < 0) customPageNext();
      else customPagePrev();
      return;
    }

    // Tap
    if (dt < 300 && Math.abs(dx) < 15 && Math.abs(dy) < 15) {
      const w = wrapper.clientWidth;
      const tapX = e.changedTouches[0].clientX;

      const target = document.elementFromPoint(tapX, e.changedTouches[0].clientY);
      if (target?.closest?.("a")) return; // let link work
      const mk = target?.closest?.("mark.bw-highlight") as HTMLElement | null;
      if (mk?.dataset.cfi) { openPickerForMark(mk.dataset.cfi); return; }

      if (tapX < w * 0.3) {
        customPagePrev();
      } else if (tapX > w * 0.7) {
        customPageNext();
      } else {
        if (state.uiVisible) hideUI(); else showUI();
      }
    }
  }, { passive: true });

  // Mouse click for desktop (suppressed for 700ms after any touch gesture so
  // the browser's synthetic post-tap click doesn't double-fire)
  wrapper.addEventListener("click", (e: MouseEvent) => {
    if (Date.now() - lastTouchNav < 700) return;
    if (pagesCheckSelection()) return; // mouse drag-select just ended

    const target = e.target as HTMLElement;
    const mk = target?.closest?.("mark.bw-highlight") as HTMLElement | null;
    if (mk?.dataset.cfi) { openPickerForMark(mk.dataset.cfi); return; }
    if (target?.closest?.("a")) {
      e.preventDefault();
      const href = (target.closest("a") as HTMLAnchorElement).getAttribute("href");
      if (href) navigateToTocItem(href);
      return;
    }

    const w = wrapper.clientWidth;
    if (e.clientX < w * 0.3) customPagePrev();
    else if (e.clientX > w * 0.7) customPageNext();
    else { if (state.uiVisible) hideUI(); else showUI(); }
  });

  log("Custom paginated mode ready");
}

// initialPage: 0-based page within the chapter to land on; -1 means last page
// (used when paging backwards across a chapter boundary).
async function loadChapter(index: number, log?: (msg: string) => void, initialPage: number | ((total: number) => number) = 0) {
  const spineItems = state.book.spine?.spineItems ?? [];
  if (index < 0 || index >= spineItems.length) return;

  state.pageMode.chapterIndex = index;
  const section = spineItems[index];

  log?.(`Loading chapter ${index + 1}/${spineItems.length}...`);

  try {
    const contents = await section.load(state.book.load.bind(state.book));
    const serializer = new XMLSerializer();
    // Its stylesheets come out of the book itself, below, not from this address.
    const html = serializer.serializeToString(contents).replace(/<link\b[^>]*>/gi, "");

    const wrapper = state.pageMode.container;
    if (!wrapper) return;
    const inner = wrapper.querySelector(".pages-inner") as HTMLElement;
    if (!inner) return;

    // Inject chapter HTML
    inner.innerHTML = html;

    // Fix images: point relative paths at blob URLs pulled from the epub zip.
    await fixChapterImages(inner, section);

    // Remove any scripts for safety
    inner.querySelectorAll("script").forEach(s => s.remove());

    // Apply styles
    applyCustomPageStyles(inner);

    // Apply scoped CSS from epub
    await injectEpubStyles(inner, section);

    // Images (blob URLs decode async) and web fonts finish loading AFTER the
    // first column measurement, silently changing scrollWidth. Re-measure when
    // they land — recalcCustomPages re-clamps currentPage, so stale counts no
    // longer leave trailing blank pages.
    const remeasure = () => recalcCustomPages();
    inner.querySelectorAll("img").forEach(img => {
      const im = img as HTMLImageElement;
      if (!im.complete) im.addEventListener("load", remeasure, { once: true });
    });
    (document as any).fonts?.ready?.then?.(remeasure);

    // Calculate columns after content renders
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        state.pageMode.currentPage = 0;
        recalcCustomPages();
        requestAnimationFrame(() => {
          const last = Math.max(0, state.pageMode.totalPageCount - 1);
          applyPagesAnnotations();
          const target = typeof initialPage === "function" ? initialPage(last + 1) : initialPage;
          setCustomPage(target < 0 ? last : Math.min(target, last));
          log?.(`Chapter loaded: ${state.pageMode.totalPageCount} pages`);
        });
      });
    });
  } catch (e) {
    log?.(`Error loading chapter: ${e}`);
  }
}

async function injectEpubStyles(container: HTMLElement, section: any) {
  // Remove existing epub styles
  container.querySelectorAll("link[rel=stylesheet], style").forEach(el => {
    // Keep our own styles
    if ((el as HTMLElement).id === "bw-page-style") return;
    el.remove();
  });

  // Load and inject stylesheet contents
  try {
    const doc = section.document ?? section.contents;
    if (!doc) return;
    const links = doc.querySelectorAll?.("link[rel=stylesheet]") ?? [];
    for (const link of links) {
      const href = link.getAttribute("href");
      if (!href) continue;
      try {
        const resolved = new URL(href, section.url).href;
        const text = await state.book.archive?.getText(resolved);
        if (text) {
          const style = document.createElement("style");
          style.className = "bw-epub-injected-style";
          style.textContent = text;
          container.prepend(style);
        }
      } catch {}
    }
  } catch {}
}

function recalcCustomPages() {
  const wrapper = state.pageMode.container;
  if (!wrapper) return;
  const inner = wrapper.querySelector(".pages-inner") as HTMLElement;
  if (!inner) return;

  const viewWidth = wrapper.clientWidth;
  const { left: ml, right: mr } = state.prefs.margins;
  const contentWidth = viewWidth - ml - mr;

  inner.style.columnWidth = `${contentWidth}px`;
  inner.style.columnGap = `${ml + mr}px`;
  inner.style.width = `${viewWidth}px`;
  inner.style.height = `${wrapper.clientHeight}px`;

  state.pageMode.columnWidth = viewWidth;

  // Wait for layout
  requestAnimationFrame(() => {
    const totalWidth = inner.scrollWidth;
    state.pageMode.totalPageCount = Math.max(1, Math.ceil(totalWidth / viewWidth));
    // If content shrank (image sizing settled, font swap, margin change),
    // pull the current page back into range instead of leaving a blank view.
    if (state.pageMode.currentPage > state.pageMode.totalPageCount - 1) {
      setCustomPage(state.pageMode.totalPageCount - 1);
    } else {
      updateCustomProgress();
    }
  });
}

function setCustomPage(page: number) {
  const pm = state.pageMode;
  pm.currentPage = Math.max(0, Math.min(page, pm.totalPageCount - 1));

  const inner = pm.container?.querySelector(".pages-inner") as HTMLElement;
  if (inner) {
    inner.style.transform = `translateX(-${pm.currentPage * pm.columnWidth}px)`;
  }
  updateCustomProgress();
  touchClock();
  if (pageSave) clearTimeout(pageSave);
  pageSave = setTimeout(() => saveProgress(state.bookId), 800);
}
let pageSave: ReturnType<typeof setTimeout> | null = null;

function customPageNext() {
  const pm = state.pageMode;
  if (pm.currentPage < pm.totalPageCount - 1) {
    setCustomPage(pm.currentPage + 1);
  } else {
    // Next chapter
    const spineItems = state.book.spine?.spineItems ?? [];
    if (pm.chapterIndex < spineItems.length - 1) {
      loadChapter(pm.chapterIndex + 1);
    }
  }
  resetUiTimer();
}

function customPagePrev() {
  const pm = state.pageMode;
  if (pm.currentPage > 0) {
    setCustomPage(pm.currentPage - 1);
  } else {
    // Previous chapter — land on its last page (-1 = last, resolved after
    // the chapter's own column measurement, so no rAF race)
    if (pm.chapterIndex > 0) {
      loadChapter(pm.chapterIndex - 1, undefined, -1);
    }
  }
  resetUiTimer();
}

function updateCustomProgress() {
  const { pct, page } = calcProgress("", null);
  updateProgressDisplay(pct, page);
}

/** Which spine section a link in the book belongs to, or -1. */
function chapterOf(href: string): number {
  const clean = (href ?? "").split("#")[0], items: any[] = state.book?.spine?.spineItems ?? [];
  const exact = items.findIndex((x) => x.href === clean);
  return exact >= 0 || !clean ? exact : items.findIndex((x) => x.href.endsWith(clean) || clean.endsWith(x.href));
}

function navigateToTocItem(href: string) {
  if (!state.book) return;

  const i = chapterOf(href);
  if (i >= 0) {
    if (state.pageMode.active) loadChapter(i);
    else state.rendition?.display(href);
    return;
  }

  // Fallback: try displaying directly
  if (state.rendition) state.rendition.display(href);
}

// ═══════════════════════════════════════════════════════════════════════════════
// ─── OPTION A: Scrolled Mode (epub.js flow: "scrolled-doc") ─────────────────
// One spine section at a time, native vertical scroll within it, next()/prev()
// cross chapter boundaries deterministically. Unlike flow:"scrolled" +
// manager:"continuous", there are no lazily-loaded placeholder sections with
// guessed heights — so no blank regions and no scroll-position remapping.
// No overlay, no touch hacks. Links just work.
// ═══════════════════════════════════════════════════════════════════════════════

async function initScrolledMode(bookData: Book, log: (msg: string) => void) {
  const container = document.getElementById("epub-viewer")!;
  container.style.cssText = "position:absolute;inset:0;overflow:hidden;";

  try {
    state.rendition = state.book.renderTo(container, {
      width: "100%",
      height: "100%",
      flow: "scrolled-doc",
    });
  } catch (e) { throw unreadable(e); }

  // A book's page is a document of its own and can't see the app's fonts.
  state.rendition.hooks.content.register((contents: any) => {
    const style = contents.document.createElement("style");
    style.textContent = `@font-face { font-family: Literata; src: url("${new URL(literata, location.href).href}") format("woff2"); font-weight: 200 900; }`;
    contents.document.head?.append(style);
  });

  // Register the theme BEFORE display() so sections are measured with it.
  applyRenditionTheme();

  const onFullscreenResize = () => {
    state.rendition?.resize?.(
      container.offsetWidth || window.innerWidth,
      container.offsetHeight || window.innerHeight
    );
  };
  document.addEventListener("fullscreenchange", onFullscreenResize);

  // Restore saved position. Positions saved from "pages" mode use the
  // "chapter:X:page:Y" format — map those to the spine section; only real
  // CFIs go to display() directly.
  let displayTarget: string | undefined;
  try {
    const saved = await progressApi.get(bookData.id);
    if (saved?.position) {
      if (saved.position.startsWith("epubcfi(")) {
        state.currentCfi = saved.position;
        displayTarget = saved.position;
      } else {
        const m = saved.position.match(/^chapter:(\d+):page:\d+$/);
        const idx = m ? parseInt(m[1], 10) : NaN;
        const section = state.book?.spine?.spineItems?.[idx];
        if (section) displayTarget = section.href;
      }
    }
  } catch {}

  // Opening from the Highlights page targets that passage instead of the saved
  // position. Consumed once so a later plain open returns to normal progress.
  const jumpCfi = takeJumpCfi();
  const savedTarget = displayTarget;
  if (jumpCfi) { state.currentCfi = jumpCfi; displayTarget = jumpCfi; }

  const tryDisplay = (target: string | undefined) => Promise.race([
    state.rendition.display(target),
    new Promise((_, r) => setTimeout(() => r(new Error("display() timeout")), 20000)),
  ]);

  try {
    await tryDisplay(displayTarget);
    log("SUCCESS");
  } catch (e) {
    // A highlight CFI can be stale — e.g. the book was re-uploaded, or the
    // annotation predates an edition change. display() then rejects and, before
    // this fallback, the reader returned early and rendered NOTHING: tapping an
    // old highlight opened a blank page. Retry at the saved position instead.
    if (!jumpCfi) throw unreadable(e);
    log(`jump target failed (${e}) — falling back to saved position`);
    state.currentCfi = savedTarget?.startsWith("epubcfi(") ? savedTarget : "";
    try {
      await tryDisplay(savedTarget);
      log("SUCCESS (fallback)");
    } catch (e2) { throw unreadable(e2); }
  }

  applyPrefs();
  applyAnnotations();

  // ── Re-apply annotations on every section render ──
  // (Theme is handled by the themes API now — injecting styles here reflowed
  // content after epub.js had measured it, which broke scroll positioning.)
  state.rendition.on("rendered", () => {
    applyAnnotations();
    // Sections rendered AFTER a theme switch (e.g. the next chapter) only get
    // epub.js's registered rules — push the strong colour override into them
    // too, else they render with the new background but the book's original
    // text colour.
    pushThemeColoursToContents();
    // Kill Chrome's "Web search" selection popup inside each section iframe
    // (keeps selection + our highlight picker working).
    try {
      (state.rendition.getContents?.() ?? []).forEach((c: any) =>
        suppressNativeSelectionMenu(c?.document));
    } catch {}
  });

  // ── Tap anywhere (non-link, no selection) toggles the toolbar/controls ──
  // epub.js relays click events from inside its iframes onto the rendition,
  // so no overlay is needed and links keep working.
  state.rendition.on("click", (e: MouseEvent) => {
    try {
      if ((e.target as HTMLElement)?.closest?.("a")) return;
      const sel = state.rendition?.getContents?.()[0]?.window?.getSelection?.()?.toString?.() ?? "";
      if (sel) return;
    } catch {}
    if (state.uiVisible) hideUI(); else showUI();
  });

  // ── Progress tracking ──
  // IMPORTANT: use "relocated", NOT "locationChanged". Both fire from
  // reportLocation(), but "locationChanged" has a flat payload where `start`
  // is a CFI *string* — reading `location.start.cfi` off it yields undefined,
  // which is why progress was stuck and saves never fired (currentCfi was
  // always ""). "relocated" carries the full location object.
  let saveDebounce: ReturnType<typeof setTimeout> | null = null;
  state.rendition.on("relocated", (location: any) => {
    const cfi = location?.start?.cfi
      ?? (typeof location?.start === "string" ? location.start : "");
    state.currentCfi = cfi;
    state.lastLocationEvent = location;
    touchClock();
    const { pct, page } = calcProgress(cfi, location);
    updateProgressDisplay(pct, page);
    if (saveDebounce) clearTimeout(saveDebounce);
    saveDebounce = setTimeout(() => saveProgress(bookData.id), 800);
  });

  // ── Text selection → highlight picker ──
  state.rendition.on("selected", (cfiRange: string, contents: any) => {
    let text = "";
    try { text = contents?.window?.getSelection()?.toString() ?? ""; } catch {}
    if (!text && cfiRange) {
      try { text = state.rendition.getContents()[0]?.window?.getSelection()?.toString() ?? ""; } catch {}
    }
    state.pendingCfi = cfiRange;
    state.pendingText = text;
    state.pendingColor = null;
    // Paint our own selection, then drop the native one so Chrome's
    // "Web search" action bar dismisses. Order matters: capture before clear.
    captureAndClearSelection(contents?.document, contents?.window?.getSelection?.());
    showUI();
    document.getElementById("annotation-picker")?.classList.add("visible");
  });

  // ── Tap on existing highlight → show note ──
  state.rendition.on("markClicked", (cfi: string) => {
    const ann = state.annotations.find(a => a.cfi === cfi);
    if (!ann) return;
    state.pendingCfi = cfi; state.pendingColor = ann.color; state.pendingText = ann.text;
    openCommentSheet();
  });

  // ── Prev/Next buttons navigate chapters in scroll mode ──
  document.getElementById("epub-prev-btn")?.addEventListener("click", () => {
    state.rendition?.prev(); resetUiTimer();
  });
  document.getElementById("epub-next-btn")?.addEventListener("click", () => {
    state.rendition?.next(); resetUiTimer();
  });

  // Store cleanup handler
  const cleanup = () => {
    document.removeEventListener("fullscreenchange", onFullscreenResize);
  };
  document.addEventListener("page:leave", cleanup, { once: true });
}

// ═══════════════════════════════════════════════════════════════════════════════
// ─── Init (entry point) ─────────────────────────────────────────────────────
// ═══════════════════════════════════════════════════════════════════════════════

function unreadable(e: unknown): Error {
  console.warn("[epub]", e);
  return new Error(/timeout/i.test(String(e)) ? "It’s taking too long to load." : "The file may be damaged, or missing from the server.");
}

const ICONS: Record<string, string> = {
  "toc-btn": "list", "ann-list-btn": "mark", "settings-btn": "type", "epub-prev-btn": "back", "epub-next-btn": "chev",
};

export async function initEpubReader(bookData: Book): Promise<void> {
  const log = (msg: string) => console.log(`[epub] ${msg}`);
  const viewer = document.getElementById("epub-viewer")!;
  for (const [id, name] of Object.entries(ICONS)) document.getElementById(id)!.innerHTML = icon(name);

  startClock();
  state.toc = [];
  state.lastLocationEvent = null;
  state.currentCfi = "";
  state.bookId = bookData.id;
  state.totalPages = 0;
  state.locationsReady = false;
  state.spineWeights = null;
  state.prefs = loadPrefs();
  state.pageMode = { active: false, container: null, currentPage: 0, totalPageCount: 0, chapterIndex: 0, chapterHtml: "", columnWidth: 0 };
  loadAnnotations();
  // Theme the bars from the saved reading theme immediately, so they don't
  // flash the app theme's colours while the book loads.
  applyReaderChromeTheme();

  // Blob URLs are tied to the previous book's archive — revoke before reload,
  // otherwise every open leaks one object URL per image.
  releaseBlobUrls();

  if (state.book) { try { state.book.destroy(); } catch {} state.book = null; state.rendition = null; }

  const token = localStorage.getItem("bookworm_token") ?? "";
  const fileUrl = `/bookworm/api/reader/${bookData.id}/file?token=${encodeURIComponent(token)}`;
  log("Loading epub…");

  try { state.book = ePub(fileUrl, { openAs: "epub" }); } catch (e) { throw unreadable(e); }

  try {
    await Promise.race([state.book.ready,
      // epub.js announces a file it can't fetch and otherwise just never gets ready.
      new Promise((_, r) => state.book.on("openFailed", r)),
      new Promise((_,r) => setTimeout(() => r(new Error("timeout")), 20000))]);
    log("Book ready");
  } catch (e) { throw unreadable(e); }

  // Wait for fullscreen to settle
  await new Promise<void>(resolve => {
    if (document.fullscreenElement) { resolve(); return; }
    let done = false;
    const fin = () => { if (!done) { done = true; resolve(); } };
    document.addEventListener("fullscreenchange", fin, { once: true });
    setTimeout(fin, 500);
  });

  if (!viewer.isConnected) { state.book?.destroy(); state.book = null; return; } // left before it opened
  log(`Mode: ${state.prefs.readingMode}`);

  // ── Initialize based on reading mode ──
  if (state.prefs.readingMode === "pages") {
    await initCustomPaginated(bookData, log);
  } else {
    await initScrolledMode(bookData, log);
  }

  if (!viewer.isConnected) return;
  buildToc();
  generateLocations();

  // ── Settings controls (shared) ──
  document.getElementById("toc-btn")?.addEventListener("click", openToc);
  document.getElementById("ann-list-btn")?.addEventListener("click", openAnnList);
  document.getElementById("epub-go")?.addEventListener("click", () => openPanel("go-sheet"));
  document.querySelectorAll(".rsheet [data-close]").forEach(b =>
    b.addEventListener("click", () => { closeAllPanels(); hideAnnotationPicker(); }));
  document.getElementById("settings-btn")?.addEventListener("click", openSettings);
  document.getElementById("reader-overlay")?.addEventListener("click", () => {
    if (Date.now() - panelGuardAt < 500) return; // synthetic click right after the tap that opened a panel
    closeAllPanels(); hideAnnotationPicker();
  });

  // ── Colour picker → note sheet ──
  document.querySelectorAll(".ann-color-btn").forEach(btn =>
    btn.addEventListener("click", () => {
      if (!state.pendingCfi) return;
      state.pendingColor = (btn as HTMLElement).dataset.color!;
      document.getElementById("annotation-picker")?.classList.remove("visible");
      openCommentSheet();
    })
  );
  document.getElementById("ann-remove")?.addEventListener("click", () => {
    if (state.pendingCfi) {
      state.annotations = state.annotations.filter(a => a.cfi !== state.pendingCfi);
      saveAnnotations();
      try { state.rendition?.annotations.remove(state.pendingCfi, "highlight"); } catch {}
      if (state.pageMode.active) applyPagesAnnotations();
    }
    hideAnnotationPicker();
  });

  document.getElementById("ann-comment-save")?.addEventListener("click", () => {
    const note = (document.getElementById("ann-comment-input") as HTMLTextAreaElement)?.value.trim() ?? "";
    commitAnnotation(note);
  });
  // ── Attach picture to a highlight ──
  const imageInput = document.getElementById("ann-image-input") as HTMLInputElement | null;
  document.getElementById("ann-image-btn")?.addEventListener("click", () => {
    panelGuardAt = Date.now(); // the file dialog steals focus; don't let the
                               // resulting synthetic click close the sheet
    imageInput?.click();
  });
  imageInput?.addEventListener("change", async () => {
    const file = imageInput.files?.[0];
    imageInput.value = ""; // let the same file be picked again after removing
    if (!file) return;
    try {
      state.pendingImage = await compressImageFile(file);
      syncPendingImageUI();
    } catch (e) {
      problem(new Error("Couldn’t read that picture."));
      console.warn("[reader] image attach failed:", e);
    }
  });
  document.getElementById("ann-image-remove")?.addEventListener("click", () => {
    state.pendingImage = null;
    syncPendingImageUI();
  });

  document.getElementById("ann-comment-skip")?.addEventListener("click", () => {
    // On a highlight that's already there, leaving must not wipe its note.
    if (state.annotations.some(a => a.cfi === state.pendingCfi)) { closeAllPanels(); hideAnnotationPicker(); }
    else commitAnnotation("");
  });
  document.getElementById("ann-comment-remove")?.addEventListener("click", () => {
    state.annotations = state.annotations.filter(a => a.cfi !== state.pendingCfi);
    saveAnnotations();
    try { state.rendition?.annotations.remove(state.pendingCfi, "highlight"); } catch {}
    if (state.pageMode.active) applyPagesAnnotations();
    closeAllPanels(); hideAnnotationPicker();
  });

  // ── Go to ──
  const go = (form: string, input: string, share: (n: number) => number) =>
    document.getElementById(form)?.addEventListener("submit", e => {
      e.preventDefault();
      const el = document.getElementById(input) as HTMLInputElement;
      const n = parseFloat(el.value.replace("%", ""));
      if (isNaN(n)) return;
      el.blur();
      closeAllPanels();
      goTo(share(n));
    });
  go("go-pct", "epub-pct-input", n => n / 100);
  go("go-page", "epub-page-input", n => (n - 1) / Math.max(1, state.totalPages - 1));

  // ── Prev/Next for custom paginated ──
  if (state.pageMode.active) {
    document.getElementById("epub-prev-btn")?.addEventListener("click", () => customPagePrev());
    document.getElementById("epub-next-btn")?.addEventListener("click", () => customPageNext());
  }

  // ── Start UI hide timer ──
  showUI();

  // ── Auto-save + cleanup ──
  state.saveTimer = setInterval(() => saveProgress(bookData.id), 30_000);
  const onHide = () => { if (document.hidden) saveProgress(bookData.id); else startClock(); };
  document.addEventListener("visibilitychange", onHide);
  document.addEventListener("page:leave", () => {
    if (state.saveTimer) clearInterval(state.saveTimer);
    if (state.uiTimer) clearTimeout(state.uiTimer);
    if (pageSave) clearTimeout(pageSave);
    document.removeEventListener("visibilitychange", onHide);
    saveProgress(bookData.id);
    state.bookId = 0;
    try { state.book?.destroy(); } catch {}
    state.book = state.rendition = null;
    state.pageMode.active = false;
  }, { once: true });
}

// ─── Save progress ───────────────────────────────────────────────────────────

async function saveProgress(bookId: number): Promise<void> {
  if (!bookId || bookId !== state.bookId) return; // that book has been closed
  const pages = state.pageMode.active;
  if (!state.currentCfi && !pages) return;
  if (pages && !state.pageMode.totalPageCount) return; // not laid out yet, so nowhere in particular
  const { exact } = calcProgress(state.currentCfi, state.lastLocationEvent);
  // A place saved while scrolling used to win here, and then never moved again.
  const position = pages ? `chapter:${state.pageMode.chapterIndex}:page:${state.pageMode.currentPage}` : state.currentCfi;
  try {
    const saved = await progressApi.update(bookId, {
      position, percentage: exact, chapter: chapterName(), ...takeStretch(),
    });
    if (saved.finished) announceFinished(bookId);
  } catch {}
}

export function announceFinished(bookId: number): void {
  snack("You finished it. It’s on your Finished shelf.", {
    ms: 8000, action: "Undo", onAction: () => booksApi.updateShelf(bookId, "reading").catch(problem),
  });
}
