"""Django's Argon2 hasher at argon2-cffi's default cost, the cost every contender's login uses."""

from __future__ import annotations

from argon2 import PasswordHasher
from django.contrib.auth.hashers import Argon2PasswordHasher

_DEFAULTS = PasswordHasher()


class BenchArgon2PasswordHasher(Argon2PasswordHasher):
    """Django documents subclassing the hasher to change its cost; these are argon2-cffi's."""

    time_cost = _DEFAULTS.time_cost
    memory_cost = _DEFAULTS.memory_cost
    parallelism = _DEFAULTS.parallelism
