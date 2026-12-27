"use strict";

// Thin renderer. All content + distribution logic lives in the backend;
// this file only sequences presentation and enforces reading order.

// Directory the page is served from: "/" when hit directly on :8400,
// "/letters/" when served behind the Tailscale Funnel. Everything hangs off
// this so the app is prefix-agnostic.
const BASE = location.pathname.replace(/[^/]*$/, "");
const $ = (id) => document.getElementById(id);

// --------------------------------------------------------------------------
// ANALYTICS
//
// Queue-and-flush. Nothing here is allowed to throw or to block: these calls
// sit inside animation-timed handlers, and a stutter in the dodge gag costs
// more than a missing event.
// --------------------------------------------------------------------------
const TRACK_URL = BASE + "api/track";

// crypto.randomUUID needs a secure context: present over the Funnel (https),
// absent on a plain http://nas:8400 LAN visit. The fallbacks are load-bearing.
function newId() {
  try {
    if (crypto.randomUUID) return crypto.randomUUID();
    if (crypto.getRandomValues) {
      const b = crypto.getRandomValues(new Uint8Array(16));
      return Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    }
  } catch (_) {}
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
}

const RUN_ID = newId();
let tq = [];                // pending events
let tqTimer = null;
let trackOff = false;       // set on 401/429 — stop trying, drop the queue

function track(name, props, ms, i, outcome) {
  if (trackOff) return;
  const ev = { name: name, t: Date.now() / 1000 };
  if (i !== undefined && i !== null) ev.i = i;
  if (outcome) ev.outcome = outcome;
  if (ms !== undefined && ms !== null) ev.ms = Math.max(0, Math.round(ms));
  if (props) ev.props = props;
  tq.push(ev);
  if (tq.length >= 10) flush();
  else if (!tqTimer) tqTimer = setTimeout(flush, 1500);
}

function flush(useBeacon) {
  clearTimeout(tqTimer);
  tqTimer = null;
  if (trackOff || !tq.length) return;
  // Server caps a batch at 25; keep the rest queued rather than dropping it.
  const batch = tq.slice(0, 25);
  tq = tq.slice(25);
  const body = JSON.stringify({ run: RUN_ID, events: batch });

  try {
    if (useBeacon && navigator.sendBeacon) {
      navigator.sendBeacon(
        TRACK_URL,
        new Blob([body], { type: "application/json" })
      );
      return;
    }
    fetch(TRACK_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: body,
      keepalive: true,
    })
      .then((res) => {
        // 401 while locked, 429 if we are being noisy. Either way, stop.
        if (res.status === 401 || res.status === 429) {
          trackOff = true;
          tq = [];
        }
      })
      .catch(() => {});
  } catch (_) {}
}

const scenes = {
  lock: $("lock"),
  intro: $("intro"),
  deck: $("deck"),
  reader: $("reader"),
  today: $("today"),
  favs: $("favs"),
  party: $("party"),
};

let data = null;        // payload from /api/letters
let current = 0;        // index of the next letter to open
let cards = [];         // card DOM nodes
let dodgesDone = 0;     // how many times the dodger has fled
let lastTap = 0;        // ms of last card interaction (too-fast detection)
let busy = false;       // guard during scene transitions
let scene = "boot";     // name of the active scene, for the leave event

// Reading-time bookkeeping. readingIndex is tracked separately from `current`
// because closeReader() increments current on its first line.
let readingIndex = -1;
let readStart = 0;
let hiddenMs = 0;
let hiddenAt = 0;
let introAt = 0;

// --------------------------------------------------------------------------
// Drip helpers. The server decides what is unlocked; these only read what it
// said. Nothing here may infer availability from the local clock.
// --------------------------------------------------------------------------
const letterText = (i) => (data.letters[i] || {}).text || "";
const isSealed = (i) => !!(data.letters[i] || {}).locked;
const isRead = (i) => !!(data.letters[i] || {}).read;
const letterCount = () => (data.letters || []).length;

// Index of the next letter she should open, or -1 if there is nothing left
// available right now.
function nextOpenable() {
  for (let i = 0; i < letterCount(); i++) {
    if (!isSealed(i) && !isRead(i)) return i;
  }
  return -1;
}

function post(path, payload) {
  return fetch(BASE + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  }).catch(() => null);
}

// Re-fetch the payload so unlocked/read/favourite state comes from the server
// rather than being guessed locally.
async function refresh() {
  try {
    const res = await fetch(BASE + "api/letters", { cache: "no-store" });
    if (!res.ok) return false;
    data = await res.json();
    syncClock();
    return true;
  } catch (_) {
    return false;
  }
}

