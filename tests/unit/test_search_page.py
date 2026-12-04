"""Selective searches read the matching keys first (st-bench-05).

The rewrite targets PostgreSQL's planner, but its SQL also runs on SQLite (3.35 and later
know ``AS MATERIALIZED``). The equivalence tests turn it on for SQLite and compare every
page with the plain query the adapters run without it.
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import ForeignKey, Integer, String, event, select
from sqlalchemy.dialects import mysql, postgresql
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.pool import StaticPool

from hyperadmin.adapters import _search_page
from hyperadmin.adapters._search import contains_clause
from hyperadmin.adapters._search_page import matches_first_applies, matches_first_page
from hyperadmin.adapters.sqlalchemy import SQLAlchemyAdapter
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.core.filtering import FilterCondition

pytestmark = pytest.mark.anyio

ADAPTERS = [SQLModelAdapter, SQLAlchemyAdapter]


class _Base(DeclarativeBase):
    pass


class Vendor(_Base):
    __tablename__ = "search_page_vendor"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))


class Part(_Base):
    __tablename__ = "search_page_part"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    stock: Mapped[int] = mapped_column(Integer)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("search_page_vendor.id"))
    vendor: Mapped[Vendor] = relationship()


class Pair(_Base):
    __tablename__ = "search_page_pair"

    left: Mapped[int] = mapped_column(primary_key=True)
    right: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(40))


WORDS = ["Steel Bolt", "Oak Washer", "Cedar Bolt", "Iron Nut"]


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(_Base.metadata.create_all)
        await conn.execute(
            Vendor.__table__.insert(), [{"id": i, "name": f"Vendor {i}"} for i in (1, 2, 3)]
        )
        # Inserted out of key order, so the table order is not the sort order.
        rows = [
            {
                "id": i,
                "name": f"{WORDS[i % 4]} {i * 7919 % 1000:04d}",
                "stock": i % 5,
                "vendor_id": i % 3 + 1,
            }
            for i in range(1, 41)
        ]
        await conn.execute(Part.__table__.insert(), list(reversed(rows)))
    yield eng
    await eng.dispose()


@pytest.fixture
def statements(engine: AsyncEngine) -> list[str]:
    """Every SQL statement the engine runs, in order."""
    seen: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        seen.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    return seen


@pytest.fixture
def on_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    """Use the matches-first page on SQLite too."""
    monkeypatch.setattr(_search_page, "MATCHES_FIRST_DIALECTS", frozenset({"sqlite"}))


def _ids(items: list[Any]) -> list[int]:
    return [item.id for item in items]


SEARCHES = ["Bolt", "00", "nothing-matches"]
FILTERS: list[Any] = [
    None,
    {"vendor_id": 2},
    [FilterCondition(field="stock", op="gte", value=2)],
]
ORDERS = ["id", "-id", "name", "-name"]


@pytest.mark.parametrize("adapter_class", ADAPTERS)
async def test_selective_search_returns_the_same_rows_in_the_same_order(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, adapter_class: type[Any]
) -> None:
    """
    Scenario: the search returns the same rows in the same order as before
      Given 40 parts, three search terms, three filters and four sorts
      When  each page is listed with the plain query and with the matches-first page
      Then  both return the same rows in the same order, with the same total
    """
    adapter = adapter_class(Part, engine=engine)
    cases = itertools.product(SEARCHES, FILTERS, ORDERS, (1, 2, 3))
    for search, filters, order_by, page in cases:
        kwargs = {"search": search, "filters": filters, "order_by": order_by, "page": page}
        monkeypatch.setattr(_search_page, "MATCHES_FIRST_DIALECTS", frozenset())
        plain, plain_total = await adapter.list(page_size=4, **kwargs)
        monkeypatch.setattr(_search_page, "MATCHES_FIRST_DIALECTS", frozenset({"sqlite"}))
        rewritten, total = await adapter.list(page_size=4, **kwargs)
        assert _ids(rewritten) == _ids(plain), kwargs
        assert total == plain_total, kwargs


@pytest.mark.usefixtures("on_sqlite")
@pytest.mark.parametrize("adapter_class", ADAPTERS)
@pytest.mark.parametrize("order_by", ["stock", "-stock"])
async def test_a_sort_column_with_duplicates_breaks_ties_by_primary_key(
    engine: AsyncEngine, adapter_class: type[Any], order_by: str
) -> None:
    """
    Scenario: a sort column with duplicates pages without gaps or repeats
      Given 40 parts whose stock takes five values
      When  every page of a "Bolt" search sorted by stock is listed
      Then  the pages follow (stock, id), both in the sort's direction
      And   no part is skipped or repeated
    """
    adapter = adapter_class(Part, engine=engine)
    pages = [
        (await adapter.list(page=page, page_size=6, search="Bolt", order_by=order_by))[0]
        for page in range(1, 5)
    ]
    listed = [item for items in pages for item in items]
    descending = order_by.startswith("-")
    expected = sorted(listed, key=lambda part: (part.stock, part.id), reverse=descending)
    assert _ids(listed) == _ids(expected)
    assert len(set(_ids(listed))) == len(listed) == 20


@pytest.mark.usefixtures("on_sqlite")
@pytest.mark.parametrize("adapter_class", ADAPTERS)
async def test_a_selective_search_reads_the_matching_keys_first(
    engine: AsyncEngine, statements: list[str], adapter_class: type[Any]
) -> None:
    """
    Scenario: a selective search uses the search index
      Given a database where the matches-first page applies
      When  a search matching 10 of 40 parts is listed with its vendor
      Then  the page query collects the matching keys in a MATERIALIZED CTE
      And   the vendor relation is still loaded
    """
    adapter = adapter_class(Part, engine=engine)
    items, total = await adapter.list(
        page_size=4, search="Steel", order_by="name", load_relations=["vendor"]
    )
    assert total == 10
    page_sql = next(sql for sql in statements if "search_matches" in sql)
    assert "search_matches AS MATERIALIZED" in page_sql
    assert all(item.vendor.name.startswith("Vendor") for item in items)


@pytest.mark.parametrize("adapter_class", ADAPTERS)
async def test_mysql_and_sqlite_keep_the_plain_query(
    engine: AsyncEngine, statements: list[str], adapter_class: type[Any]
) -> None:
    """
    Scenario: databases other than PostgreSQL keep the plain page query
      Given the default settings, on SQLite
      When  a selective search is listed
      Then  no statement uses the matches-first CTE
    """
    adapter = adapter_class(Part, engine=engine)
    await adapter.list(page_size=4, search="Steel", order_by="id")
    assert not any("search_matches" in sql for sql in statements)


@pytest.mark.usefixtures("on_sqlite")
@pytest.mark.parametrize("adapter_class", ADAPTERS)
async def test_a_broad_search_keeps_reading_in_sort_order(
    engine: AsyncEngine,
    statements: list[str],
    monkeypatch: pytest.MonkeyPatch,
    adapter_class: type[Any],
) -> None:
    """
    Scenario: a search that matches most rows still answers from the sort order
      Given a matches-first cap of 5 rows
      When  a search matching 20 parts is listed
      Then  the page query is the plain ORDER BY ... LIMIT query
    """
    monkeypatch.setattr(_search_page, "SELECTIVE_SEARCH_ROWS", 5)
    adapter = adapter_class(Part, engine=engine)
    items, total = await adapter.list(page_size=4, search="Bolt", order_by="id")
    assert total == 20
    assert len(items) == 4
    assert not any("search_matches" in sql for sql in statements)


@pytest.mark.usefixtures("on_sqlite")
@pytest.mark.parametrize("adapter_class", ADAPTERS)
async def test_a_list_without_search_keeps_the_plain_query(
    engine: AsyncEngine, statements: list[str], adapter_class: type[Any]
) -> None:
    """
    Scenario: a list without a search term is not rewritten
      Given a database where the matches-first page applies
      When  a filtered list without a search term is listed
      Then  no statement uses the matches-first CTE
    """
    adapter = adapter_class(Part, engine=engine)
    await adapter.list(page_size=4, filters={"vendor_id": 1}, order_by="id")
    assert not any("search_matches" in sql for sql in statements)


@pytest.mark.usefixtures("on_sqlite")
@pytest.mark.parametrize("adapter_class", ADAPTERS)
async def test_a_composite_primary_key_keeps_the_plain_query(
    engine: AsyncEngine, statements: list[str], adapter_class: type[Any]
) -> None:
    """
    Scenario: a model with a composite primary key is not rewritten
      Given a model keyed by two columns
      When  a search on it is listed
      Then  no statement uses the matches-first CTE
    """
    async with engine.begin() as conn:
        await conn.execute(Pair.__table__.insert(), [{"left": 1, "right": 2, "name": "ab"}])
    adapter = adapter_class(Pair, engine=engine)
    items, total = await adapter.list(page_size=4, search="a", order_by="name")
    assert total == 1
    assert len(items) == 1
    assert not any("search_matches" in sql for sql in statements)


def _session(dialect: Any) -> Any:
    async def connection() -> Any:
        return SimpleNamespace(dialect=dialect)

    return SimpleNamespace(connection=connection)


async def test_postgres_applies_the_rewrite_and_mysql_does_not() -> None:
    """
    Scenario: the rewrite is PostgreSQL only
      Given a selective search counted at 200 rows
      When  the decision is made on PostgreSQL and on MySQL
      Then  PostgreSQL reads the matching keys first and MySQL does not
    """
    kwargs = {"search": "345678", "total": 200, "composite": False}
    assert await matches_first_applies(_session(postgresql.dialect()), **kwargs)
    assert not await matches_first_applies(_session(mysql.dialect()), **kwargs)


def test_the_postgres_page_query_collects_keys_in_a_materialized_cte() -> None:
    """
    Scenario: the PostgreSQL page query keeps the search inside the CTE
      Given a search on name with a vendor filter
      When  the matches-first page for "-stock", page 2, is compiled for PostgreSQL
      Then  the search runs only inside the MATERIALIZED CTE
      And   the keys are sorted by (stock, id) descending, then paged
    """
    scoped = select(Part).where(contains_clause(Part.name, "345678"), Part.vendor_id == 2)
    statement = matches_first_page(
        scoped, Part, pk_attr="id", order_by="-stock", offset=25, limit=25
    )
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert sql.startswith("WITH search_matches AS MATERIALIZED")
    assert sql.count("ILIKE") == 1
    assert "ORDER BY search_matches.sort_key DESC, search_matches.pk DESC" in sql
    assert sql.rstrip().endswith("ORDER BY search_page_part.stock DESC, search_page_part.id DESC")
