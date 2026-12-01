"""E2E: replay the scenes ``docs/demo.md`` promises against the real ERP example (st-demo-05).

The purpose-built apps under ``tests/e2e/apps`` test each feature on its own; these tests run
``examples.erp.main`` the way the hosted demo does (``HYPERADMIN_DEMO=1``) and sign in with the
public accounts ``demo``, ``demo2`` and ``demo_ro``, so the demo and its page cannot drift apart.

One server is shared by the module because the ERP seed is slow. Tests that write touch
different records (invoice #1, the Sales group), so their order does not matter.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.conftest import _spawn_uvicorn, _terminate

MATRIX = "/admin/permissions-matrix/"
INVOICE_LIST = "/admin/invoice"
CONFLICT_INVOICE_EDIT = "/admin/invoice/1/edit"
CONFLICT_GROUP = "Sales"


@pytest.fixture(scope="module")
def demo_base_url(_e2e_token: str) -> Iterator[str]:
    """Start ``examples.erp.main`` in demo mode once for the module and yield its base URL."""
    proc, base = _spawn_uvicorn(
        "examples.erp.main", ready_path="/", extra_env={"HYPERADMIN_DEMO": "1"}
    )
    try:
        yield base
    finally:
        _terminate(proc)


def _login(page: Page, base_url: str, username: str) -> None:
    """Sign in with one of the public demo accounts (password = username)."""
    page.goto(f"{base_url}/admin/login")
    page.get_by_label("Username").fill(username)
    page.get_by_label("Password").fill(username)
    page.get_by_role("button", name="Sign in").click()
    expect(page).to_have_url(f"{base_url}/admin/")


@pytest.fixture
def demo2(browser: Browser, demo_base_url: str) -> Iterator[Page]:
    """A second browser context signed in as ``demo2``, closed after the test."""
    context = browser.new_context()
    page = context.new_page()
    _login(page, demo_base_url, "demo2")
    yield page
    context.close()


def _open_group(page: Page, base_url: str, group: str) -> None:
    page.goto(base_url + MATRIX)
    expect(page.get_by_role("heading", name="Permission matrix")).to_be_visible()
    page.get_by_role("combobox", name="Group").select_option(label=group)
    expect(page.get_by_test_id("pmatrix-group-note")).to_have_text(
        f"Changes apply to everyone in {group}."
    )


def test_the_demo_matrix_lists_the_seeded_groups(page: Page, demo_base_url: str) -> None:
    """
    Scenario: the demo matrix lists groups
      Given the ERP example runs in demo mode
      When  demo opens the permissions matrix
      Then  the group picker lists the seeded groups
      And   the selected group shows at least one granted cell
    """
    # Given the ERP example runs in demo mode (module fixture)
    _login(page, demo_base_url, "demo")

    # When demo opens the permissions matrix
    page.goto(demo_base_url + MATRIX)
    expect(page.get_by_role("heading", name="Permission matrix")).to_be_visible()

    # Then the group picker lists the seeded groups
    picker = page.get_by_role("combobox", name="Group")
    for group in ("Auditors", "Bookkeepers", "Sales"):
        expect(picker.get_by_role("option", name=group)).to_have_count(1)
    # And the selected group shows at least one granted cell
    expect(page.get_by_role("checkbox", checked=True).first).to_be_visible()


def test_two_demo_accounts_get_a_conflict_on_one_invoice(
    page: Page, demo2: Page, demo_base_url: str
) -> None:
    """
    Scenario: two demo accounts get a conflict on one invoice
      Given demo and demo2 have the same invoice open for editing
      When  demo saves a new number and then demo2 saves a different number
      Then  demo2 sees the conflict dialog with both values
      And   the invoice keeps demo's number until demo2 resolves the conflict
    """
    # Given demo and demo2 have the same invoice open for editing
    _login(page, demo_base_url, "demo")
    page.goto(demo_base_url + CONFLICT_INVOICE_EDIT)
    demo2.goto(demo_base_url + CONFLICT_INVOICE_EDIT)
    expect(page.get_by_label("Number")).to_be_visible()
    expect(demo2.get_by_label("Number")).to_be_visible()

    # When demo saves a new number
    page.get_by_label("Number").fill("INV-DEMO-ONE")
    with page.expect_response(lambda r: r.request.method == "PUT") as saved:
        page.get_by_role("button", name="Update").click()
    assert saved.value.status < 400
    page.wait_for_url(re.compile(r"/admin/invoice/?(\?.*)?$"))
    # And demo2 then saves a different number from the stale form
    demo2.get_by_label("Number").fill("INV-DEMO-TWO")
    demo2.get_by_role("button", name="Update").click()

    # Then demo2 sees the conflict dialog with both values
    expect(demo2.get_by_test_id("conflict-dialog")).to_be_visible()
    expect(demo2.get_by_test_id("conflict-mine-number")).to_have_text("INV-DEMO-TWO")
    expect(demo2.get_by_test_id("conflict-current-number")).to_have_text("INV-DEMO-ONE")
    # And the invoice keeps demo's number until demo2 resolves the conflict
    page.goto(demo_base_url + CONFLICT_INVOICE_EDIT)
    expect(page.get_by_label("Number")).to_have_value("INV-DEMO-ONE")


def test_the_read_only_demo_account_has_no_create_or_delete_buttons(
    page: Page, demo_base_url: str
) -> None:
    """
    Scenario: the read-only demo account has no Create or Delete buttons
      Given the ERP example runs in demo mode
      When  demo_ro opens the invoice list
      Then  there is no Create link and no row delete button
    """
    # Given the ERP example runs in demo mode (module fixture)
    _login(page, demo_base_url, "demo_ro")

    # When demo_ro opens the invoice list
    page.goto(demo_base_url + INVOICE_LIST)
    expect(page.get_by_test_id("list-row").first).to_be_visible()

    # Then there is no Create link and no row delete button. Test ids, not role names: a
    # negative check on a mistyped name would pass whether or not the button is there.
    expect(page.get_by_test_id("create-link")).to_have_count(0)
    expect(page.get_by_test_id("row-delete-btn")).to_have_count(0)


def test_two_demo_accounts_get_a_conflict_on_one_group_grid(
    page: Page, demo2: Page, demo_base_url: str
) -> None:
    """
    Scenario: two demo accounts get a conflict on one group grid
      Given demo and demo2 have the Sales grid open in the permissions matrix
      When  demo saves a grant and then demo2 saves another grant from the stale grid
      Then  demo2 sees the "Permissions changed elsewhere" banner with a Reload link
      And   demo2's change is still on the page, unsaved
    """
    # Given demo and demo2 have the Sales grid open in the permissions matrix
    _login(page, demo_base_url, "demo")
    _open_group(page, demo_base_url, CONFLICT_GROUP)
    _open_group(demo2, demo_base_url, CONFLICT_GROUP)

    # When demo saves a grant
    page.get_by_role("checkbox", name="Sales can delete invoices").check()
    with page.expect_response(lambda r: r.request.method == "POST") as saved:
        page.get_by_test_id("pmatrix-save-btn").click()
    assert saved.value.status < 400
    expect(page.get_by_test_id("pmatrix-unsaved-count")).to_have_text("0 unsaved changes")
    # And demo2 then saves another grant from the stale grid
    demo2.get_by_role("checkbox", name="Sales can delete contacts").check()
    demo2.get_by_test_id("pmatrix-save-btn").click()

    # Then demo2 sees the "Permissions changed elsewhere" banner with a Reload link
    banner = demo2.get_by_test_id("pmatrix-conflict-banner")
    expect(banner).to_be_visible()
    expect(banner).to_contain_text("Permissions changed elsewhere.")
    expect(banner.get_by_role("link", name="Reload")).to_be_visible()
    # And demo2's change is still on the page, unsaved
    expect(demo2.get_by_role("checkbox", name="Sales can delete contacts")).to_be_checked()
    expect(demo2.get_by_test_id("pmatrix-unsaved-count")).to_have_text("1 unsaved change")
