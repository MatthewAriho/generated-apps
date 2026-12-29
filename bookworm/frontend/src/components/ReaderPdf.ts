import type { Book } from "../api";
import { progress as progressApi, reader as readerApi } from "../api";
import { icon, problem, worm } from "../family";
import { readingClock } from "../readingClock";
import { saveReading } from "../unsent";
import { announceFinished } from "./ReaderEpub";
import { readerFoot } from "./readerChrome";
import workerSrc from "pdfjs-dist/build/pdf.worker.min.js?url";

export const renderPdfReader = (): string => `<div class="pdf-container" id="pdf-container"></div>${readerFoot("pdf")}`;

export async function initPdfReader(book: Book): Promise<void> {
  const box = document.getElementById("pdf-container")!;
  const prev = document.getElementById("pdf-prev-btn") as HTMLButtonElement;
  const next = document.getElementById("pdf-next-btn") as HTMLButtonElement;
  prev.innerHTML = icon("back");
  next.innerHTML = icon("chev");

  // Bundled with the app; it used to come from another site at every start.
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = workerSrc;
  const [doc, saved] = await Promise.all([
    pdfjs.getDocument({ url: readerApi.getFileUrl(book.id) }).promise
      .catch((e: unknown) => { console.warn("[pdf]", e); throw new Error("The file may be damaged, or missing from the server."); }),
    progressApi.get(book.id).catch(() => null),
  ]);
  if (!box.isConnected) { doc.destroy(); return; }

  const total = doc.numPages;
  let page = Math.min(total, Math.max(1, parseInt(saved?.position ?? "1", 10) || 1));
  // A page here is a picture, so its words are its share of the whole book's.
  const share = Math.round((book.total_words ?? 0) / total), each = share >= 20 ? share : 250;
  const clock = readingClock();
  const see = () => clock.see({ part: 0, from: (page - 1) * each, to: page * each, total: total * each, chapter: `Page ${page}` });
  let drawing = 0;
  let saveSoon = 0;

  async function draw(): Promise<void> {
    const me = ++drawing;
    const pdfPage = await doc.getPage(page);
    const width = Math.min(box.clientWidth, 900);
    const scale = width / pdfPage.getViewport({ scale: 1 }).width;
    const viewport = pdfPage.getViewport({ scale: scale * Math.min(3, window.devicePixelRatio || 1) });
    const canvas = document.createElement("canvas");
    canvas.width = viewport.width;
    canvas.height = viewport.height;
    canvas.style.width = `${width}px`;
    await pdfPage.render({ canvasContext: canvas.getContext("2d")!, viewport }).promise;
    if (me !== drawing || !box.isConnected) return; // turned again meanwhile
    box.replaceChildren(canvas);
    box.scrollTop = 0;
    const pct = Math.round((page / total) * 100);
    document.getElementById("reader-worm")!.innerHTML = worm(pct);
    document.getElementById("reader-progress-text")!.textContent = `${pct}% read, page ${page} of ${total}`;
    prev.disabled = page <= 1;
    next.disabled = page >= total;
  }

  async function save(): Promise<void> {
    try {
      const s = await saveReading(book.id, {
        position: String(page), percentage: (page / total) * 100, chapter: `Page ${page} of ${total}`,
      }, clock.take());
      if (s?.finished) announceFinished(book.id);
    } catch { /* the next save has it */ }
  }

  function turn(by: number): void {
    const to = page + by;
    if (to < 1 || to > total) return;
    page = to;
    see();
    draw().catch(problem);
    clearTimeout(saveSoon);
    saveSoon = window.setTimeout(save, 800);
  }

  prev.onclick = () => turn(-1);
  next.onclick = () => turn(1);
  (document.getElementById("pdf-go") as HTMLButtonElement).disabled = true; // only tells how far
  const onKey = (e: KeyboardEvent) => {
    if (e.key === "ArrowLeft" || e.key === "PageUp") turn(-1);
    if (e.key === "ArrowRight" || e.key === "PageDown") turn(1);
  };
  const onHide = () => { if (document.hidden) { clock.pause(); save(); } else clock.resume(); };
  const timer = window.setInterval(save, 30_000);
  document.addEventListener("keydown", onKey);
  document.addEventListener("visibilitychange", onHide);
  document.addEventListener("page:leave", () => {
    clearInterval(timer);
    clearTimeout(saveSoon);
    document.removeEventListener("keydown", onKey);
    document.removeEventListener("visibilitychange", onHide);
    clock.pause();
    save();
    doc.destroy();
  }, { once: true });

  await draw();
  see();
}
