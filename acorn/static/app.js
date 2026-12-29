/* Acorn's screens. Every rule, number and sentence comes from the server. */
"use strict";

Object.assign(ICONS, {
  tree: '<path d="M12 21v-9M12 16l4-3M12 3a6 6 0 00-5.500 8.500A4 4 0 008 16h8a4 4 0 001.500-4.500A6 6 0 0012 3z"/>',
  idea: '<path d="M9 18h6M10 21h4M12 3a6 6 0 00-3.500 10.900c.6.500 1 1.200 1 2V16h5v-.100c0-.800.400-1.500 1-2A6 6 0 0012 3z"/>',
  book: '<path d="M4 5h6a2 2 0 012 2v13a2 2 0 00-2-2H4zM20 5h-6a2 2 0 00-2 2v13a2 2 0 012-2h6z"/>',
  minus: '<path d="M6 12h12"/>', watch: ICONS.eye, sync: '<path d="M19.500 12a7.500 7.500 0 01-13.300 4.800M4.500 12a7.500 7.500 0 0113.300-4.800M18 3.500v4h-4M6 20.500v-4h4"/>',
});
const TABS = [["today", "Today", "tree"], ["ideas", "Ideas", "idea"], ["learn", "Learn", "book"], ["proof", "Results", "bars"]];
const chev = () => icon("chev", 18);
const loading = '<p class="pad note">Loading</p>';
const busy = () => $("#sheet").open || !!document.activeElement?.matches?.("input");
const go = (title, sub, act, data = "", end = "") =>
  `<button class="row" data-act="${act}" ${data}><span class="name">${esc(title)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span>${end ? `<strong>${esc(end)}</strong>` : ""}${chev()}</button>`;
const line = (name, value, sub = "") => `<div class="row"><span class="name">${esc(name)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span><strong>${esc(value)}</strong></div>`;
const part = (title, rows, lead = "", after = "") => `<section class="group"><h2 class="title">${esc(title)}</h2>${lead ? `<p class="lead">${esc(lead)}</p>` : ""}${rows.length ? `<div class="rows">${rows.join("")}</div>` : ""}${after ? `<p>${esc(after)}</p>` : ""}</section>`;
const stockRow = (s, sub, end) => go(s.name, sub, "stock", `data-id="${esc(s.symbol)}"`, end);
const pushed = (title, body, buttons = "") => setView(`${header(title, buttons, { pushed: true })}<div id="body" class="body">${body}</div>`);
const kept = {};                 // the last answer for each screen, shown while it's asked again
let _again = null;
function screen(name, title, body, flush = false, buttons = () => "") {
  SCREENS[name] = {
    draw() { setView(`${header(title, buttons())}<div id="body" class="body${flush ? " flush" : ""}">${kept[name] ? body(kept[name]) : loading}</div>`); },
    async load() {
      try {
        kept[name] = await api(name === "learn" ? "lessons" : name);
        setBody(name, body(kept[name]));
        clearTimeout(_again);
        if (kept[name].reading) _again = setTimeout(() => shown() === name && SCREENS[name].load(), 2500);
      } catch (e) { kept[name] ? problem(e, () => SCREENS[name].load()) : setBody(name, failed(e, "reload")); }
    },
  };
}
ACT.reload = () => SCREENS[shown()].load();
ACT.look = async () => {
  try { await api("look", "POST", {}); snack("Looking for new figures"); setTimeout(ACT.reload, 800); } catch (e) { problem(e, ACT.look); }
};
const notYet = (d) => d.reading || !d.trouble ? empty("Reading the markets", "The first time takes about a minute.") : empty("The figures didn’t arrive", d.trouble, button("Try again", "look"));
const lateNote = (d) => d.old ? `<p class="late">These figures are from ${esc(d.date)}. ${esc(d.trouble || "The feed hasn’t sent anything newer.")}</p>` : "";

