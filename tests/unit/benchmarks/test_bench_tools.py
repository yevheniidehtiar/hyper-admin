"""The per-contender request map of the admin comparison (``tools.py``)."""

from __future__ import annotations

import random
from datetime import timedelta

import models
import pytest
import tools


def _ctx(rows: int = 1_000_000, seed: int = 3, delete_id: int = 0) -> tools.Context:
    return tools.Context(rows=rows, rng=random.Random(seed), delete_id=delete_id)  # noqa: S311


def test_the_deep_page_starts_at_the_method_offset() -> None:
    """
    Scenario: the deep page is offset 500,000, or half of a smaller table
      Given a 1,000,000-row and a 20,000-row table at page size 25
      When  the deep page number is computed
      Then  it is the page holding row 500,001, or row 10,001 of the small table
    """
    assert tools.deep_page(1_000_000) == 20_001
    assert tools.deep_page(20_000) == 401


def test_the_search_term_is_a_substring_of_a_seeded_name() -> None:
    """
    Scenario: the search always has something to find
      Given a 20,000-row table
      When  a search term is drawn
      Then  it is five digits that occur in the name of a seeded product
    """
    ctx = _ctx(rows=20_000)
    names = [models.name_for(pk) for pk in range(1, 20_001)]
    for _ in range(20):
        term = tools.search_term(ctx)
        assert len(term) == 5
        assert any(term in name for name in names)


def test_the_date_window_is_seven_days_inside_the_seeded_range() -> None:
    """
    Scenario: the date filter asks for a week the seed covers
      Given the seeded date range
      When  a window is drawn
      Then  it spans seven days, inclusive, inside the range
    """
    ctx = _ctx()
    last_day = models.FIRST_DAY + timedelta(days=models.DAYS - 1)
    for _ in range(50):
        start, end = tools.date_window(ctx)
        assert end - start == timedelta(days=tools.DATE_WINDOW_DAYS - 1)
        assert start >= models.FIRST_DAY
        assert end <= last_day


def test_product_values_resave_the_seeded_identity() -> None:
    """
    Scenario: editing a product keeps its unique SKU
      Given seeded product 42
      When  its form values are built for edit and save
      Then  the SKU and name are the seeded ones, so the unique index never rejects the save
    """
    values = tools.product_values(_ctx(), 42)
    assert values["sku"] == models.sku_for(42)
    assert values["name"] == models.name_for(42)

    new = tools.product_values(_ctx())
    assert new["sku"].startswith("NEW-")
    assert set(new) == {"sku", "name", "price", "stock", "created_on"}


@pytest.mark.parametrize("key", list(tools.TOOLS))
@pytest.mark.parametrize("function", [f for f in tools.FUNCTIONS if f != "sign_in"])
def test_every_contender_maps_every_function(key: str, function: str) -> None:
    """
    Scenario: every function is either requests or "not supported", never blank
      Given a contender of the SQLAlchemy lane or a baseline
      When  it is asked for the requests of a function of the method
      Then  it returns at least one request, or Unsupported with a reason and a docs link
    """
    plan = tools.tool(key).plan(function, _ctx(delete_id=7))

    if isinstance(plan, tools.Unsupported):
        assert plan.reason
        assert plan.doc.startswith("https://")
    else:
        assert plan
        assert all(call.method in {"GET", "POST", "PUT", "PATCH", "DELETE"} for call in plan)
        assert all(call.path.startswith("/admin/") for call in plan)


