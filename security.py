"""Password hashing, JWT sessions, OAuth state tokens and the auth dependency."""
from __future__ import annotations

import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from passlib.context import CryptContext
from sqlalchemy.orm import Session

import config
from database import get_db
from models import User

_pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
_bearer = HTTPBearer(auto_error=False)
ALGORITHM = "HS256"
BCRYPT_MAX_BYTES = 72


def password_problem(password: str) -> Optional[str]:
    if len(password) < 8:
        return "Password must be at least 8 characters."
    if len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        return "Password must be at most 72 bytes."
    return None


def hash_password(password: str) -> str:
    return _pwd.hash(password)


def verify_password(password: str, hashed: Optional[str]) -> bool:
    if not hashed or len(password.encode("utf-8")) > BCRYPT_MAX_BYTES:
        return False
    try:
        return _pwd.verify(password, hashed)
    except ValueError:
        return False


def create_access_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=config.ACCESS_TOKEN_MINUTES),
        "typ": "access",
    }
    return jwt.encode(payload, config.SECRET_KEY, algorithm=ALGORITHM)


def decode_token(token: str, expected_type: str = "access") -> dict:
    payload = jwt.decode(token, config.SECRET_KEY, algorithms=[ALGORITHM])
    if payload.get("typ") != expected_type:
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def create_oauth_state() -> tuple[str, str]:
    """Return (state_jwt, nonce). The nonce is also stored in a cookie so the
    callback can prove it was started by the same browser."""
    nonce = secrets.token_urlsafe(16)
    payload = {
        "nonce": nonce,
        "typ": "oauth_state",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
    }
    return jwt.encode(payload, config.SECRET_KEY, algorithm=ALGORITHM), nonce


def verify_oauth_state(state: str, cookie_nonce: Optional[str]) -> bool:
    try:
        payload = decode_token(state, "oauth_state")
    except jwt.PyJWTError:
        return False
    nonce = payload.get("nonce")
    return bool(nonce) and bool(cookie_nonce) and secrets.compare_digest(nonce, cookie_nonce)


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None or creds.scheme.lower() != "bearer":
        raise unauthorized
    try:
        payload = decode_token(creds.credentials)
        user_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized
    return user


class LoginLimiter:
    """Tiny in-memory throttle: max failures per key inside a sliding window."""

    def __init__(self, max_failures: int = 6, window_seconds: int = 300):
        self.max_failures = max_failures
        self.window = window_seconds
        self._failures: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        cutoff = time.monotonic() - self.window
        recent = [t for t in self._failures.get(key, []) if t > cutoff]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.max_failures

    def record_failure(self, key: str) -> None:
        self._recent(key)
        self._failures.setdefault(key, []).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


login_limiter = LoginLimiter()
