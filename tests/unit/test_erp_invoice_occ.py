"""The ERP example enforces optimistic concurrency on invoices (st-demo-02).

Two people who save the same invoice must not silently overwrite each other: the hosted
demo's ``demo`` and ``demo2`` accounts can replay the conflict dialog on one invoice.

Importing ``examples.erp`` registers the ERP models on the global ``SQLModel.metadata``
and ``site`` registry, so every check runs in a subprocess that prints a JSON result.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

# Logs in as the seeded superuser and reads an edit form back as the fields a browser posts.
_PRELUDE = """
import json
from html.parser import HTMLParser

from fastapi.testclient import TestClient
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from examples.erp import main
from examples.erp.db import engine
from examples.erp.sales.models import Invoice, InvoiceStatus
from tests.conftest import with_csrf

_SKIP = {"csrf_token", "locale", "q"}


class _Form(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fields = {}
        self._select = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        name = attrs.get("name")
        if tag == "input" and name and name not in _SKIP:
            if attrs.get("type") == "checkbox" and "checked" not in attrs:
                return
            self.fields[name] = attrs.get("value") or ""
        elif tag == "select" and name and name not in _SKIP:
            self._select = name
            self.fields.setdefault(name, "")
        elif tag == "option" and self._select and "selected" in attrs:
            self.fields[self._select] = attrs.get("value") or ""

    def handle_endtag(self, tag):
        if tag == "select":
            self._select = None


def edit_form(client, pk):
    parser = _Form()
    parser.feed(client.get(f"/admin/invoice/{pk}/edit").text)
    return parser.fields


def login():
    client = TestClient(main.app)
    client.__enter__()
    with_csrf(client, main.settings.secret_key)
    client.post("/admin/login", data={"username": "admin", "password": "admin"})
    return client


def stored(client, pk):
    async def read():
        async with AsyncSession(engine) as session:
            return await session.get(Invoice, pk)

    return client.portal.call(read)
"""


def _run(body: str) -> Any:
    """Run ``body`` in a fresh interpreter and return the JSON it prints last."""
    env = {**os.environ, "E2E_TESTING": "1", "DEMO_REALTIME": "0"}
    env.pop("HYPERADMIN_DEMO", None)
    result = subprocess.run(
        [sys.executable, "-c", _PRELUDE + textwrap.dedent(body)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_invoices_carry_a_version_and_their_admin_enforces_occ() -> None:
    """
    Scenario: the ERP invoice admin enforces optimistic concurrency
      Given the ERP example with its seeded data
      When  the invoice model and admin are inspected
      Then  Invoice has a non-null version column that starts at 1, also on the database side
      And   InvoiceAdmin sets enforce_occ and keeps its items inline and its PDF panel
      And   every seeded invoice is at version 1
    """
    found = _run("""
        from examples.erp.sales.admin import InvoiceAdmin

        column = Invoice.__table__.c.version
        client = login()

        async def versions():
            async with AsyncSession(engine) as session:
                return sorted(set((await session.exec(select(Invoice.version))).all()))

        print(json.dumps({
            "nullable": column.nullable,
            "default": column.default.arg,
            "server_default": str(column.server_default.arg),
            "enforce_occ": InvoiceAdmin.options.enforce_occ,
            "inlines": [spec.relationship_name for spec in InvoiceAdmin.options.inlines],
            "panels": [panel.slug for panel in InvoiceAdmin.options.panels],
            "versions": client.portal.call(versions),
        }))
    """)

    assert found == {
        "nullable": False,
        "default": 1,
        "server_default": "1",
        "enforce_occ": True,
        "inlines": ["items"],
        "panels": ["invoice"],
        "versions": [1],
    }


def test_a_save_of_an_up_to_date_invoice_goes_through() -> None:
    """
    Scenario: a save of an up-to-date invoice goes through
      Given invoice 1 is open in an edit form and nobody else has saved it
      When  the form is saved with a new due date
      Then  the save succeeds and the version increases by one
      And   the edit form carries the version as a hidden token, not as an editable field
      And   the invoice keeps its items
    """
    found = _run("""
        client = login()
        before = stored(client, 1)
        form = edit_form(client, 1)
        token, editable = form.get("__version"), "version" in form
        form["date_due"] = "2031-01-31"
        response = client.put("/admin/invoice/1", data=form, follow_redirects=False)
        after = stored(client, 1)
        print(json.dumps({
            "token": token,
            "editable": editable,
            "status": response.status_code,
            "version": [before.version, after.version],
            "date_due": str(after.date_due),
            "items": [len(before.items), len(after.items)],
        }))
    """)

    assert found["token"] == "1"
    assert found["editable"] is False
    assert found["status"] == 303
    assert found["version"] == [1, 2]
    assert found["date_due"] == "2031-01-31"
    assert found["items"][0] == found["items"][1]
    assert found["items"][0] > 0


def test_the_second_save_of_a_stale_invoice_shows_the_conflict_dialog() -> None:
    """
    Scenario: the second save of a stale invoice shows the conflict dialog
      Given invoice 1 is open in two edit forms
      When  the first form saves a due date and then the second saves a different one
      Then  the second save is answered 409 with the conflict dialog
      And   the invoice keeps the first save's value at the first save's version
    """
    found = _run("""
        client = login()
        first, second = edit_form(client, 1), edit_form(client, 1)
        first["date_due"] = "2031-02-01"
        second["date_due"] = "2031-03-01"
        ok = client.put("/admin/invoice/1", data=first, follow_redirects=False)
        stale = client.put("/admin/invoice/1", data=second, follow_redirects=False)
        after = stored(client, 1)
        print(json.dumps({
            "statuses": [ok.status_code, stale.status_code],
            "dialog": 'data-testid="conflict-dialog"' in stale.text,
            "date_due": str(after.date_due),
            "version": after.version,
        }))
    """)

    assert found == {
        "statuses": [303, 409],
        "dialog": True,
        "date_due": "2031-02-01",
        "version": 2,
    }


def test_mark_paid_bumps_the_version_so_an_open_form_goes_stale() -> None:
    """
    Scenario: marking an invoice paid makes an edit form opened before it stale
      Given a Sent invoice is open in an edit form
      When  "Mark paid" runs on it
      Then  the invoice is Paid at the next version
      And   saving the form opened before is answered 409 and leaves it Paid
    """
    found = _run("""
        client = login()

        async def first_sent():
            async with AsyncSession(engine) as session:
                query = select(Invoice.id).where(Invoice.status == InvoiceStatus.SENT)
                return (await session.exec(query.order_by(Invoice.id))).first()

        pk = client.portal.call(first_sent)
        before = stored(client, pk)
        form = edit_form(client, pk)
        action = client.post("/admin/invoice/actions/mark_paid/bulk", data={"ids": [str(pk)]})
        paid = stored(client, pk)
        stale = client.put(f"/admin/invoice/{pk}", data=form, follow_redirects=False)
        after = stored(client, pk)
        print(json.dumps({
            "action": action.status_code,
            "status": [paid.status.name, after.status.name],
            "version": [before.version, paid.version],
            "stale": stale.status_code,
        }))
    """)

    assert found == {
        "action": 200,
        "status": ["PAID", "PAID"],
        "version": [1, 2],
        "stale": 409,
    }


def test_mark_paid_refuses_an_invoice_saved_since_it_was_read() -> None:
    """
    Scenario: mark paid does not overwrite a save that landed after it read the invoice
      Given a Sent invoice whose stored version moves on between the read and the write
      When  the "Mark paid" handler runs on it
      Then  the handler answers 409 and the invoice is not marked paid
    """
    found = _run("""
        from fastapi import HTTPException
        from examples.erp.sales.admin import InvoiceAdmin
        from hyperadmin.adapters.sqlmodel import SQLModelAdapter
        from hyperadmin.core.concurrency import resolve_version_field

        client = login()

        async def run():
            async with AsyncSession(engine) as session:
                query = select(Invoice).where(Invoice.status == InvoiceStatus.SENT)
                invoice = (await session.exec(query.order_by(Invoice.id))).first()
            admin = InvoiceAdmin(Invoice)
            admin.adapter = SQLModelAdapter(Invoice, engine=engine)
            admin.adapter.version_field = resolve_version_field(
                Invoice, enforce=InvoiceAdmin.options.enforce_occ
            )
            real_get = admin.adapter.get

            async def get_then_someone_saves(pk):
                row = await real_get(pk)
                async with AsyncSession(engine) as session:
                    fresh = await session.get(Invoice, pk)
                    fresh.version += 1
                    session.add(fresh)
                    await session.commit()
                return row

            admin.adapter.get = get_then_someone_saves
            try:
                await admin.mark_paid(None, invoice.id)
            except HTTPException as exc:
                return invoice.id, exc.status_code
            return invoice.id, None

        pk, code = client.portal.call(run)
        print(json.dumps({"code": code, "status": stored(client, pk).status.name}))
    """)

    assert found == {"code": 409, "status": "SENT"}


def test_the_bulk_seeder_fills_in_the_invoice_version() -> None:
    """
    Scenario: bulk-seeded invoices start at version 1
      Given a fresh SQLite database with the ERP schema
      When  the ERP seed plan runs through the Core-insert bulk seeder, which omits version
      Then  every seeded invoice is at version 1
    """
    found = _run("""
        import tempfile
        from pathlib import Path
        from sqlalchemy import create_engine, text
        from sqlmodel import SQLModel
        from hyperadmin.loadtest import BulkSeeder
        from hyperadmin.loadtest.generators import build_plan

        folder = Path(tempfile.mkdtemp())
        sync_engine = create_engine(f"sqlite:///{folder / 'erp.db'}")
        SQLModel.metadata.create_all(sync_engine)
        BulkSeeder(
            plan=build_plan("erp", seed=42).scaled(300),
            engine=sync_engine,
            state_file=folder / ".seed.json",
            install_signal_handlers=False,
        ).run()
        with sync_engine.connect() as conn:
            rows = conn.execute(text("SELECT DISTINCT version FROM erp_invoices")).scalars()
            print(json.dumps(sorted(rows)))
    """)

    assert found == [1]
