import secrets
from functools import cache

import anyio.to_thread
from anyio import CapacityLimiter
from anyio.lowlevel import RunVar
from argon2 import PasswordHasher

_ph = PasswordHasher()

#: First character of a ``password_hash`` that no password matches (an Argon2 hash
#: starts with ``$``). Marks users who sign in through an identity provider only.
UNUSABLE_PASSWORD_PREFIX = "!"  # noqa: S105 - a marker, not a password

#: How many password hashes may run in worker threads at once, per event loop.
#: Each Argon2 hash already uses 4 lanes and 64 MiB, so more parallel hashes add
#: no throughput; the cap bounds memory and keeps a burst of sign-ins from taking
#: every token of the default thread pool that other sync work shares.
PASSWORD_HASH_THREADS = 4

_hash_limiter: RunVar[CapacityLimiter] = RunVar("hyperadmin_password_hash_limiter")


def hash_password(password: str) -> str:
    """Hashes a password using Argon2."""
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verifies a password against an Argon2 hash."""
    try:
        return _ph.verify(password_hash, password)
    except Exception:
        return False


def _password_hash_limiter() -> CapacityLimiter:
    """Return this event loop's limiter for password-hash threads (made on first use)."""
    try:
        return _hash_limiter.get()
    except LookupError:
        limiter = CapacityLimiter(PASSWORD_HASH_THREADS)
        _hash_limiter.set(limiter)
        return limiter


async def ahash_password(password: str) -> str:
    """Hash a password like :func:`hash_password`, in a worker thread.

    Argon2 releases the GIL, so the event loop keeps serving other requests
    while the hash is computed.
    """
    return await anyio.to_thread.run_sync(hash_password, password, limiter=_password_hash_limiter())


async def averify_password(password: str, password_hash: str) -> bool:
    """Verify a password like :func:`verify_password`, in a worker thread."""
    return await anyio.to_thread.run_sync(
        verify_password, password, password_hash, limiter=_password_hash_limiter()
    )


@cache
def _dummy_password_hash() -> str:
    """Return a real Argon2 hash of a random secret (made once per process)."""
    return hash_password(secrets.token_urlsafe(32))


def _verify_dummy_password(password: str) -> bool:
    return verify_password(password, _dummy_password_hash())


async def averify_dummy_password(password: str) -> None:
    """Spend one hash check on ``password`` against a random hash, in a worker thread.

    Called when the user is unknown, inactive or has no usable password, so a
    failed sign-in costs the same hash check whether or not the account exists.
    """
    await anyio.to_thread.run_sync(
        _verify_dummy_password, password, limiter=_password_hash_limiter()
    )


def make_unusable_password() -> str:
    """Return a ``password_hash`` value that no password verifies against.

    Used for users created by an OAuth sign-in: ``password_hash`` stays ``NOT NULL``
    (no migration for existing databases) and password login is impossible for them
    until a real password is set. The random tail keeps two such values distinct.
    """
    return UNUSABLE_PASSWORD_PREFIX + secrets.token_urlsafe(32)


def is_password_usable(password_hash: str | None) -> bool:
    """Return ``False`` for an empty hash or one made by :func:`make_unusable_password`."""
    return bool(password_hash) and not str(password_hash).startswith(UNUSABLE_PASSWORD_PREFIX)
