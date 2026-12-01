"""Unit tests for the ERP example's seeded groups (st-demo-01).

The permissions matrix lists groups; without seeded ones the hosted demo shows "No groups
yet". Importing ``examples.erp`` registers the ERP models on the global ``SQLModel.metadata``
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

_SEED_PRELUDE = """
import asyncio, json
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from examples.erp import seed
from hyperadmin.auth.models import (
    Group, GroupPermission, Permission, User, UserGroup, UserPermission,
)

MODELS = (
    "account", "journalentry", "journalline", "bill", "billitem",
    "invoice", "invoiceitem", "contact", "fieldshowcase", "user", "group", "permission",
)

async def setup():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for ct in MODELS:
            for action in ("view", "add", "change", "delete"):
                session.add(Permission(codename=f"{action}_{ct}", name=action, content_type=ct))
        session.add(Permission(codename="action_mark_paid_invoice", name="mark", content_type="invoice"))
        session.add(Permission(
            codename="change_groups_permissions", name="matrix",
            content_type="plugin:permissions-matrix",
        ))
        await session.commit()
    seed.engine = engine
    return engine

async def grants(engine):
    async with AsyncSession(engine) as session:
        groups = (await session.execute(select(Group))).scalars().all()
        out = {}
        for group in groups:
            rows = await session.execute(
                select(Permission.codename, Permission.content_type)
                .join(GroupPermission, GroupPermission.permission_id == Permission.id)
                .where(GroupPermission.group_id == group.id)
            )
            out[group.name] = sorted([code, ct] for code, ct in rows.all())
        return out
