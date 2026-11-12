"""Signed identity tokens. Accounts issues them, the gateway verifies them without asking anybody."""
import base64
import hashlib
import hmac
import json
import os
import time


def _mac(body: bytes) -> bytes:
    return hmac.new(os.environ["KERB_SECRET"].encode(), body, hashlib.sha256).digest()


def sign(subject: str, role: str, hours: float = 12) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"sub": subject, "role": role, "exp": time.time() + hours * 3600}).encode())
    return (body + b"." + base64.urlsafe_b64encode(_mac(body))).decode()


def verify(token: str) -> dict | None:
    try:
        body, mac = token.encode().split(b".")
        if not hmac.compare_digest(base64.urlsafe_b64decode(mac), _mac(body)):
            return None
        claims = json.loads(base64.urlsafe_b64decode(body))
        return claims if claims["exp"] > time.time() else None
    except (ValueError, KeyError, TypeError):
        return None
