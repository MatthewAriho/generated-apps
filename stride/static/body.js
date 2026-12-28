// Progress, Body: your weight. The server gives nothing until the code was typed on this device.
let bod = null, bodAll = false;
const bodyHere = () => shown() === "progress" && progOf() === "body";
const codeField = (label, now) => `<label class="field">${label}<input id="b-code" type="password" autocomplete="${now ? "current" : "new"}-password" autocapitalize="off"></label><p class="note" id="b-note"></p>`;
const bodyNote = (text) => { const n = $("#b-note"); n.className = "note bad"; n.textContent = text; n.scrollIntoView({ block: "nearest" }); };

const bodyPage = {
  draw() {
    const page = (top, html, below = "") => setView(`${band("Progress", top)}<main class="body" id="body"><div class="pad" style="padding-bottom:14px">${progSeg()}${html}</div>${below}</main>`);
    if (!bod) return page("", "");
    if (bod.lock === "none") return page("", `<h2>Your health data gets a code</h2><p class="sub">Stride’s address is public, so your weight is only shown on devices where you’ve typed a code. Once on each is enough.</p>
      ${codeField("Choose a code", false)}<div class="btns">${button("Use this code", "body-choose")}</div><p class="note">At least 6 numbers or letters. If you forget it, you can set a new one on the NAS.</p>`);
    if (bod.lock) return page("", `<h2>Type your code</h2><p class="sub">Your health data is locked on this device.</p>${codeField("Code", true)}<div class="btns">${button("Unlock", "body-unlock")}</div>
      <p class="note">Forgot it? On the NAS, in the stride folder, run <b>python3 set_code.py</b>. Your readings stay.</p>`);
    const t = bod.top;
    const scale = group("Withings", bod.withings ? [`<div class="row"><span class="name">Last checked</span><span class="val">${bod.synced ? ago(bod.synced) : "never"}</span></div>`,
        '<button class="row do" data-act="body-sync">Check now</button>', '<button class="row do" data-act="withings-off">Disconnect Withings</button>']
      : ['<button class="row do" data-act="withings">Connect Withings</button>'], bod.withings ? "" : "<p>Your scale’s weight and body fat then come in by themselves.</p>");
    page(t ? `<p class="soft">${esc(t.when)}</p><p class="big">${esc(t.weight)}</p>${t.fat || t.trend ? `<p class="soft" style="margin-top:6px">${esc([t.fat, t.trend].filter(Boolean).join(". "))}</p>` : ""}` : "",
      `<div class="btns">${button("Add your weight", "weigh")}</div>${bod.problem ? `<p class="note bad">${esc(bod.problem)}</p>` : ""}`,
      `${bod.withings ? "" : scale}
      ${bod.months.map((m) => group(m.name, m.rows.map((w) => w.typed
        ? `<button class="row" data-act="weigh" data-id="${esc(w.id)}"><span class="name">${esc(w.day)}<span class="sub">${esc(facts("Typed in", w.fat))}</span></span><strong>${esc(w.weight)}</strong>${chev()}</button>`
        : `<div class="row"><span class="name">${esc(w.day)}${w.fat ? `<span class="sub">${esc(w.fat)}</span>` : ""}</span><strong>${esc(w.weight)}</strong></div>`))).join("")}
      ${bod.more ? `<div class="pad"><button class="go" data-act="body-older">Show ${plural(bod.more, "older reading")}</button></div>` : ""}
      ${bod.withings ? scale : ""}
      ${group("Privacy", ['<button class="row do" data-act="body-code">Change the code</button>', '<button class="row do" data-act="body-lock">Lock this device</button>'])}`);
  },
  async load() {
    try {
      bod = await api(`body?every=${bodAll}`);
      if (!bodyHere()) return;
      if (!$("#view #b-code")?.value) this.draw();
      if (bod.withings && (await api("body/sync?auto=true", "POST")).asked) { bod = await api(`body?every=${bodAll}`); if (bodyHere()) this.draw(); }
    } catch (e) { if (!bod && bodyHere()) setBody("progress", failed(e, "again")); else if (bodyHere()) problem(e); }
  },
};
const sendCode = (path, done) => async (el) => {
  el.disabled = true;
  try { await api(path, "POST", { code: $("#b-code").value }); $("#b-code").value = ""; await done?.(); await bodyPage.load(); }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT["body-choose"] = sendCode("body/code");
ACT["body-unlock"] = sendCode("body/unlock");
ACT["body-code"] = () => openSheet("Change the code", `${codeField("New code", false)}<div class="btns">${button("Use this code", "body-recode")}</div><p class="note">Your other devices will ask for the new one.</p>`);
ACT["body-recode"] = sendCode("body/code", async () => { await closeLayer(); snack("Code changed"); });
ACT["body-lock"] = async () => { try { await api("body/lock", "POST"); bod = null; bodAll = false; await bodyPage.load(); } catch (e) { problem(e); } };
ACT["body-older"] = () => { bodAll = true; bodyPage.load(); };
ACT["body-sync"] = async () => {
  const end = snack("Asking Withings", { kind: "work" });
  try { const { new: n } = await api("body/sync", "POST"); end(); snack(n ? `Added ${plural(n, "reading")}` : "Nothing new"); } catch (e) { end(); problem(e); }
  bodyPage.load();
};
ACT.weigh = (el) => {
  const w = el.dataset.id && bod.months.flatMap((m) => m.rows).find((x) => x.id === el.dataset.id);
  openSheet(w ? "Change your weight" : "Add your weight", `<label class="field">Weight in ${bod.unit}<input id="b-weight" inputmode="decimal" autocomplete="off" value="${w ? w.number : ""}"></label>
    <label class="field">Body fat %, if you know it<input id="b-fat" inputmode="decimal" autocomplete="off" value="${w ? w.fat_number : ""}"></label>
    <label class="field">Day<input id="b-day" type="date" max="${bod.today}" value="${w ? w.date : bod.today}"${w ? " disabled" : ""}></label>
    <p class="note" id="b-note"></p><div class="btns">${w ? button("Delete", "weigh-delete", "", `data-id="${esc(w.id)}"`) : ""}${button("Save", "weigh-save")}</div>`);
  if (!w) $("#b-weight").focus();
};
ACT["weigh-save"] = async (el) => {
  el.disabled = true;
  try { await api("body/weight", "POST", { unit: bod.unit, weight: $("#b-weight").value, fat: $("#b-fat").value, date: $("#b-day").value }); await closeLayer(); snack("Saved"); bodyPage.load(); }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT["weigh-delete"] = async (el) => {
  el.disabled = true;
  try { await api(`body/weight/${encodeURIComponent(el.dataset.id)}`, "DELETE"); await closeLayer(); snack("Deleted"); bodyPage.load(); }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT.withings = () => openSheet("Connect Withings", `<ol class="steps"><li>Open <a href="https://developer.withings.com/dashboard/" target="_blank" rel="noopener">your Withings developer page</a> and sign in with the account your scale uses.</li>
    <li>Make an application, and choose “Public API integration”. Any name will do.</li>
    <li>For its callback or registered URL, put <b>${esc(location.origin)}/stride/api/withings/callback</b></li><li>Copy its two codes here.</li></ol>
  <button class="do" data-act="withings-copy">Copy that address</button>
  <label class="field">Client ID<input id="w-id" autocomplete="off" autocapitalize="off"></label><label class="field">Client secret<input id="w-secret" type="password" autocomplete="off"></label>
  <p class="note" id="b-note"></p><div class="btns">${button("Continue to Withings", "withings-go")}</div>`);
ACT["withings-copy"] = async (el) => {
  try { await navigator.clipboard.writeText(`${location.origin}/stride/api/withings/callback`); el.textContent = "Copied"; } catch { bodyNote("That couldn’t be copied. Press and hold the address instead."); }
};
ACT["withings-go"] = async (el) => {
  el.disabled = true;
  try { location.href = (await api("body/withings", "POST", { client_id: $("#w-id").value, client_secret: $("#w-secret").value, page: location.origin })).go; }
  catch (e) { el.disabled = false; bodyNote(e.message); }
};
ACT["withings-off"] = async () => { try { await api("body/withings", "DELETE"); snack("Disconnected. Your readings are still here."); bodyPage.load(); } catch (e) { problem(e); } };