@pytest.mark.parametrize(
    ("key", "function", "expected"),
    [
        ("hyperadmin", "list_first", {}),
        ("hyperadmin", "list_deep", {"page": "20001"}),
        ("hyperadmin", "sort_indexed", {"sort_by": "sku", "sort_direction": "desc"}),
        ("hyperadmin", "sort_unindexed", {"sort_by": "price", "sort_direction": "desc"}),
        ("sqladmin", "list_first", {}),
        ("sqladmin", "list_deep", {"page": "20001"}),
        ("sqladmin", "sort_indexed", {"sortBy": "sku", "sort": "desc"}),
        ("sqladmin", "sort_unindexed", {"sortBy": "price", "sort": "desc"}),
        ("starlette_admin", "list_first", {}),
        ("starlette_admin", "list_deep", {"page": "20001"}),
        ("starlette_admin", "sort_indexed", {"sort": "sku__desc"}),
        ("starlette_admin", "sort_unindexed", {"sort": "price__desc"}),
        ("fastadmin", "list_first", {"offset": "0", "limit": "25"}),
        ("fastadmin", "list_deep", {"offset": "500000", "limit": "25"}),
        ("fastadmin", "sort_indexed", {"offset": "0", "limit": "25", "sort_by": "-sku"}),
        ("fastadmin", "sort_unindexed", {"offset": "0", "limit": "25", "sort_by": "-price"}),
    ],
)
def test_list_functions_send_the_tool_query(
    key: str, function: str, expected: dict[str, str]
) -> None:
    """
    Scenario: the same list request is spelled in each tool's own query parameters
      Given HyperAdmin and SQLAdmin
      When  a list, deep-page or sort function is planned
      Then  one GET carries that tool's parameters for it
    """
    (call,) = tools.tool(key).plan(function, _ctx())  # type: ignore[misc]

    assert call.method == "GET"
    assert call.params == expected


def test_filters_and_search_draw_from_the_seeded_data() -> None:
    """
    Scenario: filters and search ask for values the seed holds
      Given the same random draws for both contenders
      When  search, foreign-key and date filters are planned
      Then  both ask for the same term, supplier and inclusive week
    """
    ha = tools.tool("hyperadmin")
    sa = tools.tool("sqladmin")

    (ha_search,) = ha.plan("search", _ctx())  # type: ignore[misc]
    (sa_search,) = sa.plan("search", _ctx())  # type: ignore[misc]
    assert ha_search.params == sa_search.params

    (ha_fk,) = ha.plan("filter_fk", _ctx())  # type: ignore[misc]
    (sa_fk,) = sa.plan("filter_fk", _ctx())  # type: ignore[misc]
    assert ha_fk.params["filter_supplier_id"] == sa_fk.params["supplier_id"]

    (ha_date,) = ha.plan("filter_date", _ctx())  # type: ignore[misc]
    (sa_date,) = sa.plan("filter_date", _ctx())  # type: ignore[misc]
    start, end = tools.date_window(_ctx())
    assert ha_date.params == {
        "created_on__gte": start.isoformat(),
        "created_on__lte": end.isoformat(),
    }
    # SQLAdmin's operators are strict: the inclusive week widens by one day each side.
    assert sa_date.params["created_on_from"] == (start - timedelta(days=1)).isoformat()
    assert sa_date.params["created_on_to"] == (end + timedelta(days=1)).isoformat()
    assert sa_date.params["created_on_from_op"] == "greater_than"
    assert sa_date.params["created_on_to_op"] == "less_than"


