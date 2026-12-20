"""The cheaper page render writes the same HTML, byte for byte.

Two changes cut the fixed cost of rendering a page: ``TemplateGlobals`` (a template's
globals with a ``keys()`` view Jinja compares in C on every ``{% import %}``) and
``components/table_body.html`` working out the row-invariant labels once instead of per
row. Neither may change a byte of output.

How the proof works: each page is rendered once over HTTP while its template name and
context are captured. The same context is then rendered in-process by two environments
that share loaders, filters, globals and extensions:

- the admin's environment as shipped (``TemplateGlobals``, current templates);
- a reference overlay with Jinja's own ``make_globals`` (plain ``ChainMap``) and the rows
  template as it was before the change (``template_identity/table_body_before.html``).

The same context object goes to both renders, so per-request values (CSRF token, URLs,
dates) are equal and the comparison needs no normalising. If you change the rows markup on
purpose, make the same change in ``table_body_before.html``.
"""

from __future__ import annotations

from collections import ChainMap
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jinja2 import ChoiceLoader, DictLoader, Environment
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlmodel import Field, SQLModel

from hyperadmin import Admin
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.views.template_globals import TemplateGlobals, install_template_globals

ROWS_BEFORE = (Path(__file__).parent / "template_identity" / "table_body_before.html").read_text()


class IdentityCustomer(SQLModel, table=True):
    __tablename__ = "test_identity_customer"
    id: int | None = Field(default=None, primary_key=True)
    name: str


class IdentityOrder(SQLModel, table=True):
    __tablename__ = "test_identity_order"
    id: int | None = Field(default=None, primary_key=True)
    number: str
    status: str = "new"
    customer_id: int | None = Field(default=None, foreign_key="test_identity_customer.id")
    created_on: date
    total: Decimal = Decimal(0)
    tax: float = 0.0
    paid: bool = False
    notes: str | None = None
    quantity: int = 0


class IdentityOrderAdmin(ModelAdmin):
    adapter_class = SQLModelAdapter
    list_display = ["number", "status", "customer_id", "created_on", "total", "paid", "notes"]
    list_editable = ["paid"]


class IdentityCustomerAdmin(ModelAdmin):
    adapter_class = SQLModelAdapter


@pytest.fixture
def captured() -> Any:
    """An admin with seeded orders; yields ``{page: (admin, template name, context)}``."""
    site._registry = {}
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        async with AsyncSession(engine) as session:
            session.add(IdentityCustomer(name="Ada & Co <b>"))
            await session.commit()
            for i in range(6):
                session.add(
                    IdentityOrder(
                        number=f"SO-{i}",
                        status=["new", "paid"][i % 2],
                        customer_id=1,
                        created_on=date(2026, 1, 1 + i),
                        total=Decimal("12.50") * i,
                        tax=0.2,
                        paid=bool(i % 2),
                        notes=None if i % 3 else "a <note> & more",
                        quantity=i,
                    )
                )
            await session.commit()

    anyio.run(seed)
    app = FastAPI()
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    site.register(IdentityOrder, IdentityOrderAdmin)
    site.register(IdentityCustomer, IdentityCustomerAdmin)
    admin.mount(path="/admin")

    pages: dict[str, tuple[Admin, str, dict[str, Any]]] = {}
    original = admin.templates.TemplateResponse
    last: dict[str, Any] = {}

    def capture(request: Any, name: str, context: Any = None, *args: Any, **kw: Any) -> Any:
        last["call"] = (name, {**(context or {}), "request": request})
        return original(request, name, context, *args, **kw)

    admin.templates.TemplateResponse = capture  # type: ignore[method-assign]
    with TestClient(app) as client:
        for page, url in {
            "list": "/admin/identityorder/",
            "detail": "/admin/identityorder/2",
            "create": "/admin/identityorder/create",
            "edit": "/admin/identityorder/2/edit",
        }.items():
            response = client.get(url)
            assert response.status_code == 200, (page, response.text[:300])
            name, context = last["call"]
            for processor in admin.templates.context_processors:
                context.update(processor(context["request"]))
            pages[page] = (admin, name, context)
        yield pages
    site._registry = {}


def _reference(env: Environment) -> Environment:
    """``env`` as before the change: Jinja's own globals and the old rows template."""
    ref = env.overlay(
        loader=ChoiceLoader(
            [DictLoader({"components/table_body.html": ROWS_BEFORE}), env.loader]  # type: ignore[list-item]
        ),
        cache_size=400,
    )
    ref.__dict__.pop("make_globals", None)
    return ref


