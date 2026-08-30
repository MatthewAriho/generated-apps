# Social Calendar Guardrail

A calendar companion whose job is **not** to optimise your schedule — it's to
help you avoid overcommitting socially.

> "If I say yes to this, am I going to regret how packed my next few days become?"

Google Calendar stays the source of truth. This is a decision layer on top of it.

## Status

| milestone | state |
|---|---|
| **0 — rule engine** | ✅ `packages/domain`, 45 tests, no UI/Google/DB |
| 1 — Google OAuth + calendar sync | not started |
| 2 — rule engine wired to real data | not started |
| 3 — Plan Check UI | not started |
| 4 — push sync (events.watch + webhook) | not started |
| 5 — notifications | not started |

## packages/domain

Framework-independent. Takes normalized events + preferences, returns
deterministic warnings.

```ts
import { analyzeSchedule, checkPlan } from "@guardrail/domain";

const analysis = analyzeSchedule(events, { timezone: "Europe/London" });
// -> { warnings, days, totals, status }

const { newWarnings, verdict } = checkPlan(events, hypotheticalEvent, prefs);
// -> only what the NEW plan causes, so the answer isn't buried
```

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
