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

import re
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, ClassVar, NoReturn

from models import DAYS, FIRST_DAY, SUPPLIERS, WAREHOUSES, name_for, sku_for

if TYPE_CHECKING:
    import random
    from collections.abc import Mapping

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
#: HyperAdmin's ``count_estimate_threshold`` in ``apps/hyperadmin_app.py``.
COUNT_ESTIMATE_THRESHOLD = 100_000
#: Distinct search terms: :func:`search_term` keeps five digits of a product number.
SEARCH_TERMS = 100_000


@dataclass(frozen=True)
class Call:
    """One HTTP request of a function."""

    method: str
    path: str
    params: dict[str, str] = field(default_factory=dict)
    #: A form body (``application/x-www-form-urlencoded``).
    data: dict[str, str] | None = None
    #: A JSON body, for a tool whose browser client talks to a JSON API.
    json: dict[str, Any] | None = None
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
    """One contender: its package, its sign-in form and its URL for each function.

    Besides the requests, a tool says what its cells are not comparable on (``api``, the kind
    of list total, how it checks a password), so the report can print it next to the numbers.
    """

    key: str
    title: str
    package: str
    docs: str
    login_path: str
    #: The app and its pins: ``apps/<app>_app.py`` and ``envs/<app>.txt`` (``None``: the key).
    #: Two rows of one tool share them and differ in ``app_env``.
    app: str | None = None
    #: Extra environment of the app process.
    app_env: ClassVar[dict[str, str]] = {}
    #: The functions this row measures (``None``: every function of the method).
    only: frozenset[str] | None = None
    #: What the measured responses are: rendered ``"HTML"``, or ``"JSON"`` from the API a
    #: single-page app calls.
    api: str = "HTML"
    #: Seconds a filtered list total is cached (0: counted on every request).
    count_cache_ttl: int = 0
    #: A WSGI app served on a thread pool (``apps/CONFIG.md``), not an ASGI one.
    wsgi: bool = False
    #: Where the sign-in checks the Argon2 hash, shown next to the sign-in figures.
    login_note: str = ""
    #: A difference printed under the summary table whenever this row is in it.
    caveat: str = ""
    #: Regex whose group 1 is the CSRF token on the login page, and the header that carries
    #: it on later unsafe requests. ``None`` when the tool has no CSRF protection.
    csrf_pattern: str | None = None
    csrf_header: str | None = None
    #: The form field that carries the token in every form body (Flask-Admin's ``SecureForm``
    #: reads it from the form only).
    csrf_field: str | None = None
    #: A cookie whose current value is the token, read again before every request (Django
    #: rotates the token when a user signs in; its docs read it from the cookie for scripts).
    csrf_cookie: str | None = None

    def csrf_token(self, page: str, cookies: Mapping[str, str | None]) -> str:
        """The CSRF token to send now: from the cookie, from the login page, or none."""
        if self.csrf_cookie is not None:
            return cookies.get(self.csrf_cookie) or ""
        if self.csrf_pattern is not None:
            match = re.search(self.csrf_pattern, page)
            return match.group(1) if match else ""
        return ""

    def with_csrf(self, call: Call, token: str) -> Call:
        """``call`` with ``token`` in its form body, for a tool that reads it there."""
        if self.csrf_field is None or call.data is None:
            return call
        return replace(call, data={**call.data, self.csrf_field: token})

    @property
    def app_key(self) -> str:
        """The name of the app module and of the requirements file."""
        return self.app or self.key

    def measures(self, function: str) -> bool:
        """Whether this row has a cell for ``function``."""
        return self.only is None or function in self.only

    def total(self, function: str, rows: int) -> str | None:  # noqa: ARG002 - for overrides
        """How the list page of ``function`` shows its total.

        ``"exact"``, ``"estimate"`` (marked as one) or ``"none"``; ``None`` for a function
        that is not a list.
        """
        return "exact" if function in LIST_FUNCTIONS else None

    def notes(self, function: str, rows: int) -> list[str]:
        """What a reader must know to compare this cell with the other contenders'."""
        notes = []
        if self.api != "HTML":
            notes.append(f"{self.api} API, not rendered HTML")
        if function == "sign_in" and self.login_note:
            notes.append(self.login_note)
        kind = self.total(function, rows)
        if kind == "estimate":
            notes.append("total: the planner's estimate, marked ~")
        elif kind == "none":
            notes.append("no total")
        if self.count_cache_ttl and function in FILTERED_FUNCTIONS:
            notes.append(f"total cached {self.count_cache_ttl} s")
        return notes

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
    login_note = "Argon2 checked on the event loop (built-in SessionAuthBackend)"
    caveat = (
        "HyperAdmin: an unfiltered list of 100,000 rows or more shows the planner's estimate, "
        "marked ~ (`count_estimate_threshold`); a search or filter counts exactly on every "
        "request in this row (`count_cache_ttl` off). Its built-in login checks Argon2 on the "
        "event loop, so concurrent sign-ins queue behind each other."
    )
    _list = "/admin/product"

    def total(self, function: str, rows: int) -> str | None:
        if function in UNFILTERED_FUNCTIONS and rows >= COUNT_ESTIMATE_THRESHOLD:
            return "estimate"
        return super().total(function, rows)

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
        if function in LIST_FUNCTIONS:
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


