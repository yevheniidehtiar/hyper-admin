"""XLSX export through an ``openpyxl`` write-only workbook (``pip install hyper-admin[xlsx]``).

Rows go to the sheet's temporary file as they are appended instead of building a
cell object graph, and the finished zip is spooled to disk past a few MiB, so a
large export stays flat in memory. Text that starts like a formula is
neutralised, and characters XML cannot hold are dropped.
"""

from __future__ import annotations

import re
import tempfile
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

from hyperadmin.exports.formula import neutralize_formula
from hyperadmin.exports.values import to_text, unwrap
from hyperadmin.exports.writer import ExportWriter

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence

_CHUNK_BYTES = 64 * 1024
_SPOOL_BYTES = 8 * 1024 * 1024
_SHEET_TITLE_MAX = 31
_SHEET_TITLE_INVALID = re.compile(r"[\[\]:*?/\\]")
#: Control characters an XML 1.0 document cannot contain (openpyxl refuses them).
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def sheet_title(title: str) -> str:
    """``title`` as a valid worksheet title: at most 31 characters, none of ``[]:*?/\\``."""
    cleaned = _SHEET_TITLE_INVALID.sub(" ", title).strip()[:_SHEET_TITLE_MAX].strip()
    return cleaned or "Export"


def xlsx_cell(value: Any) -> Any:
    """``value`` as something openpyxl stores without evaluating it.

    Numbers, booleans and dates stay typed (aware datetimes become naive UTC: Excel has
    no time zones); everything else is text, neutralised against formulas.
    """
    value = unwrap(value)
    if value is None or isinstance(value, bool | int | float | Decimal | timedelta):
        return value
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value
    if isinstance(value, date) or (isinstance(value, time) and value.tzinfo is None):
        return value
    return neutralize_formula(_ILLEGAL_XML.sub("", to_text(value)))


class XlsxWriter(ExportWriter):
    """One worksheet titled after the table, header row first.

    Raises:
        ModuleNotFoundError: ``openpyxl`` is not installed.
    """

    media_type: ClassVar[str] = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    extension: ClassVar[str] = "xlsx"

    def __init__(self, columns: Sequence[str], *, title: str = "Export") -> None:
        from openpyxl import Workbook  # noqa: PLC0415 - optional extra

        super().__init__(columns, title=title)
        self._workbook = Workbook(write_only=True)
        self._sheet = self._workbook.create_sheet(sheet_title(title))

    def begin(self) -> bytes:
        self._sheet.append([xlsx_cell(name) for name in self.columns])
        return b""

    def write(self, rows: Iterable[Sequence[Any]]) -> bytes:
        for row in rows:
            self._sheet.append([xlsx_cell(value) for value in row])
        return b""

    def finish(self) -> Iterator[bytes]:
        with tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES) as spool:
            self._workbook.save(spool)
            spool.seek(0)
            while chunk := spool.read(_CHUNK_BYTES):
                yield chunk
