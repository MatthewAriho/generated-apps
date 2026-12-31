# Design

How the apps in this repo look and behave. Tally, CineQueue, Bookworm, Stride, Attic, Acorn and
Latchkey are one family: the same type, header, tabs, sheets, settings and messages. What differs
is each app's colours and the one thing it draws. New apps join the family.

`CLAUDE.md` covers routing, deploying and caching. The old KivyMD rules are in
`design_kivy.md`.

---

## 1. What is shared, and what is each app's own

| | Tally | CineQueue | Bookworm | Stride | Attic | Acorn | Latchkey |
|---|---|---|---|---|---|---|---|
| Draws | Coins | Film frames | A worm on its way to an apple | A running track, one lap for the whole session | A house: a floor of boxes for each account, and the NAS as the attic above. Its tools hang on a pegboard | A tree for each market: a leaf is 5 of every 100 stocks, green if they’re in a rise | A key: a tooth for each backup code, an outline once it’s used |
| For | What is safe to spend | Posters, and cards to swipe | How far through a book you are | When to switch, and whether you're getting faster | What fills your Google accounts, and what could go to the NAS | What the markets are doing, ideas with the case against them, and whether they work | Passwords, authenticator keys and backup codes |
| Colours | Its own, light and dark | Its own, light and dark | Eight themes, chosen in Settings | Its own, light and dark | Its own, light and dark | Its own, light and dark | Its own, light and dark |
| Code | `static/family.css`, `family.js` | the same two files | `src/styles/family.css`, `src/family.ts` | the same two files as Tally | the same two files as Tally | the same two files as Tally | the same two files as Tally |

- **`family.css` is one file in seven places, and the copies must be identical.**
  Change one and copy it to the others; Bookworm's `tests/test_design.py` fails
  if they differ. Anything only one app needs goes in that app's `style.css`.
- `family.js` is the same in Tally, CineQueue, Stride, Attic, Acorn and Latchkey. Bookworm is written in
  TypeScript, so it has the same pieces in `family.ts`.
- Each app draws **one** thing, and it always shows something real: an amount, a
  film, a percentage. It is never decoration.

---

## 2. Colour

Every app sets these, and `family.css` uses nothing else:

| Name | For |
|---|---|
| `--bg` | The page, sheets and tab bar |
| `--surface` | Groups of rows, quiet buttons |
| `--ink`, `--muted` | Text, and text that matters less |
| `--line` | Hairlines, and the track behind a choice |
| `--band` | The header. Its text is white |
| `--accent`, `--on-accent` | What is chosen or can be tapped, and text on it |
| `--snack`, `--snack-ink`, `--snack-act` | Messages, their text and their action |

- Text has a contrast of at least 4.5:1 with whatever is behind it, in every theme.
- Tally, CineQueue, Stride, Attic, Acorn and Latchkey follow the phone's light or dark setting. Bookworm has its
  themes instead: Dark, Midnight, Ocean, Forest, Ember, Lavender, Light and Cream.
- Never let colour say something alone. Put it in words too.
- Inside a book, the bars follow the paper (white, sepia, black), not the theme.

---

## 3. Type and size

- Hanken Grotesk, served by the app itself. Nothing loads from another site.
  Bookworm sets passages from books in Literata.
- Body text is 16px, a screen's title 22px bold, a sheet's title 24px.
  **Nothing is smaller than 13px.**
- Anything you can tap is at least 44px high; rows are 52px and buttons 50px.
- 20px at the sides of the page. Corners: 14px on groups, 12px on buttons and
  messages, 10px on fields, 20px on the top of a sheet.
- Everything fits a 320px wide phone with no sideways scrolling.
- Icons are drawn as inline SVG with a 1.8px stroke. No emoji, no symbols from a font.

---

## 4. The page

```
header   60px, --band, title on the left, up to three icon buttons on the right
body     the only part that scrolls
tabs     68px, five at most, an icon over a 13px label
```

- Settings is always the last button in the header (the sliders), never a tab.
- A page opened from another (Settings, a book) has a back arrow and no tabs, and
  the phone's back button closes it.
- Respect `env(safe-area-inset-*)` at the top and the bottom.
- Search is an icon in the header that opens a field in its place. A screen that
  is all about searching shows the field from the start.

---

## 5. Pieces

**Rows** (`.group > .rows > .row`). Settings and details are lists of rows: name on
the left, value on the right. A row that opens something ends in a chevron. A row
that does something is written in the accent colour. Two to four choices are a
segmented control in the row; more open a sheet; on and off is a switch.
Changes are saved as they are made, with no Save button.

