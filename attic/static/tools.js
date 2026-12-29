/* The Tools tab: choose a tool, choose files, see what comes out, save it somewhere.
   What fits what, every size and every estimate comes from the server. Loaded before app.js,
   so nothing here runs until a screen is opened. */
"use strict";

Object.assign(ICONS, {
  tool: '<path d="M4 20l9.500-9.500M9.500 6.500l4-3 7 7-3 4z"/>', phone: '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>',
  drive: '<path d="M9 4h6l6 11-3 5H6l-3-5zM9 4l6 11h6M15 4L6 20M3 15h12"/>', nas: '<rect x="4" y="4" width="16" height="7" rx="2"/><rect x="4" y="13" width="16" height="7" rx="2"/><path d="M8 7.500h.01M8 16.500h.01"/>',
  turn: '<path d="M19 12a7 7 0 11-2.500-5.400M17 3v4h-4"/>', cut: '<circle cx="6" cy="7" r="2.500"/><circle cx="6" cy="17" r="2.500"/><path d="M8 8.500L20 17M8 15.500L20 7"/>',
  bin: '<path d="M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13"/>', grip: '<path d="M5 9h14M5 15h14"/>', folder: '<path d="M3 6h6l2 2h10v11H3z"/>',
});
const METAL = 'stroke="#e6e8f7" fill="none" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"', WOOD = 'stroke="#c98f4e" fill="none" stroke-width="10" stroke-linecap="round"';
const PEGS = [
  ["convert", "Convert", `<path d="M24 62L56 26" stroke="#e6e8f7" stroke-width="13" stroke-linecap="round"/><circle cx="58" cy="24" r="17" fill="#e6e8f7"/><path d="M56 28L64 2l18 16z" fill="var(--plank)"/><circle cx="23" cy="63" r="12" fill="#e6e8f7"/><circle cx="23" cy="63" r="5" fill="var(--plank)"/>`],
  ["smaller", "Make smaller", `<path d="M58 20H26v46h32" ${METAL}/><path d="M58 38v28" ${METAL}/><path d="M50 40h16" ${METAL}/><path d="M58 24v12" ${WOOD}/><path d="M46 14h24" ${WOOD}/>`],
  ["join", "Join PDFs", `<circle cx="38" cy="40" r="23" fill="#ffd166"/><circle cx="38" cy="40" r="11" fill="var(--plank)" stroke="#e0ab35" stroke-width="3"/><path d="M38 63h36v-11H52z" fill="#ffd166"/><path d="M74 52l-3 3 3 3-3 3 3 2" stroke="#e0ab35" stroke-width="2" fill="none"/>`],
  ["pages", "Split or sort pages", `<path d="M30 12l20 40M54 12L34 52" ${METAL}/><circle cx="28" cy="62" r="10" stroke="#c98f4e" fill="none" stroke-width="7"/><circle cx="56" cy="62" r="10" stroke="#c98f4e" fill="none" stroke-width="7"/>`],
  ["lock", "Lock or unlock", `<path d="M28 40V28a14 14 0 0128 0v12" ${METAL}/><rect x="20" y="38" width="44" height="34" rx="6" fill="#c98f4e"/><circle cx="42" cy="52" r="5" fill="#23285a"/><path d="M42 52v10" stroke="#23285a" stroke-width="4"/>`],
  ["scan", "Search a scan", `<circle cx="36" cy="34" r="19" ${METAL}/><path d="M28 32h16M28 39h11" stroke="#ffd166" stroke-width="4" stroke-linecap="round"/><path d="M51 49l17 19" ${WOOD}/>`],
];
const toolName = (t) => PEGS.find(([k]) => k === t)?.[1] || "Save to the NAS";
const ONE = ["lock"];                       // tools that take one file

// ── The pegboard ────────────────────────────────────────────────────────────
let bench = null, chore = null;
const choreSub = (c) => c.state === "failed" ? c.problem : c.state === "queued" ? "Waiting for its turn" : c.state === "running" ? [c.share === null ? "Working" : `${c.share}%`, c.time].filter(Boolean).join(", ")
  : c.outs.length === 1 ? c.outs[0].sub : c.smaller ? `${c.now}, was ${c.was}` : c.now;
const asleep = (x) => `<p class="pad note bad">${esc(x.asleep)}</p>`;
function benchBody() {
  const b = bench;
  return `<div class="head"><div class="peg">${PEGS.map(([k, t, d]) => `<button data-act="tool" data-v="${k}"><svg viewBox="0 0 84 84" aria-hidden="true">${d}</svg><span>${t}</span></button>`).join("")}</div></div>
    ${b && !b.up ? asleep(b) : ""}${!b ? loading : `${b.going.length ? group("Working", b.going.map((c) => go(c.title, choreSub(c), "chore", `data-id="${c.id}"`))) : ""}
    ${b.done.length ? group("Ready to save", b.done.map((c) => go(c.name, choreSub(c), "chore", `data-id="${c.id}"`)), "<p>Kept for a day, then removed unless you save them.</p>") : b.going.length ? "" : '<p class="pad note">Pick a tool, then a file from the phone, Drive or the NAS. What comes out is a new file: the one you have isn’t touched.</p>'}`}`;
}
SCREENS.tools = {
  draw() { setView(`${header("Tools")}<div id="body" class="body flush">${benchBody()}</div>`); },
  load() { return get("tools", "tools", (b) => { bench = b; setBody("tools", benchBody()); again("tools", 1500, b.going.length > 0); }, "reload"); },
};
ACT.chore = (el) => { chore = { id: +id(el) }; pushPage("chore"); };