// Re-derived on every payload, not just the first: otherwise a long session
// drifts against the server and the countdown stops matching reality.
function syncClock() {
  if (data && typeof data.server_now === "number") {
    clockSkew = data.server_now - Date.now() / 1000;
  }
}

function show(name) {
  Object.values(scenes).forEach((s) => s.classList.remove("is-active"));
  scenes[name].classList.add("is-active");
  scene = name;
}

function applyTheme(c) {
  const r = document.documentElement.style;
  r.setProperty("--bg", c.bg);
  r.setProperty("--card", c.card);
  r.setProperty("--accent", c.accent);
  r.setProperty("--ink", c.ink);
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", c.bg);
}

// --------------------------------------------------------------------------
// INTRO
// --------------------------------------------------------------------------
function startIntro() {
  show("intro");
  introAt = Date.now();
  track("intro_shown");
  setTimeout(() => $("introTitle").classList.add("show"), 450);
  setTimeout(() => $("introSub").classList.add("show"), 1100);
  const go = () => {
    scenes.intro.removeEventListener("click", go);
    // How long the envelope held her before she opened it.
    track("intro_dismiss", null, Date.now() - introAt);
    enterDeck();
  };
  // small delay so the very first paint tap doesn't skip the intro instantly
  setTimeout(() => scenes.intro.addEventListener("click", go), 700);
}

// --------------------------------------------------------------------------
// DECK
// --------------------------------------------------------------------------
const CARD_W = 240;
const CARD_H = 150;

// How many times the dodger will bolt this run — rolled fresh per deck so the
// gag never lands on a predictable count.
let dodgeTarget = 0;

const randIn = (lo, hi) => lo + Math.random() * (hi - lo);

// Place a card by transform only, so pile scatter / dodge / shake compose
// instead of overwriting each other.
function place(card, tx, ty, rot) {
  card.style.setProperty("--tx", tx + "px");
  card.style.setProperty("--ty", ty + "px");
  if (rot !== undefined) card.style.setProperty("--rot", rot + "deg");
}

function buildDeck() {
  // The countdown belongs to the "today" screen only. Leaving it running
  // behind the deck would drag her back here mid-read when it expires.
  stopCountdown();
  $("deckTitle").textContent = data.title;
  const wrap = $("cards");
  wrap.innerHTML = "";
  cards = [];
  dodgesDone = 0;

  const lo = data.dodge_min ?? 3;
  const hi = data.dodge_max ?? 5;
  dodgeTarget = Math.floor(randIn(lo, hi + 1));

  const n = letterCount();
  // Resume where the server says she left off, not at zero: otherwise a
  // reload on day 4 would march her back through letters 1-3.
  current = typeof data.resume === "number" ? data.resume : 0;
  if (current >= n) current = n;

  // dodgeTarget is rolled here, client-side, so the server cannot infer it.
  // Without it a later "dodges_done: 3" is uninterpretable — you cannot tell
  // whether the card relented or she gave up.
  track("deck_built", {
    n: n,
    unlocked: data.unlocked,
    dodge_target: dodgeTarget,
    dodger_index: data.dodger_index,
  });

  for (let i = 0; i < n; i++) {
    const card = document.createElement("div");
    card.className = "letter-card";
    card.dataset.index = String(i);
    card.innerHTML =
      '<div class="flap"></div>' +
      '<div class="seal">' + (i + 1) + "</div>" +
      '<div class="label"></div>';

    // A loose, hand-dropped pile around the centre: small random offsets and
    // a tilt per card, with a slight downward drift so lower cards peek out.
    const rot = randIn(-13, 13);
    card.dataset.homeX = String(randIn(-26, 26));
    card.dataset.homeY = String(randIn(-30, 30) + (i - (n - 1) / 2) * 11);
    card.dataset.homeRot = String(rot);

    // start off-screen right, keeping the tilt, then slide into the pile
    place(card, window.innerWidth + 320, Number(card.dataset.homeY), rot);
    wrap.appendChild(card);
    cards.push(card);

    card.addEventListener("click", () => onCardTap(i));
  }

  // Hover-capable pointers only. On touch, pointermove fires alongside click
  // for a single tap, which would burn two dodges on one press.
  if (window.matchMedia("(hover: hover) and (pointer: fine)").matches) {
    wrap.addEventListener("pointermove", onHover);
  }

  refreshStates();
  show("deck");

  cards.forEach((card, i) => {
    setTimeout(() => {
      place(card, Number(card.dataset.homeX), Number(card.dataset.homeY));
      // A card that arrived since her last visit blooms as it lands.
      if (arrivals.indexOf(i) >= 0) {
        card.classList.remove("arriving");
        void card.offsetWidth;
        card.classList.add("arriving");
      }
    }, 110 * i + 80);
  });
  // One bloom per arrival, not one per deck rebuild.
  arrivals = [];
}

