"""Saving a form reads no relation options: they only matter when a form is shown.

A create or edit submit used to build the relation widgets the way the form page does:
a row estimate per target table and the preloaded options, three queries that nothing
read. A failed submit renders a fresh form, which still loads them.
"""

import re
from typing import Any

import anyio
import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped
from sqlmodel import Field, Relationship, SQLModel, select

from hyperadmin import Admin
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.core.choices import SelectFieldMeta
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.options import AdminOptions
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.views.dynamic import DynamicModelView
from hyperadmin.views.forms import AutocompleteMultiWidget, RelationMultiSelectWidget


class SnCountry(SQLModel, table=True):
    __tablename__ = "test_sncountry"
    id: int | None = Field(default=None, primary_key=True)
    name: str


class SnTrip(SQLModel, table=True):
    __tablename__ = "test_sntrip"
    id: int | None = Field(default=None, primary_key=True)
    title: str
    origin_id: int | None = Field(default=None, foreign_key="test_sncountry.id")

    origin: Mapped[SnCountry | None] = Relationship()


@pytest.fixture(autouse=True)
def _cleanup_registry():
    site._registry = {}
    yield
    site._registry = {}


class _Calls:
    """Counts the option queries a request makes."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.estimates = 0
        self.choices = 0
        estimate = SQLModelAdapter.estimate_row_count
        get_choices = SQLModelAdapter.get_choices

        async def counted_estimate(adapter: SQLModelAdapter) -> int:
            self.estimates += 1
            return await estimate(adapter)

        async def counted_choices(adapter: SQLModelAdapter, *args: Any, **kwargs: Any) -> Any:
            self.choices += 1
            return await get_choices(adapter, *args, **kwargs)

        monkeypatch.setattr(SQLModelAdapter, "estimate_row_count", counted_estimate)
        monkeypatch.setattr(SQLModelAdapter, "get_choices", counted_choices)

    @property
    def total(self) -> int:
        return self.estimates + self.choices


def _engine() -> AsyncEngine:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def setup() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        async with AsyncSession(engine) as session:
            session.add(SnCountry(id=1, name="Country A"))
            session.add(SnCountry(id=2, name="Country B"))
            session.add(SnTrip(id=1, title="Trip", origin_id=1))
            await session.commit()

    anyio.run(setup)
    return engine


def _client(engine: AsyncEngine, **options: Any) -> TestClient:
    app = FastAPI()
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    site.register(
        SnCountry, type("SnCountryAdmin", (ModelAdmin,), {"adapter_class": SQLModelAdapter})
    )
    site.register(
        SnTrip,
        type(
            "SnTripAdmin",
            (ModelAdmin,),
            {"adapter_class": SQLModelAdapter, "options": AdminOptions(**options)},
        ),
    )
    admin.mount(path="/admin")
    return TestClient(app)


def _trip(engine: AsyncEngine, title: str) -> SnTrip | None:
    async def load() -> SnTrip | None:
        async with AsyncSession(engine) as session:
            found = await session.execute(select(SnTrip).where(SnTrip.title == title))
            return found.scalars().first()

    return anyio.run(load)


def test_create_submit_reads_no_relation_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a valid create submit reads no relation options
      Given a trip admin whose origin is a preloaded foreign key
      When  a valid trip is POSTed to the create endpoint
      Then  the trip is saved with its origin
      And   no row estimate and no option query ran
    """
    engine = _engine()
    client = _client(engine)
    calls = _Calls(monkeypatch)

    resp = client.post(
        "/admin/sntrip", data={"title": "New trip", "origin_id": "2"}, follow_redirects=False
    )

    assert resp.status_code == 303
    saved = _trip(engine, "New trip")
    assert saved is not None
    assert saved.origin_id == 2
    assert calls.total == 0


def test_edit_submit_reads_no_relation_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a valid edit submit reads no relation options
      Given a stored trip whose origin is a preloaded foreign key
      When  the trip is saved with another origin
      Then  the new origin is stored
      And   no row estimate and no option query ran
    """
    engine = _engine()
    client = _client(engine)
    calls = _Calls(monkeypatch)

    resp = client.put(
        "/admin/sntrip/1", data={"title": "Trip", "origin_id": "2"}, follow_redirects=False
    )

    assert resp.status_code == 303
    saved = _trip(engine, "Trip")
    assert saved is not None
    assert saved.origin_id == 2
    assert calls.total == 0


def test_popup_submit_reads_no_relation_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a valid create-popup submit reads no relation options
      Given a trip admin whose origin is a preloaded foreign key
      When  a valid trip is POSTed to the create-popup endpoint
      Then  the trip is saved
      And   no row estimate and no option query ran
    """
    engine = _engine()
    client = _client(engine)
    calls = _Calls(monkeypatch)

    resp = client.post(
        "/admin/sntrip/create-popup",
        data={"target": "trip_id", "title": "Popup trip", "origin_id": "1"},
    )

    assert resp.status_code == 200
    assert "hyperadminPopupCreated" in resp.headers["HX-Trigger"]
    assert _trip(engine, "Popup trip") is not None
    assert calls.total == 0


def test_failed_create_submit_still_shows_the_options(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a failed create submit re-renders the form with its options
      Given a trip admin whose origin is a preloaded foreign key
      When  a trip without its required title field is POSTed
      Then  the form is re-rendered with status 422
      And   both countries are options, the submitted one selected
    """
    client = _client(_engine())
    calls = _Calls(monkeypatch)

    resp = client.post("/admin/sntrip", data={"origin_id": "2"})

    assert resp.status_code == 422
    assert "Country A" in resp.text
    assert re.search(r'<option value="2"\s*selected>', resp.text)
    assert calls.choices == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("autocomplete", "kind"),
    [(False, RelationMultiSelectWidget), (True, AutocompleteMultiWidget)],
)
async def test_submit_widgets_keep_the_widget_kind(
    monkeypatch: pytest.MonkeyPatch, autocomplete: bool, kind: type
) -> None:
    """
    Scenario: the widgets a submit is read with keep their kind
      Given a many-to-many relation field, with or without autocomplete
      When  the relation widgets are built for reading a submit
      Then  the field gets the same multi-select widget kind as on the form page
      And   it carries no options
    """
    view = DynamicModelView(
        adapter=SQLModelAdapter(SnTrip, engine=create_async_engine("sqlite+aiosqlite:///:memory:")),
        options=AdminOptions(use_autocomplete_widget=autocomplete),
        templates=Jinja2Templates(directory="src/hyperadmin/templates"),
        app_label=None,
    )
    monkeypatch.setattr(
        "hyperadmin.views.dynamic.relations.classify_field",
        lambda *_: SelectFieldMeta(choices_source="relation", preload=True, multiple=True),
    )
    calls = _Calls(monkeypatch)

    widgets = await view._build_relation_widgets(field_names=["origin_id"], submitted=True)

    assert isinstance(widgets["origin_id"], kind)
    assert widgets["origin_id"].choices == []
    assert calls.total == 0
