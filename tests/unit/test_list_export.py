"""Export the current list as CSV, XLSX or JSON (st-io-01).

A real admin is mounted at ``/admin`` over SQLite with the host's bearer-token
user (``ExternalAuth``), so every scenario runs through the admin's own routes,
permission checks, list filters and ``get_queryset`` scoping.
"""

from __future__ import annotations

import io
import json
import re
from collections.abc import Iterator
from html import unescape
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import openpyxl
import pytest
from fastapi import FastAPI, Header, Request
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlmodel import Field, SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

import hyperadmin.exports as exports_module
from hyperadmin import Admin
from hyperadmin.adapters.sqlalchemy import SQLAlchemyAdapter
from hyperadmin.adapters.sqlmodel import SQLModelAdapter
from hyperadmin.auth.bridge import ExternalAuth
from hyperadmin.core.model import ModelAdmin
from hyperadmin.core.options import AdminOptions
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.views.dynamic import export_view


class ExInvoice(SQLModel, table=True):
    __tablename__ = "ex_invoice"

    id: int | None = Field(default=None, primary_key=True)
    number: str = ""
    customer: str = ""
    status: str = "open"
    amount: int = 0
    owner_id: int = 1
    note: str | None = None
    api_token: str = "s3cret"


class ExInvoiceAdmin(ModelAdmin):
    adapter_class = SQLModelAdapter
    list_display = ["id", "number", "customer", "status", "amount", "api_token"]
    search_fields = ["customer"]
    list_filter = ["status"]


class ScopedInvoiceAdmin(ExInvoiceAdmin):
    def get_queryset(self, request: Any = None) -> dict[str, Any]:
        """Each user sees only their own invoices."""
        user = getattr(getattr(request, "state", None), "user", None)
        return {"owner_id": user.id} if user is not None else {}


USERS = {
    "ada": SimpleNamespace(id=1, username="ada", is_superuser=False, is_staff=True),
    "bo": SimpleNamespace(id=2, username="bo", is_superuser=False, is_staff=True),
    "root": SimpleNamespace(id=3, username="root", is_superuser=True, is_staff=True),
}

FORMULA = '=HYPERLINK("http://example.test","x")'


def get_current_user(authorization: str | None = Header(default=None)) -> Any:
    """The host's ``get_user``: ``Bearer <name>``."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    return USERS.get(authorization.removeprefix("Bearer "))


def _bearer(name: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {name}"}


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    saved = dict(site._registry)
    site._registry = {}
    yield
    site._registry = saved


@pytest.fixture
def engine(tmp_path: Path) -> AsyncEngine:
    """1,200 invoices: even ids "paid", odd "open"; acme / globex alternate by tens.

    Invoice 9001 is owned by bo and named like a spreadsheet formula.
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'export.db'}")

    async def _seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all, tables=[ExInvoice.__table__])  # type: ignore[attr-defined]
        async with AsyncSession(engine) as session:
            for n in range(1, 1201):
                session.add(
                    ExInvoice(
                        id=n,
                        number=f"INV-{n:05d}",
                        customer="acme" if (n // 10) % 2 == 0 else "globex",
                        status="paid" if n % 2 == 0 else "open",
                        amount=n * 10,
                        owner_id=1,
                    )
                )
            session.add(ExInvoice(id=9001, number=FORMULA, customer="-1+1", amount=-5, owner_id=2))
            await session.commit()

    anyio.run(_seed)
    return engine


def _build(
    engine: AsyncEngine,
    *,
    admin_class: type[ModelAdmin] = ExInvoiceAdmin,
    options: AdminOptions | None = None,
    denied: frozenset[str] = frozenset(),
    auth: ExternalAuth | None = None,
) -> TestClient:
    admin_cls = type("ExAdmin", (admin_class,), {})
    if options is None:
        site.register(ExInvoice, admin_cls)
    else:
        site.register(ExInvoice, admin_cls, options=options)
    app = FastAPI()
    Admin(
        app,
        engine=engine,
        settings=HyperAdminSettings(
            secret_key="list-export-secret", csrf_mode="off", plugins_enabled=False
        ),
        auth=auth
        or ExternalAuth(
            get_user=get_current_user, has_permission=lambda user, code: code not in denied
        ),
    ).mount("/admin")
    return TestClient(app, follow_redirects=False)


def _csv_rows(response: Any) -> list[list[str]]:
    import csv

    assert response.status_code == 200, response.text
    text = response.content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text)))


