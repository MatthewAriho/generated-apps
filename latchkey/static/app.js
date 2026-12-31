/* Latchkey's screens. What's locked and how is in vault.js. The unlocked list is
   only ever in this page's memory: `data` and `key`, and both go when it locks. */
"use strict";

Object.assign(ICONS, {
  key: '<circle cx="7.500" cy="12" r="4"/><path d="M11.500 12H21M17 12v4M20.500 12v3"/>',
  clock: '<circle cx="12" cy="12" r="8.500"/><path d="M12 7v5l3.500 2"/>',
  spark: '<path d="M12 3l2 6.500 6.500 2.500-6.500 2.500-2 6.500-2-6.500L3.500 12 10 9.500z"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M15 9V6a2 2 0 00-2-2H6a2 2 0 00-2 2v7a2 2 0 002 2h3"/>',
  pen: '<path d="M4 20l1-4L16 5l3 3L8 19z"/>',
});
const TABS = [["keys", "Keys", "key"], ["codes", "Codes", "clock"], ["make", "Make one", "spark"]];
const chev = () => icon("chev", 18);
const pushed = (title, body, buttons = "") => setView(`${header(title, buttons, { pushed: true })}<div id="body" class="body">${body}</div>`);
const lockButton = () => iconButton("lock", "Lock now", "lock");
const field = (id, label, value = "", more = "", after = "") =>
  `<div class="field"><label for="${id}">${esc(label)}</label><input id="${id}" value="${esc(value)}" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" ${more}>${after}</div>`;
const area = (id, label, value = "", hint = "", after = "") =>
  `<div class="field"><label for="${id}">${esc(label)}</label><textarea id="${id}" rows="4" placeholder="${esc(hint)}" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false">${esc(value)}</textarea>${after}</div>`;
const val = (id) => $(`#${id}`).value;
const working = (el, on, text) => { if (!el) return; el.disabled = on; if (on) { el.dataset.was = el.textContent; el.textContent = text; } else el.textContent = el.dataset.was; };

// ── The vault ───────────────────────────────────────────────────────────────
let key = null, data = null;      // only while unlocked
let cur = null;                   // { version, vault }: the locked copy this came from
let away = false;                 // true when the NAS can't be reached and this phone's copy is in use
let gate = { draw() {} };         // the screen before it's unlocked
// Whether a reload would lose something. An empty passphrase box wouldn't.
const busy = () => !!key || $("#sheet").open || [...document.querySelectorAll("form")].some((f) => f.dataset.form !== "open" || $("#pass").value);