// ── Choosing files ──────────────────────────────────────────────────────────
let kit = null, sending = 0;                // what's on the bench, and whether the phone is still sending
const fresh = (tool, more = {}) => { kit = { tool, ids: [], files: [], waiting: [], opt: { level: "medium", much: 50 }, tries: {}, to: [], adding: false, ...more }; };
ACT.tool = (el) => { fresh(el.dataset.v); sources(); };
ACT.addfile = () => { kit.adding = true; sources(); };
function sources() {
  const many = !ONE.includes(kit.tool);
  openSheet(kit.adding ? "Add a file" : toolName(kit.tool), `<div class="group"><div class="rows">
    <label class="row"><span class="i-box">${icon("phone")}</span><span class="name">From this phone</span>${chev()}<input id="pickfile" type="file" ${many ? "multiple" : ""} accept="${accepts()}" class="unseen"></label>
    ${[["drive", "From Drive"], ["nas", "From the NAS"]].map(([k, t]) => `<button class="row" data-act="source" data-v="${k}"><span class="i-box">${icon(k)}</span><span class="name">${t}</span>${chev()}</button>`).join("")}</div>
    <p>${{ convert: "Word, Excel, PowerPoint, text, pictures, PDF or video.", smaller: "Video, pictures or PDF.", join: "PDFs, and pictures too: each becomes a page.", pages: "A PDF, or several to mix pages from.", lock: "One PDF.", scan: "A scanned PDF, or a photo of a page." }[kit.tool]}</p></div>`);
}
const accepts = () => !bench ? "" : bench.takes[kit.tool].flatMap((k) => k === "pictures" ? ["image/*"] : k === "video" ? ["video/*"] : bench.ends[k].split(" ").map((e) => `.${e}`)).join(",");
document.addEventListener("change", async (e) => {
  if (e.target.id !== "pickfile" || !e.target.files.length) return;
  const files = [...e.target.files];
  await toBench();
  bring(files);
});
ACT.source = async (el) => { const v = el.dataset.v; await closeLayer(); shelf = { from: v, at: "", q: "", got: null, picked: new Map() }; pushPage(v === "drive" ? "drivepick" : "naspick"); };
// Back to the bench: the page underneath when adding, or a new one.
async function toBench() {
  if (kit.adding) { while (page !== "bench" || $("#sheet").open) await closeLayer(); kit.adding = false; } else { while (_layers.length) await closeLayer(); pushPage("bench"); }
}

// Sends files from the phone in parts, going on from where it got to.
async function bring(files, keep = false) {
  const mine = kit;
  mine.waiting.push(...files.map((f) => ({ name: f.name, size: f.size })));
  drawBench();
  let awake = null;
  sending++;
  try {
    awake = await navigator.wakeLock?.request("screen").catch(() => null);
    for (const f of files) {
      const row = mine.waiting.find((w) => w.name === f.name && w.size === f.size);
      try {
        const { ids: [pid], piece } = await api("pieces", "POST", { from: "phone", name: f.name, size: f.size, keep });
        mine.waiting.splice(mine.waiting.indexOf(row), 1);
        mine.ids.push(pid);
        if (mine === kit) SCREENS.bench.load();
        for (let at = 0, misses = 0; at < f.size && mine.ids.includes(pid);) {
          try {
            const r = await fetch(`${API}/pieces/${pid}?at=${at}`, { method: "PUT", body: f.slice(at, at + piece) }), got = await r.json().catch(() => ({}));
            if (!r.ok && r.status < 500) throw Object.assign(new Error(got.detail || "That file couldn’t be sent."), { final: true });
            if (!r.ok) throw new Error();
            at = got.got; misses = 0;
          } catch (e) {
            if (e.final || ++misses > 8) throw e.final ? e : new Error(`Couldn’t send ${f.name}. Check the connection and try again.`);
            await new Promise((done) => setTimeout(done, 1000 * misses));
          }
        }
      } catch (e) { if (mine.waiting.includes(row)) mine.waiting.splice(mine.waiting.indexOf(row), 1); problem(e); }
    }
  } finally { sending--; awake?.release?.(); }
  if (mine === kit) SCREENS.bench.load();
}
async function fetchPieces(body) {
  try { const { ids } = await api("pieces", "POST", body); kit.ids.push(...ids); return true; } catch (e) { problem(e); return false; }
}

// ── Looking in Drive and on the NAS ─────────────────────────────────────────
let shelf = null;
const shelfFoot = (text) => { const at = $("#foot"); if (!at) return; at.hidden = !shelf.picked.size; at.innerHTML = `<div class="btns">${button(text || (shelf.picked.size === 1 ? "Use this file" : `Use these ${shelf.picked.size}`), "useshelf")}</div>`; };
const shelfRow = (key_, f) => `<button class="file" role="checkbox" aria-checked="${shelf.picked.has(key_)}" data-act="shelftick" data-id="${esc(key_)}"><i class="tick">${icon("check", 16, 3)}</i><span><b>${esc(f.name)}</b><span class="sub">${esc(f.sub)}</span></span><strong>${f.size}</strong></button>`;
ACT.shelftick = (el) => {
  const k = id(el), one = ONE.includes(kit.tool);
  if (one && !shelf.picked.has(k)) { shelf.picked.clear(); for (const x of document.querySelectorAll(".file")) x.setAttribute("aria-checked", false); }
  shelf.picked.has(k) ? shelf.picked.delete(k) : shelf.picked.set(k, true);
  el.setAttribute("aria-checked", shelf.picked.has(k));
  shelfFoot();
};
ACT.useshelf = async (el) => {
  el.disabled = true;
  const keys = [...shelf.picked.keys()], body = shelf.from === "nas" ? { from: "nas", places: keys } : { from: "drive", files: keys.map((k) => { const [a, ...f] = k.split(":"); return { account: a, id: f.join(":") }; }) };
  if (await fetchPieces(body)) toBench(); else el.disabled = false;
};
function driveBody() {
  const g = shelf.got;
  if (!g) return loading;
  if (!g.accounts.length) return empty("No account yet", "Connect one to use files from Drive.");
  return g.files.length ? `${g.files.map((f) => shelfRow(`${f.account}:${f.id}`, f)).join("")}${g.more ? button("Show more", "moredrive", "more") : ""}` : empty("Nothing here", shelf.q ? `No file matches “${shelf.q}”.` : "There’s nothing in Drive this tool works on.");
}
SCREENS.drivepick = {
  draw() {
    setView(`<header class="top band finding pushed">${iconButton("back", "Back", "close")}<input id="shelffind" class="find" type="search" placeholder="Search Drive" aria-label="Search Drive" value="${esc(shelf.q)}"></header><div id="body" class="body">${driveBody()}</div><div id="foot" class="foot" hidden></div>`);
    shelfFoot();
  },
  async load(more = false) {
    const mine = shelf, q = shelf.q;
    try {
      const got = await api(`drive?${new URLSearchParams({ tool: kit.tool, q, at: more ? shelf.got.files.length : 0 })}`);
      if (mine !== shelf || q !== shelf.q) return;
      shelf.got = more ? { ...got, files: [...shelf.got.files, ...got.files] } : got;
      setBody("drivepick", driveBody());
    } catch (e) { setBody("drivepick", failed(e, "reload")); }
  },
};
ACT.moredrive = () => SCREENS.drivepick.load(true);
let _shelfTyping = null;
document.addEventListener("input", (e) => {
  if (e.target.id !== "shelffind") return;
  clearTimeout(_shelfTyping);
  _shelfTyping = setTimeout(() => { shelf.q = e.target.value; SCREENS.drivepick.load(); }, 250);
});
const folders = (g) => [...(g.up !== null ? [["Up one folder", g.up, "back"]] : []), ...g.folders.map((f) => [f.name, f.at, "folder"])].map(([n, at, i]) => `<button class="file" data-act="nasopen" data-v="${esc(at)}">${icon(i)}<span><b>${esc(n)}</b></span>${i === "folder" ? chev() : ""}</button>`).join("");
const nasBody = () => {
  const g = shelf.got;
  if (!g) return loading;
  return folders(g) + (shelf.save ? "" : g.files.map((f) => shelfRow(f.at, f)).join("")) + (g.files.length || g.folders.length ? "" : `<p class="pad note">${shelf.save ? "No folders in here." : "Nothing in here this tool works on."}</p>`);
};
SCREENS.naspick = {
  draw() {
    pushed(shelf.got?.name || "NAS", nasBody(), "", '<div id="foot" class="foot" hidden></div>');
    if (!shelf.save) return shelfFoot();
    const at = $("#foot"), g = shelf.got;
    at.hidden = !g;
    if (g) at.innerHTML = g.write ? `<div class="btns">${button(`Save in ${g.name}`, "nashere")}</div>` : `<p class="note" style="margin:0">${g.up === null ? "Open the folder to save in." : "Attic can’t save in this folder."}</p>`;
  },
  async load() {
    try { shelf.got = await api(`nas?${new URLSearchParams({ at: shelf.at, tool: kit?.tool || "convert" })}`); if (shown() === "naspick") SCREENS.naspick.draw(); } catch (e) {
      if (!shelf.got && shelf.at) { shelf.at = ""; return SCREENS.naspick.load(); }
      if (shelf.got) { shelf.at = shelf.got.at; problem(e); } else setBody("naspick", failed(e, "reload"));
    }
  },
};
ACT.nasopen = (el) => { shelf.at = el.dataset.v; shelf.picked.clear(); SCREENS.naspick.load(); };

