"""Fast PBKDF2 hasher for tests only (same algorithm id, fewer iterations). / Yalnızca testler için hızlı PBKDF2."""

from __future__ import annotations

from django.contrib.auth.hashers import PBKDF2PasswordHasher


class FastPBKDF2PasswordHasher(PBKDF2PasswordHasher):
    iterations = 1_000
