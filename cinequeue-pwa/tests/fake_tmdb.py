"""A small, self-consistent stand-in for TMDB, swapped in for `TMDB.get`.

Films come in families that share a director, cast, genre and keywords, so a
test can ask "after watching family A, does family A get suggested?".
"""
GENRES = {18: "Drama", 80: "Crime", 35: "Comedy", 27: "Horror", 878: "Science Fiction"}
FAMILIES = [  # genre, country, decade
    (80, "KR", 2000), (35, "US", 1990), (27, "US", 1980), (18, "JP", 1950), (878, "US", 2010)]
PER_FAMILY = 24
FILMS = {}
for f, (genre, country, decade) in enumerate(FAMILIES):
    for i in range(PER_FAMILY):
        fid = (f + 1) * 1000 + i
        FILMS[fid] = {
            "id": fid, "title": f"Film {chr(65 + f)}{i}", "release_date": f"{decade + i % 10}-05-01",
            "runtime": 90 + i, "overview": "A story.", "poster_path": f"/p{fid}.jpg",
            "vote_count": 2000, "vote_average": 7.0, "adult": False,
            "genres": [{"id": genre, "name": GENRES[genre]}],
            "keywords": {"keywords": [{"id": f * 10 + k, "name": f"kw{f}{k}"} for k in range(3)]},
            "credits": {
                "crew": [{"id": 9000 + f * 10 + i % 4, "name": f"Dir {f}{i % 4}", "job": "Director",
                          "department": "Directing"}],
                "cast": [{"id": 5000 + f * 10 + (i + k) % 6, "name": f"Actor {f}{(i + k) % 6}"}
                         for k in range(3)]},
            "production_countries": [{"iso_3166_1": country}],
            "recommendations": {"results": [
                {"id": (f + 1) * 1000 + (i + d) % PER_FAMILY} for d in (1, 2, 3)]},
        }


def stub(d):
    return {**{k: d[k] for k in ("id", "title", "release_date", "vote_count", "vote_average",
                                 "overview", "poster_path", "adult")},
            "genre_ids": [g["id"] for g in d["genres"]]}


def get(self, path, **p):
    get.calls.append(path)
    if path == "/configuration":
        return {}
    if path == "/search/movie":
        q = p["query"].lower()
        return {"results": [stub(d) for d in FILMS.values() if q in d["title"].lower()
                            and str(p.get("primary_release_year", "")) in d["release_date"][:4]]}
    if path == "/discover/movie":
        def ok(d):
            return ((p.get("with_crew") in (None, d["credits"]["crew"][0]["id"]))
                    and (p.get("with_cast") is None
                         or p["with_cast"] in [c["id"] for c in d["credits"]["cast"]])
                    and (p.get("with_keywords") is None
                         or p["with_keywords"] in [k["id"] for k in d["keywords"]["keywords"]])
                    and (p.get("with_genres") in (None, d["genres"][0]["id"]))
                    and (p.get("with_origin_country")
                         in (None, d["production_countries"][0]["iso_3166_1"])))
        return {"results": [stub(d) for d in FILMS.values() if ok(d)][:20]}
    return FILMS[int(path.split("/")[2])]


get.calls = []


def library_film(fid, **extra):
    d = FILMS[fid]
    return {"title": d["title"], "year": int(d["release_date"][:4]), "genre": d["genres"][0]["name"],
            "director": d["credits"]["crew"][0]["name"], "runtime": d["runtime"], "country": "US",
            "source": "plex", "rating": 7.0, "tmdb_id": fid, "poster_url": "", "watched": False,
            **extra}
