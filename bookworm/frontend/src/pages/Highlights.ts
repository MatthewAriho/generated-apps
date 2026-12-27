import { books as booksApi, type Book } from "../api";
import { $, ACT, button, empty, esc, header, iconButton, plural, press, setView } from "../family";
import { navigate } from "../router";
import { ANN_PREFIX, JUMP_CFI_KEY } from "../components/ReaderEpub";

// The reader keeps highlights in this browser, under ANN_PREFIX and the book's id.
interface Annotation { cfi: string; color: string; text: string; note: string; image?: string }
interface Group { bookId: number; book?: Book; annotations: Annotation[] }

const COLOURS = ["yellow", "green", "blue", "pink"];
let groups: Group[] = [];
let colour = "all";
let query: string | null = null;

export function allHighlights(): Group[] {
  const out: Group[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i)!;
    if (!key.startsWith(ANN_PREFIX)) continue;
    const bookId = Number(key.slice(ANN_PREFIX.length));
    try {
      const parsed = JSON.parse(localStorage.getItem(key) ?? "[]");
      const annotations = Array.isArray(parsed) ? parsed.filter((a) => a && typeof a.text === "string") : [];
      if (bookId && annotations.length) out.push({ bookId, annotations });
    } catch { /* not ours to read */ }
  }
  return out;
}

export async function drawHighlights(): Promise<void> {
  groups = allHighlights();
  colour = "all";
  query = null;
  frame();
  if (!groups.length) return;
  try {
    const byId = new Map((await booksApi.list()).map((b) => [b.id, b]));
    groups.forEach((g) => { g.book = byId.get(g.bookId); });
  } catch { /* the passages are here; only the titles are missing */ }
  if ($("#marks")) list();
}

function frame(): void {
  setView(`${query === null ? header("Highlights", groups.length ? iconButton("search", "Search", "find-mark") : "")
    : `<header class="top band finding"><input class="find" id="find" type="search" aria-label="Search highlights" placeholder="Words in a passage or note" />${iconButton("x", "Close search", "mark-close")}</header>`}
    <main class="body" id="body"><div id="marks" style="min-height:100%"></div></main>`);
  const find = $<HTMLInputElement>("#find");
  if (find) { find.oninput = () => { query = find.value; list(); }; find.focus(); }
  list();
}
ACT["find-mark"] = () => { query = ""; frame(); };
ACT["mark-close"] = () => { query = null; frame(); };
ACT.colour = (el) => { colour = el.dataset.v!; press(el); list(); };
ACT.library = () => navigate("/library");

function list(): void {
  const el = $("#marks")!;
  if (!groups.length) {
    el.innerHTML = empty("No highlights yet", "Hold a finger on some words while reading, then pick a colour.", button("Go to your library", "library"));
    return;
  }
  const q = (query ?? "").trim().toLowerCase();
  const visible = groups.map((g) => ({ ...g, annotations: g.annotations.filter((a) =>
    (colour === "all" || a.color === colour) && (!q || a.text.toLowerCase().includes(q) || (a.note ?? "").toLowerCase().includes(q))) }))
    .filter((g) => g.annotations.length);
  const used = COLOURS.filter((c) => groups.some((g) => g.annotations.some((a) => a.color === c)));
  el.innerHTML = (used.length > 1 ? `<div class="chips" role="group" aria-label="Colour">${["all", ...used].map((c) =>
      `<button type="button" data-act="colour" data-v="${c}" aria-pressed="${c === colour}">${c[0].toUpperCase()}${c.slice(1)}</button>`).join("")}</div>` : "")
    + (visible.length ? visible.map((g) => `<section><h2 class="title">${esc(g.book?.title ?? "A book no longer here")}</h2>
      <p class="pad muted">${esc(g.book?.author ? `${g.book.author}, ` : "")}${plural(g.annotations.length, "highlight")}</p>
      <div class="list">${g.annotations.map((a) => `<button type="button" class="item hl ${COLOURS.includes(a.color) ? a.color : ""}" data-act="passage" data-id="${g.bookId}" data-cfi="${esc(a.cfi)}">
        <div><q>${esc(a.text)}</q>${a.note ? `<p>${esc(a.note)}</p>` : ""}${a.image ? `<img src="${esc(a.image)}" alt="Your picture" loading="lazy" />` : ""}</div></button>`).join("")}</div></section>`).join("")
      + '<p class="pad muted" style="margin-top:20px;font-size:14px">Highlights are kept on this device only. Exporting your reading data in Settings includes them.</p>'
      : empty("No match", "Try other words or another colour."));
}
// The reader opens at this passage instead of where you left off.
ACT.passage = (el) => {
  try { sessionStorage.setItem(JUMP_CFI_KEY, el.dataset.cfi!); } catch { /* opens where you left off */ }
  navigate(`/reader/${el.dataset.id}`);
};
