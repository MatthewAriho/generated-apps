import { analytics, auth, books, bookshelf, integrations, type BookshelfStatus, type Integrations } from "../api";
import { clearToken, getUsername } from "../auth";
import { $, ACT, closeLayer, doRow, esc, group, header, openSheet, press, problem, row, setView, snack, fact, when } from "../family";
import { navigate } from "../router";
import { APP_THEMES, getAppTheme, setAppTheme, type AppTheme } from "../theme";
import { loadPrefs, PAPER, typographyCss, type ReaderPrefs } from "../readerPrefs";
import { refreshTarget, resetType, typeRows } from "../components/TypeControls";
import { allHighlights } from "./Highlights";

const PREVIEW = "Reader, I married him. A quiet wedding we had: he and I, the parson and clerk, were alone present.";

let install: any = null;
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); install = e; });

const themeName = () => APP_THEMES.find((t) => t.id === getAppTheme())!.label;

export function drawSettings(): void {
  setView(`${header("Settings", "", { pushed: true })}<main class="body" id="body">
    <section class="paper"><div id="type-preview"><p>${PREVIEW}</p><p>“Mary, I have been married to Mr. Rochester this morning.”</p></div></section>
    <section class="group"><h2>Reading</h2>${typeRows(loadPrefs())}</section>
    ${group("", [doRow("Reset reading settings", "type-reset")])}
    ${group("App", [
      row("Theme", themeName(), "themes").replace('class="val"', 'class="val" id="theme-name"'),
      row("Book downloads", "Checking", "sources").replace('class="val"', 'class="val" id="sources-state"'),
      doRow("Export reading data", "export"),
      install ? doRow("Add to home screen", "install") : "",
      doRow("Update the app", "update")])}
    ${group("Account", [
      fact("Signed in as", getUsername() ?? ""),
      fact("Member since", "").replace('class="val"', 'class="val" id="since"'),
      doRow("Change password", "password"),
      `<button type="button" class="row do" data-act="logout" id="settings-logout-btn">Log out</button>`])}
  </main>`);
  preview(loadPrefs());
  auth.me().then((u) => {
    const el = $("#since");
    if (el) el.textContent = when(u.created_at).toLocaleDateString("en", { day: "numeric", month: "long", year: "numeric" });
  }).catch(() => {});
  checkSources();
  if (loadPrefs().pacer) refreshTarget();
}

// ── The sample, styled by the same rules as a book ──────────────────────────
function preview(p: ReaderPrefs): void {
  const el = $("#type-preview");
  if (!el) return;
  el.setAttribute("style", `${typographyCss(p)} font-size:${p.fontSize * 1.15}%; background:${PAPER[p.theme].bg}; color:${PAPER[p.theme].fg};
    padding-left:${p.margins.left}px; padding-right:${p.margins.right}px;`);
  if (!p.fontFamily) el.style.fontFamily = "Literata, Georgia, serif"; // stands in for whatever the book brings
  el.querySelectorAll("p").forEach((x, i) => { x.style.marginTop = i ? `${p.paragraphSpacing}em` : "0"; });
}
window.addEventListener("reader-prefs:changed", (e) => preview((e as CustomEvent).detail));
ACT["type-reset"] = () => { resetType(); snack("Reading settings are back to normal"); };

// ── Theme ───────────────────────────────────────────────────────────────────
ACT.themes = () => openSheet("Theme", `<div class="swatches" role="group" aria-label="Theme">${APP_THEMES.map((t) =>
  `<button type="button" data-act="theme" data-v="${t.id}" aria-pressed="${t.id === getAppTheme()}"><i data-theme="${t.id}"></i>${esc(t.label)}</button>`).join("")}</div>`);
ACT.theme = (el) => {
  setAppTheme(el.dataset.v as AppTheme);
  press(el);
  if ($("#theme-name")) $("#theme-name")!.textContent = themeName();
};

