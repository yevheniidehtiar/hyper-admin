"""HyperAdmin on MySQL / MariaDB.

Start a database and the app::

    docker compose -f examples/mysql/docker-compose.yml up --build      # MySQL 8.4
    docker compose -f examples/mysql/docker-compose.yml --profile mariadb up --build

or run the app locally against a database that is already up::

    MYSQL_URL=mysql+aiomysql://hyperadmin:hyperadmin@127.0.0.1:3306/hyperadmin \\
        uv run uvicorn examples.mysql.main:app
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine

from examples.mysql import admin as _admin  # noqa: F401  (registers the models)
from examples.mysql.models import Base
from examples.mysql.seed import seed
from hyperadmin import Admin
from hyperadmin.core.settings import HyperAdminSettings

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

DB_URL = os.environ.get(
    "MYSQL_URL", "mysql+aiomysql://hyperadmin:hyperadmin@127.0.0.1:3306/hyperadmin?charset=utf8mb4"
)
engine = create_async_engine(DB_URL, pool_pre_ping=True)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await seed(engine)
    yield
    await engine.dispose()


app = FastAPI(lifespan=lifespan)

admin = Admin(
    app,
    engine=engine,
    settings=HyperAdminSettings(create_tables=False, auto_discover=False),
)
admin.mount(path="/admin")


@app.get("/")
def root() -> dict[str, str]:
    return {"message": "Go to /admin/gadget to see the admin interface."}
