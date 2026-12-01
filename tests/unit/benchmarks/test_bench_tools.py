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
      Given a contender of the SQLAlchemy lane
      When  it is asked for the requests of a function of the method
      Then  it returns at least one request, or Unsupported with a reason and a docs link
    """
    plan = tools.tool(key).plan(function, _ctx(delete_id=7))

    if isinstance(plan, tools.Unsupported):
        assert plan.reason
        assert plan.doc.startswith("https://")
    else:
        assert plan
        assert all(call.method in {"GET", "POST", "PUT", "DELETE"} for call in plan)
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
