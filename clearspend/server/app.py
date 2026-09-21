"""ClearSpend Plaid proxy server.

Keeps Plaid credentials server-side and handles the HTTPS redirect
that Plaid requires (bouncing to clearspend:// deep link).

Environment variables:
    PLAID_CLIENT_ID      -- Plaid client ID
    PLAID_SECRET         -- Plaid secret
    PLAID_ENV            -- sandbox | development | production
    CLEARSPEND_API_KEY   -- shared secret the app sends in X-API-Key header
    PUBLIC_URL           -- public HTTPS URL of this server (e.g. https://supersecretnas.tailc3a431.ts.net)
"""

import json
import os
import secrets
import time
from functools import wraps
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import Flask, abort, jsonify, redirect, request

app = Flask(__name__)

PLAID_ENVS = {
    "sandbox": "https://sandbox.plaid.com",
    "development": "https://development.plaid.com",
    "production": "https://production.plaid.com",
}

DEEP_LINK = "clearspend://plaid-callback"

# In-memory store: session_id -> {link_token, created_at}
# Entries expire after 10 minutes
_sessions = {}
SESSION_TTL = 600

# Webhook-delivered public_tokens queue (Plaid LINK/SESSION_FINISHED)
_pending_tokens: list = []


def _cfg():
    return {
        "client_id": os.environ.get("PLAID_CLIENT_ID", ""),
        "secret": os.environ.get("PLAID_SECRET", ""),
        "env": os.environ.get("PLAID_ENV", "sandbox"),
    }


def _plaid_post(endpoint, payload):
    cfg = _cfg()
    base = PLAID_ENVS.get(cfg["env"], PLAID_ENVS["sandbox"])
    body = json.dumps(payload).encode()
    req = Request(f"{base}{endpoint}", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read())
    except HTTPError as e:
        try:
            err = json.loads(e.read())
        except Exception:
            err = {"error_message": str(e)}
        abort(502, description=err.get("error_message", str(e)))


def _auth():
    return {"client_id": _cfg()["client_id"], "secret": _cfg()["secret"]}


def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        expected = os.environ.get("CLEARSPEND_API_KEY", "")
        if expected and request.headers.get("X-API-Key") != expected:
            abort(401)
        return f(*args, **kwargs)
    return decorated


def _cleanup_sessions():
    now = time.time()
    expired = [k for k, v in _sessions.items() if now - v["created_at"] > SESSION_TTL]
    for k in expired:
        del _sessions[k]


PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")


@app.get("/")
def health():
    return jsonify(status="ok")


@app.post("/api/link-token")
@require_api_key
def link_token():
    _cleanup_sessions()
    server_url = PUBLIC_URL or request.host_url.rstrip("/")

    # Create a session ID to track this link attempt
    session_id = secrets.token_urlsafe(16)
    # redirect_uri must be a fixed URL registered in the Plaid dashboard.
    # session_id is passed as a query param only in completion_redirect_uri.
    oauth_redirect_uri = f"{server_url}/plaid-callback"
    completion_uri = f"{server_url}/plaid-callback?session_id={session_id}"

    payload = {
        **_auth(),
        "user": {"client_user_id": "clearspend_user"},
        "client_name": "ClearSpend",
        "products": ["transactions"],
        "country_codes": ["US", "CA"],
        "language": "en",
        "redirect_uri": oauth_redirect_uri,
        "webhook": f"{server_url}/api/plaid-webhook",
        "hosted_link": {
            "completion_redirect_uri": completion_uri,
            "is_mobile_app": True,
        },
    }
    resp = _plaid_post("/link/token/create", payload)
    link_token_val = resp.get("link_token", "")
    url = resp.get("hosted_link_url", "")
    if not url:
        abort(502, description="No hosted_link_url in Plaid response")

    # Store the link_token for retrieval after callback
    _sessions[session_id] = {
        "link_token": link_token_val,
        "created_at": time.time(),
        "public_token": None,
    }

    return jsonify(url=url, session_id=session_id)


