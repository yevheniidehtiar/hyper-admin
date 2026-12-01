# SDD: Backend-Neutral Adapter Seam

| Field | Value |
|---|---|
| Author | HyperAdmin maintainers |
| Status | Draft |
| Issue | st-orm-01 (epic ep-orm-01, `epic-orm-backends`); GitHub number assigned by GitPM sync |
| Milestone | Unscheduled (epic ep-orm-01 has no milestone yet) |
| Created | 2026-12-01 |
| Last updated | 2026-12-01 |

---

## Problem

HyperAdmin builds an admin for SQLModel and plain SQLAlchemy models only. The epic adds Tortoise ORM and a MongoDB
backend through ODMantic. `CONSTITUTION.md` §5 says a new ORM is "implement `BaseAdapter`, add a file under
`adapters/`, no change to `core/`". That is not true today:

- `BaseAdapter` itself opens an SQLAlchemy `AsyncSession` (`core/adapters.py:90`) and types its seam as an
  SQLAlchemy-shaped session (`AsyncSessionLike`).
- Views, `core/` modules and `routing.py` read the SQLAlchemy mapper directly (`sa_inspect(model)`,
  `adapter.inspector.relationships`, `rel.local_columns`, `rel.direction.name == "MANYTOONE"`), and catch
  `SQLAlchemyError` / `IntegrityError` to show "missing table" and "already exists" messages.
- Every helper that the two adapters share (`_estimate.py`, `_search.py`, `_occ.py`, `_relation_loading.py`,
  `filtering.py`, `introspection.py`, `schema.py`) builds SQLAlchemy statements or reads SQLAlchemy column types.

A Tortoise or ODMantic adapter that only implements the abstract methods would therefore render a list page, but
foreign keys would not become selects, relation filters would vanish without a word, list defaults
(`infer_list_display`) would raise and fall back to nothing, uniqueness errors would be 500s, and nothing would tell
the UI that "estimated totals" or "cursor pagination" do not exist on that backend.

This SDD lists every SQL-specific line in the adapter-facing code, designs the smallest seam that lets a non-SQL
backend implement list, detail, create, update, delete, search, filter, count, relations and concurrency honestly,
and gives a staged plan that leaves the two existing adapters behaving exactly as they do now. It is design only:
no code in `src/` changes with this document.

## Goals

- An inventory of every SQLAlchemy-specific line or concept the adapter contract touches (§1).
- The contract as it is today, method by method, including the implicit (duck-typed) parts (§2).
- A **capability** declaration per adapter so views, templates and docs adapt instead of erroring (§3).
- Schema and relation introspection for non-SQLAlchemy models through registries, not `sa_inspect` (§4).
- A per-backend compilation of `FilterCondition`, search, ordering and keyset predicates (§5).
- Optimistic concurrency on each backend (§6).
- Adapter selection and third-party registration, including backend connections (§7).
- A staged change plan with zero behaviour change for `SQLModelAdapter` and any third-party `BaseAdapter` subclass
  written against 1.x (including subclasses of the built-in adapters), and for `SQLAlchemyAdapter` apart from one
  added startup log line in cursor mode (§3.3, §8).
- A recommendation on the MongoDB scope (§9), and the risks and CI plan (§10).

## Non-Goals

- Implementing the Tortoise or ODMantic adapters (st-orm-02, st-orm-03).
- Running HyperAdmin's own tables (users, permissions, saved views, nav pins, OAuth identities) on a non-SQL
  store. They stay SQLModel tables on the SQL engine `Admin` already requires (see §7.4).
- Removing or renaming any public name. `AsyncSessionLike`, `SessionFactory`, `build_clauses` and
  `BaseAdapter(model, engine, *, session_factory)` stay exactly as they are.
- Piccolo, Pony, the Django ORM. The seam must allow them; they are not planned.
- A schemaless MongoDB adapter (documents without a model class). See §9.

## BDD Scenarios

```
Scenario: existing SQL adapters behave exactly as before
  Given a SQLModel model and a plain SQLAlchemy model registered with the admin
  When  the full unit suite runs after each stage of the change plan
  Then  every existing test passes unchanged
  And   tests/unit/public_api_snapshot.txt differs only by added lines

Scenario: a third-party adapter written for 1.x keeps working
  Given a BaseAdapter subclass that implements only the abstract methods and sets `inspector`
  When  it is registered and its list, detail and form pages are opened
  Then  the pages render as they do on 1.x
  And   its capabilities resolve to the legacy profile
  And   no capability-driven startup check runs for it

Scenario: an undeclared 1.x adapter that overrides estimate_row_count keeps estimated totals
  Given a BaseAdapter subclass with no capabilities declaration that overrides estimate_row_count
  And   the model admin sets count_estimate_threshold below the estimate it returns
  When  the list page loads
  Then  the total is the estimate, shown with the "≈" label, as on 1.x
  And   no startup warning about estimated counts is logged

Scenario: a subclass of a built-in adapter that adds keyset pagination keeps it
  Given a subclass of SQLAlchemyAdapter that overrides list_paginated and declares no capabilities
  And   the model admin sets pagination_mode="cursor"
  When  the admin starts and the list page loads
  Then  no keyset startup warning is logged
  And   the subclass's list_paginated serves the page with a cursor

Scenario: default bulk create through the routed adapter fires per-row events and hooks
  Given an adapter without a native create_many, wrapped by EventEmittingAdapter and the hook wrapper
  When  create_many() is called on the routed adapter with three rows
  Then  on_before_adapter_call and on_after_adapter_call fire once with op="create_many"
  And   they also fire three times with op="create"
  And   three realtime "created" events are scheduled

Scenario: native bulk create through the routed adapter fires one bulk event and one hook pair
  Given an adapter that overrides create_many, wrapped by EventEmittingAdapter and the hook wrapper
  When  create_many() is called on the routed adapter with three rows
  Then  on_before_adapter_call and on_after_adapter_call fire once with op="create_many"
  And   one realtime "bulk_created" event is scheduled

Scenario: inlines on an adapter that cannot list inline children are rejected at startup
  Given a declared adapter that does not override inline_child_pks
  And   the model admin configures inlines
  When  the admin starts
  Then  a ValueError names the model and the inline

Scenario: a report on a model that is not SQLAlchemy-mapped is rejected at startup
  Given the hyperadmin-reports plugin and a ReportView over a Tortoise model
  When  the admin starts
  Then  a ValueError says reports support SQLAlchemy-mapped models only

Scenario: a capability the backend lacks is hidden, not broken
  Given an adapter whose capabilities declare relation_filters=False
  When  the list page of a model with a foreign key loads
  Then  the filter sidebar shows no relation filter for that key
  And   the page answers 200

Scenario: cursor pagination on a backend without keyset support
  Given an adapter whose capabilities declare keyset_pagination=False
  And   the model admin sets pagination_mode="cursor"
  When  the admin starts
  Then  one warning is logged at startup
  And   the list is served as offset pages through the BaseAdapter.list_paginated fallback

Scenario: a uniqueness violation on a non-SQL backend becomes a field error
  Given an adapter that raises UniqueViolation(field="number") on create
  When  the create form is submitted with a duplicate number
  Then  the form is re-rendered with "Number already exists." under the field

Scenario: a third party passes a backend connection per Admin
  Given Admin(engine=sql_engine, adapter_kwargs={DocumentBase: {"client": client}})
  And   MyDocAdapter registered for DocumentBase with requires_sql_session=False
  When  a DocumentBase model is registered with the admin
  Then  its adapter is constructed with client=client and with neither engine nor session_factory
  And   for_model() carries client=client to related-model adapters
  And   saved views for that model still use sql_engine

Scenario: two Admin instances use two different backend connections
  Given admin_a with adapter_kwargs={DocumentBase: {"client": client_a}}
  And   admin_b with adapter_kwargs={DocumentBase: {"client": client_b}}
  When  the same DocumentBase model is registered with both
  Then  admin_a's adapter holds client_a and admin_b's adapter holds client_b

Scenario: a list page with a dangling MongoDB reference still renders
  Given an Invoice document whose customer reference points to a deleted Customer
  When  the Invoice list page and that Invoice's detail page load
  Then  both answer 200
  And   the customer cell renders as a missing reference
```

---

## 1. Inventory: what is SQL-specific today

Line numbers are from `develop` at the time of writing. "Seam" names the section that replaces or wraps it.

### 1.1 The contract module (`core/adapters.py`)

| File:line | Symbol | Why it is SQL-specific | Seam |
|---|---|---|---|
| `core/adapters.py:35-50` | `AsyncSessionLike` | Shape of an SQLAlchemy `AsyncSession` (`execute(statement)`, `get(entity, ident)`, `add`, `commit`, `refresh`). Tortoise and ODMantic have no session object of this shape. | Kept; documented as "SQL adapters only" (§2.1) |
| `core/adapters.py:56` | `SessionFactory` | Factory of the above; forwarded by `Admin` to every adapter and auth service. | Kept |
| `core/adapters.py:62-74` | `require_engine_or_session_factory` | Error message says "an async SQLAlchemy engine"; `BaseAdapter.__init__` always calls it. A Mongo adapter has neither. | `requires_sql_session` class flag (§7.3) |
| `core/adapters.py:77-94` | `open_session` | Lazily imports `sqlalchemy.ext.asyncio.AsyncSession` and opens it on `engine`. The only ORM import in the module. | Kept; non-SQL adapters never call `_session()` |
| `core/adapters.py:125-188` | `QuerysetScope`, `scoped_queryset_filters` | Backend-neutral in code (a `{field: value}` dict), but the docs say "ANDed into the WHERE clause". Every backend can apply equality. | No change; docs reworded |
| `core/adapters.py:191-268` | `PaginationMode`, `Cursor`, `encode_cursor` / `decode_cursor` | Backend-neutral JSON payload `[pk, sort_value]`. The *predicate* built from it is SQL (`tuple_(...) > ...`) and lives in `sqlmodel.py`. | Kept; predicate per backend (§5.4) |
| `core/adapters.py:366-380` | `estimate_row_count`, `estimates_row_count` | Docstring and callers assume "planner statistics"; contract is neutral (raise `NotImplementedError` = unknown). | Capability `estimated_count` (§3) |
| `core/adapters.py:382-449` | `_cached_count`, `_estimated_total`, `total_is_estimate` | Neutral. | No change |
| `core/adapters.py:494-551` | `get_queryset`, `set_queryset_filter`, `_resolve_queryset_filters` | Neutral (equality dict). | No change |
| `core/adapters.py:553-603` | `ensure_inline_rows_owned`, `inline_child_pks` | Neutral, but "child FK column equals parent pk" assumes a foreign-key column on the child. In MongoDB a child either holds a reference id (same model) or is embedded (no own pk). The default `inline_child_pks` returns `set()`, so on an adapter that does not override it every edit of an existing child is a 404. | Relation kind `embedded` excluded from inlines (§4.3); startup check for inlines (§3.3) |
| `core/adapters.py:651-701` | `list_paginated` default | Neutral; falls back to `list()` with a `KeysetFallbackWarning`. | Capability `keyset_pagination` (§3) |
| `core/adapters.py:772-799` | `get_choices` docstring | "ILIKE match on string columns". | Docs reworded; per-backend search (§5.3) |

### 1.2 Shared adapter helpers (`adapters/`)

