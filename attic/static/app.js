/* Attic's screens. What's counted, matched and moved is all worked out by the server;
   nothing here can move a file without the sheet that asks (askSheet). */
"use strict";

Object.assign(ICONS, {
  house: '<path d="M3 12l9-8 9 8M6 10v10h12V10M6 15h12"/>', file: '<path d="M6 3h8l4 4v14H6zM14 3v4h4"/>',
  box: '<path d="M4 8h16v12H4zM4 8l2-4h12l2 4M10 12h4"/>', edit: '<path d="M4 20l1-4.500L16.500 4l3.500 3.500L8.500 19z"/>',
  sync: '<path d="M19.500 12a7.500 7.500 0 01-13.300 4.800M4.500 12a7.500 7.500 0 0113.300-4.800M18 3.500v4h-4M6 20.500v-4h4"/>',
});
const TABS = [["home", "Storage", "house"], ["files", "Files", "file"], ["archive", "Archive", "box"], ["tools", "Tools", "tool"]];
const chev = () => icon("chev", 18);
const go = (title, sub, act, data = "", end = chev()) =>
  `<button class="row" data-act="${act}" ${data}><span class="name">${esc(title)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span>${end}</button>`;
const line = (name, value) => `<div class="row"><span class="name">${esc(name)}</span><span class="val">${esc(value)}</span></div>`;
const id = (el) => el.dataset.id;
const picked = new Map();        // files ticked, on whichever list is open
const busy = () => picked.size > 0 || sending > 0 || page === "bench" || $("#sheet").open || !!document.activeElement?.matches?.("input,textarea");
const get = (path, name, then, act) => api(path).then(then).catch((e) => setBody(name, failed(e, act)));
const loading = '<p class="pad note">Loading</p>';
const pushed = (title, body, buttons = "", foot = "") => setView(`${header(title, buttons, { pushed: true })}<div id="body" class="body">${body}</div>${foot}`);

// Looks again every so often, only while something is going on and the app is in view.
let _again = null;
function again(name, every, on = true) {
  if (shown() !== name) return;    // an answer for the page underneath: it loads again when it's back
  clearTimeout(_again);
  if (on) _again = setTimeout(() => (shown() === name && !document.hidden && !$("#sheet").open ? SCREENS[name].load() : again(name, every)), every);
}

// ── Storage ─────────────────────────────────────────────────────────────────
let home = null, account = null;
const boxes = (b) => [["other", b.other], ["", b.drive], ["go", b.go], ["trash", b.trash]].map(([c, n]) => `<i class="bx ${c}"></i>`.repeat(n || 0)).join("");
const PILE = [[134, 72], [158, 72], [182, 72], [206, 72], [146, 48], [170, 48], [194, 48]];
const roof = (n) => `<svg class="roof" viewBox="0 0 350 104" aria-hidden="true"><path d="M175 6L340 98H10z" fill="var(--roof)" stroke="var(--plank)" stroke-width="7" stroke-linejoin="round"/>${
  PILE.slice(0, n).map(([x, y]) => `<rect x="${x}" y="${y}" width="21" height="21" rx="3" fill="var(--box)"/><rect x="${x + 8}" y="${y}" width="5" height="11" fill="#fff" opacity=".35"/>`).join("")
}<text x="${n ? 104 : 175}" y="${n ? 90 : 78}" text-anchor="middle" fill="#fff" font-size="15" font-weight="600">NAS</text></svg>`;
function floor(a) {
  const why = a.lost ? "Needs connecting again" : a.reading && !a.read ? "Reading the list of files" : a.wrong || (!a.read ? "Not read yet" : !Object.keys(a.boxes).length ? "" : null);
  return `<button class="floor" data-act="account" data-id="${esc(a.id)}"><span class="t"><b>${esc(a.name)}</b><span>${esc(a.said)}</span></span>
    <span class="boxes" aria-hidden="true">${why === null ? boxes(a.boxes) : `<span class="note">${esc(why)}</span>`}</span></button>`;
}
function homeBody() {
  const h = home;
  if (!h.accounts.length) return empty("Connect your first Google account", "Attic shows what fills it, and moves old files to the NAS when you say so.", button("Connect an account", "accounts"));
  const read = h.accounts.some((a) => a.read);
  return `<div class="head">${read ? `<p>You could move</p><strong class="big">${h.any ? h.could : "Nothing"}</strong>` : "<p>Reading your files. The first time can take a few minutes.</p>"}
    <div class="house">${roof(h.archived.boxes)}<div class="floors">${h.accounts.map(floor).join("")}</div></div>
    ${read ? `<div class="key">${[["go", "Could move"], ["", "Drive"], ["other", "Photos and Gmail"], ["trash", "Trash"]].map(([c, t]) => `<span><i class="bx ${c}"></i>${t}</span>`).join("")}</div>` : ""}</div>
    ${h.job ? group("", [go({ move: "Moving files", back: "Putting a file back", empty: "Emptying the trash", duplicates: "Clearing duplicates", swap: "Swapping for smaller ones" }[h.job.kind], h.job.so_far, "open", `data-id="job-${h.job.id}"`)]) : ""}
    ${h.needs.length ? `<section class="group"><h2 class="title">Needs you</h2><div class="rows">${h.needs.map((n) => go(n.title, n.sub, "need", `data-id="${esc(n.key)}"`)).join("")}</div></section>` : ""}
    ${group("", [h.archived.any ? go("In the attic", h.archived.files, "tab", 'data-v="archive"', `<strong>${h.archived.size}</strong>`) : `<div class="row"><span class="name">Nothing in the attic yet<span class="sub">What you move to the NAS is counted here</span></span></div>`])}`;
}
SCREENS.home = {
  draw() { setView(`${header("Attic", home?.accounts.length ? iconButton("sync", "Look again", "look") : "")}<div id="body" class="body flush">${home ? homeBody() : loading}</div>`); },
  load() {
    return get("home", "home", (h) => {
      const first = !home?.accounts.length !== !h.accounts.length;
      home = h;
      if (shown() === "home") first ? SCREENS.home.draw() : setBody("home", homeBody());
      again("home", 2500, !!h.job || h.accounts.some((a) => a.reading));
    }, "reload");
  },
};
ACT.reload = () => SCREENS[shown()].load();
ACT.look = async () => {
  try { await api("look", "POST", {}); snack("Looking again. The front page updates by itself."); setTimeout(() => shown() === "home" && SCREENS.home.load(), 600); } catch (e) { problem(e, ACT.look); }
};
ACT.need = (el) => {
  const n = home.needs.find((x) => x.key === id(el));
  if (!n.later) return open(n.link);
  openSheet(n.title, `<p class="note">${esc(n.sub)}</p>${group("Remind me later", [["In a week", 7], ["In a month", 30], ["In a year", 365]].map(([t, d]) =>
    `<button class="row do" data-act="later" data-id="${esc(n.key)}" data-days="${d}">${t}</button>`))}<div class="btns">${button("Open it", "open", "main", `data-id="${esc(n.link)}"`)}</div>`);
};
ACT.later = async (el) => {
  const keys = [id(el)], days = +el.dataset.days;
  await closeLayer();
  notNow(keys, days);
};
async function notNow(keys, days = 30, then = () => SCREENS[shown()].load()) {
  try {
    await api("later", "POST", { keys, days });
    then();
    if (days) snack(`Hidden for ${{ 7: "a week", 30: "a month", 365: "a year" }[days]}`, { action: "Undo", onAction: () => notNow(keys, 0, then) });
  } catch (e) { problem(e); }
}

