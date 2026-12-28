"""Sleep and resting heart rate. A phone app sends what the watch recorded; which night it was
and how low the heart rate went is worked out here."""
from __future__ import annotations

import math
from bisect import bisect_left
from datetime import datetime, timedelta

BROKEN = timedelta(hours=2)    # up for less than this, and it's still the same night
SHORT = 2.0                    # hours: less is a nap
WINDOW = timedelta(minutes=30)
FEWEST = 3                     # heart rates in a window before it counts


def _when(x) -> datetime:
    """The time on the clock where the phone was."""
    at = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    return (at.astimezone() if str(x).endswith("Z") else at).replace(tzinfo=None)


def resting(beats, start, end):
    """The lowest half hour of the night. One low reading on its own is usually a loose watch."""
    times = [b[0] for b in beats]
    best = None
    for i in range(bisect_left(times, start), len(beats)):
        if beats[i][0] > end:
            break
        got = [b for _, b in beats[i:bisect_left(times, beats[i][0] + WINDOW)]]
        if len(got) >= FEWEST:
            best = min(best or 999, sum(got) / len(got))
    return round(best, 1) if best else None


def read(body) -> list:
    """[{day, start, end, asleep (hours), pulse}] from {"sleep": [{"start", "end", "asleep" in
    minutes}], "heart": [{"at", "bpm"}]}. A night belongs to the day you woke up on."""
    wrong = ValueError("That isn’t sleep and heart rate Stride can read.")
    try:
        naps = []
        for s in body.get("sleep") or []:
            start, end = _when(s["start"]), _when(s["end"])
            long = (end - start).total_seconds() / 3600
            asleep = float(s["asleep"]) / 60 if s.get("asleep") is not None else long
            if not 0 < long <= 24 or not math.isfinite(asleep) or asleep < 0:
                raise wrong
            naps.append([start, end, min(asleep, long)])
        beats = sorted((_when(h["at"]), float(h["bpm"])) for h in body.get("heart") or [])
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        raise wrong
    beats = [b for b in beats if 25 <= b[1] <= 250]
    whole = []
    for start, end, asleep in sorted(naps):
        if whole and start < whole[-1][1]:   # the same sleep, told twice
            if end - start > whole[-1][1] - whole[-1][0]:
                whole[-1] = [start, end, asleep]
        elif whole and start - whole[-1][1] < BROKEN:
            whole[-1][1], whole[-1][2] = end, whole[-1][2] + asleep
        else:
            whole.append([start, end, asleep])
    out = {}
    for start, end, asleep in whole:
        day = end.date().isoformat()
        if asleep >= SHORT and (day not in out or asleep > out[day]["asleep"]):
            out[day] = {"day": day, "start": start.isoformat(timespec="seconds"), "end": end.isoformat(timespec="seconds"),
                        "asleep": round(asleep, 3), "pulse": resting(beats, start, end)}
    return list(out.values())
