"""What each benchmark function means as HTTP requests, per contender.

The load script (``locustfile.py``) knows nothing about any admin: it asks a :class:`Tool` for
the sign-in form and for the requests of one function, and sends them. A function is what one
person's action costs, so it can be more than one request (opening the edit form and saving
it is two). A tool that cannot do a function returns :class:`Unsupported` with a link to its
docs, and the report shows "not supported" instead of a blank.

Everything here is pure: no network, no database. The random choices come from the ``rng``
in the :class:`Context`, so a test can pin them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, NoReturn

from models import DAYS, FIRST_DAY, SUPPLIERS, WAREHOUSES, name_for, sku_for

if TYPE_CHECKING:
    import random

#: The functions of the method, in the order the runner measures them. The writes come last
#: so the reads see the seeded table.
FUNCTIONS = (
    "sign_in",
    "list_first",
    "list_deep",
    "sort_indexed",
    "sort_unindexed",
    "search",
    "filter_fk",
    "filter_date",
    "detail",
    "edit_save",
    "create",
    "delete",
)
LABELS = {
    "sign_in": "Sign in",
    "list_first": "List, first page",
    "list_deep": "List, deep page",
    "sort_indexed": "Sort, indexed column",
    "sort_unindexed": "Sort, unindexed column",
    "search": "Substring search",
    "filter_fk": "Filter by foreign key",
    "filter_date": "Filter by date range",
    "detail": "Detail page",
    "edit_save": "Edit and save",
    "create": "Create",
    "delete": "Delete",
}
PAGE_SIZE = 25
#: The deep page starts at this offset, or half the table when it is smaller.
DEEP_OFFSET = 500_000
DATE_WINDOW_DAYS = 7


@dataclass(frozen=True)
class Call:
    """One HTTP request of a function."""

    method: str
    path: str
    params: dict[str, str] = field(default_factory=dict)
    data: dict[str, str] | None = None
    #: Status codes that count as success (redirects are not followed).
    ok: tuple[int, ...] = (200,)
    #: Text in the body that marks a failure despite an ``ok`` status.
    reject: str | None = None


@dataclass(frozen=True)
class Unsupported:
    """A function the tool cannot do, and where its docs say so."""

    reason: str
    doc: str


@dataclass
class Context:
    """What a function's requests may depend on."""

    rows: int
    rng: random.Random
    #: The product the delete function removes (from the pool the runner inserted).
    delete_id: int = 0


