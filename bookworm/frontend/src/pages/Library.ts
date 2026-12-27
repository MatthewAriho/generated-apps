import { books as booksApi, type Book } from "../api";
import { $, ACT, button, closeLayer, empty, esc, failed, header, iconButton, loading, openSheet, plural, press, problem, setView, snack, worm } from "../family";
import { cover, onBookChange, openBook, percent, SHELVES, type Shelf } from "../components/Book";

type SortBy = "recent" | "title" | "author" | "progress";
const SORTS: [SortBy, string][] = [["recent", "Newest first"], ["title", "By title"], ["author", "By author"], ["progress", "Most read first"]];

let shelf: "all" | Shelf = "all";
let sortBy: SortBy = "recent";
let query: string | null = null; // null while the search box is closed
let all: Book[] | null = null;

export function drawLibrary(): void {
  query = null;
  onBookChange((id, book) => {
    all = (all ?? []).filter((b) => b.id !== id).concat(book ?? []);
    if ($("#library")) { drawBooks(); load(); } // the server picks what to keep reading
  });
  frame();
  load();
}

function frame(): void {
  setView(query === null
    ? header("Library", iconButton("search", "Search", "find-book") + iconButton("plus", "Add books", "add"))
    : `<header class="top band finding"><input class="find" id="find" type="search" aria-label="Search your library" placeholder="Title or author" />${iconButton("x", "Close search", "find-close")}</header>`);
  $("#view")!.insertAdjacentHTML("beforeend",
    `<main class="body" id="body"><div id="library" style="max-width:none">${all ? "" : loading()}</div></main><input type="file" id="files" accept=".epub,.pdf" multiple hidden />`);
  $<HTMLInputElement>("#files")!.onchange = addFiles;
  const find = $<HTMLInputElement>("#find");
  if (find) { find.oninput = () => { query = find.value; drawBooks(); }; find.focus(); }
  if (all) drawBooks();
}

async function load(): Promise<void> {
  try {
    all = await booksApi.list();
    if ($("#library")) drawBooks();
  } catch (e) {
    if (!$("#library")) return;
    if (all) problem(e, load); else $("#library")!.innerHTML = failed(e, "reload-library");
  }
}
ACT["reload-library"] = load;

function chosen(): Book[] {
  const q = (query ?? "").trim().toLowerCase();
  const list = (all ?? []).filter((b) =>
    (shelf === "all" || query !== null || (b.shelf_status ?? "backlog") === shelf)
    && (!q || b.title.toLowerCase().includes(q) || (b.author ?? "").toLowerCase().includes(q)));
  const by: Record<SortBy, (a: Book, b: Book) => number> = {
    recent: (a, b) => b.added_at.localeCompare(a.added_at),
    title: (a, b) => a.title.localeCompare(b.title),
    author: (a, b) => (a.author ?? "\uffff").localeCompare(b.author ?? "\uffff"),
    progress: (a, b) => (b.progress_percentage ?? 0) - (a.progress_percentage ?? 0),
  };
  return list.sort(by[sortBy]);
}

const tile = (b: Book) => `<button type="button" data-act="book" data-id="${b.id}" aria-label="${esc(b.title)}${b.author ? `, ${esc(b.author)}` : ""}">
  ${cover(b)}${b.shelf_status === "reading" && percent(b) ? `<span class="bar"><i style="width:${percent(b)}%"></i></span>` : ""}</button>`;

function now(b: Book): string {
  const pct = percent(b);
  return `<section class="band now" style="max-width:none"><button type="button" data-act="read" data-id="${b.id}">
    ${cover(b)}<span class="what"><h2>${esc(b.title)}</h2><span class="where">${esc(b.chapter ?? b.author ?? "")}</span>
    <span class="go">${pct ? "Keep reading" : "Start reading"}</span></span></button>${worm(pct)}</section>`;
}

