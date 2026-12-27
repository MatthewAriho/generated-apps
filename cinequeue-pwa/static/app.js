/* CineQueue PWA — thin client, all logic in the API */
"use strict";

const API = "api";
const TABS = [["watch", "Watch", "screen"], ["suggest", "Suggest", "cards"], ["downloads", "Downloads", "down"],
              ["friends", "Friends", "people"], ["stats", "Stats", "bars"]];

// ── Helpers ─────────────────────────────────────────────────────────────────
async function api(path, method = "GET", body) {
  let r;
  try {
    r = await fetch(`${API}/${path}`, {
      method, keepalive: method !== "GET",      // still sent if the app is being closed
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body && JSON.stringify(body),
    });
  } catch { throw new Error("Couldn’t reach CineQueue."); }
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Something went wrong.");
  return data;
}

const proxied = (url) => `${API}/poster?url=${encodeURIComponent(url)}`;
const blank = (title) => `<div class="poster blank" aria-hidden="true">${esc(title)}</div>`;
function poster(m) {
  return m.poster_url
    ? `<img class="poster" src="${esc(proxied(m.poster_url))}" alt="" loading="lazy" data-title="${esc(m.title)}">`
    : blank(m.title);
}
// A poster that won't load becomes a plain titled card instead of a broken image.
document.addEventListener("error", (e) => {
  if (e.target.matches?.("img.poster")) e.target.outerHTML = blank(e.target.dataset.title);
  else if (e.target.matches?.(".card img, img.face")) e.target.remove();
}, true);

const hours = (min) => !min ? "" : min < 60 ? `${min} min` : `${Math.floor(min / 60)} h${min % 60 ? ` ${min % 60} min` : ""}`;
const facts = (...xs) => xs.filter(Boolean).join(", ");
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
function country(code) {
  const c = { UK: "GB" }[code] || code;
  try { return new Intl.DisplayNames(["en"], { type: "region" }).of(c); } catch { return code; }
}
function ago(iso) {
  const min = Math.round((Date.now() - new Date(iso)) / 60000);
  if (!iso || isNaN(min)) return "";
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  if (min < 60 * 24) return `${Math.round(min / 60)} h ago`;
  const days = Math.round(min / 1440);
  return days === 1 ? "yesterday" : days < 30 ? `${days} days ago`
    : new Date(iso).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" });
}
const frames = (pct, n = 22) => {
  const on = pct > 0 ? Math.max(1, Math.round(n * Math.min(pct, 100) / 100)) : 0;
  return `<div class="frames" role="img" aria-label="${Math.round(pct)} percent">${
    Array.from({ length: n }, (_, i) => `<i${i < on ? ' class="on"' : ""}></i>`).join("")}</div>`;
};
const failed = (e, act) => empty("That didn’t load", e.message, button("Try again", act));

// ── Moving around ───────────────────────────────────────────────────────────
let tab = "watch";          // the tab underneath
let page = null;            // a pushed page on top of it: settings, logs, friend
const shown = () => page || tab;
const SCREENS = {};         // name -> { draw(), load() }

function header(title, buttons = "", { pushed = false } = {}) {
  return pushed
    ? `<header class="top pushed">${iconButton("back", "Back", "close")}<h1>${esc(title)}</h1>${buttons}</header>`
    : `<header class="top band"><h1>${esc(title)}</h1>${buttons}${iconButton("gear", "Settings", "settings")}</header>`;
}

function setView(html) {
  $("#view").innerHTML = html;
  $("#nav").hidden = !!page;
  $("#snack").className = page ? "low" : tab === "suggest" ? "high" : "";
  paintStatusBar();
}
// Redraw the scrolling part only, so the header and scroll position stay put.
function setBody(name, html) {
  if (shown() === name && $("#body")) $("#body").innerHTML = html;
}

function show(name) {
  tab = name;
  $("#nav").innerHTML = TABS.map(([id, label, i]) =>
    `<button data-act="tab" data-v="${id}"${id === tab ? ' aria-current="page"' : ""}>${icon(i, 23)}${label}</button>`).join("");
  SCREENS[name].draw();
  SCREENS[name].load();
}
ACT.tab = (el) => {
  if (el.dataset.v === tab) return $("#body")?.scrollTo({ top: 0, behavior: "smooth" });
  show(el.dataset.v);
};
function pushPage(name) {
  const under = page;
  page = name;
  pushLayer(() => { page = under; const s = SCREENS[shown()]; s.draw(); s.load(); });
  SCREENS[name].draw();
  SCREENS[name].load();
}
ACT.settings = () => pushPage("settings");

// ── Films ───────────────────────────────────────────────────────────────────
let films = [];             // what data-film numbers point at
const resetFilms = () => { films = []; };
function filmTile(m) {
  const seen = m.watched ? `<span class="seen">${icon("check", 16, 2.6)}</span>` : "";
  return `<button class="film" data-act="film" data-film="${films.push(m) - 1}">${poster(m)}${seen}
    <b>${esc(m.title)}</b><small>${esc(facts(m.year, hours(m.runtime)))}</small></button>`;
}

let openFilm = null;
ACT.film = (el) => showFilm(films[+el.dataset.film]);
function showFilm(m, fromDeck) {
  openFilm = m;
  const owned = m.on_plex || m.source === "plex";
  const status = m.watched ? facts("Seen", ago(m.watched_at)) : m.in_progress ? "Started" : "";
  const buttons = fromDeck ? "" : `<div class="btns">
    ${m.picked ? button("Take off watchlist", "unpick", "") : ""}
    ${owned ? "" : button("Download", "download")}</div>`;
  openSheet(m.title, `
    <div class="about">${poster(m)}<div>
      <p>${esc(facts(m.year, hours(m.runtime)))}</p>
      <p>${esc(facts(...(m.genres?.length ? m.genres : [m.genre !== "Unknown" && m.genre])))}</p>
      <p>${esc(m.country && m.country !== "?" ? country(m.country) : "")}</p>
      ${m.rating ? `<p>Rated ${Number(m.rating).toFixed(1)}</p>` : ""}
      <p class="strong">${owned ? "On Plex" : "Not on Plex"}</p>${status ? `<p class="muted">${esc(status)}</p>` : ""}
    </div></div>
    ${m.overview ? `<p class="story">${esc(m.overview)}</p>` : ""}
    ${m.director && m.director !== "Unknown" ? `<p class="story"><span class="muted">Directed by</span> ${esc(m.director)}</p>` : ""}
    ${m.cast?.length ? `<p class="muted">With ${esc(m.cast.join(", "))}</p>` : ""}${buttons}`);
}

