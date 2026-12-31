/* Locking and unlocking, and the few things that need the unlocked text. This
   is the one part of the app that isn't in Python: the server must never see
   what's inside. It uses only what the browser provides (AES-256-GCM, PBKDF2,
   HMAC), and it goes into every backup file so that opens without the app. */
"use strict";
const Vault = (() => {
  const ROUNDS = 600000, BLOCK = 4096, S = globalThis.crypto.subtle;
  const random = (n) => globalThis.crypto.getRandomValues(new Uint8Array(n));
  const bytes = (text) => new TextEncoder().encode(text);
  const b64 = (buf) => { let s = ""; for (const b of new Uint8Array(buf)) s += String.fromCharCode(b); return btoa(s); };
  const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

  // Phone keyboards add a space at the end, and there are two ways to write é.
  const tidy = (secret) => secret.normalize("NFKC").trim().replace(/\s+/g, " ");
  // The recovery code never has a 0, 1, 8 or 9 in it. Case and dashes don't matter.
  const tidyCode = (code) => code.toUpperCase().replace(/0/g, "O").replace(/8/g, "B").replace(/[^A-Z2-7]/g, "");

  // Slow on purpose: every guess at the passphrase costs this much.
  async function slow(secret, salt, rounds) {
    const base = await S.importKey("raw", bytes(secret), "PBKDF2", false, ["deriveKey"]);
    return S.deriveKey({ name: "PBKDF2", hash: "SHA-256", salt, iterations: rounds }, base, { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
  }
  // `what` is sealed in too, so one part can't be passed off as another.
  const lock = async (key, plain, what) => {
    const iv = random(12);
    return { iv: b64(iv), text: b64(await S.encrypt({ name: "AES-GCM", iv, additionalData: bytes(`latchkey-1-${what}`) }, key, plain)) };
  };
  const unlock = (key, box, what) => S.decrypt({ name: "AES-GCM", iv: unb64(box.iv), additionalData: bytes(`latchkey-1-${what}`) }, key, unb64(box.text));
  const useKey = (raw) => S.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
  // Filled out with spaces, so its size doesn't say how much is in there.
  const pack = (data) => { const b = bytes(JSON.stringify(data)), out = new Uint8Array(Math.ceil(b.length / BLOCK) * BLOCK).fill(32); out.set(b); return out; };

  // A new vault, with a new key. The passphrase and the recovery code each open it.
  async function make(passphrase, code, data) {
    const raw = random(32), vault = { v: 1, rounds: ROUNDS };
    for (const [what, secret] of [["pass", tidy(passphrase)], ["recovery", tidyCode(code)]]) {
      const salt = random(16);
      vault[what] = { salt: b64(salt), ...await lock(await slow(secret, salt, ROUNDS), raw, what) };
    }
    const key = await useKey(raw);
    raw.fill(0);
    vault.data = await lock(key, pack(data), "data");
    return { vault, key };
  }
  // `what` is "pass" or "recovery". Gives null if it isn't the right one.
  async function open(vault, what, secret) {
    let raw;
    try {
      raw = new Uint8Array(await unlock(await slow(what === "pass" ? tidy(secret) : tidyCode(secret), unb64(vault[what].salt), vault.rounds), vault[what], what));
    } catch { return null; }
    const key = await useKey(raw);
    raw.fill(0);
    return { key, data: await read(vault, key) };
  }
  const read = async (vault, key) => JSON.parse(new TextDecoder().decode(await unlock(key, vault.data, "data")));
  const write = async (vault, key, data) => ({ ...vault, data: await lock(key, pack(data), "data") });

  // ── Making secrets ──
  // Numbers from 0 to n - 1, each as likely as the next.
  const pick = (n) => { const max = Math.floor(2 ** 32 / n) * n; let x; do x = globalThis.crypto.getRandomValues(new Uint32Array(1))[0]; while (x >= max); return x % n; };
  const B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  const newCode = () => Array.from({ length: 6 }, () => Array.from({ length: 4 }, () => B32[pick(32)]).join("")).join("-");
  const KINDS = ["abcdefghijkmnopqrstuvwxyz", "ABCDEFGHJKLMNPQRSTUVWXYZ", "23456789", "-_!@#%*?"];
  function letters(length) {
    const all = KINDS.join("");
    for (;;) {   // sites want one of each kind
      const s = Array.from({ length }, () => all[pick(all.length)]).join("");
      if (KINDS.every((k) => [...s].some((c) => k.includes(c)))) return s;
    }
  }
  const words = (list, n) => Array.from({ length: n }, () => list[pick(list.length)]).join(" ");
  // What's wrong with a passphrase, or "".
  function weak(passphrase) {
    const p = tidy(passphrase);
    if (p.length < 14) return "Make it at least 14 characters. Four or five random words work well.";
    if (new Set(p.toLowerCase()).size < 7 || /^[\d\s]+$/.test(p)) return "That’s too easy to guess. Try four or five random words.";
    return "";
  }

  // ── Authenticator keys (RFC 6238) ──
  function unb32(text) {
    const out = []; let bits = 0, n = 0;
    for (const c of text) {
      n = (n << 5 | B32.indexOf(c)) & 0xfff; bits += 5;
      if (bits >= 8) { bits -= 8; out.push(n >> bits & 255); }
    }
    return new Uint8Array(out);
  }
  // From what a site shows: the key by itself, or the whole otpauth:// address.
  function readKey(text) {
    let key = text.trim(), digits = 6, period = 30, hash = "SHA-1", name = "", user = "";
    if (/^otpauth:/i.test(key)) {
      const [, kind, label, query] = /^otpauth:\/\/(\w+)\/([^?]*)\??(.*)$/i.exec(key) || [];
      if (kind?.toLowerCase() !== "totp") throw new Error("That kind of key isn’t the sort that changes every 30 seconds, so Latchkey can’t use it.");
      const q = new URLSearchParams(query);
      let l = label; try { l = decodeURIComponent(label); } catch {}
      const parts = l.split(":");
      user = parts.pop().trim(); name = (q.get("issuer") || parts.join(":")).trim();
      key = q.get("secret") || "";
      digits = Number(q.get("digits") || 6); period = Number(q.get("period") || 30);
      hash = { SHA1: "SHA-1", SHA256: "SHA-256", SHA512: "SHA-512" }[(q.get("algorithm") || "SHA1").toUpperCase().replace("-", "")];
    }
    key = key.toUpperCase().replace(/[\s-]/g, "").replace(/=+$/, "");
    if (!/^[A-Z2-7]{8,}$/.test(key) || ![6, 7, 8].includes(digits) || !(Number.isInteger(period) && period >= 5 && period <= 300) || !hash)
      throw new Error("That doesn’t look like an authenticator key. It’s usually 16 or 32 letters and numbers, with no 0, 1, 8 or 9.");
    return { otp: { key, digits, period, hash }, name, user };
  }
  async function codeNow(otp, at = Date.now()) {
    const step = Math.floor(at / 1000 / otp.period), msg = new DataView(new ArrayBuffer(8));
    msg.setUint32(0, Math.floor(step / 2 ** 32)); msg.setUint32(4, step >>> 0);
    const k = await S.importKey("raw", unb32(otp.key), { name: "HMAC", hash: otp.hash }, false, ["sign"]);
    const h = new DataView(await S.sign("HMAC", k, msg)), at_ = h.getUint8(h.byteLength - 1) & 15;
    return String((h.getUint32(at_) & 0x7fffffff) % 10 ** otp.digits).padStart(otp.digits, "0");
  }

  // ── Backup codes, out of whatever a site gives: numbered, in columns, with a page of advice ──
  function readCodes(text) {
    const found = [];
    for (const line of text.split(/\r?\n/)) {
      for (let bit of line.replace(/(^|\s)\d{1,2}[.)](?=\s)/g, "$1  ").split(/\s{2,}|[,;|\t*•☐□]/)) {
        bit = bit.replace(/^[\s-]+|\s+$/g, "");
        if (!/^[A-Za-z0-9 -]+$/.test(bit)) continue;
        const parts = bit.split(" ");
        // "1234 5678" is one code; "abcde-12345 fghij-67890" and "12345678 87654321" are two.
        const each = parts.length > 1 && parts.every((p) => p.includes("-") || p.length >= 8) ? parts : [bit];
        for (const c of each) {
          const solid = c.replace(/[ -]/g, ""), pieces = c.split(" ");
          // "December 5" isn't one: the pieces of a code are all as long as each other.
          if (solid.length >= 6 && (/\d/.test(c) || pieces.length === 1 && solid.length >= 8) && pieces.every((p) => p.length === pieces[0].length) && !found.includes(c)) found.push(c);
        }
      }
    }
    return found;
  }

  return { make, open, read, write, newCode, letters, words, weak, readKey, codeNow, readCodes, tidyCode, pick, ROUNDS };
})();
if (typeof module !== "undefined") module.exports = Vault;
