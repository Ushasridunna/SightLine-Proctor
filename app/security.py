from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from fastapi import Header, HTTPException, status

from app.config import settings


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def create_signed_token(payload: dict[str, object], ttl_seconds: int = 86400) -> str:
    body = dict(payload)
    body["exp"] = int(time.time()) + ttl_seconds
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8")
    encoded = _b64encode(raw)
    sig = hmac.new(settings.secret_key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64encode(sig)}"


def verify_signed_token(token: str) -> dict[str, object]:
    if "." not in token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token format")
    encoded, sig_b64 = token.split(".", 1)
    expected_sig = hmac.new(
        settings.secret_key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256
    ).digest()
    try:
        actual_sig = _b64decode(sig_b64)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed token signature") from exc

    if not hmac.compare_digest(expected_sig, actual_sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token signature")

    try:
        payload = json.loads(_b64decode(encoded).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Malformed token payload") from exc

    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")

    return payload


def create_student_token(session_id: str) -> str:
    return create_signed_token({"role": "student", "session_id": session_id}, ttl_seconds=12 * 3600)


def create_proctor_token() -> str:
    return create_signed_token({"role": "proctor"}, ttl_seconds=24 * 3600)


def verify_student_session_access(
    session_id: str,
    x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
) -> dict[str, object]:
    if not x_session_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing X-Session-Token")
    payload = verify_signed_token(x_session_token)
    if payload.get("role") != "student" or payload.get("session_id") != session_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Session token mismatch")
    return payload


def require_proctor_auth(
    authorization: str | None = Header(default=None),
    x_proctor_token: str | None = Header(default=None, alias="X-Proctor-Token"),
) -> dict[str, object]:
    token = x_proctor_token
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Proctor authentication required")
    payload = verify_signed_token(token)
    if payload.get("role") != "proctor":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Proctor role required")
    return payload
