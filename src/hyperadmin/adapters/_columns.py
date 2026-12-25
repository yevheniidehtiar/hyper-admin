"""SQL for computed list columns (``@column(expression=...)``), shared by both adapters."""

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import select


def sort_clauses(
    model: Any, expressions: Mapping[str, Any], order_by: str, *, pk_attr: str
) -> list[Any]:
    """``ORDER BY`` clauses for ``order_by`` (``-`` prefix descends).

    A name in ``expressions`` sorts by that expression, with the primary key
    breaking ties; any other name is a column of ``model``.
    """
    descending = order_by.startswith("-")
    name = order_by.lstrip("-")
    if name in expressions:
        columns = [expressions[name], getattr(model, pk_attr)]
    else:
        columns = [getattr(model, name)]
    return [c.desc() if descending else c.asc() for c in columns]


async def read_column_values(
    session: Any,
    model: Any,
    pks: Sequence[Any],
    expressions: Mapping[str, Any],
    *,
    pk_attr: str,
) -> dict[Any, dict[str, Any]]:
    """``{pk: {name: value}}`` of ``expressions`` for the rows in ``pks``, in one query.

    The caller passes keys it has already listed, so row scoping is settled.
    """
    pk_col = getattr(model, pk_attr)
    query = select(pk_col, *(expression.label(name) for name, expression in expressions.items()))
    result = await session.execute(query.where(pk_col.in_(pks)))
    return {row[0]: {name: row._mapping[name] for name in expressions} for row in result}
