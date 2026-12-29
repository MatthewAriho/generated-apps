"""Notifications to phones: Web Push (RFC 8291 and 8188), signed with VAPID (RFC 8292)."""
from __future__ import annotations

import base64
import json
import os
import struct
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Where Chrome, Samsung Internet, Firefox, Edge and Safari take them. Nowhere else is sent to.
SERVICES = ("fcm.googleapis.com", "push.services.mozilla.com", "notify.windows.com", "push.apple.com", "push.samsungosp.com")
CURVE = ec.SECP256R1()


def b64(raw) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(text) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def allowed(endpoint) -> bool:
    u = urlsplit(endpoint)
    host = u.hostname or ""
    return u.scheme == "https" and u.port in (None, 443) and any(host == s or host.endswith("." + s) for s in SERVICES)


def _point(key) -> bytes:
    return key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _key(store):
    kept = store.get("push_key")
    if not kept:
        kept = format(ec.generate_private_key(CURVE).private_numbers().private_value, "064x")
        store.put("push_key", kept)
    return ec.derive_private_key(int(kept, 16), CURVE)


def public(store) -> str:
    return b64(_point(_key(store).public_key()))


def _hkdf(salt, secret, info, n):
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(secret)


def encrypt(text: bytes, p256dh: bytes, auth: bytes, mine=None, salt=None) -> bytes:
    mine, salt = mine or ec.generate_private_key(CURVE), salt or os.urandom(16)
    them, me = ec.EllipticCurvePublicKey.from_encoded_point(CURVE, p256dh), _point(mine.public_key())
    ikm = _hkdf(auth, mine.exchange(ec.ECDH(), them), b"WebPush: info\0" + p256dh + me, 32)
    key, nonce = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\0", 16), _hkdf(salt, ikm, b"Content-Encoding: nonce\0", 12)
    return salt + struct.pack(">IB", 4096, len(me)) + me + AESGCM(key).encrypt(nonce, text + b"\x02", None)


def _signed(store, endpoint) -> str:
    u, key = urlsplit(endpoint), _key(store)
    # Push services want a way to reach whoever runs this; it needn't be a person's address.
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": "mailto:acorn@localhost.localdomain"}
    body = ".".join(b64(json.dumps(x, separators=(",", ":")).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, claims))
    r, s = decode_dss_signature(key.sign(body.encode(), ec.ECDSA(hashes.SHA256())))
    return f"vapid t={body}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}, k={public(store)}"


def send(store, message: dict) -> int:
    """To every phone that asked. Returns how many took it; forgets the ones that are gone."""
    took = 0
    for p in store.rows("SELECT * FROM phones"):
        if not allowed(p["endpoint"]):
            continue
        try:
            data = encrypt(json.dumps(message, ensure_ascii=False).encode(), unb64(p["p256dh"]), unb64(p["auth"]))
            with urllib.request.urlopen(urllib.request.Request(p["endpoint"], data=data, method="POST", headers={
                    "Authorization": _signed(store, p["endpoint"]), "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                    "TTL": str(3 * 86400), "Urgency": "normal"}), timeout=20):
                took += 1
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                store.run("DELETE FROM phones WHERE endpoint = ?", p["endpoint"])
        except (OSError, ValueError):
            pass
    return took