class HyperAdminCached(HyperAdmin):
    """HyperAdmin again, with the guide's count cache: a row of its own, filtered lists only.

    No other contender caches a total, and the benchmark's key space is small (600
    suppliers), so the cache would decide the comparison row; it is published beside it.
    """

    key = "hyperadmin_cached"
    title = "HyperAdmin + count cache"
    app = "hyperadmin"
    app_env: ClassVar[dict[str, str]] = {"BENCH_COUNT_CACHE_TTL": "60"}
    only = frozenset({"search", "filter_fk", "filter_date"})
    count_cache_ttl = 60
    caveat = (
        "HyperAdmin + count cache: the same app with `count_cache_ttl=60`, the guide's option, "
        "measured on the search and the two filters. The hit rate in Notes follows from the key "
        "space of the method (600 suppliers, 2,183 date windows, up to 100,000 search terms) "
        "and the measured rate; a workload with more distinct filters hits the cache less."
    )


class SQLAdmin(Tool):
    key = "sqladmin"
    title = "SQLAdmin"
    package = "sqladmin"
    docs = "https://aminalaee.github.io/sqladmin/"
    login_path = "/admin/login"
    login_note = "Argon2 checked in a worker thread (login written for the benchmark)"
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
        if function in LIST_FUNCTIONS:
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


class StarletteAdmin(Tool):
    key = "starlette_admin"
    title = "Starlette-Admin"
    package = "starlette-admin"
    docs = "https://jowilf.github.io/starlette-admin/"
    login_path = "/admin/login"
    # Double-submit CSRF: the login page carries the signed token that the cookie holds, and
    # an unsafe request sends it back in this header (the admin's own JavaScript does too).
    csrf_pattern = r'name="csrftoken" value="([^"]+)"'
    csrf_header = "X-CSRFToken"
    login_note = SQLAdmin.login_note
    _base = "/admin/product"

    def login(self, username: str, password: str, token: str) -> Call:  # noqa: ARG002
        return Call(
            "POST", self.login_path, data={"username": username, "password": password}, ok=(303,)
        )

    def _values(self, ctx: Context, product_id: int | None = None) -> dict[str, str]:
        # The relation fields post the related row's primary key under the relation's name.
        return {
            **product_values(ctx, product_id),
            "supplier": str(ctx.rng.randint(1, SUPPLIERS)),
            "warehouse": str(ctx.rng.randint(1, WAREHOUSES)),
        }

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        if function == "filter_fk":
            return Unsupported(
                "a relation field offers only the 'is null' and 'is not null' filters, and a "
                "column is filterable only while it is a list column; filtering by a supplier "
                "needs supplier_id shown in the list or a filter class written for the app",
                "https://jowilf.github.io/starlette-admin/user-guide/filters/",
            )
        if function in LIST_FUNCTIONS:
            return [Call("GET", f"{self._base}/list", params=self._list_params(function, ctx))]
        if function == "detail":
            params = {"pk": str(ctx.rng.randint(1, ctx.rows))}
            return [Call("GET", f"{self._base}/detail", params=params)]
        if function == "edit_save":
            product_id = ctx.rng.randint(1, ctx.rows)
            params = {"pk": str(product_id)}
            edit = f"{self._base}/edit"
            return [
                Call("GET", edit, params=params),
                Call("POST", edit, params=params, data=self._values(ctx, product_id), ok=(303,)),
            ]
        if function == "create":
            create = f"{self._base}/create"
            return [Call("GET", create), Call("POST", create, data=self._values(ctx), ok=(303,))]
        if function == "delete":
            # The row action answers 200 with {"redirect": ...}, or 400 with {"msg": ...}.
            params = {"pk": str(ctx.delete_id), "name": "delete"}
            return [Call("POST", "/admin/_api/product/row-action", params=params)]
        return _unknown(function)

    def _list_params(self, function: str, ctx: Context) -> dict[str, str]:
        if function == "list_deep":
            return {"page": str(deep_page(ctx.rows))}
        if function == "sort_indexed":
            return {"sort": "sku__desc"}
        if function == "sort_unindexed":
            return {"sort": "price__desc"}
        if function == "search":
            return {"q": search_term(ctx)}
        if function == "filter_date":
            start, end = date_window(ctx)
            return {"filter": f"created_on__between={start.isoformat()}..{end.isoformat()}"}
        return {}