ACT.download = async () => {
  const m = openFilm;
  await closeLayer();
  // Nothing is sent until the message goes away, so Undo really does undo.
  snack(`Downloading ${m.title}`, { action: "Undo", later: async () => {
    try {
      await api("downloads", "POST", { title: m.title, year: m.year || "", genre: m.genre || "", director: m.director || "",
        poster_url: m.poster_url || "", source: m.source || "", tmdb_id: m.tmdb_id || null });
      if (shown() === "downloads") loadDownloads();
    } catch (e) { problem(e); }
  } });
};
ACT.unpick = async () => {
  const m = openFilm;
  await closeLayer();
  watch.picks = watch.picks.filter((p) => p.key !== m.key);
  drawWatch();
  snack(`${m.title} is off your watchlist`, { action: "Undo",
    onAction: () => { watch.picks.unshift(m); drawWatch(); },
    later: () => api("suggest/undo", "POST", { key: m.key }).catch((e) => { problem(e); SCREENS.watch.load(); }) });
};

// ── Watch ───────────────────────────────────────────────────────────────────
const SORTS = [["random", "Shuffled"], ["plex_date", "Date added to Plex"], ["lb_date", "Date added to Letterboxd"],
               ["runtime", "Length"], ["foreign", "Not in English first"]];
const ORDERS = { plex_date: ["Newest", "Oldest"], lb_date: ["Newest", "Oldest"], runtime: ["Longest", "Shortest"] };
const watch = { sort: "random", order: "", hideSeen: localStorage.getItem("cq_hide_watched") === "1",
                plex: null, rec: [], picks: [], finding: false, q: "", hits: null, error: null, turn: 0 };

SCREENS.watch = { draw: drawWatchPage, load: loadWatch };
function drawWatchPage() {
  setView(watch.finding
    ? `<header class="top band finding"><input id="find" class="find" type="search" enterkeyhint="search" aria-label="Search films"
         placeholder="Title, director or year" value="${esc(watch.q)}" autocomplete="off">${iconButton("x", "Close search", "endFind")}</header>
       <main id="body" class="body"></main>`
    : `${header("Watch", iconButton("search", "Search", "find") +
         iconButton("filter", "Sort and filter", "watchFilter", watch.sort !== "random" || watch.hideSeen))}<main id="body" class="body"></main>`);
  drawWatch();
}
async function loadWatch() {
  const turn = ++watch.turn;
  if (watch.finding) {
    if (!watch.q.trim()) { watch.hits = null; return drawWatch(); }
    try {
      const d = await api(`movies/search?q=${encodeURIComponent(watch.q)}&source=all&hide_watched=${watch.hideSeen}`);
      if (turn === watch.turn) { watch.hits = d.movies; watch.error = null; }
    } catch (e) { watch.error = e; }
    return drawWatch();
  }
  const q = `sort=${watch.sort}&order=${watch.order}`;
  try {
    const [plex, rec, picks] = await Promise.all([
      api(`movies/watch?count=12&${q}&source=plex&hide_watched=${watch.hideSeen}`),
      api(`movies/watch?count=30&${q}&source=recommend`),
      api("watchlist")]);
    if (turn !== watch.turn) return;
    const key = (m) => `${m.title.toLowerCase()}|${m.year || ""}`;
    const used = new Set([...plex.movies, ...picks.movies].map(key));
    Object.assign(watch, { plex: plex.movies, picks: picks.movies, error: null,
      rec: rec.movies.filter((m) => !used.has(key(m))).slice(0, 12) });
  } catch (e) { watch.error = e; }
  drawWatch();
}
function drawWatch() {
  if (shown() !== "watch") return;
  resetFilms();
  const shelf = (title, list, extra = "") => !list.length ? "" :
    `<section class="shelf"><div class="shelf-top"><h2>${title}</h2>${extra}</div><div class="reel">${list.map(filmTile).join("")}</div></section>`;
  let html;
  if (watch.error && (watch.finding || !watch.plex)) html = failed(watch.error, "watchLoad");
  else if (watch.finding) {
    html = !watch.hits ? "" : watch.hits.length ? `<div class="grid">${watch.hits.map(filmTile).join("")}</div>`
      : empty(`Nothing matches “${watch.q}”`);
  } else if (!watch.plex) html = "";
  else if (!watch.plex.length && !watch.rec.length && !watch.picks.length) {
    html = watch.hideSeen ? empty("You’ve seen everything here", "Turn off Hide seen films to show them again.", button("Sort and filter", "watchFilter"))
      : empty("No films yet", "Connect Plex or Letterboxd, then sync.", button("Open settings", "settings"));
  } else {
    const again = watch.sort === "random" ? '<button data-act="watchLoad">Shuffle</button>' : "";
    html = shelf("On Plex", watch.plex, again) + shelf("Your watchlist", watch.picks) + shelf("Recommended", watch.rec);
  }
  setBody("watch", html);
}
ACT.watchLoad = () => loadWatch();
ACT.find = () => { watch.finding = true; drawWatchPage(); $("#find").focus(); };
ACT.endFind = () => { Object.assign(watch, { finding: false, q: "", hits: null }); drawWatchPage(); loadWatch(); };
let findTimer;
document.addEventListener("input", (e) => {
  if (e.target.id !== "find") return;
  watch.q = e.target.value;
  clearTimeout(findTimer);
  findTimer = setTimeout(loadWatch, 250);
});