def deep_page(rows: int, page_size: int = PAGE_SIZE) -> int:
    """The 1-based page number at :data:`DEEP_OFFSET` (or half of a smaller table)."""
    offset = min(DEEP_OFFSET, rows // 2)
    return offset // page_size + 1


def search_term(ctx: Context) -> str:
    """Five digits of a random product's number: a substring matching a handful of names."""
    return f"{ctx.rng.randint(0, ctx.rows - 1):07d}"[2:]


def date_window(ctx: Context) -> tuple[date, date]:
    """A random inclusive window of :data:`DATE_WINDOW_DAYS` days inside the seeded dates."""
    start = FIRST_DAY + timedelta(days=ctx.rng.randrange(DAYS - DATE_WINDOW_DAYS))
    return start, start + timedelta(days=DATE_WINDOW_DAYS - 1)


def product_values(ctx: Context, product_id: int | None = None) -> dict[str, str]:
    """Form values of a product: the seeded SKU and name of ``product_id``, or new ones."""
    if product_id is None:
        sku = f"NEW-{ctx.rng.getrandbits(48):012x}"
        name = f"New product {sku[4:]}"
    else:
        sku, name = sku_for(product_id), name_for(product_id)
    return {
        "sku": sku,
        "name": name,
        "price": f"{ctx.rng.randint(100, 50_000) / 100:.2f}",
        "stock": str(ctx.rng.randint(0, 500)),
        "created_on": (FIRST_DAY + timedelta(days=ctx.rng.randrange(DAYS))).isoformat(),
    }


class Tool:
    """One contender: its package, its sign-in form and its URL for each function."""

    key: str
    title: str
    package: str
    docs: str
    login_path: str
    #: Regex whose group 1 is the CSRF token on the login page, and the header that carries
    #: it on later unsafe requests. ``None`` when the tool has no CSRF protection.
    csrf_pattern: str | None = None
    csrf_header: str | None = None

    def login(self, username: str, password: str, token: str) -> Call:
        raise NotImplementedError

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        raise NotImplementedError


class HyperAdmin(Tool):
    key = "hyperadmin"
    title = "HyperAdmin"
    package = "hyper-admin"
    docs = "https://yevheniidehtiar.github.io/hyper-admin/"
    login_path = "/admin/login"
    csrf_pattern = r'name="csrf_token" value="([^"]+)"'
    csrf_header = "X-CSRF-Token"
    _list = "/admin/product"

    def login(self, username: str, password: str, token: str) -> Call:
        data = {"username": username, "password": password, "csrf_token": token}
        return Call("POST", self.login_path, data=data, ok=(302, 303))

    def _values(self, ctx: Context, product_id: int | None = None) -> dict[str, str]:
        return {
            **product_values(ctx, product_id),
            "supplier_id": str(ctx.rng.randint(1, SUPPLIERS)),
            "warehouse_id": str(ctx.rng.randint(1, WAREHOUSES)),
        }

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        if function in _LIST_FUNCTIONS:
            return [Call("GET", self._list, params=self._list_params(function, ctx))]
        if function == "detail":
            return [Call("GET", f"{self._list}/{ctx.rng.randint(1, ctx.rows)}")]
        if function == "edit_save":
            product_id = ctx.rng.randint(1, ctx.rows)
            item = f"{self._list}/{product_id}"
            return [
                Call("GET", f"{item}/edit"),
                Call("PUT", item, data=self._values(ctx, product_id), ok=(200, 303)),
            ]
        if function == "create":
            return [
                Call("GET", f"{self._list}/create"),
                Call("POST", self._list, data=self._values(ctx), ok=(303,)),
            ]
        if function == "delete":
            return [Call("DELETE", f"{self._list}/{ctx.delete_id}", ok=(200, 204, 303))]
        return _unknown(function)

    def _list_params(self, function: str, ctx: Context) -> dict[str, str]:
        if function == "list_deep":
            return {"page": str(deep_page(ctx.rows))}
        if function == "sort_indexed":
            return {"sort_by": "sku", "sort_direction": "desc"}
        if function == "sort_unindexed":
            return {"sort_by": "price", "sort_direction": "desc"}
        if function == "search":
            return {"search": search_term(ctx)}
        if function == "filter_fk":
            return {"filter_supplier_id": str(ctx.rng.randint(1, SUPPLIERS))}
        if function == "filter_date":
            start, end = date_window(ctx)
            return {"created_on__gte": start.isoformat(), "created_on__lte": end.isoformat()}
        return {}


class SQLAdmin(Tool):
    key = "sqladmin"
    title = "SQLAdmin"
    package = "sqladmin"
    docs = "https://aminalaee.github.io/sqladmin/"
    login_path = "/admin/login"
    _base = "/admin/product"

    def login(self, username: str, password: str, token: str) -> Call:  # noqa: ARG002
        return Call(
            "POST", self.login_path, data={"username": username, "password": password}, ok=(302,)
        )

    def _values(self, ctx: Context, product_id: int | None = None) -> dict[str, str]:
        # The form shows the relationships, not the foreign-key columns.
        return {
            **product_values(ctx, product_id),
            "supplier": str(ctx.rng.randint(1, SUPPLIERS)),
            "warehouse": str(ctx.rng.randint(1, WAREHOUSES)),
        }

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        if function in _LIST_FUNCTIONS:
            return [Call("GET", f"{self._base}/list", params=self._list_params(function, ctx))]
        if function == "detail":
            return [Call("GET", f"{self._base}/details/{ctx.rng.randint(1, ctx.rows)}")]
        if function == "edit_save":
            product_id = ctx.rng.randint(1, ctx.rows)
            edit = f"{self._base}/edit/{product_id}"
            return [
                Call("GET", edit),
                Call("POST", edit, data=self._values(ctx, product_id), ok=(302,)),
            ]
        if function == "create":
            create = f"{self._base}/create"
            return [Call("GET", create), Call("POST", create, data=self._values(ctx), ok=(302,))]
        if function == "delete":
            # The delete route answers 200 with the list URL, carrying ``error=`` on failure.
            params = {"pks": str(ctx.delete_id)}
            return [Call("DELETE", f"{self._base}/delete", params=params, reject="error=")]
        return _unknown(function)

    def _list_params(self, function: str, ctx: Context) -> dict[str, str]:
        if function == "list_deep":
            return {"page": str(deep_page(ctx.rows))}
        if function == "sort_indexed":
            return {"sortBy": "sku", "sort": "desc"}
        if function == "sort_unindexed":
            return {"sortBy": "price", "sort": "desc"}
        if function == "search":
            return {"search": search_term(ctx)}
        if function == "filter_fk":
            return {"supplier_id": str(ctx.rng.randint(1, SUPPLIERS))}
        if function == "filter_date":
            # Two OperationColumnFilters on created_on; their operators are strict, so the
            # inclusive window becomes "after the day before" and "before the day after".
            start, end = date_window(ctx)
            return {
                "created_on_from": (start - timedelta(days=1)).isoformat(),
                "created_on_from_op": "greater_than",
                "created_on_to": (end + timedelta(days=1)).isoformat(),
                "created_on_to_op": "less_than",
            }
        return {}


_LIST_FUNCTIONS = frozenset(
    {
        "list_first",
        "list_deep",
        "sort_indexed",
        "sort_unindexed",
        "search",
        "filter_fk",
        "filter_date",
    }
)


def _unknown(function: str) -> NoReturn:
    msg = f"unknown function {function!r}; expected one of {', '.join(FUNCTIONS)}"
    raise ValueError(msg)


TOOLS: dict[str, Tool] = {tool.key: tool for tool in (HyperAdmin(), SQLAdmin())}


def tool(key: str) -> Tool:
    """The contender named ``key``."""
    try:
        return TOOLS[key]
    except KeyError:
        msg = f"unknown tool {key!r}; expected one of {', '.join(TOOLS)}"
        raise ValueError(msg) from None