**Sheets** (`openSheet`). Details, forms and questions slide up from the bottom, in
one `<dialog>`, with a title and a close button. Tapping outside, or Back, closes
it. Never a centred box, and never `alert()`, `confirm()` or `prompt()`.

**Messages** (`snack`). There is one place for them, above the tabs, one message at
a time and one style. Say what happened; if it can be undone, offer Undo. If it
failed, say so in words and offer Try again. The four older toasts and bars this
replaced must not come back.

**Asking first** (`confirmSheet`). Only for what can't be undone, and the button says
what it does: "Delete book", not "OK". If it can be undone, just do it and offer Undo.

**Buttons.** One filled button at most on a screen or sheet. The rest are quiet.

**Nothing here yet** (`empty`). Say what will be here, with a button that gets it
started. Loading and failing have their own states; never leave a blank page.

---

## 6. Words

- Say what things are for the person, not how they work: "Book downloads", not
  "Prowlarr status". Name a service only where someone sets it up.
- Sentence case. No exclamation marks, no jokes in errors.
- Whole words: "3 days ago", "24 people sharing", "1 book", "2 books".
- Never show a number the app doesn't know. Leave it out, or say it isn't known yet.

---

## 7. Before calling a screen done

- [ ] Looked at it at 390px and 320px, in light and dark (or a few of the themes)
- [ ] Looked at it empty, loading, failed, and with very long names
- [ ] Every button does something, and what it says it did is true
- [ ] Works with only a keyboard, and with less motion switched on
- [ ] Nothing says "undefined", "null" or "NaN"

---

## 8. The backend owns the logic

ALL business logic lives in the **Python FastAPI backend** (except Latchkey’s locking, which the server must not see). The frontend is a thin
rendering layer — it calls the API and displays results. Never move parsing,
classification, validation, or data manipulation into JavaScript.

### Why

- The user debugs in Python, not JS
- Server-side logic is testable with `pytest` and `TestClient`
- Frontend stays small, fast, and replaceable

---

## 9. App structure

```
<app>/
  core/                  # Business logic (no framework imports)
    __init__.py
    module.py            # One concern per file
  main.py                # FastAPI app, routes, serves static
  static/
    index.html           # One page: #view, #nav, #snack and #sheet
    family.css           # The shared look, the same file in every app
    family.js            # The shared pieces: icons, snackbar, sheets, rows
    fonts/               # Hanken Grotesk, with its licence
    style.css            # This app's colours and its own pieces
    app.js               # This app's screens
    sw.js                # Service worker
    manifest.json        # PWA manifest
    icon-192.png         # App icon (any purpose)
    icon-512.png
    icon-192-maskable.png # Maskable icon (80% safe zone)
    icon-512-maskable.png
  requirements.txt
  Dockerfile
  docker-compose.yml
  deploy.sh
```

### Module pattern

Every `core/` module follows:

```python
"""One-line description."""
from __future__ import annotations

# Pure Python — no framework imports
```

`main.py` imports from `core/` and wraps in thin route handlers:
parse request → call `core/` → return JSON.

---

## 10. Service worker

`CLAUDE.md` has the rules and the reasons. In short: the cache's name is stamped
at each deploy; pages, and scripts without a hash in their name, come from the
network first; `/api/` is never cached. Every app here shares one address, so
start cache names with the app's name and only ever delete those.

---

## 11. PWA manifest

```json
{
  "id": "/<app>/",
  "name": "App Name",
  "short_name": "App",
  "start_url": "/<app>/",
  "scope": "/<app>/",
  "display": "standalone",
  "icons": [
    { "src": "/<app>/static/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any" },
    { "src": "/<app>/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any" },
    { "src": "/<app>/static/icon-192-maskable.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable" },
    { "src": "/<app>/static/icon-512-maskable.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }
  ]
}
```

Rules:
- Serve with `media_type="application/manifest+json"`
- `scope` and `start_url` use the app prefix
- Icon paths use the prefix (browser-side URLs)
- Separate `any` and `maskable` icons — never same file for both
- Maskable content inset to inner 80%. Android shows only the middle two thirds
- The drawings are in `icons/`, and `icons/make.js` makes the files from them
- Changing an icon? Raise its `?v=`, or phones keep the old one

---

## 12. Talking to the backend

- `BASE` is `"/<app>/api"`, with the prefix, because the browser goes through Funnel.
- Check `r.ok`, and show the server's own message when it fails.
- Put anything a person or another service wrote through `esc()` before it goes
  into HTML.

---

## Before every deploy

- [ ] `python3 -m pytest tests/ -v` passes
- [ ] `fetch()`, the manifest and the service worker use the app's prefix
- [ ] `deploy.sh` checks that `/api/health` names the right app
- [ ] Separate maskable icons, with the drawing inside the middle 80%
