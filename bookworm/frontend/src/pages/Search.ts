import { analytics, bookshelf, search, type BookshelfResult, type ReadingProfile, type SearchResult } from "../api";
import { $, ACT, button, empty, esc, facts, failed, header, iconButton, loading, openSheet, plural, press, problem, setView, snack, when } from "../family";
import { cover } from "../components/Book";

// Two sources: "files" downloads one particular file now (Prowlarr); "books" adds
// a title to be found and downloaded whenever a copy turns up (Bookshelf).
type Source = "files" | "books";
let source: Source = "files";
let profile: ReadingProfile | null = null;

export function drawDiscover(): void {
  setView(`${header("Discover")}
    <div class="band"><form class="ask"><input class="find" id="find" type="search" enterkeyhint="search" aria-label="Title or author" placeholder="Title or author" />
      ${iconButton("search", "Search", "").replace('type="button"', 'type="submit"')}</form>
      <div class="tabs" role="group" aria-label="Look for">
        <button type="button" data-act="source" data-v="files" aria-pressed="${source === "files"}">Files to download</button>
        <button type="button" data-act="source" data-v="books" aria-pressed="${source === "books"}">All books</button></div></div>
    <main class="body" id="body"><div id="found" style="min-height:100%"></div></main>`);
  $<HTMLFormElement>(".ask")!.onsubmit = (e) => { e.preventDefault(); $("#find")!.blur(); run(); };
  start();
}

ACT.source = (el) => {
  source = el.dataset.v as Source;
  press(el);
  if (words()) run(); else start();
};
const words = () => $<HTMLInputElement>("#find")?.value.trim() ?? "";

async function start(): Promise<void> {
  if (profile) suggestions();
  try { profile = await analytics.profile(); } catch { /* suggestions are a bonus */ }
  if ($("#found") && !words()) suggestions();
}

function suggestions(): void {
  const p = profile, queue = source === "books" ? `<div class="pad btns" style="margin-top:12px">${button("See what’s being downloaded", "queue", "")}</div>` : "";
  $("#found")!.innerHTML = queue + (p?.recommendations.length ? `<h2 class="title">Waiting in your library</h2><div class="list">${p.recommendations.map((r) =>
      `<button type="button" class="item" data-act="read" data-id="${r.book_id}">${cover({ ...r, id: r.book_id }, true)}<div><b>${esc(r.title)}</b><p>${esc(r.author ?? "")}</p><p>${esc(r.reason)}</p></div></button>`).join("")}</div>` : "")
    + (p?.search_suggestions.length ? `<h2 class="title">Search for more</h2><div class="chips">${p.search_suggestions.map((g) => `<button type="button" data-act="genre">${esc(g)}</button>`).join("")}</div>` : "")
    || empty(source === "files" ? "Find a file to download" : "Find any book",
      source === "files" ? "It shows up in your library when it’s finished." : "Add one and it’s downloaded as soon as a copy turns up.");
}
ACT.genre = (el) => { $<HTMLInputElement>("#find")!.value = el.textContent!; run(); };

let asked = 0;
async function run(): Promise<void> {
  const q = words(), me = ++asked, from = source;
  if (!q) return start();
  $("#found")!.innerHTML = loading();
  let html: string;
  try {
    html = from === "files" ? files((await search.prowlarr(q)).results) : catalogue((await bookshelf.search(q)).results);
  } catch (e) {
    const text = (e as Error).message.replace(/^(Prowlarr|Bookshelf) error:\s*/, "");
    html = failed(new Error(`${from === "files" ? "The file search (Prowlarr)" : "The book catalogue (Bookshelf)"} didn’t answer. ${text}`), "search-again");
  }
  if (me === asked && $("#found")) { $("#found")!.innerHTML = html; $("#body")!.scrollTop = 0; }
}
ACT["search-again"] = run;

const none = () => empty("No match", "Try fewer words, or just the author’s name.");
const size = (n: number) => n < 1048576 ? `${Math.max(1, Math.round(n / 1024))} KB` : n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(1)} GB`;

const files = (items: SearchResult[]) => !items?.length ? none() : `<div class="list">${items.map((r) => `<div class="item">
  <div><b>${esc(r.title)}</b><p>${esc(facts(r.size ? size(r.size) : "", r.seeders ? `${plural(r.seeders, "person", "people")} sharing` : "Nobody sharing right now", r.indexer,
    r.publish_date && when(r.publish_date).toLocaleDateString("en", { month: "short", year: "numeric" })))}</p></div>
  <button type="button" class="small" data-act="download" data-v="${esc(r.guid)}" data-from="${r.indexer_id ?? 0}">Get</button></div>`).join("")}</div>`;

const catalogue = (items: BookshelfResult[]) => !items?.length ? none() : `<div class="list">${items.slice(0, 25).map((r) => `<div class="item">
  ${cover({ title: r.title ?? "Untitled", author: r.author, cover_url: r.cover_url }, true).replace("<img ", '<img referrerpolicy="no-referrer" onerror="this.remove()" ')}
  <div><b>${r.hardcover_url ? `<a href="${esc(r.hardcover_url)}" target="_blank" rel="noopener noreferrer">${esc(r.title ?? "Untitled")}</a>` : esc(r.title ?? "Untitled")}</b>
    <p>${esc(facts(r.author ?? "Author not known", r.year, !!r.rating && `rated ${r.rating.toFixed(1)}`))}</p>${r.overview ? `<p class="clamp">${esc(r.overview)}</p>` : ""}</div>
  <button type="button" class="small" data-act="want" data-v="${esc(r.foreign_book_id ?? "")}" ${r.added || !r.foreign_book_id ? "disabled" : ""}>${r.added ? "Added" : "Add"}</button></div>`).join("")}</div>`;

async function press1(el: HTMLElement, doing: string, done: string, message: string, work: () => Promise<unknown>): Promise<void> {
  const b = el as HTMLButtonElement, was = b.textContent!;
  b.disabled = true;
  b.textContent = doing;
  try { await work(); b.textContent = done; snack(message); }
  catch (e) {
    b.disabled = false;
    b.textContent = was;
    problem(new Error((e as Error).message.replace(/^(Prowlarr|Bookshelf) error:\s*/, "")));
  }
}
ACT.download = (el) => press1(el, "Asking", "On its way", "Downloading. It’ll appear in your library.",
  () => search.download(el.dataset.v!, Number(el.dataset.from)));
ACT.want = (el) => press1(el, "Adding", "Added", "Added. It downloads when a copy turns up.", () => bookshelf.add(el.dataset.v!));

ACT.queue = async () => {
  openSheet("Being downloaded", `<div id="queue">${loading()}</div>`);
  let html: string;
  try {
    const { queue } = await bookshelf.queue();
    html = queue.length ? `<section class="group"><div class="rows">${queue.map((q) => `<div class="meter"><div><span>${esc(q.title ?? "Untitled")}</span><span>${q.progress}%</span></div>
      <span class="bar"><i style="width:${q.progress}%"></i></span>${q.error ? `<p class="note bad">${esc(q.error)}</p>` : ""}</div>`).join("")}</div></section>` : '<p class="note">Nothing right now.</p>';
  } catch (e) { html = `<p class="note bad">${esc((e as Error).message.replace(/^Bookshelf error:\s*/, "Bookshelf didn’t answer. "))}</p><div class="btns">${button("Close", "close", "")}</div>`; }
  if ($("#queue")) $("#queue")!.innerHTML = html;
};
