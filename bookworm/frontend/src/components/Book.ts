import { books as booksApi, type Book, type Kind } from "../api";
import { $, ACT, button, closeLayer, confirmSheet, esc, facts, icon, openSheet, press, problem, seg, snack, worm } from "../family";

export type Shelf = "reading" | "backlog" | "read";
export const SHELVES: [Shelf, string][] = [["backlog", "To read"], ["reading", "Reading"], ["read", "Finished"]];
export const KINDS: [Kind, string][] = [["fiction", "Fiction"], ["general", "Nonfiction"], ["dense", "Dense"]];
const shelfName = (s: string | null) => SHELVES.find(([v]) => v === s)?.[1] ?? "To read";

/** The book's own cover, or one made from its title. */
export function cover(b: { id?: number; title: string; author?: string | null; cover_url?: string | null }, small = false): string {
  if (b.cover_url) return `<div class="cover"><img src="${esc(b.cover_url)}" alt="" loading="lazy" /></div>`;
  const n = b.id ?? [...b.title].reduce((t, c) => t + c.charCodeAt(0), 0);
  if (small) return `<div class="cover initial c${n % 6}" aria-hidden="true">${esc(b.title.charAt(0))}</div>`;
  return `<div class="cover made c${n % 6}" lang="en"><b>${esc(b.title)}</b><small>${esc(b.author ?? "")}</small></div>`;
}

export const percent = (b: Book) => Math.round(b.progress_percentage ?? 0);

/** Screens that list books redraw when one changes; null means it was deleted. */
type Changed = (id: number, book: Book | null) => void;
let changed: Changed = () => {};
export const onBookChange = (fn: Changed) => { changed = fn; };

let open: Book | null = null;

export function openBook(book: Book): void {
  open = book;
  const pct = percent(book), shelf = book.shelf_status ?? "backlog";
  const verb = shelf === "read" ? "Read again" : pct > 0 ? "Keep reading" : "Start reading";
  const length = book.total_pages ? `${book.total_pages} pages`
    : book.total_words ? book.total_words < 1000 ? `${book.total_words} words`
    : `${Math.round(book.total_words / 1000).toLocaleString("en")},000 words` : "";
  openSheet(book.title, `
    <div class="about">${cover(book)}<div>
      <p>${esc(book.author ?? "No author given")}</p>
      <p>${esc(facts(length, book.file_type.toUpperCase()))}</p>
      ${book.genres.length ? `<p>${esc(book.genres.slice(0, 3).join(", "))}</p>` : ""}
      ${pct > 0 ? `<p>${esc(facts(`${pct}% read`, book.chapter))}</p>` : ""}</div></div>
    ${pct > 0 ? worm(pct) : ""}
    <div class="btns">${button(verb, "read", "main", `data-id="${book.id}"`)}</div>
    ${seg("Shelf", "shelf", SHELVES, shelf, "wide")}
    ${seg("Type of book", "kind", KINDS, book.kind, "wide")}
    <p class="hint" id="kind-hint">${esc(!book.kind ? "Which type is it? Dense is philosophy, criticism and technical books."
      : book.kind_guessed ? "This is a guess. Dense is philosophy, criticism and technical books." : "")}</p>
    <section class="group"><div class="rows">
      <div class="row"><span class="name">Your rating</span><div class="stars" role="group" aria-label="Your rating">${stars(book.rating)}</div></div>
      <button type="button" class="row do" data-act="edit-book">Edit title, author and words</button>
      <button type="button" class="row do" data-act="delete-book">Delete book</button>
    </div></section>`);
}

const stars = (rating: number | null) => [1, 2, 3, 4, 5].map((n) =>
  `<button type="button" data-act="rate" data-v="${n}" class="${n <= (rating ?? 0) ? "on" : ""}" aria-label="${n} of 5" aria-pressed="${n === rating}">${icon("star", 26)}</button>`).join("");

function update(book: Book): void {
  if (open?.id === book.id) open = book;
  changed(book.id, book);
}

export async function moveBook(book: Book, to: Shelf, undoing = false): Promise<void> {
  const from = (book.shelf_status ?? "backlog") as Shelf;
  try {
    update({ ...book, ...(await booksApi.updateShelf(book.id, to)), keep_reading: book.keep_reading });
    if (!undoing) snack(`${book.title} moved to ${shelfName(to)}`, {
      action: "Undo", onAction: () => moveBook({ ...book, shelf_status: to }, from, true),
    });
  } catch (e) { problem(e, () => moveBook(book, to, undoing)); }
}

// A sheet covers messages, so it closes before one is shown.
ACT.shelf = async (el) => {
  const book = open!, to = el.dataset.v as Shelf;
  if (to === (book.shelf_status ?? "backlog")) return;
  press(el);
  await closeLayer();
  moveBook(book, to);
};
ACT.kind = async (el) => {
  const book = open!, kind = el.dataset.v as Kind;
  try {
    update({ ...(await booksApi.update(book.id, { kind })), keep_reading: book.keep_reading });
    press(el);
    $("#kind-hint")!.textContent = "";
  } catch (e) { await closeLayer(); problem(e); }
};
ACT.rate = async (el) => {
  const book = open!, n = Number(el.dataset.v), rating = n === book.rating ? 0 : n; // the same star again takes it off
  try {
    update({ ...book, ...(await booksApi.updateShelf(book.id, (book.shelf_status ?? "backlog") as Shelf, rating)), keep_reading: book.keep_reading });
    el.parentElement!.innerHTML = stars(rating || null);
  } catch (e) { await closeLayer(); problem(e); }
};
ACT["edit-book"] = () => {
  const book = open!;
  openSheet("Edit book", `<form id="edit-book">
    <label class="field">Title<input name="title" required maxlength="500" value="${esc(book.title)}" /></label>
    <label class="field">Author<input name="author" maxlength="500" value="${esc(book.author ?? "")}" /></label>
    <label class="field">Words in the book<input name="words" type="number" inputmode="numeric" min="1" max="20000000" step="1" value="${book.total_words ?? ""}" /></label>
    <p class="note">${book.file_type === "pdf" ? "Your speed in a PDF is worked out from this, past reading too." : "Your speed doesn’t depend on this. The words are counted as you read."}</p>
    <div class="btns"><button class="btn main">Save</button></div><p class="note bad" role="alert"></p></form>`);
  const form = $<HTMLFormElement>("#edit-book")!;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const data = new FormData(form), title = String(data.get("title")).trim(), author = String(data.get("author")).trim();
    if (!title) return;
    const words = Number(data.get("words")) || undefined;
    try {
      update({ ...(await booksApi.update(book.id, { title, author, total_words: words })), keep_reading: book.keep_reading });
      await closeLayer();
      snack("Book saved");
    } catch (err) { $(".note.bad", form)!.textContent = (err as Error).message; }
  };
};
ACT["delete-book"] = async () => {
  const book = open!;
  confirmSheet(`Delete ${book.title}?`, "The file, your place in it and its reading history go too. There’s no way to undo this.", "Delete", async () => {
    try {
      await booksApi.delete(book.id);
      changed(book.id, null);
      snack(`${book.title} deleted`);
    } catch (e) { problem(e); }
  });
};