def _list_numbers(client: TestClient, query: str, user: str = "ada") -> list[str]:
    """Every invoice number the list shows for ``query``, page after page."""
    numbers: list[str] = []
    page = 1
    while True:
        response = client.get(
            f"/admin/exinvoice?{query}&page={page}&page_size=100", headers=_bearer(user)
        )
        assert response.status_code == 200
        found = re.findall(r"INV-\d{5}", response.text)
        if not found:
            return numbers
        numbers.extend(dict.fromkeys(found))
        page += 1


QUERY = "search=acme&filter_status=paid&sort_by=amount&sort_direction=desc"


def test_export_follows_the_current_filters(engine: AsyncEngine) -> None:
    """
    Scenario: export follows the current filters
      Given a list filtered to status "paid" and searched for "acme"
      When  the user chooses Export as CSV
      Then  the file holds only the rows the list would show on every page,
            with the list's columns and sort
    """
    client = _build(engine)

    rows = _csv_rows(
        client.get(f"/admin/exinvoice/export?format=csv&{QUERY}", headers=_bearer("ada"))
    )

    header, body = rows[0], rows[1:]
    assert header == ["id", "number", "customer", "status", "amount"]
    assert [r[1] for r in body] == _list_numbers(client, QUERY)
    assert len(body) == 300
    assert {r[3] for r in body} == {"paid"}
    assert {r[2] for r in body} == {"acme"}
    amounts = [int(r[4]) for r in body]
    assert amounts == sorted(amounts, reverse=True)


def test_export_link_carries_the_list_query(engine: AsyncEngine) -> None:
    """
    Scenario: the Export menu links to the list's own query
      Given a list filtered to status "paid", searched for "acme" and on page 2
      When  the list page renders for a user who may export
      Then  the Export menu offers CSV, XLSX and JSON for the same query, without the page
      And   the table body carries the query a click rebuilds the link from
    """
    client = _build(engine)

    html = client.get(f"/admin/exinvoice?{QUERY}&page=2", headers=_bearer("ada")).text

    assert 'data-testid="export-menu"' in html
    links = [unescape(h) for h in re.findall(r'href="([^"]*/export\?[^"]*)"', html)]
    assert links == [
        f"http://testserver/admin/exinvoice/export?format={fmt}&{QUERY}"
        for fmt in ("csv", "xlsx", "json")
    ]
    assert f'data-export-query="{QUERY.replace("&", "&amp;")}"' in html


def test_a_user_without_the_export_permission_cannot_export(engine: AsyncEngine) -> None:
    """
    Scenario: a user without the export permission cannot export
      Given a user who may view invoices but has no `export` permission
      When  the user requests the export URL directly
      Then  the response is 403
      And   the list page shows no Export button
    """
    client = _build(engine, denied=frozenset({"export_exinvoice"}))

    response = client.get("/admin/exinvoice/export?format=csv", headers=_bearer("ada"))
    page = client.get("/admin/exinvoice", headers=_bearer("ada"))

    assert response.status_code == 403
    assert page.status_code == 200
    assert 'data-testid="export-menu"' not in page.text
    assert "data-export-query" not in page.text


def test_export_is_not_granted_by_default_to_non_superusers(engine: AsyncEngine) -> None:
    """
    Scenario: without a has_permission function only superusers export
      Given ExternalAuth without has_permission (the fail-safe checker grants view_* only)
      When  a staff user and a superuser request the export
      Then  the staff user gets 403 and no Export menu, the superuser gets the file
    """
    client = _build(engine, auth=ExternalAuth(get_user=get_current_user))

    staff = client.get("/admin/exinvoice/export?format=json", headers=_bearer("ada"))
    staff_page = client.get("/admin/exinvoice", headers=_bearer("ada"))
    root = client.get("/admin/exinvoice/export?format=json", headers=_bearer("root"))

    assert staff.status_code == 403
    assert 'data-testid="export-menu"' not in staff_page.text
    assert root.status_code == 200
    assert len(json.loads(root.content)) == 1201


