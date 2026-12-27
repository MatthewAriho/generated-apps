// Exercise the long-press favourite gesture with BROWSER timer semantics.
//
// The bug this exists to catch: browsers return a NUMBER from setTimeout,
// Node returns a Timeout object. Code that hangs a property off that handle
// works under Node and throws TypeError in a browser, because app.js is
// strict mode. A Node-native harness cannot see it.
"use strict";
const fs = require("fs");
const RealDate = Date;

const SRC = require("path").join(__dirname, "..", "..", "static", "app.js");
const src = fs.readFileSync(SRC, "utf8");

let fails = [];
function check(label, got, want) {
  const g = JSON.stringify(got), w = JSON.stringify(want);
  if (g !== w) { fails.push(label); console.log("  FAIL " + label + ": got " + g + " want " + w); }
  else console.log("  ok   " + label);
}

// ---- browser-shaped timer stubs: integer handles, manual clock ------------
function makeTimers() {
  let nextId = 1;
  const timeouts = new Map();   // id -> {fn, at}
  const intervals = new Map();  // id -> {fn, every, next}
  let now = 0;
  return {
    get now() { return now; },
    activeIntervals: () => intervals.size,
    activeTimeouts: () => timeouts.size,
    setTimeout(fn, ms) { const id = nextId++; timeouts.set(id, { fn, at: now + (ms || 0) }); return id; },
    clearTimeout(id) { timeouts.delete(id); },
    setInterval(fn, ms) { const id = nextId++; intervals.set(id, { fn, every: ms || 1, next: now + (ms || 1) }); return id; },
    clearInterval(id) { intervals.delete(id); },
    advance(ms) {
      const target = now + ms;
      // step in 1ms ticks so intervals fire the right number of times
      while (now < target) {
        now++;
        for (const [id, t] of [...timeouts]) {
          if (t.at <= now) { timeouts.delete(id); t.fn(); }
        }
        for (const [, iv] of [...intervals]) {
          while (iv.next <= now) { iv.next += iv.every; iv.fn(); }
        }
      }
    },
  };
}

// ---- minimal DOM ---------------------------------------------------------
function makeEl(id) {
  const listeners = {};
  const el = {
    id,
    _cls: new Set(),
    style: { _p: {}, setProperty(k, v) { this._p[k] = v; }, removeProperty(k) { delete this._p[k]; } },
    dataset: {},
    children: [],
    textContent: "",
    innerHTML: "",
    offsetWidth: 1,
    scrollHeight: 100, clientHeight: 50, scrollTop: 0,
    classList: {
      add: (...c) => c.forEach((x) => el._cls.add(x)),
      remove: (...c) => c.forEach((x) => el._cls.delete(x)),
      toggle: (c, on) => (on === undefined ? (el._cls.has(c) ? el._cls.delete(c) : el._cls.add(c)) : (on ? el._cls.add(c) : el._cls.delete(c))),
      contains: (c) => el._cls.has(c),
    },
    addEventListener: (t, fn) => { (listeners[t] = listeners[t] || []).push(fn); },
    removeEventListener: () => {},
    appendChild: (c) => el.children.push(c),
    querySelector: () => makeEl("q"),
    querySelectorAll: () => [],
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 10, height: 10 }),
    setAttribute: () => {},
    fire: (t, ev) => (listeners[t] || []).forEach((fn) => fn(ev || { preventDefault() {} })),
    _listeners: listeners,
  };
  return el;
}

function run(opts) {
  opts = opts || {};
  const T = makeTimers();
  const els = {};
  const get = (id) => (els[id] = els[id] || makeEl(id));
  // pre-create the ids app.js touches at module scope
  ["lock", "intro", "deck", "reader", "today", "favs", "party", "readerBody",
   "readerNext", "replayBtn", "likeBtn", "favBtn", "reactHint", "todayBack",
   "todayFavs", "favsBack", "partyFavs", "unlockFx", "unlockText", "cdTime",
   "statSummary", "cards", "deckHint", "nag", "nagText", "confetti",
   "deckTitle", "readerTitle", "partyTitle", "introTitle", "introSub",
   "lockForm", "lockInput", "lockBtn", "lockError", "lockHint", "countdown",
   "todayTitle", "favsList"].forEach(get);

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
      addEventListener: () => {},
      matchMedia: () => ({ matches: false }),
    },
    navigator: { sendBeacon: () => true, serviceWorker: undefined },
    localStorage: opts.storageThrows
      ? { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } }
      : { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } },
    fetch: () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) }),
    crypto: { randomUUID: () => "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" },
    setTimeout: T.setTimeout, clearTimeout: T.clearTimeout,
    setInterval: T.setInterval, clearInterval: T.clearInterval,
    requestAnimationFrame: (fn) => { fn(); return 1; },
    cancelAnimationFrame: () => {},
    performance: { now: () => T.now },
    Date: Object.assign(function Date_(){ return new RealDate(T.now); }, {
      now: () => 1_700_000_000_000 + T.now,
      prototype: RealDate.prototype,
    }),
    Math, JSON, Blob: class {}, Intl,
    console,
  };

  // app.js ends in boot(); strip that one call so nothing auto-runs.
  const body = src.replace(/\nboot\(\);\s*$/, "\n");
  const names = Object.keys(env);
  const fn = new Function(...names,
    body + "\nreturn {holdStart, holdEnd, syncReactions, react, setData:(d)=>{data=d;}," +
    "getReadingIndex:()=>readingIndex, setReadingIndex:(v)=>{readingIndex=v;}," +
    "getHoldTimer:()=>holdTimer, getHoldGrow:()=>holdGrow};");
  const api = fn(...names.map((n) => env[n]));
  return { api, T, els, get };
}

