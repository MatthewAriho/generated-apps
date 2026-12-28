/** Words in a chapter as one long string, and where each letter sits on the page.
 *  Used to pick a passage, to write it down, and to find it again later. */

const UNSEEN = "style, script, title";
const BLOCK = "p, li, h1, h2, h3, h4, h5, h6, blockquote, div, td, th, dt, dd, pre, figcaption, section, body";
const LETTER = /[\p{L}\p{N}\p{M}]/u, JOINER = /['’\-‑]/;

export interface Words { root: HTMLElement; nodes: Text[]; starts: number[]; full: string }

export function readWords(root: HTMLElement): Words {
  const nodes: Text[] = [], starts: number[] = [];
  let full = "";
  const walk = root.ownerDocument.createTreeWalker(root, 4 /* text */);
  while (walk.nextNode()) {
    const node = walk.currentNode as Text;
    nodes.push(node);
    starts.push(full.length);
    // Same length as the text, so places in the chapter still line up.
    full += node.parentElement?.closest(UNSEEN) ? "\0".repeat(node.data.length) : node.data;
  }
  return { root, nodes, starts, full };
}

function nodeAt(w: Words, at: number): number {
  let lo = 0, hi = w.nodes.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (w.starts[mid] <= at) lo = mid; else hi = mid - 1;
  }
  return lo;
}
const blockOf = (w: Words, at: number) => w.nodes[nodeAt(w, at)]?.parentElement?.closest(BLOCK);

export function placeOf(w: Words, node: Node, offset: number): number | null {
  const i = w.nodes.indexOf(node as Text);
  return i < 0 ? null : w.starts[i] + offset;
}

export function rangeOf(w: Words, start: number, end: number): Range {
  const r = w.root.ownerDocument.createRange(), a = nodeAt(w, start), b = nodeAt(w, Math.max(start, end - 1));
  r.setStart(w.nodes[a], start - w.starts[a]);
  r.setEnd(w.nodes[b], end - w.starts[b]);
  return r;
}

/** The whole word at a place. Two paragraphs can touch with no space in the file. */
export function wordAt(w: Words, at: number): [number, number] | null {
  const f = w.full;
  if (!LETTER.test(f[at] ?? "")) at--;
  if (!LETTER.test(f[at] ?? "")) return null;
  const block = blockOf(w, at);
  const part = (i: number, on: number) => i >= 0 && i < f.length && blockOf(w, i) === block
    && (LETTER.test(f[i]) || (JOINER.test(f[i]) && LETTER.test(f[i + on] ?? "") && blockOf(w, i + on) === block));
  let s = at, e = at + 1;
  while (part(s - 1, -1)) s--;
  while (part(e, 1)) e++;
  return [s, e];
}

/** One box for each line. Asking a range that spans paragraphs gives whole paragraphs. */
export function linesOf(w: Words, start: number, end: number): DOMRect[] {
  const lines: DOMRect[] = [];
  for (let i = nodeAt(w, start); i < w.nodes.length && w.starts[i] < end; i++) {
    const node = w.nodes[i], from = Math.max(0, start - w.starts[i]), to = Math.min(node.data.length, end - w.starts[i]);
    if (from >= to || !node.data.slice(from, to).trim()) continue;
    const r = w.root.ownerDocument.createRange();
    r.setStart(node, from);
    r.setEnd(node, to);
    for (const b of Array.from(r.getClientRects())) {
      if (!b.width || !b.height) continue;
      const last = lines[lines.length - 1];
      if (last && Math.abs(last.top - b.top) < b.height / 2 && b.left >= last.left && b.left - last.right < 12) {
        const top = Math.min(last.top, b.top);
        lines[lines.length - 1] = new DOMRect(last.left, top, Math.max(last.right, b.right) - last.left, Math.max(last.bottom, b.bottom) - top);
      } else lines.push(b);
    }
  }
  return lines;
}

/** The passage as it should read in a list: paragraphs apart, no line breaks from the file. */
export function textOf(w: Words, start: number, end: number): string {
  let out = "", block: Element | null | undefined;
  for (let i = nodeAt(w, start); i < w.nodes.length && w.starts[i] < end; i++) {
    const s = w.full.slice(Math.max(start, w.starts[i]), Math.min(end, w.starts[i] + w.nodes[i].data.length)).replace(/\0/g, "");
    if (!s) continue;
    const own = w.nodes[i].parentElement?.closest(BLOCK);
    if (s.trim()) { if (out.trim() && own !== block) out = `${out.trimEnd()}\n\n`; block = own; }
    out += s;
  }
  return out.replace(/[^\S\n]+|(?<!\n)\n(?!\n)/g, " ").replace(/ {2,}/g, " ").replace(/ *\n\n+ */g, "\n\n").trim();
}

/** Letters only as far as finding goes: spacing and capitals differ between what a
 *  book shows and what's in its file, and passages saved before kept what it showed. */
function squeeze(text: string): { s: string; at: number[] } {
  let s = "";
  const at: number[] = [];
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "\0" || c === "\u00ad" || /\s/.test(c)) continue;
    const low = c.toLowerCase();
    s += low.length === 1 ? low : c;
    at.push(i);
  }
  return { s, at };
}

/** Finds a saved passage: the one nearest `near`, or else the nth. Null if it isn't here. */
export function findPassage(w: Words, text: string, nth = 0, near?: number): [number, number] | null {
  const hay = squeeze(w.full), needle = squeeze(text).s;
  if (!needle) return null;
  let best: [number, number] | null = null;
  for (let i = hay.s.indexOf(needle), n = 0; i >= 0; i = hay.s.indexOf(needle, i + 1), n++) {
    const hit: [number, number] = [hay.at[i], hay.at[i + needle.length - 1] + 1];
    if (near === undefined) { if (n === nth) return hit; best ??= hit; continue; }
    if (!best || Math.abs(hit[0] - near) < Math.abs(best[0] - near)) best = hit;
  }
  return best;
}
