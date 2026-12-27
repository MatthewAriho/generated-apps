"""Checks each service CineQueue talks to, and says what is wrong in plain words."""

import urllib.error
from concurrent.futures import ThreadPoolExecutor

from .letterboxd_client import LetterboxdClient
from .plex_client import PlexClient
from .qbit_client import QBitClient
from .radarr_client import RadarrClient
from .synology_client import SynologyClient, nas_ip_from_plex_url
from .tmdb_api import TMDB, TMDBError

# What each connection needs before there is anything to check.
NEEDS = {
    "plex": ("plex_url", "plex_token"),
    "letterboxd": ("lb_username",),
    "radarr": ("radarr_url", "radarr_api_key"),
    "qbittorrent": ("qbit_url",),
    "tmdb": ("tmdb_key",),
    "nas": ("plex_url", "dsm_username", "dsm_password"),
}


def _plex(s):
    PlexClient(s["plex_url"], s["plex_token"])._get("/library/sections", timeout=8)


def _letterboxd(s):
    LetterboxdClient(s["lb_username"]).fetch_watchlist(max_pages=1)


def _radarr(s):
    RadarrClient(s["radarr_url"], s["radarr_api_key"])._req(
        "GET", "/api/v3/system/status", timeout=8)


def _qbittorrent(s):
    client = QBitClient(s["qbit_url"], s.get("qbit_username") or "admin",
                        s.get("qbit_password") or "adminadmin")
    if not client.login():
        raise PermissionError


def _tmdb(s):
    TMDB(s["tmdb_key"], timeout=8).get("/configuration")


def _nas(s):
    SynologyClient(nas_ip_from_plex_url(s["plex_url"]), s.get("dsm_port") or "5000",
                   s["dsm_username"], s["dsm_password"])._login()


CHECKS = {"plex": _plex, "letterboxd": _letterboxd, "radarr": _radarr,
          "qbittorrent": _qbittorrent, "tmdb": _tmdb, "nas": _nas}


WEBSITES = {"letterboxd": "Letterboxd", "tmdb": "TMDB"}


def _explain(name, e):
    if name in WEBSITES and not isinstance(e, TMDBError):
        if isinstance(e, urllib.error.HTTPError) and e.code == 404:
            return "No one on Letterboxd has this username."
        return f"{WEBSITES[name]} didn’t answer. Try again later."
    if isinstance(e, TMDBError):
        return str(e)
    if isinstance(e, PermissionError):
        return "It didn’t accept the username or password."
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (401, 403):
            return "It didn’t accept these details."
        if e.code == 404:
            return "Something answered, but not this service. Check the address."
        return f"It answered with an error ({e.code})."
    if isinstance(e, TimeoutError) or "timed out" in str(e).lower():
        return "It didn’t answer in time."
    if isinstance(e, (OSError, ValueError)):
        return "Nothing answered at this address."
    return str(e) or "Something went wrong."


def check(name, settings):
    """{"state": "ok" | "error" | "off", "message": str}"""
    if not all(settings.get(k) for k in NEEDS[name]):
        return {"state": "off", "message": "Not set up"}
    try:
        CHECKS[name](settings)
    except Exception as e:  # noqa: BLE001 — any failure is the answer to the question
        return {"state": "error", "message": _explain(name, e)}
    return {"state": "ok", "message": "Connected"}


def check_all(settings):
    with ThreadPoolExecutor(len(CHECKS)) as pool:
        return dict(zip(CHECKS, pool.map(lambda n: check(n, settings), CHECKS)))
