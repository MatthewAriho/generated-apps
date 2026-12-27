"""Runs from a file: Strava's activities.csv, Samsung Health's exercise file, or
any table with a date, a distance and a time."""
from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import datetime

DATES = ("%b %d, %Y, %I:%M:%S %p", "%d %b %Y, %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
         "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y")
SAMSUNG_RUN = "1002"


def _number(v):
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return None


def _seconds(v):
    if re.match(r"^\d+(:\d\d){1,2}$", str(v).strip()):
        total = 0
        for part in str(v).strip().split(":"):
            total = total * 60 + int(part)
        return float(total)
    return _number(v)


def _date(v):
    v = re.sub(r"(Z|[+-]\d\d:?\d\d)$", "", str(v).strip()) if "T" in str(v) else str(v).strip()
    for f in DATES:
        try:
            return datetime.strptime(v, f)
        except ValueError:
            pass
    return None


def read(data: bytes) -> list[dict]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    rows = [r for r in csv.reader(io.StringIO(text)) if r]
    # Samsung puts a line about the file above the headings.
    if len(rows) > 1 and rows[0][0].startswith("com.samsung"):
        rows = rows[1:]
    if not rows:
        raise ValueError("That file is empty.")
    heads = [h.lower().strip().replace("com.samsung.health.exercise.", "").replace("_", " ") for h in rows[0]]
    samsung = "mean heart rate" in heads or "exercise type" in heads

    def col(*names):
        # The first match: Strava has "Distance" twice, in km and then in metres.
        return next((heads.index(n) for n in names if n in heads), None)

    where = {"date": col("activity date", "start time", "date", "start date", "start"),
             "name": col("activity name", "custom name", "name", "title"),
             "kind": col("activity type", "exercise type", "type"),
             "distance": col("distance", "distance (km)", "distance km"),
             "time": col("moving time", "duration", "elapsed time", "time"),
             "heart": col("average heart rate", "mean heart rate", "avg hr", "heart rate"),
             "climb": col("elevation gain", "altitude gain")}
    if None in (where["date"], where["distance"], where["time"]):
        raise ValueError("That file needs columns for date, distance and time.")
    out = []
    for r in rows[1:]:
        def cell(key):
            i = where[key]
            return r[i].strip() if i is not None and i < len(r) else ""
        kind = cell("kind").lower()
        if samsung and kind != SAMSUNG_RUN or not samsung and kind and "run" not in kind:
            continue
        when, dist, secs = _date(cell("date")), _number(cell("distance")), _seconds(cell("time"))
        if not when or not dist or not secs or dist <= 0 or secs <= 0:
            continue
        metres = dist if samsung else dist * 1000
        secs = secs / 1000 if samsung else secs
        start = when.replace(microsecond=0).isoformat()
        out.append({"id": "file-" + hashlib.sha256(f"{start}{metres:.0f}".encode()).hexdigest()[:16], "source": "file",
                    "name": cell("name") or "Run", "start": start, "metres": metres, "seconds": secs,
                    "heart": _number(cell("heart")) or None, "heart_max": None, "climb": _number(cell("climb"))})
    if not out:
        raise ValueError("There are no runs in that file.")
    return out
