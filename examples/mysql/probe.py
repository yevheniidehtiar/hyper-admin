"""Request every page of every registered model against a live MySQL / MariaDB.

Run it with the database up (``docker compose -f examples/mysql/docker-compose.yml up -d mysql``)::

    MYSQL_URL=mysql+aiomysql://hyperadmin:hyperadmin@127.0.0.1:3306/hyperadmin \\
        uv run --extra mysql python -m examples.mysql.probe

It drives the ASGI app in-process, so no server is needed. For each model it requests the
list, a search, every column as sort and filter, the create form, and then, for the first
rows, the detail and edit pages. Two kinds of problem are reported:

* **failures**: a 5xx response or a traceback in the page. They set the exit code.
* **round-trip diffs**: the edit form is read back and submitted unchanged, and the row
  is compared with the one in the database; the first row's values are also posted to the
  create form (unique columns varied) and a new row must appear. Any column that changed,
  or a form the server rejected, is a data-loss bug on that column type. Printed, and
  counted only with ``--strict``.

Set ``PROBE_APP`` (for example ``examples.erp.main``) to probe another app that exposes
``app`` and ``engine``, and ``PROBE_LOGIN=user:password`` when that app requires a sign-in.
"""

from __future__ import annotations

import asyncio
import importlib
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

import httpx
from sqlalchemy import String, func, select
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from hyperadmin.core.registry import site

_BAD_BODY = re.compile(
    r"Traceback \(most recent call last\)|Internal Server Error|DetachedInstanceError"
)
_SERVER_ERROR = 500
_REJECTED = 400
_OK = 200


@dataclass
class Report:
    checks: int = 0
    failures: list[str] = field(default_factory=list)
    roundtrip: list[str] = field(default_factory=list)

    def record(self, label: str, response: httpx.Response) -> None:
        self.checks += 1
        bad = response.status_code >= _SERVER_ERROR or bool(_BAD_BODY.search(response.text))
        if response.url.path.endswith("/login"):
            self.failures.append(f"{label}: redirected to the login page (set PROBE_LOGIN)")
        if bad:
            self.failures.append(f"{label}: HTTP {response.status_code} {response.text[:300]!r}")


class _FormParser(HTMLParser):
    """Collect the inputs of the model form the way a browser would submit them."""

    def __init__(self) -> None:
        super().__init__()
        self.values: dict[str, Any] = {}
        self._multiple = False
        self._in_form = False
        self._select: str | None = None
        self._textarea: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "form" and a.get("data-testid") == "model-form":
            self._in_form = True
        if not self._in_form:
            return
        name = a.get("name")
        if tag == "input" and name and a.get("type") not in {"submit", "button", "file", "search"}:
            if a.get("type") == "checkbox":
                if "checked" in a:
                    self.values[name] = a.get("value", "on")
            else:
                self.values[name] = a.get("value", "")
        elif tag == "select" and name:
            self._select = name
            self._multiple = "multiple" in a
            if self._multiple:
                self.values[name] = []
        elif tag == "option" and self._select and "selected" in a:
            if self._multiple:
                self.values[self._select].append(a.get("value", ""))
            else:
                self.values[self._select] = a.get("value", "")
        elif tag == "textarea" and name:
            self._textarea = name
            self.values[name] = ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._in_form = False
        elif tag == "select":
            self._select = None
        elif tag == "textarea":
            self._textarea = None

    def handle_data(self, data: str) -> None:
        if self._textarea:
            self.values[self._textarea] += data


def _fields(values: dict[str, Any]) -> list[tuple[str, tuple[None, str]]]:
    """Multipart fields for ``values``; a multi-select repeats its name once per option."""
    out: list[tuple[str, tuple[None, str]]] = []
    for key, value in values.items():
        items = value if isinstance(value, list) else [value]
        out.extend((key, (None, item)) for item in items)
    return out


async def _snapshot(engine: Any, model: type, pk: Any) -> dict[str, str]:
    async with AsyncSession(engine) as session:
        row = await session.get(model, pk)
        mapper = sa_inspect(model)
        return {c.key: repr(getattr(row, c.key)) for c in mapper.column_attrs}


async def _roundtrip(
    client: httpx.AsyncClient, engine: Any, model: type, pk: Any, base: str, report: Report
) -> None:
    name = model.__name__.lower()
    before = await _snapshot(engine, model, pk)
    page = await client.get(f"{base}/{pk}/edit")
    parser = _FormParser()
    parser.feed(page.text)
    response = await client.put(
        f"{base}/{pk}",
        files=_fields(parser.values),
        headers={"HX-Request": "true"},
    )
    report.record(f"{name} edit submit {pk}", response)
    if response.status_code >= _REJECTED:
        errors = re.findall(
            r'data-testid="([\w-]+)-errors"[^>]*>\s*(?:<[^>]+>\s*)*([^<]+)', response.text
        )
        report.roundtrip.append(f"{name}/{pk}: HTTP {response.status_code} {errors[:6]}")
        return
    after = await _snapshot(engine, model, pk)
    for column, old in before.items():
        if after[column] != old:
            report.roundtrip.append(f"{name}/{pk}.{column}: {old[:50]} -> {after[column][:50]}")


