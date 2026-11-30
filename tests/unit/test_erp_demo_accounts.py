"""Unit tests for the ERP example's hosted-demo accounts and realtime settings (#785).

Importing ``examples.erp`` registers the ERP models (including ``Account``) on the global
``SQLModel.metadata`` and ``site`` registry, which collides with other examples' models in
the same process. Every check therefore runs in a subprocess that prints a JSON result.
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
from hyperadmin.auth.models import Permission, User, UserPermission

async def setup():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        for ct in ("invoice", "contact", "user", "group"):
            for action in ("view", "add", "change", "delete"):
                session.add(Permission(codename=f"{action}_{ct}", name=action, content_type=ct))
        await session.commit()
    seed.engine = engine
    return engine

async def codenames(engine, username):
    async with AsyncSession(engine) as session:
        user = (await session.execute(select(User).where(User.username == username))).scalar_one()
        rows = await session.execute(
            select(Permission.codename)
            .join(UserPermission, UserPermission.permission_id == Permission.id)
            .where(UserPermission.user_id == user.id)
        )
        return sorted(rows.scalars().all())
"""


def _run(body: str, **env: str) -> Any:
    """Run ``body`` in a fresh interpreter and return the JSON it prints last."""
    script = _SEED_PRELUDE + textwrap.dedent(body)
    full_env = {**os.environ, "E2E_TESTING": "1", **env}
    for key in ("DEMO_REALTIME", "REDIS_URL"):
        if key not in env:
            full_env.pop(key, None)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=full_env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_seeding_creates_demo_demo2_and_demo_ro() -> None:
    """
    Scenario: seeding creates the three hosted-demo accounts
      Given a database with synced permissions
      When  seed_demo_user() runs
      Then  demo, demo2 and demo_ro exist
    """
    names = _run("""
        async def main():
            engine = await setup()
            await seed.seed_demo_user()
            async with AsyncSession(engine) as session:
                print(json.dumps(sorted((await session.execute(select(User.username))).scalars().all())))
        asyncio.run(main())
    """)

    assert names == ["demo", "demo2", "demo_ro"]


def test_demo_and_demo2_share_permissions_without_auth_models() -> None:
    """
    Scenario: demo and demo2 hold the same non-auth permissions
      Given the three accounts are seeded
      Then  demo and demo2 hold every non-auth permission and no auth-model permission
    """
    demo, demo2 = _run("""
        async def main():
            engine = await setup()
            await seed.seed_demo_user()
            print(json.dumps([await codenames(engine, "demo"), await codenames(engine, "demo2")]))
        asyncio.run(main())
    """)

    assert demo == demo2
    assert "change_invoice" in demo
    assert not [code for code in demo if code.endswith(("_user", "_group"))]


def test_demo_ro_has_only_view_permissions_of_non_auth_models() -> None:
    """
    Scenario: demo_ro is read-only
      Given the three accounts are seeded
      Then  demo_ro holds only view_* permissions and none on auth models
    """
    codes = _run("""
        async def main():
            engine = await setup()
            await seed.seed_demo_user()
            print(json.dumps(await codenames(engine, "demo_ro")))
        asyncio.run(main())
    """)

    assert codes == ["view_contact", "view_invoice"]


def test_seeding_is_idempotent() -> None:
    """
    Scenario: seeding twice changes nothing
      Given the accounts are already seeded
      When  seed_demo_user() runs again
      Then  no user or permission link is duplicated
    """
    users, links, unique_links = _run("""
        async def main():
            engine = await setup()
            await seed.seed_demo_user()
            await seed.seed_demo_user()
            async with AsyncSession(engine) as session:
                users = (await session.execute(select(User))).scalars().all()
                links = (await session.execute(select(UserPermission))).scalars().all()
            pairs = {(link.user_id, link.permission_id) for link in links}
            print(json.dumps([len(users), len(links), len(pairs)]))
        asyncio.run(main())
    """)

    assert users == 3
    assert links == unique_links