def test_writes_open_the_form_then_save_it() -> None:
    """
    Scenario: edit, create and delete cost what one person's action costs
      Given HyperAdmin and SQLAdmin
      When  edit and save, create and delete are planned
      Then  edit and create first open the form and then submit it, and delete removes the
            product from the delete pool
    """
    ha = tools.tool("hyperadmin")
    edit_form, save = ha.plan("edit_save", _ctx())  # type: ignore[misc]
    assert edit_form.path.endswith("/edit")
    assert save.method == "PUT"
    assert save.data is not None
    assert {"supplier_id", "warehouse_id"} <= set(save.data)
    create_form, created = ha.plan("create", _ctx())  # type: ignore[misc]
    assert create_form.path == "/admin/product/create"
    assert (created.method, created.path) == ("POST", "/admin/product")
    (deleted,) = ha.plan("delete", _ctx(delete_id=9))  # type: ignore[misc]
    assert (deleted.method, deleted.path) == ("DELETE", "/admin/product/9")

    sa = tools.tool("sqladmin")
    edit_form, save = sa.plan("edit_save", _ctx())  # type: ignore[misc]
    assert edit_form.path == save.path
    assert save.method == "POST"
    assert save.data is not None
    assert {"supplier", "warehouse"} <= set(save.data)
    (deleted,) = sa.plan("delete", _ctx(delete_id=9))  # type: ignore[misc]
    assert deleted.params == {"pks": "9"}
    assert deleted.reject == "error="
    (detail,) = sa.plan("detail", _ctx())  # type: ignore[misc]
    assert detail.path.startswith("/admin/product/details/")


def test_starlette_admin_spells_search_filters_and_writes_its_own_way() -> None:
    """
    Scenario: Starlette-Admin gets the same search, date window and writes in its own URLs
      Given Starlette-Admin and HyperAdmin with the same random draws
      When  search, the date filter, detail, edit, create and delete are planned
      Then  the search term and the inclusive week match HyperAdmin's, the item pages address
            the product with ?pk=, the saves post the relation keys, and delete is the row
            action
    """
    sta = tools.tool("starlette_admin")
    ha = tools.tool("hyperadmin")

    (search,) = sta.plan("search", _ctx())  # type: ignore[misc]
    (ha_search,) = ha.plan("search", _ctx())  # type: ignore[misc]
    assert search.params == {"q": ha_search.params["search"]}
    (date,) = sta.plan("filter_date", _ctx())  # type: ignore[misc]
    start, end = tools.date_window(_ctx())
    assert date.params == {"filter": f"created_on__between={start}..{end}"}

    (detail,) = sta.plan("detail", _ctx())  # type: ignore[misc]
    assert detail.path == "/admin/product/detail"
    edit_form, save = sta.plan("edit_save", _ctx())  # type: ignore[misc]
    assert edit_form.params == save.params
    assert tools.target_id(save) == int(save.params["pk"])
    assert save.ok == (303,)
    assert {"supplier", "warehouse"} <= set(tools.payload(save))
    create_form, created = sta.plan("create", _ctx())  # type: ignore[misc]
    assert (create_form.method, created.method) == ("GET", "POST")
    (deleted,) = sta.plan("delete", _ctx(delete_id=9))  # type: ignore[misc]
    assert deleted.params == {"pk": "9", "name": "delete"}


def test_starlette_admin_cannot_filter_by_a_relation_value() -> None:
    """
    Scenario: the foreign-key filter is reported as not supported, with the doc
      Given Starlette-Admin, whose relation fields offer only null checks
      When  the foreign-key filter is planned
      Then  it is Unsupported with a link to the filters guide
    """
    plan = tools.tool("starlette_admin").plan("filter_fk", _ctx())

    assert isinstance(plan, tools.Unsupported)
    assert "is null" in plan.reason
    assert plan.doc.endswith("/user-guide/filters/")