| File:line | Symbol | Why it is SQL-specific | Seam |
|---|---|---|---|
| `adapters/__init__.py:1-2, 20-28` | module import, registrations | Imports `sqlalchemy.orm` and `sqlmodel` at package import; registers `SQLModel`, `DeclarativeBase`, `DeclarativeBaseNoMeta`, `DeclarativeMeta`, and the SQLAlchemy schema builder. | Unchanged; new backends register from their own module behind an extra (§7) |
| `adapters/_estimate.py:7-33` | `estimate_table_rows` | `session.connection().dialect`, `pg_class.reltuples`, `CAST(:tbl AS regclass)`, `select(func.count())`. PostgreSQL planner only. | Per-backend `estimate_row_count` (§3.2) |
| `adapters/_search.py:7-60` | `_Contains`, `contains_clause` | A custom SQLAlchemy `ColumnElement` compiled to `ILIKE` (plain `LIKE` on SQLite); binds the pattern as `String`. | Per-backend search compiler (§5.3) |
| `adapters/_search.py:63-84` | `detect_search_columns` | Reads `mapper.columns`, `String`/`AutoString`/`Enum` column types, `col.primary_key`. | `ModelIntrospector.search_fields` (§4.1) |
| `adapters/_occ.py:7-44` | `claim_version` | `sqlalchemy.update(...).where(pk, version).values(...)`, `result.rowcount`, `session.get(..., populate_existing=True)`. | Per-backend compare-and-set (§6) |
| `adapters/_relation_loading.py:6-23` | `relation_load_options` | `inspect(model).relationships`, `selectinload`. | Per-backend eager load (§5.5) |
| `adapters/filtering.py:20-86` | `build_clause`, `build_clauses` (public) | Compiles `FilterCondition` to SQLAlchemy `ColumnElement` (`==`, `>=`, `in_`, `is_(None)`, `or_`). | Kept public; sibling compilers per backend (§5.1) |
| `adapters/introspection.py:18-20, 98-129` | `introspect_primary_key` | `sa_inspect(model).primary_key`, `get_property_by_column`, `column.autoincrement`, `server_default`. | Per-backend pk builder (§4.2) |
| `adapters/introspection.py:155-202` | `datetime_kind` | `DateTime(timezone=True)`, `TypeDecorator.impl`, sqlmodel `UTCDateTime`. | Per-backend override of `BaseAdapter.datetime_kind` |
| `adapters/introspection.py:205-239` | `coerce_column_value` | Takes a mapper; `mapper.columns`. Value coercion itself is neutral (`core.filtering.coerce_filter_value`). | Neutral variant keyed by annotation (§5.2) |
| `adapters/schema.py:1-239` | `is_sqlalchemy_mapped`, `build_sqlalchemy_schema` | Builds a Pydantic class from a SQLAlchemy mapper. Registered in `schema_registry`. | Pattern reused: one builder per backend (§4.1) |
| `adapters/registry.py:10-37` | `AdapterRegistry.find_adapter_for_model` | Walks the model MRO **and the metaclass MRO** (for `DeclarativeMeta`). Neutral by design; a module-level singleton that stores a class only, no connection. | Unchanged; connections go per Admin (`Admin(adapter_kwargs=...)`, §7.2) |
| `adapters/sqlalchemy.py`, `adapters/sqlmodel.py` | both adapters | Entirely SQLAlchemy (`select`, `func.count`, `and_`/`or_`, `session.get/add/commit/refresh/delete`, `.unique().scalars()`, `tuple_`, `literal`, `inspect(model).relationships`, `__table__`). | Unchanged |

### 1.3 Outside `adapters/`: code that reads the mapper or SQLAlchemy errors

These are the lines that make a new adapter "need `core/` changes" today. Each one is where the seam plugs in.

| File:line | Symbol | Why it is SQL-specific | Seam |
|---|---|---|---|
| `core/introspection.py:18-20, 43-96` | `get_field_metadata` (public via `hyperadmin.core`) | Requires `__table__`, reads `sa_inspect(model).columns`, `col.foreign_keys`, `fk.column.table.name`, `col.nullable`, `col.type.length`. Raises `ValueError` for anything else. | `ModelIntrospector.field_metadata` (§4.1) |
| `core/introspection.py:127-138` | `_is_long_text` | `Text` / `JSON` column types. | Same |
| `core/introspection.py:166-236` | `infer_list_display`, `infer_search_fields`, `infer_list_filter` | Built on `get_field_metadata`; `routing.py:437-456` swallows their exception and leaves the list with no default columns, search or filters. | Same |
| `core/introspection.py:239-280` | `discover_sqlmodel_models` | Walks `SQLModel.__subclasses__()` and `__table__`. Used by auto-discovery only. | Out of scope (auto-discovery stays SQLModel) |
| `core/fields.py:21-29, 111-157` | `_inspect_orm_field` | `sa_inspect(model_cls)`; `FileType`/`ImageType` column types; `mapper.relationships` (`uselist` → multi-select); `col.foreign_keys` → FK select. Decides whether a field renders as a select. | `ModelIntrospector.relations` / `file_fields` (§4.3) |
| `core/discovery.py:5, 123-136` | `build_filter_metadata` (FK branch) | `sa_inspect(model).relationships`, `rel.mapper.class_`, `fk_col.foreign_keys`, `r.local_columns`. Builds relation filters. The function already receives the adapter (it calls `adapter.for_model(target)`). | `relations_of(adapter)` (§4.3, stage 3) + capability `relation_filters` |
| `core/sensitive.py:94-102` | `sensitive_field_names` | Adds `sa_inspect(model).columns` keys (columns not exposed as Pydantic fields). Wrapped in `try/except`, so harmless for other backends. | `ModelIntrospector.field_names` (optional) |
| `core/concurrency.py:53-58` | `_field_names` | Adds `model.__table__.columns`. `getattr(..., None)` guarded, so harmless. | No change needed |
| `core/display.py:7-8, 130, 146` | `get_display_name` | Stops the `__str__` MRO walk at `SQLModel`; catches `SQLAlchemyError` from a lazy load on a closed session. Harmless for other backends; ODMantic/Beanie models subclass `BaseModel`, which is already in the stop list. | No change needed |
| `core/registry.py:5, 97` | `SiteRegistry.register` | Imports `hyperadmin.adapters.registry` (a `core` → `adapters` import the constitution forbids; pre-existing). | Noted; not changed by this work |
| `views/dynamic/base.py:282-292` | `_fk_to_relation` | `adapter.inspector.relationships`, `rel.local_columns`. | `relations_of(adapter)` (§4.3) |
| `views/dynamic/base.py:321-329` | `_relation_targets` | `adapter.inspector.relationships`, `rel.mapper.class_`. | Same |
| `views/dynamic/inline.py:80-93` | `_many_to_one_targets` | `rel.direction.name == "MANYTOONE"`, `rel.local_columns`. | Same |
| `views/dynamic/relations.py:475-489` | `_source_relation_name` | `sa_inspect(source_model)`, `NoInspectionAvailable`. Inspects the popup's **source** model, a different registered model from `self.adapter.model`, so a per-adapter hook cannot answer it. | `introspector_for(source_model).relations(source_model)`; no introspector registered → `None` (today's `NoInspectionAvailable` branch) |
| `views/dynamic/list_view.py:12-14, 66-67` | `_read_path` | `sa_inspect(value)`, `InstanceState.unloaded`: skips a relation hop the query did not load (avoids a lazy load on a closed session). | `BaseAdapter.is_attribute_loaded(obj, attr)` (§4.4) |
| `views/dynamic/saved_views.py:28-31` | `SavedViewsMixin._saved_views` | Builds `SavedViewService` from `getattr(self.adapter, "engine")` and `self.adapter.session_factory`. Saved views are HyperAdmin's own SQL tables, so this reads the *Admin's* SQL connection through the adapter. A non-SQL adapter holds no SQL engine (§7.2). | Read the Admin's `engine` / `session_factory` (the view already reaches the admin through the request scope), never the adapter's |
| `views/dynamic/list_view.py:527` | list handler | `except SQLAlchemyError` → "missing table" banner via `_is_missing_table_error`. | `AdapterError` family (§2.3) |
| `views/dynamic/helpers.py:10, 59-61, 83-100` | `_is_missing_table_error`, `_integrity_error_to_field_errors` | Regexes over SQLite / PostgreSQL error text. | `UniqueViolation` (§2.3) |
| `views/dynamic/create.py:169`, `update.py:262, 298`, `relations.py:416` | create / update / popup create | `except IntegrityError`. | Same |
| `views/dynamic/palette_search.py:67`, `saved_views.py:92`, `views/nav_pins.py:52-139` | palette record search, saved views, nav pins | `except SQLAlchemyError`. Saved views and nav pins are HyperAdmin's own SQL tables (stay SQL); palette search lists any registered model. | Palette: `AdapterError`; the other two unchanged |
| `views/forms.py:145` | `PydanticForm` | `__sqlmodel_relationships__` hides relationship attributes from the form. Neutral for others (attribute absent). | names in `introspector_for(model).relations(model)` hidden too (§4.3) |
| `routing.py:12, 117, 423` | `create_admin_router` | Annotated `type[SQLModel]`; behaviour is neutral. | Annotation widened to `type` (no runtime change) |
| `routing.py:155-158` | adapter construction | Always passes the Admin's `engine`, plus `session_factory` when the Admin has one. A non-SQL adapter would receive the SQL connection. | §7.2: `requires_sql_session=False` adapters get only their own kwargs |
| `core/adapters.py:460-477` | `BaseAdapter.for_model` | Re-passes `self.engine` and `self.session_factory`. | §7.2: re-passes the adapter's own backend kwargs instead |
| `realtime/emitting.py:89-138` | `EventEmittingAdapter` | Not SQL-specific, but a proxy routing installs around every adapter (`routing.py:174`). It overrides only `create`, `update`, `delete`, `save_inline_rows` and forwards everything else to the inner adapter through `__getattr__`. A new write method (`create_many`) or `atomic()` would bypass it: no realtime events. | §3.2: the proxy intercepts `create_many` and `atomic` |
| `core/plugins.py:520-590` | `_AdapterHookWrapper`, `_HOOKED_ADAPTER_METHODS` | The second proxy (`routing.py:176-181`, outermost). Hooks only the names in `_HOOKED_ADAPTER_METHODS`; other attributes are forwarded unhooked. A default `create_many` that loops `self.create()` runs on the inner adapter, so neither proxy sees the per-row writes. | §3.2: `create_many` added to the hooked methods; the default loops through the outermost proxy |

**Count.** 11 modules outside `adapters/` reach into SQLAlchemy for adapter-facing behaviour, plus `saved_views.py`,
which reads the Admin's SQL connection through the adapter (the auth, permissions and nav-pins modules also import
SQLAlchemy, for HyperAdmin's own tables, which stay SQL). The two adapter proxies are not SQL-specific but must learn
the new write methods. Every row has a single seam below. First-party plugins are in §1.4.

### 1.4 First-party plugins

| File:line | Symbol | Why it is SQL-specific | Seam / scope |
|---|---|---|---|
| `plugins/hyperadmin-reports/src/hyperadmin_reports/view.py:38-54, 210, 313, 390` | `ReportView` query building | Builds raw SQLAlchemy statements on the registered model's columns: `select(*dims, *aggs)` with `GROUP BY`, `select(func.min(col), func.max(col))` for the period bounds, `select(target).where(pk_column.in_(ids))` for drill-down labels; reads `inspect(model)` for the mapper. A report on a Tortoise or ODMantic model fails on the first query. | **SQLAlchemy-mapped models only.** Aggregation is a separate engine per backend (`GROUP BY` vs `$group`), out of scope for this epic. The plugin checks every registered `ReportView` when it mounts (`on_register` / `build_router`) with `hyperadmin.adapters.schema.is_sqlalchemy_mapped(report.model)` and raises `ValueError("report <slug>: reports support SQLAlchemy-mapped models only")`, instead of a 500 per request. A Tortoise model on the same PostgreSQL database is still refused: it is not mapped. |
| `plugins/hyperadmin-reports/src/hyperadmin_reports/admin_context.py:13, 33` | report session | `async_sessionmaker(admin.engine)`: the Admin's SQL engine (which may be `None` on a `session_factory`-only Admin, today's behaviour). Correct for mapped models; it never touches a backend handle. | Unchanged; covered by the startup check above |
| `plugins/hyperadmin-logfire/src/hyperadmin_logfire/sql_spans.py`, `instrument.py:54-72` | SQL spans | SQLAlchemy cursor events on `admin.engine`. They trace HyperAdmin's own tables and SQL adapters only. | **SQL only, by design.** `adapter_spans.py` instruments adapter calls through `on_before/after_adapter_call` and is backend-neutral, so Tortoise and MongoDB models get adapter-level spans (with `op="create_many"` once §3.2 lands) and no statement-level spans. The st-orm-04 guide says so; driver-level spans (Tortoise / PyMongo command monitoring) are a follow-up story, not part of this epic |

---

## 2. The contract today

### 2.1 Construction and connection

| Member | Kind | Today | Neutral? |
|---|---|---|---|
| `__init__(model, engine=None, *, session_factory=None)` | concrete | Requires one of the two; stores them. Called by `routing.py:158` as `adapter_class(model, engine=..., [session_factory=...])` and by `for_model`. The keyword is passed only when set, so 0.5.x adapters with `__init__(self, model, engine)` keep working. | Signature yes; the "one of engine/session_factory" rule no |
| `_session()` | concrete, private | `open_session(engine, session_factory)`; SQL only. | No (SQL adapters only) |
| `for_model(model)` | concrete | `type(self)(model, engine=self.engine[, session_factory=...])`. Used for inline, related and filter adapters. | Yes, if the adapter's connection is in its constructor kwargs |
| `model`, `pk`, `engine`, `session_factory` | attributes | `pk` defaults to `DEFAULT_PK` (`int id`). | Yes |
| Router-set attributes | attributes | `count_cache`, `count_cache_ttl`, `filter_cache_ttl`, `count_estimate_threshold`, `pagination_mode`, `version_field`, set after construction (`routing.py:159-166`). | Yes |
| `inspector` | **implicit** attribute | Not declared on `BaseAdapter`, but views read `getattr(adapter, "inspector", None)` and expect an SQLAlchemy `Mapper` shape (`relationships`, `local_columns`, `mapper.class_`, `direction.name`). Test fakes in `test_dependent_select.py`, `test_dynamic_choices_endpoint.py`, `test_multiselect_binding.py`, `test_select_widget_pipeline.py` set it to a `SimpleNamespace`, so third parties may rely on it too. | No: this is the main hidden leak |