// ── The bench: the files, and what to do with them ──────────────────────────
const pieceSub = (f) => f.state === "failed" ? f.problem : f.state === "coming" ? `${f.from === "phone" ? "Sending" : "Copying"}, ${f.share}%` : f.state === "looking" ? "Having a look" : f.sub;
const viewOf = (f, name) => `${API}/pieces/${f.id}/view/${name}`;
const pieceRow = (f) => `<div class="row"><span class="name">${esc(f.name)}<span class="sub${f.state === "failed" ? " bad" : ""}">${esc(pieceSub(f))}</span>${f.state === "coming" ? `<span class="bar"><i style="width:${f.share}%"></i></span>` : ""}</span>${iconButton("x", `Leave out ${esc(f.name)}`, "leaveout").replace("<button", `<button data-id="${f.id}"`)}</div>`;
const fileRows = () => [...kit.files.map(pieceRow), ...kit.waiting.map((w) => `<div class="row"><span class="name">${esc(w.name)}<span class="sub">Waiting to be sent</span></span></div>`)];
const allReady = () => kit.files.length && !kit.waiting.length && kit.files.length === kit.ids.length && kit.files.every((f) => f.state === "ready");
const radio = (name, v, title, sub, end = "") => `<button class="row rad" role="radio" aria-checked="${kit.opt[name] === v}" data-act="kitset" data-n="${name}" data-v="${v}"><i class="tick dot">${icon("check", 16, 3)}</i><span class="name">${title}${sub ? `<span class="sub">${sub}</span>` : ""}</span>${end ? `<strong>${end}</strong>` : ""}</button>`;
ACT.kitset = (el) => { kit.chose = true; kit.opt[el.dataset.n] = el.dataset.v; drawBench(); };
ACT.leaveout = (el) => {
  const gone = id(el);
  kit.ids = kit.ids.filter((x) => x !== gone);
  kit.files = kit.files.filter((f) => f.id !== gone);
  if (kit.pages) kit.pages = kit.pages.filter((p) => p.f !== gone);
  api("pieces/drop", "POST", { ids: [gone] }).catch(() => {});
  kit.ids.length || kit.waiting.length ? SCREENS.bench.load() : closeLayer();
};
const BENCH = {
  smaller() {
    if (!allReady()) return null;
    if (kit.files.every((f) => f.kind === "pictures" && !f.asleep)) return compare();
    const three = [["little", "A little", "Looks the same"], ["medium", "Medium", "Hard to tell apart on a phone"], ["lot", "A lot", "Softer on a big screen"]], now = kit.files.reduce((n, f) => n + f.bytes, 0);
    const est = Object.fromEntries(three.map(([l]) => [l, estimate(l)]));
    // Until you've chosen, start on one that does something.
    if (!kit.chose && est.medium?.said === "No smaller" && est.lot && est.lot.said !== "No smaller" && !est.lot.wait) kit.opt.level = "lot";
    const e = est[kit.opt.level], scaled = e?.bytes && e.bytes < now ? Math.sqrt(e.bytes / now) : null;
    if (kit.files.every((f) => f.levels && !Object.values(f.levels).some(Boolean))) return { band: true, body: `${group("", fileRows())}<p class="pad note">${kit.files.length === 1 ? "This video is" : "These videos are"} already packed about as small as Attic can make ${kit.files.length === 1 ? "it" : "them"}.</p>` };
    return { band: true, body: `<div class="head"><p>${esc(kit.files.length === 1 ? kit.files[0].name : plural(kit.files.length, "file"))}</p><div class="scale"><div>${kit.total}<small>Now</small><i class="bx" style="width:140px"></i></div>${scaled ? `<div>${e.said}<small>After</small><i class="bx go" style="width:${Math.max(140 * scaled, 10).toFixed()}px"></i></div>` : `<div><small>${e?.wait ? "Trying it" : e?.said || "Size shown when it’s done"}</small></div>`}</div></div>
      <div class="group" role="radiogroup" aria-label="How much"><h2>How much</h2><div class="rows">${three.map(([l, t, s]) => radio("level", l, t, s, est[l]?.said || "")).join("")}</div></div>
      ${group("", fileRows(), `<p>The ${kit.files.length === 1 ? "one you have isn’t" : "ones you have aren’t"} touched. This makes ${kit.files.length === 1 ? "a new, smaller file" : "new, smaller files"}.${kit.files.some((f) => f.kind === "video") ? " Video can take a while. You can close the app meanwhile." : ""}</p>`)}`,
    foot: button(kit.files.length === 1 ? "Make it smaller" : `Make ${kit.files.length} smaller`, "start", "main", e?.said === "No smaller" ? "disabled" : "") };
  },
  convert() {
    const said = { docx: ["Word", "You can edit the text"], pdf: ["PDF", "Looks the same everywhere"], jpg: ["JPG", kit.files[0]?.kind === "pdf" ? "A picture of each page" : "Opens everywhere"], png: ["PNG", kit.files[0]?.kind === "pdf" ? "A sharper picture of each page" : "Keeps every detail, and see-through parts"], webp: ["WebP", "Small, for websites"], heic: ["HEIC", "Small, for phones and Macs"], mp4: ["MP4", "Plays everywhere"] };
    if (!allReady()) return null;
    if (!kit.to.length) return { body: `${group("", fileRows())}<p class="pad note">${kit.files.some((f) => f.locked) ? "Take the password off first, with Lock or unlock." : kit.files.length > 1 ? "There’s nothing all of these can be turned into. Do them separately." : "It’s already an MP4, which plays everywhere."}</p>` };
    if (!kit.to.some(([k]) => k === kit.opt.to)) kit.opt.to = kit.to[0][0];
    const pics = kit.files.length > 1 && kit.files.every((f) => f.kind === "pictures") && kit.opt.to === "pdf";
    return { body: `${group("", fileRows())}<div class="group" role="radiogroup" aria-label="Turn it into"><h2>Turn ${kit.files.length > 1 ? "them" : "it"} into</h2><div class="rows">${kit.to.map(([k]) => radio("to", k, ...said[k])).join("")}</div>
      ${kit.opt.to === "docx" ? "<p>Plain text comes out well. Tables and columns often need tidying up, and scans come out as text only.</p>" : pics ? `<p>Each picture becomes its own PDF. <button class="inline" data-act="asjoin">Make one PDF of them all</button></p>` : ""}</div>`,
    foot: button(kit.files.length > 1 ? `Convert ${kit.files.length} files` : `Convert to ${said[kit.opt.to][0]}`, "start") };
  },
  join() {
    const n = kit.files.reduce((s, f) => s + (f.pages || 1), 0), shut = kit.files.find((f) => f.locked);
    return { sort: ".stack", body: `<p class="pad note" style="margin-top:0">${kit.files.length > 1 ? "Drag a file to change the order. Tap one to pick pages." : "Add another file to join to this one."}</p><div class="stack">${kit.files.map((f) => `<div class="card" data-id="${f.id}"><div class="l"><button class="plain" data-act="topages">${esc(f.name)}</button><span class="grip" aria-hidden="true">${icon("grip")}</span></div>
      <span class="sub${f.state === "failed" || f.locked ? " bad" : ""}">${esc(f.locked ? "Has a password. Take it off first, with Lock or unlock" : f.state !== "ready" ? pieceSub(f) : f.kind === "pictures" ? "Becomes 1 page" : plural(f.pages || 1, "page"))}</span>${f.state === "coming" ? `<span class="bar"><i style="width:${f.share}%"></i></span>` : ""}
      <div class="under">${f.state === "ready" && !f.locked ? `<button class="strip" data-act="topages" aria-label="Pick pages of ${esc(f.name)}">${(f.kind === "pictures" ? ["view.jpg"] : Array.from({ length: Math.min(f.pages || 0, 8) }, (_, i) => `p${i + 1}.jpg`)).map((v) => `<img src="${viewOf(f, v)}" alt="" loading="lazy" draggable="false">`).join("")}</button>` : "<span></span>"}${iconButton("x", `Leave out ${esc(f.name)}`, "leaveout").replace("<button", `<button data-id="${f.id}"`)}</div></div>`).join("")}</div>
      ${kit.waiting.length ? group("", kit.waiting.map((w) => line(w.name, "Waiting"))) : ""}<div class="group"><div class="rows"><button class="row do" data-act="addfile">Add a file</button></div></div>`,
    foot: allReady() && !shut && kit.files.length > 1 ? button(`Join into ${plural(n, "page")}`, "start") : "" };
  },
  pages() {
    const shut = kit.files.find((f) => f.locked);
    if (shut) return { body: `${group("", fileRows())}<p class="pad note">${esc(shut.name)} has a password. Take it off first, with Lock or unlock.</p>` };
    if (!allReady()) return kit.pages?.length ? tiles() : null;
    kit.pages ||= [];
    kit.known ||= new Set();
    for (const f of kit.files) if (!kit.known.has(f.id)) { kit.known.add(f.id); for (let p = 1; p <= (f.pages || 1); p++) kit.pages.push({ f: f.id, p, t: 0, part: 0 }); }
    return tiles();
  },
  lock() {
    if (!allReady()) return null;
    const f = kit.files[0], off = f.locked;
    kit.does = off ? "unlock" : "lock";
    return { body: `${group("", fileRows())}<form id="passform" class="group"><label class="field" style="margin-top:0">${off ? "Its password" : "Password"}<input id="pass" type="password" autocomplete="${off ? "off" : "new-password"}" maxlength="120"></label>
      <label class="row"><input type="checkbox" id="passshow" class="check"><span class="name">Show it</span></label><p>${off ? "Makes a copy that opens without it." : "Anyone opening the new copy needs it. Attic doesn’t keep it, and can’t open the file if you forget."}</p></form>`,
    foot: button(off ? "Take the password off" : "Put the password on", "start"), keep: true };
  },
  scan() {
    if (!allReady()) return null;
    const had = kit.files.filter((f) => f.text).length;
    return { body: `${group("", fileRows(), `<p>Attic reads the words in the picture and puts them behind it, so you can search for them and copy them. It reads English.</p>${had ? `<p>${had === kit.files.length && had === 1 ? "This one already has words" : `${had} already ${had === 1 ? "has" : "have"} words`} you can search for. Only pages without any are read.</p>` : ""}`)}`,
      foot: button(kit.files.length === 1 ? "Make it searchable" : `Make ${kit.files.length} searchable`, "start") };
  },
  keep() { return { body: group("", fileRows()), foot: allReady() ? button("Choose a folder", "keepnas") : "" }; },
};
function benchView() {
  const got = BENCH[kit.tool]();
  return got || { body: `${group("", fileRows())}<div class="pad">${ONE.includes(kit.tool) ? "" : '<button class="more btn" data-act="addfile" style="margin:14px 0;width:100%">Add a file</button>'}</div>` };
}
function drawBench() {
  if (page !== "bench") return;
  const v = benchView(), at = $("#body")?.scrollTop || 0;
  if (v.keep && $("#pass")) return;        // not while a password is being typed
  pushed(kit.tool === "pages" && kit.files.length === 1 ? kit.files[0].name : toolName(kit.tool), v.body, "", v.foot ? `<div id="foot" class="foot">${v.foot.startsWith("<div") ? v.foot : `<div class="btns">${v.foot}</div>`}</div>` : "");
  if (v.band) { $(".top").classList.add("band"); $("#body").classList.add("flush"); }
  if (v.flush) $("#body").classList.add("flush");
  $("#body").scrollTop = at;
  $("#snack").className = v.tiles ? "over" : v.foot ? "" : "low";
  paintStatusBar();
  if (v.sort) sortable($(v.sort), ".card", ".grip", (order) => { kit.ids = order; kit.files.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id)); drawBench(); });
  if (v.tiles) for (const el of document.querySelectorAll(".pgs")) sortable(el, ".pg", null, movedPages);
  if (kit.tool === "smaller" && allReady()) kit.files.every((f) => f.kind === "pictures" && !f.asleep) ? tryPicture() : tryPdfs();
}
let _peek = 0;
SCREENS.bench = {
  draw() { drawBench(); },
  async load() {
    const mine = kit, n = ++_peek;
    if (!mine) return closeLayer();
    if (!mine.ids.length) return drawBench();
    try {
      const got = await api(`pieces?ids=${mine.ids.join(",")}`);
      if (mine !== kit || n !== _peek) return;
      const was = JSON.stringify([mine.files, mine.to]);
      mine.files = got.files; mine.to = got.to; mine.total = got.size;
      if (was !== JSON.stringify([mine.files, mine.to]) && !_dragging) drawBench();
      if (mine.files.some((f) => ["coming", "looking"].includes(f.state)) || mine.waiting.length) setTimeout(() => page === "bench" && mine === kit && n === _peek && SCREENS.bench.load(), 600);
    } catch (e) { if (mine === kit && page === "bench" && !sending) { problem(e); setTimeout(() => page === "bench" && mine === kit && n === _peek && SCREENS.bench.load(), 4000); } }
  },
};
ACT.asjoin = () => { kit.tool = "join"; drawBench(); };
ACT.topages = () => { if (!allReady()) return; kit.tool = "pages"; $("#body").scrollTop = 0; drawBench(); };
ACT.start = async (el) => {
  const k = kit, opt = k.tool === "smaller" ? (k.files.every((f) => f.kind === "pictures" && !f.asleep) ? { much: k.opt.much } : { level: k.opt.level }) : k.tool === "convert" ? { to: k.opt.to } : k.tool === "lock" ? { password: $("#pass").value }
    : k.tool === "pages" ? { new: partsOf(k).map((ps) => ps.map((p) => [k.ids.indexOf(p.f), p.p, p.t])) } : {};
  el.disabled = true;
  try {
    chore = await api("chores", "POST", { what: k.tool === "lock" ? k.does : k.tool, files: k.ids, opt });
    while (_layers.length) await closeLayer();
    if (tab !== "tools") show("tools");
    pushPage("chore");
  } catch (e) { el.disabled = false; problem(e); }
};
document.addEventListener("change", (e) => { if (e.target.id === "passshow") $("#pass").type = e.target.checked ? "text" : "password"; });
document.addEventListener("submit", (e) => { e.preventDefault(); $("#foot [data-act=start]")?.click(); });

