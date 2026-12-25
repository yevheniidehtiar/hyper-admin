"""Unit tests for collective bulk actions (``@action(bulk=True, collective=True)``)."""

from __future__ import annotations

from typing import Any

import anyio
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import Field, SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.responses import Response

from hyperadmin import Admin
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.core.actions import action
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.options import AdminOptions
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings


class Slip(SQLModel, table=True):
    __tablename__ = "test_collective_slip"
    id: int | None = Field(default=None, primary_key=True)
    name: str


class _Copies(BaseModel):
    copies: int


class _EvenOnly:
    """Object checker that refuses odd ids."""

    async def has_object_permission(self, user: Any, obj: Any, action: str) -> bool:
        return obj.id % 2 == 0


_calls: list[tuple[list[int], _Copies | None]] = []


class SlipAdmin(ModelAdmin):
    adapter_class = SQLModelAdapter

    @action(label="Print", bulk=True, collective=True)
    async def print_slips(
        self, request: Request, item_ids: list[int], *, params: None = None
    ) -> Response:
        _calls.append((item_ids, params))
        return Response(
            ",".join(map(str, item_ids)),
            media_type="application/pdf",
            headers={"Content-Disposition": 'attachment; filename="slips.pdf"'},
        )

    @action(label="Print copies", bulk=True, collective=True, form=_Copies)
    async def print_copies(
        self, request: Request, item_ids: list[int], *, params: _Copies | None = None
    ) -> Response:
        _calls.append((item_ids, params))
        return Response("copies", media_type="application/pdf")

    @action(label="Queue", bulk=True, collective=True)
    async def queue(self, request: Request, item_ids: list[int], *, params: None = None) -> None:
        _calls.append((item_ids, params))

    @action(label="Print all", bulk=True, collective=True, requires_selection=False)
    async def print_all(
        self, request: Request, item_ids: list[int], *, params: None = None
    ) -> Response:
        _calls.append((item_ids, params))
        return Response("all")

    @action(label="Too many", bulk=True, collective=True)
    async def too_many(self, request: Request, item_ids: list[int], *, params: None = None) -> None:
        raise HTTPException(status_code=400, detail="At most 1 row")

    @action(label="Archive", bulk=True)
    async def archive(self, request: Request, item_id: int, *, params: None = None) -> None:
        """Per-row action, to show the toolbar tells the two kinds apart."""


class EvenSlipAdmin(SlipAdmin):
    options = AdminOptions(object_permission_checker=_EvenOnly())


@pytest.fixture(autouse=True)
def _cleanup():
    site._registry = {}
    _calls.clear()
    yield
    site._registry = {}


def _client(admin_class: type[ModelAdmin] = SlipAdmin) -> TestClient:
    app = FastAPI()

    @app.middleware("http")
    async def _sign_in(request: Request, call_next: Any) -> Any:
        request.state.user = {"id": 1}
        return await call_next(request)

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def setup_database() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)
        factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            for name in ("alpha", "beta", "gamma", "delta"):
                session.add(Slip(name=name))
            await session.commit()

    anyio.run(setup_database)
    admin = Admin(app=app, engine=engine, settings=HyperAdminSettings(create_tables=False))
    site.register(Slip, admin_class)
    admin.mount(path="/admin")
    return TestClient(app)


def _url(name: str, suffix: str = "bulk") -> str:
    return f"/admin/slip/actions/{name}/{suffix}"


def test_handler_is_called_once_with_the_selected_ids_in_list_order() -> None:
    """
    Scenario: handler runs once for the whole selection
      Given a collective bulk action
      When  rows 3, 1 and 2 are submitted in that list order
      Then  the handler is called once with [3, 1, 2]
      And   its file response reaches the browser unchanged
    """
    response = _client().post(_url("print_slips"), data={"ids": ["3", "1", "2"]})

    assert _calls == [([3, 1, 2], None)]
    assert response.content == b"3,1,2"
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="slips.pdf"'