def test_export_needs_the_view_permission_too(engine: AsyncEngine) -> None:
    """
    Scenario: export without view is refused
      Given a user who holds export_exinvoice but not view_exinvoice
      When  the user requests the export URL
      Then  the response is 403
    """
    client = _build(engine, denied=frozenset({"view_exinvoice"}))

    response = client.get("/admin/exinvoice/export?format=csv", headers=_bearer("ada"))

    assert response.status_code == 403


def test_row_level_security_applies_to_the_export(engine: AsyncEngine) -> None:
    """
    Scenario: row-level security applies to the export
      Given `get_queryset` limits a user to their own rows
      When  that user exports the list
      Then  the file holds only their rows
    """
    client = _build(engine, admin_class=ScopedInvoiceAdmin)

    bo = json.loads(
        client.get("/admin/exinvoice/export?format=json", headers=_bearer("bo")).content
    )
    ada = _csv_rows(client.get("/admin/exinvoice/export?format=csv", headers=_bearer("ada")))

    assert [row["id"] for row in bo] == [9001]
    assert len(ada) == 1 + 1200
    assert "9001" not in {r[0] for r in ada}


def test_spreadsheet_formulas_are_neutralised_in_csv(engine: AsyncEngine) -> None:
    """
    Scenario: spreadsheet formulas are neutralised (CSV)
      Given a record whose name is `=HYPERLINK("http://example.test","x")`
      When  the list is exported as CSV
      Then  the cell is written as text and does not start with a formula character
      And   a negative number stays a number
    """
    client = _build(engine)

    rows = _csv_rows(
        client.get("/admin/exinvoice/export?format=csv&search=-1%2B1", headers=_bearer("ada"))
    )

    assert rows[1] == ["9001", "'" + FORMULA, "'-1+1", "open", "-5"]


