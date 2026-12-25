"""Read-only form fields (st-doc-02): ``readonly_fields`` and ``get_readonly_fields``."""

from typing import Any

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Field, Relationship, SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from hyperadmin import Admin
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.core.inlines import InlineModelSpec
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.options import AdminOptions
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.views.dynamic import DynamicModelView


class RoCustomer(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    name: str = ""

    def __str__(self) -> str:
        return self.name


class RoOrder(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    order_number: str = "NEW"
    note: str = ""
    status: str = "draft"
    paid: bool = False
    api_token: str = ""
    customer_id: int | None = Field(default=None, foreign_key="rocustomer.id")
    customer: RoCustomer | None = Relationship()
    lines: list["RoLine"] = Relationship()


class RoLine(SQLModel, table=True):
    __table_args__ = {"extend_existing": True}

    id: int | None = Field(default=None, primary_key=True)
    order_id: int | None = Field(default=None, foreign_key="roorder.id")
    product: str
    price: int = 0
    secret: str = ""


class _Admin(ModelAdmin):
    adapter_class = SQLModelAdapter


class _LockWhenSent(_Admin):
    def get_readonly_fields(self, request: Any, instance: Any = None) -> list[str]:
        if instance is not None and instance.status == "sent":
            return ["order_number", "note", "status", "paid", "api_token", "customer_id"]
        return []


@pytest.fixture(autouse=True)
def cleanup_registry():
    site._registry = {}
    yield
    site._registry = {}


@pytest.fixture
def engine(tmp_path):
    eng = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ro.db'}")

    async def setup_database():
        async with eng.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    anyio.run(setup_database)
    return eng


def _seed(engine: Any, *rows: SQLModel) -> None:
    async def _add():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            for row in rows:
                session.add(row)
                await session.commit()

    anyio.run(_add)


def _all(engine: Any, model: type[SQLModel]) -> list[Any]:
    async def _fetch():
        async with AsyncSession(engine) as session:
            return list((await session.exec(select(model))).all())

    return anyio.run(_fetch)


def _mount(
    engine: Any, options: AdminOptions, admin_class: type[ModelAdmin] = _Admin
) -> TestClient:
    app = FastAPI()
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    site.register(RoCustomer, _Admin)
    site.register(RoOrder, admin_class, options=options)
    admin.mount(path="/admin")
    return TestClient(app)


def _order(**values: Any) -> RoOrder:
    defaults = {"id": 1, "order_number": "A-1", "note": "n", "api_token": "s3cret"}
    return RoOrder(**{**defaults, **values})


def test_read_only_field_is_shown_as_text_without_an_input(engine) -> None:
    """
    Scenario: the value is shown, not editable
      Given readonly_fields=["order_number"]
      When  the user opens the edit form
      Then  the order number is shown as text with its label and there is no input for it
    """
    _seed(engine, _order())
    client = _mount(engine, AdminOptions(readonly_fields=["order_number"]))

    html = client.get("/admin/roorder/1/edit").text

    assert 'data-testid="order_number-readonly"' in html
    assert "Order number" in html
    assert "A-1" in html
    assert 'name="order_number"' not in html
    assert 'name="note"' in html


def test_crafted_put_cannot_change_a_read_only_field(engine) -> None:
    """
    Scenario: a crafted request cannot change it
      Given readonly_fields=["order_number"]
      When  a PUT request submits a new order_number
      Then  the stored value does not change
    """
    _seed(engine, _order())
    client = _mount(engine, AdminOptions(readonly_fields=["order_number"]))

    response = client.put(
        "/admin/roorder/1",
        data={"order_number": "HACKED", "note": "changed", "status": "draft"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    (stored,) = _all(engine, RoOrder)
    assert (stored.order_number, stored.note) == ("A-1", "changed")


def test_crafted_post_cannot_set_a_read_only_field_on_create(engine) -> None:
    """
    Scenario: a create request cannot set a read-only field
      Given readonly_fields=["order_number"]
      When  a POST submits an order_number
      Then  the record is stored with the model's default
    """
    client = _mount(engine, AdminOptions(readonly_fields=["order_number"]))

    form = client.get("/admin/roorder/create").text
    response = client.post(
        "/admin/roorder",
        data={"order_number": "HACKED", "note": "x", "status": "draft"},
        follow_redirects=False,
    )

    assert 'name="order_number"' not in form
    assert "NEW" in form
    assert response.status_code == 303
    (stored,) = _all(engine, RoOrder)
    assert stored.order_number == "NEW"


def test_get_readonly_fields_locks_a_sent_record(engine) -> None:
    """
    Scenario: fields lock with the record's state
      Given get_readonly_fields returns every field when the status is "sent"
      When  the user opens a sent record and submits new values
      Then  no field is editable and nothing changes
    """
    _seed(engine, RoCustomer(id=1, name="Acme"), _order(status="sent", customer_id=1, paid=True))
    client = _mount(engine, AdminOptions(), _LockWhenSent)

    html = client.get("/admin/roorder/1/edit").text
    client.put(
        "/admin/roorder/1",
        data={"order_number": "B", "note": "B", "status": "draft", "customer_id": ""},
    )

    for name in ("order_number", "note", "status", "paid", "customer_id"):
        assert f'name="{name}"' not in html
        assert f'data-testid="{name}-readonly"' in html
    assert "Acme" in html
    assert "s3cret" not in html
    (stored,) = _all(engine, RoOrder)
    assert (stored.order_number, stored.status, stored.customer_id) == ("A-1", "sent", 1)
    assert (stored.paid, stored.api_token) == (True, "s3cret")


def test_read_only_sensitive_field_stays_hidden(engine) -> None:
    """
    Scenario: sensitive fields stay hidden even when listed as read-only
      Given readonly_fields=["api_token"]
      When  the user opens and saves the edit form
      Then  the token is neither rendered nor changed
    """
    _seed(engine, _order())
    client = _mount(engine, AdminOptions(readonly_fields=["api_token"]))

    html = client.get("/admin/roorder/1/edit").text
    client.put("/admin/roorder/1", data={"order_number": "A-1", "api_token": "HACKED"})

    assert "api_token" not in html
    assert "s3cret" not in html
    assert _all(engine, RoOrder)[0].api_token == "s3cret"


def test_read_only_values_survive_a_validation_error(engine) -> None:
    """
    Scenario: a re-rendered form keeps showing read-only values
      Given a read-only order_number and a record the user submits an invalid value for
      When  the form is re-rendered
      Then  the stored order number is still shown
    """
    _seed(engine, _order())
    client = _mount(engine, AdminOptions(readonly_fields=["order_number"]))

    response = client.put("/admin/roorder/1", data={"customer_id": "nope"})

    assert response.status_code == 422
    assert "A-1" in response.text


def test_read_only_field_cannot_be_list_editable(engine) -> None:
    """
    Scenario: a read-only field named in list_editable is refused at startup
      Given an admin naming note in both readonly_fields and list_editable
      When  the admin mounts
      Then  it raises
    """
    with pytest.raises(ValueError, match="note"):
        _mount(engine, AdminOptions(readonly_fields=["note"], list_editable=["note"]))


def test_locked_record_refuses_inline_cell_editing(engine) -> None:
    """
    Scenario: the list editor respects a record's lock
      Given list_editable=["note"] and get_readonly_fields locking sent records
      When  the list editor saves note on a sent record
      Then  the response is 403 and the value is unchanged
    """
    _seed(engine, _order(status="sent"))
    client = _mount(engine, AdminOptions(list_editable=["note"]), _LockWhenSent)

    opened = client.get("/admin/roorder/1/inline/note")
    saved = client.post("/admin/roorder/1/inline/note", data={"note": "B"})

    assert (opened.status_code, saved.status_code) == (403, 403)
    assert _all(engine, RoOrder)[0].note == "n"


def test_popup_create_ignores_read_only_values(engine) -> None:
    """
    Scenario: the related-object popup cannot set a read-only field
      Given readonly_fields=["order_number"]
      When  the popup create form posts an order_number
      Then  the record is stored with the model's default
    """
    client = _mount(engine, AdminOptions(readonly_fields=["order_number"]))

    client.post(
        "/admin/roorder/create-popup",
        data={"target": "order_id", "order_number": "HACKED", "status": "draft"},
    )

    assert _all(engine, RoOrder)[0].order_number == "NEW"


def test_class_level_readonly_fields_apply(engine) -> None:
    """
    Scenario: readonly_fields declared on the ModelAdmin class
      Given a ModelAdmin with readonly_fields = ["note"]
      When  the user opens the edit form
      Then  note has no input
    """

    class _ClassLevel(_Admin):
        readonly_fields = ["note"]

    _seed(engine, _order())
    client = _mount(engine, AdminOptions(), _ClassLevel)

    assert 'name="note"' not in client.get("/admin/roorder/1/edit").text


def _inline_options() -> AdminOptions:
    spec = InlineModelSpec(
        model=RoLine,
        fk_field="order_id",
        relationship_name="lines",
        fields=["product", "price", "secret"],
        readonly_fields=["price", "secret"],
    )
    return AdminOptions(inlines=[spec])


def test_read_only_inline_field_is_shown_as_text_and_not_written(engine) -> None:
    """
    Scenario: inline rows honour read-only fields
      Given an inline with readonly_fields=["price", "secret"]
      When  the user opens the order and saves it with a crafted price
      Then  the price is text, the secret is hidden and both keep their stored value
      And   a new row gets the model's default
    """
    _seed(engine, _order(), RoLine(id=1, order_id=1, product="p", price=10, secret="hush"))
    client = _mount(engine, _inline_options())

    html = client.get("/admin/roorder/1/edit").text
    response = client.put(
        "/admin/roorder/1",
        data={
            "order_number": "A-1",
            "status": "draft",
            "roline-0-pk": "1",
            "roline-0-product": "q",
            "roline-0-price": "999",
            "roline-0-secret": "HACKED",
            "roline-1-product": "new",
            "roline-1-price": "999",
        },
        follow_redirects=False,
    )

    assert 'name="roline-0-price"' not in html
    assert 'data-testid="roline-0-price-readonly"' in html
    assert "hush" not in html
    assert response.status_code == 303
    lines = sorted(_all(engine, RoLine), key=lambda line: line.id)
    assert [(line.product, line.price, line.secret) for line in lines] == [
        ("q", 10, "hush"),
        ("new", 0, ""),
    ]


def test_read_only_inline_values_survive_a_validation_error(engine) -> None:
    """
    Scenario: a re-rendered inline row keeps its read-only value
      Given an inline with a read-only price
      When  a row fails validation
      Then  the stored price is still shown
    """
    _seed(engine, _order(), RoLine(id=1, order_id=1, product="p", price=4321))
    client = _mount(engine, _inline_options())

    response = client.put(
        "/admin/roorder/1",
        data={"customer_id": "nope", "roline-0-pk": "1", "roline-0-product": "p"},
    )

    assert response.status_code == 422
    assert "4321" in response.text


def test_read_only_inline_create_ignores_submitted_values(engine) -> None:
    """
    Scenario: creating a parent cannot set a read-only inline field
      Given an inline with a read-only price
      When  a new order is posted with a crafted row price
      Then  the row is stored with the default price
    """
    client = _mount(engine, _inline_options())

    client.post(
        "/admin/roorder",
        data={"status": "draft", "roline-0-product": "p", "roline-0-price": "999"},
    )

    assert [(line.product, line.price) for line in _all(engine, RoLine)] == [("p", 0)]


def test_read_only_relation_hides_the_label_without_view_permission(engine, monkeypatch) -> None:
    """
    Scenario: a read-only relation does not leak a record the user may not view
      Given a read-only customer_id and a user without view permission on customers
      When  the user opens the edit form
      Then  the customer is shown by key only, not by name
    """

    async def _denied(self, request, target) -> bool:
        return False

    _seed(engine, RoCustomer(id=1, name="Acme"), _order(customer_id=1))
    client = _mount(engine, AdminOptions(readonly_fields=["customer_id"]))
    monkeypatch.setattr(DynamicModelView, "_may_view_related", _denied)

    html = client.get("/admin/roorder/1/edit").text

    assert 'data-testid="customer_id-readonly"' in html
    assert "RoCustomer (1)" in html
    assert "Acme" not in html
