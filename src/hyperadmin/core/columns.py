"""Computed list columns: ``ModelAdmin`` methods marked with :func:`column`.

Name the method in ``list_display`` and the list and its export show what it
returns. A returned ``str`` is escaped; return ``markupsafe.Markup`` for HTML.
"""

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_MARKER = "_hyperadmin_column"


@dataclass(frozen=True)
class ColumnSpec:
    """What ``@column`` declared about one method.

    Attributes:
        label: The column header; ``None`` derives it from the method name.
        expression: A SQL expression read for each listed row and sorted by.
        order_by: A model field to sort by, for a column without ``expression``.
    """

    label: str | None = None
    expression: Any = None
    order_by: str | None = None


def column(
    *, label: str | None = None, expression: Any = None, order_by: str | None = None
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Mark a ``ModelAdmin`` method as a computed ``list_display`` column.

    The method is synchronous and receives the row's model instance. With
    ``expression`` it also receives that expression's value for the row, which is
    read with one query per page, and the column sorts by the expression. The
    expression is evaluated outside ``get_queryset()``: a subquery over a
    tenant-scoped table needs its own tenant condition.

    Example::

        class OrderAdmin(ModelAdmin):
            @column(
                label="Lines",
                expression=select(func.count(Line.id))
                .where(Line.order_id == Order.id)
                .scalar_subquery(),
            )
            def line_count(self, obj, value) -> int:
                return value

            @column(label="Margin", order_by="price")
            def margin(self, obj) -> Decimal:
                return obj.price - obj.cost

    Args:
        label: Column header; defaults to the method name.
        expression: Optional SQL expression, correlated to the model.
        order_by: Optional model field the column sorts by.

    Raises:
        ValueError: Both ``expression`` and ``order_by`` are given.
        TypeError: The method is ``async``.
    """
    if expression is not None and order_by is not None:
        msg = "@column takes expression or order_by, not both"
        raise ValueError(msg)

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        if inspect.iscoroutinefunction(func):
            msg = f"@column method {func.__name__!r} must be synchronous"
            raise TypeError(msg)
        setattr(func, _MARKER, ColumnSpec(label, expression, order_by))
        return func

    return decorator


def resolve_columns(admin: Any, names: list[str]) -> dict[str, tuple[ColumnSpec, Any]]:
    """``{name: (spec, bound method)}`` of the ``names`` that are ``@column`` methods."""
    found: dict[str, tuple[ColumnSpec, Any]] = {}
    for name in names:
        spec = getattr(getattr(type(admin), name, None), _MARKER, None)
        if spec is not None:
            found[name] = (spec, getattr(admin, name))
    return found