// ── Smaller: three sizes, or a picture to look at ───────────────────────────
const saySize = (n) => { let i = -1; do { n /= 1024; i++; } while (n >= 1023.5 && i < 2); return `${n >= 100 || i === 0 ? Math.max(n, 1).toFixed() : n.toFixed(1).replace(".0", "")} ${["KB", "MB", "GB"][i]}`; };
function estimate(level) {
  let n = 0, about = false, wait = false;
  for (const f of kit.files) {
    if (f.kind === "video") { if (!f.levels) return null; n += f.levels[level] || f.bytes; about = true; } else {
      const t = f.kind === "pdf" && kit.tries[f.id]?.[level];
      if (t?.bytes) n += Math.min(t.bytes, f.bytes);
      else if (f.kind === "pdf" && !t && f.bytes < 60e6) wait = true;
      else return null;
    }
  }
  const all = kit.files.reduce((s, f) => s + f.bytes, 0);
  return wait ? { wait } : n > all * .97 ? { bytes: n, said: "No smaller" } : { bytes: n, said: `${about ? "About " : ""}${saySize(n)}` };
}
async function tryPdfs() {
  const mine = kit;
  if (mine.trying) return;
  mine.trying = true;
  for (const level of ["medium", "lot", "little"]) for (const f of mine.files.filter((x) => x.kind === "pdf" && x.bytes < 60e6)) {
    if (mine !== kit || page !== "bench") { mine.trying = false; return; }
    if (mine.tries[f.id]?.[level]) continue;
    let got;
    try { got = await api(`pieces/${f.id}/try?level=${level}`); } catch { got = {}; }
    (mine.tries[f.id] ||= {})[level] = got;
    if (mine === kit) drawBench();
  }
}
function compare() {
  const f = kit.files[0], n = kit.files.length, t = kit.tried;
  return { flush: true, body: `<div class="cmp" style="--x:${kit.x || 50}%"><img src="${viewOf(f, "view.jpg")}" alt="Before"><img id="after" class="aft" ${t ? `src="${viewOf(f, t.view)}"` : "hidden"} alt="After"><i></i><b style="left:12px">Before</b><b style="right:12px">After</b><input type="range" min="0" max="100" value="${kit.x || 50}" aria-label="Compare before and after" data-cmp></div>
    <div class="pad two"><span>Now<strong>${f.size}</strong></span><span>After<strong id="aftersize">${t ? (t.gain ? t.size : "No smaller") : "Trying it"}</strong></span></div>
    <div class="pad"><input class="rng" id="much" type="range" min="0" max="100" step="10" value="${kit.opt.much}" aria-label="How small"><div class="ends"><span>Best quality</span><span>Smallest file</span></div></div>
    ${n > 1 ? group("", [line("Picture", `${f.name}, 1 of ${n}`), `<div class="row"><span class="name">${n === 2 ? "Both" : `All ${n}`} at this setting</span><span class="val" id="alltotal">${allTotal()}</span></div>`]) : ""}
    ${group("", n > 1 ? [`<details><summary class="row"><span class="name">See the ${n} pictures</span>${chev()}</summary>${fileRows().join("")}</details>`] : fileRows(), `<p>The ${n === 1 ? "one you have isn’t" : "ones you have aren’t"} touched.</p>`)}`,
  foot: button(n === 1 ? "Make it smaller" : `Make ${n} smaller`, "start") };
}
const allTotal = () => kit.tried?.ratio ? `About ${saySize(kit.files.reduce((s, f) => s + f.bytes, 0) * Math.min(kit.tried.ratio, 1))}` : "";
async function tryPicture() {
  const mine = kit, much = mine.opt.much, f = mine.files[0];
  if (mine.trying || mine.tried?.much === much && mine.tried.id === f.id) return;
  mine.trying = true;
  try {
    const got = await api(`pieces/${f.id}/try?much=${much}`);
    mine.tried = { ...got, much, id: f.id };
    if (mine === kit && page === "bench" && $("#after")) {
      $("#after").src = viewOf(f, got.view); $("#after").hidden = false;
      $("#aftersize").textContent = got.gain ? got.size : "No smaller";
      if ($("#alltotal")) $("#alltotal").textContent = allTotal();
    }
  } catch (e) { mine.tried = null; if ($("#aftersize")) $("#aftersize").textContent = "Not known"; problem(e); mine.trying = false; return; }
  mine.trying = false;
  if (mine === kit && mine.opt.much !== much) tryPicture();
}
document.addEventListener("input", (e) => {
  if ("cmp" in e.target.dataset) { kit.x = +e.target.value; e.target.parentElement.style.setProperty("--x", `${kit.x}%`); }
  if (e.target.id === "much") { kit.opt.much = +e.target.value; $("#aftersize").textContent = "Trying it"; tryPicture(); }
});

