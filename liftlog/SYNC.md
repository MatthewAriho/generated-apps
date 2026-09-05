# Write-back to Google Sheets — design

**Not built in v1.** v1 is read-only: Sheets is the source of truth and the app
never writes. This documents how writing would work, because the decision
changes the ingestion schema, and retrofitting it later is far more expensive
than leaving room now.

## The actual problem

Naive sync ("edit in app → write the cell") is dangerous here in a way it isn't
for most apps. Training history is **irreplaceable and unbacked-up**. A wrong
write doesn't inconvenience you, it deletes a year of work you can't reconstruct.
Three things make it genuinely hard:

1. **There's no stable row identity.** A sheet row has no ID. Insert a row at
   the top and every row below shifts — so "row 47" means a different set than
   it did a minute ago. Anything keyed on position is wrong the moment the sheet
   is edited by hand, which is exactly what you'll do.
2. **The user edits the same sheet.** This isn't a database the app owns. You'll
   be typing in it on your phone at the gym while the app holds a stale copy.
3. **Layouts vary per sheet** (established during ingestion design). A writer
   must reproduce *that sheet's* conventions — its column order, date format,
   units, whether sets are rows or columns — not impose its own.

## The approach: append-only, app-owned rows

The app may **only append rows it authored**. It never updates or deletes a cell
a human wrote.

Why this and not two-way:

- A bug can destroy at most the app's own rows.
- Conflicts become impossible by construction rather than by careful merging —
  two writers never target the same cell.
- It degrades honestly: if the app is wrong, you see a spurious row and delete
  it. You never silently lose a session.

The cost is real and worth stating: **correcting a typo in an old set has to
happen in Sheets.** That's the trade — the app becomes an easier way to *add*
today's session, not a full editor.

### Identity without row numbers

Append a hidden-ish provenance column (e.g. `liftlog_id`) carrying a UUID the
app generates. Then:

- The app finds its rows by **value**, never by position — immune to inserts,
  sorts and deletions.
- A row without a `liftlog_id` is human-authored and permanently read-only to
  the app.
- Re-running a sync is idempotent: a row whose UUID already exists is skipped,
  so a retry after a network failure can't double-write.

### Before any write

1. **Re-read the target range** and compare a content hash against what was read
   at load. Changed underneath us → abort and re-sync, don't merge.
2. **Snapshot** the sheet (Drive copy, or an append-only local JSONL of prior
   state). Cheap insurance against a bug in the writer itself.
3. **Dry-run**: show exactly which rows will be appended, with their values, and
   require confirmation. Never write as a side effect of another action.

### Scopes

Reading needs `spreadsheets.readonly`. Writing needs `spreadsheets`, which grants
write access to **every** sheet the user owns — there's no per-file write scope.
That's a significant escalation for a feature that only appends rows, and is
another reason to keep v1 read-only and request the narrower scope until writing
is genuinely wanted.

## What v1 must do now to keep this possible

These cost nothing today and are painful to add later:

- **Keep provenance on every ingested set**: `source_sheet`, `source_tab`,
  `source_row`, and the detected column mapping. Already on `WorkSet`.
- **Record the sheet's dialect at ingestion** — date format, unit, decimal
  separator, whether the layout is one-row-per-set or one-column-per-set. A
  writer must reproduce the sheet's conventions, and that information is only
  available while parsing.
- **Never mutate ingested values in place.** Computed fields (estimated 1RM,
  classification) stay separate from what the sheet said, so the app can always
  answer "what did the sheet actually contain?".

## Rejected alternatives

- **Two-way last-write-wins** — the failure mode is silent destruction of
  logged sessions, and the app can't distinguish "user corrected this" from
  "app has a stale copy".
- **App as source of truth, Sheets as export** — contradicts the brief; the
  sheets are the user's system of record and they'll keep editing them directly.
- **Separate app-owned tab** — safer still, but then the data lives in two places
  and the sheet you actually look at is incomplete, which defeats the point.
