"""Starlette-Admin over the shared models, configured from its documentation.

Started by ``run.py`` from the benchmark directory in its own virtualenv
(``envs/starlette_admin.txt``)::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python -m uvicorn apps.starlette_admin_app:app

Starlette-Admin's built-in login page calls ``AuthProvider.login`` and leaves checking the
credentials to the application, and its documentation keeps the signed-in state in Starlette's
``SessionMiddleware``. This app keeps one user in its own table with an Argon2 hash, the same
algorithm and cost HyperAdmin's built-in login uses. Every setting that differs from
Starlette-Admin's defaults is listed in ``apps/CONFIG.md``.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, ClassVar

import anyio.to_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import FastAPI
from models import Movement, Product, Supplier, Warehouse
from sqlalchemy import String, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette_admin.auth import AdminUser, AuthProvider
from starlette_admin.contrib.sqla import Admin, ModelView
from starlette_admin.exceptions import LoginFailed

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.requests import Request
    from starlette.responses import Response

USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")
SECRET = os.environ.get("BENCH_SECRET", "admin-comparison-benchmark-secret")

# SQLAlchemy's default pool (5 + 10 overflow), the same for every contender.
engine = create_async_engine(os.environ["BENCH_DATABASE_URL"])
hasher = PasswordHasher()


class _AuthBase(DeclarativeBase):
    pass


class BenchUser(_AuthBase):
    __tablename__ = "starlette_admin_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))


class PasswordAuth(AuthProvider):
    """The documented provider shape: check the form in ``login``, the session per request."""

    async def login(
        self,
        username: str,
        password: str,
        remember_me: bool,  # noqa: ARG002 - the provider's signature
        request: Request,
    ) -> Response | None:
        async with AsyncSession(engine) as session:
            user = (
                await session.execute(select(BenchUser).where(BenchUser.username == username))
            ).scalar_one_or_none()
        # Off the event loop, as an async application runs a CPU-bound check (apps/CONFIG.md).
        try:
            if user is None:
                raise VerificationError
            await anyio.to_thread.run_sync(hasher.verify, user.password_hash, password)
        except VerificationError:
            raise LoginFailed("Invalid username or password") from None
        request.session.update({"username": user.username})
        return None

    async def logout(self, request: Request) -> Response | None:
        request.session.clear()
        return None

    async def authenticate(self, request: Request) -> AdminUser | None:
        username = request.session.get("username")
        return AdminUser(username=username) if username else None


class ProductView(ModelView):
    fields: ClassVar[list[str]] = [
        "id",
        "sku",
        "name",
        "price",
        "stock",
        "created_on",
        "supplier",
        "warehouse",
    ]
    exclude_fields_from_list: ClassVar[list[str]] = ["stock", "warehouse"]
    # Filters go to the fields listed here; the free-text search only reads the string ones,
    # so the search box searches ``name`` alone and ``created_on`` gets the date filters.
    searchable_fields: ClassVar[list[str]] = ["name", "created_on"]
    sortable_fields: ClassVar[list[str]] = ["id", "sku", "price", "created_on"]
    page_size = 25
    page_size_options: ClassVar[list[int]] = [25, 50, 100]


class SupplierView(ModelView):
    fields: ClassVar[list[str]] = ["id", "name", "country"]


class WarehouseView(ModelView):
    fields: ClassVar[list[str]] = ["id", "name", "city"]


class MovementView(ModelView):
    fields: ClassVar[list[str]] = ["id", "reference", "quantity", "product"]


async def _create_user() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(_AuthBase.metadata.create_all)
    async with AsyncSession(engine) as session:
        found = await session.execute(select(BenchUser).where(BenchUser.username == USERNAME))
        if found.first() is None:
            session.add(BenchUser(username=USERNAME, password_hash=hasher.hash(PASSWORD)))
            await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await _create_user()
    yield
    await engine.dispose()


app = FastAPI(lifespan=lifespan, middleware=[Middleware(SessionMiddleware, secret_key=SECRET)])
admin = Admin(engine, title="Admin comparison", auth_provider=PasswordAuth(), secret_key=SECRET)
admin.add_view(ProductView(Product))
admin.add_view(SupplierView(Supplier))
admin.add_view(WarehouseView(Warehouse))
admin.add_view(MovementView(Movement))
admin.mount_to(app)