class FastAdmin(Tool):
    """A React single-page app over a JSON API: every function is the API call the page makes.

    The page itself (``/admin/``) is a static file the browser caches, so the measured requests
    are the ones that carry data, the same as the HTML responses of the other tools.

    The date filter is mapped as the page sends it but fails on PostgreSQL with any driver:
    FastAdmin 0.10.0 compares the date column with the request's string, so SQLAlchemy binds a
    ``VARCHAR`` and PostgreSQL has no ``date >= varchar`` operator. The check reports it as
    failed. See ``apps/CONFIG.md``.
    """

    key = "fastadmin"
    title = "FastAdmin"
    package = "fastadmin"
    docs = "https://vsdudakov.github.io/fastadmin/"
    login_path = "/admin/"
    api = "JSON"
    login_note = SQLAdmin.login_note
    caveat = (
        "FastAdmin is measured through the JSON API its React page calls; every other "
        "contender answers with a rendered HTML page. Its create is one request (the add form "
        "needs no server round trip), so compare actions/s, not req/s, for create."
    )
    _api = "/admin/api"

    def login(self, username: str, password: str, token: str) -> Call:  # noqa: ARG002
        body = {"username": username, "password": password}
        return Call("POST", f"{self._api}/sign-in", json=body)

    def _values(self, ctx: Context, product_id: int | None = None) -> dict[str, Any]:
        # What the form sends: numbers as JSON numbers, relations as the related primary key.
        values = product_values(ctx, product_id)
        return {
            **values,
            "price": float(values["price"]),
            "stock": int(values["stock"]),
            "supplier": ctx.rng.randint(1, SUPPLIERS),
            "warehouse": ctx.rng.randint(1, WAREHOUSES),
        }

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        if function in LIST_FUNCTIONS:
            params = {"offset": "0", "limit": str(PAGE_SIZE), **self._list_params(function, ctx)}
            return [Call("GET", f"{self._api}/list/Product", params=params)]
        if function == "detail":
            return [Call("GET", f"{self._api}/retrieve/Product/{ctx.rng.randint(1, ctx.rows)}")]
        if function == "edit_save":
            product_id = ctx.rng.randint(1, ctx.rows)
            return [
                Call("GET", f"{self._api}/retrieve/Product/{product_id}"),
                Call(
                    "PATCH",
                    f"{self._api}/change/Product/{product_id}",
                    json=self._values(ctx, product_id),
                ),
            ]
        if function == "create":
            # The add form needs no server round trip before the save.
            return [Call("POST", f"{self._api}/add/Product", json=self._values(ctx))]
        if function == "delete":
            return [Call("DELETE", f"{self._api}/delete/Product/{ctx.delete_id}")]
        return _unknown(function)

    def _list_params(self, function: str, ctx: Context) -> dict[str, str]:
        if function == "list_deep":
            return {"offset": str((deep_page(ctx.rows) - 1) * PAGE_SIZE)}
        if function == "sort_indexed":
            return {"sort_by": "-sku"}
        if function == "sort_unindexed":
            return {"sort_by": "-price"}
        if function == "search":
            return {"search": search_term(ctx)}
        if function == "filter_fk":
            # The supplier filter is a multi-select: the page sends ``supplier__in``.
            return {"supplier__in": str(ctx.rng.randint(1, SUPPLIERS))}
        if function == "filter_date":
            start, end = date_window(ctx)
            return {"created_on__gte": start.isoformat(), "created_on__lte": end.isoformat()}
        return {}