"""


def _run(body: str, **env: str) -> Any:
    """Run ``body`` in a fresh interpreter and return the JSON it prints last."""
    script = _SEED_PRELUDE + textwrap.dedent(body)
    full_env = {**os.environ, "E2E_TESTING": "1", **env}
    for key in ("DEMO_REALTIME", "REDIS_URL", "HYPERADMIN_DEMO"):
        if key not in env:
            full_env.pop(key, None)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_seeding_creates_three_groups_with_different_grants() -> None:
    """
    Scenario: seeding creates ERP groups with different grants
      Given a database with synced permissions
      When  seed_groups() runs
      Then  Bookkeepers, Sales and Auditors exist
      And   each holds at least one permission and no two hold the same set
    """
    grants = _run("""
        async def main():
            engine = await setup()
            await seed.seed_groups()
            print(json.dumps(await grants(engine)))
        asyncio.run(main())
    """)

    assert {"Bookkeepers", "Sales", "Auditors"} <= set(grants)
    sets = [tuple(map(tuple, codes)) for codes in grants.values()]
    assert all(sets)
    assert len(set(sets)) == len(sets)


def test_auditors_hold_only_view_permissions() -> None:
    """
    Scenario: Auditors are view-only
      Given the groups are seeded
      Then  Auditors hold view_* permissions only, one per ERP model
    """
    grants = _run("""
        async def main():
            engine = await setup()
            await seed.seed_groups()
            print(json.dumps(await grants(engine)))
        asyncio.run(main())
    """)

    codes = [code for code, _ in grants["Auditors"]]
    assert codes
    assert all(code.startswith("view_") for code in codes)
    assert "view_invoice" in codes
    assert "view_account" in codes


def test_bookkeepers_and_sales_hold_believable_grants() -> None:
    """
    Scenario: Bookkeepers keep the books, Sales sells
      Given the groups are seeded
      Then  Bookkeepers may change journal entries and bills but not delete invoices
      And   Sales may add invoices and run their "Mark paid" action but not touch the ledger
    """
    grants = _run("""
        async def main():
            engine = await setup()
            await seed.seed_groups()
            print(json.dumps(await grants(engine)))
        asyncio.run(main())
    """)

    bookkeepers = {code for code, _ in grants["Bookkeepers"]}
    sales = {code for code, _ in grants["Sales"]}
    assert {"change_journalentry", "add_journalline", "change_bill", "view_invoice"} <= bookkeepers
    assert "delete_invoice" not in bookkeepers
    assert {
        "add_invoice",
        "change_invoiceitem",
        "action_mark_paid_invoice",
        "view_contact",
    } <= sales
    assert not {code for code in sales if code.endswith(("_journalentry", "_journalline"))}


def test_no_group_holds_an_auth_or_plugin_permission() -> None:
    """
    Scenario: groups never grant the built-in auth models
      Given the groups are seeded
      Then  no group holds a permission on users, groups or permissions
      And   no group holds the permission matrix codename
    """
    grants = _run("""
        async def main():
            engine = await setup()
            await seed.seed_groups()
            print(json.dumps(await grants(engine)))
        asyncio.run(main())
    """)

    content_types = {ct for codes in grants.values() for _, ct in codes}
    assert not content_types & {"user", "group", "permission"}
    assert not [ct for ct in content_types if ct.startswith("plugin:")]


def test_seeding_twice_does_not_duplicate_groups() -> None:
    """
    Scenario: seeding twice does not duplicate groups
      Given the groups have been seeded
      When  seed_groups() runs again against the same database
      Then  each group exists exactly once
      And   no grant is duplicated
    """
    names, links, unique_links = _run("""
        async def main():
            engine = await setup()
            await seed.seed_groups()
            await seed.seed_groups()
            async with AsyncSession(engine) as session:
                names = (await session.execute(select(Group.name))).scalars().all()
                links = (await session.execute(select(GroupPermission))).scalars().all()
            pairs = {(link.group_id, link.permission_id) for link in links}
            print(json.dumps([sorted(names), len(links), len(pairs)]))
        asyncio.run(main())
    """)

    assert names == sorted(set(names))
    assert len(names) >= 3
    assert links == unique_links


def test_reseeding_keeps_edits_made_to_a_seeded_group() -> None:
    """
    Scenario: a restart does not undo an edit to a seeded group
      Given the groups are seeded and a grant is removed from Sales
      When  seed_groups() runs again
      Then  Sales still lacks that grant
    """
    codes = _run("""
        async def main():
            engine = await setup()
            await seed.seed_groups()
            async with AsyncSession(engine) as session:
                sales = (await session.execute(select(Group).where(Group.name == "Sales"))).scalar_one()
                perm = (await session.execute(
                    select(Permission).where(Permission.codename == "add_invoice")
                )).scalar_one()
                link = (await session.execute(select(GroupPermission).where(
                    GroupPermission.group_id == sales.id,
                    GroupPermission.permission_id == perm.id,
                ))).scalar_one()
                await session.delete(link)
                await session.commit()
            await seed.seed_groups()
            print(json.dumps([code for code, _ in (await grants(engine))["Sales"]]))
        asyncio.run(main())
    """)

    assert "add_invoice" not in codes


def test_groups_have_no_members_and_demo_accounts_are_unchanged() -> None:
    """
    Scenario: seeding groups leaves the demo accounts as they were
      Given the demo accounts are seeded
      When  seed_groups() runs
      Then  no user belongs to any group
      And   every user's direct permissions are unchanged
    """
    before, after, members = _run("""
        async def links(engine):
            async with AsyncSession(engine) as session:
                rows = await session.execute(select(UserPermission.user_id, UserPermission.permission_id))
                return sorted(list(row) for row in rows.all())

        async def main():
            engine = await setup()
            await seed.seed_demo_user()
            before = await links(engine)
            await seed.seed_groups()
            async with AsyncSession(engine) as session:
                members = len((await session.execute(select(UserGroup))).scalars().all())
            print(json.dumps([before, await links(engine), members]))
        asyncio.run(main())
    """)

    assert before
    assert after == before
    assert members == 0


_APP_BODY = """
from fastapi.testclient import TestClient
from hyperadmin.core.csrf import CsrfTokenSigner
from examples.erp.main import app

with TestClient(app) as client:
    token = CsrfTokenSigner(app.state.admin.settings.secret_key).issue()
    client.cookies.set("hyperadmin_csrf", token)
    client.headers["X-CSRF-Token"] = token
    client.post("/admin/login", data={"username": "admin", "password": "admin"})
    page = client.get("/admin/permissions-matrix/")
    print(json.dumps([page.status_code, page.text]))
"""


def test_the_matrix_lists_the_seeded_groups_outside_demo_mode() -> None:
    """
    Scenario: the matrix lists the seeded groups
      Given the ERP example has started with a fresh database, not in demo mode
      When  the admin opens /admin/permissions-matrix/
      Then  the group picker lists the seeded groups
      And   the grid for the first group has at least one granted cell
    """
    status, html = _run(_APP_BODY)

    assert status == 200
    assert "No groups yet" not in html
    for name in ("Auditors", "Bookkeepers", "Sales"):
        assert f">{name}<" in html
    # The first group (Auditors, by name) is selected and may view invoices.
    assert 'data-testid="pmatrix-cell-invoice-view_invoice" checked' in html
    assert 'data-testid="pmatrix-cell-invoice-change_invoice" checked' not in html