def _vary(column: Any, value: str) -> str:
    """A new value for a unique column: a fresh UUID, or the text with a random suffix."""
    try:
        uuid.UUID(value)
    except ValueError:
        room = (getattr(column.type, "length", None) or 60) - 7
        return f"{value[:room]}-{uuid.uuid4().hex[:6]}"
    return str(uuid.uuid4())


async def _create(
    client: httpx.AsyncClient, engine: Any, model: type, pk: Any, base: str, report: Report
) -> None:
    """Post the first row's edit form as a new row, varying the unique columns."""
    name = model.__name__.lower()
    if (await client.get(f"{base}/create")).status_code != _OK:
        return  # read-only or create disabled for this model
    parser = _FormParser()
    parser.feed((await client.get(f"{base}/{pk}/edit")).text)
    # Inline rows are new on a create, so they must not name the pk of an existing row.
    parser.values = {k: v for k, v in parser.values.items() if not re.search(r"-\d+-pk$", k)}
    mapper = sa_inspect(model)
    pk_keys = {c.key for c in mapper.primary_key}
    for column in mapper.columns:
        if (column.unique or column.key in pk_keys) and parser.values.get(column.key):
            parser.values[column.key] = _vary(column, parser.values[column.key])
        elif column.key in pk_keys and isinstance(column.type, String):
            # A natural key is on the create form but not on the edit form.
            parser.values[column.key] = uuid.uuid4().hex[:8]
    async with AsyncSession(engine) as session:
        before = (await session.execute(select(func.count()).select_from(model))).scalar_one()
    response = await client.post(base, files=_fields(parser.values), headers={"HX-Request": "true"})
    report.record(f"{name} create submit", response)
    async with AsyncSession(engine) as session:
        after = (await session.execute(select(func.count()).select_from(model))).scalar_one()
    if response.status_code >= _REJECTED or after != before + 1:
        errors = re.findall(
            r'data-testid="([\w-]+)-errors"[^>]*>\s*(?:<[^>]+>\s*)*([^<]+)', response.text
        )
        report.roundtrip.append(
            f"{name} create: HTTP {response.status_code}, rows {before} -> {after} {errors[:6]}"
        )


async def _probe_model(client: httpx.AsyncClient, engine: Any, model: type, report: Report) -> None:
    mapper = sa_inspect(model)
    name = model.__name__.lower()
    base = f"/admin/{name}"
    columns = [c.key for c in mapper.column_attrs]
    pk_cols = [c.key for c in mapper.primary_key]

    report.record(f"{name} list", await client.get(base))
    report.record(f"{name} deep page", await client.get(base, params={"page": 2}))
    report.record(f"{name} search", await client.get(base, params={"q": "a"}))
    report.record(f"{name} search unicode", await client.get(base, params={"q": "☃ 😀"}))
    for col in columns:
        for direction in ("", "-"):
            report.record(
                f"{name} sort {direction}{col}",
                await client.get(base, params={"sort": f"{direction}{col}"}),
            )
        report.record(f"{name} filter {col}", await client.get(base, params={col: "1"}))
    report.record(f"{name} create form", await client.get(f"{base}/create"))

    async with AsyncSession(engine) as session:
        rows = (await session.execute(select(model).limit(5))).scalars().all()
        ids = [tuple(getattr(row, key) for key in pk_cols) for row in rows]
    for pk in ids:
        item_id = "/".join(str(part) for part in pk)
        report.record(f"{name} detail {item_id}", await client.get(f"{base}/{item_id}"))
        if len(pk_cols) == 1:
            report.record(f"{name} edit {item_id}", await client.get(f"{base}/{item_id}/edit"))
            await _roundtrip(client, engine, model, pk[0], base, report)
    if len(pk_cols) == 1 and ids:
        await _create(client, engine, model, ids[0][0], base, report)


async def _login(client: httpx.AsyncClient, credentials: str) -> None:
    """Sign in as ``user:password`` and send the CSRF token with every later request."""
    username, _, password = credentials.partition(":")
    page = await client.get("/admin/login")
    match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    if match is None:
        raise SystemExit("PROBE_LOGIN is set but /admin/login has no CSRF token")
    token = match.group(1)
    response = await client.post(
        "/admin/login",
        data={"username": username, "password": password, "csrf_token": token},
    )
    if "login-form" in response.text:
        raise SystemExit(f"login as {username!r} was refused")
    client.headers["X-CSRF-Token"] = token


async def main(strict: bool) -> int:
    module = importlib.import_module(os.environ.get("PROBE_APP", "examples.mysql.main"))
    report = Report()
    async with module.app.router.lifespan_context(module.app):
        transport = httpx.ASGITransport(app=module.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://probe", follow_redirects=True
        ) as client:
            if credentials := os.environ.get("PROBE_LOGIN"):
                await _login(client, credentials)
            for model in site.get_registered_models():
                await _probe_model(client, module.engine, model, report)
    print(
        f"{report.checks} requests, {len(report.failures)} failures, "
        f"{len(report.roundtrip)} round-trip diffs"
    )
    for failure in report.failures:
        print(" FAIL", failure)
    for diff in report.roundtrip:
        print(" DIFF", diff)
    return len(report.failures) + (len(report.roundtrip) if strict else 0)


if __name__ == "__main__":
    sys.exit(asyncio.run(main(strict="--strict" in sys.argv)))