// ── Today ───────────────────────────────────────────────────────────────────
// Twenty leaves for each market: one is 5 of every 100 stocks. The first to go are at the edges.
const LEAVES = [[95, 78], [78, 84], [112, 84], [95, 58], [62, 74], [128, 74], [78, 62], [112, 62], [95, 38], [48, 88], [142, 88], [62, 52], [128, 52], [79, 40], [111, 40], [44, 66], [146, 66], [95, 18], [66, 30], [124, 30]];
const leaf = ([x, y], on) => `<path d="M${x} ${y - 9}q9 6 0 18q-9-12 0-18z" ${on ? 'fill="var(--leaf)"' : 'fill="none" stroke="var(--bare)" stroke-width="1.500"'}/>`;
const tree = (t) => `<button class="tree" data-act="market" data-v="${t.key}"><b>${esc(t.name)}: ${esc(t.said.toLowerCase())}</b><span>${t.above ? `${t.above} in a rise` : "Not known"}</span>
  <svg viewBox="0 0 190 134" aria-hidden="true"><path d="M95 134V62M95 112L58 80M95 106l38-28M95 88L74 56M95 84l22-30M95 134" fill="none" stroke="var(--bark)" stroke-width="7" stroke-linecap="round"/>${LEAVES.map((p, n) => leaf(p, n < t.leaves)).join("")}</svg></button>`;
function lessonCard(l) {
  const done = l.given !== null;
  return `<div class="lesson" data-lesson="${l.id}"><h2>${esc(l.title)}</h2>${l.today ? `<p class="now">${esc(l.today)}</p>` : ""}<p>${esc(l.text)}</p><h3>${esc(l.ask)}</h3>
    ${l.answers.map(([n, t]) => `<button class="pick${done && n === l.right ? " right" : ""}" data-act="answer" data-n="${n}"${done ? " disabled" : ""}>${esc(t)}${done && (n === l.right || n === l.given) ? `<small>${n === l.right ? (n === l.given ? "Yes" : "This one") : "Your answer"}</small>` : ""}</button>`).join("")}
    ${done ? `<p>${esc(l.why)}</p>` : ""}</div>`;
}
screen("today", "Acorn", (d) => !d.ready ? notYet(d) : `<div class="head"><p>${esc(d.date)}</p><h2>${esc(d.headline)}</h2>
    <div class="trees">${d.trees.map(tree).join("")}</div>
    <div class="key"><span><svg viewBox="85 8 20 20">${leaf([95, 18], 1)}</svg>5 of every 100 stocks, in a rise</span><span><svg viewBox="85 8 20 20">${leaf([95, 18], 0)}</svg>Not</span></div></div>
  ${lateNote(d)}
  ${d.watching.length ? part("Watching", d.watching.map((w) => stockRow(w, w.sub, w.said))) : ""}
  ${part("What’s moving", d.indexes.map((i) => line(i.name, i.said)), d.strength)}
  <section class="group"><h2 class="title">Today’s lesson</h2></section>${lessonCard(d.lesson)}
  ${d.movers.length ? part("Biggest moves of the day", d.movers.map((m) => stockRow(m, m.sub, m.said)), "", "Large companies only. These are to know about, not to chase: the move has already happened.") : ""}
  ${d.coming.length ? part("Reporting soon", d.coming.map((c) => stockRow(c, c.when))) : ""}`, true, () => iconButton("search", "Find a stock", "search"));
let place = null;
ACT.market = (el) => { place = el.dataset.v; pushPage("market"); };
SCREENS.market = {
  draw() {
    const t = kept.today.trees.find((x) => x.key === place);
    pushed(t.name, `<div class="verdict"><b>${esc(t.said)}</b><p>${esc(t.advice)}</p></div>
      ${part("Why", t.checks.map((c) => `<div class="row"><span class="mark ${c.mark > 0 ? "yes" : ""}">${icon({ 1: "check", 0: "minus", "-1": "x" }[c.mark], 18, 2.4)}</span><span class="name">${esc(c.title)}: ${{ 1: "good", 0: "so-so", "-1": "poor" }[c.mark]}<span class="sub">${esc(c.text)}</span></span></div>`), "", `Figures from the close on ${t.when}.`)}
      ${t.sectors.length ? part("Kinds of company, last month", t.sectors.map((s) => line(s.name, s.said, s.sub)), "", "The change is what the middle company in each group did.") : ""}`);
  }, load() {},
};
ACT.answer = async (el) => {
  const box = el.closest("[data-lesson]");
  try {
    const l = await api(`lessons/${box.dataset.lesson}`, "POST", { answer: +el.dataset.n });
    if (kept.today?.lesson?.id === l.id) kept.today.lesson = { ...l, today: kept.today.lesson.today };
    if (kept.learn) kept.learn.seen = kept.learn.seen.map((x) => (x.id === l.id ? l : x));
    box.outerHTML = lessonCard(kept.today?.lesson?.id === l.id && !$("#sheet").open ? kept.today.lesson : l);
    if (tab === "learn") SCREENS.learn.load();
  } catch (e) { problem(e); }
};