// Where a line, or a notification, leads.
async function open(link) {
  while (_layers.length) await closeLayer();
  const [what, ...rest] = String(link).split("-"), one = rest.join("-");
  if (what === "review") { view = "review"; return show("files"); }
  if (what === "trash") return show("archive");
  if (what === "tools" || what === "chore") { show("tools"); if (one) { chore = { id: +one }; pushPage("chore"); } return; }
  if (tab !== "home") show("home");
  if (what === "job") { job = { id: +one }; return pushPage("job"); }
  if (what === "account") { account = one; return pushPage("account"); }
  if (["accounts", "nas", "copy", "notify"].includes(what)) pushPage(what);
}
ACT.open = (el) => open(id(el));
ACT.page = (el) => pushPage(el.dataset.v);
ACT.account = (el) => { account = id(el); pushPage("account"); };

SCREENS.account = {
  draw() {
    const a = home?.accounts.find((x) => x.id === account);
    if (!a) return pushed("Account", home ? empty("That account isn’t connected any more") : loading);
    pushed(a.name, `${group("", [line("Google account", a.email), line("Used", a.said || "Not read yet"), ...(a.read ? [line("Drive", a.drive), line("Photos and Gmail together", a.other), line("Trash", a.trash), line("Read", a.when)] : [])],
      a.other && a.read ? "<p>Google gives Photos and Gmail as one figure, and doesn’t let apps like this one move photos already there.</p>" : "")}
      ${a.wrong ? `<p class="pad note bad">${esc(a.wrong)}</p>` : ""}
      ${group("", [a.lost ? go("Connect it again", "Google signed it out", "page", 'data-v="accounts"') : go("Its files", a.go ? `${a.go} could move` : "", "accountfiles"),
        ...(a.has_trash && !a.lost ? [`<button class="row do" data-act="empty">Empty its Drive trash</button>`] : [])])}`);
  },
  load() { return get("home", "account", (h) => { home = h; SCREENS.account.draw(); }, "reload"); },
};
ACT.accountfiles = async () => { filter = { ...NONE, account }; view = "all"; await closeLayer(); show("files"); };
ACT.empty = async () => {
  const done = snack("Reading the trash", { kind: "work" });
  try { const j = await api("ask/empty", "POST", { account }); done(); askSheet(j); } catch (e) { problem(e); }
};