const DATA = {
  title: "T", colors: {}, dodger_index: 3, dodge_min: 3, dodge_max: 5,
  total: 3, unlocked: 3, all_unlocked: true, next_unlock_at: null,
  newly_unlocked: [], resume: 0, read_count: 0, favorites: [],
  server_now: 1000,
  letters: [0, 1, 2].map((i) => ({ i, locked: false, text: "t" + i, read: false, liked: false, favorite: false })),
};

console.log("[long-press under browser timer semantics]");
{
  const { api, T, get } = run();
  api.setData(JSON.parse(JSON.stringify(DATA)));
  api.setReadingIndex(0);

  let threw = null;
  try {
    api.holdStart({ preventDefault() {} });
  } catch (e) {
    threw = e.constructor.name + ": " + e.message;
  }
  check("holdStart does not throw", threw, null);
  check("a timeout is pending", typeof api.getHoldTimer(), "number");
  check("a progress interval is running", typeof api.getHoldGrow(), "number");
  check("progress interval registered", T.activeIntervals(), 1);

  // Release early: both handles must be cleared, nothing left running.
  api.holdEnd();
  check("timeout cleared on early release", api.getHoldTimer(), null);
  check("interval cleared on early release", api.getHoldGrow(), null);
  check("no leaked intervals", T.activeIntervals(), 0);
  check("only the hint-reset timeout remains", T.activeTimeouts(), 1);
}

console.log("\n[completing the hold]");
{
  const { api, T, get } = run();
  api.setData(JSON.parse(JSON.stringify(DATA)));
  api.setReadingIndex(1);
  api.holdStart({ preventDefault() {} });
  check("progress bar advances", (() => {
    T.advance(300);
    const v = get("favBtn").style._p["--hold"];
    return v && parseFloat(v) > 40 && parseFloat(v) < 70;
  })(), true);

  T.advance(400);   // past HOLD_MS = 550
  check("hold fired, interval cleaned up", T.activeIntervals(), 0);
  check("holdGrow nulled after firing", api.getHoldGrow(), null);
  check("holdTimer nulled after firing", api.getHoldTimer(), null);
  check("favourite marked on", get("favBtn")._cls.has("on"), true);
  check("pulse animation applied", get("favBtn")._cls.has("pulse"), true);
}

console.log("\n[repeated presses do not leak timers]");
{
  const { api, T } = run();
  api.setData(JSON.parse(JSON.stringify(DATA)));
  api.setReadingIndex(0);
  for (let i = 0; i < 25; i++) {
    api.holdStart({ preventDefault() {} });
    T.advance(100);
    api.holdEnd();
  }
  check("no accumulated intervals", T.activeIntervals(), 0);
  check("timeouts do not accumulate", T.activeTimeouts(), 1);
}

console.log("\n[blocked localStorage, e.g. iOS private browsing]");
{
  const { api, T, get } = run({ storageThrows: true });
  api.setData(JSON.parse(JSON.stringify(DATA)));
  api.setReadingIndex(0);
  let threw = null;
  try {
    api.syncReactions(0);              // reads the hint flag
    api.holdStart({ preventDefault() {} });
    T.advance(700);                    // completes, writes the hint flag
  } catch (e) { threw = e.constructor.name + ": " + e.message; }
  check("storage failure does not break the gesture", threw, null);
  check("favourite still applied", get("favBtn")._cls.has("on"), true);
}

console.log("\n" + (fails.length ? fails.length + " FAILURE(S)" : "ALL PASS"));
process.exit(fails.length ? 1 : 0);