// ── Ideas ───────────────────────────────────────────────────────────────────
let kind = "short";
function spark(v) {
  if (v.length < 2) return "";
  const low = Math.min(...v), high = Math.max(...v), y = (x) => (32 - 28 * (x - low) / (high - low || 1)).toFixed(1);
  return `<svg class="spark" viewBox="0 0 84 36" preserveAspectRatio="none" aria-hidden="true"><path d="M${v.map((x, n) => `${(2 + n * 80 / (v.length - 1)).toFixed(1)} ${y(x)}`).join("L")}"/></svg>`;
}
const ideaCard = (i) => `<button class="idea" data-act="stock" data-id="${esc(i.symbol)}"><span class="l"><span><b>${esc(i.name)}</b><span class="sub">${esc(i.price)}, ${esc(i.where)}</span></span>${spark(i.spark)}</span>
  <p>${esc(i.why)}</p><span class="tags">${i.new ? '<span class="tag on">New today</span>' : ""}${i.early ? '<span class="tag">Early</span>' : ""}<span class="tag">${esc(i.sub)}</span></span></button>`;
const WAYS = [["turning", "Turning up", "Down over three months, but rising again."], ["rising", "Rising", ""], ["steady", "Steady", ""], ["slipping", "Slipping", ""], ["falling", "Falling", ""]];
const LISTS = {
  short: (d) => d.short.length ? `<p class="pad note">For the next few weeks, best first. Each has a price to sell at if it goes wrong.${d.note ? ` ${esc(d.note)}` : ""}</p>${d.short.map(ideaCard).join("")}` : empty("Nothing today", d.none),
  long: (d) => `<p class="pad note">Large, growing, profitable companies to keep for years, whatever the price has done lately. Most people who pick their own still end up behind a plain fund, so that comes first.</p>
    ${d.funds.filter((f) => f.symbol === "XEQT.TO").map((f) => `<button class="idea" data-act="stock" data-id="${f.symbol}"><b>${esc(f.name)}</b><span class="sub">${esc(f.short)}, the one Acorn measures against</span><p>Thousands of companies at once, for a small yearly fee.</p></button>`).join("")}
    ${d.long.map(ideaCard).join("")}<p class="pad note">These are the few that do best on the checks today. Look up any other company to see why it isn’t here.</p>`,
  funds: (d) => `<p class="pad note">Funds that follow a whole market or one kind of company. All are sold in Canadian dollars, so there’s no currency fee.</p>${WAYS.map(([w, t, lead]) => {
    const f = d.funds.filter((x) => x.way === w);
    return f.length ? part(t, f.map((x) => stockRow(x, `${x.short}. ${x.text}`)), lead) : "";
  }).join("")}`,
};
screen("ideas", "Ideas", (d) => !d.ready ? notYet(d) : `<div class="picks">${seg("Kind of idea", "kind", [["short", "Weeks"], ["long", "Years"], ["funds", "Indexes"]], kind)}</div>${LISTS[kind](d)}`, false, () => iconButton("search", "Find a stock", "search"));
ACT.kind = (el) => { kind = el.dataset.v; SCREENS.ideas.draw(); };

// ── Finding one ─────────────────────────────────────────────────────────────
ACT.search = () => pushPage("search");
let sought = "", hits = null;
const hitList = () => hits === null ? "" : hits.length ? group("", hits.map((h) => stockRow(h, `${h.symbol.replace(".TO", "")}, ${h.where}`))) : '<p class="pad note">Nothing by that name. Try its short code, like RY or AAPL.</p>';
SCREENS.search = {
  draw() {
    pushed("Find a stock", `<div class="search"><input id="q" type="search" value="${esc(sought)}" placeholder="Name or short code" aria-label="Name or short code" autocomplete="off" enterkeyhint="search"></div><div id="hits">${hitList()}</div>`);
    if (!sought) $("#q").focus();
  }, load() {},
};
let _typing = null;
document.addEventListener("input", (e) => {
  if (e.target.id !== "q") return;
  sought = e.target.value;
  clearTimeout(_typing);
  _typing = setTimeout(async () => {
    const q = sought;
    try {
      const found = q.trim() ? (await api(`find?q=${encodeURIComponent(q)}`)).found : null;
      if (q === sought && $("#hits")) { hits = found; $("#hits").innerHTML = hitList(); }
    } catch (e) { problem(e); }
  }, 250);
});

