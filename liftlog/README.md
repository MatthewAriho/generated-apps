# LiftLog — strength progression tracker

Ingests Google Sheets training logs, discovers their shape, and tracks PRs and
estimated 1RM across mesocycles.

**v1 is read-only.** Sheets stay the source of truth; the app never writes.
Write-back is designed for but deliberately not built (see `SYNC.md`).

## Status
| milestone | state |
|---|---|
| 0 — analysis core (PRs, e1RM, formula fitting) | in progress |
| 1 — sheet discovery + ingestion | value parsers done; layout detection next (`INGESTION.md`) |
| 2 — Google Sheets connection | designed (`AUTH.md`), not built |
| 3 — progression + mesocycle views | not started |
| 4 — video attachment harness | schema only (`Attachment`) |

## Real data seen

Two PDF exports analysed (`INGESTION.md`). They confirm the layouts differ
fundamentally — one is week-per-column-group and wide, the other is one row per
set — which is why ingestion is discovery-based rather than a fixed schema.

Still needed for live sync: access to the actual Sheets (the PDFs are exports,
and lossy — adjacent columns overlap in the text layer).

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
