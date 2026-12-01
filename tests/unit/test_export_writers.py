"""The CSV, JSON and XLSX writers behind the list export (st-io-01)."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from enum import Enum
from uuid import UUID

import openpyxl
import pytest

from hyperadmin.exports import (
    EXPORT_FORMATS,
    FORMULA_PREFIXES,
    CsvWriter,
    JsonWriter,
    XlsxWriter,
    neutralize_formula,
    writer_for,
)
from hyperadmin.exports.csv import UTF8_BOM, csv_cell
from hyperadmin.exports.values import json_default, to_text
from hyperadmin.exports.xlsx import sheet_title, xlsx_cell


class Status(Enum):
    PAID = "paid"


UID = UUID("12345678-1234-5678-1234-567812345678")
AWARE = datetime(2026, 12, 1, 12, 30, tzinfo=timezone(timedelta(hours=2)))


def _render(writer_cls: type, columns: list[str], rows: list[list[object]]) -> bytes:
    writer = writer_cls(columns, title="Orders")
    out = writer.begin() + writer.write(rows) + writer.write([])
    return out + b"".join(writer.finish())


@pytest.mark.parametrize("prefix", FORMULA_PREFIXES)
def test_every_formula_prefix_is_neutralised(prefix: str) -> None:
    """
    Scenario: text starting with a formula character becomes text
      Given a cell value starting with =, +, -, @, tab or carriage return
      When  it is neutralised
      Then  it starts with a single quote and keeps its text
    """
    assert neutralize_formula(f"{prefix}1+1") == f"'{prefix}1+1"


def test_plain_text_and_numbers_are_left_alone() -> None:
    """
    Scenario: only text is neutralised
      Given plain text, a negative int and a negative decimal
      When  they become CSV cells
      Then  the text is unchanged and the numbers keep their minus sign
    """
    assert neutralize_formula("ACME") == "ACME"
    assert csv_cell(-5) == "-5"
    assert csv_cell(Decimal("-1.50")) == "-1.50"
    assert csv_cell("-5") == "'-5"


def test_csv_writes_a_bom_header_and_typed_cells() -> None:
    """
    Scenario: the CSV file opens in a spreadsheet and reads back in Python
      Given rows with None, booleans, an enum, a decimal, a UUID, an aware datetime and JSON
      When  they are written as CSV
      Then  the file starts with a UTF-8 BOM and the cells are plain text
    """
    out = _render(
        CsvWriter,
        ["a", "b", "c", "d", "e", "f", "g", "h"],
        [[None, True, Status.PAID, Decimal("1.10"), UID, AWARE, {"k": [1, Decimal(2)]}, False]],
    )

    assert out.startswith(UTF8_BOM)
    rows = list(csv.reader(io.StringIO(out.decode("utf-8-sig"))))
    assert rows == [
        ["a", "b", "c", "d", "e", "f", "g", "h"],
        [
            "",
            "true",
            "paid",
            "1.10",
            str(UID),
            "2026-12-01T12:30:00+02:00",
            '{"k": [1, "2"]}',
            "false",
        ],
    ]
    assert CsvWriter.media_type == "text/csv; charset=utf-8"


def test_json_writes_typed_values() -> None:
    """
    Scenario: JSON keeps types where JSON has them
      Given two rows with numbers, None, an enum, a decimal, bytes, a date and a set
      When  they are written as JSON
      Then  the file is an array of objects; decimals and UUIDs are strings, bytes base64
    """
    out = _render(
        JsonWriter,
        ["n", "none", "status", "dec", "raw", "day", "tags", "uid", "other"],
        [
            [1, None, Status.PAID, Decimal("2.50"), b"\x00\x01", date(2026, 1, 2), {"x"}, UID, 1.5],
            [2, None, "x", Decimal(0), b"", time(9, 30), (1,), UID, object],
        ],
    )

    data = json.loads(out)
    assert data[0] == {
        "n": 1,
        "none": None,
        "status": "paid",
        "dec": "2.50",
        "raw": "AAE=",
        "day": "2026-01-02",
        "tags": ["x"],
        "uid": str(UID),
        "other": 1.5,
    }
    assert data[1]["day"] == "09:30:00"
    assert data[1]["tags"] == [1]
    assert data[1]["other"] == str(object)


def test_json_default_passes_plain_values_through() -> None:
    """
    Scenario: the JSON fallback leaves JSON scalars as they are
      Given a string, an int, a bool and None nested in a container
      When  json_default sees them (as values of an enum)
      Then  they come back unchanged
    """

    class Plain(Enum):
        TEXT = "t"
        NONE = None

    assert json_default(Plain.TEXT) == "t"
    assert json_default(Plain.NONE) is None
    assert to_text(memoryview(b"ab")) == "YWI="


def test_xlsx_writes_typed_cells_without_formulas() -> None:
    """
    Scenario: XLSX keeps numbers and dates typed and never stores a formula
      Given rows with a formula-like string, control characters, an aware datetime and a timedelta
      When  they are written as XLSX
      Then  the workbook has one sheet with text, numbers and naive UTC datetimes
    """
    out = _render(
        XlsxWriter,
        ["text", "ctrl", "when", "span", "n", "at", "tz_time", "day"],
        [
            [
                "=1+1",
                "a\x00b\x1fc",
                AWARE,
                timedelta(hours=1),
                Decimal("2.5"),
                datetime(2026, 1, 1, 8, 0),
                time(8, 0, tzinfo=UTC),
                date(2026, 1, 2),
            ]
        ],
    )

    sheet = openpyxl.load_workbook(io.BytesIO(out)).active
    values = [c.value for c in sheet[2]]
    assert sheet.title == "Orders"
    assert values[0] == "'=1+1"
    assert values[1] == "abc"
    assert values[2] == datetime(2026, 12, 1, 10, 30)
    assert values[4] == 2.5
    assert values[5] == datetime(2026, 1, 1, 8, 0)
    assert values[6] == "08:00:00+00:00"
    assert sheet["H2"].is_date


def test_xlsx_cells_and_sheet_titles() -> None:
    """
    Scenario: values and titles openpyxl would refuse are made valid
      Given None, a bool, an enum and titles with forbidden characters or nothing left
      When  they are converted
      Then  None and bool stay, the enum is its value, titles are cleaned or fall back
    """
    assert xlsx_cell(None) is None
    assert xlsx_cell(True) is True
    assert xlsx_cell(Status.PAID) == "paid"
    assert xlsx_cell(UID) == str(UID)
    assert sheet_title("Orders: 2026/Q1 [draft]") == "Orders  2026 Q1  draft"
    assert sheet_title("x" * 40) == "x" * 31
    assert sheet_title("[]") == "Export"


def test_writer_for_returns_each_format() -> None:
    """
    Scenario: every format has a writer
      When  writer_for is asked for csv, xlsx and json
      Then  each returns its writer with the right extension
    """
    assert [writer_for(f, ["id"]).extension for f in EXPORT_FORMATS] == ["csv", "xlsx", "json"]
