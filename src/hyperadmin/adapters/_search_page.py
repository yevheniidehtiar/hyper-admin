"""Page query for a selective search, shared by the SQLModel and SQLAlchemy adapters.

A list page is ``WHERE <search> ORDER BY <sort> LIMIT n``. On a very large PostgreSQL table
the planner guesses that a substring search (``ILIKE '%term%'``) matches far more rows than it
does, because it has no statistics for the pattern. It then reads the table in sort order
(for example along the primary key) and filters each row, expecting to collect ``n`` matches
early. When only a few hundred rows match, it reads almost the whole table instead: on
50 million rows that took 6 s, while the search index finds the same rows in about 10 ms.

When the list total is already counted and small, :func:`matches_first_page` asks for the
matching keys first, in a ``MATERIALIZED`` common table expression the planner cannot merge
into the outer query, so it must use the search index. Only the keys of the page are then
sorted, and the page rows are read by primary key. The rows and their order stay the same,
with the primary key as a tie-breaker on a sort column that holds duplicates.

Cursor (keyset) pages use the same query with the cursor condition inside the common table
expression and no offset. They never count, so they take it only when the count cache still
holds the total of the same search.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

#: Use the matches-first page when the search matches at most this many rows. The matching
#: keys are collected and sorted in memory, so the cost grows with the number of matches;
#: on 50 million rows 30,000 matches took 50 ms, about what reading in sort order costs at
#: that density. A broader search keeps the plain query, which finds a page quickly when
#: most rows match.
SELECTIVE_SEARCH_ROWS = 10_000

#: Databases whose planner needs the rewrite. MySQL and SQLite keep the plain query.
MATCHES_FIRST_DIALECTS = frozenset({"postgresql"})


async def matches_first_applies(
    session: Any, *, search: str | None, total: int | None, composite: bool
) -> bool:
    """Whether the page of a sorted list should be read with :func:`matches_first_page`.

    Only a search whose counted ``total`` is at most :data:`SELECTIVE_SEARCH_ROWS`, on a
    model with a single-column primary key, on a database in :data:`MATCHES_FIRST_DIALECTS`.
    An unknown ``total`` (``None``, a cursor page without a cached count) keeps the plain query.
    """
    if not search or composite or total is None or total > SELECTIVE_SEARCH_ROWS:
        return False
    dialect = (await session.connection()).dialect
    return dialect.name in MATCHES_FIRST_DIALECTS


def matches_first_page(
    scoped: Any, model: Any, *, pk_attr: str, order_by: str, limit: int, offset: int = 0
) -> Any:
    """Return ``scoped`` sorted by ``order_by`` and paged, with the matching keys found first.

    ``scoped`` is ``select(model)`` with the list's ``WHERE`` clauses and no ordering,
    paging or loader options; the caller adds its loader options to the result. A keyset
    page puts its cursor condition in ``scoped`` and leaves ``offset`` at 0. The SQL is::

        WITH search_matches AS MATERIALIZED (SELECT pk, sort AS sort_key FROM t WHERE ...)
        SELECT t.* FROM t
        WHERE t.pk IN (SELECT pk FROM search_matches ORDER BY sort_key, pk LIMIT n OFFSET m)
        ORDER BY t.sort, t.pk

    A sort on the primary key itself leaves out ``sort_key``.
    """
    descending = order_by.startswith("-")
    sort_attr = order_by.lstrip("-")
    pk_col = getattr(model, pk_attr)
    sort_col = getattr(model, sort_attr)

    def ordered(column: Any) -> Any:
        return column.desc() if descending else column.asc()

    columns = [pk_col.label("pk")]
    if sort_attr != pk_attr:
        columns.append(sort_col.label("sort_key"))
    matches = scoped.with_only_columns(*columns).cte("search_matches").prefix_with("MATERIALIZED")
    match_order = [matches.c.pk] if sort_attr == pk_attr else [matches.c.sort_key, matches.c.pk]
    model_order = [pk_col] if sort_attr == pk_attr else [sort_col, pk_col]
    page_keys = (
        select(matches.c.pk)
        .order_by(*(ordered(column) for column in match_order))
        .offset(offset)
        .limit(limit)
    )
    # A fresh select: repeating the search outside would let the planner pick the slow
    # plan again. The keys already passed every WHERE clause of ``scoped``.
    return (
        select(model)
        .where(pk_col.in_(page_keys))
        .order_by(*(ordered(column) for column in model_order))
    )
