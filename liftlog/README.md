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
| 2 — Google Sheets connection | not started |
| 3 — progression + mesocycle views | not started |
| 4 — video attachment harness | not started |