def test_demo_and_demo2_hold_the_matrix_codename_and_demo_ro_does_not() -> None:
    """
    Scenario: only the writable demo accounts may save a group grid
      Given the permissions matrix codename is synced as a plugin permission
      When  seed_demo_user() runs
      Then  demo and demo2 hold change_groups_permissions
      And   demo_ro does not
    """
    held = _run("""
        async def main():
            engine = await setup()
            async with AsyncSession(engine) as session:
                session.add(Permission(
                    codename="change_groups_permissions", name="matrix",
                    content_type="plugin:permissions-matrix",
                ))
                await session.commit()
            await seed.seed_demo_user()
            print(json.dumps({
                name: "change_groups_permissions" in await codenames(engine, name)
                for name in ("demo", "demo2", "demo_ro")
            }))
        asyncio.run(main())
    """)

    assert held == {"demo": True, "demo2": True, "demo_ro": False}


# The ERP app in demo mode on an in-memory database (E2E_TESTING), driven by one
# TestClient. ``login`` switches the signed-in account; ``db`` runs a query on the
# app's own event loop, because the in-memory database is one shared connection.
_DEMO_APP = """
from fastapi.testclient import TestClient
from hyperadmin.core.csrf import CsrfTokenSigner
from examples.erp.db import engine as app_engine
from examples.erp.main import app

SAVE = "/admin/permissions-matrix/save"

def login(client, username):
    client.cookies.clear()
    token = CsrfTokenSigner(app.state.admin.settings.secret_key).issue()
    client.cookies.set("hyperadmin_csrf", token)
    client.headers["X-CSRF-Token"] = token
    response = client.post("/admin/login", data={"username": username, "password": username})
    assert response.status_code == 200, response.status_code

def db(client, fn):
    async def run():
        async with AsyncSession(app_engine, expire_on_commit=False) as session:
            return await fn(session)
    return client.portal.call(run)

def sales(client):
    async def fn(session):
        from hyperadmin.auth.models import Group, GroupPermission
        group = (await session.execute(select(Group).where(Group.name == "Sales"))).scalar_one()
        rows = await session.execute(
            select(Permission.codename)
            .join(GroupPermission, GroupPermission.permission_id == Permission.id)
            .where(GroupPermission.group_id == group.id)
        )
        return group.id, group.permissions_version, sorted(rows.scalars().all())
    return db(client, fn)

def envelope(group_id, version, model, codename, **extra):
    changes = [{"model": model, "codename": codename, "granted": True}]
    return {"group_id": group_id, "version": version, "changes": changes, **extra}
"""


def _run_demo_app(body: str) -> Any:
    return _run(_DEMO_APP + textwrap.dedent(body), HYPERADMIN_DEMO="1")


def test_demo_and_demo2_may_save_a_group_grid() -> None:
    """
    Scenario: demo and demo2 may save a group grid
      Given the ERP example runs in demo mode with the seeded Sales group
      When  demo grants delete_contact to Sales, then demo2 grants delete_invoice
      Then  both saves answer 200
      And   Sales holds both permissions
    """
    statuses, granted = _run_demo_app("""
        with TestClient(app) as client:
            statuses = []
            for username, model, codename in (
                ("demo", "contact", "delete_contact"),
                ("demo2", "invoice", "delete_invoice"),
            ):
                login(client, username)
                group_id, version, _ = sales(client)
                response = client.post(SAVE, json=envelope(group_id, version, model, codename))
                statuses.append(response.status_code)
            print(json.dumps([statuses, sales(client)[2]]))
    """)

    assert statuses == [200, 200]
    assert {"delete_contact", "delete_invoice"} <= set(granted)


def test_a_stale_grid_save_shows_the_conflict_banner() -> None:
    """
    Scenario: a stale grid save shows the conflict banner
      Given the Sales grid is open for demo and for demo2 at the same version
      When  demo saves a change and then demo2 saves from the stale grid
      Then  demo2 gets a 409 with the conflict banner
      And   demo2's change is not written
    """
    first, second, banner, granted = _run_demo_app("""
        with TestClient(app) as client:
            login(client, "demo")
            group_id, version, _ = sales(client)
            first = client.post(SAVE, json=envelope(group_id, version, "contact", "delete_contact"))
            login(client, "demo2")
            second = client.post(SAVE, json=envelope(group_id, version, "invoice", "delete_invoice"))
            banner = "Permissions changed elsewhere" in second.text
            print(json.dumps([first.status_code, second.status_code, banner, sales(client)[2]]))
    """)

    assert (first, second, banner) == (200, 409, True)
    assert "delete_contact" in granted
    assert "delete_invoice" not in granted