function options(name, act, list, chosen) {
  return `<label class="field">${esc(name)}<select data-pick="${act}">${list.map(([v, t]) =>
    `<option value="${esc(v)}"${v === chosen ? " selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
}
document.addEventListener("change", (e) => { const p = e.target.dataset?.pick; if (p) ACT[p](e.target, e.target.value); });

ACT.watchFilter = () => {
  const o = ORDERS[watch.sort];
  const order = watch.order || (watch.sort === "runtime" ? "asc" : "desc");
  openSheet("Sort and filter", `${options("Sort by", "watchSort", SORTS, watch.sort)}
    ${o ? `<div class="field">Show first<div style="margin-top:6px">${seg("Show first", "watchOrder", [["desc", o[0]], ["asc", o[1]]], order)}</div></div>` : ""}
    ${group("", [`<div class="row"><span class="name" id="hs">Hide seen films</span><button class="switch" role="switch" data-act="hideSeen"
      aria-checked="${watch.hideSeen}" aria-labelledby="hs"><i></i></button></div>`])}
    <div class="btns">${button("Done", "close")}</div>`);
};
const refilter = () => { ACT.watchFilter(); drawWatchPage(); loadWatch(); };
ACT.watchSort = (_, v) => { watch.sort = v; watch.order = ""; refilter(); };
ACT.watchOrder = (el) => { watch.order = el.dataset.v; refilter(); };
ACT.hideSeen = () => { watch.hideSeen = !watch.hideSeen; localStorage.setItem("cq_hide_watched", watch.hideSeen ? "1" : "0"); refilter(); };

// ── Suggest ─────────────────────────────────────────────────────────────────
const SWIPE = 90;           // px of drag that counts as a decision
const deck = { cards: [], log: [], state: {}, loading: false, failed: null, sending: Promise.resolve(), timer: null };

SCREENS.suggest = { draw: drawSuggest, load: () => { if (deck.cards.length < 5) dealMore(); } };
function drawSuggest() {
  const disc = (act, label, i, size, cls = "") =>
    `<button class="disc ${cls}" data-act="${act}" aria-label="${label}">${icon(i, size, 2.4)}</button>`;
  setView(`<main class="suggest"><div class="deck" id="deck"></div><div class="discs">
    ${disc("undoSwipe", "Undo", "undo", 22)}${disc("swipeNo", "Pass", "x", 34, "big no")}
    ${disc("swipeYes", "Add to watchlist", "heart", 34, "big yes")}${disc("swipeSeen", "Already seen", "eye", 24)}</div></main>`);
  drawDeck();
}

async function dealMore() {
  if (deck.loading) return;
  deck.loading = true;
  clearTimeout(deck.timer);
  try {
    await deck.sending;       // so the server knows about every swipe so far
    const d = await api(`suggest?n=8&holding=${encodeURIComponent(deck.cards.map((c) => c.key).join(","))}`);
    const have = new Set([...deck.cards, ...deck.log.map((l) => l.card)].map((c) => c.key));
    deck.cards.push(...d.cards.filter((c) => !have.has(c.key)));
    deck.state = d;
    deck.failed = null;
    if (d.building && deck.cards.length < 5) deck.timer = setTimeout(() => shown() === "suggest" && dealMore(), 3000);
  } catch (e) { deck.failed = e; }
  deck.loading = false;
  drawDeck();
}

function cardHTML(m) {
  const image = m.poster_large || (m.poster_url && proxied(m.poster_url));
  return `${image ? `<img src="${esc(image)}" alt="" draggable="false">` : ""}
    <div class="stamp yes">Watchlist</div><div class="stamp no">Pass</div>
    <div class="card-text"><h2 class="${m.title.length > 26 ? "long" : ""}">${esc(m.title)}</h2>
    <p>${esc(facts(m.year, hours(m.runtime), m.director && m.director !== "Unknown" && m.director))}</p>
    <p>${esc(facts(...(m.genres || [])))}</p><p class="where">${m.on_plex ? "On Plex" : "Not on Plex"}</p></div>`;
}
function deckEnd() {
  const s = deck.state, saved = deck.log.filter((l) => l.action === "yes").length;
  if (deck.failed) return failed(deck.failed, "deal");
  if (s.needs_key) return empty("Add TMDB to get suggestions", "A free TMDB key lets CineQueue find films based on what you watch.", button("Open settings", "settings"));
  if (s.building || !s.cards) return empty("Finding films for you", "The first time takes a minute or two.");
  if (s.error) return empty("No new films right now", s.error, button("Try again", "deal"));
  return empty("That’s the stack", saved ? `${plural(saved, "film")} added to your watchlist` : "", button("Look for more", "deal"));
}
ACT.deal = () => { deck.failed = null; deck.state = {}; drawDeck(); dealMore(); };

// Cards keep their elements between draws, so the one behind is already loaded.
function drawDeck() {
  const el = $("#deck");
  if (!el || shown() !== "suggest") return;
  let end = $(".deck-end", el);
  if (!end) { el.innerHTML = '<div class="deck-end"></div>'; end = el.firstChild; }
  const top = deck.cards.slice(0, 3);
  end.innerHTML = top.length ? "" : deckEnd();
  const old = new Map([...el.querySelectorAll(".card:not(.gone)")].map((c) => [c.dataset.key, c]));
  top.forEach((m, i) => {
    let c = old.get(m.key);
    old.delete(m.key);
    if (!c) {
      c = document.createElement("article");
      c.dataset.key = m.key;
      c.innerHTML = cardHTML(m);
      end.after(c);
      watchDrag(c);
    }
    c.className = `card ${["", "next", "last"][i]}`;
    c.style.cssText = `z-index:${3 - i}`;
    c.inert = i > 0;
  });
  old.forEach((c) => c.remove());
  for (const b of document.querySelectorAll(".disc")) b.disabled = b.dataset.act === "undoSwipe" ? !deck.log.length : !top.length;
}

function watchDrag(c) {
  let x0 = 0, y0 = 0, dx = 0, dy = 0, id = null;
  const stamp = (cls, v) => { $(cls, c).style.opacity = Math.max(0, Math.min(1, v)); };
  c.addEventListener("pointerdown", (e) => {
    if (id !== null || (e.pointerType === "mouse" && e.button)) return;
    id = e.pointerId; x0 = e.clientX; y0 = e.clientY; dx = dy = 0;
    c.setPointerCapture(id);
    c.classList.add("drag");
  });
  c.addEventListener("pointermove", (e) => {
    if (e.pointerId !== id) return;
    dx = e.clientX - x0; dy = e.clientY - y0;
    c.style.transform = `translate(${dx}px, ${dy * .4}px) rotate(${dx * .06}deg)`;
    stamp(".yes", dx / SWIPE); stamp(".no", -dx / SWIPE);
  });
  const end = (e) => {
    if (e.pointerId !== id) return;
    id = null;
    c.classList.remove("drag");
    if (e.type === "pointerup" && Math.abs(dx) > SWIPE) return swipe(dx > 0 ? "yes" : "no");
    c.style.transform = "";
    stamp(".yes", 0); stamp(".no", 0);
    if (e.type === "pointerup" && Math.hypot(dx, dy) < 8) showFilm(deck.cards[0], true);
  };
  c.addEventListener("pointerup", end);
  c.addEventListener("pointercancel", end);
}

const EXIT = { yes: "translate(130%, 40px) rotate(22deg)", no: "translate(-130%, 40px) rotate(-22deg)", seen: "translate(0, -120%)" };
function swipe(action) {
  const card = deck.cards.shift();
  if (!card) return;
  const el = $(`.card[data-key="${CSS.escape(card.key)}"]`);
  el.classList.add("gone");
  el.style.zIndex = 9;
  el.style.pointerEvents = "none";
  if (EXIT[action]) el.style.transform = EXIT[action];
  el.style.opacity = 0;
  setTimeout(() => el.remove(), 340);
  const entry = { card, action };
  deck.log.push(entry);
  drawDeck();
  if (action === "yes") snack(`${card.title} is on your watchlist`, { action: "Undo", onAction: () => undoSwipe(entry) });
  else if (action === "seen") snack(`${card.title} marked as seen`, { action: "Undo", onAction: () => undoSwipe(entry) });
  else endSnack();
  // One at a time and in order, so a quick undo can't overtake its own swipe.
  deck.sending = deck.sending.then(() => api("suggest/decide", "POST", { key: card.key, action })).catch((e) => {
    putBack(entry);
    problem(new Error(`${card.title} wasn’t saved. ${e.message}`));
  });
  if (deck.cards.length < 5) dealMore();
}
function putBack(entry) {
  if (!deck.log.includes(entry)) return false;
  deck.log = deck.log.filter((l) => l !== entry);
  deck.cards = [entry.card, ...deck.cards.filter((c) => c.key !== entry.card.key)];
  drawDeck();
  return true;
}
function undoSwipe(entry) {
  if (!entry || !putBack(entry)) return;
  endSnack();
  deck.sending = deck.sending.then(() => api("suggest/undo", "POST", { key: entry.card.key })).catch(problem);
}
ACT.swipeYes = () => swipe("yes");
ACT.swipeNo = () => swipe("no");
ACT.swipeSeen = () => swipe("seen");
ACT.undoSwipe = () => undoSwipe(deck.log.at(-1));
addEventListener("keydown", (e) => {
  if (shown() !== "suggest" || $("#sheet").open) return;
  const a = { ArrowRight: "yes", ArrowLeft: "no", ArrowUp: "seen" }[e.key];
  if (a) { e.preventDefault(); swipe(a); }
});

// ── Downloads ───────────────────────────────────────────────────────────────
const DL_TABS = [["active", "In progress"], ["problem", "Needs you"], ["completed", "Done"]];
const DL_SORTS = [["added", "Date added"], ["title", "Title"], ["progress", "Progress"], ["size", "Size"]];
const DL_SINCE = [["", "Any time"], ["1", "Last day"], ["7", "Last week"], ["30", "Last month"], ["90", "Last 3 months"]];
const DL_PLAIN = { sort: "added", order: "desc", since: "", protocol: "all", quality: "all", q: "" };
const dl = { tab: "active", f: { ...DL_PLAIN }, data: null, error: null, gone: new Set(), turn: 0 };
const dlFiltered = () => Object.keys(DL_PLAIN).some((k) => dl.f[k] !== DL_PLAIN[k]);

SCREENS.downloads = { draw: drawDownloadsPage, load: loadDownloads };
function drawDownloadsPage() {
  const n = dl.data?.counts?.problem;
  setView(`${header("Downloads", iconButton("filter", "Sort and filter", "dlFilter", dlFiltered()))}
    <div class="tabs band" role="group" aria-label="Show">${DL_TABS.map(([v, t]) =>
      `<button data-act="dlTab" data-v="${v}" aria-pressed="${v === dl.tab}">${t}${v === "problem" && n ? ` (${n})` : ""}</button>`).join("")}</div>
    <main id="body" class="body" style="padding-top:4px"></main>`);
  drawDownloads();
}
async function loadDownloads() {
  const turn = ++dl.turn, f = dl.f;
  const p = new URLSearchParams({ status: dl.tab, sort: f.sort, order: f.order, protocol: f.protocol, quality: f.quality });
  if (f.since) p.set("since_days", f.since);
  if (f.q.trim()) p.set("q", f.q.trim());
  try {
    const d = await api(`radarr/activity?${p}`);
    if (turn !== dl.turn) return;
    const before = dl.data?.counts?.problem;
    Object.assign(dl, { data: { ...d, tab: dl.tab }, error: null });
    if (before !== d.counts?.problem && shown() === "downloads") return drawDownloadsPage();
  } catch (e) { if (turn === dl.turn) dl.error = e; }
  drawDownloads();
}
// Kept fresh while it's on screen. The server passes each check on to the
// download apps at most every ten seconds.
setInterval(() => { if (shown() === "downloads" && !document.hidden && !dl.f.q) loadDownloads(); }, 10000);

const isBad = (e) => ["stuck", "failed"].includes(e.status);
function drawDownloads() {
  const d = dl.data;
  if (!d || d.tab !== dl.tab) return setBody("downloads", dl.error ? failed(dl.error, "dlLoad") : "");
  if (d.configured === false) return setBody("downloads", empty("Set up Radarr first", "CineQueue uses it to find and download films.", button("Open settings", "settings")));
  const items = d.items.filter((e) => !dl.gone.has(e.id));
  const notice = d.error ? `<p class="notice">${esc(d.error)}${d.local_only ? " Showing only what you started here." : ""}</p>` : "";
  const nothing = dlFiltered() ? empty("Nothing matches", "", button("Clear filters", "dlClear"))
    : empty(...{ active: ["Nothing downloading", "Films you download show up here."], problem: ["Nothing needs you", "Downloads that get stuck show up here."],
                 completed: ["Nothing finished yet"] }[dl.tab]);
  setBody("downloads", notice + (items.length ? items.map((e) => {
    const bar = ["downloading", "importing"].includes(e.status) || (e.status === "stuck" && e.progress > 0);
    const note = e.status === "completed" ? facts(ago(e.added), e.note) : e.note;
    return `<button class="dl" data-act="dlOpen" data-id="${esc(e.id)}">${poster(e)}<div>
      <div class="line"><span>${esc(e.title)}</span><span>${bar ? `${Math.floor(e.progress)}%` : ""}</span></div>
      <p class="${isBad(e) ? "bad" : ""}">${esc(note)}</p>${bar ? frames(e.progress) : ""}</div></button>`;
  }).join("") : d.error ? "" : nothing));
}
ACT.dlLoad = () => loadDownloads();
ACT.dlTab = (el) => { dl.tab = el.dataset.v; drawDownloadsPage(); loadDownloads(); };
ACT.dlClear = () => { dl.f = { ...DL_PLAIN }; drawDownloadsPage(); loadDownloads(); };

ACT.dlFilter = () => {
  const f = dl.f, d = dl.data || {};
  const many = (name, act, all, list, v) => list?.length > 1 || v !== "all"
    ? options(name, act, [["all", all], ...(list || []).map((x) => [x, x[0].toUpperCase() + x.slice(1)])], v) : "";
  openSheet("Sort and filter", `<label class="field">Title<input data-pick="dlQ" type="search" value="${esc(f.q)}" autocomplete="off"></label>
    ${options("Sort by", "dlSort", DL_SORTS, f.sort)}
    <div class="field">Order<div style="margin-top:6px">${seg("Order", "dlOrder", f.sort === "title" ? [["asc", "A to Z"], ["desc", "Z to A"]]
      : f.sort === "added" ? [["desc", "Newest"], ["asc", "Oldest"]] : [["desc", "Highest"], ["asc", "Lowest"]], f.order)}</div></div>
    ${options("Added", "dlSince", DL_SINCE, f.since)}
    ${many("Quality", "dlQuality", "Any quality", d.qualities, f.quality)}${many("Source", "dlProtocol", "Any source", d.protocols, f.protocol)}
    <div class="btns">${button("Clear", "dlReset", "")}${button("Done", "close")}</div>`);
};
const dlSet = (k, v, redraw) => { dl.f[k] = v; if (redraw) ACT.dlFilter(); drawDownloadsPage(); loadDownloads(); };
ACT.dlQ = (_, v) => dlSet("q", v);
ACT.dlSort = (_, v) => { dl.f.order = v === "title" ? "asc" : "desc"; dlSet("sort", v, true); };
ACT.dlOrder = (el) => dlSet("order", el.dataset.v, true);
ACT.dlSince = (_, v) => dlSet("since", v);
ACT.dlQuality = (_, v) => dlSet("quality", v);
ACT.dlProtocol = (_, v) => dlSet("protocol", v);
ACT.dlReset = () => { ACT.dlClear(); ACT.dlFilter(); };

let openDl = null;
ACT.dlOpen = (el) => {
  const e = openDl = dl.data.items.find((i) => i.id === el.dataset.id);
  const line = (n, v) => v ? `<div class="row"><span class="name">${n}</span><span class="val">${esc(v)}</span></div>` : "";
  const more = e.messages.filter((m) => m !== e.note);
  const again = !isBad(e) ? "" : e.queue_id != null ? button("Try another copy", "dlOther") : e.local_id || e.movie_id ? button("Search again", "dlRetry") : "";
  const remove = e.queue_id != null || e.local_id ? button("Remove", "dlRemove", "") : "";
  openSheet(e.title, `<p class="note ${isBad(e) ? "bad" : ""}">${esc(e.note)}</p>${more.length ? `<p class="muted">${more.map(esc).join("<br>")}</p>` : ""}
    <div class="group"><div class="rows">${line("Year", e.year)}${line("Quality", e.quality)}${line("Added", ago(e.added))}${line("Found on", e.indexer)}
    ${line("Downloading with", e.download_client)}</div></div><div class="btns">${remove}${again}</div>`);
};
async function dropDownload(text, send) {
  const e = openDl;
  await closeLayer();
  dl.gone.add(e.id);
  drawDownloads();
  const back = () => { dl.gone.delete(e.id); drawDownloads(); };
  snack(text, { action: "Undo", onAction: back,
    later: () => send(e).then(loadDownloads).catch((err) => { back(); problem(err); }) });
}
ACT.dlRemove = () => dropDownload(`Removed ${openDl.title}`, (e) =>
  api(e.queue_id != null ? `radarr/activity/${e.queue_id}` : `downloads/${encodeURIComponent(e.local_id)}`, "DELETE"));
ACT.dlOther = () => dropDownload("Looking for another copy", (e) => api(`radarr/activity/${e.queue_id}?blocklist=true`, "DELETE"));
ACT.dlRetry = async () => {
  const e = openDl;
  await closeLayer();
  snack(`Looking for ${e.title}`, { kind: "work" });
  try {
    await api(e.local_id ? `downloads/${encodeURIComponent(e.local_id)}/retry` : `radarr/search/${e.movie_id}`, "POST");
    snack(`Radarr is looking for ${e.title}`);
    loadDownloads();
  } catch (err) { problem(err); }
};

// ── Friends ─────────────────────────────────────────────────────────────────
// Added by hand: Letterboxd doesn't let apps see who you follow. Only
// watchlists can be read, so everything here compares watchlists.
const friends = { list: null, limited: false, error: null, who: null, one: null, oneError: null, kind: "both_watchlist", timer: null };
SCREENS.friends = { draw: drawFriendsPage, load: loadFriends };
SCREENS.friend = { draw: drawFriendPage, load: loadFriend };

function drawFriendsPage() {
  setView(`${header("Friends", iconButton("plus", "Add a friend", "addFriend"))}<main id="body" class="body"></main>`);
  drawFriends();
}
async function loadFriends() {
  try {
    const d = await api("friends");
    Object.assign(friends, { list: d.friends, limited: d.rate_limited, error: null });
  } catch (e) { friends.error = e; }
  drawFriends();
}
function drawFriends() {
  const list = friends.list;
  if (!list) return setBody("friends", friends.error ? failed(friends.error, "friendsLoad") : "");
  if (!list.length) return setBody("friends", empty("See what you both want to watch", "Add a friend’s Letterboxd name to compare watchlists.", button("Add a friend", "addFriend")));
  setBody("friends", (friends.limited ? '<p class="notice">Letterboxd is asking us to slow down. Try again a little later.</p>' : "") + list.map((f) => {
    const name = f.display_name || f.username;
    const sub = f.error ? f.error : !f.synced_at ? "Reading their watchlist" : `${plural(f.headline, "film")} in common, ${f.watchlist_count} on their list`;
    return `<button class="friend" data-act="friend" data-v="${esc(f.username)}">${f.avatar_url
      ? `<img class="face" src="${esc(proxied(f.avatar_url))}" alt="">` : `<span class="face" aria-hidden="true">${esc(name[0].toUpperCase())}</span>`}
      <div><b>${esc(name)}</b><small class="${f.error ? "bad" : ""}">${esc(sub)}</small></div>${icon("chev", 16)}</button>`;
  }).join(""));
}
ACT.friendsLoad = () => loadFriends();
ACT.friend = (el) => { Object.assign(friends, { who: el.dataset.v, one: null, oneError: null, kind: "both_watchlist" }); pushPage("friend"); };

ACT.addFriend = () => {
  openSheet("Add a friend", `<form id="friendForm"><label class="field">Letterboxd username
    <input name="u" autocapitalize="none" autocomplete="off" spellcheck="false" required></label>
    <p class="note" id="note" role="status"></p><div class="btns"><button class="btn main">Add</button></div></form>`);
  $("#friendForm input").focus();
};
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (e.target.id === "friendForm") {
    const username = e.target.u.value.trim().replace(/^@/, "");
    try { await api("friends", "POST", { username }); }
    catch (err) { $("#note").textContent = err.message; $("#note").classList.add("bad"); return; }
    await closeLayer();
    followSync(username, null);
    loadFriends();
  } else if (e.target.id === "connForm") saveConnection();
});
// The watchlist is read in the background, so check back until it's there.
function followSync(username, before) {
  clearInterval(friends.timer);
  const started = Date.now();
  snack(`Reading ${username}’s watchlist`, { kind: "work" });
  friends.timer = setInterval(async () => {
    const f = await api("friends").then((d) => d.friends.find((x) => x.username === username)).catch(() => null);
    const done = f && (f.synced_at !== before || f.error);
    if (!done && Date.now() - started < 90000) return;
    clearInterval(friends.timer);
    if (done && !f.error) snack(`${username}’s watchlist is up to date`);
    else problem(new Error(f?.error || `Couldn’t read ${username}’s watchlist.`));
    if (["friends", "friend"].includes(shown())) SCREENS[shown()].load();
  }, 3000);
}

