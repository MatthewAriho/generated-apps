# Sheet ingestion — what the real files look like

Based on the real XLSX workbooks supplied 2026-09-06 (superseding an earlier
PDF-based reading, which was lossy).

**Scale: 47 tabs across two files** — 13 mesocycles in "Macrocycle", 34 tabs in
"ES" of which ~14 are training blocks and the rest are pivots, metrics,
reference lists and meet planning. Tab filtering is therefore part of ingestion,
not an afterthought.

## Both formats are WIDE

Confirmed from the workbooks: weeks repeat horizontally in both files.
- **Macrocycle**: week groups every 9 columns, `Week N` labels on row 2.
- **ES**: week groups every 11 columns, `Week N` labels on row 6.

So orientation detection isn't "long vs wide" — it's finding the column stride
and unpivoting. The give-away is a repeating header cell (`Main Movements`,
`Type`) at a fixed interval along a row.

## Format A — "Macrocycle" (13 meso tabs)

Tab names carry the date and block: `2025.08.11 Meso I Intro Block`,
`2026.03.29 Meso I Back From Jap[an]`. That's the mesocycle AND its start date —
parse both. Note the numbering restarts per macrocycle (Meso I..VI then Meso I
again), so tab order matters more than the numeral.

Real structure (rows 2-21 of the first tab):

```
        Week 1            Week 2            Week 3            Week 4
Day 1 - Monday  |  Secondary Squat / Main Bench
Main Movements | Sets | Reps | Load% of 1 RM | Actual Load | RPE | Notes
High Bar Squat |  1   |  6   |  RPE 5        |             |     |
Mid Grip Bench |  1   |  6   |  RPE 6        |             |     |
Accessories
Belt Squats    |  3   |  10  |  RPE 7-8      |  160        |  8  |
...
Day 2 - Tuesday | Secondary Deadlift
Competition Deadlift | 1 | 4 | RPE 4 | ...
...
Metrics
Squat | 18 | 105
Bench | 18 | 131
Deadlift | 7 | 35
```

Characteristics that matter:

- **Wide layout.** Each week is a repeated block of the same columns, side by
  side. The parser must detect the repeat and unpivot it into rows.
- **Sessions are sub-headers**, not a column: `Day 1 - Monday`, `Day 3 -
  Thursday`. Date has to be derived from week number + day, not read.
- **Section headers** (`Main Movements`, `Accessories`, `Metrics`) split each
  day. `Metrics` is a weekly *summary* (set counts per lift), not performed
  sets — ingesting it as sets would double-count everything.
- **Prescription vs performance are separate columns**: `Reps`/`Load% of 1RM`
  are the plan; `Actual Load`/`Actual RPE` are what happened. Only the actual
  columns are training data. Rows with a prescription and no actual are
  **unperformed** and must not become sets.
- Load appears in several forms: bare number (`160`), a `95 / 206` pair
  (kg / lb, so the unit is inferable), and `-10% Off Top Set Of 5` (relative,
  not resolvable without the referenced set).
- RPE is often a range (`RPE 7-8`) or a cap (`RPE 6 Cap`).
- `Bodyweight` appears where a load would be.

## Format B — "ES" (row-per-set, long)

Eight pages. One row per set, which is much closer to a normal table:

```
Week 1
Tuesday | Day 1
Type | Exercise | Load Used | Sets | Reps | Perscribed RPE | Actual RPE | Daily E1RM
Hip             | Conventional DL | 1 | 10 | 7  | 0
Knee            | Leg Press       | 1 | 10 | 6  | 0
Horizontal Push | Comp Bench      | 1 | 10 | 7  | 0
Other           | Planks          | 1 | AMRAP | 10 | #VALUE!
```

Characteristics:

- **`Daily E1RM` column already exists** — this is the "some sheets provide 1RM"
  case. Fit it against the known formulae (`core/onerm.detect_formula`) so the
  app reproduces the sheet's own numbers rather than contradicting them.
- **`Type` is the movement group, already classified by the coach**
  (`Hip`, `Knee`, `Horizontal Push`, `Other`). Prefer it over
  `classify_exercise()` — the coach's grouping beats keyword guessing. Map their
  vocabulary onto ours (`Hip`→deadlift-ish, `Horizontal Push`→bench) but keep
  the original for display.
- **`#VALUE!` and `0` appear in the E1RM column.** Spreadsheet errors and
  placeholder zeroes must be treated as absent, never as data. `AMRAP` in the
  reps column likewise isn't a number.
- `Perscribed RPE` (sic) vs `Actual RPE` — same prescription/performance split
  as Format A. Typos in headers are why matching must be fuzzy.
- Rows carrying `Click the "+" Sign on the ...` are UI instructions in a
  template, not sets.
- Below the sets: subjective wellness fields (`Leg Soreness`,
  `Motivation to Train`, `Percieved Training Load`). Not sets; potentially
  valuable later, ignore for v1.

### Confirmed details the PDF hid

- `Sets` and `Reps` are floats (`1.0`, `5.0`) — Sheets numeric formatting.
- A blank exercise cell means **"same exercise as the row above"** (rows 9,
  11-12, 17-18). Carry-down is mandatory, not optional.
- `Load` holds the *prescription* (`RPE 6`, `-18% Off Top Set`, `Repeat Load`);
  `Actual Load` holds what was lifted. Only the latter is data.
- `Reps` sometimes holds a duration (`45-60 Seconds`) — a timed set, not reps.
- `-0.15` appears in RPE columns; it's a formula artefact, not an RPE.

## What this means for the parser

The two layouts share almost nothing structurally, which validates the
"discovery, not fixed schema" approach. Concretely:

1. **Detect orientation first.** Long (one row per set) vs wide (weeks as
   repeating column groups). The presence of repeated identical header groups
   across the row is the wide signal.
2. **Find the header row by content, not position.** Neither file has headers on
   row 1 — Format B has a title, a week label and a day label above them. Score
   each row for how many cells look like known field names (fuzzy, since
   `Perscribed` is misspelled) and take the best.
3. **Map columns to fields** with synonyms:
   `Load Used`/`Actual Load`/`Weight` → weight; `Daily E1RM`/`E1RM`/`1RM` →
   provided_1rm; `Actual RPE` → rpe (and ignore `Perscribed RPE`).
4. **Carry down section and day context.** Exercise, day and week come from
   sub-headers above the row, so parsing is stateful — a bare `1 | 6 | RPE 5`
   row belongs to whatever exercise was last named.
5. **Reject non-set rows explicitly**: section headers, `Metrics` summaries,
   template instructions, wellness blocks, and prescribed-but-unperformed rows.
   Everything the parser refuses should be reported, not silently dropped, so a
   mis-detection is visible rather than quietly losing a session.
6. **Confirmation UI is required.** Show the detected mapping and a preview of
   parsed sets before committing. With this much variation, a wrong guess is
   likely enough that silent ingestion would poison the history.

## Values that need explicit handling

| value | meaning | treatment |
|---|---|---|
| `#VALUE!`, `#N/A`, `#REF!` | spreadsheet error | absent |
| `0` in E1RM | not yet filled | absent, not zero |
| `AMRAP` in reps | as many as possible | set with unknown reps; not a PR candidate |
| `Bodyweight` in load | no external load | weight 0, flag bodyweight |
| `95 / 206` | kg / lb pair | take kg, record unit |
| `-10% Off Top Set Of 5` | relative prescription | unresolvable; prescription only |
| `RPE 7-8`, `RPE 6 Cap` | range or ceiling | store midpoint or bound, keep raw |
| blank Actual Load | not performed | skip, count as unperformed |
