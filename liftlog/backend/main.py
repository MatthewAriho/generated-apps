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
import os
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.analysis import (
    TRACKED_REPS, best_estimated_1rm, classify_exercise, compare_mesocycles,
    mesocycle_breakdown, personal_records, weekly_progression,
)
from core.discovery import discover, is_training_tab
from core.models import WorkSet
from core.onerm import DEFAULT_FORMULA, FORMULAE, RPE_FORMULA, detect_formula, estimate_best
from core.parser import parse_sheet

DATA_PATH = os.getenv("DATA_PATH", os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.join(DATA_PATH, "liftlog_sets.json")



# In-memory working set, persisted to disk so an upload survives a restart.
_sets: List[WorkSet] = []
_meta: Dict[str, Any] = {"sources": [], "imported_at": None}


# ── persistence ─────────────────────────────────────────────────────────────

def _to_dict(s: WorkSet) -> Dict[str, Any]:
    d = dict(s.__dict__)
    d["date"] = s.date.isoformat()
    return d


def _from_dict(d: Dict[str, Any]) -> WorkSet:
    d = dict(d)
    d["date"] = date.fromisoformat(d["date"])
    return WorkSet(**d)


def save() -> None:
    with open(STORE, "w", encoding="utf-8") as fh:
        json.dump({"meta": _meta, "sets": [_to_dict(s) for s in _sets]}, fh)


def load() -> None:
    global _sets, _meta
    try:
        with open(STORE, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
        _sets = [_from_dict(d) for d in raw.get("sets", [])]
        _meta = raw.get("meta", _meta)
    except (OSError, ValueError, TypeError):
        # A corrupt store must not stop the app booting — an empty library is
        # recoverable by re-uploading; a crash loop isn't.
        _sets, _meta = [], {"sources": [], "imported_at": None}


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

@app.post("/api/import")
async def import_workbook(file: UploadFile = File(...), replace: bool = True):
    """Ingest an .xlsx training workbook.

    Returns per-tab detail as well as totals: with layouts this irregular the
    user needs to see what was understood and what was skipped, not just a
    count.
    """
    if not file.filename.lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(400, "Please upload an .xlsx export of your workbook")

    try:
        import openpyxl
    except ImportError:
        raise HTTPException(500, "openpyxl is not installed on the server")

    payload = await file.read()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(payload), data_only=True)
    except Exception as e:  # noqa: BLE001 — surfaced to the user
        raise HTTPException(400, f"Could not read that workbook: {e}")

    global _sets
    if replace:
        _sets = [s for s in _sets if s.source_sheet != file.filename]

    tabs: List[Dict[str, Any]] = []
    imported = 0
    for index, tab in enumerate(wb.sheetnames):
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
            tabs.append({"tab": tab, "status": "unreadable", "notes": layout.notes})
            continue
        report = parse_sheet(grid, layout, tab, file.filename, block_index=index)
        _sets.extend(report.sets)
        imported += len(report.sets)
        tabs.append({
            "tab": tab,
            "status": "imported",
            "weeks": len(layout.weeks),
            "stride": layout.stride,
            "confidence": layout.confidence,
            **report.summary(),
            "notes": layout.notes,
        })
    wb.close()

    if file.filename not in _meta["sources"]:
        _meta["sources"].append(file.filename)
    _meta["imported_at"] = datetime.now().isoformat(timespec="seconds")
    save()

    return {"imported": imported, "total_sets": len(_sets), "tabs": tabs}


@app.delete("/api/data")
def clear_data():
    global _sets, _meta
    _sets, _meta = [], {"sources": [], "imported_at": None}
    save()
    return {"status": "cleared"}


# ── reading ─────────────────────────────────────────────────────────────────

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
    result.sort(key=lambda r: -r["sets"])
    return {"exercises": result}


@app.get("/api/prs")
def prs(exercise: str = Query(...), formula: str = DEFAULT_FORMULA):
    if formula not in FORMULAE:
        raise HTTPException(400, f"Unknown formula {formula!r}")
    records = personal_records(_sets, exercise, formula)
    best = best_estimated_1rm(_sets, exercise, formula)

    def pack(pr):
        return {
            "reps": pr.reps, "weight": pr.weight, "unit": pr.unit,
            "achieved_on": pr.achieved_on.isoformat(),
            "estimated_1rm": pr.estimated_1rm,
            "mesocycle": pr.mesocycle,
            "previous_weight": pr.previous_weight,
            "improvement": pr.improvement,
        }

    return {
        "exercise": exercise,
        "formula": formula,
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
    return {
        "exercise": exercise, "metric": metric, "formula": formula,
        "points": [
            {"week_start": p.week_start.isoformat(), "value": p.value,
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


@app.get("/api/compare")
def compare(exercise: str = Query(...), formula: str = DEFAULT_FORMULA):
    """Which block moved this lift most."""
    rows = compare_mesocycles(_sets, exercise, formula)
    for r in rows:
        r["start"] = r["start"].isoformat()
        r["end"] = r["end"].isoformat()
    return {"exercise": exercise, "blocks": rows}


# ── static frontend ─────────────────────────────────────────────────────────

STATIC_DIR = os.getenv(
    "STATIC_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "static"),
)
if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(path):
        return FileResponse(path)
    return JSONResponse({"status": "ok", "note": "no frontend built"})
