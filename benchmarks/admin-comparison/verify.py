"""Check that each function does what its name says before it is measured.

A status code is not enough: a list that ignores an unknown filter parameter still answers
200, and a fast wrong answer would look like a fast tool. Before the load, ``run.py`` sends
every function once (with a fixed random seed) and compares the page or the database with
what the seeded data says it must show:

* list functions: the SKU of the first row the database returns for the same query is on
  the page, and for the filters a row the filter excludes is not;
* detail: the product's SKU is on the page;
* edit and save, create, delete: the database holds (or no longer holds) the row.

A function that fails its check is reported as failed, with the reason, and not measured.
"""

from __future__ import annotations

import random
import re
from typing import TYPE_CHECKING, Any

from models import sku_for
from seed import add_delete_pool
from sqlalchemy import create_engine, text
from tools import (
    FUNCTIONS,
    Call,
    Context,
    Tool,
    Unsupported,
    date_window,
    deep_page,
    payload,
    search_term,
    target_id,
)

if TYPE_CHECKING:
    import requests
    from sqlalchemy.engine import Connection

_LIST_SQL = "SELECT id, sku FROM product {where} ORDER BY {order} LIMIT 1 OFFSET :offset"


def _first_sku(conn: Connection, where: str, order: str, **params: Any) -> str | None:
    params.setdefault("offset", 0)
    row = conn.execute(text(_LIST_SQL.format(where=where, order=order)), params).first()
    return None if row is None else str(row[1])


def _seeded(seed: int, rows: int) -> Context:
    return Context(rows=rows, rng=random.Random(seed))  # noqa: S311 - reproducible check


def expectation(conn: Connection, function: str, seed: int, rows: int) -> tuple[str, str | None]:
    """``(must appear, must not appear)`` on the page of list function ``function``.

    Replays the random choices of :func:`tools.Tool.plan` with the same ``seed``; each list
    plan draws its parameters before anything else.
    """
    ctx = _seeded(seed, rows)
    absent: str | None = None
    if function == "list_first":
        present, absent = sku_for(1), sku_for(26)
    elif function == "list_deep":
        offset = (deep_page(rows) - 1) * 25
        present = _first_sku(conn, "", "id", offset=offset) or ""
        absent = sku_for(1)
    elif function == "sort_indexed":
        present = _first_sku(conn, "", "sku DESC") or ""
    elif function == "sort_unindexed":
        present = _first_sku(conn, "", "price DESC, id") or ""
    elif function == "search":
        term = search_term(ctx)
        present = _first_sku(conn, "WHERE name ILIKE :term", "id", term=f"%{term}%") or ""
    elif function == "filter_fk":
        supplier = ctx.rng.randint(1, 600)
        present = _first_sku(conn, "WHERE supplier_id = :s", "id", s=supplier) or ""
        absent = _first_sku(conn, "WHERE supplier_id <> :s", "id", s=supplier)
    elif function == "filter_date":
        start, end = date_window(ctx)
        where = "WHERE created_on BETWEEN :a AND :b"
        present = _first_sku(conn, where, "id", a=start, b=end) or ""
        absent = _first_sku(conn, "WHERE created_on NOT BETWEEN :a AND :b", "id", a=start, b=end)
    else:
        msg = f"{function!r} is not a list function"
        raise ValueError(msg)
    return present, absent


def page_problem(body: str, present: str, absent: str | None) -> str | None:
    """Why ``body`` is not the expected page, or ``None`` when it is."""
    if not present:
        return "the database has no row for this query"
    if not re.search(rf"\b{re.escape(present)}\b", body):
        return f"{present} is missing from the page"
    if absent and re.search(rf"\b{re.escape(absent)}\b", body):
        return f"{absent} is on the page but the query excludes it"
    return None


def saved_problem(conn: Connection, values: dict[str, Any]) -> str | None:
    """Why the database does not hold the price a save sent for its SKU, or ``None``."""
    found = conn.execute(
        text("SELECT price FROM product WHERE sku = :sku"), {"sku": values["sku"]}
    ).scalar_one_or_none()
    if found is None or f"{found:.2f}" != f"{float(values['price']):.2f}":
        return f"the database does not hold the saved price of {values['sku']}"
    return None


class Checker:
    """Signs in to one running contender and checks each function once."""

    def __init__(
        self, tool: Tool, base: str, db_url: str, rows: int, username: str, password: str
    ) -> None:
        import requests  # noqa: PLC0415 - runner-only dependency (comes with locust)

        self.tool, self.base, self.rows = tool, base, rows
        self.db_url, self.username, self.password = db_url, username, password
        self.engine = create_engine(db_url)
        self.session: requests.Session = requests.Session()
        self.token = ""  # the CSRF token, set at sign-in

    def _send(self, call: Call) -> requests.Response:
        if self.tool.csrf_cookie is not None and self.tool.csrf_header is not None:
            self.session.headers[self.tool.csrf_header] = self.tool.csrf_token(
                "", self.session.cookies
            )
        call = self.tool.with_csrf(call, self.token)
        return self.session.request(
            call.method,
            self.base + call.path,
            params=call.params or None,
            data=call.data,
            json=call.json,
            allow_redirects=False,
            timeout=60,
        )

    def sign_in(self) -> str | None:
        page = self.session.get(self.base + self.tool.login_path, timeout=30)
        self.token = self.tool.csrf_token(page.text, self.session.cookies)
        if self.tool.csrf_header is not None:
            self.session.headers[self.tool.csrf_header] = self.token
        call = self.tool.login(self.username, self.password, self.token)
        resp = self._send(call)
        if resp.status_code not in call.ok:
            return f"sign-in answered {resp.status_code}"
        return None

    def _send_all(self, plan: list[Call]) -> requests.Response | str:
        """Send every request of ``plan``: the last response, or why one of them failed."""
        for call in plan:
            try:
                resp = self._send(call)
            except OSError as exc:  # requests' errors: the app dropped the connection
                return f"{call.method} {call.path} got no answer ({type(exc).__name__})"
            if resp.status_code not in call.ok:
                return f"{call.method} {call.path} answered {resp.status_code}"
            if call.reject and call.reject in resp.text:
                return f"{call.method} {call.path} answered {call.reject!r}"
        return resp

    def check(self, function: str, seed: int = 7) -> str | None:
        """``None`` when ``function`` does what it says, else the reason it does not."""
        if function == "sign_in":
            return self.sign_in()
        ctx = _seeded(seed, self.rows)
        if function == "delete":
            ctx.delete_id = add_delete_pool(self.db_url, 1, "check")[0]
        plan = self.tool.plan(function, ctx)
        if isinstance(plan, Unsupported):
            return None
        resp = self._send_all(plan)
        if isinstance(resp, str):
            return resp
        last = plan[-1]
        with self.engine.connect() as conn:
            if function == "detail":
                return page_problem(resp.text, sku_for(target_id(last)), None)
            if function in {"edit_save", "create"}:
                return saved_problem(conn, payload(last))
            if function == "delete":
                gone = conn.execute(
                    text("SELECT count(*) FROM product WHERE id = :id"), {"id": ctx.delete_id}
                ).scalar_one()
                return None if gone == 0 else f"product {ctx.delete_id} is still there"
            return page_problem(resp.text, *expectation(conn, function, seed, self.rows))

    def check_all(self, functions: list[str]) -> dict[str, str | None]:
        """Sign in, then check every function in ``functions`` (in method order)."""
        problem = self.sign_in()
        results: dict[str, str | None] = {}
        for function in FUNCTIONS:
            if function in functions:
                results[function] = problem or self.check(function)
        self.engine.dispose()
        return results