// ── Pages ───────────────────────────────────────────────────────────────────
const partsOf = (k) => [...new Set(k.pages.map((p) => p.part))].sort((a, b) => a - b).map((n) => k.pages.filter((p) => p.part === n));
function tiles() {
  const parts = partsOf(kit), chosen = kit.pages.filter((p) => p.on).length;
  const tile = (p, i) => { const f = kit.files.find((x) => x.id === p.f), img = f?.kind === "pictures" ? "view.jpg" : p.p <= 200 ? `p${p.p}.jpg` : null;
    return `<button class="pg" aria-pressed="${!!p.on}" aria-label="Page ${i + 1}${kit.files.length > 1 ? `, from ${esc(f?.name)}` : ""}" data-act="pagetick" data-id="${kit.pages.indexOf(p)}"><span class="leaf">${img && f ? `<img src="${viewOf(f, img)}" alt="" loading="lazy" draggable="false" style="transform:rotate(${p.t}deg)${p.t % 180 ? " scale(.74)" : ""}">` : ""}<b class="tick">${icon("check", 16, 3)}</b></span>${i + 1}</button>`; };
  return { tiles: true, body: `<p class="pad note" style="margin-top:0">${plural(kit.pages.length, "page")}. Tap to choose, hold and drag to move.</p>${kit.pages.length ? "" : empty("No pages left", "Add a file, or go back and start again.")}${parts.map((ps, n) => `${parts.length > 1 ? `<h2 class="parth">${n ? `PDF ${n + 1}` : "First PDF"}, ${plural(ps.length, "page")}</h2>` : ""}<div class="pgs" data-n="${ps[0].part}">${ps.map(tile).join("")}</div>`).join("")}`,
    foot: `<div><div class="acts">${[["turn", "Turn"], ["cut", "Split off"], ["bin", "Remove"]].map(([i, t]) => `<button data-act="page${i}" ${chosen ? "" : "disabled"}>${icon(i, 22)}${t}</button>`).join("")}<button data-act="addfile">${icon("plus", 22)}Add file</button></div>
      <div class="btns" style="margin-top:8px">${button(parts.length > 1 ? `Make ${parts.length} PDFs` : "Save as new PDF", "start", "main", kit.pages.length && allReady() ? "" : "disabled")}</div></div>` };
}
ACT.pagetick = (el) => { const p = kit.pages[+id(el)]; p.on = !p.on; el.setAttribute("aria-pressed", p.on); for (const b of document.querySelectorAll(".acts [data-act^=page]")) b.disabled = !kit.pages.some((x) => x.on); };
ACT.pageturn = () => { for (const p of kit.pages) if (p.on) p.t = (p.t + 90) % 360; drawBench(); };
ACT.pagecut = () => {
  const on = kit.pages.filter((p) => p.on);
  if (on.length === kit.pages.length) return snack("Leave at least one page behind", { kind: "warn" });
  const n = Math.max(...kit.pages.map((p) => p.part)) + 1;
  for (const p of on) { p.part = n; p.on = false; }
  drawBench();
  snack(`${plural(on.length, "page")} will be a PDF of ${on.length === 1 ? "its" : "their"} own`);
};
ACT.pagebin = () => {
  const mine = kit, was = [...kit.pages], n = kit.pages.filter((p) => p.on).length;
  kit.pages = kit.pages.filter((p) => !p.on);
  drawBench();
  snack(`${plural(n, "page")} left out`, { action: "Undo", onAction: () => { mine.pages = was; if (mine === kit) drawBench(); } });
};
function movedPages(order, el) {
  const part = +el.dataset.n, was = [...kit.pages];
  const mine = order.map((i) => was[+i]);
  kit.pages = [...was.filter((p) => p.part < part), ...mine, ...was.filter((p) => p.part > part)];
  drawBench();
}
// Hold and drag, or drag by a handle. The rest of the page scrolls as usual.
let _dragging = false;
function sortable(box, item, handle, done) {
  let el = null, hold = null, x = 0, y = 0, roll = null;
  const begin = () => { _dragging = true; el.classList.add("held"); navigator.vibrate?.(15); };
  const end = (keep) => {
    clearTimeout(hold); cancelAnimationFrame(roll);
    if (_dragging && el) {
      el.classList.remove("held");
      const order = [...box.querySelectorAll(item)].map((i) => i.dataset.id);
      box.addEventListener("click", (e) => { e.stopPropagation(); e.preventDefault(); }, { capture: true, once: true });
      setTimeout(() => { _dragging = false; if (keep) done(order, box); }, 0);
    }
    el = null;
  };
  const place = () => {
    const over = document.elementFromPoint(x, y)?.closest(item);
    if (over && over !== el && over.parentElement === box) { const all = [...box.children]; all.indexOf(over) > all.indexOf(el) ? over.after(el) : over.before(el); }
  };
  const scroll = () => {
    const b = $("#body"), r = b.getBoundingClientRect(), by = y < r.top + 60 ? -8 : y > r.bottom - 60 ? 8 : 0;
    if (by) { b.scrollTop += by; place(); }
    roll = requestAnimationFrame(scroll);
  };
  box.addEventListener("pointerdown", (e) => {
    const at = e.target.closest(item);
    if (!at || e.button || handle && !e.target.closest(handle)) return;
    el = at; x = e.clientX; y = e.clientY;
    if (handle) { begin(); scroll(); } else hold = setTimeout(() => { begin(); scroll(); }, 280);
  });
  box.addEventListener("pointermove", (e) => {
    if (!el) return;
    if (!_dragging) { if (Math.hypot(e.clientX - x, e.clientY - y) > 9) end(false); return; }
    x = e.clientX; y = e.clientY;
    place();
  });
  box.addEventListener("touchmove", (e) => { if (_dragging) e.preventDefault(); }, { passive: false });
  box.addEventListener("pointerup", () => end(true));
  box.addEventListener("pointercancel", () => end(true));
  box.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") end(true); });
  box.addEventListener("contextmenu", (e) => e.preventDefault());
}

