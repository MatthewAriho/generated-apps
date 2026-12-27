"""Taste model: what you like, and how well a film fits it.

Pure functions over compact "feature" dicts, so it can be tested without a
network. Nothing here is shown in the app; it only decides the order of cards.

A film is described by its directors, writers, cast, genres, TMDB keywords
("slow burn", "heist", "coming of age") and *niches*: small combinations such
as Japan + 1950s or crime + unreliable narrator. Every film you've watched,
saved or passed on adds to or subtracts from the values it carries.
"""

import math
from collections import defaultdict
from datetime import date, datetime

# How much each kind of evidence counts toward a film's score.
WEIGHTS = {"directors": .22, "keywords": .20, "cast": .16, "niches": .14,
           "recs": .14, "genres": .08, "writers": .06}
QUALITY_WEIGHT = .15

# TMDB keywords that describe the release, not the film.
NOISE = {"duringcreditsstinger", "aftercreditsstinger", "sequel", "remake",
         "imax", "3d", "live action", "live action remake"}

W342 = "https://image.tmdb.org/t/p/w342"
W780 = "https://image.tmdb.org/t/p/w780"


# ── features ────────────────────────────────────────────────────────────────

def _pairs(rows, limit):
    return [[r["id"], r["name"]] for r in rows[:limit] if r.get("id") and r.get("name")]


def features_from_tmdb(d):
    """Boil a TMDB details response down to what scoring and the card need."""
    crew = (d.get("credits") or {}).get("crew") or []
    cast = (d.get("credits") or {}).get("cast") or []
    keywords = [k for k in (d.get("keywords") or {}).get("keywords") or []
                if str(k.get("name", "")).lower() not in NOISE]
    return {
        "id": d["id"], "title": d.get("title") or "", "date": d.get("release_date") or "",
        "year": _year(d.get("release_date")), "runtime": d.get("runtime") or 0,
        "overview": d.get("overview") or "", "poster": d.get("poster_path") or "",
        "votes": d.get("vote_count") or 0, "score": d.get("vote_average") or 0,
        "adult": bool(d.get("adult")),
        "genres": _pairs(d.get("genres") or [], 5),
        "keywords": _pairs(keywords, 20),
        "directors": _pairs([c for c in crew if c.get("job") == "Director"], 3),
        "writers": _pairs([c for c in crew if c.get("department") == "Writing"], 3),
        "cast": _pairs(cast, 8),
        "country": ((d.get("production_countries") or [{}])[0] or {}).get("iso_3166_1", ""),
        "recs": [r["id"] for r in (d.get("recommendations") or {}).get("results") or []
                 if r.get("id")],
    }


def features_from_movie(m):
    """Thin features from a library record, for use without TMDB."""
    def one(v):
        return [[str(v).lower(), v]] if v and v not in ("Unknown", "?") else []
    return {"id": m.get("tmdb_id"), "title": m.get("title") or "", "year": m.get("year") or 0,
            "runtime": m.get("runtime") or 0, "votes": 0, "score": m.get("rating") or 0,
            "genres": one(m.get("genre")), "directors": one(m.get("director")),
            "country": {"UK": "GB", "?": ""}.get(m.get("country"), m.get("country") or ""),
            "keywords": [], "writers": [], "cast": [], "recs": []}


def movie_from_features(f, source="tmdb"):
    """The record the app shows, stores and could later download."""
    return {
        "tmdb_id": f["id"], "title": f["title"], "year": f["year"],
        "genre": f["genres"][0][1] if f["genres"] else "",
        "genres": [g[1] for g in f["genres"][:3]],
        "director": f["directors"][0][1] if f["directors"] else "",
        "cast": [c[1] for c in f["cast"][:4]],
        "country": f["country"], "runtime": f["runtime"],
        "rating": round(f["score"], 1), "overview": f.get("overview", ""),
        "poster_url": W342 + f["poster"] if f.get("poster") else "",
        "poster_large": W780 + f["poster"] if f.get("poster") else "",
        "source": source,
    }


def _year(text):
    try:
        return int(str(text or "")[:4])
    except ValueError:
        return 0


