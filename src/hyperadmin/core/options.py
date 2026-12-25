from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

if TYPE_CHECKING:
    from hyperadmin.filters.base import FilterDef
else:
    # ``core/`` never imports ``hyperadmin.filters`` (filter library SDD): at
    # runtime a filter entry is anything with the FilterDef shape, checked by
    # ``_filter_entries`` below, so the annotation stays a type-level fact.
    FilterDef = Any

from hyperadmin.core.auth import ObjectPermissionChecker
from hyperadmin.core.fieldsets import FieldsetSpec
from hyperadmin.core.inlines import InlineModelSpec
from hyperadmin.core.layouts import FormLayout
from hyperadmin.core.panels import PanelDef
from hyperadmin.core.schema import schema_for


class RelationDependency(BaseModel):
    """Declarative cascading-select wiring for a FK/M2M autocomplete widget.

    See ``docs/specs/htmx-autocomplete.md``. When set on
    :class:`AdminOptions.relation_filters`, the widget for the keyed child
    field forwards ``depends_on``'s current value via ``hx-include`` so that
    its options narrow against the parent's selection.

    Args:
        depends_on: Name of the parent field on the same form. Validated
            against the bound model via :meth:`AdminOptions.validate_against_model`.
        placeholder: Hint shown when the parent has no value yet.
    """

    model_config = ConfigDict(extra="forbid")

    depends_on: str
    placeholder: str | None = None


