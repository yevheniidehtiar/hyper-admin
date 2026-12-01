"""HyperAdmin over the shared models, configured as its large-table guide recommends.

Started by ``run.py`` from the benchmark directory in its own virtualenv
(``envs/hyperadmin.txt``)::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python -m uvicorn apps.hyperadmin_app:app

Every setting that differs from HyperAdmin's defaults is listed, with the reason and the doc
link, in ``apps/CONFIG.md``.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, ClassVar

from fastapi import FastAPI
from models import Movement, Product, Supplier, Warehouse
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import SQLModel, select

from hyperadmin import Admin
from hyperadmin.adapters.sqlalchemy import SQLAlchemyAdapter
from hyperadmin.auth.backend import hash_password
from hyperadmin.auth.models import User
from hyperadmin.auth.session import SessionAuthBackend
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.options import AdminOptions
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.filters import DateRangeFilter

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")
# 0 (the default, off) for the comparison row; the "HyperAdmin + count cache" row sets 60, the
# guide's value, and is published as a row of its own (apps/CONFIG.md).
COUNT_CACHE_TTL = int(os.environ.get("BENCH_COUNT_CACHE_TTL", "0"))

# SQLAlchemy's default pool (5 + 10 overflow), the same for every contender.
engine = create_async_engine(os.environ["BENCH_DATABASE_URL"])


class WarehouseAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter


class SupplierAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter
    options: ClassVar[AdminOptions] = AdminOptions(search_fields=["name"])


class ProductAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter
    options: ClassVar[AdminOptions] = AdminOptions(
        list_display=["id", "sku", "name", "price", "created_on", "supplier"],
        list_select_related=["supplier"],
        search_fields=["name"],
        list_filter=["supplier_id", DateRangeFilter(field="created_on", presets=())],
        count_cache_ttl=COUNT_CACHE_TTL,
        # Below the guide's 1_000_000 on purpose: the seeded table is 1,000,000 rows, so at
        # that value the estimate would depend on the planner's sample (apps/CONFIG.md).
        count_estimate_threshold=100_000,
    )


class MovementAdmin(ModelAdmin):
    adapter_class = SQLAlchemyAdapter
    options: ClassVar[AdminOptions] = AdminOptions(search_fields=["reference"])


async def _create_user() -> None:
    """HyperAdmin's own user table and one superuser to sign in with."""
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    async with AsyncSession(engine) as session:
        found = await session.execute(select(User).where(User.username == USERNAME))
        if found.first() is None:
            session.add(
                User(
                    username=USERNAME,
                    email=f"{USERNAME}@example.com",
                    password_hash=hash_password(PASSWORD),
                    is_superuser=True,
                )
            )
            await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await _create_user()
    yield
    await engine.dispose()


app = FastAPI(lifespan=lifespan)

site.register(Warehouse, WarehouseAdmin)
site.register(Supplier, SupplierAdmin)
site.register(Product, ProductAdmin)
site.register(Movement, MovementAdmin)

Admin(
    app,
    engine=engine,
    settings=HyperAdminSettings(
        secret_key=os.environ.get("BENCH_SECRET", "admin-comparison-benchmark-secret"),
        create_tables=False,
        auto_discover=False,
        items_per_page=25,
        user_cache_ttl=60,
    ),
    auth_backend=SessionAuthBackend(engine=engine),
).mount(path="/admin")
