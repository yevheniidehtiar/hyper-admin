"""Computed ``list_display`` columns (st-doc-03): admin methods marked with ``@column``."""

from typing import Any
from unittest import mock

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from markupsafe import Markup
from sqlalchemy import ForeignKey, event, func
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlmodel import Field, SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hyperadmin import Admin
from hyperadmin.adapters.sqlalchemy import SQLAlchemyAdapter
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.core.adapters import BaseAdapter
from hyperadmin.core.columns import column
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.options import AdminOptions
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings


class CcOrder(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    code: str = ""
    price: int = 0
    cost: int = 0


class CcLine(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    order_id: int = Field(foreign_key="ccorder.id")


class CcPair(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    left: int = Field(primary_key=True)
    right: int = Field(primary_key=True)


class _Base(DeclarativeBase):
    pass


class _Sa:
    """SQLAlchemy twins of the models above, under the same class names (and URLs)."""

    class CcOrder(_Base):
        __tablename__ = "saccorder"

        id: Mapped[int] = mapped_column(primary_key=True)
        code: Mapped[str] = mapped_column(default="")
        price: Mapped[int] = mapped_column(default=0)
        cost: Mapped[int] = mapped_column(default=0)

    class CcLine(_Base):
        __tablename__ = "saccline"

        id: Mapped[int] = mapped_column(primary_key=True)
        order_id: Mapped[int] = mapped_column(ForeignKey("saccorder.id"))


def _line_count(order: Any, line: Any) -> Any:
    return (
        select(func.count())
        .select_from(line)
        .where(line.order_id == order.id)
        .correlate(order)
        .scalar_subquery()
    )


_LINE_COUNT = _line_count(CcOrder, CcLine)


def _admin_for(counted: Any) -> type[ModelAdmin]:
    class _Columns(ModelAdmin):
        @column(label="Margin")
        def margin(self, obj: Any) -> int:
            return obj.price - obj.cost

        @column(label="Lines", expression=counted)
        def line_count(self, obj: Any, value: int) -> str:
            return f"{value} lines"

        @column(order_by="cost")
        def spent(self, obj: Any) -> str:
            return f"spent {obj.cost}"

        @column()
        def badge(self, obj: Any) -> Markup:
            return Markup("<b>{}</b>").format(obj.code)

        @column()
        def raw(self, obj: Any) -> str:
            return f"<i>{obj.code}</i>"

    return _Columns


_SQLMODEL = (CcOrder, CcLine, _admin_for(_LINE_COUNT))
_SQLALCHEMY = (_Sa.CcOrder, _Sa.CcLine, _admin_for(_line_count(_Sa.CcOrder, _Sa.CcLine)))


@pytest.fixture(autouse=True)
def cleanup_registry():
    site._registry = {}
    yield
    site._registry = {}


@pytest.fixture
def engine(tmp_path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'cc.db'}")

    async def setup_database():
        async with eng.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
            await conn.run_sync(_Base.metadata.create_all)
        async with AsyncSession(eng) as session:
            # (code, price, cost, number of lines)
            for code, price, cost, lines in [("A", 10, 1, 2), ("B", 20, 9, 0), ("C", 30, 5, 3)]:
                for order_model, line_model, _ in (_SQLMODEL, _SQLALCHEMY):
                    order = order_model(code=code, price=price, cost=cost)
                    session.add(order)
                    await session.commit()
                    await session.refresh(order)
                    for _n in range(lines):
                        session.add(line_model(order_id=order.id))
                    await session.commit()

    anyio.run(setup_database)
    return eng


_COLUMNS = ["code", "margin", "line_count", "spent", "badge", "raw"]


@pytest.fixture(params=[_SQLMODEL, _SQLALCHEMY], ids=["sqlmodel", "sqlalchemy"])
def backend(request):
    return request.param


def _mount(engine: Any, backend: tuple[Any, Any, Any], **options: Any) -> TestClient:
    app = FastAPI()
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    options.setdefault("list_display", _COLUMNS)
    model, _, admin_class = backend
    site.register(model, admin_class, options=AdminOptions(**options))
    admin.mount(path="/admin")
    return TestClient(app)


def _codes(html: str) -> list[str]:
    """The ``badge`` column's values in page order."""
    return [part.split("</b>")[0] for part in html.split("<b>")[1:]]


def test_computed_column_is_listed_under_its_label(engine, backend) -> None:
    """
    Scenario: a computed column is listed
      Given an admin method margin marked with @column(label="Margin")
      When  the user opens the list
      Then  a "Margin" column shows the method's result for each row
    """
    html = _mount(engine, backend).get("/admin/ccorder").text

    assert "Margin" in html
    for margin in ("9", "11", "25"):
        assert f">{margin}</td>" in html


def test_expression_value_is_passed_to_the_method_with_one_query(engine, backend) -> None:
    """
    Scenario: a column with an expression costs no query per row
      Given a "Lines" column declared with a count expression
      When  the user opens the list
      Then  each row shows its count and one query reads all of them
    """
    client = _mount(engine, backend)
    statements: list[str] = []

    def _record(conn, cursor, statement, *args):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _record)
    html = client.get("/admin/ccorder").text

    assert "2 lines" in html
    assert "0 lines" in html
    assert "3 lines" in html
    assert len([s for s in statements if "ccline" in s.lower()]) == 1


@pytest.mark.parametrize(
    ("sort_by", "direction", "expected"),
    [
        ("line_count", "asc", ["B", "A", "C"]),
        ("line_count", "desc", ["C", "A", "B"]),
        ("spent", "asc", ["A", "C", "B"]),
        ("spent", "desc", ["B", "C", "A"]),
    ],
)
def test_computed_column_sorts_in_the_database(
    engine, backend, sort_by, direction, expected
) -> None:
    """
    Scenario: a computed column is sortable
      Given a column declared with an expression or an order_by field
      When  the user sorts by it, ascending or descending
      Then  the rows come in that order
    """
    client = _mount(engine, backend)

    html = client.get(f"/admin/ccorder?sort_by={sort_by}&sort_direction={direction}").text

    assert _codes(html) == expected


def test_sorting_by_expression_holds_during_a_search(engine, backend) -> None:
    """
    Scenario: search and sort on a computed column together
      Given search_fields=["code"]
      When  the user searches and sorts by the "Lines" column
      Then  the matching rows are listed in that order
    """
    client = _mount(engine, backend, search_fields=["code"])

    html = client.get("/admin/ccorder?search=C&sort_by=line_count&sort_direction=desc").text

    assert _codes(html) == ["C"]


def test_cursor_pagination_sorts_by_expression_as_offset_pages(engine) -> None:
    """
    Scenario: a computed sort on a cursor-paged list
      Given pagination_mode="cursor"
      When  the user sorts by an expression column
      Then  the rows come sorted in a page-numbered list
    """
    client = _mount(engine, _SQLMODEL, pagination_mode="cursor")

    with pytest.warns(UserWarning, match="OFFSET"):
        html = client.get("/admin/ccorder?sort_by=line_count&sort_direction=desc").text

    assert _codes(html) == ["C", "A", "B"]


def test_a_column_without_sort_has_no_sort_link(engine, backend) -> None:
    """
    Scenario: only sortable columns offer sorting
      Given a computed column with neither expression nor order_by
      When  the user opens the list
      Then  its header is plain text while the others are links
    """
    html = _mount(engine, backend).get("/admin/ccorder").text

    assert 'data-testid="sort-margin"' not in html
    assert 'data-testid="sort-line_count"' in html
    assert 'data-testid="sort-spent"' in html


def test_returned_text_is_escaped_unless_marked_safe(engine, backend) -> None:
    """
    Scenario: returned text is escaped
      Given one column returning a str with markup and one returning Markup
      When  the user opens the list
      Then  only the Markup is rendered as HTML
    """
    html = _mount(engine, backend).get("/admin/ccorder").text

    assert "&lt;i&gt;A&lt;/i&gt;" in html
    assert "<i>A</i>" not in html
    assert "<b>A</b>" in html


def test_export_writes_computed_columns_as_plain_text(engine, backend) -> None:
    """
    Scenario: the export has the computed columns
      Given a list with computed columns
      When  the user exports it as CSV sorted by one of them
      Then  the file has their names and values, in order, without markup
    """
    client = _mount(engine, backend)

    text = client.get(
        "/admin/ccorder/export?format=csv&sort_by=line_count&sort_direction=asc"
    ).text.splitlines()

    assert text[0].lstrip("\ufeff").split(",") == _COLUMNS
    assert text[1].startswith("B,11,0 lines,spent 9,B,")


def test_label_defaults_to_the_method_name(engine) -> None:
    """
    Scenario: a column without a label
      Given @column() on a method named badge
      When  the user opens the list
      Then  the header reads "Badge"
    """
    html = _mount(engine, _SQLMODEL).get("/admin/ccorder").text

    assert "Badge" in html


def test_computed_column_cannot_be_list_editable(engine) -> None:
    """
    Scenario: a computed column has nothing to edit
      Given list_editable names a computed column
      When  the model is mounted
      Then  a ValueError names the column
    """
    with pytest.raises(ValueError, match="margin"):
        _mount(engine, _SQLMODEL, list_editable=["margin"])


def test_expression_column_needs_a_single_primary_key(engine) -> None:
    """
    Scenario: expression columns on a composite key
      Given a model with a two-column primary key and an expression column
      When  the admin is mounted
      Then  a ValueError says composite keys are not supported
    """

    class _PairAdmin(ModelAdmin):
        @column(expression=CcPair.left + CcPair.right)
        def total(self, obj: CcPair, value: int) -> int:
            return value

    app = FastAPI()
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    site.register(CcPair, _PairAdmin, options=AdminOptions(list_display=["total"]))

    with pytest.raises(ValueError, match="composite"):
        admin.mount(path="/admin")


def test_async_column_method_is_refused() -> None:
    """
    Scenario: column methods are synchronous
      Given an async method
      When  it is decorated with @column
      Then  a TypeError is raised
    """

    async def total(self: Any, obj: Any) -> int:
        return 0

    with pytest.raises(TypeError, match="synchronous"):
        column()(total)


def test_expression_and_order_by_together_are_refused() -> None:
    """
    Scenario: a column has one sort key
      Given both expression and order_by
      When  the decorator is built
      Then  a ValueError is raised
    """
    with pytest.raises(ValueError, match="order_by"):
        column(expression=_LINE_COUNT, order_by="code")


@pytest.mark.parametrize("target", ["missing", "cost"])
def test_order_by_must_name_a_visible_field(engine, target) -> None:
    """
    Scenario: order_by an unknown or sensitive field
      Given @column(order_by=...) naming no field, or a sensitive one
      When  the admin is mounted
      Then  a ValueError names it
    """

    class _Bad(ModelAdmin):
        @column(order_by=target)
        def shown(self, obj: CcOrder) -> str:
            return obj.code

    app = FastAPI()
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    options = AdminOptions(list_display=["shown"], sensitive_fields={"cost": True})
    site.register(CcOrder, _Bad, options=options)

    with pytest.raises(ValueError, match=target):
        admin.mount(path="/admin")


def test_a_custom_adapter_without_column_values_says_so() -> None:
    """
    Scenario: expression columns need adapter support
      Given an adapter that does not implement column_values
      When  it is asked for expression values
      Then  NotImplementedError is raised
    """
    with pytest.raises(NotImplementedError):
        anyio.run(BaseAdapter.column_values, object(), [1], {})


def test_each_backend_runs_its_own_adapter(engine, backend) -> None:
    """
    Scenario: both adapters are exercised
      Given a SQLModel model and a plain SQLAlchemy model
      When  each is mounted
      Then  the expressions are read by that model's adapter
    """
    model = backend[0]
    expected = SQLModelAdapter if backend is _SQLMODEL else SQLAlchemyAdapter
    with mock.patch.object(
        expected, "column_values", autospec=True, side_effect=expected.column_values
    ) as read:
        _mount(engine, backend).get("/admin/ccorder")

    assert read.call_count == 1
    assert read.call_args.args[0].model is model
