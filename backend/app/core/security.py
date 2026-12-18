import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import bcrypt
import jwt

from app.core.config import get_settings

BCRYPT_MAX_BYTES = 72
# Hash of a random value, checked for unknown usernames so login takes the same time either way.
_DUMMY_HASH = bcrypt.hashpw(secrets.token_bytes(16), bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), (password_hash or _DUMMY_HASH).encode()) and password_hash is not None
    except ValueError:
        return False


def create_access_token(user_id: int, role: str, token_version: int = 0) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"sub": str(user_id), "role": role, "tv": token_version, "iat": now,
               "exp": now + timedelta(minutes=s.access_token_minutes)}
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


def create_mfa_token(user_id: int) -> str:
    """Short-lived proof that the password step passed; exchanged for an access token with a TOTP code."""
    s = get_settings()
    now = datetime.now(UTC)
    return jwt.encode({"sub": str(user_id), "purpose": "mfa", "iat": now, "exp": now + timedelta(minutes=5)},
                      s.jwt_secret, algorithm=s.jwt_algorithm)


def create_purpose_token(claims: dict, purpose: str, minutes: int) -> str:
    """Short-lived signed token for one purpose (SSO hand-off, OIDC state). Never accepted as an access token."""
    s = get_settings()
    now = datetime.now(UTC)
    return jwt.encode({**claims, "purpose": purpose, "iat": now, "exp": now + timedelta(minutes=minutes)},
                      s.jwt_secret, algorithm=s.jwt_algorithm)


def decode_purpose_token(token: str, purpose: str) -> dict:
    s = get_settings()
    payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    if payload.get("purpose") != purpose:
        raise jwt.InvalidTokenError(f"not a {purpose} token")
    return payload


def decode_access_token(token: str) -> dict:
    s = get_settings()
    payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    if payload.get("purpose"):
        raise jwt.InvalidTokenError("not an access token")
    return payload


def decode_mfa_token(token: str) -> int:
    s = get_settings()
    payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    if payload.get("purpose") != "mfa":
        raise jwt.InvalidTokenError("not an MFA token")
    return int(payload["sub"])


# --- TOTP (RFC 6238, SHA-1, 6 digits, 30 s) -------------------------------------------------------

def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_now(secret: str, at: float | None = None) -> str:
    return _hotp(secret, int((at or time.time()) // 30))


def verify_totp(secret: str, code: str, at: float | None = None) -> bool:
    """Accepts the current step and one step either side, for clock drift."""
    code = (code or "").strip().replace(" ", "")
    if not (len(code) == 6 and code.isdigit()):
        return False
    step = int((at or time.time()) // 30)
    return any(hmac.compare_digest(_hotp(secret, step + d), code) for d in (-1, 0, 1))


def totp_uri(secret: str, username: str, issuer: str = "TraceGuard") -> str:
    return f"otpauth://totp/{quote(issuer)}:{quote(username)}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"
