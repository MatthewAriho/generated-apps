/** Counts time spent reading. A book left open on the table, or behind another
 *  app, isn't being read: the clock stops a few minutes after the last touch. */
const IDLE_AFTER = 5 * 60_000;

let start = 0;
let touched = 0;

export function startClock(): void { start = touched = Date.now(); }
export function touchClock(): void {
  const now = Date.now();
  if (now - touched > IDLE_AFTER) start = now;
  touched = now;
}
/** The stretch read since the last call, or nothing. */
export function takeStretch(): { session_start?: string; session_end?: string } {
  const now = Date.now();
  const from = start, to = Math.min(now, touched + IDLE_AFTER);
  start = now;
  return to - from < 1000 ? {}
    : { session_start: new Date(from).toISOString(), session_end: new Date(to).toISOString() };
}