@app.get("/plaid-callback")
def plaid_callback():
    all_params = dict(request.args)
    session_id = request.args.get("session_id", "")
    oauth_state_id = request.args.get("oauth_state_id", "")

    app.logger.info(f"plaid-callback session={session_id} oauth_state={oauth_state_id} params={all_params}")

    if oauth_state_id and not session_id:
        # OAuth re-entry: user's bank redirected back here mid-flow.
        # Forward them back into the Plaid Hosted Link OAuth handler.
        return redirect(
            f"https://secure.plaid.com/oauth/idp_callback?oauth_state_id={oauth_state_id}",
            code=302,
        )

    if session_id and session_id in _sessions:
        _sessions[session_id]["completed"] = True
        _sessions[session_id]["callback_params"] = all_params

    if session_id:
        # Redirect back to app with session_id
        params = urlencode({"session_id": session_id})
        target = f"{DEEP_LINK}?{params}"
        return redirect(target, code=302)

    return "OK", 200


@app.post("/api/plaid-webhook")
def plaid_webhook():
    """Receive Plaid webhook events (no API key — called by Plaid servers)."""
    data = request.get_json(force=True) or {}
    wtype = data.get("webhook_type", "")
    wcode = data.get("webhook_code", "")
    app.logger.info(f"plaid-webhook type={wtype} code={wcode} keys={list(data.keys())}")

    if wtype == "LINK" and wcode == "SESSION_FINISHED":
        for pt in data.get("public_tokens", []):
            _pending_tokens.append(pt)
            app.logger.info(f"plaid-webhook queued public_token {pt[:20]}...")

    return jsonify(status="ok")


@app.post("/api/complete-link")
@require_api_key
def complete_link():
    """Called by app after receiving the deep link callback.
    Retrieves the link_token for this session and exchanges it for an access_token."""
    data = request.get_json(force=True)
    session_id = data.get("session_id", "")
    if not session_id or session_id not in _sessions:
        abort(400, description="Invalid or expired session_id")

    session = _sessions[session_id]

    # Plaid Hosted Link includes public_token in the completion redirect URL.
    # It's stored in callback_params by the /plaid-callback route.
    callback_params = session.get("callback_params", {})
    public_token = callback_params.get("public_token", "")

    app.logger.info(f"complete-link session={session_id} callback_params_keys={list(callback_params.keys())} public_token={'set' if public_token else 'MISSING'}")

    if not public_token:
        # Plaid Hosted Link delivers public_token via LINK/SESSION_FINISHED webhook.
        # Wait up to 12 seconds for the webhook to arrive.
        app.logger.info("complete-link: no public_token in callback_params, waiting for webhook...")
        for attempt in range(6):
            if _pending_tokens:
                public_token = _pending_tokens.pop(0)
                app.logger.info(f"complete-link: got webhook token on attempt {attempt + 1}")
                break
            time.sleep(2)

    if not public_token:
        abort(502, description=f"No public_token available. callback_params keys: {list(callback_params.keys())}")

    # Exchange public_token for access_token
    exchange = _plaid_post("/item/public_token/exchange", {
        **_auth(), "public_token": public_token,
    })
    access_token = exchange.get("access_token", "")
    item_id = exchange.get("item_id", "")

    accounts_resp = _plaid_post("/accounts/get", {
        **_auth(), "access_token": access_token,
    })
    accounts = []
    for a in accounts_resp.get("accounts", []):
        accounts.append({
            "name": a.get("name", "Account"),
            "number": a.get("mask", "****"),
            "type": a.get("type", ""),
            "subtype": a.get("subtype", ""),
        })

    del _sessions[session_id]

    return jsonify(
        success=True,
        access_token=access_token,
        item_id=item_id,
        accounts=accounts,
    )


