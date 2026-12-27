// The re-reading surface.
//
// Two bugs this exists to catch:
//
// 1. "Read again" only ever opened the LAST letter. Read cards were left
//    stacked in the deck as a tappable archive, all with zIndex "2", scattered
//    within ~50px of each other. With equal z-index the last-painted card wins
//    every hit test, so the pile could only ever address letter N.
//
// 2. While waiting for the next letter there was no way back into the old
//    ones — the only option on the "that's all for today" screen was
//    favourites, so anything she had not hearted was unreachable.
"use strict";
const fs = require("fs");
const path = require("path");
const RealDate = Date;

const SRC = path.join(__dirname, "..", "..", "static", "app.js");
const src = fs.readFileSync(SRC, "utf8");
const HTML = fs.readFileSync(
  path.join(__dirname, "..", "..", "static", "index.html"), "utf8");

let fails = [];
function check(label, got, want) {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g !== w) { fails.push(label); console.log("  FAIL " + label + ": got " + g + " want " + w); }
  else console.log("  ok   " + label);
}

function makeEl(id) {
  const listeners = {};
  const el = {
    id, _cls: new Set(), children: [], textContent: "", innerHTML: "",
    offsetWidth: 1, scrollHeight: 100, clientHeight: 50, scrollTop: 0,
    dataset: {},
    style: { _p: {}, setProperty(k, v) { this._p[k] = v; }, removeProperty(k) { delete this._p[k]; } },
    classList: {
      add: (...c) => c.forEach((x) => el._cls.add(x)),
      remove: (...c) => c.forEach((x) => el._cls.delete(x)),
      toggle: (c, on) => (on === undefined ? (el._cls.has(c) ? el._cls.delete(c) : el._cls.add(c)) : (on ? el._cls.add(c) : el._cls.delete(c))),
      contains: (c) => el._cls.has(c),
    },
    addEventListener: (t, fn) => { (listeners[t] = listeners[t] || []).push(fn); },
    removeEventListener: () => {},
    appendChild: (c) => { el.children.push(c); return c; },
    querySelector: () => makeEl("q"),
    querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 10, height: 10 }),
    setAttribute: () => {},
    click: () => (listeners.click || []).forEach((f) => f({ preventDefault() {} })),
    fire: (t, ev) => (listeners[t] || []).forEach((f) => f(ev || { preventDefault() {} })),
    _listeners: listeners,
  };
  return el;
}

function run() {
  const els = {};
  const get = (id) => (els[id] = els[id] || makeEl(id));
  const store = {};
  const env = {
    location: { pathname: "/letters/" },
    document: {
      getElementById: get,
      querySelector: () => makeEl("q"),
      createElement: () => makeEl("new"),
      addEventListener: () => {},
      documentElement: { style: { setProperty() {} } },
      visibilityState: "visible",
    },
    window: {
      innerWidth: 390, innerHeight: 844, devicePixelRatio: 2,
      addEventListener: () => {}, matchMedia: () => ({ matches: false }),
    },
    navigator: { sendBeacon: () => true, serviceWorker: undefined },
    localStorage: { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } },
    fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) }),
    crypto: { randomUUID: () => "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" },
    setTimeout: () => 1, clearTimeout: () => {},
    setInterval: () => 2, clearInterval: () => {},
    requestAnimationFrame: (fn) => { fn(); return 1; },
    cancelAnimationFrame: () => {},
    performance: { now: () => 0 },
    Date: RealDate, Math, JSON, Blob: class {}, Intl, console,
  };
  const body = src.replace(/\nboot\(\);\s*$/, "\n");
  const names = Object.keys(env);
  const fn = new Function(...names, body +
    "\nreturn {setData:(d)=>{data=d;}, buildDeck, refreshStates, showList," +
    " archiveIndices, onCardTap, getCards:()=>cards, openLetter," +
    " getReadingIndex:()=>readingIndex};");
  return { api: fn(...names.map((n) => env[n])), get, els };
}

