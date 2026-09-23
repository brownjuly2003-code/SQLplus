"""Argon2id password hashing and the shared password policy (SI-09, D5).

Plaintext and hashes are never logged.
"""

from __future__ import annotations

import secrets

import anyio
import anyio.to_thread
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError

# Decision D5 (NIST SP 800-63B-4, single-factor): length is the only rule.
# Python len(), no composition rules, no normalization in v1. One shared
# check: password change (S2b2), reset (S2b3) and temporary passwords (S10).
MIN_PASSWORD_CHARS = 15
MAX_PASSWORD_CHARS = 1024


def violates_password_policy(new_password: str) -> bool:
    return not MIN_PASSWORD_CHARS <= len(new_password) <= MAX_PASSWORD_CHARS


class Passwords:
    """Argon2id seam: production uses library defaults; tests pass a cheaper
    `PasswordHasher` here, never through the environment."""

    def __init__(self, hasher: PasswordHasher | None = None) -> None:
        self.hasher = PasswordHasher() if hasher is None else hasher
        if self.hasher.type is not Type.ID:
            raise ValueError("password hasher must be Argon2id")
        self._dummy_hash: str | None = None

    def hash(self, password: str) -> str:
        return self.hasher.hash(password)

    def verify(self, encoded: str, password: str) -> bool:
        try:
            return self.hasher.verify(encoded, password)
        except (VerificationError, InvalidHashError):
            return False

    def verify_dummy(self, password: str) -> bool:
        """Comparable work for unknown/inactive users; never matches."""
        if self._dummy_hash is None:
            # A fixed per-process hash of an unguessable secret, same
            # parameters as the seam, so it costs what a real verify costs.
            self._dummy_hash = self.hasher.hash(secrets.token_urlsafe(32))
        self.verify(self._dummy_hash, password)
        return False


async def run_argon2(limiter: anyio.CapacityLimiter, func, *args):
    """Run hash/verify in a worker thread bounded by `limiter`."""
    return await anyio.to_thread.run_sync(func, *args, limiter=limiter)