def test_fastadmin_calls_its_json_api() -> None:
    """
    Scenario: FastAdmin's functions are the JSON API calls its page makes
      Given FastAdmin and HyperAdmin with the same random draws
      When  every function is planned
      Then  the list filters match HyperAdmin's draws, writes send JSON with numbers, and the
            item calls address the product in the path
    """
    fa = tools.tool("fastadmin")
    ha = tools.tool("hyperadmin")

    (search,) = fa.plan("search", _ctx())  # type: ignore[misc]
    (ha_search,) = ha.plan("search", _ctx())  # type: ignore[misc]
    assert search.params["search"] == ha_search.params["search"]
    (fk,) = fa.plan("filter_fk", _ctx())  # type: ignore[misc]
    (ha_fk,) = ha.plan("filter_fk", _ctx())  # type: ignore[misc]
    assert fk.params["supplier__in"] == ha_fk.params["filter_supplier_id"]
    (date,) = fa.plan("filter_date", _ctx())  # type: ignore[misc]
    (ha_date,) = ha.plan("filter_date", _ctx())  # type: ignore[misc]
    assert date.params["created_on__gte"] == ha_date.params["created_on__gte"]
    assert date.params["created_on__lte"] == ha_date.params["created_on__lte"]

    (detail,) = fa.plan("detail", _ctx())  # type: ignore[misc]
    assert detail.path.startswith("/admin/api/retrieve/Product/")
    opened, save = fa.plan("edit_save", _ctx())  # type: ignore[misc]
    assert tools.target_id(opened) == tools.target_id(save)
    assert save.method == "PATCH"
    assert save.data is None
    body = tools.payload(save)
    assert isinstance(body["price"], float)
    assert isinstance(body["supplier"], int)
    (created,) = fa.plan("create", _ctx())  # type: ignore[misc]
    assert (created.method, created.path) == ("POST", "/admin/api/add/Product")
    (deleted,) = fa.plan("delete", _ctx(delete_id=9))  # type: ignore[misc]
    assert (deleted.method, deleted.path) == ("DELETE", "/admin/api/delete/Product/9")


def test_payload_refuses_a_call_without_a_body() -> None:
    """
    Scenario: a write check never reads a body that is not there
      Given a GET request
      When  its payload is asked for
      Then  a ValueError names the request
    """
    with pytest.raises(ValueError, match="sends no body"):
        tools.payload(tools.Call("GET", "/admin/product"))


def test_sign_in_posts_the_credentials_and_the_csrf_token() -> None:
    """
    Scenario: login is on for every tool
      Given HyperAdmin, which protects its login form with a CSRF token, and SQLAdmin
      When  the sign-in request is built
      Then  HyperAdmin's carries the token and SQLAdmin's only the credentials
    """
    ha = tools.tool("hyperadmin").login("bench", "pw", "tok")
    assert ha.data == {"username": "bench", "password": "pw", "csrf_token": "tok"}
    assert 303 in ha.ok

    sa = tools.tool("sqladmin").login("bench", "pw", "ignored")
    assert sa.data == {"username": "bench", "password": "pw"}

    # Starlette-Admin's token travels in the X-CSRFToken header, not in the form.
    sta_tool = tools.tool("starlette_admin")
    assert sta_tool.csrf_header == "X-CSRFToken"
    assert sta_tool.login("bench", "pw", "tok").data == {"username": "bench", "password": "pw"}

    # FastAdmin signs in through its JSON API and protects nothing with a CSRF token.
    fa_tool = tools.tool("fastadmin")
    fa = fa_tool.login("bench", "pw", "")
    assert (fa.path, fa.json, fa.data) == (
        "/admin/api/sign-in",
        {"username": "bench", "password": "pw"},
        None,
    )
    assert fa_tool.csrf_pattern is None


def test_an_unknown_function_or_tool_is_refused() -> None:
    """
    Scenario: a typo never measures nothing
      Given the request map
      When  an unknown function or contender is asked for
      Then  a ValueError names the valid ones
    """
    for key in tools.TOOLS:
        with pytest.raises(ValueError, match="unknown function 'browse'"):
            tools.tool(key).plan("browse", _ctx())
    with pytest.raises(ValueError, match="unknown tool 'nope'"):
        tools.tool("nope")


