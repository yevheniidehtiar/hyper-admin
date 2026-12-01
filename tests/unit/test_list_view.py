"""Tests for the enhanced list view functionality."""

from enum import Enum
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Request
from fastapi.templating import Jinja2Templates
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Field, SQLModel
from starlette.datastructures import QueryParams

from hyperadmin.core.adapters import BaseAdapter
from hyperadmin.core.filtering import FilterCondition
from hyperadmin.core.options import AdminOptions
from hyperadmin.views.dynamic import DynamicModelView


class SampleEnum(str, Enum):
    RED = "red"
    BLUE = "blue"


class SampleModel(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    email: str
    age: int
    is_active: bool = True
    color: SampleEnum = SampleEnum.RED


class MockAdapter(BaseAdapter):
    """Mock adapter for testing."""

    def __init__(self, model, engine):
        super().__init__(model, engine)

    async def get(self, pk):
        return None

    async def list(
        self,
        page: int = 1,
        page_size: int = 10,
        search: str | None = None,
        filters: dict | None = None,
        order_by: str | None = None,
        search_fields: list[str] | None = None,
    ):
        # Mock data for testing
        mock_items = [
            SampleModel(id=1, name="Alice", email="alice@example.com", age=25),
            SampleModel(id=2, name="Bob", email="bob@example.com", age=30),
            SampleModel(id=3, name="Charlie", email="charlie@example.com", age=35),
        ]

        # Apply search filtering if provided
        if search:
            filtered_items = [
                item
                for item in mock_items
                if search.lower() in item.name.lower() or search.lower() in item.email.lower()
            ]
            mock_items = filtered_items

        total_count = len(mock_items)

        # Apply pagination
        start_idx = (page - 1) * page_size
        end_idx = start_idx + page_size
        paginated_items = mock_items[start_idx:end_idx]

        return paginated_items, total_count

    async def create(self, data):
        return SampleModel(**data)

    async def update(self, pk, data):
        return SampleModel(id=pk, **data)

    async def delete(self, pk):
        return None

    async def get_related(self, pk, field):
        return []

    async def get_schema(self):
        return SampleModel.model_json_schema()

    async def get_choices(self, field, q="", limit=50, offset=0, **filters):
        return []

    async def save_inline_rows(self, spec, rows, parent_pk):
        pass


@pytest.fixture
def mock_request():
    """Create a mock FastAPI request."""
    request = MagicMock(spec=Request)
    request.headers = {}
    return request


@pytest.fixture
def mock_htmx_request():
    """Create a mock HTMX request."""
    request = MagicMock(spec=Request)
    request.headers = {"hx-request": "true"}
    return request


@pytest.fixture
def mock_templates():
    """Create a mock Jinja2Templates."""
    templates = MagicMock(spec=Jinja2Templates)
    templates.TemplateResponse = MagicMock(return_value="mocked_response")
    # Mock the env attribute for template resolution
    templates.env = MagicMock()
    templates.env.loader = None  # Simplify template resolution
    return templates


@pytest.fixture
def view_instance(mock_templates):
    """Create a DynamicModelView instance with mock dependencies."""
    adapter = MockAdapter(SampleModel, object())
    options = AdminOptions()
    view = DynamicModelView(
        adapter=adapter, options=options, templates=mock_templates, app_label="test"
    )
    # Mock the _get_template_name method to return predictable results
    view._get_template_name = MagicMock(side_effect=lambda name: f"{name}.html")
    return view


async def test_list_view_custom_column_list(mock_templates, mock_request, anyio_backend):
    """Test list view with explicit column_list."""
    adapter = MockAdapter(SampleModel, object())
    options = AdminOptions()
    view = DynamicModelView(
        adapter=adapter,
        options=options,
        templates=mock_templates,
        app_label="test",
        column_list=["id", "name", "email"],
    )
    view._get_template_name = MagicMock(side_effect=lambda name: f"{name}.html")

    await view.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )
    context = mock_templates.TemplateResponse.call_args[0][2]
    assert context["fields"] == ["id", "name", "email"]
    assert context["items"][0]["name"] == "Alice"


async def test_list_view_basic(view_instance, mock_request, mock_templates, anyio_backend):
    """Test basic list view functionality."""
    await view_instance.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )

    # Check that TemplateResponse was called
    mock_templates.TemplateResponse.assert_called_once()

    # Get the context passed to the template
    call_args = mock_templates.TemplateResponse.call_args
    template_name = call_args[0][1]
    context = call_args[0][2]

    # Verify template name
    assert template_name.endswith("list.html")

    # Verify context structure
    assert context["model_name"] == "SampleModel"
    # Default column_list is ["id", "__str__"] when no column_list is configured
    assert context["fields"] == ["id", "__str__"]
    assert len(context["items"]) == 3
    # Items are now row dicts with column_list keys
    assert context["items"][0]["id"] == 1
    assert context["pagination"]["total_items"] == 3
    assert context["pagination"]["page"] == 1
    assert context["pagination"]["page_size"] == 10