const COPY = "latchkey-vault";
const mine = () => { try { const c = JSON.parse(localStorage.getItem(COPY)); return c?.vault ? c : null; } catch { return null; } };
function keep(version, vault) {
  cur = { version, vault };
  try { localStorage.setItem(COPY, JSON.stringify(cur)); } catch {}   // full: it still works, just not without the NAS
}
class Trouble extends Error { constructor(text, status) { super(text); this.status = status; } }
// Not family.js's api(): that keeps going after the page closes, which browsers only allow for small things.
async function ask(body) {
  let r;
  try {
    r = await fetch(`${API}/vault`, { method: body ? "PUT" : "GET", signal: AbortSignal.timeout(body ? 15000 : 6000),
      ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
  } catch { throw new Trouble("Couldn’t reach your NAS. Check that Tailscale is on.", 0); }
  const got = await r.json().catch(() => null);
  if (!r.ok || !got) throw new Trouble(typeof got?.detail === "string" ? got.detail : "Your NAS didn’t let this phone in. Check that Tailscale is on.", r.status);
  return got;
}

// Makes a change, and keeps it on the NAS before saying it's done. If another phone
// saved something in the meantime, the same change is made to what it saved.
let _queue = Promise.resolve();
function commit(change) {
  const next = _queue.then(async () => {
    if (!key) throw new Error("Latchkey locked before that was saved.");
    const k = key;
    let from = cur, now = data;
    for (let n = 0; n < 4; n++) {
      const to = structuredClone(now);
      change(to);
      const vault = await Vault.write(from.vault, k, to);
      try {
        const { version } = await ask({ was: from.version, vault });
        keep(version, vault);
        away = false;
        if (key === k) data = to;
        return;
      } catch (e) {
        if (e.status !== 409) throw e.status ? e : new Error("Couldn’t reach your NAS, so nothing was saved. Check that Tailscale is on.");
      }
      const got = await ask();
      if (!got.vault) throw new Error("The NAS has nothing on it any more. Lock Latchkey and open it again to put this phone’s copy back.");
      try { now = await Vault.read(got.vault, k); } catch { lock("Your passphrase was changed on another phone. Use the new one."); throw new Error("That wasn’t saved."); }
      from = { version: got.version, vault: got.vault };
    }
    throw new Error("Another phone keeps saving at the same time. Try again.");
  });
  _queue = next.catch(() => {});
  return next;
}
// What another phone saved, when this one is looked at again.
async function refresh() {
  const k = key;
  if (!k) return;
  try {
    const got = await ask();
    away = false;
    if (key !== k || !got.vault || got.version <= cur.version) return;
    let to; try { to = await Vault.read(got.vault, k); } catch { return lock("Your passphrase was changed on another phone. Use the new one."); }
    if (key !== k) return;
    keep(got.version, got.vault);
    data = to;
    if (shown() !== "edit") SCREENS[shown()].draw();
  } catch { away = true; }
}

// ── Locking ─────────────────────────────────────────────────────────────────
const WAIT = [["1", "1 min"], ["5", "5 min"], ["15", "15 min"]];
const waits = () => { const w = localStorage.getItem("latchkey-lock"); return WAIT.some(([v]) => v === w) ? w : "5"; };
let _last = Date.now();
for (const e of ["pointerdown", "keydown", "input"]) addEventListener(e, () => { _last = Date.now(); }, { capture: true, passive: true });
const tooLong = () => key && Date.now() - _last > waits() * 60000;

function lock(why = "") {
  const was = !!key;
  key = data = draft = entry = null;
  made = ""; seen = false; finding = "";
  // Close whatever is open, without drawing what was under it.
  const n = _layers.length;
  _layers.length = 0;
  page = null;
  endSnack();
  if ($("#sheet").open) $("#sheet").close();
  $("#sheet").innerHTML = "";
  if (n) history.go(-n);
  if (was) start(why);
}
ACT.lock = () => lock();
function unlocked(got) {
  ({ key, data } = got);
  _last = Date.now();
  show("keys");
}
document.addEventListener("visibilitychange", () => {
  // Hidden from the list of open apps, as far as a web page can.
  document.body.classList.toggle("away", document.hidden);
  if (document.hidden) return;
  if (tooLong()) return lock();
  key ? refresh() : gate.back?.();
});

// ── Before it's unlocked ────────────────────────────────────────────────────
function front(html, buttons = "") {
  tab = "gate"; page = null;
  $("#view").innerHTML = `<header class="top band"><h1>Latchkey</h1>${buttons}</header><div id="body" class="body gate">${html}</div>`;
  $("#nav").hidden = true;
  $("#snack").className = "low";
  paintStatusBar();
}
async function start(why = "") {
  gate = {};
  const copy = mine();
  if (copy) { cur = copy; askPass(why); }          // no waiting: it can be typed while the NAS is asked
  else front('<p class="pad note">Loading</p>');
  const g = gate;
  let got;
  try { got = await ask(); away = false; } catch (e) {
    if (gate !== g) return;
    away = true;
    return copy ? away_() : front(empty("That didn’t load", e.message, button("Try again", "again")));
  }
  if (gate !== g || key) return;
  if (copy && got.version < copy.version) return older(got, copy);
  if (!got.vault) return welcome();
  const same = copy && got.version === copy.version;
  keep(got.version, got.vault);
  if (!copy) askPass(why);
  return same;
}
ACT.again = () => start();
const away_ = () => { if ($("#where")) $("#where").textContent = "Your NAS can’t be reached, so this is the copy on this phone. You can look things up, but not change them."; };

function askPass(why = "") {
  front(`<form class="pad" data-form="open"><h2>${icon("lock", 28)}Locked</h2>${why ? `<p>${esc(why)}</p>` : ""}
    ${field("pass", "Passphrase", "", 'type="password"')}<p id="said" class="note bad" role="alert"></p>
    <button class="btn main wide">Unlock</button><button type="button" class="btn wide quiet" data-act="forgot">I forgot my passphrase</button><p id="where" class="note"></p></form>`);
  $("#pass").focus();
}
const FORMS = {};
document.addEventListener("submit", (e) => { e.preventDefault(); FORMS[e.target.dataset.form]?.(e.target); });

FORMS.open = async (form) => {
  const b = $(".main", form), typed = val("pass");
  if (!typed) return $("#pass").focus();
  working(b, true, "Unlocking");
  const tried = cur, got = await Vault.open(tried.vault, "pass", typed);
  if (got) { gate = {}; return unlocked(got), refresh(); }
  working(b, false);
  $("#said").textContent = "That isn’t it. Capital letters matter.";
  $("#pass").select();
};
ACT.forgot = () => {
  front(`<form class="pad" data-form="recover"><h2>Your recovery code</h2><p>It’s the 24 letters and numbers you wrote down when you started. With it, you can choose a new passphrase.</p>
    ${field("code", "Recovery code", "", 'class="code" placeholder="XXXX-XXXX-…"')}<p id="said" class="note bad" role="alert"></p>
    <button class="btn main wide">Go on</button><button type="button" class="btn wide quiet" data-act="again">Back</button></form>`);
  $("#code").focus();
};
FORMS.recover = async (form) => {
  const b = $(".main", form);
  if (Vault.tidyCode(val("code")).length !== 24) return $("#said").textContent = "It should be 24 letters and numbers. Some are missing, or there are too many.";
  working(b, true, "Checking");
  const got = await Vault.open(cur.vault, "recovery", val("code"));
  if (!got) { working(b, false); return $("#said").textContent = "That isn’t the recovery code for this vault. If you’ve changed your passphrase, only the newest one works."; }
  choose({ title: "Choose a new passphrase", lead: "You’ll get a new recovery code too.", data: got.data, was: cur.version });
};

// The NAS has an older vault than this phone, or none: it was put back from a backup, or lost its files.
function older(got, copy) {
  gate = {};
  front(`<div class="pad"><h2>${got.vault ? "This phone has a newer copy" : "Your NAS has lost its copy"}</h2>
    <p>${got.vault ? "What’s on the NAS was saved before what’s on this phone. Which one should Latchkey use?" : "This phone still has everything. It can be put back on the NAS now."}</p>
    ${button(got.vault ? "Use this phone’s" : "Put it back", "putback", "main wide")}${got.vault ? button("Use the one on the NAS", "takenas", "wide quiet") : ""}</div>`);
  ACT.putback = async (el) => {
    working(el, true, "Saving");
    try { keep((await ask({ was: got.version, vault: copy.vault })).version, copy.vault); askPass(); } catch (e) { working(el, false); problem(e); }
  };
  ACT.takenas = () => { keep(got.version, got.vault); askPass(); };
}

function welcome() {
  gate = {};
  front(`<div class="pad"><h2>A place for your keys</h2><p>Passwords, the keys behind your six-digit codes, and the backup codes sites give you.</p>
    <p>Everything is locked on this phone before it’s saved. Your NAS only keeps the locked version, and can’t open it.</p>
    ${button("Start", "begin", "main wide")}${button("I have a backup", "restore", "wide quiet")}</div>`);
}
ACT.begin = () => choose({ title: "Choose a passphrase", lead: "It’s the one thing you’ll have to remember.", data: { items: [] }, was: 0 });

// Choosing a passphrase, then writing down the recovery code. Nothing is saved until both are done.
function choose({ title, lead, data: what, was }) {
  gate = {};
  front(`<form class="pad" data-form="choose"><h2>${esc(title)}</h2><p>${esc(lead)} Nobody can reset it, not even your NAS. Four or five random words are strong and easy to type.</p>
    ${field("new1", "Passphrase", "", 'type="password"')}<button type="button" class="btn small" data-act="suggest">Suggest one</button><p id="idea" class="code big" hidden></p>
    ${field("new2", "The same again", "", 'type="password"')}<p id="said" class="note bad" role="alert"></p>
    <button class="btn main wide">Go on</button><p class="note">If your browser offers to save it, say no. Anyone who can use the browser could then open Latchkey.</p></form>`);
  $("#new1").focus();
  FORMS.choose = () => {
    const wrong = Vault.weak(val("new1")) || (val("new1").trim() !== val("new2").trim() ? "Those two aren’t the same." : "");
    if (wrong) return $("#said").textContent = wrong;
    writeDown(val("new1"), what, was);
  };
}
ACT.suggest = () => { const p = $("#idea"); p.textContent = Vault.words(WORDS, 5); p.hidden = false; };
function writeDown(passphrase, what, was) {
  const code = Vault.newCode(), last = code.slice(-4);
  front(`<form class="pad" data-form="wrote"><h2>Write down your recovery code</h2><p>If you forget your passphrase, this is the only other way in. Put it on paper, somewhere safe at home. It isn’t shown again.</p>
    <p class="code big">${code.split("-").join("-<wbr>")}</p>
    ${field("last", "To check, type its last four characters", "", 'class="code" maxlength="9"')}<p id="said" class="note bad" role="alert"></p>
    <button class="btn main wide">I’ve written it down</button></form>`);
  FORMS.wrote = async (form) => {
    if (Vault.tidyCode(val("last")) !== last) return $("#said").textContent = "Those aren’t the last four.";
    const b = $(".main", form);
    working(b, true, "Locking it");
    try {
      const { vault, key: k } = await Vault.make(passphrase, code, what);
      keep((await ask({ was, vault })).version, vault);
      away = false;
      unlocked({ key: k, data: what });
    } catch (e) {
      working(b, false);
      $("#said").textContent = e.status === 409 ? "Another phone saved something while you were doing this. Close Latchkey and open it again." : e.message;
    }
  };
}

// ── Keys ────────────────────────────────────────────────────────────────────
// A tooth for each backup code: solid if it's left, an outline once it's used.
function keyArt(codes) {
  const step = 13, w = 52 + codes.length * step;
  const teeth = codes.map((c, n) => `<path d="M${48 + n * step} 20h8v${[13, 17, 10][n % 3]}h-8z" ${c.used ? 'class="gone"' : ""}/>`).join("");
  return `<svg class="art" viewBox="0 0 ${w} 40" style="max-width:${w * 1.6}px" aria-hidden="true"><path fill-rule="evenodd" d="M18 2a16 16 0 100 32 16 16 0 000-32zm-4 10a6 6 0 110 12 6 6 0 010-12z"/><path d="M32 14h${w - 33}v6H32z"/>${teeth}</svg>`;
}
const left = (i) => i.codes.filter((c) => !c.used).length;
const teeth = (i) => `${left(i)} of ${plural(i.codes.length, "backup code")} left`;
const sorted = () => [...data.items].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
const holds = (i) => { const s = facts(i.pass && "password", i.otp && "authenticator key", !i.codes.length && !i.pass && !i.otp && "note"); return s && s[0].toUpperCase() + s.slice(1); };
let finding = "", entry = null, seen = false;

const found = () => { const q = finding.trim().toLowerCase(); return sorted().filter((i) => !q || `${i.name}\n${i.user}\n${i.note}`.toLowerCase().includes(q)); };
const list = () => { const all = found(); return all.length ? `<div class="group"><div class="rows">${all.map((i) =>
  `<button class="row" data-act="entry" data-id="${i.id}"><span class="name">${esc(i.name)}<span class="sub">${esc(i.user || holds(i))}</span>${i.codes.length ? `${keyArt(i.codes)}<span class="sub">${teeth(i)}</span>` : ""}</span>${chev()}</button>`).join("")}</div></div>` : `<p class="pad note">Nothing here has “${esc(finding.trim())}” in it.</p>`; };
SCREENS.keys = {
  draw() {
    const any = data.items.length;
    setView(`${header("Latchkey", lockButton())}<div id="body" class="body">${away ? '<p class="late">Your NAS can’t be reached. You can look things up, but not change them.</p>' : ""}${any
      ? `${any > 5 ? `<div class="search"><input id="find" type="search" placeholder="Find" aria-label="Find" autocomplete="off" value="${esc(finding)}"></div>` : ""}<div id="list">${list()}</div><div class="pad">${button("Add something", "add", "main wide")}</div>`
      : empty("Nothing in here yet", "Start with the backup codes for your email. They’re the ones that get you back into everything else.", button("Add something", "add"))}</div>`);
  },
  load() {},
};
addEventListener("input", (e) => { if (e.target.id === "find") { finding = e.target.value; $("#list").innerHTML = list(); } });

ACT.entry = (el) => { entry = el.dataset.id; seen = false; pushPage("entry"); };
const item = () => data?.items.find((i) => i.id === entry);
const copyRow = (name, what, text, hidden, attr = "") =>
  `<button class="row" data-act="copy" data-what="${what}" aria-label="Copy the ${esc(name.toLowerCase())}"><span class="name"><span class="sub">${esc(name)}</span><span class="${hidden === undefined ? "" : "code"}" ${attr}>${hidden ? "••••••••" : esc(text)}</span></span>${icon("copy", 20)}</button>`;
SCREENS.entry = {
  draw() {
    const i = item();
    if (!i) return pushed("Gone", empty("It isn’t here any more", "It was deleted on another phone."));
    const top = [i.user && copyRow("Username", "user", i.user), i.pass && copyRow("Password", "pass", i.pass, !seen),
      i.otp && copyRow("Code now", "otp", "", false, `data-otp="${i.id}"`), i.otp && seen && copyRow("Authenticator key", "otpkey", i.otp.key.match(/.{1,4}/g).join(" "), false)].filter(Boolean);
    const low = i.codes.length && left(i) <= 2;
    pushed(i.name, `${top.length ? group("", top) : ""}
      ${i.codes.length ? `<section class="group"><h2 class="title">${teeth(i)}</h2>${keyArt(i.codes)}${low ? `<p class="lead">${left(i) ? "Make new ones on the site while you still can get in, then replace these." : "Make new ones on the site, then replace these."}</p>` : ""}
        <div class="teeth">${i.codes.map((c, n) => `<button class="tooth${c.used ? " used" : ""}" data-act="tooth" data-n="${n}" aria-label="Backup code ${n + 1}${c.used ? ", used" : ""}"><span class="code">${seen ? esc(c.code) : "••••••"}</span>${c.used ? "<small>Used</small>" : ""}</button>`).join("")}</div></section>` : ""}
      ${i.note ? `<section class="group"><h2 class="title">Note</h2><p class="lead text">${seen ? esc(i.note) : "Hidden. Tap the eye to read it."}</p></section>` : ""}
      ${seen && i.was?.length ? group("Earlier passwords", i.was.map((w, n) => copyRow(`Until ${new Date(w.until).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" })}`, `was${n}`, w.pass, false))) : ""}
      ${group("", ['<button class="row do" data-act="edit">Change</button>', '<button class="row do" data-act="remove">Delete</button>'])}`,
    `<button type="button" class="ib" data-act="see" aria-label="${seen ? "Hide" : "Show"} what’s hidden" aria-pressed="${seen}">${icon("eye")}</button>`);
    tick();
  },
  load() {},
};
ACT.see = () => { seen = !seen; const at = $("#body").scrollTop; SCREENS.entry.draw(); $("#body").scrollTop = at; $('[data-act="see"]').focus({ preventScroll: true }); };
async function copy(text, said, more) {
  try { await navigator.clipboard.writeText(text); } catch { return problem(new Error("This browser wouldn’t copy it. Tap the eye to read it instead.")); }
  snack(said, more);
}
ACT.copy = async (el) => {
  const what = el.dataset.what, i = data.items.find((x) => x.id === (el.dataset.id || entry));
  if (what === "otp") return copy(await Vault.codeNow(i.otp), "Code copied");
  if (what === "otpkey") return copy(i.otp.key, "Authenticator key copied");
  if (what.startsWith("was")) return copy(i.was[what.slice(3)].pass, "Earlier password copied");
  copy(i[what], what === "user" ? "Username copied" : "Password copied");
};
const using = (id, code, used) => async () => {
  try {
    await commit((d) => { const c = d.items.find((x) => x.id === id)?.codes.find((x) => x.code === code); if (c) c.used = used ? new Date().toISOString() : null; });
    if (!key) return;
    if (shown() === "entry") SCREENS.entry.draw();
    snack(used ? "Marked as used" : "Marked as not used", { action: "Undo", onAction: using(id, code, !used) });
  } catch (e) { problem(e, using(id, code, used)); }
};
ACT.tooth = (el) => {
  const c = item().codes[el.dataset.n];
  c.used ? copy(c.code, "Copied, but it’s been used", { action: "Not used", onAction: using(entry, c.code, false), ms: 8000 })
    : copy(c.code, "Copied. Did you use it?", { action: "Mark as used", onAction: using(entry, c.code, true), ms: 60000 });
};
ACT.remove = () => {
  const i = item();
  openSheet(`Delete ${i.name}?`, `<p class="note">You can undo it for a few seconds. After that it’s only in your backups.</p><div class="btns">${button("Keep it", "close", "")}${button("Delete it", "removeyes")}</div>`);
};
ACT.removeyes = async (el) => {
  const gone = structuredClone(item());
  working(el, true, "Deleting");
  try {
    await commit((d) => { d.items = d.items.filter((x) => x.id !== gone.id); });
    if (!key) return;
    await closeLayer(); await closeLayer();
    const undo = async () => { try { await commit((d) => { if (!d.items.some((x) => x.id === gone.id)) d.items.push(gone); }); if (key) SCREENS[shown()].draw(); snack("It’s back"); } catch (e) { problem(e, undo); } };
    snack(`${gone.name} deleted`, { action: "Undo", onAction: undo, ms: 8000 });
  } catch (e) { working(el, false); await closeLayer(); problem(e); }
};

// ── Adding and changing ─────────────────────────────────────────────────────
let draft = null;                 // what's typed, so going back by mistake doesn't lose it
const blank = (more = {}) => ({ id: null, name: "", user: "", pass: "", otp: "", codes: "", note: "", ...more });
const keyText = (o) => !o ? "" : o.digits === 6 && o.period === 30 && o.hash === "SHA-1" ? o.key
  : `otpauth://totp/key?secret=${o.key}&digits=${o.digits}&period=${o.period}&algorithm=${o.hash.replace("-", "")}`;
function edit(d) { draft = { ...d, first: JSON.stringify(d) }; pushPage("edit"); }
ACT.add = () => edit(blank());
ACT.edit = () => { const i = item(); edit({ id: i.id, name: i.name, user: i.user, pass: i.pass, otp: keyText(i.otp), codes: i.codes.map((c) => c.code).join("\n"), note: i.note }); };
const DRAFT = ["name", "user", "pass", "otp", "codes", "note"];
SCREENS.edit = {
  draw() {
    const d = draft;
    pushed(d.id ? "Change" : "Add something", `<form class="pad" data-form="edit">${field("e-name", "Name", d.name, 'placeholder="Google, home Wi-Fi" maxlength="80"')}
      ${field("e-user", "Username or email", d.user, 'inputmode="email"')}
      ${field("e-pass", "Password", d.pass, 'class="code"', '<button type="button" class="btn small" data-act="fill">Make a strong one</button>')}
      ${area("e-codes", "Backup codes", d.codes, "Paste the whole list from the site", '<p id="count" class="note" role="status"></p>')}
      ${area("e-otp", "Authenticator key", d.otp, "The key a site shows beside its QR code", '<p class="note">With it, Latchkey shows the six-digit code. Sites call it “can’t scan the code?” or “setup key”.</p>')}
      ${area("e-note", "Note", d.note)}
      <p id="said" class="note bad" role="alert"></p><button class="btn main wide">Save</button></form>`);
    count();
    if (!d.id && !d.name) $("#e-name").focus();
  },
  load() {},
};
// A code with a comma or a word in it would be missed, so the count is there to check against the site's.
const count = () => { const n = Vault.readCodes(draft.codes).length; $("#count").textContent = draft.codes.trim() ? n ? `${plural(n, "code")} found. Check that it’s all of them.` : "No codes found in that yet." : ""; };
addEventListener("input", (e) => {
  const f = e.target.id?.startsWith("e-") && e.target.id.slice(2);
  if (!f || !draft) return;
  draft[f] = e.target.value;
  if (f === "codes") count();
});
const changed = () => draft && DRAFT.some((f) => draft[f] !== JSON.parse(draft.first)[f]);
ACT.fill = () => { draft.pass = $("#e-pass").value = Vault.letters(20); };
FORMS.edit = async (form) => {
  const d = draft, say = (t, at) => { $("#said").textContent = t; if (at) $(at).focus(); };
  let otp = null, name = d.name.trim(), user = d.user.trim();
  try { if (d.otp.trim()) { const r = Vault.readKey(d.otp); otp = r.otp; name = name || r.name; user = user || r.user; } } catch (e) { return say(e.message, "#e-otp"); }
  const codes = Vault.readCodes(d.codes);
  if (!name) return say("Give it a name, so you can find it.", "#e-name");
  if (d.codes.trim() && !codes.length) return say("There are no codes in what you pasted. If they’re words, put them in the note.", "#e-codes");
  if (!d.pass && !otp && !codes.length && !d.note.trim() && !user) return say("Add a password, a key, some codes or a note.");
  const b = $(".main", form), id = d.id || globalThis.crypto.randomUUID(), now = new Date().toISOString();
  working(b, true, "Saving");
  try {
    await commit((to) => {
      let i = to.items.find((x) => x.id === id);
      if (!i) to.items.push(i = { id, made: now, codes: [], was: [], pass: "" });
      if (i.pass && i.pass !== d.pass) i.was = [{ pass: i.pass, until: now }, ...(i.was || [])].slice(0, 3);
      Object.assign(i, { name, user, pass: d.pass, otp, note: d.note.trim(), changed: now,
        codes: codes.map((code) => i.codes.find((c) => c.code === code) || { code, used: null }) });
    });
    draft = null;
    if (!key) return;
    await closeLayer();
    snack("Saved");
  } catch (e) { working(b, false); say(e.message); }
};
// Back, with something typed and not saved.
addEventListener("popstate", () => {
  if (shown() === "edit" || !draft) return;
  const d = draft;
  if (changed() && key) snack("That wasn’t saved", { kind: "warn", action: "Go back to it", onAction: () => { draft = d; pushPage("edit"); }, ms: 10000 });
  draft = null;
});

// ── Codes ───────────────────────────────────────────────────────────────────
const spaced = (c) => c.length === 6 ? `${c.slice(0, 3)} ${c.slice(3)}` : c.length === 8 ? `${c.slice(0, 4)} ${c.slice(4)}` : c;
SCREENS.codes = {
  draw() {
    const all = sorted().filter((i) => i.otp);
    setView(`${header("Codes", lockButton())}<div id="body" class="body">${all.length ? `<div class="group"><div class="rows">${all.map((i) =>
      `<button class="row otp" data-act="copy" data-what="otp" data-id="${i.id}"><span class="name">${esc(i.name)}${i.user ? `<span class="sub">${esc(i.user)}</span>` : ""}</span><span class="now"><strong class="code" data-otp="${i.id}"></strong></span></button>`).join("")}</div><p>Tap one to copy it.</p></div>`
      : empty("No codes yet", "When a site shows a QR code for an authenticator app, it also shows a key. Add that here, and the six-digit codes appear.", button("Add something", "add"))}</div>`);
    tick();
  },
  load() {},
};
async function tick() {
  if (!key) return;
  for (const el of document.querySelectorAll("[data-otp]")) {
    const otp = data?.items.find((i) => i.id === el.dataset.otp)?.otp;
    if (!otp) continue;
    const at = Date.now(), text = spaced(await Vault.codeNow(otp, at)), rest = otp.period - Math.floor(at / 1000) % otp.period;
    el.innerHTML = `${text}<small>${rest} s left</small>`;
  }
}
setInterval(() => { if (tooLong()) lock(); else if (!document.hidden) tick(); }, 1000);

// ── Making one ──────────────────────────────────────────────────────────────
let kind = "letters", made = "";
const KINDS = [["letters", "Letters and symbols"], ["words", "Words"]];
const fresh = () => { made = kind === "words" ? Vault.words(WORDS, 5).replace(/ /g, "-") : Vault.letters(20); };
SCREENS.make = {
  draw() {
    if (!made) fresh();
    setView(`${header("Make one", lockButton())}<div id="body" class="body"><div class="pad"><p class="note">A strong password you haven’t used anywhere else.</p>${seg("Kind", "kind", KINDS, kind)}
      <p class="code big" aria-live="polite">${esc(made)}</p><div class="btns">${button("Another", "another", "")}${button("Copy", "copymade", "")}</div>${button("Save it with a name", "savemade", "main wide")}
      <p class="note">${kind === "words" ? "Words are for passwords you have to type, such as Wi-Fi or a computer." : "Use this for websites, where you can paste it."}</p></div></div>`);
  },
  load() {},
};
ACT.kind = (el) => { kind = el.dataset.v; fresh(); SCREENS.make.draw(); };
ACT.another = () => { fresh(); $(".big").textContent = made; };
ACT.copymade = () => copy(made, "Password copied");
ACT.savemade = () => { edit(blank({ pass: made })); made = ""; };

// ── Settings ────────────────────────────────────────────────────────────────
const doIt = (text, act) => `<button class="row do" data-act="${act}">${esc(text)}</button>`;
SCREENS.settings = {
  draw() {
    const at = localStorage.getItem("latchkey-backup");
    pushed("Settings", `${group("Lock by itself after", [`<div class="row">${seg("Lock by itself after", "wait", WAIT, waits())}</div>`, doIt("Lock now", "lock")], "<p>Counted from the last time you touched it. Closing Latchkey locks it straight away.</p>")}
      ${group("Backup", [`<div class="row"><span class="name">Last one from this phone</span><span class="val">${at ? esc(ago(at)) : "None yet"}</span></div>`, doIt("Save a backup file", "backup"), doIt("Put a backup back", "restore")],
        "<p>The file is locked, and opens in any browser with your passphrase, even without Latchkey or the NAS. Keep one somewhere other than your NAS, such as Google Drive or a USB stick.</p>")}
      ${group("Getting in", [doIt("Change the passphrase", "change")], "<p>You’ll get a new recovery code at the same time. Backups you’ve already saved still open with the old ones.</p>")}
      ${group("App", [themeRow(), ...appRows()])}
      ${group("How it’s kept", [], "<p>This phone locks everything before it’s sent, and your NAS can’t open it. If you lose both the passphrase and the recovery code, nobody can get it back.</p>")}`);
  },
  load() {},
};
ACT.wait = (el) => { localStorage.setItem("latchkey-lock", el.dataset.v); for (const b of el.parentElement.children) b.setAttribute("aria-pressed", b === el); };
ACT.backup = async () => {
  try {
    const code = await (await fetch(document.querySelector('script[src*="vault.js"]').src)).text();
    const day = new Date().toLocaleDateString("en-CA");
    const url = URL.createObjectURL(new Blob([backupPage(cur.vault, code, day)], { type: "text/html" }));
    Object.assign(document.createElement("a"), { href: url, download: `latchkey-${day}.html` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    localStorage.setItem("latchkey-backup", new Date().toISOString());
    SCREENS.settings.draw();
    snack("Saved to your downloads. Move a copy off this phone.", { ms: 8000 });
  } catch { problem(new Error("Couldn’t make the backup file."), ACT.backup); }
};
ACT.change = () => openSheet("Change the passphrase", `<form data-form="change">${field("old", "The one you use now", "", 'type="password"')}<p id="oldsaid" class="note bad" role="alert"></p><button class="btn main wide">Go on</button></form>`);
FORMS.change = async (form) => {
  const b = $(".main", form);
  working(b, true, "Checking");
  let got = null, now;
  try { now = await ask(); got = now.vault && await Vault.open(now.vault, "pass", val("old")); } catch (e) { working(b, false); return $("#oldsaid").textContent = e.message; }
  if (!got) { working(b, false); return $("#oldsaid").textContent = "That isn’t it. Capital letters matter."; }
  await closeLayer(); await closeLayer();
  key = data = null;
  choose({ title: "Choose a new passphrase", lead: "The old one stops working when you’re done.", data: got.data, was: now.version });
  $("#body form").insertAdjacentHTML("beforeend", button("Keep the old one", "again", "wide quiet"));
};
// From Settings, or on a new NAS. It has to open first: a file nobody can open must not replace one that does.
ACT.restore = () => {
  const pick = Object.assign(document.createElement("input"), { type: "file", accept: ".html,text/html" });
  pick.onchange = async () => {
    let vault;
    try { vault = fromBackup(await pick.files[0].text()); if (vault?.v !== 1 || !vault.pass?.salt || !vault.data?.iv) throw 0; } catch { return problem(new Error("That file isn’t a Latchkey backup.")); }
    openSheet("Put this backup back", `<form data-form="putfile"><p class="note">${key ? "It replaces everything in Latchkey now." : "It becomes what’s in Latchkey."}</p>${field("filepass", "The backup’s passphrase or recovery code", "", 'type="password"')}<p id="filesaid" class="note bad" role="alert"></p><button class="btn main wide">Put it back</button></form>`);
    FORMS.putfile = async (form) => {
      const b = $(".main", form), typed = val("filepass"), say = (t) => { working(b, false); $("#filesaid").textContent = t; };
      working(b, true, "Opening");
      const got = await Vault.open(vault, "pass", typed) || await Vault.open(vault, "recovery", typed);
      if (!got) return say("That doesn’t open this backup.");
      try { keep((await ask({ was: (await ask()).version, vault })).version, vault); } catch (e) { return say(e.message); }
      while (_layers.length) await closeLayer().catch(() => {});
      gate = {};
      unlocked(got);
      snack("Your backup is back");
    };
  };
  pick.click();
};

applyTheme();
start();
