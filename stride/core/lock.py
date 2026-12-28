"""The code in front of your health data. Stride's address is public, so weight and the
rest are only given to devices where the code was typed."""
from __future__ import annotations

import hashlib
import secrets
import threading
import time

COOKIE = "stride-body"
FREE, WAIT = 5, 15 * 60   # five tries, then one each quarter hour: years to get through six digits
DEVICES = 20
_one = threading.Lock()   # so a burst of guesses is counted one by one


class Wrong(Exception):
    pass


def _hash(code, salt) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), bytes.fromhex(salt), 200000).hex()


def _mark(key) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def exists(store) -> bool:
    return bool(store.get("health_code"))


def is_open(store, key) -> bool:
    return bool(key) and exists(store) and _mark(key) in (store.get("health_devices") or [])


def _let_in(store) -> str:
    key = secrets.token_urlsafe(32)
    store.put("health_devices", ((store.get("health_devices") or []) + [_mark(key)])[-DEVICES:])
    return key


def choose(store, code, key="") -> str:
    """Sets the code, or changes it from an open device. Other devices have to type the new one."""
    if len(code) < 6 or len(code) > 200:
        raise Wrong("Use at least 6 numbers or letters.")
    if len(set(code)) < 3 or code in "01234567890" or code in "09876543210" or code.lower() == "stride":
        raise Wrong("That one is too easy to guess. Try another.")
    with _one:
        if exists(store) and not is_open(store, key):
            raise Wrong("There’s a code already. Type that one first.")
        return replace(store, code)


def replace(store, code) -> str:
    salt = secrets.token_hex(16)
    store.put("health_devices", None)
    store.put("health_tries", None)
    store.put("health_code", {"salt": salt, "hash": _hash(code, salt)})
    return _let_in(store)


def unlock(store, code) -> str:
    """The key for this device to keep."""
    with _one:
        kept, tries = store.get("health_code"), store.get("health_tries") or {"wrong": 0, "until": 0}
        if not kept:
            raise Wrong("There’s no code yet. Choose one first.")
        left = min(tries["until"] - time.time(), WAIT)  # however wrong the clock was
        if left > 0:
            raise Wrong(f"Too many tries. Wait {max(1, round(left / 60))} min and try again.")
        if not secrets.compare_digest(_hash(code[:200], kept["salt"]), kept["hash"]):
            wrong = tries["wrong"] + 1
            store.put("health_tries", {"wrong": wrong, "until": time.time() + WAIT if wrong >= FREE else 0})
            raise Wrong("That isn’t the code." if wrong < FREE else "That isn’t the code. Wait 15 min before the next try.")
        store.put("health_tries", None)
        return _let_in(store)


def forget(store, key):
    store.put("health_devices", [d for d in store.get("health_devices") or [] if d != _mark(key)])