@app.post("/api/exchange-token")
@require_api_key
def exchange_token():
    data = request.get_json(force=True)
    public_token = data.get("public_token", "")
    if not public_token:
        abort(400, description="public_token required")

    exchange = _plaid_post("/item/public_token/exchange", {
        **_auth(), "public_token": public_token,
    })
    access_token = exchange.get("access_token", "")
    item_id = exchange.get("item_id", "")

    accounts_resp = _plaid_post("/accounts/get", {
        **_auth(), "access_token": access_token,
    })
    accounts = []
    for a in accounts_resp.get("accounts", []):
        accounts.append({
            "name": a.get("name", "Account"),
            "number": a.get("mask", "****"),
            "type": a.get("type", ""),
            "subtype": a.get("subtype", ""),
        })

    return jsonify(
        success=True,
        access_token=access_token,
        item_id=item_id,
        accounts=accounts,
    )


@app.get("/api/config")
@require_api_key
def config():
    """What this server is configured for.

    The app knows its server URL but nothing about which Plaid environment sits
    behind it, so it cannot tell on its own whether a stored token is stale.
    Deliberately exposes no credentials — only the environment name.

    Also reports the EXACT redirect URI this server will send to Plaid. That
    string has to match an entry in the Plaid dashboard character for character,
    and a mismatch fails silently at the end of the Link flow — after the bank
    has authenticated and after Plaid has already created (and counted) the
    Item. Being able to read it off the server beats reconstructing it by hand.
    """
    server_url = PUBLIC_URL or request.host_url.rstrip("/")
    return jsonify(
        environment=_cfg()["env"],
        public_url=PUBLIC_URL,
        redirect_uri=f"{server_url}/plaid-callback",
        webhook_uri=f"{server_url}/api/plaid-webhook",
        public_url_set=bool(PUBLIC_URL),
    )


@app.post("/api/item-remove")
@require_api_key
def item_remove():
    """Revoke an Item at Plaid.

    Deleting the row in the app only makes us forget the connection — the Item
    keeps existing on Plaid's side with a live access token. On a paid plan that
    means it KEEPS BILLING: Plaid charges a monthly subscription per Item "as
    long as a valid access_token exists". This is the only call that stops it.

    (It does not free slots on the Trial plan — that cap is cumulative. This is
    about billing and hygiene, not the 10-Item limit.)

    Idempotent: an Item that is already gone is a success, so a retry after a
    half-failed delete doesn't leave the caller stuck.
    """
    data = request.get_json(force=True) or {}
    access_token = data.get("access_token", "")
    if not access_token:
        abort(400, description="access_token required")

    cfg = _cfg()
    base = PLAID_ENVS.get(cfg["env"], PLAID_ENVS["sandbox"])
    body = json.dumps({**_auth(), "access_token": access_token}).encode()
    req = Request(f"{base}/item/remove", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=20) as resp:
            json.loads(resp.read())
    except HTTPError as e:
        try:
            err = json.loads(e.read())
        except Exception:
            err = {}
        code = err.get("error_code", "")
        if code in ("ITEM_NOT_FOUND", "INVALID_ACCESS_TOKEN"):
            app.logger.info("item-remove: already gone (%s)", code)
            return jsonify(ok=True, already_removed=True, error_code=code)
        app.logger.warning("item-remove failed: %s", code or e)
        return jsonify(ok=False, error_code=code,
                       reason=err.get("error_message", str(e))), 502

    app.logger.info("item-remove: revoked an item in %s", cfg["env"])
    return jsonify(ok=True, already_removed=False)


def _token_environment(access_token):
    """Environment a Plaid access token was minted in ("access-sandbox-...")."""
    parts = str(access_token or "").split("-")
    if len(parts) < 3 or parts[0] != "access":
        return None
    return parts[1] if parts[1] in ("sandbox", "development", "production") else None