function drawFriendPage() {
  const d = friends.one, name = d?.friend.display_name || friends.who;
  setView(`${header(name, iconButton("more", "More", "friendMore"), { pushed: true })}
    ${d?.friend.synced_at ? `<div class="tabs" role="group" aria-label="Show">${Object.entries(d.overlaps).map(([k, o]) =>
      `<button data-act="overlap" data-v="${k}" aria-pressed="${k === friends.kind}">${esc(o.label)} (${o.count})</button>`).join("")}</div>` : ""}
    <main id="body" class="body"></main>`);
  resetFilms();
  if (!d) return setBody("friend", friends.oneError ? failed(friends.oneError, "friendLoad") : "");
  if (!d.friend.synced_at) return setBody("friend", empty(d.friend.error || "Not read yet", "", button("Read their watchlist", "friendSync")));
  const o = d.overlaps[friends.kind] || Object.values(d.overlaps)[0];
  setBody("friend", o.movies.length ? `<div class="grid">${o.movies.map(filmTile).join("")}</div>` : empty("Nothing here yet"));
}
async function loadFriend() {
  const who = friends.who;
  try { const d = await api(`friends/${encodeURIComponent(who)}`); if (who === friends.who) friends.one = d; }
  catch (e) { friends.oneError = e; }
  if (shown() === "friend") drawFriendPage();
}
ACT.friendLoad = () => loadFriend();
ACT.overlap = (el) => { friends.kind = el.dataset.v; drawFriendPage(); };
ACT.friendMore = () => {
  const f = friends.one?.friend;
  openSheet(f?.display_name || friends.who, `<p class="note">${f?.synced_at ? `Watchlist read ${ago(f.synced_at)}.` : ""}${
    f?.watchlist_truncated ? " It’s long, so only the newest part is compared." : ""} Films are compared by title, so a remake can be mistaken for the original.</p>
    <div class="btns">${button("Remove", "friendRemove", "")}${button("Read again", "friendSync")}</div>`);
};
ACT.friendSync = async () => {
  if ($("#sheet").open) await closeLayer();
  try {
    await api(`friends/${encodeURIComponent(friends.who)}/sync?force=true`, "POST");
    followSync(friends.who, friends.one?.friend.synced_at || null);
  } catch (e) { problem(e); }
};
ACT.friendRemove = async () => {
  const who = friends.who;
  await closeLayer();
  await closeLayer();
  const before = friends.list;
  const hide = () => { friends.list = friends.list?.filter((f) => f.username !== who); drawFriends(); };
  hide();
  snack(`Removed ${who}`, { action: "Undo", onAction: () => { friends.list = before; drawFriends(); },
    later: () => api(`friends/${encodeURIComponent(who)}`, "DELETE").catch(problem).then(loadFriends) });
};

