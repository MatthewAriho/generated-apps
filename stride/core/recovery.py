"""Recovery on Today: last night's sleep, its resting heart rate, a week of training and how you
feel, each against your own usual. Rules of thumb in words. There's no score, because these can't
be added up to one. What a day's plan looks like made easier is at the end."""
from __future__ import annotations

import re
from datetime import date, timedelta

from . import plan, sessions
from .body import Series, _hm, _mins, _when

LOW = {"tired": "you feel tired", "sore": "you feel sore"}
SLEEP, PULSE = 0.5, 3      # hours and beats: closer to your middle than this is always normal
QUIET = 3                  # days without a night before it's more than a late one


def _hours(m) -> str:
    m = round(m / 5) * 5
    return f"{m} min" if m < 60 else _hm(m / 60)


def training(diary) -> tuple:
    """(minutes in the last seven days, the usual for seven or None, days in a row)."""
    each = [diary.minutes(diary.today - timedelta(days=n)) for n in range(35)]
    before = [sum(each[7 * k:7 * k + 7]) for k in range(1, 5)]
    first = 0 if each[0] else 1
    row = next((n for n in range(first, 35) if not each[n]), 35) - first
    return sum(each[:7]), sum(before) / 4 if sum(x > 0 for x in before) >= 2 else None, row


def _band(s, least):
    u = s.usual()
    return (min(u[0], u[1] - least), max(u[2], u[1] + least)) if u else None


def _row(key, name, value, now=None, band=None) -> dict:
    """The usual is the middle third of the bar."""
    at = None if now is None or not band else round(min(97, max(3, 33.3 + (now - band[0]) / (band[1] - band[0]) * 33.3)), 1)
    return {"key": key, "name": name, "value": value, "at": at}


def _join(parts) -> str:
    text = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return text[:1].upper() + text[1:] + "."


def view(diary, feelings, nights) -> dict | None:
    today, feel = diary.today, feelings.get(diary.today.isoformat())
    sleep, pulse = Series({n["day"]: n["asleep"] for n in nights}), Series({n["day"]: n["pulse"] for n in nights})
    slept, beat = sleep.by.get(today), pulse.by.get(today)
    s_band, p_band = _band(sleep, SLEEP), _band(pulse, PULSE)
    done, usual, row = training(diary)
    if not (nights or done or usual or feel):
        return None

    off, fine = [], []
    if slept is not None and s_band:
        gap = _mins(abs(slept - sleep.usual()[1])).replace("about ", "")
        if slept < s_band[0]:
            off.append(f"you slept {gap} less than usual")
        else:
            fine.append(f"you slept {gap} more than usual" if slept > s_band[1] else "you slept about as much as usual")
    if beat is not None and p_band:
        if beat > p_band[1]:
            off.append(f"your resting heart rate is up by {round(beat - pulse.usual()[1])}")
        else:
            fine.append("your resting heart rate is normal")
    if usual and done > 1.2 * usual:
        off.append("you’ve trained much more than usual this week" if done > 1.5 * usual else "you’ve trained more than usual this week")
    if feel in LOW:
        off.append(LOW[feel])

    rows = []
    if nights:
        rows.append(_row("sleep", "Sleep last night", _hm(slept) if slept is not None else "Nothing yet", slept, s_band))
        if pulse.days:
            rows.append(_row("pulse", "Resting heart rate", f"{round(beat)} bpm" if beat is not None else "Nothing yet", beat, p_band))
    if done or usual:
        rows.append(_row("", "Training, last 7 days", _hours(done) if done else "None", done, (.8 * usual, 1.2 * usual) if usual else None))

    level, more = "", []
    if feel == "unwell":
        level, title, text = "rest", "Rest today", "You’re unwell. It’s fine to skip what’s planned."
    elif len(off) > 1:
        level, title, text = "easier", "Take it easier today", _join(off)
    elif nights and slept is None:
        gone = (today - sleep.last).days
        title = "Waiting for last night" if gone <= QUIET else "No sleep lately"
        text = "Your sleep comes in after your watch has synced with your phone." if gone <= QUIET else f"The last night to come in was {_when(sleep.last, today)}. Open Life Dashboard and tap Sync Now."
        more = [_join(off)] if off else []
    elif nights and not s_band:
        title, text = "Too early to compare", _join(off) if off else "After about three weeks of nights, this says how you’ve recovered."
    elif nights:
        title, text = ("Mostly recovered", _join(off)) if off else ("Recovered", _join(fine))
    elif usual:
        share = done / usual
        title = "Much more training than usual" if share > 1.5 else "More training than usual" if share > 1.2 else "Less training than usual" if share < .8 else "Your usual amount of training"
        text = f"You usually do about {_hours(usual)} in 7 days." + (f" {_join([LOW[feel]])}" if feel in LOW else "")
    else:
        title, text = "Too early to compare", "After two or three weeks this shows if you’re doing more than usual."
    if level != "rest" and row >= 6:
        more.append(f"That’s {row} days in a row without a rest day.")
    return {"title": title, "text": " ".join([text, *more]), "level": level, "rows": rows, "band": any(r["at"] is not None for r in rows), "phone": not nights}


# ── an easier day ──
HARD = re.compile(r"[x×@]|\b(tempo|threshold|hard|fast|pace|hills?|strides?|intervals?|fartlek|progression|last)\b", re.I)


def hard(item) -> bool:
    if item["kind"] != "run" or item["race"]:
        return False
    timed = plan.timer(item["text"])
    return any(s["kind"] == "fast" for s in timed["steps"]) if timed else bool(HARD.search(item["text"]))


def easy_run(item, pace) -> dict:
    """The same run without its hard parts, about as long."""
    timed, km = plan.timer(item["text"]), plan.distance(item["text"], pace)
    minutes = max(15, 5 * round((sessions.total(timed) if timed else (km or 5) * pace) / 300))
    whole = not timed and re.match(r"^\s*\d+(\.\d+)?\s*km\b", item["text"]) and km
    return {**item, "text": f"{round(km)} km easy" if whole else f"{minutes}' easy", "was": plan.words(item)[0]}


def ease_plan(p, eased, pace) -> dict:
    """The running plan with its eased days in place. What's saved never changes."""
    days = {d for d, e in eased.items() if e.get("run")}
    if not p or not days or not p["start"]:
        return p
    first = date.fromisoformat(p["start"])
    return {**p, "weeks": [[easy_run(i, pace) if (first + timedelta(days=7 * n + i["day"])).isoformat() in days and hard(i) else i for i in w] for n, w in enumerate(p["weeks"])]}


def fewer(exercises) -> list:
    """One set fewer of each: the last one that counts. One set stays one."""
    out = []
    for e in exercises:
        real = [n for n, s in enumerate(e["sets"]) if not s.get("warm")]
        out.append({**e, "sets": [s for n, s in enumerate(e["sets"]) if len(real) < 2 or n != real[-1]]})
    return out


def for_day(exercises, eased, when, i, week) -> list:
    return fewer(exercises) if (eased.get(when.isoformat()) or {}).get("gym") == [i, week] else exercises
