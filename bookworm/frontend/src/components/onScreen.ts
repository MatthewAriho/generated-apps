/** Which of a chapter's words are on the screen, for the reading clock. */
import { rangeOf, readWords, type Words } from "./passage";

export interface Counted { words: Words; starts: number[] }

/** Where each word starts. Two paragraphs can touch with no space in the file. */
export function countWords(root: HTMLElement): Counted {
  const words = readWords(root), { full } = words, edges = new Set(words.starts), starts: number[] = [];
  const seen = (c: string | undefined) => c !== undefined && c !== "\0" && !/\s/.test(c);
  for (let i = 0; i < full.length; i++) {
    if (seen(full[i]) && (!seen(full[i - 1]) || (edges.has(i) && /[.!?…:;,”"’)\]]/.test(full[i - 1])))) starts.push(i);
  }
  return { words, starts };
}

/** The first word that is past some point. They're laid out in order, so it's found by halving. */
export function firstPast(c: Counted, past: (box: DOMRect) => boolean): number {
  const boxOf = (i: number) => {
    const b = rangeOf(c.words, c.starts[i], c.starts[i] + 1).getClientRects()[0];
    return b && (b.width || b.height) ? b : null;
  };
  let lo = 0, hi = c.starts.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    let i = mid, box = boxOf(i);
    while (!box && ++i < hi) box = boxOf(i); // hidden words have no place
    if (!box || past(box)) hi = mid; else lo = i + 1;
  }
  return lo;
}