// ── Stats ───────────────────────────────────────────────────────────────────
const stats = { d: null, error: null };
SCREENS.stats = { draw: () => { setView(`${header("Stats")}<main id="body" class="body"></main>`); drawStats(); }, load: loadStats };
async function loadStats() {
  try { stats.d = await api("analytics"); stats.error = null; } catch (e) { stats.error = e; }
  drawStats();
}
ACT.statsLoad = () => loadStats();
function drawStats() {
  const d = stats.d;
  if (!d) return setBody("stats", stats.error ? failed(stats.error, "statsLoad") : "");
  const s = d.summary, y = d.this_year, p = d.progress;
  if (!s.plex_count && !s.watched) return setBody("stats", empty("Nothing to count yet", "Sync Plex and your viewing shows up here.", button("Open settings", "settings")));
  const columns = (rows) => {
    const top = Math.max(1, ...rows.map((r) => r[1]));
    return `<div class="columns">${rows.map(([n, v, full]) =>
      `<div class="${v ? "" : "none"}" title="${esc(full)}: ${plural(v, "film")}">${v || ""}<i style="height:${Math.round(100 * v / top)}px"></i><span>${esc(n)}</span></div>`).join("")}</div>`;
  };
  const bars = (rows) => {
    const top = Math.max(1, ...rows.map((r) => r[1]));
    return rows.map(([n, v]) => `<div class="hbar"><span>${esc(n)}</span><i style="width:${100 * v / top}%"></i><b>${v}</b></div>`).join("");
  };
  const section = (title, sub, inner) => `<section class="stat"><h2>${title}</h2>${sub ? `<p>${esc(sub)}</p>` : ""}${inner}</section>`;
  const month = (i, style) => new Date(2000, i, 1).toLocaleDateString("en", { month: style });
  const what = d.basis === "watched" ? "you’ve watched" : "in your library";
  const busiest = d.watch_days.reduce((a, b) => (b[1] > (a?.[1] || 0) ? b : a), null);
  setBody("stats", `
    <section class="total"><strong>${s.watched.toLocaleString("en")}</strong><p>${s.watched === 1 ? "film" : "films"} watched${s.hours ? `, about ${plural(s.hours, "hour")}` : ""}</p>
      ${p.total ? `${frames(p.plex_pct)}<p class="muted">You’ve seen ${p.watched} of the ${p.total} films on Plex</p>` : ""}</section>
    ${section(`In ${esc(y.year)}`, facts(plural(y.watched, "film") + " watched", y.from_watchlist && `${y.from_watchlist} from your watchlist`),
      columns(y.months.map((v, i) => [month(i, "narrow"), v, month(i, "long")])))}
    ${busiest ? section("Film nights", `Mostly ${busiest[0]}s`, columns(d.watch_days.map(([n, v]) => [n.slice(0, 3), v, n]))) : ""}
    ${d.genres.length ? section("Genres", `Of the films ${what}`, bars(d.genres.slice(0, 8))) : ""}
    ${d.countries.length ? section("Countries", "", bars(d.countries.slice(0, 8).map(([c, v]) => [country(c), v]))) : ""}
    ${d.directors.length ? section("Directors", "", bars(d.directors)) : ""}
    ${section("Your watchlist", "", `<p>${plural(s.watchlist_count, "film")}, ${s.on_both} of them already on Plex</p>`)}
    ${section("On average", "", `<p>${facts(d.avg_runtime && hours(d.avg_runtime) + " long", d.avg_rating && `rated ${d.avg_rating} out of 10`)}</p>`)}`);
}