def test_flask_admin_spells_the_list_functions_its_own_way() -> None:
    """
    Scenario: Flask-Admin gets the same page, sorts, search and filters in its own parameters
      Given Flask-Admin and HyperAdmin with the same random draws
      When  the list functions are planned
      Then  the deep page is the same rows on Flask-Admin's 0-based page, the sorts name the
            list column by position, and search and filters ask for HyperAdmin's values
    """
    fl = tools.tool("flask_admin")
    ha = tools.tool("hyperadmin")

    (deep,) = fl.plan("list_deep", _ctx())  # type: ignore[misc]
    assert deep.path == "/admin/product/"
    assert deep.params == {"page": str(tools.deep_page(1_000_000) - 1)}
    (by_sku,) = fl.plan("sort_indexed", _ctx())  # type: ignore[misc]
    assert by_sku.params == {"sort": "1", "desc": "1"}
    (by_price,) = fl.plan("sort_unindexed", _ctx())  # type: ignore[misc]
    assert by_price.params == {"sort": "3", "desc": "1"}
    (search,) = fl.plan("search", _ctx())  # type: ignore[misc]
    (ha_search,) = ha.plan("search", _ctx())  # type: ignore[misc]
    assert search.params == ha_search.params
    (fk,) = fl.plan("filter_fk", _ctx())  # type: ignore[misc]
    (ha_fk,) = ha.plan("filter_fk", _ctx())  # type: ignore[misc]
    assert fk.params == {"flt0_supplier_id_equals": ha_fk.params["filter_supplier_id"]}
    (date,) = fl.plan("filter_date", _ctx())  # type: ignore[misc]
    start, end = tools.date_window(_ctx())
    assert date.params == {"flt0_created_on_between": f"{start} to {end}"}


def test_flask_admin_writes_address_the_product_with_id() -> None:
    """
    Scenario: Flask-Admin's item pages take ?id= and its writes post the CSRF-protected form
      Given Flask-Admin, whose forms are SecureForm
      When  detail, edit, create and delete are planned and the token is added
      Then  every item request addresses the product with ?id=, the saves redirect, and every
            form body carries the csrf_token field
    """
    fl = tools.tool("flask_admin")
    assert fl.csrf_field == "csrf_token"

    (detail,) = fl.plan("detail", _ctx())  # type: ignore[misc]
    assert detail.path == "/admin/product/details/"
    assert tools.target_id(detail) == int(detail.params["id"])
    edit_form, save = fl.plan("edit_save", _ctx())  # type: ignore[misc]
    assert edit_form.params == save.params
    assert save.ok == (302,)
    assert {"supplier", "warehouse"} <= set(tools.payload(save))
    assert fl.with_csrf(save, "tok").data == {**tools.payload(save), "csrf_token": "tok"}
    assert fl.with_csrf(edit_form, "tok") is edit_form
    create_form, created = fl.plan("create", _ctx())  # type: ignore[misc]
    assert (create_form.path, created.method) == ("/admin/product/new/", "POST")
    (deleted,) = fl.plan("delete", _ctx(delete_id=9))  # type: ignore[misc]
    assert (deleted.method, deleted.path, deleted.data) == (
        "POST",
        "/admin/product/delete/",
        {"id": "9"},
    )
    assert tools.target_id(deleted) == 9

    login = fl.login("bench", "pw", "tok")
    assert login.data == {"username": "bench", "password": "pw", "csrf_token": "tok"}
    page = '<input id="csrf_token" name="csrf_token" type="hidden" value="ab##cd">'
    assert fl.csrf_token(page, {}) == "ab##cd"
    assert fl.csrf_token("<form></form>", {}) == ""


