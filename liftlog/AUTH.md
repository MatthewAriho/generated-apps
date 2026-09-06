# Google Sheets access — OAuth user consent

**Decision (2026-09-06):** OAuth user consent, scope `spreadsheets.readonly`.

Chosen over a service account because it discovers every sheet automatically —
no sharing each new mesocycle file with a robot email — and because it's the
right base if write-back is ever built (`SYNC.md`). The cost is real setup:
a Cloud project, a consent screen, a public redirect, and refresh tokens that
must be stored properly.

## Scope

Request **`https://www.googleapis.com/auth/spreadsheets.readonly`** and nothing
more.

There is no per-file write scope in the Sheets API: the moment writing is
wanted, it's `spreadsheets`, which grants write access to **every** spreadsheet
the account can reach. That's a large escalation for a feature that only appends
rows, and is a good reason to keep v1 read-only. Don't request the broader scope
"to save a migration later" — an unused write grant is a standing liability.

`drive.readonly` is *not* needed to read a sheet by ID. It would only be needed
to browse/list files the user hasn't pasted a link for. Add it only if file
discovery becomes a feature, and expect it to widen the consent screen warning.

## Setup (one-off, by the user)

1. Google Cloud Console → new project.
2. Enable the **Google Sheets API**.
3. OAuth consent screen → **External**, publishing status **Testing**, and add
   the user's own Google account under *Test users*.
   - In Testing mode, refresh tokens expire after **7 days**. For a personal
     single-user app that means reconnecting weekly, which is annoying enough to
     matter. Moving to *In production* removes the expiry; Google only requires
     a verification review for sensitive/restricted scopes, and
     `spreadsheets.readonly` is sensitive, so expect a review prompt. An
     unverified app still works for the owner — it just shows a warning screen.
4. Credentials → OAuth client ID → **Web application**.
5. Authorised redirect URI:
   `https://supersecretnas.tailc3a431.ts.net/liftlog/api/auth/google/callback`
   - Must be HTTPS and match exactly. The Tailscale Funnel already provides a
     public HTTPS origin, which is why this works without extra hosting.
   - Note the Funnel **strips the `/liftlog` prefix** before it reaches the app
     (see `/generated_apps/CLAUDE.md`), so the backend route is
     `/api/auth/google/callback` while Google is told the prefixed URL.
6. Put the client ID/secret in `.env` — **never** in the repo. `.env` is
   gitignored at the repo root.

## Token handling

- `access_type=offline` and `prompt=consent` on the first authorisation,
  otherwise no refresh token is issued and the connection silently dies after
  an hour.
- **Encrypt the refresh token at rest.** It is a long-lived credential to the
  user's spreadsheets; a plaintext token in a JSON file on the NAS is the single
  worst artefact this app could create. Use a key from `.env`
  (`TOKEN_ENCRYPTION_KEY`), not a hardcoded constant.
- Never send tokens to the browser. The frontend talks to this backend; only
  the backend talks to Google.
- Store `expires_at` and refresh proactively rather than waiting for a 401.
- Provide **Disconnect Google** (revoke at
  `https://oauth2.googleapis.com/revoke`, then delete the stored token) and
  **Delete all my data**. Both are cheap to build and are the difference between
  a personal tool and something you'd be uneasy about.

## Failure modes to handle explicitly

| situation | correct behaviour |
|---|---|
| `invalid_grant` on refresh | Token revoked, expired (7-day Testing limit), or password changed. Clear stored credentials and prompt to reconnect — do NOT retry in a loop. |
| 403 `PERMISSION_DENIED` | The user lost access to that sheet. Mark the source as unavailable; keep previously-ingested data rather than deleting it. |
| 404 on a sheet ID | Deleted or the ID is wrong. Same treatment — never silently drop history. |
| 429 / quota | Back off. Sheets allows 300 read requests/min/project, 60/min/user. Batch ranges rather than reading cell-by-cell. |
| Network unreachable | Serve last-ingested data and show its age. The app must be useful offline; the sheets are a source, not a dependency. |

## Reading efficiently

- `spreadsheets.get` with `includeGridData=false` lists tabs cheaply — that's
  how mesocycles are discovered (meso = tab name).
- `spreadsheets.values.batchGet` fetches several tab ranges in one request.
  One request per tab wastes quota on a file with a dozen mesocycles.
- Ask for `valueRenderOption=UNFORMATTED_VALUE` so numbers arrive as numbers,
  and `dateTimeRenderOption=FORMATTED_STRING` so dates arrive as the user wrote
  them — the sheet's own date convention is needed for parsing, and is
  information a serial number throws away.
