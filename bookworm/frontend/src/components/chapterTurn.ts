/** Going from one chapter to the next while scrolling.
 *
 *  Only one chapter is laid out at a time. Reading used to stop dead at the last
 *  line, with nothing to say what came next, and the next chapter then replaced
 *  it in a blink. Now the end says so, and scrolling on past it goes on. */
import { esc } from "../family";

const PULL = 90; // how far past the end, in px

export interface Turning {
  scroller: () => HTMLElement | null;
  /** What's that way: its name, "" if it has none, or null at the end of the book. */
  next: (way: 1 | -1) => string | null;
  turn: (way: 1 | -1) => void;
  /** Another gesture has the finger. */
  taken: () => boolean;
}

export function drawChapterEnd(t: Turning, ended: string): void {
  const box = t.scroller();
  if (!box) return;
  const card = box.querySelector<HTMLElement>(":scope > .chapter-end") ?? document.createElement("div");
  card.className = "chapter-end";
  const name = t.next(1);
  card.innerHTML = name === null ? "<p>The end</p>"
    : `<p>${ended ? `End of ${esc(ended)}` : "End of this part"}</p>
       <button type="button" class="btn main">${name ? `Next: ${esc(name)}` : "Keep reading"}</button><p>or keep scrolling</p>`;
  card.querySelector("button")?.addEventListener("click", () => t.turn(1));
  box.append(card); // epub.js adds each chapter after whatever is there
}

/** Listens where the finger is: in the chapter's own document, and under its end. */
export function watchPull(on: Document | HTMLElement, t: Turning): void {
  let from: number | null = null, pulled = 0, ends = { top: false, bottom: false };
  const hint = () => document.getElementById("pull-hint");
  const show = (way: 1 | -1, share: number) => {
    const el = hint(), name = t.next(way);
    if (!el || name === null) return;
    el.className = `pull-hint ${way > 0 ? "below" : "above"} visible`;
    el.style.setProperty("--pulled", String(share));
    el.textContent = share < 1 ? (way > 0 ? "Keep going for the next chapter" : "Keep going for the chapter before")
      : `Let go for ${name || (way > 0 ? "the next part" : "the part before")}`;
  };
  const hide = () => hint()?.classList.remove("visible");

  on.addEventListener("touchstart", (e) => {
    const ev = e as TouchEvent, box = t.scroller();
    from = ev.touches.length === 1 && box ? ev.touches[0].screenY : null;
    pulled = 0;
    if (box) ends = { top: box.scrollTop <= 1, bottom: box.scrollTop + box.clientHeight >= box.scrollHeight - 2 };
  }, { passive: true });
  on.addEventListener("touchmove", (e) => {
    if (from === null || t.taken()) { pulled = 0; return hide(); }
    // The start of a pull is where the page stopped, so that a long flick through
    // the last lines doesn't carry on into the next chapter by itself.
    pulled = from - (e as TouchEvent).touches[0].screenY;
    const way = pulled > 0 ? 1 : -1;
    if (Math.abs(pulled) < 24 || !(way > 0 ? ends.bottom : ends.top) || t.next(way) === null) return hide();
    show(way, Math.min(1, Math.abs(pulled) / PULL));
  }, { passive: true });
  on.addEventListener("touchend", () => {
    hide();
    const way = pulled > 0 ? 1 : -1;
    if (from !== null && !t.taken() && Math.abs(pulled) >= PULL && (way > 0 ? ends.bottom : ends.top) && t.next(way) !== null) t.turn(way);
    from = null;
  }, { passive: true });
  on.addEventListener("touchcancel", () => { hide(); from = null; }, { passive: true });
}
