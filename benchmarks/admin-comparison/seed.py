"""Deterministic seed of the shared schema, independent of every admin under test.

The rows are a function of ``--seed`` (fixed by default) and the table: each table draws from
its own ``random.Random``, and every row carries its primary key explicitly, so two runs on
empty databases hold the same values under the same keys. The rows are streamed into
PostgreSQL with ``COPY``; the indexes are built after the load (faster than maintaining them
row by row) and then checked against :data:`models.INDEXES`; finally every table is vacuumed
with ``FREEZE`` and ``ANALYZE``, so each contender's copy starts from the same pages and
statistics::

    uv run python benchmarks/admin-comparison/seed.py \\
        --url postgresql+psycopg://bench:bench@127.0.0.1:5432/bench --rows 1000000
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from models import (
    ADJECTIVES,
    DAYS,
    DEFAULT_PRODUCTS,
    FIRST_DAY,
    INDEXES,
    SUPPLIERS,
    TABLES,
    WAREHOUSES,
    Base,
    movements_for,
    name_for,
    sku_for,
)
from sqlalchemy import create_engine, text
from sqlalchemy.schema import CreateTable

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.engine import Connection

SEED = 20261201
_CITIES = ("Utrecht", "Gdansk", "Porto", "Lyon", "Tallinn")
_COUNTRIES = ("NL", "PL", "PT", "FR", "EE", "DE")

Row = tuple[Any, ...]
#: Run on the template database after the load (see :func:`seed`).
VACUUM = "VACUUM (FREEZE, ANALYZE)"


def _rng(seed: int, table: str) -> random.Random:
    return random.Random(f"{seed}-{table}")  # noqa: S311 - test data, not security


def warehouse_rows() -> Iterator[Row]:
    """``(id, name, city)`` of the warehouses."""
    for i in range(WAREHOUSES):
        yield (i + 1, f"Warehouse {i + 1}", _CITIES[i % len(_CITIES)])


def supplier_rows(seed: int = SEED) -> Iterator[Row]:
    """``(id, name, country)`` of the suppliers."""
    rng = _rng(seed, "supplier")
    for i in range(SUPPLIERS):
        yield (i + 1, f"Supplier {i + 1:04d}", rng.choice(_COUNTRIES))


def product_rows(products: int, seed: int = SEED) -> Iterator[Row]:
    """``(id, sku, name, price, stock, created_on, supplier_id, warehouse_id)`` of the products."""
    rng = _rng(seed, "product")
    for product_id in range(1, products + 1):
        yield (
            product_id,
            sku_for(product_id),
            name_for(product_id),
            f"{rng.randint(100, 50_000) / 100:.2f}",
            rng.randint(0, 500),
            (FIRST_DAY + timedelta(days=rng.randrange(DAYS))).isoformat(),
            rng.randint(1, SUPPLIERS),
            rng.randint(1, WAREHOUSES),
        )


def movement_rows(products: int, seed: int = SEED) -> Iterator[Row]:
    """``(id, reference, quantity, product_id)`` of the movements."""
    rng = _rng(seed, "movement")
    for i in range(movements_for(products)):
        yield (i + 1, f"MOV-{i:07d}", rng.randint(1, 50), rng.randint(1, products))


def table_rows(products: int, seed: int = SEED) -> dict[str, Iterator[Row]]:
    """The rows of every table, in load order (parents first)."""
    return {
        "warehouse": warehouse_rows(),
        "supplier": supplier_rows(seed),
        "product": product_rows(products, seed),
        "movement": movement_rows(products, seed),
    }


def _log(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def _copy(conn: Connection, table: str, rows: Iterator[Row]) -> int:
    columns = ", ".join(c.name for c in Base.metadata.tables[table].columns)
    cursor = conn.connection.driver_connection.cursor()  # type: ignore[union-attr]
    count = 0
    with cursor.copy(f"COPY {table} ({columns}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
            count += 1
    return count


def indexes(conn: Connection) -> set[str]:
    """Names of the non-primary-key indexes on the four tables."""
    names = [model.__tablename__ for model in TABLES]
    found = conn.execute(
        text(
            "SELECT indexname FROM pg_indexes WHERE tablename = ANY(:names) "
            "AND indexname NOT LIKE '%_pkey'"
        ),
        {"names": names},
    )
    return {row[0] for row in found}


def seed(url: str, products: int = DEFAULT_PRODUCTS, seed: int = SEED) -> dict[str, int]:
    """Drop and recreate the four tables at ``url`` (``postgresql+psycopg://``), load them and
    return the row count of each."""
    engine = create_engine(url)
    counts: dict[str, int] = {}
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            Base.metadata.drop_all(conn)
            for model in TABLES:
                conn.execute(CreateTable(model.__table__))  # type: ignore[arg-type]
            for table, rows in table_rows(products, seed).items():
                started = time.perf_counter()
                counts[table] = _copy(conn, table, rows)
                _log(f"   {table}: {counts[table]:,} rows in {time.perf_counter() - started:.1f} s")
            for model in TABLES:
                for index in model.__table__.indexes:  # type: ignore[attr-defined]
                    index.create(conn)
                table = model.__tablename__  # a constant of models.py, not input
                conn.execute(
                    text(
                        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "  # noqa: S608
                        f"(SELECT max(id) FROM {table}))"
                    )
                )
            found = indexes(conn)
            if found != INDEXES:
                msg = f"index set differs from the method: {sorted(found ^ INDEXES)}"
                raise RuntimeError(msg)
        # Every contender gets a copy of this database (CREATE DATABASE ... TEMPLATE), so its
        # pages and statistics are what each copy starts from: freeze every row (no copy pays
        # for hint bits or a first vacuum under load) and analyze it. VACUUM cannot run in a
        # transaction, hence the autocommit connection.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(VACUUM))
    finally:
        engine.dispose()
    return counts


def add_delete_pool(url: str, count: int, tag: str) -> tuple[int, int]:
    """Insert ``count`` products for the delete function and return their first and last id.

    The rows are new (SKU ``DEL{tag}-{n}``), so deleting them never touches the seeded data or
    a movement. One statement on an otherwise idle table, so the ids are contiguous.
    """
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            first, last = conn.execute(
                text(
                    "WITH added AS ("
                    " INSERT INTO product"
                    " (sku, name, price, stock, created_on, supplier_id, warehouse_id)"
                    " SELECT 'DEL' || :tag || '-' || g, :adjective || ' delete ' || g, 1, 0,"
                    " :day, 1, 1 FROM generate_series(1, :count) AS g RETURNING id)"
                    " SELECT min(id), max(id) FROM added"
                ),
                {"tag": tag, "adjective": ADJECTIVES[0], "day": FIRST_DAY, "count": count},
            ).one()
    finally:
        engine.dispose()
    return int(first), int(last)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", required=True, help="postgresql+psycopg:// URL")
    parser.add_argument("--rows", type=int, default=DEFAULT_PRODUCTS, help="product rows")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args(argv)
    started = time.perf_counter()
    counts = seed(args.url, args.rows, args.seed)
    _log(f"seeded {sum(counts.values()):,} rows in {time.perf_counter() - started:.0f} s")


if __name__ == "__main__":
    main()