function drawBooks(): void {
  const list = chosen(), current = all!.find((b) => b.keep_reading && b.shelf_status === "reading");
  const nothing = query !== null ? empty("No match", "Nothing in your library has that in its title or author.")
    : !all!.length ? empty("No books yet", "Add EPUB or PDF files, or find something new in Discover.", button("Add books", "add"))
    : empty(shelf === "read" ? "Nothing finished yet" : shelf === "reading" ? "Nothing on the go" : "Nothing waiting");
  // The band sits flush under the header, so the page's top padding goes.
  $("#body")!.style.paddingTop = query === null && current ? "0" : "";
  $("#library")!.innerHTML = `
    ${query === null && current ? now(current) : ""}
    ${query === null && all!.length ? `<div class="shelves"${current ? ' style="margin-top:0;top:0"' : ""}><div class="tabs" role="group" aria-label="Show">${
      ([["all", "All"], ["reading", "Reading"], ["backlog", "To read"], ["read", "Finished"]] as const).map(([v, t]) =>
        `<button type="button" data-act="show-shelf" data-v="${v}" aria-pressed="${v === shelf}">${t}</button>`).join("")}</div></div>` : ""}
    ${list.length ? `<div class="sorted"><span>${plural(list.length, "book")}</span><button type="button" data-act="sort">${SORTS.find(([v]) => v === sortBy)![1]}</button></div>
      <div class="grid">${list.map(tile).join("")}</div>` : nothing}`;
}

ACT["show-shelf"] = (el) => { shelf = el.dataset.v as typeof shelf; press(el); drawBooks(); };
ACT.book = (el) => openBook(all!.find((b) => b.id === Number(el.dataset.id))!);
ACT["find-book"] = () => { query = ""; frame(); };
ACT["find-close"] = () => { query = null; frame(); };
ACT.sort = () => openSheet("Sort books", `<section class="group"><div class="rows">${SORTS.map(([v, t]) =>
  `<button type="button" class="row" data-act="sort-by" data-v="${v}" aria-pressed="${v === sortBy}"><span class="name">${t}</span>${v === sortBy ? '<span class="val">Now</span>' : ""}</button>`).join("")}</div></section>`);
ACT["sort-by"] = async (el) => { sortBy = el.dataset.v as SortBy; await closeLayer(); drawBooks(); };

ACT.add = () => openSheet("Add books", `<section class="group"><div class="rows">
  <button type="button" class="row do" data-act="choose-files">Choose EPUB or PDF files</button>
  <button type="button" class="row do" data-act="scan">Check for downloaded books</button></div>
  <p>Downloads are also added by themselves every few minutes.</p></section>`);
ACT["choose-files"] = async () => { $("#files")!.click(); await closeLayer(); };
ACT.scan = async () => {
  await closeLayer();
  const done = snack("Checking for downloaded books", { kind: "work" });
  try {
    const res = await booksApi.scan();
    done();
    if (res.failed?.length) problem(new Error(`Couldn’t open ${res.failed.map((f) => f.file).join(", ")}.`));
    else snack(res.imported ? `${plural(res.imported, "book")} added` : "Nothing new to add");
    if (res.imported) load();
  } catch (e) { problem(e, () => ACT.scan(document.body, new Event("retry"))); }
};

async function addFiles(e: Event): Promise<void> {
  const input = e.target as HTMLInputElement, files = [...(input.files ?? [])];
  input.value = "";
  if (!files.length) return;
  snack(`Adding ${files.length === 1 ? files[0].name : plural(files.length, "book")}`, { kind: "work" });
  const bad: string[] = [];
  let last: Book | null = null, added = 0;
  for (const f of files) {
    try { last = await booksApi.upload(f); added++; } catch (err) { bad.push(`${f.name}: ${(err as Error).message}`); }
  }
  if (bad.length) problem(new Error(`Couldn’t add ${bad.join(" ")}`));
  else snack(added === 1 ? `${last!.title} added` : `${plural(added, "book")} added`);
  if (added) load();
}
