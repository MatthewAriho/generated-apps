# Social Calendar Guardrail

A calendar companion whose job is **not** to optimise your schedule — it's to
help you avoid overcommitting socially.

> "If I say yes to this, am I going to regret how packed my next few days become?"

Google Calendar stays the source of truth. This is a decision layer on top of it.

## Status

| milestone | state |
|---|---|
| **0 — rule engine** | ✅ `backend/core`, 48 tests, no UI/Google/DB |
| **0b — Python port** | ✅ output verified byte-identical to the TS original |
| 1 — Google OAuth + calendar sync | not started |
| 2 — rule engine wired to real data | not started |
| 3 — Plan Check UI | not started |
| 4 — push sync (events.watch + webhook) | not started |
| 5 — notifications | not started |

## backend/core

Framework-independent. Takes normalized events + preferences, returns
deterministic warnings. Pure stdlib — `zoneinfo` does the local-time work that
`Intl.DateTimeFormat` did in the TypeScript original.

```python
from core import analyze_schedule, check_plan

analysis = analyze_schedule(events, {"timezone": "Europe/London"})
# -> ScheduleAnalysis(warnings, days, totals, status)

result = check_plan(events, hypothetical_event, prefs)
# -> only what the NEW plan causes, so the answer isn't buried
```

### Why Python

The MVP plan was written outside this repo and assumed TypeScript. Everything
else here is Python/FastAPI, and one language across the repo is worth more
than the type system. `packages/domain` is kept for now as the reference the
port was verified against; it is no longer the source of truth.

Six rules: consecutive social days, weekly social load, free evenings, late
start, short gap, early next day.

```
npm install && npm test      # from packages/domain
```

### Design notes

- **Deterministic.** Same input, same warnings — notification de-duplication
  keys on `fingerprint`, so non-determinism would re-alert people about things
  they'd already dismissed. Warnings are sorted by severity, then date, then
  type; fingerprints deliberately exclude the message so copy edits don't
  re-notify.
- **Local time, not UTC.** Every question a rule asks ("which day?", "after
  8pm?") is about the user's wall clock. Bucketing goes through
  `Intl.DateTimeFormat` with an explicit zone, so DST is handled without a date
  library.
- **Events are projected onto days once**, in `schedule.ts`, clamped to each
  day's bounds. That's what keeps midnight crossings, all-day events and
  cancellations from being re-handled (differently) in all six rules.
- **No LLM anywhere near the scheduling logic**, per the plan.