// ── One stock ───────────────────────────────────────────────────────────────
const stack = [];                // from a US company to its Canadian version and back
ACT.stock = (el) => openStock(el.dataset.id);
function openStock(symbol) {
  stack.push({ symbol });
  pushPage("stock");
  // Closing redraws the page underneath, which may be another stock: this one has to be off the pile first.
  const layer = _layers[_layers.length - 1], close = layer.onClose;
  layer.onClose = () => { stack.pop(); _step = null; close(); };
}
const points = (title, list, cls, name) => list.length ? `<section class="group"><h2 class="title">${title}</h2><div class="rows"><ul class="points ${cls}">${list.map((t) => `<li>${icon(name, 20, 2.2)}<span>${esc(t)}</span></li>`).join("")}</ul></div></section>` : "";
const W = 340, H = 170;
function scale(c) {
  const v = c.closes.map((b) => b[1]), all = c.plan ? [...v, c.plan.leave] : v, low = Math.min(...all), high = Math.max(...all), room = (high - low || 1) * .06;
  return { x: (n) => n * W / (v.length - 1), y: (p) => H - H * (p - low + room) / (high - low + 2 * room) };
}
const shortDate = (iso) => new Date(`${iso}T12:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
function chart(c) {
  if (c.closes.length < 10) return "";
  const { x, y } = scale(c), last = c.closes.length - 1, rise = Math.round((c.closes[last][1] / c.closes[0][1] - 1) * 100);
  return `<div class="chart" tabindex="0" role="img" aria-label="Closing prices for about six months: ${rise < 0 ? "down" : "up"} ${Math.abs(rise)}%"><p class="read">Closing price, last six months</p>
    <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${c.plan ? `<line class="leave" x1="0" x2="${W}" y1="${y(c.plan.leave)}" y2="${y(c.plan.leave)}"/>` : ""}
    <path class="path" d="M${c.closes.map((b, n) => `${x(n).toFixed(1)} ${y(b[1]).toFixed(1)}`).join("L")}"/><line class="at" y1="0" y2="${H}" hidden/></svg>
    ${c.plan ? `<span class="tip" data-y="${y(c.plan.leave)}">Exit price</span>` : ""}<i class="dot" data-n="${last}"></i>
    <div class="ends"><span>${shortDate(c.closes[0][0])}</span><span>${shortDate(c.closes[last][0])}</span></div></div>`;
}
function settle(c, n) {
  const box = $(".chart");
  if (!box) return;
  const { x, y } = scale(c), svg = $("svg", box), dot = $(".dot", box), at = $(".at", box), tip = $(".tip", box), b = c.closes[n ?? c.closes.length - 1];
  dot.style.left = `${x(n ?? c.closes.length - 1) / W * 100}%`;
  dot.style.top = `${svg.offsetTop || box.querySelector(".read").offsetHeight}px`;
  dot.style.transform = `translateY(${y(b[1])}px)`;
  if (tip) tip.style.top = `${box.querySelector(".read").offsetHeight + +tip.dataset.y - 19}px`;
  at.toggleAttribute("hidden", n === undefined);
  at.setAttribute("x1", x(n ?? 0)); at.setAttribute("x2", x(n ?? 0));
  $(".read", box).textContent = n === undefined ? "Closing price, last six months" : `${shortDate(b[0])}: ${c.money}${b[1].toLocaleString("en-CA", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}
const touching = (e) => {
  const box = e.target.closest?.(".chart"), c = stack[stack.length - 1]?.card;
  if (!box || !c) return;
  const r = box.getBoundingClientRect();
  settle(c, Math.max(0, Math.min(c.closes.length - 1, Math.round((e.clientX - r.left) / r.width * (c.closes.length - 1)))));
};
document.addEventListener("pointermove", touching);
document.addEventListener("pointerdown", touching);
document.addEventListener("pointerout", (e) => { const c = stack[stack.length - 1]?.card; if (c && e.target.closest?.(".chart") && !e.relatedTarget?.closest?.(".chart")) settle(c); });
let _step = null;
document.addEventListener("keydown", (e) => {
  const c = stack[stack.length - 1]?.card, by = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (!c || !by || !document.activeElement.matches(".chart")) return;
  e.preventDefault();
  _step = Math.max(0, Math.min(c.closes.length - 1, (_step ?? c.closes.length - 1) + by));
  settle(c, _step);
});
const stockBody = (c) => `<div class="pad"><p class="sub">${esc(c.short)}, at the close on ${esc(c.when)}</p><p class="price"><strong>${esc(c.price)}</strong>${c.day ? `<span>${esc(c.day)} that day</span>` : ""}</p></div>
  <div class="verdict"><b>${esc(c.verdict)}</b><p>${esc(c.said)}</p></div>${c.years ? `<p class="pad note">${esc(c.years)}</p>` : ""}${chart(c)}
  ${c.plan ? `<section class="group plan"><h2 class="title">If you try it</h2><div class="rows">${c.plan.rows.map(([n, v]) => line(n, v)).join("")}</div><p>${esc(c.plan.said)}</p></section>` : ""}
  ${c.cdr ? `<section class="group"><div class="rows">${go(`${c.cdr.short} in Toronto`, c.cdr.text, "stock", `data-id="${esc(c.cdr.symbol)}"`)}</div></section>` : ""}
  ${points("The case for", c.for, "", "check")}${points("The case against", c.against, "no", "minus")}
  ${c.about ? part("What it does", [], c.about) : ""}${part("In numbers", c.facts.map(([n, v]) => line(n, v)))}`;
SCREENS.stock = {
  draw() {
    const top = stack[stack.length - 1], c = top.card;
    pushed(c ? c.name : top.symbol.replace(".TO", ""), c ? stockBody(c) : loading, c ? `<button type="button" class="ib" data-act="watch" aria-pressed="${c.watched}" aria-label="Watch this">${icon("watch", 24, c.watched ? 2.8 : 1.8)}${c.watched ? '<i class="dot" style="background:var(--accent)"></i>' : ""}</button>` : "");
    if (c) settle(c);
  },
  async load() {
    const top = stack[stack.length - 1];
    try { top.card = await api(`stocks/${encodeURIComponent(top.symbol)}`); if (shown() === "stock" && top === stack[stack.length - 1]) SCREENS.stock.draw(); } catch (e) { setBody("stock", failed(e, "reload")); }
  },
};
ACT.watch = async () => {
  const top = stack[stack.length - 1], on = !top.card.watched;
  try {
    await api(`stocks/${encodeURIComponent(top.symbol)}/watch`, "POST", { on });
    top.card.watched = on;
    if (shown() === "stock") { const at = $("#body").scrollTop; SCREENS.stock.draw(); $("#body").scrollTop = at; }
    snack(on ? (top.card.plan ? "Watching. Acorn says when it’s time to sell." : "Watching. It’s on the Today screen.") : "Not watching any more", on ? {} : { action: "Undo", onAction: ACT.watch });
  } catch (e) { problem(e, ACT.watch); }
};

// ── Learn ───────────────────────────────────────────────────────────────────
screen("learn", "Learn", (d) => d.seen.length ? `<p class="pad note">A new one comes up on each trading day, chosen by what the market is doing. ${d.right ? `You’ve got ${d.right} right so far.` : ""}</p>
  ${group("", d.seen.map((l) => go(l.title, l.given === null ? "Not answered yet" : l.given === l.right ? "Answered right" : "Worth another look", "lesson", `data-id="${l.id}"`)))}
  ${d.left ? `<p class="pad note">${plural(d.left, "more lesson")} still to come.</p>` : ""}` : empty("No lessons yet", "The first arrives with the first day’s figures."));
ACT.lesson = (el) => { const l = kept.learn.seen.find((x) => x.id === el.dataset.id); openSheet(l.title, lessonCard(l)); };

// ── Results ─────────────────────────────────────────────────────────────────
let span = "short";
screen("proof", "Results", (d) => {
  const p = d[span];
  return `<div class="picks">${seg("Kind of idea", "span", [["short", "Weeks"], ["long", "Years"]], span)}</div>
  <section class="group"><p class="lead">${esc(p.said)}</p>${p.bars.length ? `<div class="bars">${p.bars.map((b) => `<div class="bar ${b.key}${b.down ? " down" : ""}"><div class="l"><span>${esc(b.name)}</span><span>${esc(b.said)}</span></div><i style="width:${b.size}%"></i></div>`).join("")}</div><p>Average for each, after costs. Striped means a loss.</p>` : ""}</section>
  ${p.trades.length ? part("Every idea so far", p.trades.map((t) => stockRow(t, t.sub, t.made))) : ""}
  <section class="group"><h2 class="title">How this works</h2><p class="lead">No money is involved. Acorn “buys” each idea at the next close, unless it’s already above the buying range. Then it follows its own rules for selling.</p>
  <p>The same amount goes into three random stocks and one plain fund, XEQT, on the same day. US ideas are charged 3.2% for changing money and trading, and Canadian ones 0.3%. Changes in the dollar aren’t counted.</p></section>`;
});
ACT.span = (el) => { span = el.dataset.v; SCREENS.proof.draw(); };

// ── Settings ────────────────────────────────────────────────────────────────
const canPush = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let mine = null, set = null;
const swit = (name, sub, act, on, data = "") => `<div class="row"><span class="name">${esc(name)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span><button class="switch" role="switch" aria-checked="${!!on}" aria-label="${esc(name)}" data-act="${act}" ${data}><i></i></button></div>`;
SCREENS.settings = {
  draw() {
    pushed("Settings", !set ? loading : `${group("Notifications", [canPush ? swit("On this phone", "", "pushing", mine) : '<div class="row"><span class="name">This browser can’t show them</span></div>', ...(mine ? ['<button class="row do" data-act="pushtest">Send one to try</button>'] : [])])}
      ${group("Which ones", set.kinds.map(([k, t, sub, on]) => swit(t, sub, "which", on, `data-v="${k}"`)))}
      ${group("App", [themeRow(), ...appRows()])}
      ${group("Figures", [line("Last looked", set.looked ? ago(set.looked) : "Not yet"), '<button class="row do" data-act="look">Look for new ones now</button>'], `<p>${set.trouble ? `${esc(set.trouble)} ` : ""}They come from the open-source stock-screener project, after each day’s close, and some companies’ accounts come from the US regulator. Acorn’s ideas come from fixed rules and can be wrong. It isn’t financial advice, and it can’t buy or sell anything.</p>`)}`);
  },
  async load() {
    try {
      try { mine = canPush ? await (await navigator.serviceWorker.getRegistration("/acorn/"))?.pushManager.getSubscription() : null; } catch { mine = null; }
      set = await api("settings");
      if (shown() === "settings") SCREENS.settings.draw();
    } catch (e) { setBody("settings", failed(e, "reload")); }
  },
};
ACT.pushing = async () => {
  try {
    if (mine) {
      await api("push/off", "POST", { endpoint: mine.endpoint });
      await mine.unsubscribe();
    } else {
      if (await Notification.requestPermission() !== "granted") throw new Error("Notifications are blocked for Acorn. Allow them in the phone’s settings for this app.");
      const { key } = await api("push"), reg = await navigator.serviceWorker.ready;
      const raw = Uint8Array.from(atob(key.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
      await api("push", "POST", (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: raw })).toJSON());
    }
    SCREENS.settings.load();
  } catch (e) { problem(e); }
};
ACT.pushtest = async () => { try { await api("push/test", "POST", {}); snack("Sent"); } catch (e) { problem(e); } };
ACT.which = async (el) => { const on = el.getAttribute("aria-checked") !== "true"; try { await api("notify", "POST", { [el.dataset.v]: on }); el.setAttribute("aria-checked", on); } catch (e) { problem(e); } };

// ── Starting ────────────────────────────────────────────────────────────────
applyTheme();
show("today");
async function arrive(link) {
  if (location.hash) history.replaceState(history.state, "", location.pathname);
  while (_layers.length) await closeLayer();
  if (link.startsWith("stock-")) return openStock(link.slice(6));
  if (TABS.some(([t]) => t === link)) show(link);
}
if (location.hash) arrive(location.hash.slice(1));
navigator.serviceWorker?.addEventListener("message", (e) => e.data?.link && arrive(e.data.link));
document.addEventListener("visibilitychange", () => { if (!document.hidden && !busy()) SCREENS[shown()].load(); });
