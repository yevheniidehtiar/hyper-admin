"""A string ``Enum`` column with no Python class is a select, not a text input (st-mysql-01)."""

from __future__ import annotations

from typing import Literal

from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from hyperadmin.adapters.schema import build_sqlalchemy_schema
from hyperadmin.views.forms import PydanticForm, SelectWidget


class _Base(DeclarativeBase):
    pass


class Tag(_Base):
    __tablename__ = "bare_enum_tag"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(mysql.ENUM("a", "b", "c"), default="a")
    note_kind: Mapped[str | None] = mapped_column(SAEnum("x", "y", name="note_kind"), default=None)
    plain: Mapped[str | None] = mapped_column(default=None)
    numbered: Mapped[int] = mapped_column(SAEnum("1", "2", name="numbered"), default=1)


def _field(name: str, initial: dict[str, object] | None = None):
    return next(f for f in PydanticForm(Tag, initial=initial).fields if f.name == name)


def test_bare_enum_is_typed_as_literal() -> None:
    """
    Scenario: the schema knows the members of a bare ENUM
      Given a mysql.ENUM('a','b','c') column and a nullable Enum('x','y') column
      When  the schema is built
      Then  the annotations are Literal of the members, optional where the column is
    """
    fields = build_sqlalchemy_schema(Tag).model_fields
    assert fields["kind"].annotation == Literal["a", "b", "c"]
    assert fields["note_kind"].annotation == Literal["x", "y"] | None
    assert fields["plain"].annotation == str | None
    # An annotation that is not str is the author's choice and stays.
    assert fields["numbered"].annotation is int


def test_bare_enum_renders_as_a_select_with_its_members() -> None:
    """
    Scenario: a bare ENUM column is a select
      Given a model with a bare ENUM column
      When  the edit form is built with the stored value "b"
      Then  the field is a select offering a, b and c, with b selected
    """
    field = _field("kind", {"kind": "b"})
    assert isinstance(field.widget, SelectWidget)
    assert [c["value"] for c in field.widget.choices] == ["a", "b", "c"]
    assert field.is_selected("b")


def test_nullable_bare_enum_offers_a_blank_option() -> None:
    """
    Scenario: an optional bare ENUM can be cleared
      Given a nullable bare ENUM column
      When  the form is built
      Then  the first option is blank
    """
    field = _field("note_kind")
    assert isinstance(field.widget, SelectWidget)
    assert [c["value"] for c in field.widget.choices] == ["", "x", "y"]


def test_value_outside_the_members_is_a_field_error() -> None:
    """
    Scenario: a value that is not a member is rejected by the form
      Given a bare ENUM column
      When  the form is validated with "d"
      Then  the field has an error and no instance is built
    """
    form = PydanticForm(Tag)
    instance, errors = form.validate({"id": 1, "kind": "d"})
    assert instance is None
    assert "kind" in errors


def test_blank_optional_bare_enum_is_none() -> None:
    """
    Scenario: the blank option stores NULL
      Given a nullable bare ENUM column
      When  the form is validated with the blank option
      Then  the value is None
    """
    instance, errors = PydanticForm(Tag).validate({"id": 1, "kind": "a", "note_kind": ""})
    assert errors == {}
    assert instance is not None
    assert instance.note_kind is None  # type: ignore[attr-defined]