function refreshStates() {
  const live = nextOpenable();
  cards.forEach((card, i) => {
    card.classList.remove("active", "locked", "opened", "sealed",
                          "read-mark", "fav-mark");
    const label = card.querySelector(".label");
    card.style.zIndex = String(100 - i);

    if ((data.letters[i] || {}).favorite) card.classList.add("fav-mark");

    if (isSealed(i)) {
      // Not yet released. Deliberately still shown, so the stack of what is
      // coming is visible — but it carries no text to reveal.
      card.classList.add("sealed");
      label.textContent = "sealed";
    } else if (isRead(i)) {
      card.classList.add("opened", "read-mark");
      label.textContent = "Letter " + (i + 1);
      // Read letters sail off so the pile never hides the live one.
      //
      // They are deliberately NOT left stacked in the centre as a tappable
      // archive: ten 240x150 cards scattered within ~50px all overlap, and
      // whichever paints last swallows every tap. That is what made "read
      // again" only ever open the last letter. Re-reading lives in the
      // archive list instead, which can actually address each letter.
      card.style.zIndex = "1";
      place(card, -(window.innerWidth + 320), Number(card.dataset.homeY));
    } else if (i === live) {
      card.classList.add("active");
      label.textContent = "Letter " + (i + 1) + " — tap to open";
      card.style.zIndex = "300";
    } else {
      // Unlocked, unread, but not her turn in the reading order.
      card.classList.add("locked");
      label.textContent = "Letter " + (i + 1);
    }
  });

  if (live >= 0) current = live;
  // Only offer the archive once there is actually something in it.
  $("deckArchive").style.display =
    archiveIndices("all").length ? "block" : "none";
  $("deckHint").textContent =
    live >= 0
      ? "Open letter " + (live + 1)
      : data.all_unlocked
        ? "Every letter is yours now"
        : "That's all for today";
}

function isDodger(i) {
  return i + 1 === data.dodger_index;
}

// Hurl the card to a random spot anywhere sensible on screen — not a fixed
// nudge away from the finger, which always landed it in the same place.
function bolt(card) {
  const W = window.innerWidth;
  const H = window.innerHeight;
  const padX = 14;
  const topLimit = 96;   // clear the title
  const botLimit = 86;   // clear the hint

  const minCx = Math.min(padX + CARD_W / 2, W / 2);
  const maxCx = Math.max(W - padX - CARD_W / 2, W / 2);
  const minCy = Math.min(topLimit + CARD_H / 2, H / 2);
  const maxCy = Math.max(H - botLimit - CARD_H / 2, H / 2);

  const rect = card.getBoundingClientRect();
  const curCx = rect.left + rect.width / 2;
  const curCy = rect.top + rect.height / 2;

  // Insist on a visible jump; fall back to whatever we have after a few tries.
  let cx = curCx;
  let cy = curCy;
  for (let t = 0; t < 14; t++) {
    cx = randIn(minCx, maxCx);
    cy = randIn(minCy, maxCy);
    if (Math.hypot(cx - curCx, cy - curCy) > Math.min(150, W * 0.35)) break;
  }

  card.classList.add("dodging");
  place(card, cx - W / 2, cy - H / 2, randIn(-22, 22));
  setTimeout(() => card.classList.remove("dodging"), 300);
}

const TAUNTS = [
  "Not so fast…",
  "Nope.",
  "Catch me.",
  "Listen..",
  "Almost!",
  "Try again.",
];

// Returns true if the card ran instead of opening.
// `via` is tracked here rather than in onCardTap because onHover also calls
// this, and a desktop dodge never passes through the tap handler at all.
function tryDodge(i, via) {
  if (!isDodger(i) || dodgesDone >= dodgeTarget) return false;
  bolt(cards[i]);
  dodgesDone += 1;
  nag(TAUNTS[Math.min(dodgesDone - 1, TAUNTS.length - 1)], false);
  track("card_tap", {
    dodges_done: dodgesDone,
    dodge_target: dodgeTarget,
    via: via || "tap",
  }, null, i, "dodge");
  return true;
}

function onHover(e) {
  if (busy || !isDodger(current) || dodgesDone >= dodgeTarget) return;
  const card = cards[current];
  if (!card) return;
  const rect = card.getBoundingClientRect();
  const cx = rect.left + rect.width / 2;
  const cy = rect.top + rect.height / 2;
  if (Math.hypot(cx - e.clientX, cy - e.clientY) < 120)
    tryDodge(current, "hover");
}