async def test_list_view_with_pagination(
    view_instance, mock_request, mock_templates, anyio_backend
):
    """Test list view with pagination parameters."""
    await view_instance.list_view(
        request=mock_request, page=2, page_size=2, search="", sort_by=None, sort_direction="asc"
    )

    # Get the context
    call_args = mock_templates.TemplateResponse.call_args
    context = call_args[0][2]

    # Verify pagination context
    assert context["pagination"]["page"] == 2
    assert context["pagination"]["page_size"] == 2
    assert context["pagination"]["total_pages"] == 2  # 3 items / 2 per page = 2 pages
    assert context["pagination"]["start_index"] == 3  # Second page starts at item 3
    assert context["pagination"]["end_index"] == 3  # Only 1 item on second page


async def test_list_view_with_search(view_instance, mock_request, mock_templates, anyio_backend):
    """Test list view with search functionality."""
    await view_instance.list_view(
        request=mock_request,
        page=1,
        page_size=10,
        search="alice",
        sort_by=None,
        sort_direction="asc",
    )

    # Get the context
    call_args = mock_templates.TemplateResponse.call_args
    context = call_args[0][2]

    # Verify search results
    assert context["search_query"] == "alice"
    assert len(context["items"]) == 1
    assert context["items"][0]["id"] == 1
    assert context["pagination"]["total_items"] == 1


async def test_list_view_with_sorting(view_instance, mock_request, mock_templates, anyio_backend):
    """Test list view with sorting parameters (sort_by must be a displayed column)."""
    view_instance.column_list = ["id", "name"]
    await view_instance.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by="name", sort_direction="desc"
    )

    # Get the context
    call_args = mock_templates.TemplateResponse.call_args
    context = call_args[0][2]

    # Verify sorting context
    assert context["sort_by"] == "name"
    assert context["sort_direction"] == "desc"


async def test_list_view_htmx_request(
    view_instance, mock_htmx_request, mock_templates, anyio_backend
):
    """Test that HTMX requests use the table component template."""
    await view_instance.list_view(
        request=mock_htmx_request,
        page=1,
        page_size=10,
        search="",
        sort_by=None,
        sort_direction="asc",
    )

    # Get the template name used
    call_args = mock_templates.TemplateResponse.call_args
    template_name = call_args[0][1]

    # Verify HTMX requests use table component
    assert template_name == "components/table.html"


async def test_list_view_default_sort_column(
    view_instance, mock_request, mock_templates, anyio_backend
):
    """Test that default sort column is set when none provided."""
    await view_instance.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )

    # Get the context
    call_args = mock_templates.TemplateResponse.call_args
    context = call_args[0][2]

    # Should default to first field (id)
    assert context["sort_by"] == "id"


async def test_list_view_error_handling(view_instance, mock_request, mock_templates, anyio_backend):
    """Test error handling when adapter fails."""
    # Mock adapter to raise an exception
    view_instance.adapter.list = AsyncMock(side_effect=SQLAlchemyError("Database error"))

    await view_instance.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )

    # Get the context
    call_args = mock_templates.TemplateResponse.call_args
    context = call_args[0][2]

    # Should handle error gracefully
    assert context["items"] == []
    assert context["pagination"]["total_items"] == 0
    assert context["pagination"]["total_pages"] == 0


async def test_list_view_empty_results(view_instance, mock_request, mock_templates, anyio_backend):
    """Test list view with no results."""
    # Mock adapter to return empty results
    view_instance.adapter.list = AsyncMock(return_value=([], 0))

    await view_instance.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )

    # Get the context
    call_args = mock_templates.TemplateResponse.call_args
    context = call_args[0][2]

    # Verify empty results are handled correctly
    assert context["items"] == []
    assert context["pagination"]["total_items"] == 0
    assert context["pagination"]["start_index"] == 0
    assert context["pagination"]["end_index"] == 0


async def test_list_view_parameter_validation(
    view_instance, mock_request, mock_templates, anyio_backend
):
    """Test that parameters are passed correctly to the adapter."""
    view_instance.column_list = ["id", "name"]
    # Mock the adapter to capture the parameters
    mock_list = AsyncMock(return_value=([], 0))
    view_instance.adapter.list = mock_list

    await view_instance.list_view(
        request=mock_request,
        page=2,
        page_size=5,
        search="test",
        sort_by="name",
        sort_direction="desc",
    )

    # Verify adapter was called with correct parameters
    mock_list.assert_called_once_with(
        page=2,
        page_size=5,
        search="test",
        filters=[],  # a FilterCondition list (BYOA SDD D.3)
        order_by="-name",  # Should be prefixed with - for desc
        search_fields=None,
    )


async def test_list_view_with_filters(view_instance, mock_request, mock_templates, anyio_backend):
    """Test list view with filter parameters (only list_filter fields are honoured)."""
    view_instance.options.list_filter = ["is_active", "color"]
    # Mock query params
    mock_request.query_params = QueryParams({"filter_is_active": "true", "filter_color": "red"})

    # Mock the adapter
    mock_list = AsyncMock(return_value=([], 0))
    view_instance.adapter.list = mock_list

    await view_instance.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )

    # Verify adapter was called with correct filters
    mock_list.assert_called_once_with(
        page=1,
        page_size=10,
        search=None,
        filters=[
            FilterCondition("is_active", "exact", True),
            FilterCondition("color", "exact", SampleEnum.RED),
        ],
        order_by="id",
        search_fields=None,
    )