// ── Asking: the only way anything moves ─────────────────────────────────────
let job = null;
const NOTES = {
  move: () => "Each copy is checked first. The originals then go to Drive’s trash, where you can get them back for 30 days.",
  duplicates: (j) => `“${j.keep.name}” stays. The rest go to Drive’s trash, where you can get them back for 30 days.`,
  empty: () => "This can’t be undone. Google deletes them for good.",
  back: () => "The file stays on the NAS too.",
  swap: (j) => `${j.count === 1 ? "The original is" : "The originals are"} copied to the NAS and checked first. The link and sharing in Drive stay the same.`,
};
function askSheet(j) {
  const t = { move: [`Move ${j.files} to the NAS?`, `Move ${j.files}`], duplicates: [`Remove ${j.files}?`, "Move to trash"], empty: [`Delete ${j.files} for good?`, `Delete ${j.files}`], back: ["Put it back in Drive?", "Put it back"],
    swap: j.count === 1 ? ["Swap it for a smaller one?", "Swap it"] : [`Swap ${j.files} for smaller ones?`, `Swap ${j.files}`] }[j.kind];
  let answered = false;
  openSheet(t[0], `<div class="group"><div class="rows">${j.kind === "swap" ? line("In Drive now", j.size) + line(j.count === 1 ? "Smaller one" : "Smaller ones", j.small) + line(`Frees in ${j.from}`, j.frees) + line(j.count === 1 ? "Original goes to" : "Originals go to", `${j.to}, on the NAS`) : line("Size", j.size)}${j.kind === "swap" ? "" : j.kind === "back" ? "" : line("From", j.from)}${j.kind === "move" || j.kind === "back" ? line("To", j.to) : ""}
    ${j.kind === "empty" ? line("Copied to the NAS by Attic", j.ours) + line("Put there some other way", j.count - j.ours) : ""}
    <details><summary class="row"><span class="name">See ${j.count === 1 ? "the file" : `the ${j.files}`}</span>${chev()}</summary>${j.items.map((i) => line(i.name, i.size)).join("")}${j.rest ? line(`and ${j.rest} more`, "") : ""}</details></div></div>
    ${j.shared ? `<p class="note bad">${j.count === 1 ? "It’s" : j.shared === 1 ? "One is" : `${j.shared} are`} shared. ${j.kind === "swap" ? "The people it’s shared with get the smaller one." : "The people it’s shared with lose it too."}</p>` : ""}<p class="note">${esc(NOTES[j.kind](j))}</p>
    <div class="btns">${button("Cancel", "close", "")}${button(t[1], "approve", "main")}</div>`, { onClose: () => { if (!answered) api(`jobs/${j.id}/cancel`, "POST", {}).catch(() => {}); } });
  ACT.approve = async (el) => {
    if (answered) return;
    answered = el.disabled = true;
    try {
      job = await api(`jobs/${j.id}/approve`, "POST", {});
      picked.clear();
      while (_layers.length) await closeLayer();
      pushPage("job");
    } catch (e) { await closeLayer(); problem(e); }
  };
}

// ── While it's going on ─────────────────────────────────────────────────────
const place = (n, top, cls = "") => Array.from({ length: n }, (_, i) => `<i class="bx ${cls}" style="left:${4 + i * 14}%;top:${top}px"></i>`).join("");
function lift(j) {
  const up = j.count > 4 ? Math.ceil(j.done / j.count * 4) : j.done, now = j.items.find((i) => i.state === "copying"), rest = Math.min(4, j.count - j.done - j.left - (now ? 1 : 0));
  return `<div class="lift" aria-hidden="true"><span style="top:0">NAS</span><i class="up"></i>${place(up, 12)}${now ? `<i class="bx go rise" style="left:62%;top:${172 - (now.share || 0) * 1.1}px"></i>` : ""}${place(rest, 172, "go")}<span style="bottom:8px">${esc(j.from)}</span></div>`;
}
const TITLES = { move: "Moving files", duplicates: "Duplicates", empty: "Emptying the trash", back: "Putting it back", swap: "Swapping" };
SCREENS.job = {
  draw() {
    const j = job;
    if (!j?.items) return pushed("", loading);
    const said = { queued: "Starting", running: j.time || `${j.share}%`, ending: "Stopping", stopped: "Stopped", done: "Done", ended: "Stopped by you" }[j.state];
    pushed(TITLES[j.kind], `<div class="head"><p>${esc(j.so_far)}</p><strong class="big">${said}</strong>${j.kind === "move" ? lift(j) : ""}</div>
      ${j.problem ? `<div class="group"><p class="note bad" style="margin-top:0">${esc(j.problem)}</p><div class="btns">${button("Leave the rest", "jobdo", "", 'data-v="stop"')}${button("Carry on", "jobdo", "main", 'data-v="continue"')}</div></div>` : ""}
      ${group("", j.items.map((i) => `<div class="row"><span class="name">${esc(i.name)}<span class="sub">${esc(i.sub)}</span>${i.share !== null ? `<span class="bar"><i style="width:${i.share}%"></i></span>` : ""}</span>${i.state === "done" ? icon("check", 22, 2.4) : i.state === "left" ? icon("warn", 20) : ""}</div>`)
        .concat(j.rest ? [`<div class="row"><span class="name">and ${j.rest} more</span></div>`] : []),
      `${j.running ? "<p>You can close the app. It carries on without it.</p>" : j.kind === "move" && j.done ? "<p>The space comes back when Drive empties its trash, or sooner if you empty it.</p>" : ""}
       ${j.running && j.state !== "ending" ? `<div class="btns">${button("Stop after this file", "jobdo", "", 'data-v="stop"')}</div>` : ""}`)}`);
    $("#body").classList.add("flush");
    $(".top").classList.add("band");
    paintStatusBar();
  },
  load() {
    return get(`jobs/${job.id}`, "job", (j) => {
      const at = $("#body")?.scrollTop;
      job = j;
      if (shown() !== "job") return;
      SCREENS.job.draw();
      $("#body").scrollTop = at || 0;
      again("job", 2000, j.running);
    }, "reload");
  },
};
ACT.jobdo = async (el) => { try { job = await api(`jobs/${job.id}/${el.dataset.v}`, "POST", {}); SCREENS.job.draw(); again("job", 1000); } catch (e) { problem(e); } };

