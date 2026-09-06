"""Which Plaid environment does an access token belong to?

A Plaid access token is scoped to a specific (client_id, environment) pair and
is NOT portable across either. There is no migration, no conversion endpoint and
no support ticket that moves an Item between environments — a token minted in
Sandbox simply cannot be used against Production, and vice versa. The only
remedy is to run Link again under the credentials you actually want to use.

That matters here because the token string itself declares its environment:

    access-sandbox-a1b2c3d4-...
    access-development-a1b2c3d4-...
    access-production-a1b2c3d4-...

So a mismatch is detectable locally, with no network call and no credentials.
This exists because the app previously stored the literal string "plaid" in the
`environment` column for every account — a provider name, not an environment —
so nothing could tell a Sandbox connection from a Production one. A stale token
therefore failed at sync time with an opaque Plaid error rather than saying the
one thing the user needs to hear: reconnect, because this link was made against
a different environment.
"""
from __future__ import annotations

from typing import Optional

KNOWN_ENVIRONMENTS = ("sandbox", "development", "production")

# Plaid retired Development for new Items; tokens minted there still parse, but
# nothing new can be created and Production is the only live target.
RETIRED_ENVIRONMENTS = ("development",)


def token_environment(access_token: Optional[str]) -> Optional[str]:
    """Environment a Plaid access token was minted in, or None if unknown.

    Returns None rather than guessing for anything that isn't recognisably a
    Plaid token — including the mock tokens the offline demo mode creates.
    """
    if not access_token:
        return None
    parts = str(access_token).split("-")
    if len(parts) < 3 or parts[0] != "access":
        return None
    return parts[1] if parts[1] in KNOWN_ENVIRONMENTS else None


def describe_mismatch(access_token: Optional[str], server_env: str) -> Optional[str]:
    """Human-readable explanation when a token can't work against `server_env`.

    None when the pairing is fine or undeterminable — callers should treat an
    unknown token as "try it and see", since failing closed on an unrecognised
    format would break demo/mock accounts.
    """
    token_env = token_environment(access_token)
    if token_env is None or not server_env:
        return None
    if token_env == server_env:
        return None
    note = ""
    if token_env in RETIRED_ENVIRONMENTS:
        note = (f" Plaid has also retired the {token_env} environment, so that "
                "link cannot be restored even by pointing the server back at it.")
    return (
        f"This bank connection was created in Plaid's {token_env} environment, "
        f"but the server is configured for {server_env}. Plaid access tokens "
        f"cannot be moved between environments, so this connection has to be "
        f"made again.{note}"
    )
