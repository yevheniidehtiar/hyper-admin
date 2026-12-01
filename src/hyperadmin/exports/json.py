"""JSON export: one array of objects keyed by column, streamed row by row."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, ClassVar

from hyperadmin.exports.values import json_default, to_json_value
from hyperadmin.exports.writer import ExportWriter

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence


class JsonWriter(ExportWriter):
    """A UTF-8 JSON array; dates are ISO 8601, decimals and UUIDs are strings."""

    media_type: ClassVar[str] = "application/json"
    extension: ClassVar[str] = "json"

    def __init__(self, columns: Sequence[str], *, title: str = "Export") -> None:
        super().__init__(columns, title=title)
        self._first = True

    def begin(self) -> bytes:
        return b"["

    def write(self, rows: Iterable[Sequence[Any]]) -> bytes:
        parts: list[str] = []
        for row in rows:
            record = {
                name: to_json_value(value) for name, value in zip(self.columns, row, strict=True)
            }
            text = json.dumps(record, default=json_default, ensure_ascii=False)
            parts.append(("\n" if self._first else ",\n") + text)
            self._first = False
        return "".join(parts).encode("utf-8")

    def finish(self) -> Iterator[bytes]:
        yield b"]\n" if self._first else b"\n]\n"
