"""SQLAdmin over the shared models, configured from its documentation.

Started by ``run.py`` from the benchmark directory in its own virtualenv
(``envs/sqladmin.txt``)::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python -m uvicorn apps.sqladmin_app:app

SQLAdmin leaves checking credentials to the application (``AuthenticationBackend.login``).
This app keeps one user in its own table with an Argon2 hash, the same algorithm and cost
HyperAdmin's built-in login uses, so "sign in" compares like with like. Every setting that
differs from SQLAdmin's defaults is listed in ``apps/CONFIG.md``.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, ClassVar

import anyio.to_thread
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import FastAPI
from models import Movement, Product, Supplier, Warehouse
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend
from sqladmin.filters import ForeignKeyFilter, OperationColumnFilter
from sqlalchemy import String, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.requests import Request

USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")

# SQLAlchemy's default pool (5 + 10 overflow), the same for every contender.
engine = create_async_engine(os.environ["BENCH_DATABASE_URL"])
hasher = PasswordHasher()


class _AuthBase(DeclarativeBase):
    pass


class AdminUser(_AuthBase):
    __tablename__ = "sqladmin_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))


class PasswordAuth(AuthenticationBackend):
    """The documented backend shape: check the form in ``login``, the session per request."""

    async def login(self, request: Request) -> bool:
        form = await request.form()
        async with AsyncSession(engine) as session:
            user = (
                await session.execute(
                    select(AdminUser).where(AdminUser.username == str(form.get("username")))
                )
            ).scalar_one_or_none()
        if user is None:
            return False
        # Off the event loop, as an async application runs a CPU-bound check (apps/CONFIG.md).
        try:
            await anyio.to_thread.run_sync(
                hasher.verify, user.password_hash, str(form.get("password", ""))
            )
        except VerificationError:
            return False
        request.session.update({"user_id": user.id})
        return True

    async def logout(self, request: Request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request: Request) -> bool:
        return "user_id" in request.session


class ProductView(ModelView, model=Product):
    column_list: ClassVar[list[Any]] = [
        Product.id,
        Product.sku,
        Product.name,
        Product.price,
        Product.created_on,
        Product.supplier,
    ]
    column_searchable_list: ClassVar[list[Any]] = [Product.name]
    column_sortable_list: ClassVar[list[Any]] = [
        Product.id,
        Product.sku,
        Product.price,
        Product.created_on,
    ]
    column_filters: ClassVar[list[Any]] = [
        ForeignKeyFilter(Product.supplier_id, Supplier.name, title="Supplier"),
        OperationColumnFilter(
            Product.created_on, title="Created after", parameter_name="created_on_from"
        ),
        OperationColumnFilter(
            Product.created_on, title="Created before", parameter_name="created_on_to"
        ),
    ]
    page_size = 25
    # The documented option for a relation to a large table: the form loads the chosen
    # supplier, not all 600, as HyperAdmin's autocomplete does above its preload threshold.
    form_ajax_refs: ClassVar[dict[str, dict[str, Any]]] = {
        "supplier": {"fields": ("name",), "order_by": "id"}
    }


class SupplierView(ModelView, model=Supplier):
    column_list: ClassVar[list[Any]] = [Supplier.id, Supplier.name, Supplier.country]


class WarehouseView(ModelView, model=Warehouse):
    column_list: ClassVar[list[Any]] = [Warehouse.id, Warehouse.name, Warehouse.city]


class MovementView(ModelView, model=Movement):
    column_list: ClassVar[list[Any]] = [
        Movement.id,
        Movement.reference,
        Movement.quantity,
        Movement.product,
    ]


async def _create_user() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(_AuthBase.metadata.create_all)
    async with AsyncSession(engine) as session:
        found = await session.execute(select(AdminUser).where(AdminUser.username == USERNAME))
        if found.first() is None:
            session.add(AdminUser(username=USERNAME, password_hash=hasher.hash(PASSWORD)))
            await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await _create_user()
    yield
    await engine.dispose()


app = FastAPI(lifespan=lifespan)
admin = Admin(
    app,
    engine,
    authentication_backend=PasswordAuth(
        secret_key=os.environ.get("BENCH_SECRET", "admin-comparison-benchmark-secret")
    ),
)
for view in (ProductView, SupplierView, WarehouseView, MovementView):
    admin.add_view(view)
