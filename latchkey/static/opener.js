/* Runs inside a backup file, opened by itself in any browser, with no internet. */
"use strict";
function opener() {
  const vault = JSON.parse(document.getElementById("vault").textContent), $ = (s) => document.querySelector(s);
  const add = (to, tag, text, cls) => { const el = document.createElement(tag); if (text) el.textContent = text; if (cls) el.className = cls; to.append(el); return el; };
  $("form").onsubmit = async (e) => {
    e.preventDefault();
    $("#said").textContent = "Opening";
    if (!globalThis.crypto?.subtle) return $("#said").textContent = "This browser won’t open it. Try Chrome, Edge or Firefox on a computer.";
    const typed = $("input").value;
    const got = await Vault.open(vault, "pass", typed) || await Vault.open(vault, "recovery", typed);
    if (!got) return $("#said").textContent = "That isn’t the passphrase or the recovery code for this backup.";
    $("form").remove();
    const all = $("main");
    for (const i of got.data.items) {
      const box = add(all, "section");
      add(box, "h2", i.name);
      const row = (name, value, cls) => { if (value) { const p = add(box, "p"); add(p, "b", name); return add(p, "span", value, cls); } };
      row("Username", i.user); row("Password", i.pass, "code");
      if (i.otp) {
        const now = row("Code now", "…", "code"), tick = async () => { now.textContent = await Vault.codeNow(i.otp); };
        tick(); setInterval(tick, 1000);
        row("Authenticator key", i.otp.key, "code");
      }
      row("Backup codes left", i.codes.filter((c) => !c.used).map((c) => c.code).join("\n"), "code");
      row("Note", i.note);
    }
    if (!got.data.items.length) add(all, "p", "There’s nothing in this backup.");
  };
}
// The whole file. `locked` is the vault as it's kept, which is why it's safe to store anywhere private.
function backupPage(locked, vaultCode, day) {
  const json = JSON.stringify(locked).replace(/</g, "\\u003c");
  return `<!DOCTYPE html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Latchkey backup, ${day}</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'">
<style>:root{color-scheme:light dark}body{font:16px/1.5 system-ui,sans-serif;max-width:640px;margin:0 auto;padding:24px 20px}h1{font-size:24px;line-height:1.25}h2{font-size:18px;margin:0 0 8px}input,button{font:inherit;width:100%;min-height:50px;padding:0 14px;margin-top:10px;border-radius:12px;border:1px solid #777}button{background:#7a3a67;color:#fff;border:0;font-weight:700}section{border-top:1px solid #8888;padding:16px 0}p{margin:6px 0}p b{display:block;font-size:14px}span{white-space:pre-wrap;overflow-wrap:anywhere}.code{font-family:ui-monospace,monospace}</style>
<main><h1>Latchkey backup, ${day}</h1>
<form><p>Everything in here is locked. It opens in this browser and nothing is sent anywhere.</p><label for="p">Passphrase or recovery code</label><input id="p" type="password" autocomplete="off" autofocus><button>Open</button><p id="said" role="status"></p></form></main>
<script type="application/json" id="vault">${json}</script>
<script>${vaultCode}
${opener}
opener();</script></html>
`;
}
const fromBackup = (text) => JSON.parse(/<script type="application\/json" id="vault">([\s\S]*?)<\/script>/.exec(text)?.[1] ?? text);
