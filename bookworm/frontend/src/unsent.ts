/** Your place and what you've read, kept on the phone until the server has them.
 *  A save that failed used to be forgotten, and the reading with it. */
import { ApiError, progress as progressApi, type Progress } from "./api";
import { getUsername } from "./auth";
import type { Read } from "./readingClock";

export interface Place { position: string; percentage: number; chapter?: string; at: string }
type Waiting = Record<string, { place: Place; reads: Read[] }>;

const keyNow = () => { const who = getUsername(); return who && `bookworm_unsent_${who}`; };
const memory = new Map<string, Waiting>(); // when the phone won't store any more

function load(key: string): Waiting {
  const kept = memory.get(key);
  if (kept) return kept;
  try { return JSON.parse(localStorage.getItem(key) ?? "{}") ?? {}; } catch { return {}; }
}
function store(key: string, all: Waiting): void {
  try {
    if (Object.keys(all).length) localStorage.setItem(key, JSON.stringify(all)); else localStorage.removeItem(key);
    memory.delete(key);
  } catch { memory.set(key, all); }
}

/** Saves where you are and what you read. Null if it has to wait for a connection. */
export async function saveReading(bookId: number, place: Omit<Place, "at">, reads: Read[]): Promise<Progress | null> {
  const key = keyNow();
  if (!key) return null;
  const all = load(key);
  all[bookId] = { place: { ...place, at: new Date().toISOString() }, reads: [...(all[bookId]?.reads ?? []), ...reads] };
  store(key, all);
  return send(key, String(bookId));
}

async function send(key: string, id: string): Promise<Progress | null> {
  const mine = load(key)[id];
  if (!mine) return null;
  // A request sent as the app closes can't be large. The rest goes with the next one.
  const batch = mine.reads.slice(0, 200);
  let saved: Progress | null = null;
  try { saved = await progressApi.update(Number(id), { ...mine.place, reads: batch }); }
  catch (e) {
    const no = e instanceof ApiError ? e.status : 0;
    if (no < 400 || no === 401 || no === 408 || no === 429 || no >= 500) return null; // later
    // The book is gone, so there's nothing to add this to.
  }
  const all = load(key), now = all[id], sent = new Set(batch.map((r) => r.start));
  if (!now) return saved;
  now.reads = now.reads.filter((r) => !sent.has(r.start));
  if (!now.reads.length && now.place.at === mine.place.at) delete all[id];
  store(key, all);
  return now.reads.length && all[id] ? (await send(key, id)) ?? saved : saved;
}

/** Whatever is still waiting, for one book or for all of them. */
export async function sendUnsent(bookId?: number): Promise<void> {
  const key = keyNow();
  if (!key) return;
  for (const id of Object.keys(load(key))) if (bookId === undefined || id === String(bookId)) await send(key, id);
}