function onCardTap(i) {
  if (busy || !scenes.deck.classList.contains("is-active")) return;

  // Not released yet → the countdown replaces "Listen.....", because the
  // problem is not that she is out of order, it is that there is nothing
  // there to read.
  if (isSealed(i)) {
    nag(data.next_unlock_at ? "sealed · " + untilNext() : "not yet", false);
    track("card_tap", { current: current }, null, i, "sealed");
    wiggleActive();
    return;
  }

  // Already read → let her back in. Once a letter has been opened it belongs
  // to her; re-reading is the point of keeping it.
  if (isRead(i)) {
    track("card_tap", { current: current }, null, i, "already_read");
    openLetter(i);
    return;
  }

  const live = nextOpenable();

  // Unread but out of order → enforce the reading order.
  if (i !== live) {
    nag(i === live + 1 ? "Listen....." : "Listen..");
    track("card_tap", { current: live, delta: i - live },
          null, i, "wrong_card");
    wiggleActive();
    return;
  }

  // Too-fast guard: hammering the active card also earns a "Listen.."
  const now = Date.now();
  if (now - lastTap < 350) {
    track("card_tap", { gap_ms: now - lastTap }, null, i, "too_fast");
    lastTap = now;
    nag("Listen..");
    return;
  }
  lastTap = now;

  // The dodger plays hard to get before letting you in. It logs its own event.
  if (tryDodge(i, "tap")) return;

  track("card_tap", null, null, i, "open");
  openLetter(i);
}

let nagTimer = null;
function nag(text, big = true) {
  const el = $("nag");
  const span = $("nagText");
  span.textContent = text;
  span.style.fontSize = big ? "34px" : "27px";
  el.classList.remove("show");
  // reflow to restart the animation
  void el.offsetWidth;
  el.classList.add("show");
  clearTimeout(nagTimer);
  nagTimer = setTimeout(() => el.classList.remove("show"), 1200);
}

function wiggleActive() {
  const card = cards[current];
  if (!card) return;
  card.classList.remove("wiggle");
  void card.offsetWidth;
  card.classList.add("wiggle");
}

// --------------------------------------------------------------------------
// READER
// --------------------------------------------------------------------------
// Past this many words, centred display stops reading like a letter and
// starts reading like a monument.
const LONG_WORDS = 60;

function updateScrollCue() {
  const body = $("readerBody");
  const paper = document.querySelector(".paper");
  const more = body.scrollHeight - body.clientHeight - body.scrollTop > 24;
  paper.classList.toggle("more", more);
}

function openLetter(i) {
  busy = true;
  const text = letterText(i);
  $("readerTitle").textContent =
    data.title + " — Letter " + (i + 1) + " of " + letterCount();
  const el = $("readerBody");
  el.textContent = text;
  el.classList.toggle("long", text.split(/\s+/).length > LONG_WORDS);
  syncReactions(i);
  readingIndex = i;
  readStart = Date.now();
  hiddenMs = 0;
  hiddenAt = 0;
  track("letter_open", { chars: text.length, words: text.split(/\s+/).length },
        null, i);
  show("reader");
  // Each letter starts at its own beginning; otherwise letter 2 opens at
  // whatever offset letter 1 was left scrolled to.
  requestAnimationFrame(() => {
    el.scrollTop = 0;
    updateScrollCue();
  });
  setTimeout(() => (busy = false), 450);
}

$("readerBody").addEventListener("scroll", updateScrollCue, { passive: true });
window.addEventListener("resize", () => {
  if (scenes.reader.classList.contains("is-active")) updateScrollCue();
});

async function closeReader() {
  // Logged before anything advances, and keyed on readingIndex rather than
  // `current`, so the number survives a replay or an out-of-order re-read.
  const justRead = readingIndex;
  if (readingIndex >= 0) {
    const el = $("readerBody");
    const span = el.scrollHeight - el.clientHeight;
    track("letter_close", {
      hidden_ms: Math.round(hiddenMs),
      // Hidden time is subtracted from `ms`: a phone locking mid-letter would
      // otherwise report a 40-minute read and wreck the median.
      scroll_frac: span > 0 ? Math.round((el.scrollTop / span) * 100) / 100 : 1,
    }, Date.now() - readStart - hiddenMs, readingIndex);
    readingIndex = -1;
  }

  // Start the too-fast clock here: lunging at the next letter the instant the
  // last one is sealed is exactly the "slow down" case.
  lastTap = Date.now();

  // Persist the read so a reload resumes here instead of at letter 1. Only
  // the first read needs recording.
  if (justRead >= 0 && !isRead(justRead)) {
    data.letters[justRead].read = true;
    data.read_count = (data.read_count || 0) + 1;
    await post("api/read", { i: justRead });
  }

  const live = nextOpenable();
  if (live >= 0) {
    // More available right now — back to the deck.
    current = live;
    refreshStates();
    show("deck");
    return;
  }

  if (data.all_unlocked) {
    // Everything released and everything read: the real ending.
    show("deck");
    setTimeout(celebrate, 150);
    return;
  }

  // Caught up for now, but more is coming.
  showToday();
}

