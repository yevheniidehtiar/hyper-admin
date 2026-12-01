"""CSV export: UTF-8 with a byte-order mark, formula cells neutralised."""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING, Any, ClassVar

from hyperadmin.exports.formula import neutralize_formula
from hyperadmin.exports.values import is_text, to_text
from hyperadmin.exports.writer import ExportWriter

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

#: UTF-8 byte-order mark. Excel reads a CSV without it in the legacy code page, which garbles
#: every non-ASCII name; Python reads it back with ``encoding="utf-8-sig"``.
UTF8_BOM = b"\xef\xbb\xbf"


def csv_cell(value: Any) -> str:
    """``value`` as CSV cell text; text that starts like a formula gets a leading ``'``."""
    text = to_text(value)
    return neutralize_formula(text) if is_text(value) else text


class CsvWriter(ExportWriter):
    """Comma-separated values, ``\\r\\n`` line ends (RFC 4180), header first."""

    media_type: ClassVar[str] = "text/csv; charset=utf-8"
    extension: ClassVar[str] = "csv"

    def __init__(self, columns: Sequence[str], *, title: str = "Export") -> None:
        super().__init__(columns, title=title)
        self._buffer = io.StringIO()
        self._csv = csv.writer(self._buffer)

    def _flush(self) -> bytes:
        text = self._buffer.getvalue()
        self._buffer.seek(0)
        self._buffer.truncate()
        return text.encode("utf-8")

    def begin(self) -> bytes:
        self._csv.writerow([csv_cell(name) for name in self.columns])
        return UTF8_BOM + self._flush()

    def write(self, rows: Iterable[Sequence[Any]]) -> bytes:
        for row in rows:
            self._csv.writerow([csv_cell(value) for value in row])
        return self._flush()

    def finish(self) -> Iterator[bytes]:
        return iter(())
