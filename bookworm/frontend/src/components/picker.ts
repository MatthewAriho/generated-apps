/** Picking words with a finger, without the phone's own selecting.
 *
 *  Chrome answers any selection it makes with its own bar and Google's search
 *  panel, over the top of the app, and a page can't switch that off. It also only
 *  tells the page when a finger lifts, not when the handles are moved, so a
 *  highlight kept the first word and nothing after it. Text that can't be selected
 *  gets neither, so on a touch screen it's marked that way (`user-select: none`)
 *  and this does the job: hold a word, drag for more, move either end after. */
import { linesOf, placeOf, readWords, wordAt, type Words } from "./passage";

export const onTouchScreen = () => matchMedia("(pointer: coarse)").matches;

const HOLD_MS = 420, SLOP = 10, EDGE = 56;

export interface Picked { words: Words; start: number; end: number }
interface Options {
  /** Where the words are. It may be a document of its own, inside a frame. */
  doc: Document;
  root: () => HTMLElement | null;
  /** The box in the app that moves with the words; what's picked is painted in it. */
  host: () => HTMLElement | null;
  /** Fingers near an edge: turn or scroll. Returns whether anything moved. */
  edge: (x: number, y: number) => boolean;
  /** Nothing while it's still changing, then what was picked. */
  changed: (p: Picked | null) => void;
}

let current: Picker | null = null;
/** The words picked now, in whichever chapter. */
export const picked = (): Picked | null => current?.value ?? null;
export const pickedLines = (): DOMRect[] => current?.onScreen() ?? [];
export const dropPick = () => current?.drop();
export const redrawPick = () => current?.draw();

export class Picker {
  value: Picked | null = null;
  /** The touch going on now belongs to this, not to turning pages. */
  busy = false;
  /** A finger on the words themselves, rather than on one of the ends. */
  private holding = false;
  private layer: HTMLElement | null = null;
  private timer = 0;
  private edgeTimer = 0;
  private last = { x: 0, y: 0 };
  private fixed: [number, number] = [0, 0];

  constructor(private o: Options) {
    let from = { x: 0, y: 0 };
    const at = (t: Touch) => ({ x: t.clientX, y: t.clientY });
    const quit = () => clearTimeout(this.timer);
    o.doc.addEventListener("touchstart", (e) => {
      quit();
      if ((e.target as Element).closest?.(".pick-end")) return;
      this.busy = this.holding = false;
      const root = o.root();
      if (e.touches.length !== 1 || !root?.contains(e.target as Node)) return;
      from = at(e.touches[0]);
      this.timer = window.setTimeout(() => this.hold(from), HOLD_MS);
    }, { passive: true, capture: true });
    o.doc.addEventListener("touchmove", (e) => {
      const p = at(e.touches[0]);
      if (this.holding) { if (e.cancelable) e.preventDefault(); e.stopPropagation(); this.stretch(p); }
      else if (Math.hypot(p.x - from.x, p.y - from.y) > SLOP) quit();
    }, { passive: false, capture: true });
    for (const type of ["touchend", "touchcancel"] as const) {
      o.doc.addEventListener(type, (e) => {
        quit();
        if (!this.holding) return;
        // Otherwise a tap follows, which would close what this opens.
        if (e.cancelable) e.preventDefault();
        this.settle();
      }, { passive: false, capture: true });
    }
  }

  /** From a point in the words' own document to one on the screen. */
  private shift() {
    const f = this.o.doc.defaultView?.frameElement?.getBoundingClientRect();
    return { x: f?.left ?? 0, y: f?.top ?? 0 };
  }

  private place(words: Words, p: { x: number; y: number }): number | null {
    const c = this.o.doc.caretRangeFromPoint?.(p.x, p.y);
    return c ? placeOf(words, c.startContainer, c.startOffset) : null;
  }

  private hold(p: { x: number; y: number }) {
    const root = this.o.root();
    if (!root) return;
    const words = readWords(root), at = this.place(words, p), word = at === null ? null : wordAt(words, at);
    // The nearest letter to a blank part of the page can be a long way off.
    if (!word || !linesOf(words, ...word).some((r) =>
      p.x > r.left - 14 && p.x < r.right + 14 && p.y > r.top - 10 && p.y < r.bottom + 10)) return;
    if (current && current !== this) current.drop();
    current = this;
    this.busy = this.holding = true;
    this.fixed = word;
    this.value = { words, start: word[0], end: word[1] };
    this.last = p;
    try { navigator.vibrate?.(12); } catch { /* not allowed, or no motor */ }
    this.o.changed(null);
    this.draw();
  }