async def test_filter_metadata_builder_bool(view_instance, anyio_backend):
    """Test filter metadata generation for boolean fields."""
    view_instance.options.list_filter = ["is_active"]

    metadata = await view_instance._get_filter_metadata(MagicMock())

    assert len(metadata) == 1
    assert metadata[0]["name"] == "is_active"
    assert metadata[0]["type"] == "bool"
    assert len(metadata[0]["choices"]) == 2
    assert metadata[0]["choices"][0]["value"] == "true"
    assert metadata[0]["choices"][1]["value"] == "false"


async def test_filter_metadata_builder_enum(view_instance, anyio_backend):
    """Test filter metadata generation for enum fields."""
    view_instance.options.list_filter = ["color"]

    metadata = await view_instance._get_filter_metadata(MagicMock())

    assert len(metadata) == 1
    assert metadata[0]["name"] == "color"
    assert metadata[0]["type"] == "enum"
    assert len(metadata[0]["choices"]) == 2
    assert metadata[0]["choices"][0]["value"] == "red"
    assert metadata[0]["choices"][1]["value"] == "blue"
    assert [c["label"] for c in metadata[0]["choices"]] == ["Red", "Blue"]


class _GrantedChecker:
    """Permission checker granting a fixed set of codenames, recording every call."""

    def __init__(self, *granted: str) -> None:
        self.granted = set(granted)
        self.calls: list[str] = []

    async def has_permission(self, user, codename: str) -> bool:
        self.calls.append(codename)
        return codename in self.granted


async def _list_context(mock_templates, mock_request, checker=None, **option_kwargs):
    """Render the list view and return the template context."""
    view = DynamicModelView(
        adapter=MockAdapter(SampleModel, object()),
        options=AdminOptions(**option_kwargs),
        templates=mock_templates,
        app_label="test",
        permission_checker=checker,
    )
    view._get_template_name = MagicMock(side_effect=lambda name: f"{name}.html")
    await view.list_view(
        request=mock_request, page=1, page_size=10, search="", sort_by=None, sort_direction="asc"
    )
    return mock_templates.TemplateResponse.call_args[0][2]


async def test_an_editors_rows_target_the_edit_page(mock_templates, mock_request, anyio_backend):
    """
    Scenario: an editor's rows target the edit page
      Given alice holds change_samplemodel
      When  alice requests the sample list
      Then  the context has row_target="update"
    """
    checker = _GrantedChecker("view_samplemodel", "change_samplemodel", "delete_samplemodel")

    context = await _list_context(mock_templates, mock_request, checker)

    assert context["row_target"] == "update"
    assert context["user_can_delete"] is True
    # The view gate, at most two row-access checks, the Create check and the Export
    # check, never one per row.
    assert len(checker.calls) <= 5
    assert context["can_edit"] is True


async def test_a_read_only_users_rows_target_the_detail_page(
    mock_templates, mock_request, anyio_backend
):
    """
    Scenario: a read-only user's rows target the detail page
      Given bob holds view_samplemodel but not change_samplemodel
      When  bob requests the sample list
      Then  row_target is "detail" and user_can_delete is false
    """
    checker = _GrantedChecker("view_samplemodel")

    context = await _list_context(mock_templates, mock_request, checker)

    assert context["row_target"] == "detail"
    assert context["user_can_delete"] is False


async def test_can_edit_false_forces_detail_even_for_editors(
    mock_templates, mock_request, anyio_backend
):
    """
    Scenario: can_edit=False forces detail even for editors
      Given AdminOptions(can_edit=False) and alice holds change_samplemodel
      When  alice requests the list
      Then  row_target is "detail"
    """
    checker = _GrantedChecker("view_samplemodel", "change_samplemodel")

    context = await _list_context(mock_templates, mock_request, checker, can_edit=False)

    assert context["row_target"] == "detail"
    assert "change_samplemodel" not in checker.calls


@pytest.mark.parametrize("can_delete", [True, False])
async def test_no_auth_means_full_access(mock_templates, mock_request, can_delete, anyio_backend):
    """
    Scenario: no auth means full access
      Given HyperAdmin without a permission checker
      When  the list renders
      Then  row_target is "update" and user_can_delete follows can_delete
    """
    context = await _list_context(mock_templates, mock_request, can_delete=can_delete)

    assert context["row_target"] == "update"
    assert context["user_can_delete"] is can_delete


async def test_rows_have_no_target_without_edit_or_detail(
    mock_templates, mock_request, anyio_backend
):
    """
    Scenario: rows have no target when edit and detail are both disabled
      Given AdminOptions(can_edit=False, can_detail=False)
      When  the list renders
      Then  row_target is None
    """
    context = await _list_context(mock_templates, mock_request, can_edit=False, can_detail=False)

    assert context["row_target"] is None