// ── Working on it, and done ─────────────────────────────────────────────────
const twoBoxes = (c, h, ratio = c.ratio, words = true) => `<div class="scale" style="height:${h}px"><div>${words ? `<small>Was ${c.was}</small>` : ""}<i class="bx" style="width:120px"></i></div><div>${words ? "<small>Now</small>" : ""}<i class="bx go" style="width:${Math.max(120 * Math.sqrt(ratio), 8).toFixed()}px"></i></div></div>`;
const outIds = () => chore.outs.map((o) => o.id);
const saveRows = (outs) => {
  const seen = new Map();
  for (const o of outs) for (const s of o.saves) { const t = seen.get(s.to) || { going: 0, done: 0, failed: null, share: 0, name: "" }; t[s.state === "failed" ? "bad" : s.state] = (t[s.state] || 0) + 1; if (s.state === "failed") t.failed = s.problem; t.share += s.share || 0; t.name = s.name; seen.set(s.to, t); }
  return [...seen].map(([to, t]) => `<div class="row"><span class="name">${t.failed ? `Not saved to ${esc(to)}` : t.going ? `Saving to ${esc(to)}` : `Saved to ${esc(to)}`}<span class="sub${t.failed ? " bad" : ""}">${esc(t.failed || (t.going ? (t.share ? `${Math.round(t.share / t.going * 100)}%` : "Copying") : outs.length === 1 ? t.name : plural(t.done, "file")))}</span></span>${t.failed ? icon("warn", 20) : t.going ? "" : icon("check", 22, 2.4)}</div>`);
};
const saveGroup = (outs, all = "") => { const ids = outs.map((o) => o.id).join(","), one = outs.length === 1; return group(`Save ${one ? "it" : "them all"}`, [
  one ? `<a class="row" href="${API}/pieces/${outs[0].id}/file?save=true" download="${esc(outs[0].name)}"><span class="name">To this phone</span>${chev()}</a>` : go("To this phone", "", "savephone", `data-id="${ids}"`), go("To Drive", "", "savedrive", `data-id="${ids}"`), go("To the NAS", "", "savenas", `data-id="${ids}"`), ...saveRows(outs)], all); };