def test_spreadsheet_formulas_are_neutralised_in_xlsx(engine: AsyncEngine) -> None:
    """
    Scenario: spreadsheet formulas are neutralised (XLSX)
      Given a record whose name is `=HYPERLINK("http://example.test","x")`
      When  the list is exported as XLSX
      Then  the cell is a text cell that does not start with a formula character
    """
    client = _build(engine)

    response = client.get(
        "/admin/exinvoice/export?format=xlsx&search=-1%2B1", headers=_bearer("ada")
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    sheet = openpyxl.load_workbook(io.BytesIO(response.content)).active
    assert sheet.title == "Ex invoices"
    assert [c.value for c in sheet[1]] == ["id", "number", "customer", "status", "amount"]
    number = sheet["B2"]
    assert number.data_type == "s"
    assert number.value == "'" + FORMULA
    assert sheet["E2"].value == -5


def test_json_export_is_an_array_of_objects(engine: AsyncEngine) -> None:
    """
    Scenario: JSON export holds typed values and no formula escaping
      Given invoices matching "globex" and status "open"
      When  the list is exported as JSON
      Then  the file is one array of objects keyed by column, numbers as numbers
    """
    client = _build(engine)

    response = client.get(
        "/admin/exinvoice/export?format=json&search=globex&filter_status=open&sort_by=id",
        headers=_bearer("ada"),
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.headers["cache-control"] == "no-store"
    assert re.fullmatch(
        r'attachment; filename="exinvoice-\d{8}-\d{6}\.json"',
        response.headers["content-disposition"],
    )
    data = json.loads(response.content)
    assert data[0] == {
        "id": 11,
        "number": "INV-00011",
        "customer": "globex",
        "status": "open",
        "amount": 110,
    }
    assert len(data) == 300


def test_an_empty_export_is_valid(engine: AsyncEngine) -> None:
    """
    Scenario: a search that matches nothing exports an empty file
      Given no invoice matches "nobody"
      When  the list is exported as JSON and as CSV
      Then  the JSON file is an empty array and the CSV file holds the header only
    """
    client = _build(engine)

    data = client.get("/admin/exinvoice/export?format=json&search=nobody", headers=_bearer("ada"))
    rows = _csv_rows(
        client.get("/admin/exinvoice/export?format=csv&search=nobody", headers=_bearer("ada"))
    )

    assert json.loads(data.content) == []
    assert rows == [["id", "number", "customer", "status", "amount"]]


class _BatchSpy:
    """Records every batch ``iter_batches`` yields and the arguments it got."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, cls: type) -> None:
        self.calls: list[dict[str, Any]] = []
        self.batches: list[int] = []
        original = cls.iter_batches

        def spy(adapter: Any, **kwargs: Any) -> Any:
            self.calls.append(kwargs)

            async def run() -> Any:
                async for batch in original(adapter, **kwargs):
                    self.batches.append(len(batch))
                    yield batch

            return run()

        monkeypatch.setattr(cls, "iter_batches", spy)


def test_a_huge_table_is_capped_and_streamed(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Scenario: a huge table is capped and streamed
      Given a table with more rows than `export_max_rows`
      When  the user exports it
      Then  the file stops at the cap with a visible note in the UI,
            and the server never holds the table in memory
    """
    monkeypatch.setattr(export_view, "EXPORT_BATCH_SIZE", 100)
    spy = _BatchSpy(monkeypatch, SQLModelAdapter)
    client = _build(engine, options=AdminOptions(export_max_rows=250))

    rows = _csv_rows(client.get("/admin/exinvoice/export?format=csv", headers=_bearer("ada")))
    page = client.get("/admin/exinvoice", headers=_bearer("ada")).text

    assert len(rows) == 1 + 250
    assert spy.calls[0]["limit"] == 250
    assert spy.calls[0]["batch_size"] == 100
    assert spy.batches == [100, 100, 50]
    assert "Only the first 250 of 1201 rows are exported." in page
    assert 'data-export-note="Only the first 250 of 1201 rows are exported."' in page


def test_no_note_when_the_list_fits_in_one_file(engine: AsyncEngine) -> None:
    """
    Scenario: no note when nothing is cut
      Given a list of 300 rows and the default cap of 100,000
      When  the list page renders
      Then  the Export menu's note is hidden and empty
    """
    client = _build(engine)

    page = client.get(
        "/admin/exinvoice?search=acme&filter_status=paid", headers=_bearer("ada")
    ).text

    assert re.search(r'data-testid="export-note" role="note" hidden></p>', page)
    assert 'data-export-note=""' in page


def test_a_keyset_list_states_the_cap(engine: AsyncEngine) -> None:
    """
    Scenario: a keyset list, which never counts, states the cap
      Given pagination_mode="cursor" and export_max_rows=500
      When  the list page renders
      Then  the Export menu says exports stop at 500 rows
    """
    client = _build(engine, options=AdminOptions(pagination_mode="cursor", export_max_rows=500))

    page = client.get("/admin/exinvoice", headers=_bearer("ada")).text

    assert "Exports stop at 500 rows." in page


def test_keyset_batches_cover_every_row_once(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Scenario: keyset batches read each row exactly once, in the list's order
      Given 1,201 invoices sorted by customer (a column with many ties) and batches of 100
      When  the list is exported
      Then  every id appears once, ordered by customer then id
    """
    monkeypatch.setattr(export_view, "EXPORT_BATCH_SIZE", 100)
    client = _build(engine)

    rows = _csv_rows(
        client.get("/admin/exinvoice/export?format=csv&sort_by=customer", headers=_bearer("ada"))
    )[1:]

    ids = [int(r[0]) for r in rows]
    assert sorted(ids) == sorted(set(ids))
    assert len(ids) == 1201
    keys = [(r[2], int(r[0])) for r in rows]
    assert keys == sorted(keys)


def test_a_sort_column_with_nulls_falls_back_to_offset_batches(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Scenario: a sort keyset cannot page still exports every row
      Given the list sorted by "note", which holds NULLs, and batches of 500
      When  the list is exported with a cap of 1,100
      Then  the file holds 1,100 distinct rows, read through page-numbered batches
    """
    monkeypatch.setattr(export_view, "EXPORT_BATCH_SIZE", 500)
    listed: list[int] = []
    original = SQLModelAdapter.list

    async def spy(self: SQLModelAdapter, *args: Any, **kwargs: Any) -> Any:
        listed.append(kwargs["page"])
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(SQLModelAdapter, "list", spy)
    admin_cls = type("NoteAdmin", (ExInvoiceAdmin,), {"list_display": ["id", "note"]})
    client = _build(engine, admin_class=admin_cls, options=AdminOptions(export_max_rows=1100))

    rows = _csv_rows(
        client.get("/admin/exinvoice/export?format=csv&sort_by=note", headers=_bearer("ada"))
    )[1:]

    assert len({r[0] for r in rows}) == 1100
    assert listed == [1, 2, 3]


def test_unknown_or_disabled_formats_are_not_found(engine: AsyncEngine) -> None:
    """
    Scenario: only the configured formats are served
      Given export_formats=["csv"]
      When  the user asks for XLSX or an unknown format
      Then  the response is 404, and the menu lists CSV only
    """
    client = _build(engine, options=AdminOptions(export_formats=["csv"]))

    xlsx = client.get("/admin/exinvoice/export?format=xlsx", headers=_bearer("ada"))
    pdf = client.get("/admin/exinvoice/export?format=pdf", headers=_bearer("ada"))
    page = client.get("/admin/exinvoice", headers=_bearer("ada")).text

    assert xlsx.status_code == 404
    assert pdf.status_code == 404
    assert 'data-testid="export-csv"' in page
    assert 'data-testid="export-xlsx"' not in page


def test_no_formats_means_no_export(engine: AsyncEngine) -> None:
    """
    Scenario: export_formats=[] turns exporting off
      Given export_formats=[]
      When  the list renders and the export URL is requested
      Then  there is no Export menu and no export route
    """
    client = _build(engine, options=AdminOptions(export_formats=[]))

    page = client.get("/admin/exinvoice", headers=_bearer("ada")).text
    response = client.get("/admin/exinvoice/export?format=csv", headers=_bearer("ada"))

    assert 'data-testid="export-menu"' not in page
    assert response.status_code in {404, 405, 422}


def test_xlsx_is_offered_only_with_openpyxl(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Scenario: XLSX needs the xlsx extra
      Given openpyxl is not installed
      When  the list renders and XLSX is requested
      Then  the menu offers CSV and JSON only, and XLSX is 404
    """
    real = exports_module.find_spec
    monkeypatch.setattr(
        exports_module, "find_spec", lambda name: None if name == "openpyxl" else real(name)
    )
    client = _build(engine)

    page = client.get("/admin/exinvoice", headers=_bearer("ada")).text
    response = client.get("/admin/exinvoice/export?format=xlsx", headers=_bearer("ada"))

    assert exports_module.available_formats() == ("csv", "json")
    assert 'data-testid="export-xlsx"' not in page
    assert response.status_code == 404
    with pytest.raises(exports_module.UnsupportedExportFormatError):
        exports_module.writer_for("xlsx", ["id"])


def test_sensitive_fields_are_never_exported(engine: AsyncEngine) -> None:
    """
    Scenario: export_fields cannot export a secret
      Given export_fields naming number, api_token and a dotted path through api_token
      When  the list is exported
      Then  only number is in the file
    """
    client = _build(
        engine,
        options=AdminOptions(export_fields=["number", "api_token", "api_token.upper"]),
    )

    data = json.loads(
        client.get(
            "/admin/exinvoice/export?format=json&search=-1%2B1", headers=_bearer("ada")
        ).content
    )

    assert data == [{"number": FORMULA}]


def test_the_record_name_column_exports_the_display_name(engine: AsyncEngine) -> None:
    """
    Scenario: a "__str__" column exports the record's display name, never its fields
      Given export_fields naming "__str__" and number
      When  the list is exported
      Then  the "__str__" cell is the display name the list shows
      And   it does not hold the api_token secret
    """
    client = _build(engine, options=AdminOptions(export_fields=["__str__", "number"]))

    data = json.loads(
        client.get(
            "/admin/exinvoice/export?format=json&search=-1%2B1", headers=_bearer("ada")
        ).content
    )

    assert data == [{"__str__": "ExInvoice (9001)", "number": FORMULA}]
    assert "s3cret" not in json.dumps(data)


class _HideEvenIds:
    async def has_object_permission(self, user: Any, obj: Any, action: str) -> bool:
        assert action == "view"
        return obj.id % 2 == 1


def test_object_permissions_filter_the_export(engine: AsyncEngine) -> None:
    """
    Scenario: object permissions apply to every exported row
      Given an object_permission_checker that hides even ids
      When  the list is exported
      Then  the file holds only odd ids
    """
    client = _build(engine, options=AdminOptions(object_permission_checker=_HideEvenIds()))

    data = json.loads(
        client.get("/admin/exinvoice/export?format=json", headers=_bearer("ada")).content
    )

    assert data
    assert all(row["id"] % 2 == 1 for row in data)
    assert len(data) == 601


def test_object_permissions_need_a_user(engine: AsyncEngine) -> None:
    """
    Scenario: an admin without auth but with an object checker refuses anonymous export
      Given no auth backend and an object_permission_checker
      When  an anonymous request asks for the export
      Then  the response is 403
    """
    site.register(
        ExInvoice,
        type("AnonAdmin", (ExInvoiceAdmin,), {}),
        options=AdminOptions(object_permission_checker=_HideEvenIds()),
    )
    app = FastAPI()

    @app.middleware("http")
    async def _no_user(request: Request, call_next: Any) -> Any:
        request.state.user = None
        return await call_next(request)

    Admin(
        app, engine=engine, settings=HyperAdminSettings(create_tables=False, csrf_mode="off")
    ).mount("/admin")
    client = TestClient(app)

    response = client.get("/admin/exinvoice/export?format=csv")

    assert response.status_code == 403


class SaInvoice(SQLModel, table=True):
    __tablename__ = "ex_sa_invoice"

    id: int | None = Field(default=None, primary_key=True)
    number: str = ""


def test_base_adapter_batches_page_by_offset(tmp_path: Path) -> None:
    """
    Scenario: an adapter without keyset paging batches through list()
      Given a SQLAlchemyAdapter (no keyset override) over 7 rows
      When  iter_batches runs with batches of 3 and then with a cap of 5
      Then  the batches are [3, 3, 1] in id order, and [3, 2] under the cap
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'sa.db'}")

    async def run() -> tuple[list[list[int]], list[list[int]]]:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all, tables=[SaInvoice.__table__])  # type: ignore[attr-defined]
        async with AsyncSession(engine) as session:
            session.add_all([SaInvoice(id=n, number=f"S{n}") for n in range(1, 8)])
            await session.commit()
        adapter = SQLAlchemyAdapter(SaInvoice, engine)
        full = [[r.id for r in b] async for b in adapter.iter_batches(order_by="id", batch_size=3)]
        capped = [
            [r.id for r in b]
            async for b in adapter.iter_batches(
                order_by="-id", batch_size=3, limit=5, load_relations=[]
            )
        ]
        return full, capped

    full, capped = anyio.run(run)

    assert full == [[1, 2, 3], [4, 5, 6], [7]]
    assert capped == [[7, 6, 5], [4, 3]]


def test_keyset_batches_stop_exactly_at_the_cap(tmp_path: Path) -> None:
    """
    Scenario: a cap that is a multiple of the batch size ends without an empty batch
      Given a SQLModelAdapter over 7 rows
      When  iter_batches runs with batches of 2 and a cap of 4, and without a sort
      Then  the batches are [2, 2], and all 7 rows arrive in primary-key order
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'sm.db'}")

    async def run() -> tuple[list[list[int]], list[int]]:
        async with engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all, tables=[SaInvoice.__table__])  # type: ignore[attr-defined]
        async with AsyncSession(engine) as session:
            session.add_all([SaInvoice(id=n, number=f"S{n}") for n in range(1, 8)])
            await session.commit()
        adapter = SQLModelAdapter(SaInvoice, engine)
        capped = [[r.id for r in b] async for b in adapter.iter_batches(batch_size=2, limit=4)]
        every = [r.id async for b in adapter.iter_batches(batch_size=3) for r in b]
        return capped, every

    capped, every = anyio.run(run)

    assert capped == [[1, 2], [3, 4]]
    assert every == [1, 2, 3, 4, 5, 6, 7]
