import { books as booksApi, type Book } from "../api";
import { navigate } from "../router";
import { showToast } from "./toast";
import { JUMP_CFI_KEY } from "../components/ReaderEpub";

// Highlights are written by the reader into localStorage under
// `bookworm_ann_<bookId>` (see ReaderEpub.ts saveAnnotations). They are
// device-local — there is no server store for private annotations yet, only
// SharedHighlight for the social feed. This page reads that same store so it
// works with the data that already exists, without opening each book.
const ANN_PREFIX = "bookworm_ann_";

interface Annotation {
  cfi: string;
  color: string;
  text: string;
  note: string;
  image?: string;
}

interface BookHighlights {
  bookId: number;
  book?: Book;
  annotations: Annotation[];
}

const COLOR_SWATCH: Record<string, string> = {
  yellow: "#ffd200",
  green: "#50c878",
  blue: "#64b4f0",
  pink: "#ff6496",
};

let groups: BookHighlights[] = [];
let filterColor: string | "all" = "all";
let query = "";

function readAllHighlights(): BookHighlights[] {
  const out: BookHighlights[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (!key || !key.startsWith(ANN_PREFIX)) continue;
    const bookId = Number(key.slice(ANN_PREFIX.length));
    if (!bookId) continue;
    let annotations: Annotation[] = [];
    try {
      const parsed = JSON.parse(localStorage.getItem(key) ?? "[]");
      if (Array.isArray(parsed)) annotations = parsed.filter(a => a && typeof a.text === "string");
    } catch {}
    if (annotations.length) out.push({ bookId, annotations });
  }
  return out;
}

export function renderHighlights(): string {
  return `
    <div class="page-header">
      <div>
        <h1 class="page-title">Highlights</h1>
        <p class="page-subtitle">Every passage you've marked, without opening the book</p>
      </div>
    </div>

    <div class="library-toolbar">
      <input class="input library-search" id="hl-search" type="search" placeholder="Search highlights and notes…" />
      <select class="input library-sort" id="hl-color">
        <option value="all">All colours</option>
        <option value="yellow">Yellow</option>
        <option value="green">Green</option>
        <option value="blue">Blue</option>
        <option value="pink">Pink</option>
      </select>
    </div>

    <div id="hl-container">
      <div class="loading-center"><div class="spinner"></div></div>
    </div>
  `;
}

function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] as string));
}

function matches(a: Annotation): boolean {
  if (filterColor !== "all" && a.color !== filterColor) return false;
  if (!query) return true;
  const q = query.toLowerCase();
  return a.text.toLowerCase().includes(q) || (a.note ?? "").toLowerCase().includes(q);
}

function renderGroups(): void {
  const el = document.getElementById("hl-container");
  if (!el) return;

  const visible = groups
    .map(g => ({ ...g, annotations: g.annotations.filter(matches) }))
    .filter(g => g.annotations.length > 0);

  const total = visible.reduce((n, g) => n + g.annotations.length, 0);

  if (!groups.length) {
    el.innerHTML = `
      <div class="hl-empty">
        <h3>No highlights yet</h3>
        <p>Select text while reading and pick a colour — it'll show up here.</p>
        <button class="btn btn-secondary" id="hl-to-library">Go to Library</button>
      </div>`;
    document.getElementById("hl-to-library")?.addEventListener("click", () => navigate("/library"));
    return;
  }

  if (!total) {
    el.innerHTML = `<div class="hl-empty"><h3>No matches</h3><p>Try a different search or colour.</p></div>`;
    return;
  }

  el.innerHTML = visible.map(g => {
    const title = g.book?.title ?? `Book #${g.bookId}`;
    const author = g.book?.author ? `<span class="hl-book-author">${escapeHtml(g.book.author)}</span>` : "";
    const items = g.annotations.map(a => `
      <li class="hl-item" data-book="${g.bookId}" data-cfi="${escapeHtml(a.cfi)}">
        <span class="hl-swatch" style="background:${COLOR_SWATCH[a.color] ?? COLOR_SWATCH.yellow}"></span>
        <div class="hl-body">
          <blockquote class="hl-text">${escapeHtml(a.text)}</blockquote>
          ${a.note ? `<p class="hl-note">${escapeHtml(a.note)}</p>` : ""}
          ${a.image ? `<img class="hl-image" src="${escapeHtml(a.image)}" alt="Attached picture" loading="lazy" />` : ""}
        </div>
      </li>`).join("");
    return `
      <section class="hl-group">
        <header class="hl-group-header">
          <div>
            <h3 class="hl-book-title">${escapeHtml(title)}</h3>
            ${author}
          </div>
          <span class="hl-count">${g.annotations.length}</span>
        </header>
        <ul class="hl-list">${items}</ul>
      </section>`;
  }).join("");

  // Jump straight to the passage in the reader.
  el.querySelectorAll(".hl-item").forEach(item => {
    item.addEventListener("click", () => {
      const id = (item as HTMLElement).dataset.book;
      const cfi = (item as HTMLElement).dataset.cfi;
      if (!id) return;
      if (cfi) { try { sessionStorage.setItem(JUMP_CFI_KEY, cfi); } catch {} }
      navigate(`/reader/${id}`);
    });
  });
}

document.addEventListener("page:mounted", async (e: Event) => {
  const route = (e as CustomEvent).detail;
  if (route?.name !== "highlights") return;

  groups = readAllHighlights();
  filterColor = "all";
  query = "";

  document.getElementById("hl-search")?.addEventListener("input", ev => {
    query = (ev.target as HTMLInputElement).value.trim();
    renderGroups();
  });
  document.getElementById("hl-color")?.addEventListener("change", ev => {
    filterColor = (ev.target as HTMLSelectElement).value;
    renderGroups();
  });

  // Titles come from the API; render immediately so highlights show even if
  // the lookup fails (they're stored locally and shouldn't depend on network).
  renderGroups();
  if (!groups.length) return;

  try {
    const all = await booksApi.list();
    const byId = new Map(all.map(b => [b.id, b]));
    groups.forEach(g => { g.book = byId.get(g.bookId); });
    renderGroups();
  } catch {
    showToast("Couldn't load book titles — showing highlights anyway", "error");
  }
});