def test_the_read_only_account_cannot_save() -> None:
    """
    Scenario: the read-only account cannot save
      Given demo_ro is signed in to the ERP example in demo mode
      When  demo_ro tries to save a change to the Sales grid
      Then  the save is refused with a 403
      And   the grid and its version are unchanged
    """
    status, before, after = _run_demo_app("""
        with TestClient(app) as client:
            login(client, "demo_ro")
            before = sales(client)
            group_id, version, _ = before
            response = client.post(SAVE, json=envelope(group_id, version, "contact", "delete_contact"))
            print(json.dumps([response.status_code, before, sales(client)]))
    """)

    assert status == 403
    assert after == before


def test_the_matrix_save_cannot_reach_users_or_auth_permissions() -> None:
    """
    Scenario: a demo save changes only the group's grants
      Given demo is signed in to the ERP example in demo mode
      When  demo grants add_user to Sales, posts a membership field, then saves a valid change
      Then  the add_user grant is refused with a 403 and the membership post with a 400
      And   no user permission or group membership changes
    """
    statuses, before, after, granted = _run_demo_app("""
        async def links(session):
            from hyperadmin.auth.models import UserGroup
            perms = await session.execute(select(UserPermission.user_id, UserPermission.permission_id))
            members = await session.execute(select(UserGroup.user_id, UserGroup.group_id))
            return [sorted(map(list, perms.all())), sorted(map(list, members.all()))]

        with TestClient(app) as client:
            login(client, "demo")
            before = db(client, links)
            group_id, version, _ = sales(client)
            auth = client.post(SAVE, json=envelope(group_id, version, "user", "add_user"))
            member = client.post(
                SAVE, json=envelope(group_id, version, "contact", "delete_contact", user_ids=[1])
            )
            valid = client.post(SAVE, json=envelope(group_id, version, "contact", "delete_contact"))
            statuses = [auth.status_code, member.status_code, valid.status_code]
            print(json.dumps([statuses, before, db(client, links), sales(client)[2]]))
    """)

    assert statuses == [403, 400, 200]
    assert after == before
    assert "add_user" not in granted


def test_realtime_settings_is_none_when_disabled() -> None:
    """
    Scenario: DEMO_REALTIME=0 turns realtime off
      Given DEMO_REALTIME is "0"
      When  _realtime_settings() is called
      Then  it returns None
    """
    result = _run(
        """
        from examples.erp.main import _realtime_settings
        print(json.dumps(_realtime_settings() is None))
        """,
        DEMO_REALTIME="0",
    )

    assert result is True


def test_realtime_settings_uses_redis_when_configured() -> None:
    """
    Scenario: REDIS_URL puts pub/sub and presence on Redis
      Given REDIS_URL is set and DEMO_REALTIME is unset
      When  _realtime_settings() is called
      Then  both Redis URLs equal REDIS_URL and notifications are on
    """
    result = _run(
        """
        from examples.erp.main import _realtime_settings
        s = _realtime_settings()
        print(json.dumps([s.pubsub_redis_url, s.presence_redis_url, s.notifications]))
        """,
        REDIS_URL="redis://redis:6379/0",
    )

    assert result == ["redis://redis:6379/0", "redis://redis:6379/0", True]


def test_realtime_settings_defaults_to_in_memory() -> None:
    """
    Scenario: no REDIS_URL means in-memory backends
      Given neither DEMO_REALTIME nor REDIS_URL is set
      When  _realtime_settings() is called
      Then  settings are returned without Redis URLs
    """
    result = _run("""
        from examples.erp.main import _realtime_settings
        s = _realtime_settings()
        print(json.dumps([s is not None, s.pubsub_redis_url, s.presence_redis_url]))
    """)

    assert result == [True, None, None]


def test_ledger_models_opt_out_of_notifications() -> None:
    """
    Scenario: ledger models are excluded
      Then JournalEntryAdmin and JournalLineAdmin set realtime_notifications=False
    """
    result = _run("""
        from examples.erp.accounting.admin import JournalEntryAdmin, JournalLineAdmin
        print(json.dumps([
            JournalEntryAdmin.options.realtime_notifications,
            JournalLineAdmin.options.realtime_notifications,
        ]))
    """)

    assert result == [False, False]
