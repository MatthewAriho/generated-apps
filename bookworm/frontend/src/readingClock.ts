/** Times how long words were on the screen before you read on past them.
 *
 *  This only measures. What was reading, what was flicking through and what was a
 *  phone left on the table is for the server to say: services/analytics.py. */

/** The words showing: the first, and the one after the last, counted from the start of a chapter. */
export interface View { part: number; from: number; to: number; total: number; chapter?: string }
/** A stretch of the book. `passed` is false for words still showing when you stopped. */
export interface Read { start: string; end: string; words: number; passed: boolean; before: number; chapter?: string }

/** Scrolling moves a line or two at a time, too little to judge a speed by. */
const STRETCH = 100;
/** Going back further than this is reading it again, not checking something. */
const LOOK_BACK = 400;

export function readingClock(now: () => number = Date.now) {
  let view: View | null = null, running = true;
  let furthest = 0;            // words of this chapter already counted
  let start = now();           // of the stretch being read
  let moved = start;           // when words last went by in it
  let words = 0, before = 0;   // gone by in it, and ms on it before a break
  let done: Read[] = [];

  const put = (from: number, to: number, n: number, passed: boolean, earlier: number) => {
    if (to - from < 1000 && !passed) return;
    done.push({ start: new Date(from).toISOString(), end: new Date(Math.max(to, from + 1)).toISOString(),
      words: n, passed, before: earlier / 1000, chapter: view?.chapter });
  };
  const fresh = (t: number, earlier = 0) => { start = moved = t; words = 0; before = earlier; };
  /** Ends the stretch where you are. Returns how long you'd been on what's showing. */
  const stop = (t: number): number => {
    if (!view) return 0;
    let earlier = before;
    if (words) { put(start, moved, words, true, before); earlier = 0; }
    put(moved, t, view.to - view.from, false, earlier);
    return earlier + t - moved;
  };

  return {
    /** What's showing now. Call it at every move; it works out which way that was. */
    see(v: View): void {
      const t = now(), was = view;
      if (!was || !running) {
        view = v;
        if (!was || was.part !== v.part || v.from !== was.from) { furthest = v.from; fresh(t); }
        return;
      }
      if (was.part === v.part && was.from === v.from) { view = v; return; }
      const onward = v.part > was.part && was.to >= was.total && v.from === 0;
      const near = v.part === was.part && v.from <= was.to && v.from >= furthest - LOOK_BACK;
      if (!onward && !near) { // went somewhere else in the book
        stop(t);
        view = v;
        furthest = v.from;
        fresh(t);
        return;
      }
      const gone = Math.max(0, (onward ? was.total : v.from) - furthest);
      furthest = onward ? 0 : Math.max(furthest, v.from);
      if (gone) { words += gone; moved = t; }
      if (words >= STRETCH) { put(start, t, words, true, before); fresh(t); }
      view = v;
    },
    /** Another app came to the front, or the book was closed. */
    pause(): void {
      if (!running) return;
      running = false;
      const t = now();
      fresh(t, stop(t));
    },
    resume(): void {
      if (running) return;
      running = true;
      fresh(now(), before);
    },
    /** What's been read since the last call. */
    take(): Read[] { const out = done; done = []; return out; },
  };
}
export type ReadingClock = ReturnType<typeof readingClock>;
