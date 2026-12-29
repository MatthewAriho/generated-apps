import "../styles/reader.css";
import { books as booksApi, type Book } from "../api";
import { $, button, empty, ACT, iconButton, loading, paintStatusBar, setView } from "../family";
import type { Route } from "../router";
import { sendUnsent } from "../unsent";
import { renderEpubReader, initEpubReader } from "../components/ReaderEpub";
import { renderPdfReader, initPdfReader } from "../components/ReaderPdf";
import { applyReaderChrome } from "../components/readerChrome";

export async function drawReader(route: Route): Promise<void> {
  const id = Number(route.id);
  setView(`<div class="reader-page" id="reader-page">
    <header class="top reader-bar" id="reader-toolbar">${iconButton("back", "Close book", "leave")}<h1 id="reader-title">Opening</h1><span id="reader-tools" style="display:contents"></span></header>
    <div id="reader-body">${loading()}</div></div>`);
  applyReaderChrome();
  paintStatusBar();

  const page = $("#reader-page")!, here = () => page.isConnected;
  try {
    const book: Book = await booksApi.get(id);
    await sendUnsent(id); // or it would open where the server last heard of you
    if (!here()) return;
    $("#reader-title")!.textContent = book.title;
    const epub = book.file_type === "epub";
    $("#reader-tools")!.innerHTML = epub
      ? `<button type="button" class="ib" id="toc-btn" aria-label="Contents"></button><button type="button" class="ib" id="ann-list-btn" aria-label="Highlights"></button><button type="button" class="ib" id="settings-btn" aria-label="Text settings"></button>` : "";
    $("#reader-body")!.insertAdjacentHTML("beforebegin", epub ? renderEpubReader() : renderPdfReader());
    await (epub ? initEpubReader(book) : initPdfReader(book));
    if (!here()) return;
    $("#reader-body")?.remove();
    if (!book.shelf_status || book.shelf_status === "backlog") booksApi.updateShelf(id, "reading").catch(() => {});
  } catch (e) {
    console.warn("[reader]", e);
    if (!here()) return;
    // Nothing half-drawn underneath, and a bar that stays put.
    page.querySelectorAll(":scope > :not(#reader-toolbar):not(#reader-body)").forEach((x) => x.remove());
    $("#reader-tools")!.innerHTML = "";
    $("#reader-toolbar")!.classList.remove("ui-hidden");
    $("#reader-body")!.innerHTML = empty("That book didn’t open", (e as Error).message ?? "", button("Try again", "reopen"));
  }
}

ACT.reopen = () => drawReader({ name: "reader", id: window.location.hash.split("/").pop() });