  private stretch(p: { x: number; y: number }) {
    this.last = p;
    const v = this.value;
    if (!v) return;
    this.watchEdge();
    const at = this.place(v.words, p);
    if (at === null) return;
    const [s, e] = wordAt(v.words, at) ?? [at, at];
    const start = Math.min(this.fixed[0], s), end = Math.max(this.fixed[1], e);
    if (start >= end || (start === v.start && end === v.end)) return;
    this.value = { ...v, start, end };
    this.draw();
  }

  private watchEdge() {
    if (this.edgeTimer) return;
    const tick = () => {
      // Still set while this runs: stretch() would start a second one each time.
      if (!this.busy) { this.edgeTimer = 0; return; }
      const s = this.shift(), x = this.last.x + s.x, y = this.last.y + s.y;
      if (this.o.edge(x, y)) {
        // The words moved under a still finger.
        const now = this.shift();
        this.last = { x: x - now.x, y: y - now.y };
        this.stretch(this.last);
      }
      this.edgeTimer = window.setTimeout(tick, 60);
    };
    this.edgeTimer = window.setTimeout(tick, 60);
  }

  private settle() {
    this.busy = this.holding = false;
    clearTimeout(this.edgeTimer);
    this.edgeTimer = 0;
    this.draw();
    this.o.changed(this.value);
  }

  onScreen(): DOMRect[] {
    const v = this.value, s = this.shift();
    return v ? linesOf(v.words, v.start, v.end).map((r) => new DOMRect(r.x + s.x, r.y + s.y, r.width, r.height)) : [];
  }

  drop() {
    clearTimeout(this.timer);
    clearTimeout(this.edgeTimer);
    this.edgeTimer = 0;
    this.busy = this.holding = false;
    this.value = null;
    this.layer?.remove();
    this.layer = null;
    if (current === this) current = null;
  }

  draw() {
    const host = this.o.host();
    if (!this.value || !host?.isConnected) return this.drop();
    if (!this.layer) {
      this.layer = document.createElement("div");
      this.layer.className = "pick";
      this.layer.innerHTML = '<div class="pick-lines"></div><i class="pick-end start"></i><i class="pick-end"></i>';
      this.layer.querySelectorAll<HTMLElement>(".pick-end").forEach((h, i) => this.handle(h, i === 0));
    }
    // The ends mustn't hide the words under them from the finger that's picking.
    this.layer.classList.toggle("moving", this.busy);
    // epub.js empties its box when it draws a chapter again.
    if (this.layer.parentElement !== host) host.append(this.layer);
    const box = host.getBoundingClientRect(), lines = this.onScreen();
    this.layer.querySelector(".pick-lines")!.innerHTML = lines.map((r) =>
      `<b style="left:${r.left - box.left}px;top:${r.top - box.top}px;width:${r.width}px;height:${r.height}px"></b>`).join("");
    const [a, b] = this.layer.querySelectorAll<HTMLElement>(".pick-end");
    const first = lines[0], end = lines[lines.length - 1];
    if (!first) return;
    a.style.cssText = `left:${first.left - box.left}px;top:${first.bottom - box.top}px`;
    b.style.cssText = `left:${end.right - box.left}px;top:${end.bottom - box.top}px`;
  }

  private handle(el: HTMLElement, isStart: boolean) {
    let grab = { x: 0, y: 0 };
    const inWords = (e: PointerEvent) => {
      const s = this.shift();
      return { x: e.clientX - grab.x - s.x, y: e.clientY - grab.y - s.y };
    };
    el.addEventListener("pointerdown", (e) => {
      const v = this.value, lines = this.onScreen();
      if (!v || !lines.length) return;
      e.preventDefault();
      try { el.setPointerCapture(e.pointerId); } catch { /* already lifted */ }
      // The end being moved follows the finger from where it is, not from under it.
      const r = isStart ? lines[0] : lines[lines.length - 1];
      grab = { x: e.clientX - (isStart ? r.left + 1 : r.right - 1), y: e.clientY - (r.top + r.height / 2) };
      this.fixed = isStart ? [v.end, v.end] : [v.start, v.start];
      this.busy = true;
      this.o.changed(null);
      this.draw();
    });
    el.addEventListener("pointermove", (e) => { if (this.busy) this.stretch(inWords(e)); });
    for (const type of ["pointerup", "pointercancel"]) {
      el.addEventListener(type, () => {
        if (this.busy) this.settle();
      });
    }
  }
}

/** Which way a finger at the top or bottom of the screen is asking to go: -1, 0 or 1. */
export const edgeOf = (at: number, size: number, margin = EDGE) => (at < margin ? -1 : at > size - margin ? 1 : 0);