def _both(env: Environment, name: str, context: dict[str, Any]) -> tuple[str, str]:
    shipped_template = env.get_template(name)
    before_template = _reference(env).get_template(name)
    assert isinstance(shipped_template.globals, TemplateGlobals)
    assert type(before_template.globals) is ChainMap
    return shipped_template.render(context), before_template.render(context)


@pytest.mark.parametrize("page", ["list", "detail", "create", "edit"])
def test_main_page_html_is_unchanged(captured: Any, page: str) -> None:
    """
    Scenario: the list, detail, create and edit pages render the same bytes as before
      Given an admin with an order model of ten fields, a foreign key and six rows
      When  a page's captured context is rendered by the shipped and the reference environment
      Then  both renders are equal, character for character
    """
    admin, name, context = captured[page]

    shipped, before = _both(admin.templates.env, name, context)

    assert shipped == before
    assert len(shipped) > 10_000


_ROW_VARIANTS: dict[str, dict[str, Any]] = {
    "no bulk actions": {"bulk_actions": []},
    "no editable columns": {"list_editable": []},
    "may not delete": {"user_can_delete": False},
    "every column editable": {
        "list_editable": ["number", "status", "customer_id", "created_on", "total", "paid", "notes"]
    },
    "detail row target": {"row_target": "detail", "pk_attr": "id"},
    "export note over the cap": {
        "export": {"formats": ["csv"], "query": "q=a&b", "max_rows": 3, "total": 6}
    },
    "export note on a keyset list": {
        "export": {"formats": ["csv"], "query": "", "max_rows": 3, "total": None}
    },
    "labelled columns": {"field_labels": {"number": "No. <1>", "total": "Sum"}},
}


@pytest.mark.parametrize("variant", list(_ROW_VARIANTS))
def test_list_rows_html_is_unchanged(captured: Any, variant: str) -> None:
    """
    Scenario: every branch of the list rows renders the same bytes as before
      Given the list page context with one setting changed (bulk actions, delete, inline
            editing, row target, export note, column labels)
      When  components/table_body.html renders it in the shipped and the reference environment
      Then  both renders are equal, character for character
    """
    admin, _name, context = captured["list"]

    shipped, before = _both(
        admin.templates.env, "components/table_body.html", {**context, **_ROW_VARIANTS[variant]}
    )

    assert shipped == before
    assert 'data-testid="list-row"' in shipped


def test_admin_templates_get_template_globals(captured: Any) -> None:
    """
    Scenario: the admin's templates use TemplateGlobals
      Given an Admin built with default settings
      When  a template is loaded from its environment
      Then  the template's globals are a TemplateGlobals over the environment globals
    """
    admin, _name, _context = captured["list"]

    template = admin.templates.env.get_template("base.html")

    assert isinstance(template.globals, TemplateGlobals)
    assert template.globals.maps[1] is admin.templates.env.globals


def test_template_globals_keys_cover_every_map() -> None:
    """
    Scenario: keys() lists the keys of every map once
      Given template globals {"a", "b"} over environment globals {"b", "c"}
      When  keys() is called
      Then  it is the dict keys view {"a", "b", "c"}, as on a plain ChainMap
      And   a set minus it keeps only the keys no map holds
    """
    chained = TemplateGlobals({"a": 1, "b": 2}, {"b": 3, "c": 4})

    keys = chained.keys()

    assert type(keys) is type({}.keys())
    assert set(keys) == set(ChainMap({"a": 1, "b": 2}, {"b": 3, "c": 4}).keys())
    assert {"a", "c", "z"} - keys == {"z"}
    assert chained["b"] == 2


def test_install_template_globals_follows_later_environment_globals() -> None:
    """
    Scenario: a global added after install is visible to templates and imports
      Given an environment with install_template_globals and a macro file that reads `late`
      When  `late` is added to the environment globals and a page imports the macro
      Then  the page renders the late global, as with Jinja's own globals
      And   template-specific globals overlay the environment globals
    """
    env = Environment(
        loader=DictLoader(
            {
                "macros.html": "{% macro show() %}[{{ late }}]{% endmacro %}",
                "page.html": '{% from "macros.html" import show %}{{ show() }}{{ own }}',
            }
        )
    )
    install_template_globals(env)
    env.globals["late"] = "L"

    page = env.get_template("page.html", globals={"own": "O"})

    assert isinstance(page.globals, TemplateGlobals)
    assert page.render() == "[L]O"
    assert set(page.globals.keys()) >= {"late", "own", "range"}
