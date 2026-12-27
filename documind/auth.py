"""Passwords, session and link tokens, roles, and login rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from collections import defaultdict, deque

# -- roles -----------------------------------------------------------------

ROLES = ("owner", "admin", "reviewer", "viewer")
ROLE_LABELS = {"owner": "Owner", "admin": "Admin", "reviewer": "Reviewer", "viewer": "Viewer"}
ROLE_HELP = {
    "owner": "Everything, including managing admins. Created the workspace.",
    "admin": "Everything except changing the owner: team, routing rules, API keys, deleting documents.",
    "reviewer": "Upload, correct, approve and reject documents; compare and export.",
    "viewer": "Read-only: see documents, queues and reports, and export them.",
}
_RANK = {"viewer": 0, "reviewer": 1, "admin": 2, "owner": 3}


def role_at_least(role: str, minimum: str) -> bool:
    return _RANK.get(role, -1) >= _RANK[minimum]


# -- passwords -------------------------------------------------------------

MIN_PASSWORD = 8
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024, "dklen": 32}


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters for the password."
    if len(password) > 200:
        return "That password is too long."
    if password.isdigit() or password.lower() in {"password", "password1", "12345678", "qwertyui"}:
        return "That password is too easy to guess. Try a short phrase or mix in letters and numbers."
    return None


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), **_SCRYPT)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


# A real hash to compare against when the email is unknown, so timing doesn't reveal which emails exist.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def burn_time(password: str) -> None:
    verify_password(password, _DUMMY_HASH)


# -- tokens ----------------------------------------------------------------


def new_token(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email)) and len(email) <= 254


# -- rate limiting ---------------------------------------------------------


class RateLimiter:
    """Allow at most `limit` events per `window` seconds for each key (kept in memory)."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _trim(self, key: str, now: float) -> deque[float]:
        q = self._events[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._trim(key, time.monotonic())) >= self.limit

    def hit(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._trim(key, now).append(now)
            if len(self._events) > 10000:  # forget idle keys
                for k in [k for k, q in self._events.items() if not q or now - q[-1] > self.window]:
                    del self._events[k]

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)
