"""Incident-scoped access tokens.

There is deliberately no way to browse buildings. A floor plan can only be opened through a
token bound to one live incident and one role, so every view of someone's home is tied to an
emergency call and lands in the audit log. Tokens are HMAC-signed and expire; closing the
incident revokes all of them.

Production deployments should put agency SSO (with MFA) in front of the dispatcher and
responder roles and meet the CJIS Security Policy where law enforcement data is involved.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

TTL = {"dispatcher": 12 * 3600, "responder": 12 * 3600, "caller": 2 * 3600}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class TokenSigner:
    def __init__(self, secret: str | bytes | None = None) -> None:
        if secret is None:
            secret = os.environ.get("CLEARVIEW_SECRET") or secrets.token_hex(32)
        self.secret = secret.encode() if isinstance(secret, str) else secret

    def issue(self, incident_id: str, role: str, name: str, ttl: int | None = None) -> str:
        claims = {"i": incident_id, "r": role, "n": name, "x": int(time.time()) + (ttl or TTL[role]), "j": secrets.token_hex(6)}
        body = _b64(json.dumps(claims, separators=(",", ":")).encode())
        sig = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def verify(self, token: str | None, incident_id: str) -> dict | None:
        if not token or token.count(".") != 1:
            return None
        body, sig = token.split(".")
        expected = _b64(hmac.new(self.secret, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            claims = json.loads(_unb64(body))
        except (ValueError, json.JSONDecodeError):
            return None
        if claims.get("i") != incident_id or claims.get("x", 0) < time.time() or claims.get("r") not in TTL:
            return None
        return claims
