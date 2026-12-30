/** The bars and sheets around a book follow its paper, not the app's theme:
 *  under Midnight, a sepia page used to sit between navy bars. */
import { $ } from "../family";
import { loadPrefs, type ReaderTheme } from "../readerPrefs";

export const READER_CHROME: Record<ReaderTheme, Record<string, string>> = {
  light: { "--bg": "#ffffff", "--surface": "#f1efec", "--ink": "#2c2c2c", "--muted": "#666260", "--line": "#dddad6",
           "--accent": "#34509e", "--on-accent": "#ffffff", "--viewer": "#ffffff" },
  sepia: { "--bg": "#f4ecd8", "--surface": "#e9dec4", "--ink": "#4a3728", "--muted": "#6a5744", "--line": "#d6c8a9",
           "--accent": "#8a4518", "--on-accent": "#ffffff", "--viewer": "#f4ecd8" },
  dark:  { "--bg": "#0b0b0d", "--surface": "#1a1a1d", "--ink": "#cdcdcd", "--muted": "#96969c", "--line": "#303035",
           "--accent": "#a6bbf7", "--on-accent": "#11141c", "--viewer": "#0b0b0d" },
};

export function applyReaderChrome(theme: ReaderTheme = loadPrefs().theme): void {
  const page = $("#reader-page");
  if (!page) return;
  for (const [name, value] of Object.entries(READER_CHROME[theme] ?? READER_CHROME.light)) page.style.setProperty(name, value);
  page.style.colorScheme = theme === "dark" ? "dark" : "light";
  // Text that sets no colour inherits <body>'s, already worked out from the app theme.
  page.style.color = "var(--ink)";
}

/** The bar under a book: back and forward, with the worm between them. */
export const readerFoot = (ids: string, extra = "") => `
  <footer class="reader-bar" id="reader-controls">
    <button type="button" class="ib" id="${ids}-prev-btn" aria-label="Back"></button>
    <button type="button" class="how-far" id="${ids}-go"><span id="reader-worm"></span><span id="reader-progress-text">0% read</span></button>
    ${extra}<button type="button" class="ib" id="${ids}-next-btn" aria-label="Forward"></button>
  </footer>`;
