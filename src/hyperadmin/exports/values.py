"""Turn the Python values of a record into what each export format can hold."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID


def unwrap(value: Any) -> Any:
    """``value`` with an enum member replaced by its value (``Status.PAID`` -> ``"paid"``)."""
    while isinstance(value, Enum):
        value = value.value
    return value


def json_default(value: Any) -> Any:
    """``json.dumps`` fallback: dates as ISO 8601, decimals and UUIDs as text, bytes as base64."""
    value = unwrap(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, set | frozenset | tuple):
        return list(value)
    if isinstance(value, Decimal | UUID):
        return str(value)
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)


def to_json_value(value: Any) -> Any:
    """``value`` as a JSON scalar or container (see :func:`json_default`)."""
    value = unwrap(value)
    if isinstance(value, str | int | float | bool | dict | list) or value is None:
        return value
    return json_default(value)


def to_text(value: Any) -> str:
    """``value`` as the text of a CSV cell: ``""`` for ``None``, ``true``/``false``, ISO dates.

    Containers (a JSON column) are written as JSON. Formula neutralisation is the
    caller's job, because it applies to text values only, never to numbers.
    """
    value = unwrap(value)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, dict | list | tuple | set | frozenset):
        return json.dumps(value, default=json_default, ensure_ascii=False)
    plain = json_default(value)
    return plain if isinstance(plain, str) else str(plain)


def is_text(value: Any) -> bool:
    """Whether ``value`` is written as text that a spreadsheet could read as a formula."""
    value = unwrap(value)
    return (
        not isinstance(value, int | float | Decimal | datetime | date | time) and value is not None
    )