const openRow = (o) => o.opens ? `<a class="row" href="${API}/pieces/${o.id}/file" target="_blank" rel="noopener"><span class="name">${o.kind === "video" ? "Play it first" : "Open it"}</span>${chev()}</a>` : "";
SCREENS.chore = {
  draw() {
    const c = chore;
    if (!c?.title) return pushed("", loading);
    const live = c.state === "running" || c.state === "queued", outs = c.outs;
    const list = (c.line || []).map((x) => `<div class="row"><button class="name plain" data-act="chore" data-id="${x.id}">${esc(x.title)}<span class="sub">${esc(choreSub(x))}</span></button>${x.state === "queued" ? iconButton("x", "Take it off the list", "stopchore").replace("<button", `<button data-id="${x.id}"`) : ""}</div>`);
    pushed(live ? "Working" : c.state === "done" ? c.name : "Tools", live ? `<div class="head"><p>${esc(c.title)}</p><strong class="big">${c.state === "queued" ? "Waiting" : c.share === null ? "Working" : `${c.share}%`}</strong><p>${esc(c.state === "queued" ? "It starts when the one before it is done" : c.time)}</p>${c.what === "smaller" ? twoBoxes(c, 140, (c.share || 0) / 100 * .5, false) : ""}</div>
        ${c.up === false ? asleep(c) : ""}${list.length ? group("Also in line", list) : ""}<p class="pad note">One at a time, so the NAS stays quick for everything else. You can close the app.</p><div class="pad"><div class="btns">${button(c.state === "queued" ? "Take it off the list" : "Stop", "stopchore", "", `data-id="${c.id}"`)}</div></div>`
      : c.state !== "done" ? `<div class="head"><p>${esc(c.title)}</p><strong class="big">${c.state === "failed" ? "It didn’t work" : "Stopped"}</strong></div><p class="pad note">${esc(c.problem || "Nothing was made, and the file you have isn’t touched.")}</p><div class="pad"><div class="btns">${button("Back to Tools", "clearchore", kit?.ids.length && c.state === "failed" ? "" : "main")}${kit?.ids.length && c.state === "failed" ? button("Try again", "retry") : ""}</div></div>`
      : `<div class="head">${c.smaller ? `<p>${c.saved} smaller</p><strong class="big">${c.now}</strong>${twoBoxes(c, 178)}` : `<p>${esc(c.title)}</p><strong class="big">Done</strong><p>${outs.length === 1 ? esc(outs[0].sub) : `${plural(outs.length, "file")}, ${c.now}`}</p>`}</div>
        ${c.left.length ? `<p class="pad note">${c.left.length === 1 ? `${esc(c.left[0])} was already as small as Attic can make it.` : `${c.left.length} were already as small as Attic can make them.`}</p>` : ""}
        ${outs.length ? saveGroup(outs) : ""}${outs.length > 1 ? group("One by one", outs.map((o) => go(o.name, o.sub, "oneout", `data-id="${o.id}"`))) : ""}
        ${group("", [outs.length === 1 ? openRow(outs[0]) : "", c.swap.length ? go(c.swap.length === 1 ? "Use it in place of the original" : "Use them in place of the originals", "In Drive, under the same link", "swap") : "", c.swapping ? go("Swapped in Drive", "The original is on the NAS", "open", `data-id="job-${c.swapping}"`) : "", '<button class="row do" data-act="clearchore">Delete from here</button>'].filter(Boolean), `<p>Kept here until ${c.until}.</p>`)}`);
    $("#body").classList.add("flush");
    $(".top").classList.add("band");
    paintStatusBar();
  },
  load() {
    return get(`chores/${chore.id}`, "chore", (c) => {
      const at = $("#body")?.scrollTop;
      chore = c;
      if (shown() !== "chore") return;
      SCREENS.chore.draw();
      $("#body").scrollTop = at || 0;
      again("chore", 1000, ["running", "queued"].includes(c.state) || c.outs.some((o) => o.saves.some((s) => s.state === "going")));
    }, "reload");
  },
};
ACT.stopchore = async (el) => { try { await api(`chores/${id(el)}/stop`, "POST", {}); setTimeout(() => shown() === "chore" && SCREENS.chore.load(), 500); } catch (e) { problem(e); } };
ACT.clearchore = async () => { try { await api(`chores/${chore.id}`, "DELETE"); } catch (e) { if (chore.outs?.length) return problem(e); } if (tab !== "tools") { while (_layers.length) await closeLayer(); show("tools"); } else await closeLayer(); };
ACT.retry = () => { kit.adding = false; api(`chores/${chore.id}`, "DELETE").catch(() => {}); toBench(); };
ACT.oneout = (el) => { const o = chore.outs.find((x) => x.id === id(el)); openSheet(o.name, `<p class="note">${esc(o.sub)}</p>${o.opens ? `<div class="group"><div class="rows">${openRow(o)}</div></div>` : ""}${saveGroup([o])}`); };
ACT.swap = async () => { try { askSheet(await api("ask/swap", "POST", { made: chore.swap })); } catch (e) { problem(e); } };
ACT.savephone = async (el) => {
  for (const x of id(el).split(",")) { const a = Object.assign(document.createElement("a"), { href: `${API}/pieces/${x}/file?save=true`, download: "" }); document.body.append(a); a.click(); a.remove(); await new Promise((r) => setTimeout(r, 700)); }
};
async function keepIn(ids, to, where) {
  try { for (const x of ids) await api(`pieces/${x}/save`, "POST", { to, where }); return true; } catch (e) { problem(e); return false; }
}
ACT.savedrive = async (el) => {
  const ids = id(el);
  try {
    const { accounts } = await api("places");
    if ($("#sheet").open) await closeLayer();
    if (!accounts.length) return snack("Connect a Google account first, in Settings", { kind: "warn" });
    openSheet("Save to Drive", `<p class="note">It goes at the top of My Drive.</p>${group("", accounts.map(([a, n]) => `<button class="row do" data-act="todrive" data-v="${esc(a)}" data-id="${ids}">${esc(n)}</button>`))}`);
  } catch (e) { problem(e); }
};
ACT.todrive = async (el) => { const ids = id(el).split(","), a = el.dataset.v; await closeLayer(); if (await keepIn(ids, "drive", a)) SCREENS.chore.load(); };
async function chooseFolder(ids, then) {
  try { shelf = { from: "nas", save: ids, then, at: (await api("places")).last, got: null, picked: new Map() }; } catch (e) { return problem(e); }
  if ($("#sheet").open) await closeLayer();
  pushPage("naspick");
}
ACT.savenas = (el) => chooseFolder(id(el).split(","), async () => { await closeLayer(); });
ACT.keepnas = () => { const n = kit.ids.length; chooseFolder([...kit.ids], async () => { while (_layers.length) await closeLayer(); snack(`Saving ${plural(n, "file")} to the NAS`); }); };
ACT.nashere = async (el) => { el.disabled = true; if (await keepIn(shelf.save, "nas", shelf.got.at)) await shelf.then(); else el.disabled = false; };

