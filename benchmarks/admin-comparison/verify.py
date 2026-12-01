"""Check that each function does what its name says before it is measured.

A status code is not enough: a list that ignores an unknown filter parameter still answers
200, and a fast wrong answer would look like a fast tool. Before the load, ``run.py`` sends
every function once (with a fixed random seed) and compares the page or the database with
what the seeded data says it must show:

* list functions: the SKU of the first row the database returns for the same query is on
  the page, and for the filters a row the filter excludes is not; the page shows the
  ``count(*)`` of the query, an estimate marked as one, or no total, as the tool's
  :meth:`tools.Tool.total` says (a tool that documents a list without a total shows none);
* detail: the product's SKU is on the page;
* edit and save, create, delete: the database holds (or no longer holds) the row.

A function that fails its check is reported as failed, with the reason, and not measured.

Every check request goes out on a new connection (``Connection: close``): an app that answers
500 through an unhandled exception may drop its keep-alive connection, and the next check
must not report that dropped connection as its own failure.

Before the other checks, one search request is sent on its own and the database's scan
counters are read before and after it (:meth:`Checker.search_scans`): the method requires
every search to be SQL the shared ``pg_trgm`` index serves, and the counters show whether it
was, without trusting the tool's SQL to be what its docs say.
"""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass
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
TRIGRAM_INDEX = "ix_product_name_trgm"
_SCANS_SQL = text(
    "SELECT (SELECT idx_scan FROM pg_stat_user_indexes WHERE indexrelname = :index),"
    " (SELECT seq_scan FROM pg_stat_user_tables WHERE relname = 'product')"
)
#: Seconds to wait for the app's database sessions to publish their scan counters: an idle
#: PostgreSQL backend flushes its statistics within 10 s.
STATS_SETTLE = 11.0
#: The seed of the search the scan probe sends (not the one the check sends).
PROBE_SEED = 11


@dataclass(frozen=True)
class Expected:
    """What a list page must show: a SKU, a SKU it must not show, and the query's total."""

    present: str
    absent: str | None
    total: int


def _first_sku(conn: Connection, where: str, order: str, **params: Any) -> str | None:
    params.setdefault("offset", 0)
    row = conn.execute(text(_LIST_SQL.format(where=where, order=order)), params).first()
    return None if row is None else str(row[1])


def _count(conn: Connection, where: str, **params: Any) -> int:
    sql = f"SELECT count(*) FROM product {where}"  # noqa: S608 - ``where`` is fixed text
    return int(conn.execute(text(sql), params).scalar_one())


def _seeded(seed: int, rows: int) -> Context:
    return Context(rows=rows, rng=random.Random(seed))  # noqa: S311 - reproducible check


def expectation(conn: Connection, function: str, seed: int, rows: int) -> Expected:
    """What the page of list function ``function`` must show.

    Replays the random choices of :func:`tools.Tool.plan` with the same ``seed``; each list
    plan draws its parameters before anything else.
    """
    ctx = _seeded(seed, rows)
    absent: str | None = None
    where: str = ""
    params: dict[str, Any] = {}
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
        where, params = "WHERE name ILIKE :term", {"term": f"%{search_term(ctx)}%"}
        present = _first_sku(conn, where, "id", **params) or ""
    elif function == "filter_fk":
        where, params = "WHERE supplier_id = :s", {"s": ctx.rng.randint(1, 600)}
        present = _first_sku(conn, where, "id", **params) or ""
        absent = _first_sku(conn, "WHERE supplier_id <> :s", "id", **params)
    elif function == "filter_date":
        start, end = date_window(ctx)
        where, params = "WHERE created_on BETWEEN :a AND :b", {"a": start, "b": end}
        present = _first_sku(conn, where, "id", **params) or ""
        absent = _first_sku(conn, "WHERE created_on NOT BETWEEN :a AND :b", "id", **params)
    else:
        msg = f"{function!r} is not a list function"
        raise ValueError(msg)
    return Expected(present, absent, _count(conn, where, **params))