def test_missing_repeated_and_unreadable_ids_are_left_out() -> None:
    """
    Scenario: only existing rows reach the handler, once each
      Given a collective bulk action
      When  the selection repeats a row and names a missing and a malformed id
      Then  the handler receives each existing row once
    """
    _client().post(_url("print_slips"), data={"ids": ["2", "99", "x", "2", "1"]})

    assert _calls == [([2, 1], None)]


def test_rows_the_object_checker_refuses_are_left_out() -> None:
    """
    Scenario: forbidden rows are not handed to the handler
      Given an object checker that refuses odd rows
      When  rows 1 to 4 are submitted
      Then  the handler receives rows 2 and 4
    """
    _client(EvenSlipAdmin).post(_url("print_slips"), data={"ids": ["1", "2", "3", "4"]})

    assert _calls == [([2, 4], None)]


def test_selection_with_no_permitted_row_is_404() -> None:
    """
    Scenario: nothing left to act on
      Given an object checker that refuses odd rows
      When  only odd rows are submitted
      Then  the response is 404
      And   the handler is not called
    """
    response = _client(EvenSlipAdmin).post(_url("print_slips"), data={"ids": ["1", "3"]})

    assert response.status_code == 404
    assert _calls == []


def test_empty_selection_is_400() -> None:
    """
    Scenario: nothing selected
      Given a collective action that needs a selection
      When  it is posted with no ids
      Then  the response is 400
      And   the handler is not called
    """
    response = _client().post(_url("print_slips"), data={})

    assert response.status_code == 400
    assert _calls == []


def test_action_without_selection_receives_an_empty_list() -> None:
    """
    Scenario: action that needs no selection
      Given a collective action with requires_selection=False
      When  it is posted with no ids
      Then  the handler is called with an empty list
    """
    response = _client().post(_url("print_all"), data={})

    assert response.text == "all"
    assert _calls == [([], None)]


def test_handler_returning_nothing_redirects_to_the_list() -> None:
    """
    Scenario: collective action without a response
      Given a collective handler that returns None
      When  it runs
      Then  the response is a 303 redirect to the list
    """
    response = _client().post(_url("queue"), data={"ids": ["1"]}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].endswith("/admin/slip")


def test_handler_http_error_is_the_response() -> None:
    """
    Scenario: handler refuses the selection
      Given a collective handler that raises a 400
      When  it runs
      Then  the response is that 400 with its message
    """
    response = _client().post(_url("too_many"), data={"ids": ["1", "2"]})

    assert response.status_code == 400
    assert "At most 1 row" in response.text


def test_parameter_form_posts_without_htmx_and_returns_the_file() -> None:
    """
    Scenario: collective action with a parameter form
      Given a collective action with a form
      When  it is run and the form is confirmed
      Then  the form is a plain page with no HTMX post
      And   the handler gets the ids and the validated parameters
    """
    client = _client()

    page = client.post(_url("print_copies"), data={"ids": ["2", "1"]})
    response = client.post(
        _url("print_copies", "bulk/confirm"), data={"ids": ["2", "1"], "copies": "3"}
    )

    assert 'data-testid="bulk-form"' in page.text
    assert "hx-post=" not in page.text.split('data-testid="bulk-form"')[1].split("</form>")[0]
    assert response.content == b"copies"
    assert _calls == [([2, 1], _Copies(copies=3))]


def test_toolbar_marks_collective_actions() -> None:
    """
    Scenario: toolbar knows which actions need a normal form post
      Given a model with a collective and a per-row bulk action
      When  the list page is rendered
      Then  only the collective option is marked
    """
    html = _client().get("/admin/slip/").text

    options = {
        chunk.split('"')[0]: chunk.split(">")[0] for chunk in html.split('<option value="')[1:]
    }
    assert 'data-collective="true"' in options["print_slips"]
    assert "data-collective" not in options["archive"]


def test_collective_without_bulk_is_refused() -> None:
    """
    Scenario: collective needs bulk
      Given the action decorator
      When  collective=True is passed without bulk=True
      Then  a TypeError is raised
    """
    with pytest.raises(TypeError, match="collective=True requires bulk=True"):
        action(label="Print", collective=True)
