"""The ways people write a gym plan, put into the one way gymread knows: a name, then "3×8–12".

"• Leg curl: 3 sets of 10 to 15", "3x12 lateral raise" and "Dips 3 x failure" are all exercises.
Also what a plan says about its weeks: "Week 2: 2–3 reps short. Add a set to rows and Saturday curls"."""
from __future__ import annotations

import re

from . import lifts, muscles
from .plan import day_of

_N = r"\d+(?:\s*(?:[–-]|to)\s*\d+)?"
_MANY = rf"({_N}|AMRAP|(?:to\s+)?(?:failure|fail)|max(?:imum)?)\b"
_KIND = r"(?:(?:hard|working|straight|heavy|light|top|back-?off|total)\s+)?"
SCHEME = re.compile(r"\d+\s*[x×]\s*(?:\d|AMRAP)", re.I)
_CLIMB = r"ascending|ramping|climbing|building(?: up)?|increasing"
_NOT_NAMES = re.compile(r"(week|wk|phase|block|cycle|deload|add|skip|rest|do|if|then|note|total)\b", re.I)
TABLE_NAME = re.compile(r"(exercise|movement|lift)s?( name)?$", re.I)


def bare(line) -> str:
    """Without a bullet or a number in front."""
    return re.sub(r"^\s*(?:[•·▪◦‣●○*]\s*|[–-]\s+|\d{1,2}[.)]\s+(?=[A-Za-z]))", "", line).replace("**", "").strip()


def sets_said(text) -> str:
    """"3 sets of 10 to 12 reps" as "3×10–12"."""
    t = re.sub(rf"(\d+)\s*({_CLIMB})\s+sets?\s*(?:of|x|×)?\s*({_N})(?:\s*reps?\b)?", r"\1×\3 building up", text, flags=re.I)
    t = re.sub(rf"(\d+)\s*{_KIND}sets?\s*(?:of|[x×:]|[–-](?=\s))?\s*{_MANY}", r"\1×\2", t, flags=re.I)
    t = re.sub(rf"(\d+)\s*{_KIND}sets?\s*,\s*({_N})(?=\s*reps?\b)", r"\1×\2", t, flags=re.I)
    t = re.sub(rf"\b({_N})\s*reps?\s*(?:x|×|for)\s*(\d+)(?:\s*sets?\b)?", r"\2×\1", t, flags=re.I)
    t = re.sub(rf"(\d\s*[x×]\s*)(?:to\s+)?(?:failure|fail|max(?:imum)?)\b", r"\1AMRAP", t, flags=re.I)
    return re.sub(r"([x×]\s*\d+)\s*to\s*(\d+)", r"\1–\2", t, flags=re.I)


def exercise(line):
    """(name, sets) when a line is one exercise of a plan, or None."""
    line = sets_said(bare(line))
    since = re.match(r"((?:from|starting(?: in)?) week \d+)\s*[:,–-]?\s*", line, re.I)
    if since:
        line = line[since.end():]
    first = re.match(rf"(\d+\s*[x×]\s*{_MANY}(?:\s*(?:reps?|s|secs?|seconds|min|m)\b)?(?:\s*/\s*(?:side|leg|arm))?)\s+(?:of\s+)?([A-Za-z].*)$", line, re.I)
    if first and not SCHEME.search(first[3]):
        name, sets = first[3], first[1]
    else:
        m = SCHEME.search(line)
        if not m:
            return None
        name, sets = line[:m.start()], line[m.start():]
    name = re.sub(r"\s*[:,–=-]\s*$", "", name.strip()).strip()
    held = re.search(r"\s*[@,]?\s*(\d+(?:\.\d+)?)\s*(kg|lbs?)$", name, re.I)  # "Bench 60 kg 3x8"
    if held:
        name, sets = name[:held.start()], f"{sets} (~{held[1]} {held[2][:2]})"
    if not re.match(r"[A-Za-z0-9°]", name) or not re.search(r"[A-Za-z]{2}", name) or len(name) > 70 or len(name.split()) > 10 or len(sets) > 100:
        return None
    if re.search(r"[.;→!?]\s|[.;!?]$", name) or _NOT_NAMES.match(name) or sets.endswith(".") and len(sets.split()) > 8:
        return None
    return name, sets + (f" ({since[1]})" if since else "")


