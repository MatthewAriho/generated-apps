"""Bookshelf integration (the maintained Readarr fork).

Why it "never fully worked" before: docker-compose ran a Readarr container and
Settings linked to its web UI, but there was NO client — no READARR_API_KEY in
.env, no services/readarr.py, no endpoints. Nothing ever talked to it.

Two things this integration gets right, and both are load-bearing:

1. **API key auto-discovery.** Readarr writes its key to config.xml in its
   config volume, which is bind-mounted under the same DATA_PATH the backend
   already uses. Reading it from there removes the manual copy step that was
   previously missed. Env READARR_API_KEY still wins if set.

2. **In-network base URL.** Both containers share the `bookworm` compose
   network, so the API container must talk to http://readarr:8787. READARR_PORT
   (8788) is the HOST port mapping — using it from inside the network is the
   classic mistake.

The HTTP layer (search/add/queue parsing, X-Api-Key header, profile selection)
was verified against a mock Readarr server; these tests pin the wiring that a
refactor could silently break.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

pytest.importorskip("httpx", reason="httpx needed for the Bookshelf client")

from services import bookshelf as r  # noqa: E402


@pytest.fixture
def fake_config(monkeypatch):
    """A DATA_PATH laid out like the readarr config bind-mount."""
    tmp = tempfile.mkdtemp()
    cfg = Path(tmp) / "bookshelf" / "config"
    cfg.mkdir(parents=True)
    (cfg / "config.xml").write_text(
        "<Config><Port>8787</Port><ApiKey>k" + "0" * 31 + "</ApiKey></Config>"
    )
    monkeypatch.setenv("DATA_PATH", tmp)
    monkeypatch.delenv("BOOKSHELF_API_KEY", raising=False)
    monkeypatch.delenv("READARR_API_KEY", raising=False)
    r._cached_api_key = None
    yield tmp
    r._cached_api_key = None


def test_api_key_auto_discovered_from_config_xml(fake_config):
    """The missing piece that made Readarr never work."""
    assert r.get_api_key() == "k" + "0" * 31
    assert r.is_configured() is True


def test_env_api_key_takes_precedence(fake_config, monkeypatch):
    monkeypatch.setenv("BOOKSHELF_API_KEY", "explicit-key")
    assert r.get_api_key() == "explicit-key"


def test_missing_config_is_not_fatal(monkeypatch):
    """A missing/unreadable config must report 'not configured', never raise."""
    monkeypatch.setenv("DATA_PATH", "/definitely/not/here")
    monkeypatch.delenv("BOOKSHELF_API_KEY", raising=False)
    monkeypatch.delenv("READARR_API_KEY", raising=False)
    r._cached_api_key = None
    assert r.get_api_key() is None
    assert r.is_configured() is False


def test_default_url_is_the_in_network_address(monkeypatch):
    """Must be the container port 8787, NOT the host mapping 8788."""
    monkeypatch.delenv("BOOKSHELF_URL", raising=False)
    monkeypatch.delenv("READARR_URL", raising=False)
    url = r.get_base_url()
    assert url == "http://bookshelf:8787", url
    assert "8788" not in url, (
        "8788 is the HOST port mapping; the API container talks to Readarr over "
        "the compose network on 8787."
    )


def test_url_override_strips_trailing_slash(monkeypatch):
    monkeypatch.setenv("BOOKSHELF_URL", "http://192.168.4.201:8788/")
    assert r.get_base_url() == "http://192.168.4.201:8788"


def test_client_requires_a_key(monkeypatch):
    monkeypatch.setenv("DATA_PATH", "/definitely/not/here")
    monkeypatch.delenv("BOOKSHELF_API_KEY", raising=False)
    monkeypatch.delenv("READARR_API_KEY", raising=False)
    r._cached_api_key = None
    with pytest.raises(RuntimeError, match="API key"):
        r._client()


def test_endpoints_are_registered():
    src = (BACKEND / "routers" / "search.py").read_text()
    for path in ("/bookshelf/status", "/bookshelf/search", "/bookshelf/add", "/bookshelf/queue"):
        assert f'"{path}"' in src, f"missing endpoint {path}"
    assert "bookshelf_configured" in src, (
        "settings/integrations should report readarr_configured so the UI can "
        "distinguish 'not set up' from 'unreachable'."
    )


def test_status_endpoint_does_not_raise_on_failure():
    """Settings must be able to render WHY Readarr is down."""
    src = (BACKEND / "services" / "bookshelf.py").read_text()
    m = re.search(r"async def status\(\).*?(?=\nasync def |\ndef )", src, re.S)
    assert m, "status() not found"
    assert "reachable" in m.group(0) and "error" in m.group(0), (
        "status() must return a reachable/error shape rather than propagating "
        "the exception."
    )


def test_legacy_readarr_routes_still_aliased():
    """A browser on a cached older bundle still calls /readarr/*."""
    src = (BACKEND / "routers" / "search.py").read_text()
    for path in ("/readarr/status", "/readarr/search", "/readarr/add", "/readarr/queue"):
        assert f'"{path}"' in src, f"legacy alias {path} removed too early"


def test_legacy_readarr_env_vars_still_honoured(monkeypatch):
    """Don't break a deployment that still sets the old names."""
    monkeypatch.delenv("BOOKSHELF_URL", raising=False)
    monkeypatch.setenv("READARR_URL", "http://legacy:8787")
    assert r.get_base_url() == "http://legacy:8787"


def test_compose_uses_maintained_fork():
    """Readarr is retired with a dead metadata host — never go back to it."""
    compose = (BACKEND.parent / "docker-compose.yml").read_text()
    assert "ghcr.io/pennydreadful/bookshelf" in compose, "compose no longer runs Bookshelf"
    assert "linuxserver/readarr" not in compose, (
        "Readarr is retired (repo archived 2025-06-27) and api.bookinfo.club "
        "expired — book lookup cannot work. Use the Bookshelf fork."
    )


def test_deploy_removes_orphans():
    """Swapping a compose service leaves the old container holding the port."""
    deploy = (BACKEND.parent / "deploy.sh").read_text()
    assert "--remove-orphans" in deploy, (
        "deploy.sh must pass --remove-orphans; otherwise the removed readarr "
        "container keeps running and holds host port 8788, so bookshelf fails "
        "to bind with 'port is already allocated'."
    )


def test_deploy_creates_bind_mount_dirs():
    """Synology's Docker won't auto-create a missing bind-mount source.

    Deploy failed with:
      Error response from daemon: Bind mount failed:
      '.../data/bookshelf/config' does not exist
    because swapping readarr -> bookshelf pointed at a directory nothing had
    created. On many Docker installs the daemon creates it silently; on DSM it
    aborts the whole `up`. deploy.sh must mkdir the volume sources first.
    """
    deploy = (BACKEND.parent / "deploy.sh").read_text()
    assert "mkdir -p" in deploy, "deploy.sh no longer pre-creates data directories"
    assert "bookshelf/config" in deploy, (
        "deploy.sh must ensure data/bookshelf/config exists before compose up, "
        "or Docker on Synology aborts with 'Bind mount failed'."
    )


def test_compose_volume_matches_dir_deploy_creates():
    """The path deploy.sh creates must be the one compose mounts."""
    compose = (BACKEND.parent / "docker-compose.yml").read_text()
    assert "/bookshelf/config:/config" in compose, (
        "compose bookshelf config mount changed; deploy.sh pre-creates "
        "data/bookshelf/config and the two must stay in sync."
    )


def test_api_key_miss_is_not_cached_forever(monkeypatch, tmp_path):
    """A miss must be retried — this was a real outage.

    docker compose starts bookworm-api BEFORE Bookshelf has generated its
    config.xml, so the first key lookup legitimately fails. The old code did
    `_cached_api_key = _api_key_from_config() or ""` and guarded on
    `is None`, so the empty string was cached permanently: the app reported
    "No API key found" forever, even after Bookshelf wrote a perfectly good
    config.xml seconds later. Only successful reads may be cached.
    """
    monkeypatch.delenv("BOOKSHELF_API_KEY", raising=False)
    monkeypatch.delenv("READARR_API_KEY", raising=False)
    monkeypatch.setenv("DATA_PATH", str(tmp_path))
    r._cached_api_key = None

    # 1. Bookshelf hasn't written its config yet.
    assert r.get_api_key() is None
    assert r.is_configured() is False

    # 2. Bookshelf starts and writes config.xml.
    cfg = tmp_path / "bookshelf" / "config"
    cfg.mkdir(parents=True)
    (cfg / "config.xml").write_text("<Config><ApiKey>" + "a" * 32 + "</ApiKey></Config>")

    # 3. It must be picked up WITHOUT restarting the API container.
    assert r.get_api_key() == "a" * 32, (
        "key miss was cached permanently — the app stays broken until the API "
        "container is manually restarted."
    )
    assert r.is_configured() is True


# ── self-hosted metadata (rreading-glasses) ─────────────────────────────────

def _compose():
    return (BACKEND.parent / "docker-compose.yml").read_text()


def test_selfhosted_metadata_services_present():
    """The shared metadata server is unusable; we run our own.

    hardcover.bookinfo.pro answers every search with HTTP 500 wrapping an
    upstream 429 — one Hardcover.app quota shared by every user of the public
    instance. With it broken, Bookshelf cannot look up ANY book, so no book can
    be added and indexers are irrelevant.
    """
    c = _compose()
    assert "blampe/rreading-glasses" in c, "self-hosted metadata service missing"
    assert "postgres" in c, "rreading-glasses requires a PostgreSQL backend"


def test_metadata_service_does_not_collide_with_bookshelf_port():
    """Upstream's compose publishes 8788 — already Bookshelf's host port."""
    import re
    c = _compose()
    host_ports = re.findall(r'^\s*-\s*"\$\{(\w+)(?::-(\d+))?\}:(\d+)"', c, re.M)
    defaults = [d for _, d, _ in host_ports if d]
    assert len(defaults) == len(set(defaults)), (
        f"two services default to the same host port: {defaults}. "
        "rreading-glasses defaults to 8788 upstream, which Bookshelf already uses."
    )


def test_bookshelf_points_at_selfhosted_metadata():
    c = _compose()
    assert "METADATA_URL" in c, "bookshelf not pointed at the self-hosted metadata service"
    assert "rreading-glasses:8788" in c, (
        "must use the IN-NETWORK address (container port 8788), not the host "
        "mapping — the host port is remapped to avoid colliding with Bookshelf."
    )


def test_postgres_not_published_to_host():
    """Publishing 5432 risks clashing with anything else on the NAS."""
    import yaml
    d = yaml.safe_load(_compose())
    db = d["services"]["rreading-glasses-db"]
    assert not db.get("ports"), (
        "rreading-glasses-db should not publish a host port; only "
        "rreading-glasses needs to reach it, over the compose network."
    )


# ── add_book payload shape (found by real 400/500s) ────────────────────────

def test_add_book_resolves_the_author():
    """POST /book 400s without a nested author.foreignAuthorId.

    Book lookups from rreading-glasses return `author: null`, so the author must
    be resolved separately via /author/lookup. Without this the Add button fails
    with a bare "400 Bad Request" (seen on-device).
    """
    src = (BACKEND / "services" / "bookshelf.py").read_text()
    import re as _re
    m = _re.search(r"async def add_book\(.*?\n    async with _client", src, _re.S)
    assert m, "add_book not found"
    body = m.group(0)
    assert "/author/lookup" in body, (
        "add_book must resolve the author; the metadata provider returns "
        "author=null and Readarr rejects the book without a foreignAuthorId."
    )


def test_add_book_synthesises_an_edition():
    """`editions: null` crashes Readarr server-side with an opaque 500.

    ArgumentNullException: Value cannot be null. (Parameter 'source') — the add
    path enumerates editions. The provider never returns any, so one has to be
    constructed from foreignEditionId.
    """
    src = (BACKEND / "services" / "bookshelf.py").read_text()
    assert "foreignEditionId" in src and "editions" in src, (
        "add_book must supply an editions list; a null there is a 500."
    )


def test_add_book_does_not_pull_whole_back_catalogue():
    """Adding an author with monitor=all imported 23 books unintentionally."""
    src = (BACKEND / "services" / "bookshelf.py").read_text()
    assert '"monitorNewItems": "none"' in src or "'monitorNewItems': 'none'" in src, (
        "adding a book should not monitor the author's entire catalogue"
    )


def test_prowlarr_download_translates_opaque_500s():
    """Prowlarr returns a bare 500 for every grab failure.

    The UI showed "Server error '500 Internal Server Error' for url .../search",
    which hid two very different situations:
      * Prowlarr had no download client of its OWN (separate from Bookshelf's)
      * the torrent was already in qBittorrent (duplicate hash rejected)
    The body carries the real message; it must be surfaced.
    """
    src = (BACKEND / "services" / "prowlarr.py").read_text()
    assert "status_code >= 400" in src, "grab failures are not inspected"
    assert "isn't configured" in src, "missing the 'no download client' case"
    assert "failed to add torrent" in src, "missing the duplicate-torrent case"
    assert "already in qBittorrent" in src, (
        "a duplicate grab should say so plainly rather than surfacing a 500"
    )


def test_http_errors_surface_the_response_body():
    """raise_for_status() discards the only useful part of an *arr error.

    Real toasts seen on-device: "Bookshelf error: Client error '400 Bad Request'
    for url 'http://bookshelf:8787/api/v1/book'" — the body actually said
    "'Author. Foreign Author Id' must not be empty". Same pattern hid
    "Query successful, but no results in the configured categories" and
    "Torrent Download client isn't configured yet".
    """
    import ast as _ast
    src = (BACKEND / "services" / "bookshelf.py").read_text()
    assert "_raise_with_detail" in src, "error-detail extraction missing"
    # AST, not text: the docstring legitimately *mentions* raise_for_status.
    calls = [
        n for n in _ast.walk(_ast.parse(src))
        if isinstance(n, _ast.Call)
        and isinstance(n.func, _ast.Attribute)
        and n.func.attr == "raise_for_status"
    ]
    assert not calls, (
        "a request path still calls raise_for_status(), which discards the "
        "response body where *arr puts the actual reason"
    )


def test_duplicate_add_is_reported_in_plain_language():
    """Readarr reports 'already in library' as a SQLite constraint violation."""
    src = (BACKEND / "services" / "bookshelf.py").read_text()
    assert "unique constraint" in src.lower(), "duplicate-add case not handled"
    assert "already in Bookshelf" in src, (
        "a duplicate add should say so, not leak "
        "'UNIQUE constraint failed: Editions.ForeignEditionId'"
    )
