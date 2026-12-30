/**
 * Single source of truth for reading preferences.
 *
 * These are edited in two places, the text settings in a book and the Settings
 * page, both drawn by components/TypeControls.ts, and read by the reader itself.
 * Keeping the shape, defaults and storage key here stops those three drifting
 * apart (the reader previously inlined its defaults three separate times).
 */

import { getUsername } from "./auth";

export type ReaderTheme = "light" | "sepia" | "dark";
export type ReadingMode = "scroll" | "pages";
export type TextAlign = "left" | "justify";

export interface ReaderMargins {
  top: number;
  bottom: number;
  left: number;
  right: number;
}

export interface ReaderPrefs {
  theme: ReaderTheme;
  fontSize: number;
  margins: ReaderMargins;
  readingMode: ReadingMode;
  /** CSS font-family stack, or "" to keep the book's own fonts. */
  fontFamily: string;
  lineHeight: number;
  textAlign: TextAlign;
  /** Extra space between paragraphs, in em. */
  paragraphSpacing: number;
  /** A marker that moves along under the words. Not in PDFs. */
  pacer: boolean;
  /** Words a minute, or null to follow the target from Stats. */
  pacerWpm: number | null;
  pacerMark: "line" | "dot";
}

export const STORAGE_KEY = "bookworm_reader_prefs";

export const DEFAULT_MARGINS: ReaderMargins = { top: 8, bottom: 8, left: 24, right: 24 };

export const DEFAULT_PREFS: ReaderPrefs = {
  theme: "light",
  fontSize: 100,
  margins: { ...DEFAULT_MARGINS },
  readingMode: "scroll",
  fontFamily: "",          // "" = publisher's font
  lineHeight: 1.7,         // matches what the reader hardcoded before
  // Justified text on a narrow phone column produces big word gaps ("rivers"),
  // so left-aligned is the friendlier default.
  textAlign: "left",
  paragraphSpacing: 0.6,
  pacer: false,
  pacerWpm: null,
  pacerMark: "line",
};

export const PACER = { min: 100, max: 400, step: 5, start: 200 };

/** The target as the server last gave it, for reading without a connection. */
const targetKey = () => `bookworm_target_${getUsername() ?? ""}`;
export const knownTarget = (): number | null => Number(localStorage.getItem(targetKey())) || null;
export function keepTarget(wpm: number | null): void {
  if (wpm) localStorage.setItem(targetKey(), String(wpm)); else localStorage.removeItem(targetKey());
}
export const pacerSpeed = (p: ReaderPrefs): number =>
  Math.min(PACER.max, Math.max(PACER.min, p.pacerWpm ?? knownTarget() ?? PACER.start));

/** Font choices offered in the UI. Empty value = leave the book's own fonts. */
export const FONT_CHOICES: { label: string; value: string }[] = [
  { label: "The book’s own", value: "" },
  { label: "Serif", value: "Georgia, 'Times New Roman', serif" },
  { label: "Plain", value: "system-ui, -apple-system, 'Segoe UI', sans-serif" },
  { label: "Literata", value: "Literata, Georgia, serif" },
  { label: "Monospace", value: "ui-monospace, 'SF Mono', Menlo, monospace" },
  // A stack of letterforms that are hard to mix up, from whatever the device has.
  { label: "Easy to tell apart", value: "'OpenDyslexic', 'Comic Sans MS', Verdana, sans-serif" },
];

export function loadPrefs(): ReaderPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "");
    return {
      ...DEFAULT_PREFS,
      ...raw,
      // Nested object must merge, not replace — an older saved value may be
      // missing individual sides.
      margins: { ...DEFAULT_MARGINS, ...(raw?.margins ?? {}) },
    };
  } catch {
    return { ...DEFAULT_PREFS, margins: { ...DEFAULT_MARGINS } };
  }
}

export function savePrefs(prefs: ReaderPrefs): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  // Let an open reader pick up changes made on the Settings page.
  window.dispatchEvent(new CustomEvent("reader-prefs:changed", { detail: prefs }));
}

/** Paper colours, for the page itself and the preview in Settings. */
export const PAPER: Record<ReaderTheme, { bg: string; fg: string }> = {
  light: { bg: "#ffffff", fg: "#2c2c2c" },
  sepia: { bg: "#f4ecd8", fg: "#4a3728" },
  dark: { bg: "#0b0b0d", fg: "#cdcdcd" },
};

/** CSS shared by the reader and the settings preview, so they can't disagree. */
export function typographyCss(prefs: ReaderPrefs): string {
  const font = prefs.fontFamily ? `font-family: ${prefs.fontFamily} !important;` : "";
  return [
    font,
    `line-height: ${prefs.lineHeight} !important;`,
    `text-align: ${prefs.textAlign} !important;`,
    // Hyphenation makes justified text far less gappy; harmless when left-aligned.
    prefs.textAlign === "justify" ? "hyphens: auto; -webkit-hyphens: auto;" : "",
  ].filter(Boolean).join(" ");
}
