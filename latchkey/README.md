# Latchkey

Passwords, authenticator keys (the ones behind six-digit codes) and the backup codes sites give you, on your phone.

**To put it on the NAS:** `./deploy.sh`, without sudo. It opens at `https://<nas>:8444/latchkey/`, only on devices signed in
to Tailscale as you. Data is in `~/.latchkey`.

**The NAS can't read any of it.** The page locks everything before sending it (`static/vault.js`), and the server refuses
anything that isn't locked (`core/store.py`). It has port 8444 to itself, because a browser lets pages at the same address and
port read each other, so an app beside it could have read an open vault.

**How it's locked.** One random 256-bit key locks the whole list with AES-GCM. That key is locked twice: with your passphrase
and with a recovery code, each through PBKDF2-SHA256, 600,000 rounds. It's all the browser's own cryptography. Changing the
passphrase makes a new key and a new recovery code. If you lose both, nobody can open it.

**Copies**
- Each phone keeps the locked list, so you can look things up when the NAS is off. Changes need the NAS.
- The NAS keeps the last 200 versions, and a copy of its file for 14 days that had changes in `~/.latchkey/backups`.
- *Save a backup file* in Settings gives one web page that opens in any browser with the passphrase or recovery code, with no app and
  no internet. Keep one away from the NAS: if the NAS is gone, or Tailscale signs you out, that's how you get back in.
- If the NAS loses its copy, the phone offers to put its own back.
- Old versions and old backup files still open with the passphrase they were made with. If someone learned it, change the passwords too.

**What it doesn't protect against**
- Someone who controls the NAS could change the page so that it steals the passphrase the next time you type it.
- A phone with spyware, or someone holding it while Latchkey is open. It locks after 5 minutes without a touch (or 1, or 15).
- What you copy stays on the phone's clipboard until something replaces it.
- A password and its authenticator key kept together are one lock, not two. For your email and bank, keep one of them elsewhere.

It was written for one person and nobody independent has checked it. Bitwarden does the same job and has been.

Not here yet: opening with a fingerprint, scanning QR codes, filling in passwords on sites, and bringing in lists from elsewhere.

**Tests:** `python3 -m pytest latchkey/tests`. They need Node, which runs the page's locking code; Python then opens what it made.