// ── Settings ────────────────────────────────────────────────────────────────
// [setting, label, kind, hint]. "secret" values are never sent back to the app.
const CONNECTIONS = {
  plex: ["Plex", [["plex_url", "Server address", "url", "http://192.168.1.10:32400"], ["plex_token", "Token", "secret"]]],
  letterboxd: ["Letterboxd", [["lb_username", "Username", "text"]]],
  radarr: ["Radarr", [["radarr_url", "Address", "url", "http://localhost:7878"], ["radarr_api_key", "API key", "secret"]]],
  qbittorrent: ["qBittorrent", [["qbit_url", "Address", "url", "http://localhost:8080"], ["qbit_username", "Username", "text"], ["qbit_password", "Password", "secret"]]],
  tmdb: ["TMDB", [["tmdb_key", "API key", "secret"]], "Used for suggestions, posters and film details. Keys are free at themoviedb.org."],
  nas: ["Synology NAS", [["dsm_username", "Username", "text"], ["dsm_password", "Password", "secret"], ["dsm_port", "Port", "number", "5000"],
    ["qbit_project", "qBittorrent project name", "text", "qbittorrent-gluetun"], ["arr_project", "Radarr project name", "text", "arr-apps"]],
    "Lets you turn things on and off below. It uses the same address as Plex."],
};
const SERVICES = [["plex", "Plex"], ["qbit_proj", "VPN and qBittorrent"], ["arr_proj", "Radarr, Sonarr, Prowlarr"]];
const setup = { values: {}, conn: null, services: null, servicesNote: "", build: "", editing: null, install: null };