# ── tables with a column for each thing ──
def _columns(head):
    out = {}
    for i, c in enumerate(head):
        c = c.strip().lower()
        for k, words in (("name", TABLE_NAME), ("both", r"sets?\s*(?:[x×/&]|and|by)\s*reps?"), ("sets", r"(?:working )?sets?$|# ?of sets"), ("reps", r"reps?\b|rep range|time\b"),
                         ("rpe", r"(?:target )?rpe"), ("rir", r"rir|reps? in reserve"), ("load", r"load|weight|kg$|lbs?$"), ("note", r"notes?|comments?|tempo"), ("day", r"day$")):
            if re.match(words, c) and k not in out:
                out[k] = i
                break
    return out


def is_table(head) -> bool:
    """"Exercise | Sets | Reps", with or without anything about effort or weight."""
    c = _columns(head)
    return "name" in c and "sets" in c and "reps" in c


def table_row(head, row):
    """(name, sets, note, day) for a row under such a heading, or None."""
    c = _columns(head)
    cell = lambda k: row[c[k]].strip() if k in c and c[k] < len(row) else ""  # noqa: E731
    sets, reps = cell("sets"), sets_said(f"1×{cell('reps')}")[2:]
    if SCHEME.match(sets):
        text = sets
    else:
        n = re.search(r"\d+$", sets)
        if not cell("name") or not n or not re.match(r"\d|AMRAP", reps, re.I):
            return None
        text = f"{n[0]}×{reps}"
    if re.match(r"\d", cell("rpe")):
        text += f" @ RPE {cell('rpe')}"
    elif re.match(r"\d", cell("rir")):
        text += f", {re.match(_N, cell('rir'))[0]} RIR"
    w = re.match(r"(\d+(?:\.\d+)?)\s*(kg|lbs?)?$", cell("load"), re.I)
    if w:
        unit = w[2] or next((u for u in ("kg", "lb") if u in head[c["load"]].lower()), "")
        text += f" (~{w[1]} {unit[:2]})"
    elif "%" in cell("load"):
        text += f" @ {cell('load')}"
    return cell("name"), text, cell("note"), cell("day")


# ── what a plan says about its weeks ──
def _words(text):
    drop = {"the", "sets", "set", "each"}
    return {re.sub(r"(?<=[a-z]{2})s$", "", re.sub(r"flyes?\b", "fly", w)) for w in re.findall(r"[a-z]+", text.lower())} - drop


def _find(said, days, day):
    """The exercises a few words mean, as [exercise]: the whole name if there's one, else the first with all of them."""
    all_ = [e for d in days if day is None or d["day"] == day for e in d["exercises"]]
    w = _words(said)
    whole = [e for e in all_ if _words(e["name"]) == w]
    return (whole or [e for e in all_ if w and w <= _words(e["name"])])[:1]


