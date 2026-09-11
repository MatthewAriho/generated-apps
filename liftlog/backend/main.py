"""LiftLog API.

v1 is read-only and file-driven: upload an .xlsx export of a training workbook,
the app discovers each tab's layout, parses it, and serves PRs, progression and
mesocycle breakdowns. Google Sheets sync is designed (AUTH.md) but not built —
proving the parser against real files comes first.

Note for deployment: Tailscale Funnel strips the /liftlog prefix, so routes
here are unprefixed while the browser sees /liftlog/... (see CLAUDE.md).
"""
import io
import json
import logging
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(message)s",
)
log = logging.getLogger("liftlog")

from core.analysis import (
    TRACKED_REPS, best_estimated_1rm, classify_exercise, compare_mesocycles,
    flag_group_regressions, group_volume_by_block, mesocycle_breakdown,
    personal_records, weekly_progression,
)
from core.exercises import PRIMARY_GROUP, PRIMARY_LIFTS, merge_aliases, primary_lift
from core.discovery import discover, is_training_tab
from core.models import WorkSet, convert
from core.onerm import DEFAULT_FORMULA, FORMULAE, RPE_FORMULA, detect_formula, estimate_best
from core.parser import block_number, parse_sheet, resolve_tab_dates

DATA_PATH = os.getenv("DATA_PATH", os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(DATA_PATH, "liftlog_sets.json")



# In-memory working set, persisted to disk so an upload survives a restart.
_sets: List[WorkSet] = []
_meta: Dict[str, Any] = {
    "sources": [], "imported_at": None,
    # Display unit. Pounds by default: both supplied workbooks are written in
    # pounds and that is what the user reads plates in.
    "unit": "lb",
    # Real start date for workbooks whose tabs carry no date (the ES file has
    # none anywhere). Keyed by source filename.
    "anchors": {},
}


# ── persistence ─────────────────────────────────────────────────────────────

def _to_dict(s: WorkSet) -> Dict[str, Any]:
    d = dict(s.__dict__)
    d["date"] = s.date.isoformat()
    return d


def _from_dict(d: Dict[str, Any]) -> WorkSet:
    d = dict(d)
    d["date"] = date.fromisoformat(d["date"])
    return WorkSet(**d)


# Bumped when a change makes previously-parsed sets wrong rather than merely
# out of date. Schema 2: loads are stored in the unit the sheet actually used.
# Before it, pounds were recorded as kilos — and since the app now converts for
# display, serving that data would show 242 lb as 533 lb rather than just
# looking stale. Silently wrong is worse than visibly absent.
STORE_SCHEMA = 2


def save() -> None:
    _meta["schema"] = STORE_SCHEMA
    with open(STORE, "w", encoding="utf-8") as fh:
        json.dump({"meta": _meta, "sets": [_to_dict(s) for s in _sets]}, fh)


def load() -> None:
    global _sets, _meta
    try:
        with open(STORE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        _sets = [_from_dict(d) for d in raw.get("sets", [])]
        _meta = raw.get("meta", _meta)
        if _sets and _meta.get("schema", 1) < STORE_SCHEMA:
            log.warning(
                "store was written by an older version (schema %s): loads were "
                "recorded as kg when the sheets are lb, so every weight would "
                "read ~2.2x too high. Re-import your workbooks.",
                _meta.get("schema", 1))
    except (OSError, ValueError, TypeError):
        # A corrupt store must not stop the app booting — an empty library is
        # recoverable by re-uploading; a crash loop isn't.
        _sets, _meta = [], {"sources": [], "imported_at": None,
                            "unit": "lb", "anchors": {}}


def _unit() -> str:
    return _meta.get("unit") or "lb"


def _parse_day(raw: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(raw)) if raw else None
    except (TypeError, ValueError):
        return None


def _anchor_for(filename: str) -> Optional[date]:
    """User-supplied real start date for a workbook whose tabs carry no dates.

    The ES workbook records no date anywhere — not in a cell, a tab name or the
    block overview — so without this its blocks were laid out from an arbitrary
    epoch, decades away from the dated Macrocycle data.
    """
    return _span_for(filename)[0]


def _span_for(filename: str) -> tuple:
    """(start, end) for an undated workbook. Either may be None.

    Stored as either a bare date string (start only, the original shape) or an
    object with start/end, so existing settings keep working.
    """
    raw = (_meta.get("anchors") or {}).get(filename)
    if isinstance(raw, dict):
        return _parse_day(raw.get("start")), _parse_day(raw.get("end"))
    return _parse_day(raw), None


def _relayout_estimated_dates(filename: str, anchor: Optional[date],
                              end: Optional[date] = None) -> None:
    """Re-space a workbook's undated blocks using their real week counts.

    Parsing can only guess a fixed stride per block, because it sees one tab at
    a time. Once the whole file is in we know how many weeks each block actually
    ran (3 to 5 here, not a uniform 6), so blocks can be laid back-to-back from
    the anchor. Without this the accumulated drift pushed the last ES blocks a
    year past where they belong, straight through the dated Macrocycle history.

    Dates stay flagged estimated: gaps between blocks — deloads, meets, time
    off — are recorded nowhere.
    """
    mine = [s for s in _sets if s.source_sheet == filename and s.date_is_estimated]
    if not mine or not anchor:
        return

    blocks: Dict[str, List[WorkSet]] = {}
    for s in mine:
        blocks.setdefault(s.mesocycle or "", []).append(s)

    def order_key(name: str) -> tuple:
        n = block_number(name)
        # Blocks without a number keep their first-seen position, after the
        # numbered ones, rather than being dropped or sorted alphabetically.
        return (0, n) if n else (1, 0)

    order = sorted(blocks, key=order_key)
    lengths = []
    for name in order:
        weeks = [s.week or 1 for s in blocks[name]]
        lengths.append(max(weeks) - min(weeks) + 1)
    trained = sum(lengths)

    # Weeks within a block are known exactly (they're numbered). The time
    # BETWEEN blocks isn't recorded anywhere — deloads, meets, injuries, time
    # off. Given an end date, spread that unrecorded slack evenly across the
    # gaps so the workbook covers the span the user says it covers, instead of
    # bunching every block against the start and finishing months early.
    gap = 0.0
    if end and len(order) > 1:
        span_weeks = round((end - anchor).days / 7)
        slack = span_weeks - trained
        if slack > 0:
            gap = slack / (len(order) - 1)

    cursor_start = anchor - timedelta(days=anchor.weekday())   # align to Monday
    offset = 0.0
    for i, name in enumerate(order):
        block_start = cursor_start + timedelta(weeks=round(offset))
        entries = blocks[name]
        first_week = min(s.week or 1 for s in entries)
        for s in entries:
            s.date = block_start + timedelta(
                weeks=(s.week or 1) - first_week, days=s.date.weekday())
        offset += lengths[i] + gap
    log.info("dates: re-laid %d undated sets across %d blocks from %s "
             "(%d training weeks, %.1f week gap between blocks)",
             len(mine), len(blocks), anchor.isoformat(), trained, gap)


def _apply_aliases() -> None:
    """Fold alias spellings of the same lift into one name.

    Run after every import because the mapping depends on the whole library:
    "Comp. Bench" and "Competition Bench" only merge once both are present.
    """
    names = [s.exercise for s in _sets]
    mapping = merge_aliases(names)
    merged = sum(1 for raw, canon in mapping.items() if raw != canon)
    if merged:
        log.info("aliases: %d spellings folded into canonical names", merged)
    for s in _sets:
        s.exercise = mapping.get(s.exercise, s.exercise)


def _w(value: Optional[float], unit: Optional[str] = None) -> Optional[float]:
    """Convert an analysis value (always kg) into the user's display unit."""
    if value is None:
        return None
    return round(convert(value, "kg", unit or _unit()), 1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Deliberately lifespan, not @app.on_event("startup"): that decorator is
    # deprecated and silently does nothing on current FastAPI, which meant the
    # store was written but never read back — every restart looked like data
    # loss.
    load()
    yield


app = FastAPI(title="LiftLog", version="0.1.0", lifespan=lifespan)


# ── ingestion ───────────────────────────────────────────────────────────────
#
# Parsing a real workbook takes tens of seconds (the ES file: ~20s to open in
# openpyxl, ~40s to walk 34 tabs — and several times that on the NAS's Celeron).
# This used to run inside `async def` directly in the event loop, which blocked
# EVERY other request for the whole duration: the upload appeared to hang, and
# /api/summary couldn't answer, so the header said "no data yet" while an import
# was in fact grinding away. Both symptoms, one cause.
#
# So an import is now a job: the request returns as soon as the bytes are in,
# the work happens on a worker thread, and the browser polls for progress. That
# also survives a dropped mobile connection — the parse finishes regardless and
# the client can re-attach to the job.

_jobs: Dict[str, Dict[str, Any]] = {}
_jobs_lock = threading.Lock()
_import_lock = threading.Lock()   # one parse at a time; they share _sets
JOB_RETENTION_SECS = 3600


def _job_update(job_id: str, **fields: Any) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(fields)


def _prune_jobs() -> None:
    cutoff = time.time() - JOB_RETENTION_SECS
    with _jobs_lock:
        for jid in [j for j, v in _jobs.items()
                    if v.get("finished_at", v["created_at"]) < cutoff]:
            del _jobs[jid]


def _run_import(job_id: str, filename: str, payload: bytes, replace: bool) -> None:
    """Parse a workbook on a worker thread, reporting progress into the job."""
    global _sets
    started = time.time()
    if not _import_lock.acquire(blocking=False):
        _job_update(job_id, state="error",
                    error="Another import is already running. Try again shortly.",
                    finished_at=time.time())
        log.warning("import %s rejected: another import in progress", job_id)
        return
    try:
        import openpyxl

        log.info("import %s: opening %s (%.1f MB)",
                 job_id, filename, len(payload) / 1e6)
        _job_update(job_id, state="opening",
                    message="Opening workbook (this is the slow part for big files)…")
        try:
            wb = openpyxl.load_workbook(io.BytesIO(payload), data_only=True)
        except Exception as e:  # noqa: BLE001 — surfaced to the user
            log.exception("import %s: could not open workbook", job_id)
            _job_update(job_id, state="error",
                        error=f"Could not read that workbook: {e}",
                        finished_at=time.time())
            return

        names = wb.sheetnames
        # Correct mistyped years before parsing: dates are baked into each set.
        tab_dates = resolve_tab_dates(names)
        for _name, (_d, _note) in tab_dates.items():
            if _note:
                log.warning("import %s: %s", job_id, _note)
        log.info("import %s: opened in %.1fs, %d tabs", job_id,
                 time.time() - started, len(names))
        _job_update(job_id, state="parsing", tabs_total=len(names), tabs_done=0,
                    message=f"Reading {len(names)} tabs…")

        if replace:
            _sets = [s for s in _sets if s.source_sheet != filename]

        tabs: List[Dict[str, Any]] = []
        imported = 0
        for index, tab in enumerate(names):
            _job_update(job_id, current_tab=tab, tabs_done=index,
                        message=f"Tab {index + 1} of {len(names)}: {tab}")
            if not is_training_tab(tab):
                tabs.append({"tab": tab, "status": "skipped",
                             "reason": "reference or summary tab"})
                continue
            ws = wb[tab]
            grid = [
                [ws.cell(r, c).value for c in range(1, min(ws.max_column, 80) + 1)]
                for r in range(1, min(ws.max_row, 600) + 1)
            ]
            layout = discover(grid, tab)
            if not layout.usable:
                log.info("import %s: tab %r unreadable — %s", job_id, tab,
                         "; ".join(layout.notes))
                tabs.append({"tab": tab, "status": "unreadable",
                             "notes": layout.notes})
                continue
            anchor = _anchor_for(filename)
            tab_date, tab_note = tab_dates.get(tab, (None, None))
            report = parse_sheet(grid, layout, tab, filename, block_index=index,
                                 anchor=anchor, tab_date=tab_date)
            _sets.extend(report.sets)
            imported += len(report.sets)
            summary = report.summary()
            log.info("import %s: tab %r -> %d sets (%d weeks, stride %s)",
                     job_id, tab, summary["sets"], len(layout.weeks), layout.stride)
            tabs.append({
                "tab": tab, "status": "imported",
                "weeks": len(layout.weeks), "stride": layout.stride,
                "confidence": layout.confidence, **summary,
                "notes": layout.notes + ([tab_note] if tab_note else []),
                "date_corrected": bool(tab_note),
            })
            _job_update(job_id, sets_so_far=imported)
        wb.close()

        _start, _end = _span_for(filename)
        _relayout_estimated_dates(filename, _start, _end)
        _apply_aliases()

        if filename not in _meta["sources"]:
            _meta["sources"].append(filename)
        _meta["imported_at"] = datetime.now().isoformat(timespec="seconds")
        save()

        elapsed = time.time() - started
        log.info("import %s: DONE %s — %d sets from %d tabs in %.1fs",
                 job_id, filename, imported, len(names), elapsed)
        _job_update(
            job_id, state="done", tabs_done=len(names), current_tab=None,
            message=f"Imported {imported} sets in {elapsed:.0f}s",
            finished_at=time.time(),
            result={"imported": imported, "total_sets": len(_sets), "tabs": tabs},
        )
    except Exception as e:  # noqa: BLE001 — a crashed thread must not hang the UI
        log.exception("import %s: unexpected failure", job_id)
        _job_update(job_id, state="error", error=f"{type(e).__name__}: {e}",
                    finished_at=time.time())
    finally:
        _import_lock.release()


@app.post("/api/import", status_code=202)
async def import_workbook(file: UploadFile = File(...), replace: bool = True):
    """Accept a workbook and start parsing it in the background.

    Returns a job id immediately; poll /api/import/{job_id} for progress.
    """
    if not file.filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Please upload an .xlsx export of your workbook")

    payload = await file.read()
    if not payload:
        raise HTTPException(400, "That file was empty")

    _prune_jobs()
    job_id = uuid.uuid4().hex[:12]
    with _jobs_lock:
        _jobs[job_id] = {
            "job_id": job_id, "filename": file.filename,
            "bytes": len(payload), "state": "queued",
            "message": "Queued…", "tabs_total": 0, "tabs_done": 0,
            "sets_so_far": 0, "current_tab": None, "result": None,
            "error": None, "created_at": time.time(),
        }
    log.info("import %s: received %s (%.1f MB)", job_id, file.filename,
             len(payload) / 1e6)

    # A plain thread, not BackgroundTasks: BackgroundTasks would still run the
    # parse before the connection is released on some servers, and we want the
    # 202 on the wire immediately so a phone on LTE stops waiting.
    threading.Thread(target=_run_import, name=f"import-{job_id}",
                     args=(job_id, file.filename, payload, replace),
                     daemon=True).start()
    return {"job_id": job_id, "state": "queued"}


@app.get("/api/import/{job_id}")
def import_status(job_id: str):
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Unknown or expired import job")
        return dict(job)


@app.delete("/api/data")
def clear_data():
    global _sets, _meta
    _sets, _meta = [], {"sources": [], "imported_at": None}
    save()
    return {"status": "cleared"}


# ── reading ─────────────────────────────────────────────────────────────────

@app.get("/api/build")
def build():
    """Identify the running frontend build.

    Taken from app.js's mtime rather than a hand-maintained constant: a version
    someone must remember to bump is wrong exactly when it matters. Lets "did my
    deploy land?" be answered by looking instead of inferred from behaviour.
    """
    stamp, mtime = "unknown", None
    try:
        path = os.path.join(STATIC_DIR, "app.js")
        mtime = os.path.getmtime(path)
        stamp = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        pass
    return {"build": stamp, "mtime": int(mtime) if mtime else None}


@app.get("/api/health")
def health():
    return {"status": "ok", "sets": len(_sets)}


@app.get("/api/summary")
def summary():
    """Library overview for the home screen."""
    exercises: Dict[str, int] = {}
    for s in _sets:
        exercises[s.exercise] = exercises.get(s.exercise, 0) + 1
    mesos = sorted({s.mesocycle for s in _sets if s.mesocycle})
    dated = [s.date for s in _sets if not s.date_is_estimated]

    # If the sheets already carry 1RMs, work out which formula produced them so
    # the app can reproduce rather than contradict those numbers.
    samples = [(s.weight, s.reps, s.provided_1rm) for s in _sets
               if s.provided_1rm and s.weight and s.reps > 1]
    return {
        "sets": len(_sets),
        "exercises": len(exercises),
        "mesocycles": mesos,
        "sources": _meta.get("sources", []),
        "imported_at": _meta.get("imported_at"),
        "date_range": [min(dated).isoformat(), max(dated).isoformat()] if dated else None,
        "top_exercises": sorted(exercises.items(), key=lambda kv: -kv[1])[:25],
        "sheet_1rm_formula": detect_formula(samples) if samples else None,
        "sheet_1rm_samples": len(samples),
        "formulae": sorted(FORMULAE) + [RPE_FORMULA],
        "unit": _unit(),
        "anchors": {src: {"start": (_span_for(src)[0].isoformat()
                                    if _span_for(src)[0] else ""),
                          "end": (_span_for(src)[1].isoformat()
                                  if _span_for(src)[1] else "")}
                    for src in _meta.get("sources", [])},
        "primary_lifts": [n for n in PRIMARY_LIFTS if n in exercises],
        "estimated_dates": sum(1 for s in _sets if s.date_is_estimated),
        "stale_import": bool(_sets and _meta.get("schema", 1) < STORE_SCHEMA),
    }


@app.get("/api/exercises")
def list_exercises():
    out: Dict[str, Dict[str, Any]] = {}
    for s in _sets:
        row = out.setdefault(s.exercise, {
            "exercise": s.exercise,
            "group": classify_exercise(s.exercise),
            "sets": 0, "mesocycles": set(), "last": s.date,
        })
        row["sets"] += 1
        row["mesocycles"].add(s.mesocycle)
        row["last"] = max(row["last"], s.date)
    result = []
    for row in out.values():
        result.append({**row,
                       "mesocycles": len(row["mesocycles"]),
                       "last": row["last"].isoformat()})
    for row in result:
        lift = primary_lift(row["exercise"])
        row["is_primary"] = lift is not None
    # Competition lifts lead the list regardless of set count: they're what the
    # programme is built around, and an accessory outnumbering them on volume
    # shouldn't push them below the fold.
    primary_order = {name: i for i, name in enumerate(PRIMARY_LIFTS)}
    result.sort(key=lambda r: (
        primary_order.get(r["exercise"], len(primary_order)), -r["sets"]))
    return {"exercises": result, "primary": list(PRIMARY_LIFTS)}


@app.get("/api/prs")
def prs(exercise: str = Query(...), formula: str = DEFAULT_FORMULA):
    if formula not in FORMULAE:
        raise HTTPException(400, f"Unknown formula {formula!r}")
    records = personal_records(_sets, exercise, formula)
    best = best_estimated_1rm(_sets, exercise, formula)

    unit = _unit()

    def pack(pr):
        # The analysis layer works in kilos; convert once, here, so every
        # number the client sees is already in the unit it will label.
        improvement = pr.improvement
        return {
            "reps": pr.reps, "weight": _w(pr.weight, unit), "unit": unit,
            "achieved_on": pr.achieved_on.isoformat(),
            "estimated_1rm": _w(pr.estimated_1rm, unit),
            "mesocycle": pr.mesocycle,
            "previous_weight": _w(pr.previous_weight, unit),
            "improvement": _w(improvement, unit) if improvement is not None else None,
        }

    return {
        "exercise": exercise,
        "formula": formula,
        "unit": unit,
        "is_primary": primary_lift(exercise) is not None,
        "records": {str(k): pack(v) for k, v in records.items()},
        "best_estimated_1rm": pack(best) if best else None,
        "tracked_reps": list(TRACKED_REPS),
    }


@app.get("/api/progression")
def progression(
    exercise: str = Query(...),
    formula: str = DEFAULT_FORMULA,
    metric: str = "e1rm",
    carry_forward: bool = True,
):
    if formula not in FORMULAE:
        raise HTTPException(400, f"Unknown formula {formula!r}")
    points = weekly_progression(_sets, exercise, formula, metric, carry_forward)
    unit = _unit()
    return {
        "exercise": exercise, "metric": metric, "formula": formula, "unit": unit,
        "points": [
            {"week_start": p.week_start.isoformat(),
             "value": _w(p.value, unit) if metric != "volume" else _w(p.value, unit),
             "carried": p.carried, "sets": p.set_count, "mesocycle": p.mesocycle}
            for p in points
        ],
    }


@app.get("/api/mesocycles")
def mesocycles():
    names = sorted({s.mesocycle for s in _sets if s.mesocycle})
    out = []
    for name in names:
        b = mesocycle_breakdown(_sets, name)
        out.append({
            "mesocycle": name,
            "start": b.start.isoformat() if b.start else None,
            "end": b.end.isoformat() if b.end else None,
            "total_sets": b.total_sets,
            "working_sets": b.total_working_sets,
            "by_group": b.by_group,
        })
    return {"mesocycles": out}


@app.get("/api/mesocycles/{name}")
def mesocycle_detail(name: str):
    b = mesocycle_breakdown(_sets, name)
    if not b.exercises:
        raise HTTPException(404, f"No sets found for {name!r}")
    return {
        "mesocycle": b.mesocycle,
        "start": b.start.isoformat() if b.start else None,
        "end": b.end.isoformat() if b.end else None,
        "total_sets": b.total_sets,
        "working_sets": b.total_working_sets,
        "by_group": b.by_group,
        "exercises": [e.__dict__ for e in b.exercises],
    }


@app.get("/api/settings")
def get_settings():
    spans = {}
    for src in _meta.get("sources", []):
        start, end = _span_for(src)
        spans[src] = {"start": start.isoformat() if start else "",
                      "end": end.isoformat() if end else ""}
    return {
        "unit": _unit(),
        "anchors": spans,
        "sources": _meta.get("sources", []),
        "units_available": ["lb", "kg"],
    }


@app.put("/api/settings")
def put_settings(payload: Dict[str, Any]):
    """Update display unit and per-workbook start dates.

    Changing an anchor only takes effect on re-import: the dates are baked into
    each set at parse time, and silently leaving stale dates in place while the
    setting claimed otherwise would be worse than asking for the re-upload.
    """
    changed = []
    if "unit" in payload:
        unit = str(payload["unit"]).lower()
        if unit not in ("lb", "kg"):
            raise HTTPException(400, "unit must be 'lb' or 'kg'")
        _meta["unit"] = unit
        changed.append("unit")

    if "anchors" in payload:
        anchors = payload["anchors"] or {}
        if not isinstance(anchors, dict):
            raise HTTPException(400, "anchors must be an object of filename -> date")
        for name, value in anchors.items():
            if value in (None, "", {}):
                _meta.setdefault("anchors", {}).pop(name, None)
                continue
            if isinstance(value, dict):
                start_s, end_s = value.get("start") or "", value.get("end") or ""
            else:
                start_s, end_s = str(value), ""
            for field_name, raw in (("start", start_s), ("end", end_s)):
                if raw and _parse_day(raw) is None:
                    raise HTTPException(
                        400, f"anchors[{name}].{field_name} is not a YYYY-MM-DD date")
            if not start_s:
                _meta.setdefault("anchors", {}).pop(name, None)
                continue
            start_d, end_d = _parse_day(start_s), _parse_day(end_s)
            if start_d and end_d and end_d < start_d:
                raise HTTPException(
                    400, f"anchors[{name}]: end date is before the start date")
            _meta.setdefault("anchors", {})[name] = {"start": start_s, "end": end_s}
        changed.append("anchors")

    save()
    needs_reimport = "anchors" in changed and bool(_sets)
    return {"status": "ok", "changed": changed, "unit": _unit(),
            "anchors": {src: {"start": (_span_for(src)[0].isoformat()
                                    if _span_for(src)[0] else ""),
                          "end": (_span_for(src)[1].isoformat()
                                  if _span_for(src)[1] else "")}
                    for src in _meta.get("sources", [])},
            "reimport_required": needs_reimport}


@app.get("/api/volume")
def volume(formula: str = DEFAULT_FORMULA):
    """Hard sets per muscle group per block, paired with peak strength.

    Pairing is the point: rising set counts against a flat or falling peak is
    the accessory-stagnation signal, and neither series shows it alone.
    """
    if formula not in FORMULAE:
        raise HTTPException(400, f"Unknown formula {formula!r}")
    unit = _unit()
    blocks = group_volume_by_block(_sets, formula)
    out = []
    for b in blocks:
        out.append({
            "mesocycle": b["mesocycle"],
            "start": b["start"].isoformat(),
            "total_sets": b["total_sets"],
            "groups": [
                {**g, "peak_e1rm": _w(g["peak_e1rm"], unit)}
                for g in b["groups"]      # type: ignore[union-attr]
            ],
        })
    flags = [
        {**f,
         "peak_e1rm": _w(f["peak_e1rm"], unit),
         "previous_peak_e1rm": _w(f["previous_peak_e1rm"], unit)}
        for f in flag_group_regressions(_sets, formula)
    ]
    return {"unit": unit, "formula": formula, "blocks": out, "flags": flags}


@app.get("/api/compare")
def compare(exercise: str = Query(...), formula: str = DEFAULT_FORMULA):
    """One lift's history block by block.

    Returned in DATE order, not ranked by gain: this drives a chart, and a
    series sorted by size would draw a meaningless line. The caller can rank a
    copy if it wants "what worked best".
    """
    unit = _unit()
    rows = compare_mesocycles(_sets, exercise, formula)
    # compare_mesocycles works in kilos like the rest of the analysis layer;
    # these were being emitted unconverted, so the numbers disagreed with every
    # other screen.
    for r in rows:
        for key in ("start_e1rm", "end_e1rm", "peak_e1rm", "gain", "total_volume"):
            r[key] = _w(r[key], unit)
        r["start"] = r["start"].isoformat()
        r["end"] = r["end"].isoformat()
    rows.sort(key=lambda r: r["start"])
    best = max(rows, key=lambda r: r["gain"]) if rows else None
    return {
        "exercise": exercise, "unit": unit, "blocks": rows,
        "is_primary": primary_lift(exercise) is not None,
        "best_block": best["mesocycle"] if best else None,
    }


# ── static frontend ─────────────────────────────────────────────────────────

STATIC_DIR = os.getenv(
    "STATIC_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static"),
)
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def revalidate_frontend(request, call_next):
    """Make the browser check whether the app code changed.

    Without this the browser served a cached app.js against a redeployed
    backend, and the mismatch surfaced as "res.tabs is not iterable" — the old
    import handler expecting the response shape the endpoint used to return.
    A stale frontend talking to a new API fails in ways that look like data
    bugs, so it must not be possible.

    `no-cache` means revalidate, not "don't cache": the file is still stored and
    an unchanged one comes back as a 304, so this costs one conditional request
    per asset rather than a re-download.
    """
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith((".js", ".css", ".html")):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.get("/")
def index():
    path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(path):
        return FileResponse(path)
    return JSONResponse({"status": "ok", "note": "no frontend built"})