class FlaskAdmin(Tool):
    """Flask-Admin's SQLAlchemy ``ModelView``: a WSGI app, served as ``apps/CONFIG.md`` says.

    Its forms are ``SecureForm``: the token is the login page's (a session-bound HMAC valid for
    30 minutes) and goes into every form body as ``csrf_token``.
    """

    key = "flask_admin"
    title = "Flask-Admin"
    package = "flask-admin"
    docs = "https://flask-admin.readthedocs.io/en/latest/"
    login_path = "/admin/login/"
    csrf_pattern = r'name="csrf_token" type="hidden" value="([^"]+)"'
    csrf_field = "csrf_token"
    wsgi = True
    login_note = "WSGI: Argon2 checked on 15 threads at once (argon2-cffi releases the GIL)"
    caveat = (
        "Flask-Admin runs with `simple_list_pager`, its documented fast option: its lists run "
        "no `count(*)` and show no total, which no other contender skips."
    )
    _base = "/admin/product"
    #: Positions in ``column_list`` (id, sku, name, price, created_on, supplier).
    _sku_column, _price_column = 1, 3

    def login(self, username: str, password: str, token: str) -> Call:
        data = {"username": username, "password": password, "csrf_token": token}
        return Call("POST", self.login_path, data=data, ok=(302,))

    def total(self, function: str, rows: int) -> str | None:
        return "none" if function in LIST_FUNCTIONS else super().total(function, rows)

    def _values(self, ctx: Context, product_id: int | None = None) -> dict[str, str]:
        # The form shows the relationships, posted as the related row's primary key.
        return {
            **product_values(ctx, product_id),
            "supplier": str(ctx.rng.randint(1, SUPPLIERS)),
            "warehouse": str(ctx.rng.randint(1, WAREHOUSES)),
        }

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        if function in LIST_FUNCTIONS:
            return [Call("GET", f"{self._base}/", params=self._list_params(function, ctx))]
        if function == "detail":
            params = {"id": str(ctx.rng.randint(1, ctx.rows))}
            return [Call("GET", f"{self._base}/details/", params=params)]
        if function == "edit_save":
            product_id = ctx.rng.randint(1, ctx.rows)
            params = {"id": str(product_id)}
            edit = f"{self._base}/edit/"
            return [
                Call("GET", edit, params=params),
                Call("POST", edit, params=params, data=self._values(ctx, product_id), ok=(302,)),
            ]
        if function == "create":
            create = f"{self._base}/new/"
            return [Call("GET", create), Call("POST", create, data=self._values(ctx), ok=(302,))]
        if function == "delete":
            # The list's delete button posts this form; it redirects whether or not it deleted,
            # so the correctness check reads the database.
            data = {"id": str(ctx.delete_id)}
            return [Call("POST", f"{self._base}/delete/", data=data, ok=(302,))]
        return _unknown(function)

    def _list_params(self, function: str, ctx: Context) -> dict[str, str]:
        if function == "list_deep":
            return {"page": str(deep_page(ctx.rows) - 1)}  # Flask-Admin's pages start at 0
        if function == "sort_indexed":
            return {"sort": str(self._sku_column), "desc": "1"}
        if function == "sort_unindexed":
            return {"sort": str(self._price_column), "desc": "1"}
        if function == "search":
            return {"search": search_term(ctx)}
        if function == "filter_fk":
            return {"flt0_supplier_id_equals": str(ctx.rng.randint(1, SUPPLIERS))}
        if function == "filter_date":
            start, end = date_window(ctx)  # the "between" filter is inclusive
            return {"flt0_created_on_between": f"{start.isoformat()} to {end.isoformat()}"}
        return {}