### 2.2 Data methods

| Method | Abstract? | Contract | SQL assumptions in the two adapters |
|---|---|---|---|
| `get(pk)` | yes | Row or `None`; queryset scope applied; an unparsable pk is `None`. Views also pass `load_relations=` when `detail_select_related` is set (keyword is optional for old adapters). | `session.get` or `select().where().options(selectinload)` |
| `list(page, page_size, search, filters, order_by, search_fields, load_relations)` | yes | `(rows, total)`; `filters` is a legacy dict or `Sequence[FilterCondition]`, normalised by `normalize_filters`; queryset filters first; total through `_cached_count`. | `select`, `build_clauses`, `contains_clause`, `func.count()`, `offset/limit` |
| `list_paginated(*, page, page_size, cursor, ...)` | no | `ListResult`; default is an offset page plus `KeysetFallbackWarning` in cursor mode. | `SQLModelAdapter` overrides with `tuple_` row comparison and a NULL probe |
| `create(data)` | yes | Validated dict in, instance out; `before_save`/`after_save` hooks for `HyperAdminModel`; count cache invalidated. | `session.add/commit/refresh` |
| `update(pk, data, *, expected_version=None)` | yes | Pk attrs dropped; when `expected_version` and `version_field` are set, compare-and-set or `StaleRecordError`. | `claim_version` (SQL `UPDATE ... WHERE version=`) |
| `delete(pk)` | yes | Silent when missing. | `session.delete/commit` |
| `get_related(pk, field)` | yes | List of related rows (one-element list for a to-one). | `selectinload` |
| `get_schema()` | yes | JSON schema dict. | `model.model_json_schema()` |
| `get_choices(field, q, limit, offset, label_fn, **filters)` | yes | `ChoiceItem`s from the relation target; `limit <= 200`; target's queryset scope; sensitive columns never searched; unparsable cascade value matches nothing. | `inspector.relationships`, `contains_clause`, `coerce_column_value` |
| `save_inline_rows(spec, rows, parent_pk)` | yes | Create / update / delete children after `ensure_inline_rows_owned`. | Delegates to `for_model(...).create/update/delete` (neutral) |
| `inline_child_pks(spec, parent_pk)` | no | Default `set()` (rejects every submitted child). | `select(pk_col).where(fk == parent)` |
| `estimate_row_count()` | no | Default `NotImplementedError` = unknown. | `pg_class.reltuples` or `count(*)` |
| `datetime_kind(field)` | no | Default reads the Pydantic annotation. | Column type introspection |
| `get_queryset`, `set_queryset_filter` | no | Equality dict. | none |
| `to_dict` (`JsonApiAdapter` only) | yes | Record to dict. | none |

### 2.3 Errors the views depend on

| Error | Raised by | Caught by | Neutral? |
|---|---|---|---|
| `InvalidPrimaryKey` | `PrimaryKeyInfo.parse` | views → 404 | yes |
| `InvalidCursorError` | `decode_cursor`, `_cursor_key` | list view → 400 | yes |
| `StaleRecordError` | adapters | update views → 409 dialog | yes |
| `InlineRowNotOwnedError` | `ensure_inline_rows_owned` | views → 404 | yes |
| `ValueError` (unknown relation, `limit > 200`) | adapters | views | yes |
| `sqlalchemy.exc.IntegrityError` | SQL driver | create/update/popup views → field errors by regex | **no** |
| `sqlalchemy.exc.SQLAlchemyError` | SQL driver | list view → "missing table" banner; palette search; display | **no** |

---

## 3. Capability flags

### 3.1 The declaration

A frozen dataclass in `core/adapters.py`, next to `BaseAdapter` (core stays ORM-free: it is plain data):

```python
@dataclass(frozen=True)
class AdapterCapabilities:
    keyset_pagination: bool = False   # list_paginated honours a cursor without OFFSET
    estimated_count: bool = False     # estimate_row_count() can return a cheap estimate
    relation_filters: bool = True     # FK / reference filters and cascading selects work
    occ: bool = True                  # update(expected_version=...) is a compare-and-set
    bulk_insert: bool = False         # create_many() has a native batch path
    text_search: bool = True          # list(search=...) does substring search
    transactions: bool = False        # atomic() groups several writes
    inlines: bool = True              # inline_child_pks() lists a parent's children

#: What an undeclared (1.x) adapter resolves to. NOT the dataclass defaults: every flag a 1.x
#: adapter could honour through an existing optional hook is True, so nothing it does today is
#: switched off; the runtime fallbacks (KeysetFallbackWarning, NotImplementedError from
#: estimate_row_count) keep deciding per request, exactly as on 1.x.
LEGACY_CAPABILITIES = AdapterCapabilities(
    keyset_pagination=True, estimated_count=True, relation_filters=True, occ=True,
    bulk_insert=False, text_search=True, transactions=False, inlines=True,
)

class BaseAdapter(ABC):
    capabilities: ClassVar[AdapterCapabilities | None] = None
```

**Undeclared adapters.** `capabilities = None` (inherited from `BaseAdapter` itself) means "undeclared":
`capabilities_of(adapter)` returns `LEGACY_CAPABILITIES`, and `capabilities_declared(adapter)` is False. Two rules
make 1.x behaviour hold for them, each enough on its own:

1. **Every capability-driven startup check in §3.3 runs only when `capabilities_declared(adapter)` is True.** An
   undeclared adapter gets no startup warning, no rewritten option and no startup `ValueError`.
2. `LEGACY_CAPABILITIES` is a profile of its own (above), not the dataclass defaults: `keyset_pagination` and
   `estimated_count` are True, so code that reads the resolved flags (templates, docs) also sees today's
   behaviour. A 1.x subclass that overrides `estimate_row_count` keeps its estimated totals, because
   `_estimated_total` (`core/adapters.py:428-445`) keeps calling it; one that does not override it keeps exact
   counts through the same `NotImplementedError` as today.

**Per-class resolution (inheritance).** `capabilities` is a `ClassVar`, so a subclass inherits its parent's
declaration. That is wrong when the subclass changes the method a flag describes: a 1.x subclass of
`SQLAlchemyAdapter` that overrides `list_paginated` with a real keyset query would inherit `keyset_pagination=False`.
`capabilities_of` therefore resolves per class:

- Find the nearest class in `type(adapter).__mro__` whose own `__dict__` holds `capabilities` (the *declaring
  class*). If that is `BaseAdapter`, the adapter is undeclared (rules above).
- For each **method-backed flag**, if the method is defined in a class that comes *before* the declaring class in
  the MRO (a subclass overrode it after the declaration), that flag takes its `LEGACY_CAPABILITIES` value and its
  startup check is skipped. Method-backed flags: `keyset_pagination` → `list_paginated`, `estimated_count` →
  `estimate_row_count`, `occ` → `update`, `bulk_insert` → `create_many`, `transactions` → `atomic`, `inlines` →
  `inline_child_pks`.
- `bulk_insert`, `transactions` and `inlines` are also **checked against the method**: a declared True whose method
  is still `BaseAdapter`'s default resolves False (logged at debug). A flag can say "no" for a method that exists
  (ODMantic `atomic()` on a standalone server), but it cannot claim a method that does not exist, so the flag and
  the implementation cannot drift for these three.

`capabilities_of` is computed once per adapter class and cached, not per request.

Declared profiles:

