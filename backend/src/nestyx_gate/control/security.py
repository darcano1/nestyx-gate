"""Passwords, tokens and throttling."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from collections import OrderedDict

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from ..common.errors import GateError

MIN_PASSWORD = 12
_hasher = PasswordHasher()
# One hash uses 64 MiB. Two at a time keeps a login flood from exhausting memory.
_hash_slots = asyncio.Semaphore(2)
_DUMMY = _hasher.hash("nestyx-gate-dummy-password")


def check_password_strength(password: str, username: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise GateError("weak_password", f"Use at least {MIN_PASSWORD} characters.", 422)
    if len(password) > 256:
        raise GateError("weak_password", "The password is too long.", 422)
    if username.lower() in password.lower() or len(set(password)) < 5:
        raise GateError("weak_password", "The password is too easy to guess.", 422)


async def hash_password(password: str) -> str:
    async with _hash_slots:
        return await asyncio.to_thread(_hasher.hash, password)


def hash_password_now(password: str) -> str:
    return _hasher.hash(password)


async def verify_password(stored: str | None, password: str) -> bool:
    """Takes the same time whether or not the account exists."""

    def check() -> bool:
        try:
            return _hasher.verify(stored or _DUMMY, password) and stored is not None
        except (VerificationError, InvalidHashError):
            return False

    async with _hash_slots:
        return await asyncio.to_thread(check)


def digest(value: str) -> str:
    """For random values with full entropy only; never for passwords."""
    return hashlib.sha256(value.encode()).hexdigest()


def new_agent_token() -> tuple[str, str, str]:
    """Returns (token id, token shown once, stored hash)."""
    token_id, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
    token = f"ngt_{token_id}_{secret}"
    return token_id, token, digest(token)


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


class Throttle:
    """Growing lockout after repeated failures. Bounded memory."""

    def __init__(self, free: int = 5, window: float = 900, ceiling: float = 900) -> None:
        self._free, self._window, self._ceiling = free, window, ceiling
        self._failures: OrderedDict[str, tuple[int, float]] = OrderedDict()

    def check(self, *keys: str) -> None:
        now = time.monotonic()
        for key in keys:
            count, last = self._failures.get(key, (0, 0.0))
            if now - last > self._window:
                self._failures.pop(key, None)
                continue
            if count >= self._free:
                wait = min(self._ceiling, 5 * 2 ** (count - self._free)) - (now - last)
                if wait > 0:
                    raise GateError(
                        "too_many_attempts", f"Too many attempts. Try again in {int(wait) + 1} seconds.", 429
                    )

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        for key in keys:
            count, _ = self._failures.pop(key, (0, 0.0))
            self._failures[key] = (count + 1, now)
            while len(self._failures) > 10_000:
                self._failures.popitem(last=False)

    def attempt(self, *keys: str) -> None:
        """Count the attempt before the slow check, so parallel guesses do not slip through."""
        self.check(*keys)
        self.fail(*keys)

    def clear(self, *keys: str) -> None:
        for key in keys:
            self._failures.pop(key, None)


class RateLimiter:
    """Token bucket per key."""

    def __init__(self) -> None:
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def take(self, key: str, per_minute: int) -> None:
        now = time.monotonic()
        level, last = self._buckets.pop(key, (float(per_minute), now))
        level = min(per_minute, level + (now - last) * per_minute / 60)
        allowed = level >= 1
        self._buckets[key] = (level - 1 if allowed else level, now)
        while len(self._buckets) > 10_000:
            self._buckets.popitem(last=False)
        if not allowed:
            raise GateError("rate_limited", "Too many requests. Slow down and try again shortly.", 429)
