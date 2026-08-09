import ePub from "epubjs";
import type { Book } from "../api";
import { progress as progressApi } from "../api";
import { showToast } from "../pages/toast";
import {
  DEFAULT_MARGINS, DEFAULT_PREFS, loadPrefs as loadSharedPrefs,
  savePrefs as saveSharedPrefs, typographyCss,
  type ReaderPrefs, type ReaderMargins, type ReadingMode,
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
  sessionStart: Date;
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

const MARGIN_STEP = 4;
const MARGIN_MAX: ReaderMargins = { top: 80, bottom: 80, left: 120, right: 120 };
const UI_HIDE_DELAY = 3000;

const THEMES: Record<string, { bg: string; fg: string; containerBg: string }> = {
  light: { bg: "#ffffff", fg: "#2c2c2c", containerBg: "#e8e4df" },
  sepia: { bg: "#f4ecd8", fg: "#4a3728", containerBg: "#ddd0b8" },
  dark:  { bg: "#0b0b0d", fg: "#cdcdcd", containerBg: "#000000" },
};

// Colours for the reader's own chrome (top toolbar + bottom controls).
// These are keyed by the READER theme, not the app theme: the reading surface
// follows light/sepia/dark while the app shell follows midnight/ocean/etc, so
// driving the bars from the app theme left e.g. blue bars framing a black page.
// Applied as CSS custom properties on #reader-page, which every bar element
// sits inside — so `var(--text)` / `var(--surface-rgb)` in reader.css resolve to
// the reading theme within the reader and stay app-themed everywhere else.
const READER_CHROME: Record<string, {
  surfaceRgb: string; surface: string; card: string; text: string; muted: string; border: string;
}> = {
  light: { surfaceRgb: "232, 228, 223", surface: "#e8e4df", card: "#ffffff",
           text: "#2c2c2c", muted: "#6b6b6b", border: "rgba(0, 0, 0, 0.12)" },
  sepia: { surfaceRgb: "221, 208, 184", surface: "#ddd0b8", card: "#f4ecd8",
           text: "#4a3728", muted: "#7a6754", border: "rgba(74, 55, 40, 0.18)" },
  dark:  { surfaceRgb: "11, 11, 13",    surface: "#0b0b0d", card: "#1a1a1d",
           text: "#cdcdcd", muted: "#8a8a90", border: "rgba(255, 255, 255, 0.10)" },
};

const ANN_COLORS: Record<string, string> = {
  yellow: "rgba(255,210,0,0.45)",
  green:  "rgba(80,200,120,0.4)",
  blue:   "rgba(100,180,240,0.4)",
  pink:   "rgba(255,100,150,0.4)",
};

const ANN_BORDER: Record<string, string> = {
  yellow: "#ffd200", green: "#50c878", blue: "#64b4f0", pink: "#ff6496",
};

const state: EpubReaderState = {
  book: null, rendition: null, currentCfi: "", lastLocationEvent: null,
  sessionStart: new Date(), saveTimer: null, uiTimer: null,
  prefs: { ...DEFAULT_PREFS, margins: { ...DEFAULT_MARGINS } },
  annotations: [], pendingCfi: null, pendingColor: null, pendingText: "", pendingImage: null,
  bookId: 0, totalPages: 0, locationsReady: false, spineWeights: null, uiVisible: true,
  pageMode: { active: false, container: null, currentPage: 0, totalPageCount: 0, chapterIndex: 0, chapterHtml: "", columnWidth: 0 },
};

// ─── HTML ────────────────────────────────────────────────────────────────────

export function renderEpubReader(_bookData: Book): string {
  return `
    <div class="reader-epub-shell" id="epub-viewer"></div>

    <div class="reader-controls" id="reader-controls">
      <button class="reader-ctrl-btn" id="epub-prev-btn">&#8592;</button>
      <button class="reader-ctrl-btn" id="toc-btn" title="Contents">&#9776;</button>
      <div class="reader-page-info">
        <div class="epub-progress-row">
          <input class="epub-page-input" id="epub-pct-input" type="text" value="0%" title="Jump to %" />
          <span class="epub-page-sep">·</span>
          <input class="epub-page-input" id="epub-page-input" type="text" value="—" title="Jump to page" />
          <span class="epub-page-total" id="epub-page-total"></span>
        </div>
      </div>
      <button class="reader-ctrl-btn" id="ann-list-btn" title="Highlights &amp; Notes">&#128203;</button>
      <button class="reader-ctrl-btn" id="settings-btn" title="Settings">&#9881;</button>
      <button class="reader-ctrl-btn" id="epub-next-btn">&#8594;</button>
    </div>

    <!-- TOC Panel -->
    <div class="reader-toc-panel" id="toc-panel">
      <div class="reader-toc-header"><span>Contents</span><button id="toc-close">&#10005;</button></div>
      <div class="reader-toc-list" id="toc-list"></div>
    </div>
    <div class="reader-overlay" id="reader-overlay"></div>

    <!-- Settings Sheet -->
    <div class="reader-settings-sheet" id="settings-sheet">
      <div class="settings-handle"></div>
      <div class="settings-row">
        <span class="settings-label">Reading mode</span>
        <div class="theme-btns">
          <button class="mode-btn" data-mode="scroll">Scroll</button>
          <button class="mode-btn" data-mode="pages">Pages</button>
        </div>
      </div>
      <div class="settings-row">
        <span class="settings-label">Theme</span>
        <div class="theme-btns">
          <button class="theme-btn" data-theme="light">Light</button>
          <button class="theme-btn" data-theme="sepia">Sepia</button>
          <button class="theme-btn" data-theme="dark">Dark</button>
        </div>
      </div>
      <div class="settings-row">
        <span class="settings-label">Font size</span>
        <div class="settings-stepper">
          <button id="font-down">A&#8722;</button>
          <span id="font-size-label">100%</span>
          <button id="font-up">A+</button>
        </div>
      </div>
      <div class="settings-row settings-row-margins">
        <span class="settings-label">Margins (px)</span>
        <div class="margin-grid">
          <div class="margin-cell">
            <span class="margin-name">Top</span>
            <div class="settings-stepper margin-stepper">
              <button class="margin-step" data-side="top" data-dir="-1" aria-label="Decrease top margin">&#8722;</button>
              <input class="margin-input" id="margin-top" type="number" min="0" max="80" value="8" />
              <button class="margin-step" data-side="top" data-dir="1" aria-label="Increase top margin">+</button>
            </div>
          </div>
          <div class="margin-cell">
            <span class="margin-name">Bottom</span>
            <div class="settings-stepper margin-stepper">
              <button class="margin-step" data-side="bottom" data-dir="-1" aria-label="Decrease bottom margin">&#8722;</button>
              <input class="margin-input" id="margin-bottom" type="number" min="0" max="80" value="8" />
              <button class="margin-step" data-side="bottom" data-dir="1" aria-label="Increase bottom margin">+</button>
            </div>
          </div>
          <div class="margin-cell">
            <span class="margin-name">Left</span>
            <div class="settings-stepper margin-stepper">
              <button class="margin-step" data-side="left" data-dir="-1" aria-label="Decrease left margin">&#8722;</button>
              <input class="margin-input" id="margin-left" type="number" min="0" max="120" value="24" />
              <button class="margin-step" data-side="left" data-dir="1" aria-label="Increase left margin">+</button>
            </div>
          </div>
          <div class="margin-cell">
            <span class="margin-name">Right</span>
            <div class="settings-stepper margin-stepper">
              <button class="margin-step" data-side="right" data-dir="-1" aria-label="Decrease right margin">&#8722;</button>
              <input class="margin-input" id="margin-right" type="number" min="0" max="120" value="24" />
              <button class="margin-step" data-side="right" data-dir="1" aria-label="Increase right margin">+</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Highlight Colour Picker -->
    <div class="annotation-picker" id="annotation-picker">
      <span class="ann-picker-label">Highlight</span>
      <button class="ann-color-btn" data-color="yellow" style="background:#ffd200"></button>
      <button class="ann-color-btn" data-color="green"  style="background:#50c878"></button>
      <button class="ann-color-btn" data-color="blue"   style="background:#64b4f0"></button>
      <button class="ann-color-btn" data-color="pink"   style="background:#ff6496"></button>
      <button class="ann-remove-btn" id="ann-remove" title="Remove">&#10005;</button>
    </div>

    <!-- Note Sheet (after picking colour) -->
    <div class="ann-comment-sheet" id="ann-comment-sheet">
      <div class="settings-handle"></div>
      <div class="ann-comment-selected" id="ann-comment-selected"></div>
      <textarea class="ann-comment-input" id="ann-comment-input" placeholder="Add a note… (optional)" rows="3"></textarea>
      <div class="ann-image-row">
        <button class="ann-image-btn" id="ann-image-btn" type="button">📷 Attach picture</button>
        <input type="file" id="ann-image-input" accept="image/*" style="display:none" />
        <div class="ann-image-preview" id="ann-image-preview" hidden>
          <img id="ann-image-thumb" alt="Attached picture" />
          <button class="ann-image-remove" id="ann-image-remove" type="button" title="Remove picture">&#10005;</button>
        </div>
      </div>
      <div class="ann-comment-actions">
        <button class="ann-comment-skip" id="ann-comment-skip">Skip</button>
        <button class="ann-comment-save" id="ann-comment-save">Save note</button>
      </div>
    </div>

    <!-- Annotations List Panel -->
    <div class="reader-toc-panel" id="ann-list-panel">
      <div class="reader-toc-header"><span>Highlights &amp; Notes</span><button id="ann-list-close">&#10005;</button></div>
      <div class="reader-toc-list" id="ann-list"></div>
    </div>
  `;
}

// ─── Prefs ───────────────────────────────────────────────────────────────────

function loadPrefs(): ReaderPrefs {
  return loadSharedPrefs();
}
function savePrefs() {
  saveSharedPrefs(state.prefs);
}

// ─── epub.js theme ───────────────────────────────────────────────────────────
// Registered on the rendition BEFORE display() so epub.js measures each
// section WITH the theme applied. (Previously we injected a <style> into each
// iframe on the "rendered" event — that reflowed content AFTER epub.js had
// measured it, corrupting the manager's height/position map and causing the
// blank-pages-then-jump behaviour.)

function themeRules() {
  const { theme, margins } = state.prefs;
  const t = THEMES[theme];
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
  const t = THEMES[state.prefs.theme];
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
  const t = THEMES[state.prefs.theme];
  const container = document.getElementById("epub-viewer");
  if (container) container.style.background = t.containerBg;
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
  const t = THEMES[theme];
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
  if (container) container.style.background = t.containerBg;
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
  const t = THEMES[state.prefs.theme];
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

function syncSettingsUI() {
  const { theme, fontSize, margins, readingMode } = state.prefs;
  const fl = document.getElementById("font-size-label");
  if (fl) fl.textContent = `${fontSize}%`;
  document.querySelectorAll(".theme-btn").forEach(b =>
    (b as HTMLElement).classList.toggle("active", (b as HTMLElement).dataset.theme === theme)
  );
  document.querySelectorAll(".mode-btn").forEach(b =>
    (b as HTMLElement).classList.toggle("active", (b as HTMLElement).dataset.mode === readingMode)
  );
  (["top","bottom","left","right"] as (keyof ReaderMargins)[]).forEach(s => {
    const el = document.getElementById(`margin-${s}`) as HTMLInputElement;
    if (el) el.value = String(margins[s]);
  });
}

// The Settings page edits the same stored prefs; adopt them without a reload.
window.addEventListener("reader-prefs:changed", (e) => {
  const next = (e as CustomEvent).detail as ReaderPrefs | undefined;
  if (!next || (!state.rendition && !state.pageMode.active)) return;
  state.prefs = { ...state.prefs, ...next };
  applyPrefs();
});

function applyReaderChromeTheme() {
  const page = document.getElementById("reader-page");
  if (!page) return;
  const c = READER_CHROME[state.prefs.theme] ?? READER_CHROME.light;
  page.style.setProperty("--surface-rgb", c.surfaceRgb);
  // --card drives the control buttons and --surface the TOC/settings panels;
  // without these the bottom bar kept app-theme navy buttons on a sepia bar.
  page.style.setProperty("--surface", c.surface);
  page.style.setProperty("--card", c.card);
  page.style.setProperty("--text", c.text);
  page.style.setProperty("--muted", c.muted);
  page.style.setProperty("--border", c.border);
  // Elements that don't declare `color` inherit it down from <body>, which was
  // resolved against the APP theme — overriding the --text custom property
  // alone wouldn't reach them. Setting colour here reseeds inheritance for the
  // whole reader subtree (otherwise a light reading theme under a dark app
  // theme renders light text on a light bar).
  page.style.color = c.text;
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
  syncSettingsUI();
  savePrefs();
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

function calcProgress(_cfi: string, locationEvent: any): { pct: number; page: number | null } {
  let progress: number;

  if (state.pageMode.active) {
    // Custom paginated mode — our own page tracking
    const pm = state.pageMode;
    const chapterFraction = pm.totalPageCount > 0 ? pm.currentPage / pm.totalPageCount : 0;
    progress = chapterProgress(pm.chapterIndex, chapterFraction);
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
    progress = useLocations ? pct_event : spineProgress;
  }

  const pct = Math.min(100, Math.round(progress * 100));
  const page = state.totalPages > 0
    ? Math.max(1, Math.min(state.totalPages, Math.round(progress * state.totalPages) + 1))
    : null;
  return { pct, page };
}

function updateProgressDisplay(pct: number, page: number | null) {
  const pctEl = document.getElementById("epub-pct-input") as HTMLInputElement;
  if (pctEl && document.activeElement !== pctEl) pctEl.value = `${pct}%`;

  const pgEl = document.getElementById("epub-page-input") as HTMLInputElement;
  if (pgEl && document.activeElement !== pgEl)
    pgEl.value = page != null ? String(page) : String(Math.max(1, Math.round(pct / 100 * Math.max(1, state.totalPages))));

  const totalEl = document.getElementById("epub-page-total");
  if (totalEl) totalEl.textContent = state.totalPages > 0 ? `/ ${state.totalPages}` : "";

  const bar = document.getElementById("reader-progress-fill");
  if (bar) (bar as HTMLElement).style.width = `${pct}%`;
  const txt = document.getElementById("reader-progress-text");
  if (txt) txt.textContent = `${pct}%`;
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

function loadAnnotations() {
  try { state.annotations = JSON.parse(localStorage.getItem(`bookworm_ann_${state.bookId}`) ?? "[]"); }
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
    localStorage.setItem(`bookworm_ann_${state.bookId}`, JSON.stringify(state.annotations));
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
// created here gets a pseudo-CFI "pages:<chapterIndex>:<occurrence>" and is
// re-anchored by finding the nth occurrence of its stored text. Annotations
// created in scroll mode (real CFIs) are mapped by extracting the spine index
// from the CFI's cfiBase and matching their stored text (occurrence 0).
// Limitation: pages-created highlights are not visible in scroll mode, since
// a text anchor can't be converted back to a real CFI.

function annotationChapterIndex(ann: Annotation): number | null {
  const pm = ann.cfi.match(/^pages:(\d+):(\d+)$/);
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
  const pm = ann.cfi.match(/^pages:(\d+):(\d+)$/);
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

  state.pendingCfi = `pages:${state.pageMode.chapterIndex}:${occ}`;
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
    if (btn) btn.textContent = "📷 Replace picture";
  } else {
    thumb.removeAttribute("src");
    wrap.hidden = true;
    if (btn) btn.textContent = "📷 Attach picture";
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
  state.uiVisible = true;
  document.getElementById("reader-toolbar")?.classList.remove("ui-hidden");
  document.getElementById("reader-controls")?.classList.remove("ui-hidden");
  resetUiTimer();
}

function hideUI() {
  if (document.getElementById("toc-panel")?.classList.contains("open")) return;
  if (document.getElementById("ann-list-panel")?.classList.contains("open")) return;
  if (document.getElementById("settings-sheet")?.classList.contains("open")) return;
  if (document.getElementById("ann-comment-sheet")?.classList.contains("open")) return;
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
  ["toc-panel","ann-list-panel"].forEach(id => document.getElementById(id)?.classList.remove("open"));
  ["settings-sheet","ann-comment-sheet"].forEach(id => document.getElementById(id)?.classList.remove("open"));
  document.getElementById("reader-overlay")?.classList.remove("visible");
}
function openToc() {
  panelGuardAt = Date.now();
  closeAllPanels(); showUI();
  document.getElementById("toc-panel")?.classList.add("open");
  document.getElementById("reader-overlay")?.classList.add("visible");
}
function openSettings() {
  panelGuardAt = Date.now();
  closeAllPanels(); showUI(); syncSettingsUI();
  document.getElementById("settings-sheet")?.classList.add("open");
  document.getElementById("reader-overlay")?.classList.add("visible");
}
function openAnnList() {
  panelGuardAt = Date.now();
  closeAllPanels(); showUI(); renderAnnList();
  document.getElementById("ann-list-panel")?.classList.add("open");
  document.getElementById("reader-overlay")?.classList.add("visible");
}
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
  document.getElementById("ann-comment-sheet")?.classList.add("open");
  document.getElementById("reader-overlay")?.classList.add("visible");
  setTimeout(() => input?.focus(), 250);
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
    showToast(image
      ? "Couldn't save — storage full. Try removing the picture."
      : "Couldn't save highlight — storage full.", "error");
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
    list.innerHTML = `<div class="ann-list-empty">No highlights yet.<br>Select text in the book to add one.</div>`;
    return;
  }
  list.innerHTML = "";
  [...state.annotations].reverse().forEach(ann => {
    const item = document.createElement("div");
    item.className = "ann-list-item";
    item.innerHTML = `
      <div class="ann-list-row">
        <span class="ann-list-dot" style="background:${ANN_COLORS[ann.color]};border:2px solid ${ANN_BORDER[ann.color] ?? "#999"}"></span>
        <span class="ann-list-text">${ann.text ? escHtml(ann.text.slice(0,100)) + (ann.text.length>100?"…":"") : "<em style='opacity:.5'>No text captured</em>"}</span>
        <button class="ann-list-delete" data-cfi="${escAttr(ann.cfi)}">&#10005;</button>
      </div>
      ${ann.note ? `<div class="ann-list-note">"${escHtml(ann.note)}"</div>` : ""}
      ${ann.image ? `<img class="ann-list-image" src="${escAttr(ann.image)}" alt="Attached picture" />` : ""}
      <div class="ann-list-meta">
        <button class="ann-list-jump" data-cfi="${escAttr(ann.cfi)}">Jump to page</button>
        <button class="ann-list-edit" data-cfi="${escAttr(ann.cfi)}">Edit note</button>
      </div>`;
    list.appendChild(item);
  });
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
      document.getElementById("ann-list-panel")?.classList.remove("open");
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
    if (!list || !toc.length) return;
    list.innerHTML = "";
    function renderItems(items: any[], depth = 0) {
      items.forEach((item: any) => {
        const btn = document.createElement("button");
        btn.className = "toc-item";
        btn.style.paddingLeft = `${1 + depth * 1.25}rem`;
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

  const t = THEMES[state.prefs.theme];
  container.style.background = t.containerBg;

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
    const pm = jumpCfi.match(/^pages:(\d+):\d+$/);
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
async function loadChapter(index: number, log?: (msg: string) => void, initialPage = 0) {
  const spineItems = state.book.spine?.spineItems ?? [];
  if (index < 0 || index >= spineItems.length) return;

  state.pageMode.chapterIndex = index;
  const section = spineItems[index];

  log?.(`Loading chapter ${index + 1}/${spineItems.length}...`);

  try {
    const contents = await section.load(state.book.load.bind(state.book));
    const serializer = new XMLSerializer();
    const html = serializer.serializeToString(contents);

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
          setCustomPage(initialPage < 0 ? last : Math.min(initialPage, last));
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
}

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

function navigateToTocItem(href: string) {
  if (!state.book) return;

  // Find which spine section this href belongs to
  const spineItems = state.book.spine?.spineItems ?? [];
  const cleanHref = href.split("#")[0];

  for (let i = 0; i < spineItems.length; i++) {
    const sectionHref = spineItems[i].href;
    if (sectionHref === cleanHref || sectionHref.endsWith(cleanHref) || cleanHref.endsWith(sectionHref)) {
      if (state.pageMode.active) {
        loadChapter(i);
      } else {
        state.rendition?.display(href);
      }
      return;
    }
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
  } catch (e) { log(`ERROR: ${e}`); return; }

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
    if (!jumpCfi) { log(`ERROR: ${e}`); return; }
    log(`jump target failed (${e}) — falling back to saved position`);
    state.currentCfi = savedTarget?.startsWith("epubcfi(") ? savedTarget : "";
    try {
      await tryDisplay(savedTarget);
      log("SUCCESS (fallback)");
    } catch (e2) { log(`ERROR: ${e2}`); return; }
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
  document.addEventListener("page:mounted", cleanup, { once: true });
}

// ═══════════════════════════════════════════════════════════════════════════════
// ─── Init (entry point) ─────────────────────────────────────────────────────
// ═══════════════════════════════════════════════════════════════════════════════

export async function initEpubReader(bookData: Book, onStatus?: (msg: string) => void): Promise<void> {
  const log = (msg: string) => { console.log(`[epub] ${msg}`); onStatus?.(msg); };

  state.sessionStart = new Date();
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

  try { state.book = ePub(fileUrl, { openAs: "epub" }); } catch (e) { log(`ERROR: ${e}`); return; }

  try {
    await Promise.race([state.book.ready,
      new Promise((_,r) => setTimeout(() => r(new Error("timeout")), 20000))]);
    log("Book ready");
  } catch (e) { log(`ERROR: ${e}`); return; }

  // Wait for fullscreen to settle
  await new Promise<void>(resolve => {
    if (document.fullscreenElement) { resolve(); return; }
    let done = false;
    const fin = () => { if (!done) { done = true; resolve(); } };
    document.addEventListener("fullscreenchange", fin, { once: true });
    setTimeout(fin, 500);
  });

  log(`Mode: ${state.prefs.readingMode}`);

  // ── Initialize based on reading mode ──
  if (state.prefs.readingMode === "pages") {
    await initCustomPaginated(bookData, log);
  } else {
    await initScrolledMode(bookData, log);
  }

  buildToc();
  generateLocations();

  // ── Settings controls (shared) ──
  document.getElementById("toc-btn")?.addEventListener("click", openToc);
  document.getElementById("toc-close")?.addEventListener("click", closeAllPanels);
  document.getElementById("ann-list-btn")?.addEventListener("click", openAnnList);
  document.getElementById("ann-list-close")?.addEventListener("click", closeAllPanels);
  document.getElementById("settings-btn")?.addEventListener("click", openSettings);
  document.getElementById("reader-overlay")?.addEventListener("click", () => {
    if (Date.now() - panelGuardAt < 500) return; // synthetic click right after the tap that opened a panel
    closeAllPanels(); hideAnnotationPicker();
  });

  // ── Reading mode toggle ──
  document.querySelectorAll(".mode-btn").forEach(btn =>
    btn.addEventListener("click", () => {
      const newMode = (btn as HTMLElement).dataset.mode as ReadingMode;
      if (newMode === state.prefs.readingMode) return;
      state.prefs.readingMode = newMode;
      savePrefs();
      // Save progress before switching
      saveProgress(bookData.id).then(() => {
        // Full reload of reader with new mode
        window.location.reload();
      });
    })
  );

  // ── Theme ──
  document.querySelectorAll(".theme-btn").forEach(btn =>
    btn.addEventListener("click", () => {
      state.prefs.theme = (btn as HTMLElement).dataset.theme as any;
      applyPrefs();
    })
  );

  // ── Font size ──
  document.getElementById("font-up")?.addEventListener("click", () => { state.prefs.fontSize = Math.min(state.prefs.fontSize + 10, 200); applyPrefs(); });
  document.getElementById("font-down")?.addEventListener("click", () => { state.prefs.fontSize = Math.max(state.prefs.fontSize - 10, 60); applyPrefs(); });

  // ── Margins ──
  const setMargin = (side: keyof ReaderMargins, val: number) => {
    const clamped = Math.max(0, Math.min(MARGIN_MAX[side], val));
    state.prefs.margins[side] = clamped;
    const input = document.getElementById(`margin-${side}`) as HTMLInputElement | null;
    if (input) input.value = String(clamped);
    applyPrefs();
  };
  (["top","bottom","left","right"] as (keyof ReaderMargins)[]).forEach(side => {
    const input = document.getElementById(`margin-${side}`) as HTMLInputElement;
    input?.addEventListener("change", () => setMargin(side, parseInt(input.value,10) || 0));
  });
  document.querySelectorAll<HTMLElement>(".margin-step").forEach(btn => {
    btn.addEventListener("click", () => {
      const side = btn.dataset.side as keyof ReaderMargins;
      const dir = Number(btn.dataset.dir);
      setMargin(side, state.prefs.margins[side] + dir * MARGIN_STEP);
    });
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
      showToast("Couldn't read that image", "error");
      console.warn("[reader] image attach failed:", e);
    }
  });
  document.getElementById("ann-image-remove")?.addEventListener("click", () => {
    state.pendingImage = null;
    syncPendingImageUI();
  });

  document.getElementById("ann-comment-skip")?.addEventListener("click", () => commitAnnotation(""));

  // ── Progress inputs ──
  const pctInput = document.getElementById("epub-pct-input") as HTMLInputElement;
  pctInput?.addEventListener("focus", () => pctInput.select());
  pctInput?.addEventListener("keydown", e => {
    if (e.key !== "Enter") return;
    pctInput.blur();
    const pct = parseFloat(pctInput.value.replace("%","").trim());
    if (!isNaN(pct) && pct >= 0 && pct <= 100) {
      if (state.pageMode.active) {
        // Jump to approximate chapter in custom mode (length-weighted when
        // locations are ready, equal spine split otherwise)
        const spineItems = state.book.spine?.spineItems ?? [];
        let targetChapter = Math.floor((pct / 100) * spineItems.length);
        const w = state.spineWeights;
        if (w) {
          const targetLoc = (pct / 100) * w.total;
          targetChapter = 0;
          for (let i = 0; i < w.cum.length; i++) if (w.cum[i] <= targetLoc) targetChapter = i;
        }
        loadChapter(Math.min(targetChapter, spineItems.length - 1));
      } else if (state.locationsReady) {
        const cfi = state.book.locations.cfiFromPercentage(pct / 100);
        if (cfi) state.rendition?.display(cfi);
      } else {
        const numSections = (state.book?.spine?.spineItems ?? []).length;
        const targetSection = Math.floor((pct / 100) * numSections);
        const section = state.book?.spine?.spineItems[targetSection];
        if (section) state.rendition?.display(section.href);
      }
    }
  });
  pctInput?.addEventListener("blur", () => {
    const { pct } = calcProgress(state.currentCfi, state.lastLocationEvent);
    pctInput.value = `${pct}%`;
  });

  const pageInput = document.getElementById("epub-page-input") as HTMLInputElement;
  pageInput?.addEventListener("focus", () => pageInput.select());
  pageInput?.addEventListener("keydown", e => {
    if (e.key !== "Enter") return;
    pageInput.blur();
    const page = parseInt(pageInput.value.trim(), 10);
    if (isNaN(page)) return;
    if (state.pageMode.active) {
      // In custom mode, page input navigates within current chapter
      setCustomPage(page - 1);
    } else if (state.locationsReady && state.totalPages > 0) {
      const pct = Math.min(1, Math.max(0, (page - 1) / (state.totalPages - 1)));
      const cfi = state.book.locations.cfiFromPercentage(pct);
      if (cfi) state.rendition?.display(cfi);
    }
  });
  pageInput?.addEventListener("blur", () => {
    const { page } = calcProgress(state.currentCfi, state.lastLocationEvent);
    pageInput.value = page != null ? String(page) : "…";
  });

  // ── Prev/Next for custom paginated ──
  if (state.pageMode.active) {
    document.getElementById("epub-prev-btn")?.addEventListener("click", () => customPagePrev());
    document.getElementById("epub-next-btn")?.addEventListener("click", () => customPageNext());
  }

  // ── Start UI hide timer ──
  showUI();
  syncSettingsUI();

  // ── Auto-save + cleanup ──
  state.saveTimer = setInterval(() => saveProgress(bookData.id), 30_000);
  const masterCleanup = () => {
    if (state.saveTimer) clearInterval(state.saveTimer);
    if (state.uiTimer) clearTimeout(state.uiTimer);
    saveProgress(bookData.id);
    try { state.book?.destroy(); } catch {}
    document.removeEventListener("page:mounted", masterCleanup);
  };
  document.addEventListener("page:mounted", masterCleanup, { once: true });
}

// ─── Save progress ───────────────────────────────────────────────────────────

async function saveProgress(bookId: number): Promise<void> {
  if (!state.currentCfi && !state.pageMode.active) return;
  const now = new Date();
  const { pct } = calcProgress(state.currentCfi, state.lastLocationEvent);
  const position = state.currentCfi || `chapter:${state.pageMode.chapterIndex}:page:${state.pageMode.currentPage}`;
  try {
    await progressApi.update(bookId, position, pct, 0, 0,
      state.sessionStart.toISOString(), now.toISOString());
    state.sessionStart = now;
  } catch {}
}