// 10 letters: 0-3 read, 4 unlocked and unread, 5-9 still sealed.
function payload() {
  return {
    title: "T", colors: {}, dodger_index: 99, dodge_min: 3, dodge_max: 5,
    total: 10, unlocked: 5, all_unlocked: false,
    next_unlock_at: 2000, period_hours: 24, drip: true,
    newly_unlocked: [], resume: 4, read_count: 4, favorites: [1],
    server_now: 1000,
    letters: Array.from({ length: 10 }, (_, i) => ({
      i, locked: i >= 5, text: i >= 5 ? null : "BODY-" + i,
      read: i < 4, liked: i === 2, favorite: i === 1,
    })),
  };
}

console.log("[the archive lists every letter she has opened]");
{
  const { api, get } = run();
  api.setData(payload());
  api.showList("all", "deck");
  check("all four read letters listed", api.archiveIndices("all"), [0, 1, 2, 3]);
  check("unread-but-unlocked stays in the deck",
        api.archiveIndices("all").indexOf(4), -1);
  check("sealed letters excluded",
        api.archiveIndices("all").some((i) => i >= 5), false);
  check("list rendered one row per letter", get("favsList").children.length, 4);
  check("favourites filter narrows", api.archiveIndices("favs"), [1]);
}

console.log("\n[every listed letter is individually openable]");
{
  const { api, get } = run();
  api.setData(payload());
  api.showList("all", "deck");
  // This is the bug: tapping any row must open THAT letter, not the last one.
  const opened = [];
  get("favsList").children.forEach((row, n) => {
    row.click();
    opened.push(api.getReadingIndex());
  });
  check("each row opens its own letter", opened, [0, 1, 2, 3]);
  check("not all the same letter", new Set(opened).size, 4);
}

console.log("\n[read cards do not share a z-index in the deck]");
{
  const { api } = run();
  api.setData(payload());
  api.buildDeck();
  const cards = api.getCards();
  const readZ = [0, 1, 2, 3].map((i) => cards[i].style._p || cards[i].style.zIndex);
  const zs = [0, 1, 2, 3].map((i) => cards[i].style.zIndex);
  // They are swept off-screen rather than piled, so they cannot swallow taps.
  const xs = [0, 1, 2, 3].map((i) => cards[i].style._p["--tx"]);
  check("read cards are moved off-screen",
        xs.every((x) => parseFloat(x) < -300), true);
  check("live card sits above everything", cards[4].style.zIndex, "300");
  check("read cards sit below the live one",
        zs.every((z) => Number(z) < 300), true);
}

console.log("\n[entry points exist in the markup]");
{
  for (const id of ["deckArchive", "todayFavs", "partyFavs", "tabAll",
                    "tabFavs", "favsBack"]) {
    check(id + " present in index.html", HTML.indexOf('id="' + id + '"') >= 0, true);
  }
  // The old replay button is gone; a stale $("replayBtn") would throw on load.
  check("no stale replayBtn reference in app.js",
        src.indexOf('$("replayBtn")'), -1);
}

console.log("\n[archive affordance hides when there is nothing to re-read]");
{
  const { api, get } = run();
  const fresh = payload();
  fresh.letters.forEach((l, i) => { l.read = false; });
  fresh.read_count = 0;
  fresh.resume = 0;
  api.setData(fresh);
  api.buildDeck();
  check("hidden on a first visit", get("deckArchive").style._p
        ? get("deckArchive").style.display : get("deckArchive").style.display,
        "none");

  const { api: api2, get: get2 } = run();
  api2.setData(payload());
  api2.buildDeck();
  check("shown once something is read", get2("deckArchive").style.display,
        "block");
}

console.log("\n" + (fails.length ? fails.length + " FAILURE(S)" : "ALL PASS"));
process.exit(fails.length ? 1 : 0);