$("readerNext").addEventListener("click", () => {
  if (!scenes.reader.classList.contains("is-active")) return;
  closeReader();
});

// --------------------------------------------------------------------------
// COUNTDOWN
//
// The server sends next_unlock_at (epoch seconds) and its own server_now. We
// hold the offset between the two so a phone with a wrong clock still shows a
// correct remaining time — and in any case the server is the one that decides
// what is unlocked, so a fiddled clock buys nothing.
// --------------------------------------------------------------------------
let clockSkew = 0;       // serverNow - clientNow, in seconds
let cdTimer = null;

function serverNow() {
  return Date.now() / 1000 + clockSkew;
}

function secsToNext() {
  if (!data || !data.next_unlock_at) return 0;
  return Math.max(0, data.next_unlock_at - serverNow());
}

function fmtGap(s) {
  s = Math.max(0, Math.floor(s));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? h + ":" + pad(m) + ":" + pad(sec) : pad(m) + ":" + pad(sec);
}

function untilNext() {
  return fmtGap(secsToNext());
}

function stopCountdown() {
  clearInterval(cdTimer);
  cdTimer = null;
}

function startCountdown() {
  stopCountdown();
  const tick = async () => {
    const left = secsToNext();
    $("cdTime").textContent = left > 0 ? fmtGap(left) : "00:00";
    if (left > 0) return;
    // The wait is over. Ask the server — never just unlock locally.
    stopCountdown();
    if (await refresh()) {
      if (data.newly_unlocked && data.newly_unlocked.length) {
        await playUnlock(data.newly_unlocked);
        buildDeck();
      } else {
        startCountdown();
      }
    }
  };
  tick();
  cdTimer = setInterval(tick, 1000);
}

// --------------------------------------------------------------------------
// END OF TODAY
// --------------------------------------------------------------------------
function showToday() {
  show("today");
  $("todayTitle").classList.remove("show");
  $("today").querySelector(".today-sub").classList.remove("show");
  $("countdown").classList.remove("show");
  void $("todayTitle").offsetWidth;
  setTimeout(() => $("todayTitle").classList.add("show"), 120);
  setTimeout(
    () => $("today").querySelector(".today-sub").classList.add("show"), 420);
  setTimeout(() => $("countdown").classList.add("show"), 760);
  track("day_done", { read: data.read_count, total: letterCount() });
  startCountdown();
}

$("todayBack").addEventListener("click", () => {
  stopCountdown();
  buildDeck();
});
$("todayFavs").addEventListener("click", () => showList("all", "today"));

// --------------------------------------------------------------------------
// UNLOCK ANIMATION
// --------------------------------------------------------------------------
// Indices whose card should bloom the next time the deck is built.
let arrivals = [];

function playUnlock(indices) {
  return new Promise((resolve) => {
    const n = indices.length;
    $("unlockText").textContent =
      n > 1 ? n + " new letters have arrived" : "A new letter has arrived";
    const fx = $("unlockFx");
    fx.classList.add("show");
    track("unlock_shown", { n: n, first: indices[0] });
    // Tell the server it has been played, so it does not replay next load.
    post("api/seen", { seen: indices });
    if (data.newly_unlocked) data.newly_unlocked = [];
    // Carry the indices through so the deck can bloom the actual cards once
    // the overlay clears.
    arrivals = indices.slice();
    setTimeout(() => {
      fx.classList.remove("show");
      resolve();
    }, 1900);
  });
}

// --------------------------------------------------------------------------
// REACTIONS
// --------------------------------------------------------------------------
const HOLD_MS = 550;
let holdTimer = null;   // the long-press timer
let holdGrow = null;    // the progress-bar interval, tracked separately
let holdFired = false;

// localStorage throws outright in iOS private browsing and when storage is
// blocked, so the hint state must never be read or written unguarded.
function recall(key) {
  try {
    return localStorage.getItem(key);
  } catch (_) {
    return null;
  }
}

function remember(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (_) {}
}

function syncReactions(i) {
  const L = data.letters[i] || {};
  $("likeBtn").classList.toggle("on", !!L.liked);
  $("favBtn").classList.toggle("on", !!L.favorite);
  $("favBtn").querySelector(".rlabel").textContent =
    L.favorite ? "Saved" : "Hold to save";
  // The long-press is an invisible affordance, so the hint stays until she
  // has actually used it once.
  const known = recall("letters_fav_hint") === "1";
  $("reactHint").classList.toggle("gone", known || !!L.favorite);
}