def test_django_admin_spells_the_list_functions_its_own_way() -> None:
    """
    Scenario: Django admin gets the same page, sorts, search and filters in its own parameters
      Given Django admin and HyperAdmin with the same random draws
      When  the list functions are planned
      Then  the deep page is ?p=, the sorts name the list_display column after the action
            checkbox, search is ?q=, and the inclusive week becomes gte the first day and lt the
            day after the last
    """
    dj = tools.tool("django_admin")
    ha = tools.tool("hyperadmin")

    (first,) = dj.plan("list_first", _ctx())  # type: ignore[misc]
    assert (first.path, first.params) == ("/admin/bench/product/", {})
    (deep,) = dj.plan("list_deep", _ctx())  # type: ignore[misc]
    assert deep.params == {"p": "20001"}
    (by_sku,) = dj.plan("sort_indexed", _ctx())  # type: ignore[misc]
    assert by_sku.params == {"o": "-2"}
    (by_price,) = dj.plan("sort_unindexed", _ctx())  # type: ignore[misc]
    assert by_price.params == {"o": "-4"}
    (search,) = dj.plan("search", _ctx())  # type: ignore[misc]
    (ha_search,) = ha.plan("search", _ctx())  # type: ignore[misc]
    assert search.params == {"q": ha_search.params["search"]}
    (fk,) = dj.plan("filter_fk", _ctx())  # type: ignore[misc]
    (ha_fk,) = ha.plan("filter_fk", _ctx())  # type: ignore[misc]
    assert fk.params == {"supplier__id__exact": ha_fk.params["filter_supplier_id"]}
    (date,) = dj.plan("filter_date", _ctx())  # type: ignore[misc]
    start, end = tools.date_window(_ctx())
    assert date.params == {
        "created_on__gte": start.isoformat(),
        "created_on__lt": (end + timedelta(days=1)).isoformat(),
    }


def test_django_admin_reads_the_csrf_token_from_its_cookie() -> None:
    """
    Scenario: Django's rotated CSRF token is read from the cookie, as its docs advise for scripts
      Given Django admin, which rotates the CSRF token when a user signs in
      When  the token is asked for with and without a csrftoken cookie
      Then  it is the cookie's current value, sent in the X-CSRFToken header, never a form field
    """
    dj = tools.tool("django_admin")

    assert dj.csrf_token("<html></html>", {"csrftoken": "secret"}) == "secret"
    assert dj.csrf_token("<html></html>", {}) == ""
    assert dj.csrf_header == "X-CSRFToken"
    login = dj.login("bench", "pw", "secret")
    assert login.data == {"username": "bench", "password": "pw", "next": "/admin/"}
    assert login.ok == (302,)
    assert dj.with_csrf(login, "secret") is login


def test_django_admin_item_pages_are_the_change_form() -> None:
    """
    Scenario: Django admin's detail is its change page and delete posts the confirmation
      Given Django admin, which has no separate read-only page for a superuser
      When  detail, edit, create and delete are planned
      Then  detail and edit open /<id>/change/, the saves redirect, and delete posts post=yes to
            /<id>/delete/
    """
    dj = tools.tool("django_admin")

    (detail,) = dj.plan("detail", _ctx())  # type: ignore[misc]
    assert detail.path.endswith("/change/")
    edit_form, save = dj.plan("edit_save", _ctx())  # type: ignore[misc]
    assert edit_form.path == save.path
    assert tools.target_id(save) == tools.target_id(edit_form)
    assert save.ok == (302,)
    assert {"supplier", "warehouse"} <= set(tools.payload(save))
    create_form, created = dj.plan("create", _ctx())  # type: ignore[misc]
    assert create_form.path == created.path == "/admin/bench/product/add/"
    (deleted,) = dj.plan("delete", _ctx(delete_id=9))  # type: ignore[misc]
    assert (deleted.method, deleted.path, deleted.data) == (
        "POST",
        "/admin/bench/product/9/delete/",
        {"post": "yes"},
    )
    assert tools.target_id(deleted) == 9


def test_a_tool_without_csrf_has_no_token() -> None:
    """
    Scenario: a tool without CSRF protection sends no token
      Given SQLAdmin, which has no CSRF token
      When  the token is asked for
      Then  it is empty and no request is changed
    """
    sa = tools.tool("sqladmin")
    call = tools.Call("POST", "/admin/product/create", data={"sku": "x"})

    assert sa.csrf_token('name="csrf_token" value="x"', {"csrftoken": "y"}) == ""
    assert sa.with_csrf(call, "") is call
