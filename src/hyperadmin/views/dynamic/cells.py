"""Reading one list column of a record, shared by the list table and the export."""

from typing import Any

from pydantic import BaseModel
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import InstanceState

from hyperadmin.core.display import get_display_name
from hyperadmin.core.sensitive import effective_sensitive_field_names


def _follow_accessor(item: Any, path: str) -> Any:
    """Read a ``list_display`` column, following a dotted accessor (``"customer.name"``).

    Each dot reads one attribute of the related row. The list query loads the
    first relation of the path; a hop the query did not load (``"customer.region.code"``
    without ``customer.region`` loaded) gives ``None`` instead of a lazy load on a
    closed session. Returns ``None`` too when a hop is ``None`` or missing, and when a
    hop past the first names a sensitive field of the related model, so a dotted
    column can never show ``customer.password_hash``.
    """
    value = item
    for depth, attr in enumerate(path.split(".")):
        if value is None:
            return None
        if depth:
            if attr in effective_sensitive_field_names(type(value)):
                return None
            state = sa_inspect(value, raiseerr=False)
            if isinstance(state, InstanceState) and attr in state.unloaded:
                return None
        value = getattr(value, attr, None)
    return value


def cell_value(item: Any, field: str, file_fields: set[str]) -> Any:
    """The raw value of one list column: the display name, a file name or the attribute.

    Shared by the list table and the list export, so both read a column the same way:
    ``__str__`` is the record's display name, a file column its stored name, and a
    related row its display name (never its default ``__str__``, which prints secrets).
    """
    if field == "__str__":
        return get_display_name(item)
    val = _follow_accessor(item, field)
    if field in file_fields and val is not None:
        return val.name if hasattr(val, "name") else str(val)
    if isinstance(val, BaseModel):
        return get_display_name(val)
    return val