@app.post("/api/item-status")
@require_api_key
def item_status():
    """Report whether an access_token still works, and why not if it doesn't.

    A dead Plaid connection otherwise surfaces as an opaque 502 during
    transaction sync, with no indication of the one thing that matters: whether
    reconnecting will help.

    Plaid tokens are scoped to (client_id, environment) and are not portable
    across either — there is no migration endpoint and no support path for
    moving an Item between them. An environment mismatch is therefore terminal,
    and is detectable from the token string alone with no network call.
    """
    data = request.get_json(force=True) or {}
    access_token = data.get("access_token", "")
    if not access_token:
        abort(400, description="access_token required")

    server_env = _cfg()["env"]
    token_env = _token_environment(access_token)

    if token_env and token_env != server_env:
        return jsonify(
            ok=False,
            reconnect_required=True,
            token_environment=token_env,
            server_environment=server_env,
            reason=(f"This connection was created in Plaid's {token_env} "
                    f"environment but the server is running against "
                    f"{server_env}. Access tokens cannot be moved between "
                    f"environments — the bank has to be linked again."),
        )

    # Environment looks right, so ask Plaid whether the Item is still alive.
    # /item/get is the cheapest call that surfaces auth and consent errors.
    base = PLAID_ENVS.get(server_env, PLAID_ENVS["sandbox"])
    body = json.dumps({**_auth(), "access_token": access_token}).encode()
    req = Request(f"{base}/item/get", data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urlopen(req, timeout=20) as resp:
            item = json.loads(resp.read()).get("item", {})
    except HTTPError as e:
        try:
            err = json.loads(e.read())
        except Exception:
            err = {}
        code = err.get("error_code", "")
        # These mean the token will never work again. Anything else may be
        # transient, so don't tell the user to re-link over a blip.
        terminal = code in ("INVALID_ACCESS_TOKEN", "ITEM_NOT_FOUND",
                            "ITEM_NOT_SUPPORTED", "INVALID_API_KEYS")
        app.logger.info("item-status token_env=%s server_env=%s code=%s",
                        token_env, server_env, code)
        return jsonify(
            ok=False,
            reconnect_required=terminal,
            error_code=code,
            token_environment=token_env,
            server_environment=server_env,
            reason=err.get("error_message", str(e)),
        )

    return jsonify(
        ok=True,
        reconnect_required=False,
        item_id=item.get("item_id", ""),
        institution_id=item.get("institution_id", ""),
        consent_expiration_time=item.get("consent_expiration_time"),
        token_environment=token_env,
        server_environment=server_env,
        item_error=item.get("error"),
    )


@app.post("/api/transactions-sync")
@require_api_key
def transactions_sync():
    data = request.get_json(force=True)
    access_token = data.get("access_token", "")
    cursor = data.get("cursor", "")
    if not access_token:
        abort(400, description="access_token required")

    all_added, all_removed = [], []
    current_cursor = cursor
    has_more = True

    while has_more:
        payload = {**_auth(), "access_token": access_token}
        if current_cursor:
            payload["cursor"] = current_cursor
        resp = _plaid_post("/transactions/sync", payload)

        for t in resp.get("added", []):
            cat = t.get("personal_finance_category", {})
            all_added.append({
                "amount": abs(t.get("amount", 0)),
                "type": "expense" if t.get("amount", 0) > 0 else "income",
                "category": cat.get("primary", "Other") if cat else "Other",
                "description": t.get("name", ""),
                "date": t.get("date", ""),
                "plaid_transaction_id": t.get("transaction_id", ""),
            })

        for t in resp.get("removed", []):
            tid = t.get("transaction_id", "")
            if tid:
                all_removed.append(tid)

        current_cursor = resp.get("next_cursor", current_cursor)
        has_more = resp.get("has_more", False)

    return jsonify(
        added=all_added,
        removed=all_removed,
        cursor=current_cursor,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8008, debug=True)
