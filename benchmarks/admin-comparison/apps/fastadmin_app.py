"""FastAdmin over the shared models, configured from its documentation.

Started by ``run.py`` from the benchmark directory in its own virtualenv
(``envs/fastadmin.txt``)::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python -m uvicorn apps.fastadmin_app:app

(the app swaps the driver for ``psycopg``; see ``apps/CONFIG.md``)

FastAdmin is a React page over a JSON API mounted at ``/admin``. It reads its settings from
environment variables when it is imported, so they are set first. Sign-in calls the
``authenticate`` method of the admin registered for ``ADMIN_USER_MODEL``: this app keeps one
user in its own table with an Argon2 hash, the same algorithm and cost HyperAdmin's built-in
login uses. Every setting that differs from FastAdmin's defaults is listed in
``apps/CONFIG.md``.
"""

from __future__ import annotations

import os

# FastAdmin reads these once, at import (fastadmin/settings.py).
os.environ.setdefault("ADMIN_USER_MODEL", "BenchUser")
os.environ.setdefault("ADMIN_USER_MODEL_USERNAME_FIELD", "username")
os.environ.setdefault(
    "ADMIN_SECRET_KEY", os.environ.get("BENCH_SECRET", "admin-comparison-benchmark-secret")
)
# The benchmark speaks plain HTTP on the loopback; a Secure cookie would never come back.
os.environ.setdefault("ADMIN_SESSION_COOKIE_SECURE", "false")

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio.to_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastadmin import SqlAlchemyModelAdmin, register
from fastadmin import fastapi_app as admin_app
from fastapi import FastAPI
from models import Movement, Product, Supplier, Warehouse
from sqlalchemy import String, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")

# SQLAlchemy's default pool (5 + 10 overflow), the same for every contender. The driver is
# psycopg 3 in async mode, not asyncpg: FastAdmin passes the id of a detail, edit or delete
# request to the query as a string, which asyncpg refuses for an integer key (apps/CONFIG.md).
engine = create_async_engine(os.environ["BENCH_DATABASE_URL"].replace("+asyncpg", "+psycopg"))
sessionmaker = async_sessionmaker(engine)
hasher = PasswordHasher()


class _AuthBase(DeclarativeBase):
    pass


class BenchUser(_AuthBase):
    __tablename__ = "fastadmin_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))

    def __str__(self) -> str:
        return self.username


@register(BenchUser, sqlalchemy_sessionmaker=sessionmaker)
class BenchUserAdmin(SqlAlchemyModelAdmin):
    exclude = ("password_hash",)
    list_display = ("id", "username")

    async def authenticate(self, username: str, password: str) -> int | None:
        async with self.get_sessionmaker()() as session:
            user = (
                await session.execute(select(BenchUser).where(BenchUser.username == username))
            ).scalar_one_or_none()
        if user is None:
            return None
        # Off the event loop, as an async application runs a CPU-bound check (apps/CONFIG.md).
        try:
            await anyio.to_thread.run_sync(hasher.verify, user.password_hash, password)
        except VerificationError:
            return None
        return user.id


@register(Product, sqlalchemy_sessionmaker=sessionmaker)
class ProductAdmin(SqlAlchemyModelAdmin):
    list_display = ("id", "sku", "name", "price", "created_on", "supplier")
    list_display_links = ("id", "sku")
    search_fields = ("name",)
    list_filter = ("supplier", "created_on")
    # Without an ordering the list query has no ORDER BY, so its pages are not stable.
    ordering = ("id",)
    list_per_page = 25


@register(Supplier, sqlalchemy_sessionmaker=sessionmaker)
class SupplierAdmin(SqlAlchemyModelAdmin):
    list_display = ("id", "name", "country")
    search_fields = ("name",)


@register(Warehouse, sqlalchemy_sessionmaker=sessionmaker)
class WarehouseAdmin(SqlAlchemyModelAdmin):
    list_display = ("id", "name", "city")


@register(Movement, sqlalchemy_sessionmaker=sessionmaker)
class MovementAdmin(SqlAlchemyModelAdmin):
    list_display = ("id", "reference", "quantity", "product")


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


app = FastAPI(lifespan=lifespan)
app.mount("/admin", admin_app)
