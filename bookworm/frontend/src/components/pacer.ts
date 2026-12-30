/** A marker that moves along under the words at a set speed, to read along with.
 *
 *  It never turns the page. At the last word showing it waits until there are more:
 *  someone turned the page, scrolled, or tapped to go on. */
import type { Counted } from "./onScreen";
import { rangeOf } from "./passage";

/** The words showing whole: the first, and the one after the last, counted from the chapter's start. */
export interface Look {
  counted: Counted; part: number; from: number; to: number;
  /** Pages are turned; otherwise it's one long page that moves a little at a time. */
  paged: boolean;
  /** What the marker is drawn in, and where in it a box on the page is. */
  host: HTMLElement; place: (box: DOMRect) => { x: number; y: number };
}
export type Mark = "line" | "dot";

/** Time to find the first word, out of the page's own time. */
const FIND = 400;
/** The screen isn't kept on for someone who has gone. */
const GONE = 120_000;

/** When each word is done, in ms. Long words get longer, but together they take what the speed says. */
export function plan(lengths: number[], wpm: number, find = 0): number[] {
  const all = lengths.length * 60000 / wpm, first = Math.min(find, all / 4);
  const cost = (n: number) => 4 + n, total = lengths.reduce((t, n) => t + cost(n), 0);
  let sum = 0;
  return lengths.map((n) => first + (all - first) * (sum += cost(n)) / total);
}

/** The word to go on from, now that what's showing may have changed. Equal to `to` means wait. */
export function goFrom(next: number, waiting: boolean, was: number | null, v: Pick<Look, "part" | "from" | "to" | "paged">): number {
  if (v.from >= v.to) return v.to; // a picture, and no words
  if (was !== v.part) return v.from;
  if (next >= v.from && next < v.to) return next;
  if (next === v.to) return next;
  // Scrolled back a little to look at something, after the last word.
  if (!v.paged && waiting && next > v.to && next - v.to < v.to - v.from) return v.to;
  return v.from;
}

interface Options {
  look: () => Look | null;
  /** Someone tapped to go on. */
  onward: () => void;
  /** Started, stopped, or came to the last word. */
  changed: () => void;
}

export class Pacer {
  playing = false;
  waiting = false;
  private next = 0;
  private part: number | null = null;
  private view: Look | null = null;
  private ends: number[] = [];
  private first = 0;        // the word that ends[0] is for
  private start = 0;
  private frame = 0;
  private gone = 0;
  private el: HTMLElement | null = null;
  private drawn = "";
  private lock: { release(): Promise<void> } | null = null;

  constructor(private o: Options, private wpm: number, private mark: Mark) {}

  play(): void {
    if (this.playing) return;
    this.playing = true;
    this.waiting = false;
    void this.keepOn(true);
    this.go(true);
    this.o.changed();
  }
  pause(): void {
    if (!this.playing) return;
    this.playing = this.waiting = false;
    this.hold();
    void this.keepOn(false);
    this.o.changed();
  }
  /** A tap on the page: goes on if it was waiting, else stops. False if it's not for the pacer. */
  tapped(): boolean {
    if (!this.playing) return false;
    if (this.waiting) this.o.onward(); else this.pause();
    return true;
  }
  /** Other words may be showing. */
  moved(): void { if (this.playing) this.go(false); }
  /** The words are about to be replaced. It goes on at the next `moved`. */
  hold(): void {
    cancelAnimationFrame(this.frame);
    clearTimeout(this.gone);
    this.frame = 0;
  }
  setUp(wpm: number, mark: Mark): void {
    const same = wpm === this.wpm && mark === this.mark;
    this.wpm = wpm;
    this.mark = mark;
    if (!same) this.go(false);
  }
  /** Takes the marker away, for a book that's closed or a pacer that's switched off. */
  stop(): void {
    this.pause();
    this.el?.remove();
    this.el = null;
    this.part = null;
    this.view = null;
  }

  private go(started: boolean): void {
    if (!this.playing) return;
    const v = this.o.look();
    if (!v) return this.hold();
    const next = goFrom(this.next, this.waiting || started, this.part, v), jumped = next !== this.next || v.part !== this.part;
    this.view = v;
    this.part = v.part;
    // Nothing that matters changed: words settle and saves are made all the time.
    if (this.frame && !jumped && this.first + this.ends.length === v.to && !started) { this.drawn = ""; return; }
    this.hold();
    this.next = next;
    if (next >= v.to) return this.wait();
    const was = this.waiting;
    this.waiting = false;
    this.first = next;
    this.ends = plan(v.counted.starts.slice(next, v.to).map((_, i) => this.word(next + i).length), this.wpm, jumped || started || was ? FIND : 0);
    this.start = performance.now();
    this.draw(0);
    const step = () => {
      const t = performance.now() - this.start;
      let i = this.next - this.first;
      while (i < this.ends.length && t >= this.ends[i]) i++;
      this.next = this.first + i;
      if (i >= this.ends.length) {
        this.frame = 0;
        // Pictures and fonts arrive late, and more words may fit than there did.
        const now = this.o.look();
        if (now && now.part === this.part && this.next >= now.from && this.next < now.to) return this.go(false);
        return this.wait();
      }
      const from = i ? this.ends[i - 1] : 0;
      this.draw((t - from) / (this.ends[i] - from));
      this.frame = requestAnimationFrame(step);
    };
    this.frame = requestAnimationFrame(step);
    if (was) this.o.changed();
  }

  private wait(): void {
    const was = this.waiting;
    this.waiting = true;
    this.gone = window.setTimeout(() => this.pause(), GONE);
    if (!was) this.o.changed();
  }

  private word(i: number): string {
    const { words, starts } = this.view!.counted;
    return words.full.slice(starts[i], starts[i + 1] ?? words.full.length).split(/[\s\0]/, 1)[0];
  }

  /** `part` is how far through the word it is: some go on over the end of a line. */
  private draw(part: number): void {
    const v = this.view!, at = v.counted.starts[this.next], len = this.word(this.next).length;
    const boxes = Array.from(rangeOf(v.counted.words, at, at + len).getClientRects()).filter((b) => b.width && b.height);
    const box = boxes[Math.min(boxes.length - 1, Math.floor(part * boxes.length))];
    if (!box) return; // hidden: stay where it is
    if (!this.el || this.el.parentElement !== v.host) {
      this.el?.remove();
      this.el = document.createElement("i");
      this.el.setAttribute("aria-hidden", "true");
      v.host.append(this.el);
      this.drawn = "";
    }
    const { x, y } = v.place(box), key = [x, y, box.width, this.mark].map((n) => (typeof n === "number" ? Math.round(n) : n)).join();
    if (key === this.drawn) return;
    // Along a line it slides. To another line it goes at once.
    const line = `${Math.round(y + box.height)}`, slides = this.drawn !== "" && this.el.dataset.line === line;
    this.drawn = key;
    this.el.dataset.line = line;
    this.el.className = `pacer ${this.mark}${slides ? " slides" : ""}`;
    this.el.style.cssText = `left:${this.mark === "line" ? x : x + box.width / 2}px; top:${y + box.height}px;${this.mark === "line" ? ` width:${box.width}px` : ""}`;
  }

  /** The screen would go dark in the middle of a page that nobody has to touch. */
  private async keepOn(on: boolean): Promise<void> {
    try {
      if (!on) { const l = this.lock; this.lock = null; await l?.release(); return; }
      const lock = await (navigator as any).wakeLock?.request("screen");
      if (this.playing && !this.lock) this.lock = lock ?? null; else await lock?.release();
    } catch { /* low on battery, or a browser that can't */ }
  }
}
