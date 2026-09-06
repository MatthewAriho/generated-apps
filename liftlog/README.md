# LiftLog — strength progression tracker

Ingests Google Sheets training logs, discovers their shape, and tracks PRs and
estimated 1RM across mesocycles.

**v1 is read-only.** Sheets stay the source of truth; the app never writes.
Write-back is designed for but deliberately not built (see `SYNC.md`).

## Status
| milestone | state |
|---|---|
| 0 — analysis core (PRs, e1RM, formula fitting) | in progress |
| 1 — sheet discovery + ingestion | not started |
| 2 — Google Sheets connection | designed (`AUTH.md`), not built |
| 3 — progression + mesocycle views | not started |
| 4 — video attachment harness | schema only (`Attachment`) |

## Blocked on

Reading your two sheets. Both are private (HTTP 401 → Google sign-in), so the
discovery layer can't be built against real structure yet. Authorise the Drive
connector (`/mcp` → "claude.ai Google Drive") or paste header + sample rows per
tab.

## Decisions taken

- **OAuth user consent**, scope `spreadsheets.readonly` (see `AUTH.md`).
  Chosen over a service account so new mesocycle files don't each need sharing.
- **Read-only v1.** Sheets stay the source of truth. Write-back is designed in
  `SYNC.md` but not built: sheet rows have no stable identity, so anything keyed
  on position breaks the moment a row is inserted by hand.
- **Mesocycle = tab name.**
- **Videos live on the NAS**, attachable to either a set or a session. Schema
  only in v1; nothing uploads yet.
- **RDLs / good mornings / hip thrusts count as leg accessory, not deadlift** —
  otherwise competition-lift set counts are inflated.