def values(f):
    """Yield (kind, value, strength) for everything describing this film."""
    for kind in ("directors", "writers", "genres", "keywords"):
        for vid, _ in f[kind]:
            yield kind, vid, 1.0
    for i, (vid, _) in enumerate(f["cast"]):
        yield "cast", vid, 1 / (1 + .3 * i)       # leads say more than bit parts
    genres = [g[0] for g in f["genres"][:3]]
    decade = (f["year"] // 10 * 10) if f["year"] else None
    if f["country"] and decade:
        yield "niches", (f["country"], decade), 1.0
    for g in genres:
        if f["country"] and f["country"] != "US":
            yield "niches", (f["country"], "g", g), 1.0
        for k, _ in f["keywords"][:12]:
            yield "niches", (g, "k", k), 1.0


# ── evidence ────────────────────────────────────────────────────────────────

def watched_weight(m, today=None):
    """How strongly a watched film says "more like this"."""
    rating = m.get("user_rating")
    if rating:                                    # 0-10; below 5 counts against
        base = max(-1.0, min(2.0, (float(rating) - 5) / 2.5))
    else:
        base = 1.0 if (m.get("view_count") or 1) < 2 else 1.4
    try:
        seen = datetime.strptime(m.get("watched_at") or "", "%Y-%m-%d").date()
        years = max(0, ((today or date.today()) - seen).days / 365)
    except ValueError:
        years = 2
    return base * max(.5, .5 ** (years / 4))      # tastes drift, slowly


DECISION_WEIGHT = {"yes": 1.2, "seen": .4, "no": -.5}
WATCHLIST_WEIGHT = .5


class Profile:
    """Affinity for every value, in roughly -1..1 per kind."""

    def __init__(self, seeds):
        """seeds: iterable of (features, weight)."""
        seeds = [(f, w) for f, w in seeds if w]
        total, count = defaultdict(float), defaultdict(int)
        self.recs = defaultdict(float)
        for f, w in seeds:
            for kind, v, strength in values(f):
                total[kind, v] += w * strength
                count[kind, v] += 1
            if w > 0:
                for i, rid in enumerate(f["recs"][:20]):
                    self.recs[rid] += w / (1 + .1 * i)
        n = max(1, len(seeds))
        raw = defaultdict(dict)
        for (kind, v), t in total.items():
            c = count[kind, v]
            rarity = math.log(1 + n / c)          # "drama" says little, "heist" a lot
            evidence = c / (c + 1.5)              # one film is a hint, not a pattern
            raw[kind][v] = t * rarity * evidence
        self.affinity = {}
        for kind, vals in raw.items():
            top = max(abs(x) for x in vals.values()) or 1
            self.affinity[kind] = {v: x / top for v, x in vals.items()}
        self._rec_top = max(self.recs.values(), default=1) or 1

    def top(self, kind, n):
        vals = self.affinity.get(kind, {})
        return [v for v in sorted(vals, key=vals.get, reverse=True)[:n] if vals[v] > 0]

    def score(self, f):
        parts = defaultdict(list)
        for kind, v, strength in values(f):
            parts[kind].append(self.affinity.get(kind, {}).get(v, 0) * strength)
        s = WEIGHTS["recs"] * self.recs.get(f["id"], 0) / self._rec_top
        for kind, xs in parts.items():
            # A couple of strong links matter; the rest shouldn't dilute them.
            strongest = sorted(xs, key=abs, reverse=True)[:3]
            s += WEIGHTS[kind] * sum(strongest) / (1 if kind == "directors" else 3)
        return s + QUALITY_WEIGHT * quality(f)


def quality(f):
    """Audience score, pulled toward average until enough people voted."""
    votes = f.get("votes") or 0
    return ((f.get("score") or 6.3) * votes + 6.3 * 200) / (votes + 200) / 2 - 3.15


def similarity(a, b):
    """0..1 overlap, used only to keep the deck varied."""
    def ids(f, k):
        return {x[0] for x in f[k]}
    if ids(a, "directors") & ids(b, "directors"):
        return 1.0
    out = 0.0
    for kind, w in (("genres", .5), ("keywords", .3), ("cast", .2)):
        x, y = ids(a, kind), ids(b, kind)
        if x and y:
            out += w * len(x & y) / min(len(x), len(y))
    return out


def arrange(ranked, n, recent=(), variety=.18):
    """Pick n from [(score, features)], avoiding runs of near-identical films."""
    pool, chosen, last = list(ranked[:80]), [], list(recent)[-4:]
    while pool and len(chosen) < n:
        best = max(pool, key=lambda sf: sf[0] - variety * max(
            (similarity(sf[1], x) for x in last), default=0))
        pool.remove(best)
        chosen.append(best[1])
        last = (last + [best[1]])[-4:]
    return chosen
