"""Password hashing runs off the event loop (st-bench-06).

The Argon2 check of a sign-in, and the Argon2 hash/verify of an email OTP, run
in worker threads behind a dedicated capacity limiter, so a slow hash never
stalls the other requests the same event loop is serving.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import anyio
import anyio.to_thread
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel

from hyperadmin.auth import backend as password_backend
from hyperadmin.auth.backend import (
    PASSWORD_HASH_THREADS,
    ahash_password,
    averify_dummy_password,
    averify_password,
    hash_password,
    make_unusable_password,
)
from hyperadmin.auth.models import User
from hyperadmin.auth.otp import OTP_SESSION_KEY, EmailOTPService
from hyperadmin.auth.session import SessionAuthBackend
from tests.conftest import with_csrf

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from sqlalchemy.ext.asyncio import AsyncEngine

_SECRET = "test-secret-hash-offload"


@pytest.fixture
async def async_engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'offload.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    yield engine
    await engine.dispose()


async def _add_user(engine: AsyncEngine, username: str, **fields: Any) -> User:
    async with AsyncSession(engine) as session:
        user = User(username=username, email=f"{username}@example.com", **fields)
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


@pytest.fixture
async def alice(async_engine: AsyncEngine) -> User:
    return await _add_user(async_engine, "alice", password_hash=hash_password("secret"))


def _build_app(async_engine: AsyncEngine) -> FastAPI:
    from hyperadmin.core.app import Admin
    from hyperadmin.core.registry import site
    from hyperadmin.core.settings import HyperAdminSettings

    site._registry.clear()
    app = FastAPI()
    Admin(
        app,
        engine=async_engine,
        settings=HyperAdminSettings(create_tables=False, secret_key=_SECRET),
        auth_backend=SessionAuthBackend(engine=async_engine),
    ).mount("/admin")
    return app


def _client(app: FastAPI) -> AsyncClient:
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    return with_csrf(client, _SECRET)


_REAL_HASHER = password_backend._ph


def _patch_hasher(monkeypatch: pytest.MonkeyPatch, **methods: Any) -> None:
    """Swap the module's Argon2 hasher for one whose given methods are replaced."""
    stand_in = SimpleNamespace(hash=_REAL_HASHER.hash, verify=_REAL_HASHER.verify)
    for name, method in methods.items():
        setattr(stand_in, name, method)
    monkeypatch.setattr(password_backend, "_ph", stand_in)


class _VerifySpy:
    """Wraps the Argon2 hasher's ``verify`` and records the thread each call ran on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.hashes: list[str] = []
        self.threads: list[int] = []
        real_verify = _REAL_HASHER.verify

        def verify(password_hash: str, password: str) -> bool:
            self.hashes.append(password_hash)
            self.threads.append(threading.get_ident())
            return real_verify(password_hash, password)

        _patch_hasher(monkeypatch, verify=verify)


class TestSignInDoesNotBlockTheLoop:
    @pytest.mark.anyio
    async def test_a_sign_in_does_not_block_other_requests(
        self, async_engine: AsyncEngine, alice: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        Scenario: a sign-in does not block other requests
          Given a password check that stays busy until the test releases it
          And   a sign-in POST that is waiting on that check
          When  another request reaches the same event loop
          Then  it is answered before the password check ends
          And   the sign-in then completes with a redirect to the admin
        """
        # Given
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        real_verify = _REAL_HASHER.verify

        def slow_verify(password_hash: str, password: str) -> bool:
            started.set()
            release.wait(timeout=5)
            finished.set()
            return real_verify(password_hash, password)

        _patch_hasher(monkeypatch, verify=slow_verify)
        app = _build_app(async_engine)
        results: dict[str, Any] = {}

        async with _client(app) as client:

            async def sign_in() -> None:
                results["login"] = await client.post(
                    "/admin/login", data={"username": "alice", "password": "secret"}
                )

            async with anyio.create_task_group() as tg:
                tg.start_soon(sign_in)
                assert await anyio.to_thread.run_sync(started.wait, 5)

                # When
                other = await client.get("/admin/login")

                # Then
                answered_while_checking = not finished.is_set()
                release.set()

        assert other.status_code == 200
        assert answered_while_checking
        assert results["login"].status_code == 302
        assert results["login"].headers["location"] == "/admin/"