async function react(i, kind, on) {
  const L = data.letters[i];
  if (!L) return;
  // Optimistic, then reconciled from the response: a heart must feel instant.
  L[kind === "like" ? "liked" : "favorite"] = on;
  syncReactions(i);
  const res = await post("api/react", { i: i, kind: kind, on: on });
  // Not "react": that name is reserved for the server-side record, and the
  // ingest allowlist rejects a client claiming a server event.
  track("react_tap", { kind: kind, on: on }, null, i);
  if (!res || !res.ok) {
    // Server refused (locked, or offline) — put it back.
    L[kind === "like" ? "liked" : "favorite"] = !on;
    syncReactions(i);
    return;
  }
  try {
    const out = await res.json();
    const favs = out.favorites || [];
    const likes = out.likes || [];
    data.letters.forEach((l, idx) => {
      l.liked = likes.indexOf(idx) >= 0;
      l.favorite = favs.indexOf(idx) >= 0;
    });
    data.favorites = favs;
    syncReactions(i);
  } catch (_) {}
}

$("likeBtn").addEventListener("click", () => {
  if (readingIndex < 0) return;
  const on = !(data.letters[readingIndex] || {}).liked;
  $("likeBtn").classList.remove("pulse");
  void $("likeBtn").offsetWidth;
  if (on) $("likeBtn").classList.add("pulse");
  react(readingIndex, "like", on);
});

// Long-press to favourite. Pointer events cover mouse and touch together;
// the CSS kills the iOS callout menu that a long hold would otherwise raise.
function holdStart(e) {
  if (readingIndex < 0) return;
  e.preventDefault();
  holdFired = false;
  const btn = $("favBtn");
  const started = Date.now();
  btn.classList.add("holding");
  // Two separate module-level handles. They must NOT be hung off the timeout:
  // in a browser setTimeout returns a number, and this file is strict mode, so
  // `holdTimer.grow = grow` throws TypeError and kills the whole gesture.
  holdGrow = setInterval(() => {
    const pct = Math.min(100, ((Date.now() - started) / HOLD_MS) * 100);
    btn.style.setProperty("--hold", pct + "%");
  }, 30);
  holdTimer = setTimeout(() => {
    clearInterval(holdGrow);
    holdGrow = null;
    holdTimer = null;
    holdFired = true;
    btn.classList.remove("holding");
    btn.style.removeProperty("--hold");
    btn.classList.remove("pulse");
    void btn.offsetWidth;
    btn.classList.add("pulse");
    remember("letters_fav_hint", "1");
    react(readingIndex, "favorite",
          !(data.letters[readingIndex] || {}).favorite);
  }, HOLD_MS);
}

function holdEnd() {
  const btn = $("favBtn");
  if (holdGrow !== null) {
    clearInterval(holdGrow);
    holdGrow = null;
  }
  if (holdTimer !== null) {
    clearTimeout(holdTimer);
    holdTimer = null;
  }
  btn.classList.remove("holding");
  btn.style.removeProperty("--hold");
  // A plain tap is not a favourite — say so rather than doing nothing, or the
  // button looks broken.
  if (!holdFired) nagHint();
}

function nagHint() {
  const hint = $("reactHint");
  hint.classList.remove("gone");
  hint.textContent = "Hold it down to save this one.";
  clearTimeout(nagHint.t);
  nagHint.t = setTimeout(() => {
    hint.textContent =
      "Press and hold ★ to keep a letter in your favourites.";
  }, 2200);
}

["pointerdown"].forEach((ev) =>
  $("favBtn").addEventListener(ev, holdStart));
["pointerup", "pointerleave", "pointercancel"].forEach((ev) =>
  $("favBtn").addEventListener(ev, holdEnd));
$("favBtn").addEventListener("contextmenu", (e) => e.preventDefault());

// --------------------------------------------------------------------------
// ARCHIVE
//
// The re-reading surface. Every letter she has already been given is listed
// here and individually addressable, which the scattered deck pile cannot do.
// "all" lists everything unlocked; "favs" narrows to the hearted ones.
// --------------------------------------------------------------------------
let listFrom = "deck";
let listMode = "all";

// Indices she is allowed to re-read: unlocked, and actually opened at least
// once. An unread-but-unlocked letter still belongs to the deck, in order.
function archiveIndices(mode) {
  const out = [];
  for (let i = 0; i < letterCount(); i++) {
    if (isSealed(i) || !isRead(i)) continue;
    if (mode === "favs" && !(data.letters[i] || {}).favorite) continue;
    out.push(i);
  }
  return out;
}