def page_problem(body: str, present: str, absent: str | None) -> str | None:
    """Why ``body`` is not the expected page, or ``None`` when it is."""
    if not present:
        return "the database has no row for this query"
    if not re.search(rf"\b{re.escape(present)}\b", body):
        return f"{present} is missing from the page"
    if absent and re.search(rf"\b{re.escape(absent)}\b", body):
        return f"{absent} is on the page but the query excludes it"
    return None


def _number(value: int) -> str:
    """A regex for ``value`` as a page may print it: ``1000000``, ``1,000,000``, ``1 000 000``."""
    digits = str(value)
    head = len(digits) % 3 or 3
    groups = [digits[:head]] + [digits[i : i + 3] for i in range(head, len(digits), 3)]
    return r"(?<![\d~.,])" + r"[,.\u00a0\u202f' ]?".join(groups) + r"(?![\d]|[.,]\d)"


def total_problem(body: str, kind: str | None, total: int) -> str | None:
    """Why ``body`` does not show the total the tool promises, or ``None``.

    ``kind`` is :meth:`tools.Tool.total`: ``"exact"`` needs the ``count(*)`` of the query,
    ``"estimate"`` a number marked with ``~``, ``"none"`` (or ``None``) nothing.
    """
    if kind == "exact" and not re.search(_number(total), body):
        return f"the page does not show the total {total}"
    if kind == "estimate" and not re.search(r"~\s*\d", body):
        return "the page shows no total marked as an estimate (~)"
    return None


def scan_verdict(before: tuple[int, int], after: tuple[int, int]) -> dict[str, Any]:
    """What the scan counters say about one search: ``before`` and ``after`` are
    ``(trigram index scans, product sequential scans)``."""
    index_scans, seq_scans = after[0] - before[0], after[1] - before[1]
    return {
        "trigram_index_scans": index_scans,
        "product_seq_scans": seq_scans,
        "served_by_trigram_index": index_scans > 0 and seq_scans == 0,
    }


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
        # A new connection per check: one check's dropped connection is never the next one's.
        self.session.headers["Connection"] = "close"
        self.token = ""  # the CSRF token, set at sign-in
        #: The scan counters of the probe search (:meth:`search_scans`), once it ran.
        self.search_plan: dict[str, Any] | None = None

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
        try:
            page = self.session.get(self.base + self.tool.login_path, timeout=30)
        except OSError as exc:  # requests' errors: the app dropped the connection
            return f"GET {self.tool.login_path} got no answer ({type(exc).__name__})"
        self.token = self.tool.csrf_token(page.text, self.session.cookies)
        if self.tool.csrf_header is not None:
            self.session.headers[self.tool.csrf_header] = self.token
        resp = self._send_all([self.tool.login(self.username, self.password, self.token)])
        return resp if isinstance(resp, str) else None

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

    def scan_counts(self) -> tuple[int, int]:
        """``(trigram index scans, product sequential scans)`` the database counted so far."""
        with self.engine.connect() as conn:
            row = conn.execute(_SCANS_SQL, {"index": TRIGRAM_INDEX}).one()
        return int(row[0] or 0), int(row[1] or 0)

    def search_scans(self, settle: float = STATS_SETTLE) -> dict[str, Any] | None:
        """Send one search and say whether the trigram index served it, or ``None`` when
        the tool has no search."""
        plan = self.tool.plan("search", _seeded(PROBE_SEED, self.rows))
        if isinstance(plan, Unsupported):
            return None
        before = self.scan_counts()
        resp = self._send_all(plan)
        if isinstance(resp, str):
            return {"error": resp}
        time.sleep(settle)
        return scan_verdict(before, self.scan_counts())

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
            expected = expectation(conn, function, seed, self.rows)
            return page_problem(resp.text, expected.present, expected.absent) or total_problem(
                resp.text, self.tool.total(function, self.rows), expected.total
            )

    def check_all(self, functions: list[str]) -> dict[str, str | None]:
        """Sign in, probe the search plan, then check every function in ``functions`` (in
        method order)."""
        problem = self.sign_in()
        if problem is None and "search" in functions:
            # First, while no other check has left scan counters to flush.
            self.search_plan = self.search_scans()
        results: dict[str, str | None] = {}
        for function in FUNCTIONS:
            if function in functions:
                results[function] = problem or self.check(function)
        self.engine.dispose()
        return results
