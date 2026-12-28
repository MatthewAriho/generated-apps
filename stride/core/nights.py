"""Sleep and resting heart rate, as the Life Dashboard app sends them from Health Connect
(its docs/webhook.md). A night can come in pieces, days apart and in any order, so the pieces
are kept and the night worked out again whenever one arrives."""
from __future__ import annotations

import math
import re
from bisect import bisect_left
from datetime import datetime, timedelta, timezone

HOUR = 3600
BROKEN = 2 * HOUR      # up for less than this, and it's still the same night
SHORT = 2.0            # hours: less is a nap
WINDOW = 30            # minutes
FEWEST = 3             # heart rates in a window before it counts
ASLEEP = {"sleeping", "light", "deep", "rem"}


def _at(x) -> int:
    """Seconds since 1970. Fractions come with up to nine digits, which Python 3.8 can't read."""
    at = datetime.fromisoformat(re.sub(r"\.\d+", "", str(x)).replace("Z", "+00:00"))
    return int((at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp())


def _clock(at, offset=None) -> str:
    """The time on the wall: where the phone was if it says so, or else where the NAS is."""
    if offset:
        there = datetime.fromisoformat("2000-01-01T00:00:00" + str(offset).replace("Z", "+00:00")).utcoffset()
        return (datetime(1970, 1, 1) + timedelta(seconds=at) + there).isoformat()
    return datetime.fromtimestamp(at).isoformat()


def _sleep(s) -> dict:
    end = _at(s["session_end_time"])
    long = float(s["duration_seconds"])
    if not 0 < long <= 24 * HOUR:
        raise ValueError
    asleep = sum(float(x["duration_seconds"]) for x in s.get("stages") or [] if x["stage"] in ASLEEP) or long
    if not 0 < asleep < math.inf:
        raise ValueError
    where = s.get("metadata") or {}
    start = end - int(long)
    return {"id": str(s.get("uuid") or end), "start": start, "end": end, "asleep": min(asleep, long) / HOUR,
            "bed": _clock(start, where.get("start_zone_offset")), "up": _clock(end, where.get("end_zone_offset"))}


def _beat(h) -> tuple:
    """(minute, heart rate). It's one reading, or the average of a minute or more."""
    bpm = float(h["bpm"] if "bpm" in h else h["avg"])
    if not 25 <= bpm <= 250:
        raise ValueError
    return _at(h["time"] if "time" in h else h["bucket_start"]) // 60, bpm


def read(sent) -> dict:
    """{naps, beats, gone}. One record that makes no sense is left out, and the rest still counts."""
    if not isinstance(sent, dict):
        raise ValueError("That isn’t sleep and heart rate Stride can read.")

    def each(key, turn):
        for x in sent[key] if isinstance(sent.get(key), list) else []:
            try:
                yield turn(x)
            except (KeyError, TypeError, AttributeError, ValueError, OverflowError, OSError):
                pass
    return {"naps": list(each("sleep", _sleep)), "beats": list(each("heart_rate", _beat)),
            "gone": [x for x in each("deleted_records", lambda x: str(x["uuid"]) if x["type"] == "sleep" else None) if x]}


def resting(beats, first, last):
    """The lowest half hour of the night. One low reading on its own is usually a loose watch.
    `beats` is [(minute, heart rate)] in order; first and last are minutes."""
    times = [b[0] for b in beats]
    best = None
    for i in range(bisect_left(times, first), bisect_left(times, last + 1)):
        got = [b for _, b in beats[i:bisect_left(times, min(times[i] + WINDOW, last + 1))]]
        if len(got) >= FEWEST:
            best = min(best or 999, sum(got) / len(got))
    return round(best, 1) if best else None


def work_out(naps, beats) -> list:
    """[{day, start, end, asleep (hours), pulse, from, to}]. A night belongs to the day you woke up on."""
    whole = []
    for n in sorted(naps, key=lambda n: (n["start"], n["end"])):
        last = whole[-1] if whole else None
        if last and n["start"] < last["end"]:      # the same sleep, told twice
            if n["end"] - n["start"] > last["end"] - last["start"]:
                whole[-1] = dict(n)
        elif last and n["start"] - last["end"] < BROKEN:
            last.update(end=n["end"], up=n["up"], asleep=last["asleep"] + n["asleep"])
        else:
            whole.append(dict(n))
    out = {}
    for n in whole:
        day = n["up"][:10]
        if n["asleep"] >= SHORT and (day not in out or n["asleep"] > out[day]["asleep"]):
            out[day] = {"day": day, "start": n["bed"], "end": n["up"], "asleep": round(n["asleep"], 3),
                        "pulse": resting(beats, n["start"] // 60, n["end"] // 60), "from": n["start"], "to": n["end"]}
    return [out[d] for d in sorted(out)]