function showList(mode, from) {
  listMode = mode || "all";
  if (from) listFrom = from;
  // Otherwise a countdown started on the "today" screen keeps ticking and
  // yanks her out of the archive the moment it expires.
  stopCountdown();

  $("tabAll").classList.toggle("on", listMode === "all");
  $("tabFavs").classList.toggle("on", listMode === "favs");

  const items = archiveIndices(listMode);
  const list = $("favsList");
  list.innerHTML = "";

  if (!items.length) {
    const p = document.createElement("p");
    p.className = "favs-empty";
    p.textContent = listMode === "favs"
      ? "Nothing saved yet. Open a letter and hold ★ to keep it here."
      : "Nothing to re-read yet. Letters appear here once you have opened them.";
    list.appendChild(p);
  } else {
    items.forEach((i) => {
      const L = data.letters[i] || {};
      const item = document.createElement("div");
      item.className = "fav-item";
      const b = document.createElement("b");
      b.textContent = "Letter " + (i + 1) +
        (L.favorite ? "  ★" : "") + (L.liked ? "  ♡" : "");
      const s = document.createElement("span");
      // textContent, never innerHTML: operator-authored text, but there is no
      // reason to let markup through.
      s.textContent = letterText(i);
      item.appendChild(b);
      item.appendChild(s);
      item.addEventListener("click", () => openLetter(i));
      list.appendChild(item);
    });
  }
  track("favs_shown", { n: items.length, mode: listMode });
  show("favs");
}

$("tabAll").addEventListener("click", () => showList("all"));
$("tabFavs").addEventListener("click", () => showList("favs"));

$("favsBack").addEventListener("click", () => {
  if (listFrom === "today") showToday();
  else if (listFrom === "party") celebrate();
  else buildDeck();
});
$("partyFavs").addEventListener("click", () => showList("all", "party"));
$("deckArchive").addEventListener("click", () => showList("all", "deck"));

// --------------------------------------------------------------------------
// PARTY
// --------------------------------------------------------------------------
let confettiRAF = null;
function celebrate() {
  stopCountdown();
  show("party");
  track("finished", {
    total: letterCount(),
    dodges_done: dodgesDone,
    dodge_target: dodgeTarget,
  });
  flush();   // the one event worth sending the instant it happens
  setTimeout(() => $("partyTitle").classList.add("show"), 250);
  runConfetti();
}

function runConfetti() {
  const canvas = $("confetti");
  const ctx = canvas.getContext("2d");
  const W = (canvas.width = window.innerWidth);
  const H = (canvas.height = window.innerHeight);
  const colors = [
    data.colors.card,
    data.colors.accent,
    "#ffd24d",
    "#4ecaff",
    "#8bff8b",
  ];
  const pieces = [];
  for (let i = 0; i < 140; i++) {
    pieces.push({
      x: Math.random() * W,
      y: -Math.random() * H,
      s: 6 + Math.random() * 9,
      vy: 90 + Math.random() * 170,
      vx: (Math.random() - 0.5) * 70,
      rot: Math.random() * Math.PI,
      vr: (Math.random() - 0.5) * 6,
      c: colors[(Math.random() * colors.length) | 0],
    });
  }
  let last = performance.now();
  const tick = (t) => {
    const dt = Math.min(0.05, (t - last) / 1000);
    last = t;
    ctx.clearRect(0, 0, W, H);
    let alive = false;
    for (const p of pieces) {
      p.y += p.vy * dt;
      p.x += p.vx * dt;
      p.rot += p.vr * dt;
      if (p.y < H + 20) alive = true;
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.rot);
      ctx.fillStyle = p.c;
      ctx.fillRect(-p.s / 2, -p.s / 2, p.s, p.s * 0.6);
      ctx.restore();
    }
    if (alive) confettiRAF = requestAnimationFrame(tick);
  };
  cancelAnimationFrame(confettiRAF);
  confettiRAF = requestAnimationFrame(tick);
}

// "Read again" after the finale goes to the archive list, not back to the
// deck. Rebuilding the deck there showed ten already-read cards sailed
// off-screen with nothing to open, and the pile could not address them
// individually anyway. The track event keeps its original name so the
// analytics history stays comparable.
$("partyFavs").addEventListener("click", () => {
  // Deliberately NOT a new RUN_ID: reading them twice in one sitting is one
  // visit, and minting a run here would inflate the visit count.
  track("replay", { at: current });
  cancelAnimationFrame(confettiRAF);
});