// ── Where books come from ───────────────────────────────────────────────────
let sources: { setup: Integrations; shelf: BookshelfStatus } | null = null;
async function checkSources(): Promise<void> {
  let text = "Couldn’t check";
  sources = null;
  try {
    const [setup, shelf] = await Promise.all([integrations(), bookshelf.status()]);
    sources = { setup, shelf };
    const on = Number(setup.prowlarr_configured) + Number(shelf.reachable);
    text = on === 2 ? "Set up" : on ? "Partly set up" : "Not set up";
  } catch { /* said in the row */ }
  const el = $("#sources-state");
  if (el) { el.textContent = text; el.classList.toggle("bad", text === "Not set up" || text === "Couldn’t check"); }
}
const link = (name: string, port: string) =>
  `<a class="row do" style="text-decoration:none" href="http://${esc(location.hostname)}:${esc(port)}" target="_blank" rel="noopener">${name}</a>`;
ACT.sources = () => {
  if (!sources) { checkSources(); return; }
  const { setup, shelf } = sources;
  openSheet("Book downloads", `
    ${group("Files to download, through Prowlarr", [fact("Connection", setup.prowlarr_configured ? "Set up" : "Not set up")],
      setup.prowlarr_configured ? `<p>${esc(setup.prowlarr_url)}</p>` : "<p>Set PROWLARR_URL and PROWLARR_API_KEY in the .env file on the server.</p>")}
    ${group("All books, through Bookshelf", [
      fact("Connection", shelf.reachable ? "Connected" : shelf.configured ? "Not answering" : "Not set up"),
      link("Open Bookshelf", setup.bookshelf_port)], shelf.reachable || !shelf.error ? "" : `<p>${esc(shelf.error)}</p>`)}
    ${group("Downloads, through qBittorrent", [link("Open qBittorrent", "8090")], "<p>These open only on your home network.</p>")}`);
};

// ── Account ─────────────────────────────────────────────────────────────────
ACT.logout = () => { clearToken(); navigate("/login"); };
ACT.password = () => {
  openSheet("Change password", `<form id="password">
    <input name="username" autocomplete="username" value="${esc(getUsername() ?? "")}" hidden />
    <label class="field">Current password<input type="password" name="current" autocomplete="current-password" required /></label>
    <label class="field">New password<input type="password" name="next" autocomplete="new-password" minlength="8" required /></label>
    <p class="note" role="alert">At least 8 characters.</p>
    <div class="btns"><button class="btn main">Change password</button></div></form>`);
  const form = $<HTMLFormElement>("#password")!;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = new FormData(form), note = $(".note", form)!;
    try {
      await auth.changePassword(String(data.get("current")), String(data.get("next")));
      await closeLayer();
      snack("Password changed");
    } catch (err) { note.textContent = (err as Error).message; note.classList.add("bad"); }
  };
};

// ── Copies and updates ──────────────────────────────────────────────────────
ACT.export = async () => {
  const done = snack("Gathering your reading data", { kind: "work" });
  try {
    const [library, overview, speed, genres, sessions] = await Promise.all([
      books.list(), analytics.overview(), analytics.speed(), analytics.genres(), analytics.sessions()]);
    const titles = new Map(library.map((b) => [b.id, b.title]));
    const highlights = allHighlights().map((g) => ({ book: titles.get(g.bookId) ?? null, ...g }));
    const url = URL.createObjectURL(new Blob([JSON.stringify(
      { exported_at: new Date().toISOString(), books: library, highlights, overview, speed, genres, sessions }, null, 2)], { type: "application/json" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: `bookworm-${new Date().toISOString().slice(0, 10)}.json` });
    a.click();
    URL.revokeObjectURL(url);
    done();
    snack("Reading data saved to your downloads");
  } catch (e) { problem(e, () => ACT.export(document.body, new Event("retry"))); }
};
ACT.install = async (el) => { install.prompt(); await install.userChoice; install = null; el.remove(); };

// Clearing the cache and removing the worker is the only sure way out of a stale
// copy from inside the app. The neighbours at this address keep theirs.
ACT.update = async () => {
  snack("Updating", { kind: "work" });
  try {
    navigator.serviceWorker?.controller?.postMessage("clear-cache");
    await Promise.all((await caches.keys()).filter((k) => k.startsWith("bookworm-")).map((k) => caches.delete(k)));
    const regs = await navigator.serviceWorker.getRegistrations();
    await Promise.all(regs.filter((r) => new URL(r.scope).pathname.startsWith("/bookworm")).map((r) => r.unregister()));
    location.replace(`/bookworm/?fresh=${Date.now()}#/library`);
  } catch { problem(new Error("Couldn’t update the app."), () => ACT.update(document.body, new Event("retry"))); }
};