class DjangoAdmin(Tool):
    """Django admin over unmanaged models of the same tables: a WSGI app (``apps/CONFIG.md``).

    Django rotates the CSRF token at sign-in, so the token is read from the ``csrftoken``
    cookie before every request and sent in ``X-CSRFToken``, as Django's docs show for
    scripts. A superuser's item page is the change form, so "detail" opens it.
    """

    key = "django_admin"
    title = "Django admin"
    package = "django"
    docs = "https://docs.djangoproject.com/en/6.1/ref/contrib/admin/"
    login_path = "/admin/login/"
    csrf_cookie = "csrftoken"
    csrf_header = "X-CSRFToken"
    wsgi = True
    login_note = FlaskAdmin.login_note
    caveat = "Django admin: Detail is the change form, the page a superuser gets for a row."
    _base = "/admin/bench/product"

    def notes(self, function: str, rows: int) -> list[str]:
        notes = super().notes(function, rows)
        if function == "detail":
            notes.append("the change form (no read-only page)")
        return notes

    #: Positions in the changelist columns: the action checkbox, then ``list_display``
    #: (id, sku, name, price, created_on, supplier).
    _sku_column, _price_column = 2, 4

    def login(self, username: str, password: str, token: str) -> Call:  # noqa: ARG002
        data = {"username": username, "password": password, "next": "/admin/"}
        return Call("POST", self.login_path, data=data, ok=(302,))

    def _values(self, ctx: Context, product_id: int | None = None) -> dict[str, str]:
        return {
            **product_values(ctx, product_id),
            "supplier": str(ctx.rng.randint(1, SUPPLIERS)),
            "warehouse": str(ctx.rng.randint(1, WAREHOUSES)),
        }

    def plan(self, function: str, ctx: Context) -> list[Call] | Unsupported:
        if function in LIST_FUNCTIONS:
            return [Call("GET", f"{self._base}/", params=self._list_params(function, ctx))]
        if function == "detail":
            return [Call("GET", f"{self._base}/{ctx.rng.randint(1, ctx.rows)}/change/")]
        if function == "edit_save":
            product_id = ctx.rng.randint(1, ctx.rows)
            change = f"{self._base}/{product_id}/change/"
            return [
                Call("GET", change),
                Call("POST", change, data=self._values(ctx, product_id), ok=(302,)),
            ]
        if function == "create":
            add = f"{self._base}/add/"
            return [Call("GET", add), Call("POST", add, data=self._values(ctx), ok=(302,))]
        if function == "delete":
            # The confirmation page's "Yes, I'm sure" button.
            delete = f"{self._base}/{ctx.delete_id}/delete/"
            return [Call("POST", delete, data={"post": "yes"}, ok=(302,))]
        return _unknown(function)

    def _list_params(self, function: str, ctx: Context) -> dict[str, str]:
        if function == "list_deep":
            return {"p": str(deep_page(ctx.rows))}
        if function == "sort_indexed":
            return {"o": f"-{self._sku_column}"}
        if function == "sort_unindexed":
            return {"o": f"-{self._price_column}"}
        if function == "search":
            return {"q": search_term(ctx)}
        if function == "filter_fk":
            return {"supplier__id__exact": str(ctx.rng.randint(1, SUPPLIERS))}
        if function == "filter_date":
            # The date filter's own parameters: from the first day, before the day after.
            start, end = date_window(ctx)
            return {
                "created_on__gte": start.isoformat(),
                "created_on__lt": (end + timedelta(days=1)).isoformat(),
            }
        return {}


def target_id(call: Call) -> int:
    """The product a detail, edit or delete request addresses.

    ``?pk=`` or ``?id=`` when the request has one, else the last number in the path
    (``/product/42`` or ``/product/42/change/``).
    """
    for key in ("pk", "id"):
        if key in call.params:
            return int(call.params[key])
    if call.data is not None and "id" in call.data:
        return int(call.data["id"])
    return int([part for part in call.path.split("/") if part.isdigit()][-1])


def payload(call: Call) -> dict[str, Any]:
    """The body a write request sends, form or JSON."""
    body = call.data if call.data is not None else call.json
    if body is None:
        msg = f"{call.method} {call.path} sends no body"
        raise ValueError(msg)
    return body


#: List functions without a search or filter, and with one.
UNFILTERED_FUNCTIONS = frozenset({"list_first", "list_deep", "sort_indexed", "sort_unindexed"})
FILTERED_FUNCTIONS = frozenset({"search", "filter_fk", "filter_date"})
LIST_FUNCTIONS = UNFILTERED_FUNCTIONS | FILTERED_FUNCTIONS


def count_cache_keys(function: str, rows: int) -> int:
    """How many different totals the load of a filtered function asks for."""
    if function == "filter_fk":
        return SUPPLIERS
    if function == "filter_date":
        return DAYS - DATE_WINDOW_DAYS
    if function == "search":
        return min(rows, SEARCH_TERMS)
    msg = f"{function!r} has no filtered total"
    raise ValueError(msg)


def cache_hit_rate(keys: int, rate: float, ttl: float) -> float:
    """Expected share of requests a total cache answers in a steady state.

    Each of ``keys`` equally likely keys is asked ``rate / keys`` times a second. A miss
    caches the key for ``ttl`` seconds, during which ``x = rate * ttl / keys`` requests hit
    on average, so ``x`` of every ``1 + x`` requests come from the cache.
    """
    x = rate * ttl / keys
    return x / (1 + x)


def _unknown(function: str) -> NoReturn:
    msg = f"unknown function {function!r}; expected one of {', '.join(FUNCTIONS)}"
    raise ValueError(msg)


TOOLS: dict[str, Tool] = {
    tool.key: tool
    for tool in (
        HyperAdmin(),
        HyperAdminCached(),
        SQLAdmin(),
        StarletteAdmin(),
        FastAdmin(),
        FlaskAdmin(),
        DjangoAdmin(),
    )
}


def tool(key: str) -> Tool:
    """The contender named ``key``."""
    try:
        return TOOLS[key]
    except KeyError:
        msg = f"unknown tool {key!r}; expected one of {', '.join(TOOLS)}"
        raise ValueError(msg) from None