SCREENS.settings = { draw: () => { setView(`${header("Settings", "", { pushed: true })}<main id="body" class="body"></main>`); drawSettings(); }, load: loadSettings };
function loadSettings() {
  const quiet = () => {};
  api("settings").then((v) => { setup.values = v; }).catch(problem);
  api("build").then((b) => { setup.build = b.build; drawSettings(); }).catch(quiet);
  loadConnections();
  loadServices();
}
const loadConnections = () => api("connections").then((c) => { setup.conn = c; drawSettings(); }).catch(() => {});
function loadServices() {
  return api("services/status").then((s) => { setup.services = s; setup.servicesNote = ""; })
    .catch(() => { setup.services = {}; setup.servicesNote = "Connect the Synology NAS to turn these on and off here."; }).then(drawSettings);
}
function drawSettings() {
  const conn = Object.entries(CONNECTIONS).map(([id, [name]]) => {
    const c = setup.conn?.[id];
    const text = !c ? "Checking" : { ok: "Connected", off: "Not set up", error: "Needs a look" }[c.state];
    return `<button class="row" data-act="conn" data-v="${id}"><span class="name">${name}</span><span class="val ${c?.state === "error" ? "bad" : ""}">${text}</span>${icon("chev", 16)}</button>`;
  });
  conn.push('<button class="row do" data-act="sync">Sync Plex and Letterboxd</button>');
  const svc = SERVICES.map(([id, name]) => {
    const s = setup.services?.[id], on = s === "running", busy = s === "starting" || s === "stopping";
    const known = s && !String(s).startsWith("error");
    const text = !setup.services ? "Checking" : busy ? (s === "starting" ? "Starting" : "Stopping") : !known ? "Unknown" : on ? "On" : "Off";
    return `<div class="row"><span class="name" id="s-${id}">${name}</span><span class="val">${text}</span>
      <button class="switch" role="switch" data-act="service" data-v="${id}" aria-checked="${on}" aria-labelledby="s-${id}"${known && !busy ? "" : " disabled"}><i></i></button></div>`;
  });
  setBody("settings", group("Connections", conn)
    + group("Running on the NAS", svc, setup.servicesNote ? `<p>${esc(setup.servicesNote)}</p>` : "")
    + group("App", [
      `<div class="row"><span class="name">Theme</span>${seg("Theme", "theme", [["auto", "Auto"], ["light", "Light"], ["dark", "Dark"]], themeChoice())}</div>`,
      `<button class="row" data-act="logs"><span class="name">Server logs</span>${icon("chev", 16)}</button>`,
      setup.install ? '<button class="row do" data-act="install">Add to home screen</button>' : "",
      '<button class="row do" data-act="update">Update the app</button>',
    ].filter(Boolean), setup.build ? `<p>This version is from ${esc(setup.build)}.</p>` : ""));
}
ACT.theme = (el) => { setTheme(el.dataset.v); drawSettings(); };