// ── Files ───────────────────────────────────────────────────────────────────
const NONE = { kind: "", mb: "0", days: "0", account: "", q: "" };
let view = "review", filter = { ...NONE }, cards = null, list = null, rule = null, finding = false, asked = 0;
const key = (f) => `${f.account}:${f.id}`;
const fileRow = (f) => `<button class="file" role="checkbox" aria-checked="${picked.has(key(f))}" data-act="tick" data-id="${esc(key(f))}"><i class="tick">${icon("check", 16, 3)}</i><span><b>${esc(f.name)}</b><span class="sub">${esc(f.sub)}</span></span><strong>${f.size}</strong></button>`;
const listed = () => (page === "rule" ? rule : list)?.files || [];
ACT.tick = (el) => {
  const f = listed().find((x) => key(x) === id(el));
  picked.has(id(el)) ? picked.delete(id(el)) : picked.set(id(el), f);
  el.setAttribute("aria-checked", picked.has(id(el)));
  foot();
};
ACT.all = () => {
  const on = listed().every((f) => picked.has(key(f)));
  for (const f of listed()) on ? picked.delete(key(f)) : picked.set(key(f), f);
  for (const el of document.querySelectorAll(".file")) el.setAttribute("aria-checked", !on);
  foot();
};
function foot() {
  const at = $("#foot");
  if (!at) return;
  const n = picked.size;
  at.hidden = !n;
  at.innerHTML = n ? `${[...picked.values()].every(canShrink) ? `<button class="inline" data-act="shrink">Make ${n === 1 ? "it" : "them"} smaller instead</button>` : ""}<div class="btns">${button("Not now", "skip", "")}${button(`Review ${plural(n, "file")}`, "review", "main")}</div>` : "";
  const all = $("[data-act=all]");
  if (all) all.textContent = listed().every((f) => picked.has(key(f))) ? "Untick all" : "Tick all";
}
ACT.review = async (el) => {
  el.disabled = true;
  try { askSheet(await api("ask/move", "POST", { files: [...picked.values()].map(({ account: a, id: i }) => ({ account: a, id: i })) })); } catch (e) { problem(e); }
  el.disabled = false;
};
ACT.skip = () => { const keys = [...picked.keys()].map((k) => `file:${k}`); picked.clear(); foot(); notNow(keys, 365); };

const cardOf = (r) => r.hidden
  ? `<div class="card off"><div class="l"><span>${esc(r.name)}</span></div><span class="sub">Hidden for now. ${esc(r.about)}</span><div class="btns">${button("Show again", "ruleshow", "", `data-id="${r.id}"`)}</div></div>`
  : `<div class="card${r.any ? "" : " off"}"><div class="l"><span>${esc(r.name)}</span><span>${r.any ? r.size : ""}</span></div><span class="sub">${r.any ? `${r.files}. ` : "Nothing now. "}${esc(r.about)}</span>
    <div class="btns">${r.any ? button("See files", "rule", "main", `data-id="${r.id}"`) + button("Not now", "rulelater", "", `data-id="${r.id}"`) : button("Change", "ruleedit", "", `data-id="${r.id}"`)}</div></div>`;