// ── From Files: smaller instead of moved ────────────────────────────────────
const canShrink = (f) => /\.(jpe?g|png|webp|hei[cf]|bmp|tiff?|mp4|mov|mkv|avi|webm|m4v|wmv|flv|mpe?g|3gp|m2?ts|pdf)$/i.test(f.name);
ACT.shrink = async (el) => {
  el.disabled = true;
  fresh("smaller");
  if (await fetchPieces({ from: "drive", files: [...picked.values()].map((f) => ({ account: f.account, id: f.id })) })) { picked.clear(); toBench(); } else el.disabled = false;
};

// ── Shared from another app ─────────────────────────────────────────────────
// sw.js keeps what Android hands over until this page has sent it on.
const INBOX = "shared-with-attic";
let shared = null;
async function readInbox() {
  const cache = await caches.open(INBOX), out = [];
  for (const k of await cache.keys()) { const r = await cache.match(k); out.push(new File([await r.blob()], decodeURIComponent(r.headers.get("X-Name") || "file"))); }
  await caches.delete(INBOX);
  return out;
}
async function sharedIn() {
  try { bench ||= await api("tools"); shared = await readInbox(); } catch (e) { return problem(e); }
  if (!shared.length) return snack("Nothing came through. Try sharing it again.", { kind: "warn" });
  while (_layers.length) await closeLayer();
  if (tab !== "tools") show("tools");
  pushPage("shared");
}
const endOf = (n) => n.split(".").pop().toLowerCase(), kindOf = (n) => Object.keys(bench.ends).find((k) => bench.ends[k].split(" ").includes(endOf(n))) || "other";
SCREENS.shared = {
  draw() {
    const n = shared.length, kinds = [...new Set(shared.map((f) => kindOf(f.name)))], all = (...ks) => kinds.every((k) => ks.includes(k)), one = n === 1, rows = [];
    if (all("pictures", "video", "pdf")) rows.push(["smaller", "Make smaller", ""]);
    if (all("pictures")) {
      if (shared.every((f) => /hei[cf]$/.test(endOf(f.name)))) rows.push(["convert:jpg", "Change to JPG", `${one ? "It’s" : "They’re"} HEIC, which some computers can’t open`]);
      rows.push([one ? "convert:pdf" : "join", one ? "Turn into a PDF" : "Turn into one PDF", ""], ["convert", "Change to another kind", ""], ["scan", "Make the words in it searchable", "For a photo of a page"]);
    } else if (all("office")) rows.push(["convert:pdf", "Turn into PDF", ""]);
    else if (all("pdf")) rows.push(...(one ? [["pages", "Split or sort pages", ""], ["convert:docx", "Turn into Word", ""], ["lock", "Lock or unlock", ""]] : [["join", "Join into one", ""]]), ["scan", "Make it searchable", "For a scan"]);
    else if (all("pdf", "pictures")) rows.push(["join", "Join into one PDF", ""]);
    else if (all("video")) rows.push(["convert", "Turn into MP4", ""]);
    rows.push(["keep", `Save to the NAS as ${one ? "it is" : "they are"}`, ""]);
    const what = one ? shared[0].name : all("pictures") ? plural(n, "picture") : plural(n, "file");
    pushed(what, `<p class="pad note" style="margin-top:0">Shared from your phone, ${saySize(shared.reduce((s, f) => s + f.size, 0))}</p>${group(`Do what with ${one ? "it" : "them"}?`, rows.map(([v, t, s]) => go(t, s, "sharedo", `data-v="${v}"`)))}`);
  },
  load() {},
};
ACT.sharedo = async (el) => {
  const [t, to] = el.dataset.v.split(":"), files = shared;
  fresh(t);
  if (to) kit.opt.to = to;
  await toBench();
  bring(files, t === "keep");
};
