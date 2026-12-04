"""Session-based authentication service.

Implements ``AuthBackend`` and ``CurrentUserProvider`` protocols using
Starlette's ``SessionMiddleware``-backed cookie sessions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import noload
from sqlmodel import select

from hyperadmin.auth.backend import (
    averify_dummy_password,
    averify_password,
    is_password_usable,
)
from hyperadmin.auth.models import User
from hyperadmin.core.adapters import open_session, require_engine_or_session_factory

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager

    from sqlalchemy.ext.asyncio import AsyncEngine

    from hyperadmin.core.adapters import AsyncSessionLike, SessionFactory


class SessionAuthBackend:
    """Cookie-session authentication backed by an async engine or session factory."""

    def __init__(
        self, engine: AsyncEngine | None = None, *, session_factory: SessionFactory | None = None
    ) -> None:
        require_engine_or_session_factory("SessionAuthBackend", engine, session_factory)
        self.engine = engine
        self.session_factory = session_factory

    def _session(self) -> AbstractAsyncContextManager[AsyncSessionLike]:
        """Open a session from whichever of ``engine`` / ``session_factory`` was given."""
        return open_session(self.engine, self.session_factory)

    async def authenticate(self, username: str, password: str) -> User | None:
        """Return the user if credentials are valid, else ``None``.

        The Argon2 check runs in a worker thread after the database session is
        closed, so it neither blocks the event loop nor holds a pooled
        connection. An unknown, inactive or password-less user still costs one
        hash check, so response time does not reveal which usernames exist.
        """
        async with self._session() as session:
            stmt = select(User).where(User.username == username)
            user = (await session.execute(stmt)).scalar_one_or_none()
        if user is None or not user.is_active or not is_password_usable(user.password_hash):
            await averify_dummy_password(password)
            return None
        if not await averify_password(password, user.password_hash):
            return None
        return user

    async def login(self, request: Any, user: User) -> None:
        """Start a fresh session holding only the user ID.

        Pre-login state (a stale partial-auth marker, OTP records, or keys
        planted in the cookie) is dropped, so a privilege change never
        carries it into the authenticated session.
        """
        request.session.clear()
        request.session["user_id"] = user.id

    async def logout(self, request: Any) -> None:
        """Clear the whole session, not just the user ID."""
        request.session.clear()

    async def get_current_user(self, request: Any) -> User | None:
        """Resolve the current user from the session, or ``None``."""
        user_id = request.session.get("user_id")
        if user_id is None:
            return None
        async with self._session() as session:
            # The per-request auth load needs only the user row. ``noload`` skips the
            # model's ``lazy="selectin"`` group/permission queries (3 SELECTs -> 1);
            # permissions are resolved by id in ``ModelPermissionChecker``.
            stmt = (
                select(User)
                .where(User.id == user_id)
                .options(noload(User.user_groups), noload(User.user_permissions))  # type: ignore[arg-type]
            )
            return (await session.execute(stmt)).scalar_one_or_none()