| Capability | `SQLModelAdapter` | `SQLAlchemyAdapter` | Tortoise (planned) | ODMantic (planned) |
|---|---|---|---|---|
| `keyset_pagination` | True | False (today's fallback) | True: `Q` expansion, verified (A.1.4) | **True for the `_id` sort only** (A.2.4). The `$or` expansion for other sort keys, and how it treats documents where the sort field is `null` or missing, was **not run in the spike**; until st-orm-03 tests it, `list_paginated` serves non-`_id` sorts through the offset fallback with `KeysetFallbackWarning` (§5.4) |
| `estimated_count` | True (PostgreSQL only at runtime) | True (same) | True on PostgreSQL via raw `pg_class` query; SQLite counts exactly | True: `estimated_document_count()`, verified (A.2.6) |
| `relation_filters` | True | True | True (FK equality; `customer__name` joins verified) | **False** across references: ODMantic raises `NotImplementedError("filtering across references is not supported")` (A.2.5). Equality on the reference id stays possible. |
| `occ` | True | True | True: `filter(pk, version).update()` returns the row count, verified for scalar columns (A.1.5); M2M fields need a second step inside a transaction (§6) | True: `find_one_and_update`, verified (A.2.7) |
| `bulk_insert` | False until the import epic adds `create_many` | False | True: `bulk_create` (returns `None`, objects keep `pk=None`, A.1.2) | True: `insert_many` on the collection (A.2.3) |
| `text_search` | True | True | True (`icontains`) | True (escaped case-insensitive `$regex`, a collection scan: §5.3) |
| `transactions` | False (one session per call today) | False | True: `in_transaction()`, verified (A.1.6) | Only on a replica set: a standalone server refuses (A.2.9) |
| `inlines` | True | True | True: `inline_child_pks` = `Child.filter(<fk>_id=parent).values_list("pk")` | True for **reference** children: `inline_child_pks` = `find({<ref field>: parent_id}, {"_id": 1})` on the child collection (`_mongo.py`). Embedded children are never inlines (§4.3). Not run in the spike; st-orm-03 tests it |

`estimated_count` stays a hint: the adapter still sets `estimates_row_count` per call, because PostgreSQL may answer
with an exact count (never analysed) and SQLite always does.

### 3.2 New optional methods behind two flags

Both get a default in `BaseAdapter` so no subclass has to implement them:

| Method | Default | Used by |
|---|---|---|
| `async create_many(rows: list[dict]) -> int` | loops `create()` once per row | import epic (dry-run then insert); when `bulk_insert` is False it shows "row by row" in the import preview |
| `atomic() -> AbstractAsyncContextManager[None]` | a no-op context manager | import epic (all-or-nothing import); when `transactions` is False the import UI offers "stop at first error" only |

Both are called only by the import epic's new code paths; no existing view calls them.

**Behind the routing proxies.** Routing wraps every adapter in up to two delegating proxies (`routing.py:174-181`):
`EventEmittingAdapter` (realtime events) and, outermost, `_AdapterHookWrapper` (plugin
`on_before/after_adapter_call` hooks). Both forward unknown attributes to the inner adapter with `__getattr__`, so
without changes `create_many` and `atomic` would run on the innermost adapter and bypass both. The proxies change
in the same PR that adds the two methods:

- A helper `unwrap_adapter(adapter)` follows the `_ha_inner` chain to the real adapter;
  `has_native_create_many(adapter)` is `type(unwrap_adapter(adapter)).create_many is not BaseAdapter.create_many`.
- `_HOOKED_ADAPTER_METHODS` gains `"create_many": "create_many"`. `_AdapterHookWrapper.create_many(rows)` fires
  `on_before_adapter_call(op="create_many")`, then:
  - **default path** (no native `create_many`): loops `await self.create(row)` on **itself**, the outermost proxy,
    so every row also fires the `op="create"` hook pair and passes through `EventEmittingAdapter.create` (one
    realtime `created` event per row). Through routing, the base default `create_many` is never reached.
  - **native path**: calls the inner `create_many` once. `op="create"` hooks do not fire per row: the backend wrote
    the rows in one call and does not return their keys (Tortoise `bulk_create` returns `None`, A.1.2). Plugins see
    one `op="create_many"` pair with `rows` in the kwargs and the row count as the result.
  - then `on_after_adapter_call(op="create_many")` in a `finally`, as for every hooked method.
- `EventEmittingAdapter.create_many(rows)`: default path → loops its own `create` (per-row events); native path →
  calls the inner `create_many` and schedules one event with a new `RealtimeAction.BULK_CREATED` (`pk=""`; the list
  page reloads on it as on `created`). The enum member is an addition.
- `atomic()`: `_AdapterHookWrapper` forwards it unhooked (it is not a data call). `EventEmittingAdapter.atomic()`
  wraps the inner context manager and **buffers** the events scheduled inside the block: they are flushed when the
  block exits normally and dropped when it raises, so a rolled-back import announces nothing.
- `relation_info()` and `is_attribute_loaded()` (§4.3, §4.4) are read-only and forwarded unhooked, like `pk` and
  `for_model` today.

Required tests (in the PR that adds the methods): build the real routing stack (`create_admin_router` with a
realtime emitter and a hook-observing plugin) over a fake adapter, once with and once without a native
`create_many`, and assert the hook calls and scheduled events of the two bulk-create BDD scenarios; and assert that
events scheduled inside a failing `atomic()` block are dropped.

### 3.3 How views, templates and docs adapt

Every row below is a **startup** check and runs only for a declared adapter (§3.1 rule 1), and only for a flag that
per-class resolution did not reset to its legacy value.

| Capability absent | Where it is read | Behaviour |
|---|---|---|
| `keyset_pagination` | `create_admin_router` | If `options.pagination_mode == "cursor"`, log one warning at startup. `adapter.pagination_mode` is **not** rewritten: `BaseAdapter.list_paginated` keeps serving offset pages with its per-request `KeysetFallbackWarning`, exactly as today, so the rendered page does not change. |
| `estimated_count` | `create_admin_router` | Log one startup warning that `count_estimate_threshold` has no effect, and set `adapter.count_estimate_threshold = None`; totals stay exact; the "≈" label never shows. `preload_threshold` keeps working because `relations.py:128` already treats `NotImplementedError` as "small". |
| `relation_filters` | `build_filter_metadata`, `_declared_cascade_keys` | Relation (fk) filters are not offered in the sidebar; `relation_filters` / `dependent_fields` options that need a cross-relation lookup are rejected at startup with a `ValueError` naming the option, instead of failing per request. Equality on the stored reference id still works. |
| `occ` | `create_admin_router` | `enforce_occ=True` raises `ConcurrencyConfigurationError` at startup ("backend cannot compare-and-set"). |
| `text_search` | list view context | The search box is not rendered and `?q=` is ignored with a debug log; `search_fields` given explicitly raise at startup. |
| `inlines` | `create_admin_router` | A non-empty `options.inlines` raises `ValueError("<Model>: inline <Child> needs an adapter that lists inline children (inline_child_pks)")` at startup, instead of every child edit answering 404 through `InlineRowNotOwnedError`. For declared adapters the same `ValueError` is raised when the child's relation to the parent (from the introspector, §4.3) is not `many_to_one` or `reference`. |
| `bulk_insert`, `transactions` | import / export views (ep-io) | Preview text and options as in §3.2. |

**Stage 1 behaviour change for the built-in adapters, in full:** `SQLAlchemyAdapter` declares
`keyset_pagination=False`, so an admin that sets `pagination_mode="cursor"` on a `SQLAlchemyAdapter` model logs **one
additional startup warning**. Requests behave as today (offset pages, per-request `KeysetFallbackWarning`). No other
check fires for the two SQL profiles.

Templates read one new context key, `capabilities` (the resolved dataclass), only where a control is hidden
(search box, filter sidebar entry, pager mode). The docs page of st-orm-04 renders the table in §3.1 from the same
declarations (a test asserts the docs table matches `capabilities_of` for each built-in adapter, so they cannot
drift).

---

## 4. Schema and relation introspection for non-SQLAlchemy models

### 4.1 Reuse the registry pattern `core/schema.py` already has

`schema_for(model)` already answers "what are this model's fields" through `schema_registry.register(predicate,
builder)`; Pydantic models (ODMantic, Beanie) are their own schema. The seam adds **one** sibling registry for the
facts `schema_for` cannot carry, so `core/` loses its `sa_inspect` calls instead of gaining new ones:

```python
# core/introspection.py (new protocol + registry; ORM-free)
class ModelIntrospector(Protocol):
    def field_metadata(self, model: type) -> dict[str, FieldMeta]: ...   # pk, fk, enum, nullable, max_length
    def relations(self, model: type) -> dict[str, RelationInfo]: ...
    def long_text_fields(self, model: type) -> set[str]: ...            # Text / JSON / TextField
    def file_fields(self, model: type) -> dict[str, FileFieldMeta]: ...
    def search_fields(self, model: type) -> list[str]: ...              # string, non-pk, non-sensitive

introspector_registry.register(predicate, introspector)
def introspector_for(model: type) -> ModelIntrospector | None: ...
```

- `adapters/__init__.py` registers the SQLAlchemy introspector (a move of the code in `core/introspection.py`,
  `core/fields.py:_inspect_orm_field` and `_search.detect_search_columns`; `detect_search_columns` stays importable
  from `hyperadmin.adapters._search` as a re-export, because `tests/unit/adapters/test_search_columns.py:8` and
  `SQLModelAdapter` import it from there). The `core/discovery.py` FK branch does **not** move here: it already holds
  the adapter, so stage 3 switches it to `relations_of(adapter)` like the views (§4.3).
- `get_field_metadata`, `infer_list_display`, `infer_search_fields`, `infer_list_filter` keep their public names and
  signatures and delegate to `introspector_for(model)`; for an SQL model the output is byte-identical (the moved code
  runs unchanged).
- A Tortoise adapter module registers a Tortoise introspector built on `Model._meta`; an ODMantic module one built
  on `__odm_fields__`.

| Fact | SQLAlchemy | Tortoise (verified, A.1.1) | ODMantic (verified, A.2.1) |
|---|---|---|---|
| Fields | `mapper.column_attrs` | `_meta.fields_map` (includes `customer_id` source field and relation names) | `__odm_fields__` + Pydantic `model_fields` |
| Python type | `Mapped[...]` / column type | `field.field_type` (`int`, `Decimal`, `date`, `str`...); enum via `field.enum_type` | Pydantic annotation (`Optional[odmantic.bson._datetime]` for datetimes) |
| Nullable / default | `column.nullable`, `default` | `field.null`, `field.default` | `FieldInfo.is_required()`, default |
| Max length | `String.length` | `field.max_length` (`CharField`, `CharEnumField`) | Pydantic constraints only |
| Primary key | `mapper.primary_key` | `_meta.pk_attr`, `field.generated` | `__primary_field__` (`id`, key `_id`, type `ObjectId`) |
| FK / reference | `column.foreign_keys` | `_meta.fk_fields`, `field.related_model`, `field.source_field` (`customer_id`) | `__references__`, `ODMReference.model` |
| M2M | `relationship(uselist=True, secondary=...)` | `_meta.m2m_fields`, `field.through` | none (lists of ids are plain fields) |
| Embedded | n/a | n/a | `ODMEmbedded.model` (`billing.city` queries work, A.2.4) |
| Long text | `Text`/`JSON` type | `TextField` / `JSONField` | name heuristic only |

**Schema class for forms.** Tortoise models are not Pydantic. `tortoise.contrib.pydantic.pydantic_model_creator`
exists (A.1.7) but nests related models (`customer: <Customer leaf model>`, `tags: list[...]`) and makes `id`
required; the admin form wants flat `customer_id: int`. So the Tortoise adapter registers its own
`schema_registry` builder from `_meta.fields_map`, exactly like `build_sqlalchemy_schema` does for mapped classes
(generated pk optional, `source_field` for FKs, relations excluded, `CharEnumField` as the enum class, `max_length`
carried). ODMantic models are Pydantic already, but a `Reference()` field is typed as the target model; the form
needs an `ObjectId` select. The ODMantic introspector reports it as a relation and the form layer treats it like a
foreign key (same path SQLModel relationships take via `__sqlmodel_relationships__`, generalised to "names in
`introspector_for(model).relations(model)`").

### 4.2 Primary keys

`PrimaryKeyInfo` is already neutral (Pydantic `TypeAdapter` coercion). Per backend only the builder differs:

- Tortoise: `attr=_meta.pk_attr`, `python_type=pk.field_type`, `generated=pk.generated`.
- ODMantic: `attr="id"`, `python_type=odmantic.bson.ObjectId`, `generated=True`. `kind` is `"other"`, so item URLs use
  the existing `hyperadmin_pk` convertor (a 24-hex string needs no escaping), and `parse()` goes through
  `TypeAdapter(ObjectId)`, which accepts the hex string and raises `ValidationError` (→ `InvalidPrimaryKey` → 404)
  for anything else (A.2.2). No new path convertor is needed; the story's "ObjectId path converter" becomes a
  test that proves this.

### 4.3 Relations

```python
@dataclass(frozen=True)
class RelationInfo:
    name: str                       # attribute on the model ("customer", "tags")
    target: type                    # related model class
    kind: Literal["many_to_one", "one_to_many", "many_to_many", "reference", "embedded"]
    local_fields: tuple[str, ...]   # stored key fields on this model ("customer_id"); () for m2m / embedded
    multiple: bool                  # renders as a multi-select

class BaseAdapter:
    def relation_info(self) -> Mapping[str, RelationInfo]: ...

# core/adapters.py, what views and core call (never the method directly)
def relations_of(adapter: Any) -> Mapping[str, RelationInfo]: ...
```

**One source of truth.** `ModelIntrospector.relations(model)` (§4.1) is the canonical answer; the adapter hook only
exists so 1.x adapters that set `inspector` keep working:

- The default `BaseAdapter.relation_info()` returns, in order: the `inspector`-derived relations when
  `getattr(self, "inspector", None)` is set; else `introspector_for(self.model).relations(self.model)`; else `{}`.
- The `inspector` translation and the SQLAlchemy introspector's `relations()` are **one function**,
  `relations_from_mapper(mapper)` in `adapters/introspector.py`, with exactly the attribute access the views use
  today (`relationships`, `local_columns`, `mapper.class_`, `direction.name`, `uselist`). For SQL models both paths
  therefore read the same mapper through the same code: the form layer (`core/fields`, through the introspector)
  and the filter sidebar and views (through the adapter) cannot disagree.
- Non-SQL adapters set no `inspector` and implement **only** the introspector; they do not override
  `relation_info()`.
- `relations_of(adapter)` is what views and `core/discovery.py` call. It calls `adapter.relation_info()` only when
  that attribute resolves (through the routing proxies, `unwrap_adapter`) to a function defined on a `BaseAdapter`
  subclass; anything else (a duck-typed fake with only `inspector`, or a 1.x subclass that happens to have an
  unrelated attribute of that name) falls back to the `inspector` translation. Views therefore never call a
  third-party attribute they did not ask for.

The four test files that fake `inspector` (`test_dependent_select.py`, `test_dynamic_choices_endpoint.py`,
`test_multiselect_binding.py`, `test_select_widget_pipeline.py`) keep passing unchanged through the first branch.
`views/dynamic/relations.py:_source_relation_name` inspects another registered model (the popup's source), so it
calls `introspector_for(source_model).relations(source_model)` directly, not a per-adapter hook.

`embedded` relations are never offered as selects, filters or inlines: the embedded document is edited as nested
fields (a later form story; until then it renders read-only JSON through the existing structured-value preview).

### 4.4 Loaded or not

`list_view._read_path` skips an unloaded relation hop with `InstanceState.unloaded`. New
`BaseAdapter.is_attribute_loaded(obj, attr) -> bool`, default "try `sa_inspect`, else `True`" (today's code, moved
into `core/adapters.py` with a lazy `sqlalchemy` import, the same way `open_session` imports it). The view calls
it through the same guard as `relations_of` (a non-`BaseAdapter` attribute of that name falls back to the default).
Tortoise: a not-prefetched FK is an awaitable `QuerySet` / `ReverseRelation` and must be treated as not loaded;
ODMantic always joins references in `find` (its pipeline is `$match`, `$lookup`, `$unwind` for every reference,
A.2.5), so everything is loaded, except a dangling reference (§6).

---

## 5. Filters, search, ordering and keyset per backend

### 5.1 One compiler per backend

`FilterCondition` (`core/filtering.py`) is already the neutral intermediate form: `field`, `op` in `exact`, `gte`,
`lte`, `in`, `isnull`, `any_of`, a typed `value`. The SQL compiler is `adapters/filtering.build_clauses` (public,
unchanged). Each new backend gets a private sibling with the same signature:

| op | SQLAlchemy (today) | Tortoise | MongoDB (ODMantic query expressions or plain dicts) |
|---|---|---|---|
| `exact` | `col == v` | `Q(**{f: v})` | `{f: {"$eq": v}}` |
| `gte` / `lte` | `col >= v` | `Q(**{f"{f}__gte": v})` | `{f: {"$gte": v}}` |
| `in` | `col.in_(v)` (≤ `MAX_IN_VALUES`) | `Q(**{f"{f}__in": v})` | `{f: {"$in": v}}` |
| `isnull` | `col.is_(None)` / `is_not` | `Q(**{f"{f}__isnull": v})` | `{f: {"$eq": None}}` / `{"$ne": None}` (matches a missing key too; documented) |
| `any_of` | `or_(...)` | `Q(...) \| Q(...)` | `{"$or": [...]}` |

All three bind values as data (A.1.3: Tortoise SQL shows `?` placeholders; A.2.4: query documents carry Python
values). The one new risk is Tortoise's `__` lookup syntax: a field named `customer__name` *is* a join, and
`f"{f}__gte"` with an attacker-chosen `f` could reach any related column. Field names are already whitelisted by
`parse_filter_params` against the admin's declared filters, and the Tortoise compiler additionally refuses any
`field` that is not a key of `_meta.fields_map` or that contains `__`.

### 5.2 Value coercion

`coerce_column_value(mapper, attr, raw)` needs a mapper only to find the Python type. The neutral form is
`coerce_filter_value(python_type, raw)` (already public in `core/filtering.py`) with the type from
`introspector_for(model).field_metadata(...)`. ODMantic adds `ObjectId` for reference ids (via the pk codec).

### 5.3 Search

| Backend | Compilation | Cost |
|---|---|---|
| SQLAlchemy | `contains_clause` → `ILIKE '%q%'` (`LIKE` on SQLite) | sequential scan unless a trigram index exists |
| Tortoise | `Q(f__icontains=q) \| ...`; on SQLite this renders `UPPER(CAST(col AS VARCHAR)) LIKE UPPER(?) ESCAPE '\'` (A.1.3). The PostgreSQL rendering was not run in the spike. | same as SQL |
| MongoDB | `{f: {"$regex": re.escape(q), "$options": "i"}}` OR-ed over the search fields (A.2.4: `.*` is escaped and matches nothing) | an unanchored case-insensitive regex cannot use an index: a collection scan. A `$text` index is word-based, not substring, so it is not a drop-in. The docs say so, and `text_search` stays True (it works, slowly on big collections). |

Sensitive fields are excluded on every backend through the same `effective_sensitive_field_names`.

### 5.4 Ordering and keyset

Ordering is `order_by("-f")` (Tortoise) or `sort=desc(Model.f)` (ODMantic), always with the pk as tie-breaker in
cursor mode. The cursor payload stays `[pk, sort_value]` (`encode_cursor`); only the predicate is per backend:

- SQL: `tuple_(sort, pk) > (k_sort, k_pk)` (today).
- Tortoise: `Q(sort__gt=k) | (Q(sort=k) & Q(pk__gt=k_pk))`, verified to produce the right page (A.1.4).
- MongoDB: on `_id` alone `{"_id": {"$gt": k}}`, verified (A.2.4). With another sort field the intended predicate is
  the same `$or` expansion as Tortoise, `{"$or": [{f: {"$gt": k}}, {f: k, "_id": {"$gt": k_pk}}]}`, but it was
  **not run in the spike**. It also differs from SQL on missing values: `{f: {"$gt": k}}` matches neither `null`
  nor a missing key, and MongoDB sorts both before every other value. The NULL probe therefore cannot be carried
  over unchecked; its MongoDB form would be `find_one({f: None})` (which matches `null` and missing), falling back to
  offset when it finds a document. Until st-orm-03 runs the expansion and the probe against documents where the sort
  field is `null`, missing and set, the ODMantic `list_paginated` uses keyset only for the `_id` sort and serves
  every other sort through the offset fallback with `KeysetFallbackWarning`. Required st-orm-03 test: paging a
  collection in cursor mode sorted by a field that is `null` in some documents and absent in others returns every
  document exactly once.

### 5.5 Eager loading

`load_relations` means `prefetch_related(...)` / `select_related(...)` in Tortoise (both verified, A.1.4); in
ODMantic it is a no-op because `find` always `$lookup`s every reference. An unknown relation name raises
`ValueError` on every backend, as today.

---

## 6. Optimistic concurrency per backend

The contract does not change: `update(pk, data, expected_version=v)` writes only if the stored token equals `v`, bumps
it with `next_version()`, and raises `StaleRecordError(model, pk, expected, current)`, or returns `None` when the row
is gone.

| Backend | Compare-and-set | Distinguish stale from missing | Verified |
|---|---|---|---|
| SQLAlchemy (today) | `UPDATE ... SET version=next WHERE pk=:pk AND version=:expected`; then the rest of the write in the same session | `rowcount == 0` → `session.get(populate_existing=True)` | existing tests |
| Tortoise | Inside `async with in_transaction():` (1) `n = await Model.filter(pk=pk, version=expected).update(**scalar_data, version=next)`, where `scalar_data` holds only scalar columns and FK source fields (`customer_id`); (2) only when `n == 1`, write each M2M field from `data` through its relation manager (`await obj.tags.clear()`, `await obj.tags.add(*targets)`). A lost race (`n == 0`) writes nothing; an M2M failure rolls the scalar write back. M2M fields cannot go into the `UPDATE`: Tortoise refuses them (`FieldError: Field tags is virtual and can not be updated`, `tortoise-orm 1.1.9`, found in review, not in the spike). An update with no M2M field in `data` still runs in the transaction (one statement, so the cost is a `BEGIN`/`COMMIT`) | step (1) returns the affected-row count; `0` → `Model.filter(pk=pk).values_list(version_field)` | A.1.5 covers step (1) on scalar columns only: first writer 1 row, second writer 0 rows, stored version 2. Step (2) was not run in the spike |
| MongoDB | `collection.find_one_and_update({"_id": pk, f: expected}, {"$set": data, ...bump}, return_document=AFTER)` | `None` → `find_one({"_id": pk}, {f: 1})`: `None` = missing, else stale with the current token | A.2.7: first writer gets version 2, second gets `None`; the probe returns `{"version": 2}` |

Notes the adapters must follow, all found in the spike or in the source:

- `before_save` / `after_save` hooks only run for `HyperAdminModel` (a SQLModel); Tortoise and ODMantic models are
  never `HyperAdminModel`, so the Tortoise and MongoDB writes above lose no hook.
- Required st-orm-02 test: an update that changes M2M `tags` together with a scalar field and an
  `expected_version` stores both and bumps the version; the same update with a stale `expected_version` raises
  `StaleRecordError` and leaves both the scalar field and `tags` unchanged.
- ODMantic's `engine.save()` is an upsert that also saves every referenced instance (`_save` recurses into
  `__references__` and calls `update_one(..., upsert=True)`, `engine.py:514-535`). An admin update must therefore not
  use `save()`: it would resurrect a deleted document and write the referenced customer. The adapter writes with
  `find_one_and_update` (no upsert) and re-reads the document (below).
- `Model.model_validate_doc(raw)` on a document that holds a reference id fails (`AttributeError: 'ObjectId' object
  has no attribute 'get'`, A.2.7): ODMantic expects the joined sub-document. `engine.find_one` joins it, but only
  while the referenced document exists (next point), so it is not a safe re-read on its own.
- **Dangling references.** ODMantic's `find` pipeline does use `$unwind` with `preserveNullAndEmptyArrays`
  (`engine.py:222-224`), but the reference field is then missing and parsing the model fails:
  `DocumentParsingError: Referenced document not found for foreign key 'customer'
  [type=odmantic::referenced_document_not_found]` (found in review against `mongo:7`, `odmantic 1.1.0`,
  `motor 3.7.1`, `pymongo 4.20.2`: save a Customer, save an Invoice that references it, delete the Customer, then
  `engine.find(Invoice)`). The spike did not exercise this. Through `engine.find`, one orphaned document fails the
  whole list page, and `engine.find_one` fails the detail page and the post-update re-read of that document.
  Design: list, detail and the post-write re-read go through `_mongo.py`, which runs the same `$match` / `$lookup`
  pipeline on the raw collection and parses each document itself. When a `$lookup` comes back empty, the reference
  is replaced by a `MissingReference(model=Customer, id=ObjectId(...))` placeholder and the instance is built with
  `model_construct` for that document only (the other documents are validated as usual). The display layer renders
  a `MissingReference` as an empty, muted cell with the id in its title; the edit form shows the reference select
  with no selection, so saving requires picking a target. Minimum if st-orm-03 cannot ship the placeholder: catch
  `DocumentParsingError` and raise `AdapterError`, so the page shows the "list failed" banner naming the model
  instead of a 500. Required st-orm-03 tests: a list page and a detail page that hold a document with a dangling
  reference both answer 200 (BDD scenario "a list page with a dangling MongoDB reference still renders").
- `updated_at` as the token in MongoDB: BSON dates have millisecond precision while Python datetimes carry
  microseconds. Not exercised in the spike; the ODMantic story must test `use_updated_at` with a token that went
  through the form, or document `version: int` as the only supported token on MongoDB.

---

## 7. Adapter selection and third-party adapters

### 7.1 Today

`SiteRegistry.register` calls `adapter_registry.find_adapter_for_model(model)`, which walks the model's MRO, then
its metaclass's MRO, and returns the first registered class. `routing.py:155-158` constructs it with the Admin's
`engine` and, when the Admin was given one, its `session_factory`; `for_model` (`core/adapters.py:460-477`)
re-passes both. The Admin's `engine` is **not** always set: demo mode (neither given) builds an SQLite engine, but an
Admin given only `session_factory` keeps `engine=None` (`core/app.py:170-171`). There is no way to hand an adapter any
other connection, so a non-SQL adapter would have to reach for a global. `adapter_registry` is a module-level
singleton (`adapters/registry.py:37`) that holds classes only.

### 7.2 Proposed: backend connections per Admin, under their own keywords

```python
admin = Admin(
    app,
    engine=sql_engine,                                   # HyperAdmin's own tables, as today
    adapter_kwargs={                                     # new, optional
        odmantic.Model: {"client": lambda: app.state.mongo_engine},   # an odmantic AIOEngine
        tortoise.models.Model: {"context": lambda: app.state.tortoise_ctx},
    },
)
```

- **Per Admin, not in the global registry.** `adapter_registry` keeps mapping base classes to adapter classes and
  stays unchanged. Connections live on the `Admin` instance (`Admin(adapter_kwargs=...)`), keyed by a model base
  class and resolved with the same MRO walk as `find_adapter_for_model`. Two `Admin` instances (tests, multi-site
  hosts) can therefore point the same model base at two databases, and tests need no registry cleanup: no new
  global mutable state is added.
- **Lazy handles.** A connection value may be a zero-argument callable. Each non-SQL adapter documents which of its
  keywords accept one and resolves it on first use (first data call), not at construction. A Motor / PyMongo async
  client or a `RegisterTortoise` context created in the app lifespan is therefore available by the first request,
  although `admin.register(...)` runs at import time. Lifespan ordering: `Admin(...)` and `register(...)` at import;
  the lifespan creates the client and stores it (for example on `app.state`); the first request resolves it. A call
  before the lifespan ran raises `AdapterError("<Model>: backend connection not available yet")`.
- **Own keyword names, never `engine` / `session_factory`.** `engine` and `session_factory` keep meaning the Admin's
  SQL connection everywhere. A non-SQL adapter takes its handle under its own keyword: `client=` for the MongoDB
  layer (an `AIOEngine` for ODMantic, documented as such), `context=` for a `TortoiseContext`. `Admin(...)` raises
  `ValueError` when an `adapter_kwargs` entry uses the key `engine` or `session_factory`.
- **What routing passes.** When `adapter_class.requires_sql_session` is True (every existing adapter), routing
  passes today's `engine` / `session_factory` plus the matching `adapter_kwargs` entry, if any. When it is False,
  routing passes **only** the `adapter_kwargs` entry: neither `engine` nor `session_factory` from the Admin. A
  non-SQL adapter on a `session_factory`-only Admin therefore never receives the SQL factory, and its `__init__` can
  be as narrow as `__init__(self, model, *, client)`.
- **`for_model()`.** Routing stores the kwargs it used on the adapter (`adapter.backend_kwargs`, set after
  construction like `count_cache`). `for_model()` re-passes `backend_kwargs` and, only for
  `requires_sql_session=True` classes, `engine` / `session_factory` as today. `for_model` keeps building
  `type(self)`, so a related model on a different backend is not supported (as today).
- **Saved views and other Admin-table readers.** `SavedViewsMixin._saved_views` (`views/dynamic/saved_views.py:28-31`)
  reads the Admin's `engine` / `session_factory` from the mounted admin instead of from the adapter. A grep of
  `src/` and `plugins/*/src` for `adapter.engine` / `adapter.session_factory` / `getattr(self.adapter, "engine"`
  finds no other reader (two comments in `core/discovery.py:141` and `views/dynamic/inline.py:106` already say not to
  do it). Stage 3 adds a test that a `requires_sql_session=False` adapter holds no `engine` and that saved views still
  work for its model.
- Built-in non-SQL adapters register only when their extra is installed, from `hyperadmin/adapters/tortoise.py` and
  `.../odmantic.py`, imported by the user (`import hyperadmin.adapters.tortoise`) or lazily on first registration of
  such a model. `hyperadmin.adapters` itself never imports them, so the base install gains no dependency
  (`CONSTITUTION.md` §6).

### 7.3 Constructor rule

`BaseAdapter.requires_sql_session: ClassVar[bool] = True`. `__init__` calls
`require_engine_or_session_factory` only when it is True, so `OdmanticAdapter(model, client=aio_engine)` and
`TortoiseAdapter(model)` (direct construction in tests and scripts) do not fail with "requires an async SQLAlchemy
engine". Existing subclasses inherit True. A `requires_sql_session=False` adapter's `engine` and `session_factory`
attributes are `None`.

### 7.4 What still needs SQL

`Admin` keeps requiring (or building) an SQL engine for its own tables (auth users, groups and permissions, saved
views, nav pins, OAuth identities, audit). A Tortoise-on-PostgreSQL host can pass the same database URL to both; a
MongoDB-only host runs demo mode's SQLite file, or `auth=None` with no saved views. The st-orm-04 guide states this
plainly. Moving those tables off SQL is out of scope.

### 7.5 How a third party adds a backend

1. Subclass `BaseAdapter`; implement the abstract methods; set `capabilities = AdapterCapabilities(...)` and
   `requires_sql_session = False`.
2. Register a schema builder (if models are not Pydantic) and a `ModelIntrospector` (for FK selects, list defaults,
   relations, relation filters, search defaults). Do not override `relation_info()`; the default reads the
   introspector.
3. `adapter_registry.register(TheirBase, TheirAdapter)` (today's call) and pass the connection per Admin:
   `Admin(..., adapter_kwargs={TheirBase: {"client": ...}})`.
4. Translate backend errors into `UniqueViolation(field=...)` and `AdapterError` (new, in `core/adapters.py`) so the
   views show field errors and the "list failed" banner instead of a 500.

`CONSTITUTION.md` §5 ("no change to `core/` for a new adapter") becomes true after stage 4 below; the stages
themselves are the one-time `core/` change that creates the extension points, which §5 allows ("register through an
extension point").

---

## 8. Staged change plan

Each stage is one PR from `develop`, additive, with the full unit suite unchanged and green. "Moves" means a test file
whose patch targets move with the code; its assertions do not change.

| Stage | Change | Behaviour change for SQL adapters | Tests that move / change |
|---|---|---|---|
| **1. Capabilities** | `AdapterCapabilities`, `LEGACY_CAPABILITIES` (its own profile, §3.1), `capabilities_of()` with per-class resolution, `capabilities_declared()`, `BaseAdapter.capabilities = None`, `requires_sql_session`, `create_many`/`atomic` defaults and their handling in `EventEmittingAdapter` and `_AdapterHookWrapper` (§3.2), `RealtimeAction.BULK_CREATED`. `SQLModelAdapter`/`SQLAlchemyAdapter` declare their profiles. Router runs the startup checks in §3.3 for declared adapters only. | **one:** `SQLAlchemyAdapter` with `pagination_mode="cursor"` logs one additional startup warning; requests unchanged (§3.3). Nothing else | none; new tests for each flag, the legacy profile, per-class resolution (the two BDD scenarios on undeclared and subclassed adapters), the proxies (§3.2) and the inline startup check |
| **2. Errors** | `AdapterError`, `UniqueViolation` in `core/adapters.py`; views catch `(SQLAlchemyError, AdapterError)` and `(IntegrityError, UniqueViolation)`. SQL adapters keep raising SQLAlchemy errors. | none | none |
| **3. Relations + connections** | `RelationInfo`, `BaseAdapter.relation_info()` (default: `inspector`, else the introspector), `relations_of()`, `is_attribute_loaded()`; views (`base.py`, `inline.py`, `list_view.py`) and the FK branch of `core/discovery.py` call `relations_of`; `relations.py:_source_relation_name` calls `introspector_for(source_model)` (registered for SQL models in this stage, as a thin wrapper over `relations_from_mapper`). `Admin(adapter_kwargs=...)`, `adapter.backend_kwargs`, routing and `for_model` rules of §7.2; `saved_views.py` reads the Admin's SQL connection. | none: the default reads the same mapper attributes through the same function; routing passes the same `engine` / `session_factory` to every `requires_sql_session=True` adapter | none: the `inspector` fakes in `test_dependent_select.py`, `test_dynamic_choices_endpoint.py`, `test_multiselect_binding.py`, `test_select_widget_pipeline.py` keep working through the default |
| **4. Introspector registry** | `ModelIntrospector`, `introspector_registry` in `core/introspection.py`; the SQLAlchemy code from `core/introspection.py`, `core/fields.py:_inspect_orm_field` and `_search.detect_search_columns` moves to `adapters/introspector.py` (new), registered in `adapters/__init__.py`; `detect_search_columns` stays importable from `hyperadmin.adapters._search` (re-export). Public functions keep names and signatures and delegate. `core/` then imports no SQLAlchemy for adapter-facing behaviour (guarded by the static test in §10.1). | none: same code, new location | **move (patch strings only):** `test_select_widget_pipeline.py` (6 `patch()` calls on `hyperadmin.core.fields.sa_inspect` / `_HAS_SQLALCHEMY`), `test_core_field_classification.py` (8 `patch()` calls on the same two names, lines 89-157), `test_file_field_classification.py` (1 `patch()` on `core.fields._HAS_FILE_TYPES`). **Unchanged:** `tests/unit/adapters/test_search_columns.py` and `test_search_like.py` import from `hyperadmin.adapters._search`, which keeps both names; `test_introspection.py`, `test_discovery.py`, `test_filter_metadata_cache.py`, `test_json_list_preview.py`, `test_adapters_schema_misannotated.py` import public names only. |
| **5. Tortoise adapter** (st-orm-02) | `adapters/tortoise.py` + introspector + schema builder + filter compiler; extra `tortoise`. | none | new tests only |
| **6. ODMantic adapter** (st-orm-03) | `adapters/odmantic.py` on top of a private `adapters/_mongo.py` (filter/search/keyset/CAS against a PyMongo-compatible collection); extra `odmantic`. | none | new tests only |
| **7. Docs** (st-orm-04) | Support matrix generated from `capabilities_of`, guide, compatibility page. | none | new docs test |

Stage 1–4 total: no existing assertion changes; exactly three test files change `patch()` target strings (listed in
stage 4). No public name is removed or renamed. `public_api_snapshot.txt` already tracks every `BaseAdapter` member,
so it gains `BaseAdapter.capabilities`, `BaseAdapter.relation_info`, `BaseAdapter.is_attribute_loaded`,
`BaseAdapter.create_many`, `BaseAdapter.atomic` and `BaseAdapter.requires_sql_session`, the new `Admin.__init__`
parameter `adapter_kwargs`, plus whichever of the new module-level names (`AdapterCapabilities`,
`LEGACY_CAPABILITIES`, `capabilities_of`, `capabilities_declared`, `relations_of`, `RelationInfo`, `AdapterError`,
`UniqueViolation`) the snapshot generator picks up. Each stage updates the snapshot deliberately in the same PR.

**Semver.** Every change is an addition with a default that reproduces 1.x, so it ships in a minor release. Name
collisions with existing third-party subclasses are handled per hook, not by release notes alone:

- `relation_info` and `is_attribute_loaded` are called by **existing** views from stage 3 on, on every request. They
  carry collision-resistant names (a plain `relations` or `is_loaded` is a plausible attribute on a 1.x adapter),
  and views reach them only through `relations_of()` / the `is_attribute_loaded` guard, which call the hook only
  when it is a function defined on a `BaseAdapter` subclass and otherwise fall back to the `inspector` path (§4.3).
  A 1.x subclass that happens to define either name with another meaning still gets today's behaviour unless its
  method has the new signature and is defined on a `BaseAdapter` subclass; that residual case is listed in the
  release notes.
- `create_many` and `atomic` are called only by the import epic's new code paths. A 1.x subclass that defines
  either with another meaning is affected only when an import runs on it; the release notes list both names, and
  per-class resolution (§3.1) already treats an override as "the subclass's own method".

---

## 9. MongoDB scope: decision for the owner

The plan assumed "ODMantic only". The spike found two facts that change the cost of that choice:

1. **ODMantic 1.1.0 (the latest on PyPI at the time of the spike) does not build models on Python 3.14.** Its
   metaclass reads `namespace["__annotations__"]` (`odmantic/model.py:219`), which Python 3.14 no longer puts in the
   class namespace (annotations are evaluated lazily, PEP 649). Result on 3.14.8: a field with no default is silently
   dropped (`NoDefaults(name: str, total: float)` has only `id`), and a field with a default raises
   `TypeError: field email is defined without type annotation` (A.2.10). On 3.13.0 the same file works. With
   `from __future__ import annotations` in the model module it also works on 3.14.8. HyperAdmin's CI runs 3.14 on
   every pull request and 3.15 on `develop`.
2. **ODMantic is built on Motor, and Motor's own README says it "will be deprecated on May 14th, 2026"** in favour of
   PyMongo's async API (`motor-3.7.1` metadata, line 271). The spike used `motor 3.7.1` with `pymongo 4.20.2`.

Options:

| Option | What users get | Cost / risk |
|---|---|---|
| **A. ODMantic only** (plan) | Pydantic document models, references, embedded models | Blocked on 3.14+ unless users add `from __future__ import annotations`; tied to deprecated Motor; ODMantic forbids filtering across references |
| **B. ODMantic + a raw PyMongo adapter** (no model class) | Any collection, schemaless | No schema → no typed forms, no field types for filters, no list defaults; it needs a user-supplied Pydantic schema per collection, which is a model layer anyway. Low value for an admin |
| **C. Beanie (instead of or after ODMantic)** | Pydantic document models with `Link`, on PyMongo's native async client | `beanie 2.2.0` declares `Requires-Python >=3.10,<3.14` in its metadata, although the spike ran it on 3.14.8 (uv installed it; pip would refuse); filtering across a `Link` works with `fetch_links=True` (A.3) |

**Recommendation.** Keep the owner's ODMantic choice for the first MongoDB adapter, but build it in two layers:
`adapters/_mongo.py` holds everything that talks to a collection (filter, search, keyset, compare-and-set, estimated
count, `insert_many`), all verified against raw collection calls that both ODMantic (`engine.get_collection`) and
Beanie (`get_pymongo_collection`) expose; `adapters/odmantic.py` holds only introspection, (de)serialisation and the
reference join. Ship it with the `odmantic` extra marked `python_version < '3.14'` and a documented
`from __future__ import annotations` workaround for 3.14+, and run its CI job on 3.13. Do not build a raw PyMongo
adapter (option B). File a Beanie binding as a follow-up story only if the owner wants a MongoDB path that does not
depend on Motor; thanks to `_mongo.py` it is mostly an introspector. Reasons: it keeps the owner's choice, isolates
the two upstream risks to one thin file, and leaves the 3.14 question to be revisited when ODMantic ships a release
for it.

The acceptance criterion "the owner has chosen the MongoDB scope" stays open until the owner answers (Open
Questions).

---

## 10. Risks and CI plan

### 10.1 Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| A view still reads the SQL mapper somewhere the inventory missed | medium | A **static** guard, not a runtime patch: modules bind `from sqlalchemy import inspect as sa_inspect` at import time (`core/discovery.py:5`, `core/introspection.py:18`, `views/dynamic/list_view.py:12`), so patching `sqlalchemy.inspect` would not reach the bound names and the guard would pass with a leftover call. Stage 4 adds a unit test that parses (AST) every module under `hyperadmin/core` and `hyperadmin/views` and fails on any `import sqlalchemy…` / `from sqlalchemy… import` / `sqlmodel` import, module-level or inside a function, with two exemptions: imports from `sqlalchemy.exc` (error classes the views catch, §2.3), and an explicit module allowlist for HyperAdmin's own SQL tables and the SQL session helper: `core/adapters.py` (`open_session`, `is_attribute_loaded` default), `core/display.py`, `views/nav_pins.py`, `views/dynamic/saved_views.py`, `views/permissions_matrix.py`. Every other module that imports SQLAlchemy today (`core/discovery.py`, `core/fields.py`, `core/introspection.py`, `core/sensitive.py`, `views/dynamic/list_view.py`, `views/dynamic/relations.py`, and the `sqlalchemy.exc`-only `create.py`, `update.py`, `helpers.py`, `palette_search.py`) must pass. It is paired with a render test: list, detail and form pages for a fake adapter that sets no `inspector` and registers a fake introspector |
| Third-party subclass has an attribute named like a new hook | low | Collision-resistant names (`relation_info`, `is_attribute_loaded`) and the `relations_of` guard for the two hooks existing views call on every request; `create_many` / `atomic` are reached only by new import code paths; release notes list all four (§8 Semver) |
| Tortoise `__` lookups turn a filter field into a join | medium | Compiler refuses `__` and unknown fields (§5.1); a test submits `customer__name__gte` |
| Tortoise 1.x context isolation: an init done in another task is invisible | **verified** | `Tortoise.init()` without `_enable_global_fallback=True` leaves request tasks with `RuntimeError: No TortoiseContext is currently active` (A.1.8). The guide shows `RegisterTortoise` (which enables the fallback) or a `TortoiseContext` passed to the adapter as `context=` through `Admin(adapter_kwargs=...)` (a lazy callable when the context is created in the lifespan, §7.2) |
| ODMantic dangling references fail parsing | **found in review** | `DocumentParsingError` on `find` / `find_one` (§6); the adapter reads through `_mongo.py` with a `MissingReference` placeholder; required list and detail tests in st-orm-03 |
| Tortoise M2M in the compare-and-set `UPDATE` | **found in review** | `FieldError: Field tags is virtual` (§6); M2M written after the CAS inside `in_transaction()`; required st-orm-02 test |
| MongoDB keyset on non-`_id` sorts with `null` / missing values | unverified | Offset fallback for non-`_id` sorts until st-orm-03 runs the `$or` expansion and the probe (§5.4) |
| Tortoise test processes hang on exit with SQLite | **verified** | A script that does not call `Tortoise.close_connections()` hangs at exit with `aiosqlite 0.22` (its worker thread is no longer a daemon; the same reason `pyproject.toml` pins `sqlalchemy>=2.0.46`). Fixtures must close connections |
| MongoDB substring search scans the collection | certain on large collections | Documented; the capability stays True; the benchmark epic measures it |
| ODMantic on Python 3.14+ | **verified** | §9 |
| BSON millisecond dates vs microsecond OCC tokens | unverified | ODMantic story tests `updated_at` tokens or documents `version` only (§6) |
| MongoDB transactions need a replica set | **verified** | `transactions` capability False on a standalone server; CI runs a single-node replica set if the import epic needs `atomic()` |
| ODMantic `save()` upserts and cascades into references | **verified from source** | Adapter writes with `find_one_and_update` / `insert_one` (§6) |
| Count cache keys assume hashable filter values; `ObjectId` is hashable | low | Covered by an ODMantic adapter test |

### 10.2 CI plan

Two new jobs in `.github/workflows/ci.yml`. **Workflow edits need the owner:** the bot token has no `workflow`
scope, so st-orm-02 and st-orm-03 ship the job definitions as a snippet in the PR description and the owner applies
them.

```yaml
  test-tortoise:
    runs-on: ubuntu-latest
    services:
      postgres:
        image: postgres:17
        env: { POSTGRES_PASSWORD: postgres, POSTGRES_DB: hyperadmin_test }
        ports: ["5432:5432"]
        options: >-
          --health-cmd "pg_isready -U postgres" --health-interval 5s --health-retries 10
    env:
      TORTOISE_TEST_DB: postgres://postgres:postgres@localhost:5432/hyperadmin_test
    steps: # checkout, setup-uv, uv sync --extra tortoise --extra dev
      - run: uv run pytest tests/unit/adapters/tortoise -m "not slow"

  test-odmantic:
    runs-on: ubuntu-latest
    env: { UV_PYTHON: "3.13" }       # ODMantic 1.1.0 does not build models on 3.14 (§9)
    services:
      mongo:
        image: mongo:7
        ports: ["27017:27017"]
        options: >-
          --health-cmd "mongosh --quiet --eval 'db.runCommand({ping:1})'" --health-interval 5s --health-retries 10
    env:
      MONGO_TEST_URL: mongodb://localhost:27017
    steps: # checkout, setup-uv, uv sync --extra odmantic --extra dev
      - run: uv run pytest tests/unit/adapters/odmantic
```

- The tests skip (not fail) when `TORTOISE_TEST_DB` / `MONGO_TEST_URL` are unset, so `poe test` on a laptop stays
  green; the Tortoise tests also run on SQLite in the normal matrix so `poe test:cov-diff` covers the adapter.
  Coverage of the Mongo-only lines comes from the `test-odmantic` job; Codecov merges both uploads.
- A replica-set Mongo (`--replSet rs0` plus `rs.initiate()`) is needed only for `atomic()`; add it when the import
  epic uses transactions. Not verified in the spike.
- `poe deps:bump` gains the two extras in its 3.11 / 3.14 / 3.15 combos, except `odmantic` on 3.14+ (marker).

---

## Design summary

### Architecture

```
views/  ──►  core/adapters.py  (BaseAdapter, AdapterCapabilities, RelationInfo, AdapterError, UniqueViolation)
   │         core/introspection.py (ModelIntrospector registry)   core/schema.py (schema registry)
   │                 ▲ registers                                         ▲ registers
   └──►  adapters/  sqlmodel.py, sqlalchemy.py, introspector.py (SQL)   │
                    tortoise.py  [extra]  ── Tortoise introspector + schema builder
                    _mongo.py + odmantic.py  [extra]  ── ODMantic introspector
```

### Data Model Changes

No data model changes.

### API / Protocol Changes

All additive (listed in §8): `AdapterCapabilities`, `LEGACY_CAPABILITIES`, `capabilities_of`,
`capabilities_declared`, `relations_of`, `RelationInfo`, `AdapterError`, `UniqueViolation`, `ModelIntrospector`,
`introspector_registry`, `introspector_for`, `RealtimeAction.BULK_CREATED`; on `BaseAdapter`: `capabilities`,
`requires_sql_session`, `relation_info()`, `is_attribute_loaded()`, `create_many()`, `atomic()`, and the
router-set `backend_kwargs` attribute; `_HOOKED_ADAPTER_METHODS` gains `create_many`. `AdapterRegistry` is
unchanged.

### Configuration Changes

One new optional `Admin()` parameter, `adapter_kwargs: Mapping[type, Mapping[str, Any]] | None = None`: backend
connections per model base class, values may be zero-argument callables resolved on first use (§7.2). No new
`AdminOptions` field. New package extras: `tortoise`, `odmantic`.

## Edge Cases & Error Handling

| Case | Handling |
|---|---|
| Undeclared capabilities (1.x subclass) | `LEGACY_CAPABILITIES` (its own profile, keyset and estimate True) and no startup check: identical behaviour to 1.x, including estimated totals from an overridden `estimate_row_count` |
| Subclass of a declared adapter overrides a flag's method without redeclaring | That flag resolves to its legacy value and its startup check is skipped (§3.1) |
| `enforce_occ=True` on a backend with `occ=False` | `ConcurrencyConfigurationError` at startup |
| `pagination_mode="cursor"` on a backend without keyset | One startup warning, offset pages through the per-request fallback (declared adapters only) |
| `inlines` on an adapter that cannot list inline children | `ValueError` at startup naming the model and the inline (declared adapters only) |
| `ReportView` on a model that is not SQLAlchemy-mapped | `ValueError` when the reports plugin mounts (§1.4) |
| Backend handle created in the app lifespan | Passed as a zero-argument callable, resolved on first use; a call before the lifespan ran raises `AdapterError` (§7.2) |
| `adapter_kwargs` entry with key `engine` or `session_factory` | `ValueError` from `Admin(...)` |
| Relation filter option on a backend with `relation_filters=False` | `ValueError` at startup naming the option |
| Malformed `ObjectId` in a URL | `InvalidPrimaryKey` → 404 (TypeAdapter raises `ValidationError`) |
| Unique index violation (Tortoise `IntegrityError`, ODMantic `DuplicateKeyError`) | adapter raises `UniqueViolation(field)` → field error |
| Filter field with `__` on Tortoise | refused by the compiler (`ValueError` → 400) |
| Reference to a deleted document (MongoDB) | ODMantic's own `find` / `find_one` raise `DocumentParsingError` ("Referenced document not found for foreign key", found in review, not in the spike), which would fail the whole list page. The adapter reads through `_mongo.py` and substitutes a `MissingReference` placeholder; the cell renders empty and muted. Minimum fallback: `AdapterError` → "list failed" banner. Required st-orm-03 list and detail tests (§6) |
| `create` with a reference given as an id (ODMantic) | adapter loads the referenced instance first (ODMantic `Reference()` needs an instance), or writes the raw document with `insert_one`; st-orm-03 picks one and tests it |
| `isnull` on MongoDB | matches null and missing keys (documented difference) |

## Migration & Backward Compatibility

No migration required. Every addition has a default that reproduces 1.x; `SQLModelAdapter` and
`SQLAlchemyAdapter` keep their statements, errors and public signatures; `public_api_snapshot.txt` only gains lines.
The one observable difference is a log line: an additional startup warning for `SQLAlchemyAdapter` models in cursor
mode (§3.3). Undeclared third-party adapters run no capability startup check at all.

## Open Questions

- [ ] **Owner:** MongoDB scope (§9): ODMantic only as recommended (with the `< 3.14` marker and the
      `from __future__ import annotations` workaround), or also a Beanie binding, or Beanie instead.
- [ ] **Owner:** apply the two CI jobs in §10.2 when st-orm-02 / st-orm-03 open (the bot cannot edit workflows).
- [ ] Should `relation_filters=False` also hide equality filters on the stored reference id, or keep them (current
      proposal: keep them, they are plain field filters)?
- [ ] Is a startup `ValueError` for `search_fields` on a `text_search=False` backend too strict for a 1.x subclass
      that declares capabilities later? (Proposal: yes, only declared adapters reach this check.)
- [ ] ODMantic dangling references (§6): ship the `MissingReference` placeholder in st-orm-03, or only the
      `AdapterError` banner first? (Proposal: the placeholder; one orphan should not hide a collection.)

## Decision Log

| Decision | Rationale | Alternatives considered |
|---|---|---|
| Grow `BaseAdapter` with optional hooks (this design) | One base class keeps one contract for views, proxies, docs and the public API snapshot; every addition has a default, so 1.x subclasses keep working; the widened surface is contained by collision-resistant names, the `relations_of` guard and per-class capability resolution | (a) and (b) below |
| (a) Rejected: a parallel base class or mixin for non-SQL backends, leaving `BaseAdapter` untouched | — | The views, `core/discovery`, routing, both proxies and `for_model` type against and call `BaseAdapter`. A parallel base would need every one of those call sites to branch on the base (or a shared protocol that is `BaseAdapter` again under another name), and the two built-in SQL adapters would still need the same seams (relations, errors, capabilities) for the views to stop reading the mapper. It also forks the contract third parties implement, so a 1.x adapter could not adopt one hook without switching bases |
| (b) Rejected as the only mechanism: narrow per-feature protocols (`Relational`, `KeysetPageable`, `BulkWritable`, `Transactional`) detected with `isinstance` / `hasattr` | Adopted **in part**: method-backed flags are checked against the method (a declared True for `bulk_insert`, `transactions`, `inlines` resolves False when the method is the base default, and an override below the declaring class resets the flag to legacy, §3.1), so flag and method cannot drift | Presence alone cannot carry the facts the views need: every subclass already *has* `list_paginated` and `estimate_row_count` through `BaseAdapter`; some support is conditional at runtime (MongoDB transactions only on a replica set, estimates only on PostgreSQL); some capabilities have no method at all (`relation_filters` across references, `text_search`). `hasattr` detection is also exactly what turns a same-named third-party attribute into a false positive |
| Capabilities as a frozen dataclass; `None` resolves to `LEGACY_CAPABILITIES`, its own profile, and skips every startup check | Additive, readable in templates and docs; 1.x adapters keep their runtime fallbacks (`KeysetFallbackWarning`, `NotImplementedError`) and their overridden `estimate_row_count` | Legacy = the dataclass defaults (rejected: switches off estimated totals for 1.x adapters that override `estimate_row_count`); boolean class attributes on `BaseAdapter` (clutters the public surface, 8 snapshot lines); a `supports(name)` method (stringly typed) |
| Keep `AsyncSessionLike` / `SessionFactory` untouched | Documented public names since the session-factory change (CHANGELOG), used by auth services; non-SQL adapters simply never call `_session()` | A backend-neutral `Connection` protocol (breaking, no gain) |
| Introspector `relations(model)` is canonical; `BaseAdapter.relation_info()` defaults to `inspector`, else the introspector, both through `relations_from_mapper` | One implementation per backend; 1.x adapters and test fakes that set `inspector` keep working; non-SQL adapters implement the introspector only | Two independent sources (adapter hook and introspector, rejected: a backend would implement relations twice and they could drift); require every adapter to implement the hook (breaking) |
| Hook names `relation_info` / `is_attribute_loaded`, called through `relations_of` | Existing views call them on every request, so a collision with a 1.x attribute named `relations` / `is_loaded` would break pages in a minor release | Plain `relations()` / `is_loaded()` with a release-note warning (rejected) |
| Introspector registry beside `schema_registry` | Same pattern already accepted in `core/schema.py`; removes `sa_inspect` from `core/` | Put introspection methods on `BaseAdapter` (but `core/fields` and `core/introspection` only see the model class) |
| Backend connections per Admin (`Admin(adapter_kwargs=...)`), under their own keywords, values optionally lazy | Two Admins can use two databases; no new global state, so tests need no registry cleanup; lifespan-created clients work through a callable; `engine` / `session_factory` keep meaning the Admin's SQL connection, so saved views and auth never receive a non-SQL handle | Kwargs on the global `adapter_registry.register(...)` (rejected: one connection per base class per process, a client created in the lifespan is not available at import, and tests must reset global state); per-model `admin.register(..., adapter_kwargs=...)` (repetitive for a backend with many models; can be added later on top); reusing the `engine` keyword for a non-SQL handle (rejected: saved views and `for_model` read `adapter.engine` as SQL) |
| Tortoise OCC: compare-and-set `UPDATE` with scalar and FK columns, M2M afterwards through the relation manager, both inside `in_transaction()` | Tortoise refuses M2M fields in `.update()` (`FieldError`, found in review), so a single statement cannot carry a form that edits a multi-select; the transaction keeps the two steps atomic | One `UPDATE ... WHERE version=` with all columns (rejected: fails as soon as `data` holds an M2M field) |
| Mongo OCC with `find_one_and_update`, never `engine.save()` | `save()` upserts and cascades into references (source) | `update_one` + re-read (two round trips, same semantics) |
| Mongo query layer separate from ODMantic | Isolates ODMantic's 3.14 and Motor risks; makes a Beanie binding cheap | One `odmantic.py` file (simpler, but couples everything to ODMantic) |

---

## Appendix A: Spike evidence

Run on 2026-12-01 in a scratch directory outside the repository with its own `uv` environment (deleted afterwards),
then re-run once more before this document was committed: every result below reproduced (only generated ids,
timestamps and SELECT column order differed).
Versions: `tortoise-orm 1.1.9`, `pypika-tortoise 0.6.5`, `aiosqlite 0.22.1`, `odmantic 1.1.0`, `motor 3.7.1`,
`pymongo 4.20.2`, `beanie 2.2.0`, `pydantic 2.14.4`. Tortoise ran on CPython 3.14.8 against in-memory SQLite (not
PostgreSQL). ODMantic ran on CPython 3.13.0 (see A.2.10 for 3.14) against a throwaway `mongo:7` container
(`mongod v7.0.48`, standalone, no replica set). Beanie ran on 3.14.8 against the same container.

### A.1 Tortoise ORM

Models used:

```python
class Customer(Model):
    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=100)
    email = fields.CharField(max_length=200, null=True)

class Invoice(Model):
    id = fields.IntField(primary_key=True)
    number = fields.CharField(max_length=20, unique=True)
    total = fields.DecimalField(max_digits=10, decimal_places=2)
    paid = fields.BooleanField(default=False)
    issued = fields.DateField(null=True)
    status = fields.CharEnumField(Status, default=Status.DRAFT)
    notes = fields.TextField(null=True)
    version = fields.IntField(default=1)
    customer = fields.ForeignKeyField("models.Customer", related_name="invoices")
    tags = fields.ManyToManyField("models.Tag", related_name="invoices")
```

**A.1.1 Introspection (fields, FK, M2M, choices).** `Invoice._meta` gave `pk_attr='id'`,
`fk_fields={'customer'}`, `m2m_fields={'tags'}`, `Customer._meta.backward_fk_fields={'invoices'}`, and per field in
`fields_map`: `type(field).__name__`, `field.field_type`, `null`, `pk`, `generated`, `default`, `max_length`:

```
id        IntField                 int      null=False pk=True  generated=True
number    CharField                str      max_length=20
total     DecimalField             Decimal
issued    DateField                date     null=True
status    CharEnumFieldInstance    str      max_length=5 enum_type=<enum 'Status'> default=Status.DRAFT
customer  ForeignKeyFieldInstance  int      related_model=Customer source_field='customer_id'
tags      ManyToManyFieldInstance  ManyToManyRelation related_model=Tag through='invoice_tag'
customer_id IntField               int
```

`Invoice.describe()` also returns `data_fields`, `fk_fields` (`raw_field='customer_id'`, `python_type='models.Customer'`)
and `m2m_fields`. Choices come from `enum_type`.

**A.1.2 create / bulk_create.** `await Invoice.bulk_create(rows, batch_size=20)` inserted 50 rows and **returned
`None`**; the in-memory objects kept `pk=None`. An importer must not rely on returned objects or keys.

**A.1.3 filter / order / limit / offset / count, bound parameters.**

```python
qs = (Invoice.filter(Q(total__gte=Decimal("100")) & Q(total__lte=Decimal("300")))
      .filter(status__in=[Status.DRAFT, Status.PAID])
      .filter(Q(number__icontains="inv-00") | Q(notes__icontains="x"))
      .filter(issued__isnull=True)
      .filter(customer__name="Acme"))
await qs.order_by("-total", "id").offset(2).limit(3)   # INV-0025, INV-0023, INV-0021
await qs.count()                                       # 10
```

Generated SQL (SQLite): `... LEFT OUTER JOIN "customer" ... WHERE CAST("invoice"."total" AS NUMERIC)>=? AND ... IN (?,?)
AND (UPPER(CAST("invoice"."number" AS VARCHAR)) LIKE UPPER(?) ESCAPE '\' OR ...) AND "invoice"."issued" IS NULL ...`.
`Invoice.filter(number__icontains="x' OR '1'='1").count()` returned 0 with the value bound as `?`.

**A.1.4 Keyset and eager loading.**

```python
ks = Invoice.filter(Q(total__lt=Decimal("250")) | (Q(total=Decimal("250")) & Q(id__lt=25)))
await ks.order_by("-total", "-id").limit(3)    # ids 24, 23, 22
```

SQL: `WHERE CAST("total" AS NUMERIC)<? OR (CAST("total" AS NUMERIC)=? AND "id"<?) ORDER BY ... DESC,"id" DESC LIMIT ?`.
`prefetch_related("customer", "tags")` and `select_related("customer")` both returned loaded relations.

**A.1.5 OCC compare-and-set.**

```python
n1 = await Invoice.filter(id=inv.id, version=1).update(version=F("version") + 1, notes="first")
n2 = await Invoice.filter(id=inv.id, version=1).update(version=F("version") + 1, notes="second")
# n1 == 1, n2 == 0, stored version == 2, notes == "first"
```

Scalar columns only. An `.update()` that includes the M2M field `tags` was not run in the spike; review found that
`tortoise-orm 1.1.9` refuses it (`FieldError: Field tags is virtual and can not be updated`), which §6 accounts for.

**A.1.6 Transactions.** A row created inside `async with in_transaction() as conn:` that then raised was absent
afterwards; a row in a transaction that exited normally was present.

**A.1.7 Pydantic schema.** `pydantic_model_creator(Invoice, exclude_readonly=False)` produced `customer` as a nested
leaf model and `tags` as a list of nested models, `id` required; with `exclude_readonly=True` it gave
`customer_id, issued, notes, number, paid, status, total, version`.

**A.1.8 Context isolation.** `Tortoise.init()` returns a `TortoiseContext`. Initialising inside one task and
querying from another:

```
fallback=False: RuntimeError: No TortoiseContext is currently active. Use 'async with TortoiseContext() as ctx:' ...
fallback=True:  count = 0
```

**A.1.9 Estimate.** Tortoise has no planner-estimate API; `connections.get("default").execute_query_dict(...)` runs
raw SQL (`SqliteClient`, `capabilities.dialect == "sqlite"`). The `pg_class.reltuples` query was not run (no
PostgreSQL in the spike).

### A.2 ODMantic

Models used:

```python
class Address(EmbeddedModel):
    street: str
    city: str

class Customer(Model):
    name: str
    email: str | None = None
    model_config = {"collection": "customer"}

class Invoice(Model):
    number: str = Field(unique=True)
    total: float
    paid: bool = False
    issued: datetime | None = None
    status: Status = Status.DRAFT
    version: int = 1
    billing: Address
    customer: Customer = Reference()
    tags: list[str] = []
```

**A.2.1 Introspection.** `Invoice.__primary_field__ == "id"` (key `_id`), `__collection__ == "invoice"`,
`__references__ == ("customer",)`; `__odm_fields__` gives `ODMField` per scalar, `ODMEmbedded` for `billing`
(`.model` = `Address`) and `ODMReference` for `customer` (`.model` = `Customer`). Pydantic `model_fields` give the
annotations and `is_required()` (`issued` is `Optional[odmantic.bson._datetime]`, `id` is `odmantic.bson.ObjectId`).

**A.2.2 ObjectId.** `TypeAdapter(odmantic.bson.ObjectId).validate_python("65f1c0ffee0000000000abcd")` returns an
`ObjectId`; `"not-an-id"` raises `ValidationError`. `odmantic.bson.ObjectId` is not the same class as
`bson.ObjectId`.

**A.2.3 Writes.** `engine.save_all(50 invoices)` returned 50 instances with `ObjectId` ids.
`engine.get_collection(Invoice).insert_many([m.model_dump_doc() ...])` inserted 3 documents with keys
`_id, billing, customer, issued, number, paid, status, tags, total, version` (reference stored as an id).

**A.2.4 find with query / sort / skip / limit, count.**

```python
q = and_(gte(Invoice.total, 100), lte(Invoice.total, 300),
         in_(Invoice.status, [Status.DRAFT, Status.PAID]),
         or_(match(Invoice.number, re.compile(re.escape("inv-00"), re.IGNORECASE)),
             Invoice.billing.city == "Utrecht"),
         Invoice.issued == None,
         Invoice.customer == acme.id)
await engine.find(Invoice, q, sort=(desc(Invoice.total), desc(Invoice.id)), skip=2, limit=3)
# INV-0025, INV-0023, INV-0021 with customer.name == "Acme"
await engine.count(Invoice, q)   # 10
```

The query is a plain document (`QueryExpression` subclasses `dict`, `odmantic/query.py:9`): `{'$and': ({'total': {'$gte': 100}}, ..., {'billing.city': {'$eq': 'Utrecht'}},
{'customer': {'$eq': ObjectId(...)}})}`. An escaped `.*` search matched 0 documents. Keyset on `_id`:
`engine.find(Invoice, Invoice.id > last.id, sort=asc(Invoice.id), limit=2)` returned the next two ids in order.

**A.2.5 References.** The `find` pipeline is `$match`, `$lookup`, `$unwind` (every reference joined).
`engine.count(Invoice, Invoice.customer.name == "Acme")` raised `NotImplementedError: filtering across references is
not supported`.

**A.2.6 Estimated count.** `collection.estimated_document_count()` returned 53, equal to `engine.count(Invoice)`.

**A.2.7 Compare-and-set.**

```python
coll = engine.get_collection(Invoice)
doc1 = await coll.find_one_and_update({"_id": pk, "version": 1},
                                      {"$set": {"total": 999.0}, "$inc": {"version": 1}},
                                      return_document=ReturnDocument.AFTER)   # version 2, total 999.0
doc2 = await coll.find_one_and_update({"_id": pk, "version": 1}, {...},
                                      return_document=ReturnDocument.AFTER)   # None
await coll.find_one({"_id": pk}, {"version": 1})                              # {'_id': ..., 'version': 2}
```

`Invoice.model_validate_doc(doc1)` raised `AttributeError: 'ObjectId' object has no attribute 'get'`;
`engine.find_one(Invoice, Invoice.id == pk)` returned version 2 with the customer joined.

**A.2.8 Update and delete.** `model_update({"total": 42.0})` then `engine.save()` stored 42.0 (source: `$set` of
modified fields with `upsert=True`, cascading into references). `engine.delete(instance)` removed the document.

**A.2.9 Transactions.** `async with engine.transaction()` on the standalone server raised `OperationFailure:
Transaction numbers are only allowed on a replica set member or mongos`.

**A.2.10 Python 3.14.** The same model file on CPython 3.14.8:

```
class NoDefaults(Model): name: str; total: float      -> __odm_fields__ == ['id']
class WithDefault(Model): name: str; email: str | None = None
                                                      -> TypeError: field email is defined without type annotation
```

On 3.13.0 both classes get all their fields. With `from __future__ import annotations` at the top of the module,
3.14.8 gives `['id', 'name', 'total']` and `['email', 'id', 'name']`. `motor-3.7.1` metadata: "Motor will be
deprecated on May 14th, 2026, one year after the production release of the PyMongo Async driver."

### A.3 Beanie (for §9 only)

`beanie 2.2.0` on 3.14.8 with `pymongo.AsyncMongoClient`: `Invoice(Document)` with `customer: Link[Customer]` built
all fields; `Invoice.find(Invoice.total >= 30, fetch_links=True).sort(-Invoice.total).skip(1).limit(2)` returned the
expected rows with the customer loaded; `count()` returned 8; `Invoice.find(Invoice.customer.name == "Acme",
fetch_links=True).count()` returned 10 (filter across a link works); `find_one_and_update` on
`Invoice.get_pymongo_collection()` behaved as in A.2.7 (first writer version 2, second `None`). Its metadata
declares `Requires-Python: >=3.10,<3.14`.