class TestFailedSignIns:
    @pytest.mark.anyio
    async def test_a_wrong_password_is_still_rejected(
        self, async_engine: AsyncEngine, alice: User
    ) -> None:
        """
        Scenario: a wrong password is still rejected
          Given a user 'alice' with password 'secret'
          When  POST /admin/login with password 'wrong'
          Then  the login page is shown again with an error
          And   no session is created
        """
        # Given
        app = _build_app(async_engine)
        async with _client(app) as client:
            # When
            response = await client.post(
                "/admin/login", data={"username": "alice", "password": "wrong"}
            )
            # Then
            assert response.status_code == 200
            assert "Invalid username or password." in response.text
            home = await client.get("/admin/", follow_redirects=False)
        assert home.status_code in (302, 303, 307)
        assert "/admin/login" in home.headers["location"]

    @pytest.mark.anyio
    async def test_an_unknown_user_still_costs_a_hash_check(
        self, async_engine: AsyncEngine, alice: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        Scenario: an unknown user still costs a hash check
          Given no user named 'mallory' exists
          When  authenticate('mallory', 'secret') is called
          Then  the result is None
          And   one Argon2 check ran, in a worker thread
        """
        # Given
        spy = _VerifySpy(monkeypatch)
        backend = SessionAuthBackend(engine=async_engine)
        # When
        result = await backend.authenticate("mallory", "secret")
        # Then
        assert result is None
        assert len(spy.hashes) == 1
        assert spy.hashes[0].startswith("$argon2")
        assert spy.threads[0] != threading.get_ident()

    @pytest.mark.anyio
    @pytest.mark.parametrize(
        "fields",
        [
            pytest.param(
                {"password_hash": hash_password("secret"), "is_active": False}, id="inactive"
            ),
            pytest.param({"password_hash": make_unusable_password()}, id="no-password"),
        ],
    )
    async def test_an_unusable_account_still_costs_a_hash_check(
        self, async_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any]
    ) -> None:
        """
        Scenario: an inactive or password-less account still costs a hash check
          Given a user 'bob' who is inactive or has no usable password
          When  authenticate('bob', 'secret') is called
          Then  the result is None
          And   one Argon2 check ran against a real hash
        """
        # Given
        await _add_user(async_engine, "bob", **fields)
        spy = _VerifySpy(monkeypatch)
        # When
        result = await SessionAuthBackend(engine=async_engine).authenticate("bob", "secret")
        # Then
        assert result is None
        assert len(spy.hashes) == 1
        assert spy.hashes[0].startswith("$argon2")

    @pytest.mark.anyio
    async def test_a_right_password_is_checked_in_a_worker_thread(
        self, async_engine: AsyncEngine, alice: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        Scenario: a right password signs in with the check off the loop
          Given a user 'alice' with password 'secret'
          When  authenticate('alice', 'secret') is called
          Then  alice is returned
          And   her own hash was checked once, in a worker thread
        """
        # Given
        spy = _VerifySpy(monkeypatch)
        # When
        user = await SessionAuthBackend(engine=async_engine).authenticate("alice", "secret")
        # Then
        assert user is not None
        assert user.username == "alice"
        assert spy.hashes == [alice.password_hash]
        assert spy.threads[0] != threading.get_ident()


class TestAsyncPasswordHelpers:
    @pytest.mark.anyio
    async def test_async_helpers_match_the_sync_ones(self) -> None:
        """
        Scenario: the async helpers give the same results as the sync ones
          Given a hash made by ahash_password('secret')
          When  it is verified with the right and a wrong password
          Then  averify_password and verify_password agree
          And   averify_dummy_password returns without error
        """
        # Given
        password_hash = await ahash_password("secret")
        # When / Then
        assert await averify_password("secret", password_hash) is True
        assert await averify_password("wrong", password_hash) is False
        assert await averify_password("secret", "not-a-hash") is False
        assert password_backend.verify_password("secret", password_hash) is True
        await averify_dummy_password("secret")

    @pytest.mark.anyio
    async def test_hash_threads_share_one_dedicated_limiter_per_loop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        Scenario: password hashes borrow from their own limiter
          Given a password check that stays busy until the test releases it
          When  the check is running
          Then  it holds one token of a limiter of PASSWORD_HASH_THREADS tokens
          And   the default thread-pool limiter is not that limiter
        """
        # Given
        started, release = threading.Event(), threading.Event()

        def slow_verify(password_hash: str, password: str) -> bool:
            started.set()
            release.wait(timeout=5)
            return False

        _patch_hasher(monkeypatch, verify=slow_verify)
        limiter = password_backend._password_hash_limiter()
        assert password_backend._password_hash_limiter() is limiter

        async with anyio.create_task_group() as tg:
            tg.start_soon(averify_password, "secret", "$argon2id$x")
            # When
            assert await anyio.to_thread.run_sync(started.wait, 5)
            # Then
            borrowed = limiter.borrowed_tokens
            release.set()

        assert borrowed == 1
        assert limiter.total_tokens == PASSWORD_HASH_THREADS
        assert anyio.to_thread.current_default_thread_limiter() is not limiter


class TestEmailOtpHashing:
    @pytest.mark.anyio
    async def test_otp_codes_are_hashed_and_checked_in_a_worker_thread(
        self, alice: User, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        Scenario: the OTP code is hashed and checked off the event loop
          Given an email OTP service
          When  a code is issued and then verified
          Then  the verify succeeds
          And   both Argon2 calls ran in worker threads
        """
        # Given
        threads: list[int] = []
        real_hash, real_verify = _REAL_HASHER.hash, _REAL_HASHER.verify

        def spy_hash(password: str) -> str:
            threads.append(threading.get_ident())
            return real_hash(password)

        def spy_verify(password_hash: str, password: str) -> bool:
            threads.append(threading.get_ident())
            return real_verify(password_hash, password)

        _patch_hasher(monkeypatch, hash=spy_hash, verify=spy_verify)
        sent: list[str] = []

        async def sender(email: str, code: str) -> None:
            sent.append(code)

        service = EmailOTPService(email_sender=sender)
        session: dict[str, Any] = {}

        # When
        await service.generate_and_send(alice, session)
        assert session[OTP_SESSION_KEY]["code_hash"].startswith("$argon2")
        ok = await service.verify(alice, sent[0], session)

        # Then
        assert ok is True
        assert len(threads) == 2
        assert threading.get_ident() not in threads