def weeks_said(lines, days) -> tuple[list[dict], list[str], int]:
    """(rules, [what couldn't be placed], how many weeks). An extra set goes on its exercise, as "adds": [from which week]."""
    rules, lost, last = [], [], 1
    for line in map(bare, lines):
        long = re.search(r"\b(\d{1,2})[- ]weeks?\b(?=[^.]{0,20}\b(block|plan|program|programme|cycle)\b)", line, re.I)
        if long:
            last = max(last, int(long[1]))
        m = re.match(r"(?:week|wk)s?\s*(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?\s*(?:\([^)]*\)\s*)?[:–-]\s*(.+)$", line, re.I)
        if not m:
            continue
        a, b, text = int(m[1]), int(m[2] or m[1]), m[3]
        rule, known = {"from": a, "to": b}, False
        if re.search(r"deload|half (?:of )?(?:the|your) sets|halve", text, re.I):
            less = re.search(r"(\d+)\s*%\s*(?:less|lighter|off|lower)|(?:drop|cut|reduce|less)[^.]{0,30}?(\d+)\s*%", text, re.I)
            rule.update({"less": int(less[1] or less[2]) / 100} if less else {}, half=bool(re.search(r"half|halve", text, re.I)) or not less)
        main = re.search(r"(?:but |and )?(?:always |keep |stay )?(?:at )?(\d+)(?: reps?)?(?: short| left| RIR)? (?:on|for) (?:the |your )?(?:big|main|heavy) lifts?", text, re.I)
        if main:
            rule["big"] = lifts.effort(f"{main[1]} RIR")
        rule.update(lifts.effort(text.replace(main[0], "") if main else text))
        for said in re.finditer(r"add (?:a|one|an extra|another|1)(?: more)? sets? (?:to|of|on|for) ([^.;]+)", text, re.I):
            for part in re.split(r"\s*(?:,\s*and\s|,|\band\b|&)\s*", said[1]):
                part = re.sub(r"^(?:the|your)\s+", "", part.strip(), flags=re.I)
                day = day_of(part)
                found = _find(re.sub(r"^\w+\s+", "", part) if day is not None else part, days, day)
                for e in found:
                    e.setdefault("adds", []).append(a)
                if part and not found:
                    lost.append(f"Week {a}: a set more of {part}")
                known = known or bool(found)
        for said, w, unit in re.findall(r"([A-Za-z][A-Za-z -]*?)\s+(\d+(?:\.\d+)?)\s*(kg|lbs?)\b", text) if re.search(r"top sets?|start(?:ing)? (?:at|with|weights?)", text, re.I) else []:
            said = re.sub(r"^.*\b(?:are|is|and|at|with)\s+", "", said, flags=re.I)
            mine = [e for d in days for e in d["exercises"] if _words(said) <= _words(e["name"]) and any(s.get("up") == 0 for s in e["sets"])]
            for e in mine[:1]:
                for s in e["sets"]:
                    if "off" not in s and "load" not in s:
                        s.update(load=float(w), unit=unit[:2].lower())
        if len(rule) > 2:
            rules.append(rule)
        if len(rule) > 2 or known:
            last = max(last, b)
    return rules, lost, last


def week_words(p) -> list[dict]:
    """What changes each week, in words, for looking the plan over."""
    out = []
    for w in range(1, p["weeks"] + 1):
        say = []
        for r in p.get("rules", []):
            if r["from"] <= w <= r["to"]:
                say += ["Half the sets"] if r.get("half") else []
                say += [f"{lifts.num(r['less'] * 100)}% less weight"] if r.get("less") else []
                say += [r["effort"]] if r.get("effort") else []
                say += [f"{r['big']['effort']} on the main lifts"] if r.get("big") else []
        more = [e["name"] for d in p["days"] for e in d["exercises"] for a in e.get("adds", []) if a == w]
        new = [e["name"] for d in p["days"] for e in d["exercises"] if e.get("since") == w and w > 1]
        say += [f"one more set of {', '.join(more)}"] if more else []
        say += [f"{', '.join(new)} starts"] if new else []
        if say:
            text = ". ".join(x[:1].upper() + x[1:] for x in say)
            out.append({"week": w, "say": text})
    return out


def is_big(e) -> bool:
    """A main lift: one that builds up to a top set, or a big one done for an exact number of reps."""
    s = e["sets"]
    return any("up" in x for x in s) or bool(s) and muscles.big(e["name"]) and all(x.get("lo") and x["lo"] == x["hi"] <= 6 for x in s)
