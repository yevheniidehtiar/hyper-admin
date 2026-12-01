"""Table writers for list exports: CSV, JSON and (with ``openpyxl``) XLSX.

The writers know nothing about models or requests: they take a header and
batches of rows and return bytes, so the list export and the reports plugin can
share them. :func:`available_formats` says which formats this install can write;
XLSX needs the ``xlsx`` extra (``pip install hyper-admin[xlsx]``).
"""

from __future__ import annotations

from importlib.util import find_spec
from typing import TYPE_CHECKING, Literal

from hyperadmin.exports.csv import CsvWriter
from hyperadmin.exports.formula import FORMULA_PREFIXES, neutralize_formula
from hyperadmin.exports.json import JsonWriter
from hyperadmin.exports.writer import ExportWriter
from hyperadmin.exports.xlsx import XlsxWriter

if TYPE_CHECKING:
    from collections.abc import Sequence

#: An export format name, as ``AdminOptions.export_formats`` and ``?format=`` spell it.
ExportFormat = Literal["csv", "xlsx", "json"]

#: Every format, in menu order.
EXPORT_FORMATS: tuple[ExportFormat, ...] = ("csv", "xlsx", "json")

_WRITERS: dict[str, type[ExportWriter]] = {
    "csv": CsvWriter,
    "xlsx": XlsxWriter,
    "json": JsonWriter,
}


class UnsupportedExportFormatError(ValueError):
    """The format is unknown, or needs a package this install does not have."""


def available_formats() -> tuple[ExportFormat, ...]:
    """The formats this install can write: all of them, minus XLSX without ``openpyxl``."""
    has_openpyxl = find_spec("openpyxl") is not None
    return tuple(f for f in EXPORT_FORMATS if f != "xlsx" or has_openpyxl)


def writer_for(fmt: str, columns: Sequence[str], *, title: str = "Export") -> ExportWriter:
    """A new writer of ``fmt`` for ``columns``.

    Raises:
        UnsupportedExportFormatError: ``fmt`` is not in :func:`available_formats`.
    """
    if fmt not in available_formats():
        raise UnsupportedExportFormatError(f"unsupported export format: {fmt!r}")
    return _WRITERS[fmt](columns, title=title)


__all__ = [
    "EXPORT_FORMATS",
    "FORMULA_PREFIXES",
    "CsvWriter",
    "ExportFormat",
    "ExportWriter",
    "JsonWriter",
    "UnsupportedExportFormatError",
    "XlsxWriter",
    "available_formats",
    "neutralize_formula",
    "writer_for",
]
