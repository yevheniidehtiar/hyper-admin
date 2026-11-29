"""Columns whose text form is not ``str(value)``: JSON, bytes, MySQL ``SET``, nullable booleans.

Found by running the MySQL example (``examples/mysql/probe.py``): an edit form that is posted
back unchanged must leave the row unchanged. A ``dict`` was shown as a Python repr and then
rejected, a ``bytes`` value was written back as its repr, a ``SET`` was capped to the length
of its longest member, and a ``NULL`` boolean became ``False``.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from hyperadmin.adapters.schema import build_sqlalchemy_schema
from hyperadmin.views.dynamic import DynamicModelView
from hyperadmin.views.forms import (
    CheckboxInput,
    EncodedTextarea,
    HexTextarea,
    JsonTextarea,
    PydanticForm,
    _is_json_annotation,
)


class _Base(DeclarativeBase):
    pass


class Doc(_Base):
    __tablename__ = "encoded_doc"

    id: Mapped[int] = mapped_column(primary_key=True)
    meta: Mapped[dict[str, Any] | None] = mapped_column(mysql.JSON, default=None)
    items: Mapped[list[Any]] = mapped_column(mysql.JSON, default=list)
    blob: Mapped[bytes | None] = mapped_column(mysql.BLOB, default=None)
    tags: Mapped[str | None] = mapped_column(mysql.SET("x", "y", "z"), default=None)
    flag: Mapped[bool | None] = mapped_column(default=None)


class _Multi:
    """The slice of ``starlette.FormData`` that ``_extract_form_data`` reads."""

    def __init__(self, data: dict[str, str]) -> None:
        self._data = data

    def items(self) -> Any:
        return self._data.items()

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def getlist(self, key: str) -> list[str]:
        return [self._data[key]] if key in self._data else []

    def __iter__(self) -> Any:
        return iter(self._data)

    def keys(self) -> Any:
        return self._data.keys()

    def __getitem__(self, key: str) -> str:
        return self._data[key]


def _form(initial: dict[str, Any] | None = None) -> PydanticForm:
    return PydanticForm(Doc, initial=initial)


def _widget(name: str) -> Any:
    return next(f.widget for f in _form().fields if f.name == name)


def test_dict_list_and_bytes_columns_get_encoded_widgets() -> None:
    """
    Scenario: structured and binary columns are not plain text inputs
      Given a model with JSON, list and BLOB columns
      When  the form picks a widget for each
      Then  JSON columns get a JSON textarea and the BLOB a hex textarea
    """
    assert isinstance(_widget("meta"), JsonTextarea)
    assert isinstance(_widget("items"), JsonTextarea)
    assert isinstance(_widget("blob"), HexTextarea)


def test_base_encoder_is_abstract() -> None:
    """
    Scenario: the base textarea does not know an encoding
      Given the EncodedTextarea base class
      When  it is asked to encode or parse
      Then  it raises NotImplementedError
    """
    with pytest.raises(NotImplementedError):
        EncodedTextarea.encode({})
    with pytest.raises(NotImplementedError):
        EncodedTextarea.parse("{}")


@pytest.mark.parametrize(
    ("widget", "value", "shown"),
    [
        (JsonTextarea, None, ""),
        (JsonTextarea, '{"typed": ', '{"typed": '),
        (JsonTextarea, {"a": "☃"}, '{\n  "a": "☃"\n}'),
        (HexTextarea, b"\xde\xad", "dead"),
        (HexTextarea, "zz", "zz"),
    ],
)
def test_dump_shows_the_encoded_value_or_the_text_as_typed(
    widget: type[EncodedTextarea], value: Any, shown: str
) -> None:
    """
    Scenario: the textarea shows JSON or hex, and keeps text a failed submit sent back
      Given a stored value, nothing, or text the user typed
      When  the widget dumps it
      Then  stored values are encoded, typed text is unchanged and nothing is empty
    """
    assert widget.dump(value) == shown


def test_json_and_hex_text_is_parsed_before_validation() -> None:
    """
    Scenario: submitted JSON and hex become a dict, a list and bytes
      Given a form with JSON and BLOB columns
      When  it validates text for each
      Then  the instance holds the parsed values
    """
    form = _form()
    instance, errors = form.validate(
        {"meta": '{"a": [1, 2]}', "items": "[1, null]", "blob": "dead beef", "id": 1}
    )
    assert errors == {}
    assert instance is not None
    assert instance.meta == {"a": [1, 2]}  # type: ignore[attr-defined]
    assert instance.items == [1, None]  # type: ignore[attr-defined]
    assert instance.blob == b"\xde\xad\xbe\xef"  # type: ignore[attr-defined]


def test_invalid_json_and_hex_are_field_errors() -> None:
    """
    Scenario: text that is not JSON or hex is reported on its field
      Given a form with JSON and BLOB columns
      When  it validates broken JSON and non-hex text
      Then  each field reports its own error and error type
    """
    form = _form()
    instance, errors = form.validate({"meta": "{nope", "blob": "xyz", "id": 1})
    assert instance is None
    assert [str(m) for m in errors["meta"]] == ["Enter valid JSON"]
    assert [str(m) for m in errors["blob"]] == ["Enter hexadecimal digits"]
    assert form.error_types["meta"] == ["json_invalid"]
    assert form.error_types["blob"] == ["bytes_invalid"]


def test_blank_json_and_hex_stay_blank() -> None:
    """
    Scenario: an empty JSON or hex box is NULL, not a parse error
      Given optional JSON and BLOB columns
      When  the form is submitted with them empty
      Then  validation passes and both are None
    """
    instance, errors = _form().validate({"meta": "", "blob": "  ", "id": 1})
    assert errors == {}
    assert instance is not None
    assert instance.meta is None  # type: ignore[attr-defined]


def test_set_value_is_shown_as_comma_separated_text() -> None:
    """
    Scenario: a MySQL SET value is shown as text, not as a Python set
      Given a stored SET value of {'z', 'x'}
      When  the edit form is built
      Then  the field value is "x,z"
    """
    field = next(f for f in _form({"tags": {"z", "x"}}).fields if f.name == "tags")
    assert field.value == "x,z"


def test_set_column_has_no_max_length() -> None:
    """
    Scenario: a SET column accepts several members
      Given a SET('x', 'y', 'z') column, whose type length is 1
      When  the schema is built and "x,z" is validated
      Then  it is accepted
    """
    schema = build_sqlalchemy_schema(Doc)
    assert schema.model_validate({"id": 1, "tags": "x,z"}).tags == "x,z"  # type: ignore[attr-defined]


def test_checkbox_keeps_a_stored_null() -> None:
    """
    Scenario: an untouched nullable boolean stays NULL
      Given a boolean whose stored value is NULL, rendered with a marker
      When  the form is posted with the box unchecked and the marker present
      Then  the extracted value is None, not False
    """
    form = _form({"flag": None})
    field = next(f for f in form.fields if f.name == "flag")
    assert isinstance(field.widget, CheckboxInput)
    assert field.keeps_null is True
    data = DynamicModelView._extract_form_data(_Multi({"flag__null": "1"}), form)
    assert data["flag"] is None


def test_checkbox_unchecked_without_marker_is_false() -> None:
    """
    Scenario: an unchecked box is still False when the stored value was not NULL
      Given a boolean stored as True, rendered without the marker
      When  the form is posted with the box unchecked
      Then  the extracted value is False
    """
    form = _form({"flag": True})
    field = next(f for f in form.fields if f.name == "flag")
    assert field.keeps_null is False
    data = DynamicModelView._extract_form_data(_Multi({}), form)
    assert data["flag"] is False


def test_create_form_has_no_null_marker() -> None:
    """
    Scenario: a create form never carries the NULL marker
      Given a form with no initial values
      When  its boolean field is built
      Then  keeps_null is False
    """
    field = next(f for f in _form().fields if f.name == "flag")
    assert field.keeps_null is False


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (dict, True),
        (list[int], True),
        (dict | list | Any, True),
        (int | str, False),
        (str, False),
    ],
)
def test_json_annotation_detection(annotation: Any, expected: bool) -> None:
    """
    Scenario: only dict and list annotations, bare or in a union, are JSON
      Given the annotation of a field
      When  the form asks whether it holds JSON
      Then  dict, list and unions with them are JSON, other types are not
    """
    assert _is_json_annotation(annotation) is expected