class AdminOptions(BaseModel):
    """Per-model configuration for the HyperAdmin interface.

    Pass an instance to ``site.register()`` or set it as a class attribute on
    a ``ModelView`` subclass to control which views are generated.

    Example:
        ```python
        from hyperadmin.core.options import AdminOptions
        from hyperadmin.core.registry import site

        site.register(Product, options=AdminOptions(can_delete=False))
        ```
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    can_create: bool = True
    """Whether the Create form and POST endpoint are generated."""
    can_edit: bool = True
    """Whether the Edit form and PUT endpoint are generated."""
    can_delete: bool = True
    """Whether the Delete action and DELETE endpoint are generated."""
    can_list: bool = True
    """Whether the List view and GET (collection) endpoint are generated."""
    can_detail: bool = True
    """Whether the Detail view and GET (single item) endpoint are generated."""
    list_display: list[str] | None = None
    """Field names to show in the list view table.

    - ``None`` (default): smart defaults via ``infer_list_display()``.
    - ``[]``: empty — no columns shown (disables feature).
    - ``["id", "name"]``: explicit list used as-is.

    A name may also be a ``ModelAdmin`` method marked with
    :func:`~hyperadmin.core.columns.column`, a computed column.
    """
    search_fields: list[str] | None = None
    """Field names to include in full-text search.

    - ``None`` (default): smart defaults via ``infer_search_fields()``.
    - ``[]``: search disabled.
    - ``["name", "email"]``: explicit list used as-is.
    """
    list_filter: Sequence[FilterDef | str] | None = None
    """Filters offered on the list view: field names, filter definitions, or both.

    - ``None`` (default): smart defaults via ``infer_list_filter()``.
    - ``[]``: filtering disabled.
    - ``["is_active", "status"]``: legacy field names, each an exact-match
      ``<select>`` driven by ``filter_<field>=<value>``.
    - ``[DateRangeFilter(field="created_at"), "status"]``: explicit
      :class:`~hyperadmin.filters.FilterDef` instances (``hyperadmin.filters``)
      drive the filter sidebar, the HTMX table-body swap and saved views; strings
      may be mixed in and keep their legacy behaviour.
    """
    saved_views_enabled: bool = True
    """Whether the per-user saved-view endpoints and sidebar panel are available.

    Saved views live in the ``hyperadmin_saved_view`` table. Set this to
    ``False`` on an admin whose database does not have that table yet (see the
    existing-app guide, section 5) to leave the endpoints unregistered.
    """
    sensitive_fields: dict[str, bool] = Field(default_factory=dict)
    """Override sensitive-field detection, in either direction.

    Fields that carry the ``hyperadmin_sensitive`` marker, and text fields whose
    name matches ``(^|_)(password|secret|token|hash)(_|$)``, are sensitive: they
    are hidden from the detail page, inferred list columns, relation labels and
    search, can never be filtered or sorted on, and are write-only on forms.
    With SQLModel, mark a field with
    ``Field(schema_extra={"json_schema_extra": {"hyperadmin_sensitive": True}})``.

    Example:
        ```python
        AdminOptions(sensitive_fields={"token_count": False, "ssn": True})
        ```
    """
    list_editable: list[str] = Field(default_factory=list)
    """Allow-list of field names that can be inline-edited in the list view.

    Empty by default — feature is opt-in. Fields named here MUST exist on the
    model schema. The primary key (``id``) is never inline-editable, even if
    listed here, and is filtered out at the view layer.
    """
    readonly_fields: list[str] = Field(default_factory=list)
    """Fields shown as text on the create and edit forms that no request can change.

    The server drops submitted values for them, on the forms, the related-object popup
    and the list editor. On create the model's default applies, so a required field
    without a default cannot be read-only on an admin that allows creating. Sensitive
    fields stay hidden. For a rule that depends on the record, override
    :meth:`hyperadmin.core.model.ModelAdmin.get_readonly_fields`.

    Example:
        ```python
        AdminOptions(readonly_fields=["order_number", "total"])
        ```
    """
    dependent_fields: dict[str, str] = {}
    """Cascading select configuration: maps child field name → parent field name.

    Example: ``{"city": "country_id"}`` makes the city select reload when country_id changes.
    """
    form_layout: FormLayout = FormLayout.SINGLE
    """Controls the column layout of form fields.

    - ``FormLayout.SINGLE``: One field per row (default).
    - ``FormLayout.TWO_COLUMN``: Fields arranged in a two-column grid.

    Example:
        ```python
        AdminOptions(form_layout=FormLayout.TWO_COLUMN)
        ```
    """
    form_fields: list[str] = []
    """Explicit ordering of fields in create/update forms.

    When non-empty, only these fields are shown, in the specified order.
    When empty, all editable fields are shown in model-definition order.

    Example:
        ```python
        AdminOptions(form_fields=["name", "email", "is_active"])
        ```
    """
    fieldsets: list[FieldsetSpec] = []
    """Groups of fields rendered together under collapsible headings in create/update forms.

    When non-empty, the form renders fields in the order defined by the fieldsets.
    Fields not included in any fieldset are rendered in a default ungrouped section.

    Example:
        ```python
        AdminOptions(fieldsets=[
            FieldsetSpec(name="Basic Info", fields=["name", "email"]),
            FieldsetSpec(name="Advanced", fields=["is_active", "rating"], collapsed=True),
        ])
        ```
    """
    inlines: list[InlineModelSpec] = []
    """Inline related models rendered as sub-forms within create/update views.

    Each ``InlineModelSpec`` defines a related model whose rows can be added,
    edited, and removed directly in the parent form.

    Example:
        ```python
        AdminOptions(inlines=[
            InlineModelSpec(model=OrderItem, fk_field="order_id", extra=3),
        ])
        ```
    """
    object_permission_checker: ObjectPermissionChecker | None = None
    """Per-object permission checker used by the view layer for fine-grained authz.

    When ``None`` (default), no object-level checks are performed and behavior
    matches model-level :class:`PermissionChecker` enforcement only. Provide a
    custom :class:`ObjectPermissionChecker` (or
    :class:`DefaultObjectPermissionChecker` as a permissive baseline) to opt
    into per-object authorization.

    The view layer that consumes this field is wired in a later slot (C2-C);
    declaring it here lets model registrations adopt object-level checks ahead
    of the wiring.
    """
    relation_filters: dict[str, RelationDependency] | None = None
    """Declarative dependent-filtering for FK/M2M autocomplete widgets.

    Keys are child field names; values describe which parent field on the
    same form the child depends on. The widget for each keyed child
    forwards the parent's value via ``hx-include`` so the dropdown narrows
    automatically. See ``docs/specs/htmx-autocomplete.md``.

    Example:
        ```python
        AdminOptions(
            relation_filters={
                "variant_id": RelationDependency(depends_on="supplier_id"),
            }
        )
        ```
    """
    relation_display: dict[str, str | Callable[[Any], str]] | None = None
    """Per-relation option-label rendering.

    Maps a FK/M2M field name to either a Python format string or a callable
    that receives the related instance and returns its display label. Format
    strings are the recommended path; callables are an escape hatch for
    computed properties unreachable via ``getattr``.

    Example:
        ```python
        AdminOptions(relation_display={"supplier_id": "{name} — {city}"})
        ```
    """
    list_select_related: list[str] | None = None
    """Relations the list page loads in addition to those derived from ``column_list``.

    The list page loads no relation by default, which saves one query per relation on
    every request. Name a relation here when a list template or ``__str__`` reads it
    without it appearing in ``column_list``.
    """
    auto_select_related: bool = True
    """Whether ``column_list`` entries that name a relation (``"category"`` or
    ``"category.name"``) load that relation on the list page. ``False`` loads only
    :attr:`list_select_related`."""
    detail_select_related: list[str] | None = None
    """Relations the detail page loads. ``None`` loads every relation, as before;
    ``[]`` loads none."""
    preload_threshold: int | None = Field(default=500, ge=0)
    """Row count at which a foreign-key widget stops preloading its options.

    A foreign key to a table with at least this many rows renders as a lazy
    autocomplete that fetches options as the user types, instead of embedding
    every option in the form. The row count is a cheap estimate (planner
    statistics where the database has them). ``None`` always preloads, and an
    adapter that cannot estimate keeps preloading.
    """
    use_autocomplete_widget: bool = True
    """Whether FK/M2M fields render via :class:`AutocompleteWidget`.

    Defaults to ``True``: the new widget is a strict superset of the legacy
    ``<select>`` rendering. Set to ``False`` to opt back into the legacy
    widget on a per-model basis.
    """
    panels: list[PanelDef] | None = None
    """Detail-page panels rendered as lazily-loaded tabs. See ``docs/specs/detail-panels.md``.

    ``None`` (default) keeps the plain detail page: no tab strip and no panel
    routes. Slugs must be unique per model, including across ``@panel``
    methods on the ``ModelAdmin`` (enforced by
    :func:`hyperadmin.core.panels.resolve_panels` at registration). A panel
    without an explicit ``permission`` is gated by ``view_{model}_panel_{slug}``.

    Example:
        ```python
        AdminOptions(
            panels=[
                PanelDef(slug="invoice", label="Invoice", handler=render_invoice),
            ]
        )
        ```
    """
    enforce_occ: bool = False
    """Reject edits that were made against an out-of-date copy of the row (default off).

    With ``True`` the edit form carries the row's version and a save whose version no
    longer matches is refused with HTTP 409 instead of silently overwriting the newer
    change. The model needs a ``version: int`` column, a ``__version_field__`` class
    attribute naming another column, or (with ``HYPERADMIN_CONCURRENCY_USE_UPDATED_AT``)
    an ``updated_at`` column; otherwise startup fails with a
    :class:`~hyperadmin.core.concurrency.ConcurrencyConfigurationError`.
    """
    count_cache_ttl: int = Field(default=0, ge=0)
    """Seconds to cache this model's list total; ``0`` (default) always counts.

    A list request issues ``count(*)`` for the pagination total, which can take
    seconds on a table with millions of rows. With a positive TTL the total is
    reused for identical filters and search, and dropped when the adapter creates,
    updates or deletes a row of this model. Rows written elsewhere show up in the
    total once the TTL passes.
    """
    count_estimate_threshold: int | None = Field(default=None, gt=0)
    """Row count from which an unfiltered list shows the table estimate as its total.

    ``count(*)`` on a table with millions of rows can take seconds, and the unfiltered
    first page is the request that pays for it most often. At or above this many rows
    (by the database's planner statistics) the pager shows ``~4200000`` instead of an
    exact total. Filtered and searched lists always count exactly, and so does any
    database or adapter without row estimates. ``None`` (default) always counts.
    """
    pagination_mode: Literal["offset", "cursor"] = "offset"
    """How the list view pages: ``"offset"`` (default) or ``"cursor"``.

    ``"offset"`` shows page numbers and a total, but each page skips all rows before it,
    so deep pages of a table with millions of rows get slow. ``"cursor"`` pages by the
    sort column and primary key instead: every page costs the same, the list shows
    previous/next links without a total, and links to a page number stop working. Lists
    sorted by a column that holds NULLs fall back to page numbers.
    """
    filter_cache_ttl: int = Field(default=60, ge=0)
    """Seconds to cache the related rows listed by this model's foreign-key filters.

    Each foreign-key filter in ``list_filter`` lists the first rows of its related
    table, and a list page would otherwise query that table on every render. With a
    positive TTL the rows are reused, and dropped when the related model's adapter
    creates, updates or deletes a row. Rows written elsewhere show up once the TTL
    passes. ``0`` queries on every render.
    """
    realtime_notifications: bool | None = None
    """Per-model override for real-time CRUD notifications.

    ``True`` / ``False`` override ``RealtimeSettings.notifications`` for this
    model; ``None`` (default) follows it. Ignored when ``Admin(realtime=None)``.
    """
    warn_unsaved_changes: bool = True
    """Whether the create, edit and popup-create forms ask before unsaved changes are lost.

    While a form has unsaved edits, leaving the page (a link, reload or closing
    the tab) and HTMX requests that would replace the form ask first. Saving,
    and confirming a delete, never ask. Set to ``False`` to turn this off for
    the model. ``Cmd/Ctrl+S`` saves either way.
    """
    palette_search: bool = False
    """Whether the Cmd/Ctrl+K command palette also finds this model's records.

    Off by default, so the palette never queries a table the host did not opt
    in. When ``True``, the palette sends the typed text (2 characters or more)
    to one endpoint that runs this model's list search over ``search_fields``
    and returns at most 5 matches, for users who hold ``view_<model>`` and
    inside ``get_queryset``. A model without search fields is never queried.
    """

    export_fields: list[str] | None = None
    """Columns of a list export (the Export menu on the list page).

    ``None`` (default) exports the list's own columns. Sensitive fields are always
    left out, here and in dotted paths (``"customer.password_hash"``). Exporting
    needs the ``export_<model>`` permission, which only superusers hold until it
    is granted.
    """
    export_formats: list[Literal["csv", "xlsx", "json"]] = ["csv", "xlsx", "json"]
    """Formats the Export menu offers, in order. ``[]`` turns exporting off.

    ``"xlsx"`` is offered only when ``openpyxl`` is installed
    (``pip install hyper-admin[xlsx]``).
    """
    export_max_rows: int = Field(default=100_000, ge=1)
    """The most rows one export file holds (default 100000).

    A longer list is cut at this many rows, and the Export menu says so. The
    export streams in batches, so the cap bounds the download, not memory.
    """

    @field_validator("list_filter")
    @classmethod
    def _filter_entries(cls, entries: Sequence[Any] | None) -> Sequence[Any] | None:
        for entry in entries or ():
            if isinstance(entry, str):
                continue
            if callable(getattr(entry, "parse", None)) and callable(
                getattr(entry, "compile", None)
            ):
                continue
            raise ValueError(
                f"list_filter entries must be field names or FilterDef instances, "
                f"got {type(entry).__name__}"
            )
        return entries

    @field_validator("panels")
    @classmethod
    def _unique_panel_slugs(cls, panels: list[PanelDef] | None) -> list[PanelDef] | None:
        seen: set[str] = set()
        for panel_def in panels or ():
            if panel_def.slug in seen:
                raise ValueError(f"duplicate panel slug {panel_def.slug!r}")
            seen.add(panel_def.slug)
        return panels

    def validate_against_model(self, model: type) -> None:
        """Validate options that reference field names against a concrete model.

        Called by the registry when the options are bound to ``model``. Raises
        :class:`ValueError` if any ``relation_filters[child].depends_on``
        references a field that does not exist on the model.

        Args:
            model: The SQLModel / Pydantic class these options are bound to.

        Raises:
            ValueError: If a referenced field name does not exist on the model.
        """
        if not self.relation_filters:
            return

        field_names = set(schema_for(model).model_fields.keys()) | {
            attr for attr in dir(model) if not attr.startswith("_")
        }
        for child, dep in self.relation_filters.items():
            if dep.depends_on not in field_names:
                raise ValueError(
                    f"relation_filters[{child!r}].depends_on={dep.depends_on!r} "
                    f"not in form fields of {model.__name__}"
                )
