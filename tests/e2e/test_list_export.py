"""E2E: the list page's Export menu (st-io-01).

Against :mod:`tests.e2e.apps.list_rows`: alice holds every Order permission, so
``export_order`` too; bob holds ``view_order`` only. The export answers 403
without ``export_order``, so bob must not be offered the menu.
"""

from __future__ import annotations

import csv
import io
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import Page, expect

if TYPE_CHECKING:
    from collections.abc import Callable

ORDERS = "/admin/order"


@pytest.fixture
def list_rows_base_url(start_server: Callable[..., str]) -> str:
    """Start :mod:`tests.e2e.apps.list_rows` and return its base URL."""
    return start_server("tests.e2e.apps.list_rows")


def _login(page: Page, base_url: str, username: str) -> None:
    page.goto(f"{base_url}/admin/login")
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill("secret123")
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(f"{base_url}/admin/")


def test_export_downloads_the_searched_list_as_csv(page: Page, list_rows_base_url: str) -> None:
    """
    Scenario: export follows the current search
      Given alice holds export_order and the order list is searched for "Globex"
      When  alice chooses Export, then CSV
      Then  a CSV file downloads holding the header and the one matching order
    """
    # Given alice holds export_order and the order list is searched for "Globex"
    _login(page, list_rows_base_url, "alice")
    page.goto(f"{list_rows_base_url}{ORDERS}?search=Globex")
    expect(page.get_by_test_id("list-row")).to_have_count(1)

    # When alice chooses Export, then CSV
    page.get_by_test_id("export-menu").get_by_text("Export", exact=True).click()
    with page.expect_download() as download_info:
        page.get_by_test_id("export-csv").click()
    download = download_info.value

    # Then a CSV file downloads holding the header and the one matching order
    assert download.suggested_filename.startswith("order-")
    assert download.suggested_filename.endswith(".csv")
    path = download.path()
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(io.StringIO(handle.read())))
    assert rows[0] == ["number", "customer", "status"]
    assert rows[1:] == [["ORD-1043", "Globex", "new"]]


def test_a_user_without_the_export_permission_sees_no_export_menu(
    page: Page, list_rows_base_url: str
) -> None:
    """
    Scenario: a user without the export permission sees no Export menu
      Given bob holds view_order but not export_order
      When  bob opens the order list
      Then  the list shows its rows
      And   no Export menu is offered
    """
    # Given bob holds view_order but not export_order
    _login(page, list_rows_base_url, "bob")

    # When bob opens the order list
    page.goto(list_rows_base_url + ORDERS)

    # Then the list shows its rows
    expect(page.get_by_test_id("list-row").first).to_be_visible()
    # And no Export menu is offered
    expect(page.get_by_test_id("export-menu")).to_have_count(0)