const select = (name, label, options) => `<select aria-label="${label}" data-f="${name}" class="${filter[name] !== NONE[name] ? "on" : ""}">${options.map(([v, t]) => `<option value="${esc(v)}" ${String(v) === filter[name] ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
const chips = (l) => `<div class="chips">${select("days", "Age", l.ages)}${select("mb", "Size", l.sizes)}${select("kind", "Type", [["", "Any type"], ...l.kinds])}${l.accounts.length > 1 ? select("account", "Account", [["", "All accounts"], ...l.accounts]) : ""}</div>`;
document.addEventListener("change", (e) => {
  if (!e.target.dataset.f) return;
  filter[e.target.dataset.f] = e.target.value;
  picked.clear();
  SCREENS.files.load();
});
const copyRow = (f, keep, g) => `<button class="file" role="radio" aria-checked="${keep}" data-act="keep" data-g="${g}" data-id="${esc(key(f))}"><i class="tick dot">${icon("check", 16, 3)}</i><span><b>${esc(f.name)}</b><span class="sub">${esc(f.sub)}</span><span class="sub">${esc(f.place)}</span></span></button>`;
const EMPTY = { all: ["Nothing here", "No files match."], shared: ["No shared files", "Files you’ve shared are never suggested. They’d be listed here, and you could still move one yourself."] };
function filesBody() {
  if (view === "review") {
    if (!cards) return loading;
    return cards.accounts.length ? `${cards.rules.map(cardOf).join("")}<div class="group"><div class="rows"><button class="row do" data-act="ruleedit">Add a rule</button></div><p>Rules only point files out. Nothing moves until you say so.</p></div>`
      : empty("No account yet", "Connect one to see its files.", button("Connect an account", "accounts"));
  }
  if (!list) return loading;
  if (view === "duplicates") {
    if (!list.groups.length) return empty("No duplicates", "No file is kept twice in your accounts.");
    return `<div class="total">${esc(list.total)}</div>${list.groups.map((g, n) => `<div class="card" role="radiogroup" aria-label="Which ${esc(g.name)} to keep"><div class="l"><span>${plural(g.files.length, "copy", "copies")}</span><span>${g.size} each</span></div><span class="sub">Choose the one to keep</span>
      <div>${g.files.map((f) => copyRow(f, key(f) === (g.keep || key(g.files[0])), n)).join("")}</div><div class="btns">${button(`Review the other${g.files.length > 2 ? ` ${g.files.length - 1}` : ""}`, "others", "", `data-g="${n}"`)}</div></div>`).join("")}`;
  }
  const none = !list.any && JSON.stringify(filter) === JSON.stringify(NONE);
  if (none) return empty(...EMPTY[view]);
  return `${chips(list)}${list.any ? `<div class="total"><span>${esc(list.total)}, largest first</span><button data-act="all">Tick all</button></div>${list.files.map(fileRow).join("")}${list.more ? button("Show more", "morefiles", "more") : ""}
    ${view === "all" && list.docs ? `<p class="pad note">${plural(list.docs, "Google Doc, Sheet or Slide", "Google Docs, Sheets and Slides")} ${list.docs === 1 ? "isn’t" : "aren’t"} listed. They take no space.</p>` : ""}` : '<p class="pad note">No files match.</p>'}`;
}
SCREENS.files = {
  draw() {
    if (view === "review") picked.clear();  // left over from a rule's own page
    const top = finding ? `<header class="top band finding"><input id="find" class="find" type="search" placeholder="Search your files" aria-label="Search your files" value="${esc(filter.q)}">${iconButton("x", "Close search", "endfind")}</header>`
      : header("Files", view === "all" || view === "shared" ? iconButton("search", "Search", "find") : "");
    setView(`${top}<div class="tabs band">${[["review", "To review"], ["all", "All files"], ["duplicates", "Duplicates"], ["shared", "Shared"]].map(([v, t]) => `<button data-act="view" data-v="${v}" aria-pressed="${v === view}">${t}</button>`).join("")}</div>
      <div id="body" class="body">${filesBody()}</div><div id="foot" class="foot" hidden></div>`);
    foot();
  },
  async load(more = false) {
    const mine = ++asked, was = view;
    try {
      if (view === "review") cards = await api("review");
      else {
        const got = await api(view === "duplicates" ? "duplicates" : `files?${new URLSearchParams({ ...filter, view, at: more ? list.files.length : 0 })}`);
        if (mine !== asked || was !== view) return;
        list = more ? { ...got, files: [...list.files, ...got.files] } : got;
      }
      if (mine !== asked) return;
      setBody("files", filesBody());
      foot();
    } catch (e) { if (mine === asked) setBody("files", failed(e, "reload")); }
  },
};
ACT.morefiles = () => SCREENS.files.load(true);
ACT.view = (el) => { view = el.dataset.v; list = null; finding = false; filter = { ...NONE }; picked.clear(); SCREENS.files.draw(); SCREENS.files.load(); };
ACT.find = () => { finding = true; SCREENS.files.draw(); $("#find").focus(); };
ACT.endfind = () => { finding = false; filter.q = ""; SCREENS.files.draw(); SCREENS.files.load(); };
let _typing = null;
document.addEventListener("input", (e) => {
  if (e.target.id !== "find") return;
  clearTimeout(_typing);
  _typing = setTimeout(() => { if (tab === "archive") { looking = e.target.value; SCREENS.archive.load(); } else { filter.q = e.target.value; picked.clear(); SCREENS.files.load(); } }, 250);
});
ACT.keep = (el) => {
  list.groups[el.dataset.g].keep = id(el);
  for (const x of el.parentElement.children) x.setAttribute("aria-checked", x === el);
};
ACT.others = async (el) => {
  const g = list.groups[el.dataset.g], bare = (f) => ({ account: f.account, id: f.id }), keep = g.files.find((f) => key(f) === g.keep) || g.files[0];
  try { askSheet(await api("ask/duplicates", "POST", { keep: bare(keep), files: g.files.filter((f) => f !== keep).map(bare) })); } catch (e) { problem(e, SCREENS.files.load); }
};

// ── Rules ───────────────────────────────────────────────────────────────────
ACT.rule = (el) => { rule = { id: +id(el) }; picked.clear(); pushPage("rule"); };
ACT.rulelater = (el) => notNow([`rule:${id(el)}`]);
ACT.ruleshow = (el) => notNow([`rule:${id(el)}`], 0);
SCREENS.rule = {
  draw() {
    pushed(rule.rule?.name || "Files", !rule.rule ? loading : rule.files.length ? `<p class="pad note" style="margin-top:0">${esc(rule.rule.about)}</p><div class="total"><span>${esc(rule.total)}, largest first</span><button data-act="all">Tick all</button></div>${rule.files.map(fileRow).join("")}`
      : empty("Nothing left here", "No file matches this rule now."), iconButton("edit", "Change this rule", "ruleedit"), '<div id="foot" class="foot" hidden></div>');
    foot();
  },
  load() { return get(`rules/${rule.id}`, "rule", (r) => { rule = { ...r, id: rule.id }; if (shown() === "rule") SCREENS.rule.draw(); }, "reload"); },
};
let form = null;
const toggles = (name, options, many) => `<div class="ticks" role="group">${options.map(([v, t]) => `<button type="button" data-act="formset" data-n="${name}" data-v="${esc(v)}" ${many ? "data-many" : ""} aria-pressed="${many ? form[name].includes(v) : form[name] === v}">${esc(t)}</button>`).join("")}</div>`;
ACT.ruleedit = async (el) => {
  try { cards = cards || await api("review"); } catch (e) { return problem(e); }
  const r = page === "rule" ? rule.rule : cards.rules.find((x) => x.id === +id(el));
  form = r ? { id: r.id, name: r.name, kinds: [...r.kinds], mb: r.mb, days: r.days, accounts: [...r.accounts] } : { name: "", kinds: [], mb: 0, days: 365, accounts: [] };
  openSheet(r ? "Change this rule" : "Add a rule", `<label class="field">Name<input id="rulename" maxlength="60" autocomplete="off" value="${esc(form.name)}" placeholder="Attic names it if you don’t"></label>
    <div class="field">Type${toggles("kinds", cards.kinds, true)}<small>None ticked means any type.</small></div><div class="field">Not opened or changed for${toggles("days", cards.ages.map(([d, t]) => [d, t.replace("Over a ", "1 ").replace("Over ", "")]))}</div>
    <div class="field">Size${toggles("mb", cards.sizes)}</div>${cards.accounts.length > 1 ? `<div class="field">Account${toggles("accounts", cards.accounts, true)}<small>None ticked means all of them.</small></div>` : ""}
    <p id="said" class="note"></p><div class="btns">${r ? button("Delete", "ruledelete", "") : ""}${button(r ? "Save" : "Add", "rulesave")}</div>`);
};
ACT.formset = (el) => {
  const { n, v } = el.dataset, val = n === "mb" || n === "days" ? +v : v;
  if ("many" in el.dataset) form[n] = form[n].includes(val) ? form[n].filter((x) => x !== val) : [...form[n], val];
  else form[n] = val;
  for (const b of el.parentElement.children) b.setAttribute("aria-pressed", "many" in el.dataset ? form[n].includes(b.dataset.v) : b === el);
};
const formError = (e) => { $("#said").textContent = e.message; $("#said").classList.add("bad"); };
ACT.rulesave = async () => { try { await api("rules", "POST", { ...form, name: $("#rulename").value }); await closeLayer(); SCREENS[shown()].load(); snack("Rule saved"); } catch (e) { formError(e); } };
ACT.ruledelete = async () => {
  try {
    const { id: _, ...was } = form;
    await api(`rules/${form.id}`, "DELETE");
    while (_layers.length) await closeLayer();
    SCREENS[shown()].load();
    snack("Rule deleted", { action: "Undo", onAction: () => api("rules", "POST", was).then(() => SCREENS[shown()].load()).catch(problem) });
  } catch (e) { formError(e); }
};

// ── Archive ─────────────────────────────────────────────────────────────────
let kept = null, looking = "";
function archiveBody() {
  if (!kept) return loading;
  if (!kept.any) return empty("Nothing in the attic yet", "Files you move to the NAS are listed here. Open them, or put them back.", button("See what could move", "open", "main", 'data-id="review"'));
  if (!kept.files.length) return empty("Nothing found", `No file in the attic matches “${looking}”.`);
  return `<div class="total">${esc(kept.total)}</div>${kept.files.map((f) => `<button class="file" data-act="kept" data-id="${f.id}"><span><b>${esc(f.name)}</b><span class="sub${f.here ? "" : " bad"}">${esc(f.here ? f.sub : "Not on the NAS any more")}</span></span><strong>${f.size}</strong></button>`).join("")}${kept.more ? button("Show more", "morekept", "more") : ""}`;
}
SCREENS.archive = {
  draw() { setView(`<header class="top band finding"><input id="find" class="find" type="search" placeholder="Search the attic" aria-label="Search the attic" value="${esc(looking)}">${iconButton("gear", "Settings", "settings")}</header><div id="body" class="body">${archiveBody()}</div>`); },
  async load(more = false) {
    const mine = ++asked;
    try {
      const got = await api(`archive?${new URLSearchParams({ q: looking, at: more ? kept.files.length : 0 })}`);
      if (mine !== asked) return;
      kept = more ? { ...got, files: [...kept.files, ...got.files] } : got;
      setBody("archive", archiveBody());
    } catch (e) { if (mine === asked) setBody("archive", failed(e, "reload")); }
  },
};
ACT.morekept = () => SCREENS.archive.load(true);
ACT.kept = (el) => {
  const f = kept.files.find((x) => x.id === +id(el)), url = `${API}/archive/${f.id}/file`;
  openSheet(f.name, `<div class="group"><div class="rows">${line("Size", f.size)}${line("On the NAS", f.here ? f.place : "Not there any more")}${line("Original", f.original)}</div></div>
    ${f.here ? `<div class="btns"><a class="btn" href="${url}?save=true" download>Save to phone</a><a class="btn main" href="${url}" target="_blank" rel="noopener">Open</a></div>
    ${kept.accounts.length ? group("Put it back in Drive", kept.accounts.map(([a, n]) => `<button class="row do" data-act="back" data-id="${f.id}" data-a="${esc(a)}">${esc(kept.accounts.length > 1 ? `In ${n}` : "Put it back")}</button>`)) : ""}` : ""}`);
};
ACT.back = async (el) => {
  const body = { archive: +id(el), account: el.dataset.a };
  try { const j = await api("ask/back", "POST", body); await closeLayer(); askSheet(j); } catch (e) { await closeLayer(); problem(e); }
};

// ── Settings ────────────────────────────────────────────────────────────────
let set = null;
const settingsPage = (name, title, body, buttons) => {
  SCREENS[name] = {
    draw() { pushed(title, set ? body(set) : loading, buttons); },
    load() { return get("settings", name, (s) => { set = s; if (shown() === name) { const at = $("#body").scrollTop; this.draw(); $("#body").scrollTop = at; } }, "reload"); },
  };
};
settingsPage("settings", "Settings", (s) => `${group("Google", [go("Accounts", s.accounts.map((a) => a.name).join(", ") || "None yet", "page", 'data-v="accounts"')])}
  ${group("Moves", [go("Past moves", "", "page", 'data-v="jobs"'), go("Where files go", s.nas.problem || s.nas.folder, "page", 'data-v="nas"'), go("Second copy", s.copy ? "Set up" : "None yet", "page", 'data-v="copy"')])}
  ${group("App", [go("Notifications", s.phones ? "" : "Off", "page", 'data-v="notify"'), themeRow(), ...appRows()])}`);
const copyable = (text) => `<div class="copy"><code>${esc(text)}</code><button data-act="copytext" data-v="${esc(text)}">Copy</button></div>`;
ACT.copytext = (el) => navigator.clipboard.writeText(el.dataset.v).then(() => { el.textContent = "Copied"; }, () => snack("Press and hold the address to copy it", { kind: "warn" }));
const link = (url, text) => `<a href="${url}" target="_blank" rel="noopener">${text}</a>`;
const steps = (...xs) => `<div class="rows"><ol class="steps">${xs.map((x) => `<li>${x}</li>`).join("")}</ol></div>`;
const SCOPE = "https://www.googleapis.com/auth/drive";
const project = (s) => `<section class="group"><h2>Once, for all your accounts</h2>${steps(
  `Open ${link("https://console.cloud.google.com/projectcreate", "Google Cloud")} and create a project called Attic. It’s free.`,
  `Turn on the ${link("https://console.cloud.google.com/apis/library/drive.googleapis.com", "Google Drive API")}.`,
  `Open ${link("https://console.cloud.google.com/auth/overview", "Google Auth Platform")} and press Get started. Name it Attic, choose External, and give your own email.`,
  `Under Data Access, add this scope and save:${copyable(SCOPE)}`,
  "Under Audience, press Publish app. Left on Testing, Google signs every account out after a week. If the button is grey, fill in the two links it asks for under Branding: any page of yours will do.",
  `Under Clients, create one of type Web application. Add both of these as redirect addresses:${copyable(s.back)}${copyable("http://localhost:8330/attic/api/google/back")}`,
  "Copy the client ID and secret into the boxes below.")}
  <label class="field">Client ID<input id="cid" autocomplete="off" autocapitalize="off" spellcheck="false" value="${esc(s.client)}"></label><label class="field">Client secret<input id="csecret" type="password" autocomplete="off"></label>
  <p id="said" class="note"></p><div class="btns">${button("Save", "client")}</div></section>`;
settingsPage("accounts", "Accounts", (s) => `${s.accounts.length ? group("Connected", s.accounts.map((a) => go(a.name, a.lost ? "Google signed it out. Connect it again" : a.email, "oneaccount", `data-id="${esc(a.id)}"`))) : ""}
  ${s.client ? `<div class="group"><div class="btns" style="margin-top:0">${button(s.accounts.length ? "Connect another, or again" : "Connect an account", "connect")}</div><p>Google warns that it hasn’t checked this app, because it’s yours alone. Choose Advanced, then Go to Attic, and tick the box for Google Drive.</p></div>
    ${group("If Google refuses the address", ['<button class="row do" data-act="paste">Connect by pasting instead</button>', '<button class="row do" data-act="reproject">Change the client ID and secret</button>'])}` : ""}
  <div id="project" ${s.client ? "hidden" : ""}>${project(s)}</div>`);
ACT.accounts = () => pushPage("accounts");
ACT.reproject = () => { $("#project").hidden = false; $("#project").scrollIntoView({ behavior: "smooth" }); };
ACT.client = async () => { try { await api("google/client", "POST", { id: $("#cid").value, secret: $("#csecret").value }); snack("Saved. Now connect an account."); $("#body").scrollTop = 0; SCREENS.accounts.load(); } catch (e) { formError(e); } };
ACT.connect = async () => { try { location.href = (await api("google/begin", "POST", {})).url; } catch (e) { problem(e); } };
ACT.paste = async () => {
  try {
    const { url } = await api("google/begin", "POST", { paste: true });
    openSheet("Connect by pasting", `<section class="group">${steps(`${link(esc(url), "Open Google’s page")} and allow Attic.`, "It ends on a page that doesn’t open. That’s expected.", "Copy that page’s whole address, and paste it here.")}</section>
      <label class="field">Address<input id="address" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="http://localhost:8330/"></label><p id="said" class="note"></p><div class="btns">${button("Connect", "pasted")}</div>`);
  } catch (e) { problem(e); }
};
ACT.pasted = async () => { try { await api("google/paste", "POST", { address: $("#address").value }); await closeLayer(); snack("Connected. Reading its files now."); SCREENS.accounts.load(); } catch (e) { formError(e); } };
ACT.oneaccount = (el) => {
  const a = set.accounts.find((x) => x.id === id(el));
  openSheet(a.name, `<p class="note">${esc(a.email)}</p><label class="field">Name<input id="aname" maxlength="40" autocomplete="off" value="${esc(a.name)}"></label><p id="said" class="note"></p>
    <div class="btns">${button("Disconnect", "disconnect", "", `data-id="${esc(a.id)}"`)}${button("Save", "rename", "main", `data-id="${esc(a.id)}"`)}</div>`);
};
ACT.rename = async (el) => { try { await api(`accounts/${encodeURIComponent(id(el))}`, "POST", { name: $("#aname").value }); await closeLayer(); SCREENS[shown()].load(); } catch (e) { formError(e); } };
ACT.disconnect = (el) => openSheet("Disconnect it?", `<p class="note">Attic forgets the account and its list. Files already on the NAS stay there and in the archive. Nothing in Google changes.</p><div class="btns">${button("Keep it", "close", "")}${button("Disconnect", "disconnected", "main", `data-id="${esc(id(el))}"`)}</div>`);
ACT.disconnected = async (el) => { try { await api(`accounts/${encodeURIComponent(id(el))}`, "DELETE"); await closeLayer(); home = cards = null; SCREENS[shown()].load(); snack("Disconnected"); } catch (e) { await closeLayer(); problem(e); } };

settingsPage("nas", "Where files go", (s) => `${group("", [line("Folder on the NAS", s.nas.folder), line("Ready", s.nas.problem ? "Not yet" : "Yes")], s.nas.problem ? `<p class="bad">${esc(s.nas.problem)}</p>` : "<p>Files go in a folder for each account, laid out as they are in Drive. They’re ordinary files you can open without Attic.</p>")}
  ${s.nas.problem ? `<section class="group"><h2>Making the folder</h2>${steps("In DSM, open Control Panel, then Shared Folder, and press Create.", "Name it Attic, on Volume 1.", "On the page for permissions, tick Read/Write for the user that runs Attic: the one you use in the terminal.")}<div class="btns">${button("Check again", "reload")}</div></section>` : ""}`);
settingsPage("copy", "Second copy", (s) => `<section class="group"><p style="margin-top:0;font-size:16px;color:var(--ink)">Once Drive’s trash empties, the NAS has the only copy of what you moved. Two disks in the NAS help if one fails, but not if the NAS is stolen, damaged, or a file is deleted by mistake.</p></section>
  <section class="group"><h2>With a USB drive and Hyper Backup</h2>${steps("Plug a USB drive into the NAS, with more room than the attic takes.", "In DSM’s Package Center, install Hyper Backup.", "Open it, press the plus, and make a backup of folders. Choose Local Folder and USB.",
    "Choose the USB drive, then tick the shared folder Attic.", "Set it to run every day or week, with an integrity check, and turn on backup rotation.", "When the first backup is done, open Backup Explorer and restore one file, to see that it works.")}</section>
  ${group("", [`<div class="row"><span class="name">It’s set up and running<span class="sub">Attic can’t check this itself</span></span><button class="switch" role="switch" aria-label="It’s set up and running" aria-checked="${!!s.copy}" data-act="copied"><i></i></button></div>`])}`);
ACT.copied = async (el) => { const on = el.getAttribute("aria-checked") !== "true"; try { await api("copy", "POST", { on }); set.copy = on; el.setAttribute("aria-checked", on); } catch (e) { problem(e); } };

let past = null;
SCREENS.jobs = {
  draw() { pushed("Past moves", !past ? loading : past.length ? group("", past.map((j) => go({ move: `${plural(j.done, "file")} moved`, duplicates: `${plural(j.done, "duplicate")} removed`, empty: "Trash emptied", back: "Put back in Drive", swap: `${plural(j.done, "file")} swapped for smaller` }[j.kind], [j.when, j.freed, j.left ? `${j.left} left` : ""].filter(Boolean).join(", "), "job", `data-id="${j.id}"`))) : empty("No moves yet")); },
  load() { return get("jobs", "jobs", (r) => { past = r.jobs; if (shown() === "jobs") SCREENS.jobs.draw(); }, "reload"); },
};
ACT.job = (el) => { job = { id: +id(el) }; pushPage("job"); };

// ── Notifications ───────────────────────────────────────────────────────────
const canPush = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
let mine = null;                 // this phone's own subscription
const swit = (label, sub, act, on, data = "") => `<div class="row"><span class="name">${esc(label)}${sub ? `<span class="sub">${esc(sub)}</span>` : ""}</span><button class="switch" role="switch" aria-label="${esc(label)}" aria-checked="${!!on}" data-act="${act}" ${data}><i></i></button></div>`;
settingsPage("notify", "Notifications", (s) => `${group("This phone", canPush ? [swit("Notifications", mine ? "On" : "Off", "pushing", mine), ...(mine ? ['<button class="row do" data-act="pushtest">Send one to try</button>'] : [])] : ['<div class="row"><span class="name">This browser can’t show them</span></div>'],
    "<p>Attic only tells you. It never moves anything by itself.</p>")}
  ${group("Which ones", s.notify.kinds.map(([k, t, sub]) => swit(t, sub, "kind", s.notify.on[k], `data-v="${k}"`)))}
  ${group("Quiet hours", [["from", "From"], ["until", "Until"]].map(([k, t]) => `<label class="row"><span class="name">${t}</span><input class="time" type="time" data-q="${k}" value="${s.notify.quiet[k]}"></label>`), "<p>Anything that comes up then waits until they’re over.</p>")}`);
const notifyLoad = SCREENS.notify.load;
SCREENS.notify.load = async function () {
  try { mine = canPush ? await (await navigator.serviceWorker.getRegistration("/attic/"))?.pushManager.getSubscription() : null; } catch { mine = null; }
  return notifyLoad.call(this);
};
ACT.pushing = async () => {
  try {
    if (mine) {
      await api("push/off", "POST", { endpoint: mine.endpoint });
      await mine.unsubscribe();
    } else {
      if (await Notification.requestPermission() !== "granted") throw new Error("Notifications are blocked for Attic. Allow them in the phone’s settings for this app.");
      const { key: k } = await api("push"), reg = await navigator.serviceWorker.ready;
      const raw = Uint8Array.from(atob(k.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: raw });
      await api("push", "POST", sub.toJSON());
    }
    SCREENS.notify.load();
  } catch (e) { problem(e); }
};
ACT.pushtest = async () => { try { await api("push/test", "POST", {}); snack("Sent"); } catch (e) { problem(e); } };
ACT.kind = async (el) => { const on = el.getAttribute("aria-checked") !== "true"; try { set.notify = { ...set.notify, ...await api("notify", "POST", { on: { [el.dataset.v]: on } }) }; el.setAttribute("aria-checked", on); } catch (e) { problem(e); } };
document.addEventListener("change", (e) => { if (e.target.dataset.q && e.target.value) api("notify", "POST", { quiet: { [e.target.dataset.q]: e.target.value } }).catch(problem); });

// ── Starting ────────────────────────────────────────────────────────────────
applyTheme();
show("home");
async function arrive(what) {
  if (location.hash) history.replaceState(history.state, "", location.pathname);
  if (what === "shared") return sharedIn();
  if (what === "share-again") return snack("Attic is ready for it now. Share it again.");
  if (what === "connected") { pushPage("accounts"); snack("Connected. Reading its files now."); } else if (what === "not-connected") {
    pushPage("accounts");
    try { problem(new Error((await api("google/problem")).said)); } catch {}
  } else if (what && what !== "home") open(what);
}
arrive(location.hash.slice(1));
navigator.serviceWorker?.addEventListener("message", (e) => e.data?.link && arrive(e.data.link));
document.addEventListener("visibilitychange", () => { if (!document.hidden && !busy()) SCREENS[shown()].load(); });