ACT.conn = (el) => {
  const id = setup.editing = el.dataset.v, [name, fields, about] = CONNECTIONS[id], c = setup.conn?.[id];
  openSheet(name, `<form id="connForm" autocomplete="off">${about ? `<p class="note">${esc(about)}</p>` : ""}
    ${fields.map(([key, label, kind, hint]) => {
      const v = setup.values[key] || "", secret = kind === "secret";
      return `<label class="field">${esc(label)}<input name="${key}" type="${secret ? "password" : "text"}"
        ${kind === "url" ? 'inputmode="url"' : kind === "number" ? 'inputmode="numeric"' : ""} autocapitalize="none" spellcheck="false" autocomplete="${secret ? "new-password" : "off"}"
        value="${secret ? "" : esc(v)}" placeholder="${esc(secret ? (v ? "Saved. Type to replace it" : "") : hint || "")}"></label>`;
    }).join("")}
    <p class="note ${c?.state === "error" ? "bad" : ""}" id="note" role="status">${c ? esc(c.message) : ""}</p>
    <div class="btns"><button type="button" class="btn" data-act="testConn">Test</button><button class="btn main">Save</button></div></form>`);
};
// Blank secrets mean "keep the saved one"; anything else is sent as typed.
function typed() {
  const secret = new Set(CONNECTIONS[setup.editing][1].filter((f) => f[2] === "secret").map((f) => f[0]));
  return Object.fromEntries([...new FormData($("#connForm"))].map(([k, v]) => [k, v.trim()]).filter(([k, v]) => v || !secret.has(k)));
}
ACT.testConn = async (el) => {
  const id = setup.editing, note = $("#note");
  el.disabled = true;
  note.className = "note";
  note.textContent = "Checking";
  let r;
  try { r = await api(`connections/${id}/test`, "POST", typed()); } catch (e) { r = { state: "error", message: e.message }; }
  el.disabled = false;
  note.textContent = r.message;
  note.classList.toggle("bad", r.state === "error");
};
async function saveConnection() {
  const name = CONNECTIONS[setup.editing][0], body = typed();
  try {
    const r = await api("settings", "PUT", body);
    if (!r.ok) throw new Error("Couldn’t save that.");
  } catch (e) { $("#note").textContent = e.message; $("#note").classList.add("bad"); return; }
  await closeLayer();
  snack(`Saved ${name}`);
  setup.conn = null;
  loadSettings();
}

ACT.sync = async () => {
  const done = snack("Syncing Plex and Letterboxd", { kind: "work" });
  try {
    const before = (await api("sync")).finished_at;
    await api("sync", "POST");
    for (let i = 0; i < 200; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      const s = await api("sync");
      if (s.running || s.finished_at === before) continue;
      watch.plex = null; stats.d = null;
      if (!page) SCREENS[tab].load();
      return s.problems.length ? problem(new Error(s.problems.join(" ")), ACT.sync) : snack("Everything is up to date");
    }
    done();
  } catch (e) { problem(e, ACT.sync); }
};

const setService = async (id, action) => {
  const name = SERVICES.find((s) => s[0] === id)[1], on = action === "start";
  setup.services[id] = on ? "starting" : "stopping";
  drawSettings();
  try {
    const r = await api("services/action", "POST", { service: id, action });
    if (!r.success) throw new Error(`The NAS wouldn’t ${action} ${name}.`);
    setup.services[id] = on ? "running" : "stopped";
    drawSettings();
    snack(`${name} is ${on ? "on" : "off"}`, { action: "Undo", onAction: () => setService(id, on ? "stop" : "start") });
  } catch (e) { problem(e); loadServices(); }
};
ACT.service = (el) => setService(el.dataset.v, el.getAttribute("aria-checked") === "true" ? "stop" : "start");

// Server logs
const logs = { all: null, only: "all" };
SCREENS.logs = { draw: drawLogs, load: () => api("logs?limit=100").then((l) => { logs.all = l; drawLogs(); }).catch(problem) };
ACT.logs = () => pushPage("logs");
ACT.logsOnly = (el) => { logs.only = el.dataset.v; drawLogs(); };
function drawLogs() {
  if (shown() !== "logs") return;
  const list = (logs.all || []).filter((l) => logs.only === "all" || ["error", "warn"].includes(l.level));
  setView(`${header("Server logs", "", { pushed: true })}<div class="logs-pick">${seg("Show", "logsOnly", [["all", "Everything"], ["bad", "Problems"]], logs.only)}</div>
    <main id="body" class="body">${!logs.all ? "" : list.length ? list.map((l) =>
      `<div class="log ${esc(l.level)}"><small>${esc(l.ts.replace("T", " "))}, ${esc(l.source)}</small><b>${esc(l.message)}</b></div>`).join("")
      : empty(logs.only === "all" ? "No logs yet" : "No problems")}</main>`);
}

// ── Installing and updating ─────────────────────────────────────────────────
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); setup.install = e; drawSettings(); });
ACT.install = async () => { setup.install.prompt(); await setup.install.userChoice; setup.install = null; drawSettings(); };

// Clearing the cache AND removing the worker is the only reliable way out of a
// stale copy from inside the app.
ACT.update = async () => {
  snack("Updating", { kind: "work" });
  try {
    navigator.serviceWorker?.controller?.postMessage("clear-cache");
    await Promise.all((await caches.keys()).map((k) => caches.delete(k)));
    const regs = await navigator.serviceWorker.getRegistrations();
    await Promise.all(regs.map((r) => r.unregister()));
    // A plain reload can still be answered from the HTTP cache.
    const url = new URL(location.href);
    url.searchParams.set("fresh", Date.now());
    location.replace(url);
  } catch { problem(new Error("Couldn’t update the app."), ACT.update); }
};

// ── Start ───────────────────────────────────────────────────────────────────
// Older versions kept a copy of every setting on the phone, the TMDB key included.
localStorage.removeItem("cinequeue_settings");
show("watch");