// --------------------------------------------------------------------------
// BOOT
// --------------------------------------------------------------------------
const OFFLINE = {
  title: "Letters",
  colors: { bg: "#17060f", card: "#dc2d6b", accent: "#ffb8d1", ink: "#2a0a16" },
  dodger_index: 3,
  dodge_min: 3,
  dodge_max: 5,
  letters: ["Could not reach the server. Please try again."],
};

// Returns true once the letters are in hand; false means still locked.
async function loadLetters() {
  const res = await fetch(BASE + "api/letters", { cache: "no-store" });
  if (res.status === 401) return false;
  data = await res.json();
  // Anchor the countdown to the server's clock, not the device's.
  syncClock();
  return true;
}

// Where a returning visit should land. Called after the intro, and directly
// on reload once the intro has already been seen this run.
async function enterDeck() {
  // A letter that arrived while she was away announces itself first.
  if (data.newly_unlocked && data.newly_unlocked.length &&
      data.read_count > 0) {
    await playUnlock(data.newly_unlocked);
  } else if (data.newly_unlocked && data.newly_unlocked.length) {
    // First ever visit: the deck arriving IS the reveal, so just acknowledge
    // without an overlay on top of the intro.
    post("api/seen", { seen: data.newly_unlocked });
    data.newly_unlocked = [];
  }

  if (nextOpenable() < 0 && !data.all_unlocked && data.read_count > 0) {
    // Caught up, still waiting: straight to the countdown.
    buildDeck();
    showToday();
    return;
  }
  buildDeck();
}

function showLock(hint) {
  $("lockHint").textContent = hint || "";
  show("lock");
  // Autofocus is deliberately skipped: on mobile it yanks the keyboard up
  // over the message before it has been read.
}

$("lockForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const btn = $("lockBtn");
  const form = $("lockForm");
  const err = $("lockError");
  const value = $("lockInput").value;
  if (!value.trim() || btn.disabled) return;

  btn.disabled = true;
  err.textContent = "";
  try {
    const res = await fetch(BASE + "api/unlock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: "view", passphrase: value }),
    });
    if (res.ok) {
      $("lockInput").value = "";
      if (await loadLetters()) {
        applyTheme(data.colors);
        startIntro();
        return;
      }
    }
    const payload = await res.json().catch(() => ({}));
    err.textContent =
      res.status === 429
        ? payload.detail || "Too many attempts. Try again later."
        : payload.detail || "That isn't it.";
    form.classList.remove("wrong");
    void form.offsetWidth;
    form.classList.add("wrong");
  } catch (_) {
    err.textContent = "Could not reach the server.";
  } finally {
    btn.disabled = false;
  }
});

async function boot() {
  let auth = {};
  try {
    // ?s=app separates this from the admin page, which polls the same route.
    auth = await (
      await fetch(BASE + "api/auth?s=app", { cache: "no-store" })
    ).json();
  } catch (_) {
    track("offline");
    data = OFFLINE;
    applyTheme(data.colors);
    startIntro();
    return;
  }

  const locked = !!(auth.view_required && !auth.view_unlocked);
  track("boot", {
    locked: locked,
    w: window.innerWidth,
    h: window.innerHeight,
    dpr: window.devicePixelRatio || 1,
    standalone: !!(window.matchMedia &&
      window.matchMedia("(display-mode: standalone)").matches),
    sw: "serviceWorker" in navigator,
    tz: (Intl.DateTimeFormat().resolvedOptions().timeZone || "").slice(0, 60),
  });

  if (locked) {
    // Will 401 while locked — the arrival is recorded server-side by
    // page_open instead, so nothing is actually lost here.
    track("lock_shown");
    showLock(auth.view_hint);
    return;
  }

  try {
    if (!(await loadLetters())) {
      track("lock_shown");
      showLock(auth.view_hint);
      return;
    }
  } catch (_) {
    data = OFFLINE;
  }
  applyTheme(data.colors);
  startIntro();
}

// Hidden time is accumulated only while a letter is open, so a phone that
// locks mid-letter does not report the lock screen as reading time.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") {
    if (readingIndex >= 0) hiddenAt = Date.now();
    onLeave();
  } else if (hiddenAt) {
    hiddenMs += Date.now() - hiddenAt;
    hiddenAt = 0;
  }
});

// Best-effort abandon marker. iOS Safari drops this sometimes, which is why
// the stop point is derived server-side from letter_open instead.
let lastLeave = 0;
function onLeave() {
  const now = Date.now();
  if (now - lastLeave < 1000) return;   // one per app switch, not per listener
  lastLeave = now;
  track("leave", { scene: scene, current: current, reading: readingIndex });
  flush(true);
}
window.addEventListener("pagehide", onLeave);

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () =>
    navigator.serviceWorker.register(BASE + "sw.js").catch(() => {})
  );
}

boot();
