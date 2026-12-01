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
- A staged change plan with zero behaviour change for `SQLModelAdapter`, `SQLAlchemyAdapter` and any
  third-party `BaseAdapter` subclass written against 1.x (§8).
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
  And   the list is served with page numbers

Scenario: a uniqueness violation on a non-SQL backend becomes a field error
  Given an adapter that raises UniqueViolation(field="number") on create
  When  the create form is submitted with a duplicate number
  Then  the form is re-rendered with "Number already exists." under the field

Scenario: a third party registers a backend with its connection
  Given adapter_registry.register(DocumentBase, MyDocAdapter, client=client)
  When  a DocumentBase model is registered with the admin
  Then  its adapter is constructed with client=client
  And   for_model() carries client=client to related-model adapters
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
| `core/adapters.py:553-603` | `ensure_inline_rows_owned`, `inline_child_pks` | Neutral, but "child FK column equals parent pk" assumes a foreign-key column on the child. In MongoDB a child either holds a reference id (same model) or is embedded (no own pk). | Relation kind `embedded` excluded from inlines (§4.3) |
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
| `adapters/registry.py:10-37` | `AdapterRegistry.find_adapter_for_model` | Walks the model MRO **and the metaclass MRO** (for `DeclarativeMeta`). Neutral by design; stores a class only, no connection. | `register(..., **adapter_kwargs)` (§7) |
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
| `core/discovery.py:5, 123-136` | `build_filter_metadata` (FK branch) | `sa_inspect(model).relationships`, `rel.mapper.class_`, `fk_col.foreign_keys`, `r.local_columns`. Builds relation filters. | `BaseAdapter.relations()` + capability `relation_filters` |
| `core/sensitive.py:94-102` | `sensitive_field_names` | Adds `sa_inspect(model).columns` keys (columns not exposed as Pydantic fields). Wrapped in `try/except`, so harmless for other backends. | `ModelIntrospector.field_names` (optional) |
| `core/concurrency.py:53-58` | `_field_names` | Adds `model.__table__.columns`. `getattr(..., None)` guarded, so harmless. | No change needed |
| `core/display.py:7-8, 130, 146` | `get_display_name` | Stops the `__str__` MRO walk at `SQLModel`; catches `SQLAlchemyError` from a lazy load on a closed session. Harmless for other backends; ODMantic/Beanie models subclass `BaseModel`, which is already in the stop list. | No change needed |
| `core/registry.py:5, 97` | `SiteRegistry.register` | Imports `hyperadmin.adapters.registry` (a `core` → `adapters` import the constitution forbids; pre-existing). | Noted; not changed by this work |
| `views/dynamic/base.py:282-292` | `_fk_to_relation` | `adapter.inspector.relationships`, `rel.local_columns`. | `BaseAdapter.relations()` |
| `views/dynamic/base.py:321-329` | `_relation_targets` | `adapter.inspector.relationships`, `rel.mapper.class_`. | Same |
| `views/dynamic/inline.py:80-93` | `_many_to_one_targets` | `rel.direction.name == "MANYTOONE"`, `rel.local_columns`. | Same |
| `views/dynamic/relations.py:475-489` | `_source_relation_name` | `sa_inspect(source_model)`, `NoInspectionAvailable`. | Same |
| `views/dynamic/list_view.py:12-14, 66-67` | `_read_path` | `sa_inspect(value)`, `InstanceState.unloaded`: skips a relation hop the query did not load (avoids a lazy load on a closed session). | `BaseAdapter.is_loaded(obj, attr)` (§4.4) |
| `views/dynamic/list_view.py:527` | list handler | `except SQLAlchemyError` → "missing table" banner via `_is_missing_table_error`. | `AdapterError` family (§2.3) |
| `views/dynamic/helpers.py:10, 59-61, 83-100` | `_is_missing_table_error`, `_integrity_error_to_field_errors` | Regexes over SQLite / PostgreSQL error text. | `UniqueViolation` (§2.3) |
| `views/dynamic/create.py:169`, `update.py:262, 298`, `relations.py:416` | create / update / popup create | `except IntegrityError`. | Same |
| `views/dynamic/palette_search.py:67`, `saved_views.py:92`, `views/nav_pins.py:52-139` | palette record search, saved views, nav pins | `except SQLAlchemyError`. Saved views and nav pins are HyperAdmin's own SQL tables (stay SQL); palette search lists any registered model. | Palette: `AdapterError`; the other two unchanged |
| `views/forms.py:145` | `PydanticForm` | `__sqlmodel_relationships__` hides relationship attributes from the form. Neutral for others (attribute absent). | `relations()` names hidden too (§4.3) |
| `routing.py:12, 117, 423` | `create_admin_router` | Annotated `type[SQLModel]`; behaviour is neutral. | Annotation widened to `type` (no runtime change) |

**Count.** 11 modules outside `adapters/` reach into SQLAlchemy for adapter-facing behaviour (the auth, permissions,
saved-views and nav-pins modules also import it, for HyperAdmin's own tables, which stay SQL). Every one of them
has a single seam below.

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

class BaseAdapter(ABC):
    capabilities: ClassVar[AdapterCapabilities | None] = None
```

`capabilities = None` means "undeclared": `capabilities_of(adapter)` then returns `LEGACY_CAPABILITIES`, the
profile that reproduces 1.x behaviour exactly (it is the dataclass defaults above: everything the views do today
stays on; keyset and estimate already degrade through `KeysetFallbackWarning` and `NotImplementedError`). A
third-party subclass that never heard of capabilities therefore sees no change.

Declared profiles:

| Capability | `SQLModelAdapter` | `SQLAlchemyAdapter` | Tortoise (planned) | ODMantic (planned) |
|---|---|---|---|---|
| `keyset_pagination` | True | False (today's fallback) | True: `Q` expansion, verified (A.1.4) | True on `_id`; on other sorts via `$or` expansion (A.2.4) |
| `estimated_count` | True (PostgreSQL only at runtime) | True (same) | True on PostgreSQL via raw `pg_class` query; SQLite counts exactly | True: `estimated_document_count()`, verified (A.2.6) |
| `relation_filters` | True | True | True (FK equality; `customer__name` joins verified) | **False** across references: ODMantic raises `NotImplementedError("filtering across references is not supported")` (A.2.5). Equality on the reference id stays possible. |
| `occ` | True | True | True: `filter(pk, version).update()` returns the row count, verified (A.1.5) | True: `find_one_and_update`, verified (A.2.7) |
| `bulk_insert` | False until the import epic adds `create_many` | False | True: `bulk_create` (returns `None`, objects keep `pk=None`, A.1.2) | True: `insert_many` on the collection (A.2.3) |
| `text_search` | True | True | True (`icontains`) | True (escaped case-insensitive `$regex`, a collection scan: §5.3) |
| `transactions` | False (one session per call today) | False | True: `in_transaction()`, verified (A.1.6) | Only on a replica set: a standalone server refuses (A.2.9) |

`estimated_count` stays a hint: the adapter still sets `estimates_row_count` per call, because PostgreSQL may answer
with an exact count (never analysed) and SQLite always does.

### 3.2 New optional methods behind two flags

Both get a default in `BaseAdapter` so no subclass has to implement them:

| Method | Default | Used by |
|---|---|---|
| `async create_many(rows: list[dict]) -> int` | loops `create()` (hooks run per row) | import epic (dry-run then insert) when `bulk_insert` is False it shows "row by row" in the import preview |
| `atomic() -> AbstractAsyncContextManager[None]` | a no-op context manager | import epic (all-or-nothing import); when `transactions` is False the import UI offers "stop at first error" only |

### 3.3 How views, templates and docs adapt

| Capability absent | Where it is read | Behaviour |
|---|---|---|
| `keyset_pagination` | `create_admin_router` | If `options.pagination_mode == "cursor"`, log one warning at startup and set `adapter.pagination_mode = "offset"`. Undeclared adapters keep today's per-request `KeysetFallbackWarning` (legacy profile). |
| `estimated_count` | `create_admin_router` | `count_estimate_threshold` is ignored with a startup warning; totals stay exact; the "≈" label never shows. `preload_threshold` keeps working because `relations.py:128` already treats `NotImplementedError` as "small". |
| `relation_filters` | `build_filter_metadata`, `_declared_cascade_keys` | Relation (fk) filters are not offered in the sidebar; `relation_filters` / `dependent_fields` options that need a cross-relation lookup are rejected at startup with a `ValueError` naming the option, instead of failing per request. Equality on the stored reference id still works. |
| `occ` | `create_admin_router` | `enforce_occ=True` raises `ConcurrencyConfigurationError` at startup ("backend cannot compare-and-set"). Legacy profile says True, so 1.x adapters are unaffected. |
| `text_search` | list view context | The search box is not rendered and `?q=` is ignored with a debug log; `search_fields` given explicitly raise at startup. |
| `bulk_insert`, `transactions` | import / export views (ep-io) | Preview text and options as in §3.2. |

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
  `core/fields.py:_inspect_orm_field`, `core/discovery.py` FK branch and `_search.detect_search_columns`).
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
`relations()`").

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
    def relations(self) -> Mapping[str, RelationInfo]: ...
```

The default `relations()` reads `getattr(self, "inspector", None)` with exactly the attribute access the views use
today (`relationships`, `local_columns`, `mapper.class_`, `direction.name`, `uselist`). Views switch from reading
`inspector` themselves to calling `relations()`; for an SQL adapter, or any third-party adapter that sets
`inspector`, the result is the same data, so the four test files that fake `inspector` keep passing unchanged.

`embedded` relations are never offered as selects, filters or inlines: the embedded document is edited as nested
fields (a later form story; until then it renders read-only JSON through the existing structured-value preview).

### 4.4 Loaded or not

`list_view._read_path` skips an unloaded relation hop with `InstanceState.unloaded`. New `BaseAdapter.is_loaded(obj,
attr) -> bool`, default "try `sa_inspect`, else `True`" (today's code, moved). Tortoise: a not-prefetched FK is an
awaitable `QuerySet` / `ReverseRelation` and must be treated as not loaded; ODMantic always joins references in
`find` (its pipeline is `$match`, `$lookup`, `$unwind` for every reference, A.2.5), so everything is loaded.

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
- MongoDB: on `_id` alone `{"_id": {"$gt": k}}` (A.2.4); with a sort field the same `$or` expansion as Tortoise.
  `null` sorts before every value in MongoDB, so the NULL probe that `SQLModelAdapter` runs (fallback to offset when
  the sort field holds NULLs) carries over unchanged in meaning.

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
| Tortoise | `await Model.filter(pk=pk, version=expected).update(**data, version=next)`: one statement, the token and the data in the same `UPDATE`, so no transaction is needed | returns the affected-row count; `0` → `Model.filter(pk=pk).values_list(version_field)` | A.1.5: first writer 1 row, second writer 0 rows, stored version 2 |
| MongoDB | `collection.find_one_and_update({"_id": pk, f: expected}, {"$set": data, ...bump}, return_document=AFTER)` | `None` → `find_one({"_id": pk}, {f: 1})`: `None` = missing, else stale with the current token | A.2.7: first writer gets version 2, second gets `None`; the probe returns `{"version": 2}` |

Notes the adapters must follow, all found in the spike or in the source:

- `before_save` / `after_save` hooks only run for `HyperAdminModel` (a SQLModel); Tortoise and ODMantic models are
  never `HyperAdminModel`, so a single-statement update loses nothing.
- ODMantic's `engine.save()` is an upsert that also saves every referenced instance (`_save` recurses into
  `__references__` and calls `update_one(..., upsert=True)`, `engine.py:514-535`). An admin update must therefore not
  use `save()`: it would resurrect a deleted document and write the referenced customer. The adapter writes with
  `find_one_and_update` (no upsert) and re-reads through `engine.find_one` (to get references joined).
- `Model.model_validate_doc(raw)` on a document that holds a reference id fails (`AttributeError: 'ObjectId' object
  has no attribute 'get'`, A.2.7): ODMantic expects the joined sub-document. Always re-read through `find_one`.
- `updated_at` as the token in MongoDB: BSON dates have millisecond precision while Python datetimes carry
  microseconds. Not exercised in the spike; the ODMantic story must test `use_updated_at` with a token that went
  through the form, or document `version: int` as the only supported token on MongoDB.

---

## 7. Adapter selection and third-party adapters

### 7.1 Today

`SiteRegistry.register` calls `adapter_registry.find_adapter_for_model(model)`, which walks the model's MRO, then
its metaclass's MRO, and returns the first registered class. `routing.py` constructs it with the admin's `engine`
(always set: demo mode builds an SQLite engine) and `session_factory` when given. There is no way to hand an adapter
any other connection, so a non-SQL adapter would have to reach for a global.

### 7.2 Proposed

```python
adapter_registry.register(odmantic.Model, OdmanticAdapter, engine=aio_engine)    # new optional **adapter_kwargs
adapter_registry.register(tortoise.models.Model, TortoiseAdapter)               # Tortoise reads its own context
adapter_registry.adapter_kwargs_for(model) -> dict[str, Any]                     # new
```

- `register(base, adapter_class)` with no kwargs is today's call; `find_adapter_for_model` is unchanged.
- `routing.py` builds `adapter_class(model, **{"engine": admin_engine, [session_factory]}, **adapter_kwargs_for(model))`;
  registry kwargs win over the admin's for the same key, so an ODMantic adapter receives its `AIOEngine` as
  `engine` and never sees the SQL engine.
- `for_model()` already re-passes `engine` and `session_factory`; it also re-passes the registry kwargs of the
  *target* model, so an inline adapter for a Tortoise model built from an ODMantic parent (not a supported mix,
  but possible) still gets the right connection.
- Built-in non-SQL adapters register only when their extra is installed, from `hyperadmin/adapters/tortoise.py` and
  `.../odmantic.py`, imported by the user (`import hyperadmin.adapters.tortoise`) or lazily on first registration of
  such a model. `hyperadmin.adapters` itself never imports them, so the base install gains no dependency
  (`CONSTITUTION.md` §6).

### 7.3 Constructor rule

`BaseAdapter.requires_sql_session: ClassVar[bool] = True`. `__init__` calls
`require_engine_or_session_factory` only when it is True, so `OdmanticAdapter(model, engine=aio_engine)` and
`TortoiseAdapter(model)` (direct construction in tests and scripts) do not fail with "requires an async SQLAlchemy
engine". Existing subclasses inherit True.

### 7.4 What still needs SQL

`Admin` keeps requiring (or building) an SQL engine for its own tables (auth users, groups and permissions, saved
views, nav pins, OAuth identities, audit). A Tortoise-on-PostgreSQL host can pass the same database URL to both; a
MongoDB-only host runs demo mode's SQLite file, or `auth=None` with no saved views. The st-orm-04 guide states this
plainly. Moving those tables off SQL is out of scope.

### 7.5 How a third party adds a backend

1. Subclass `BaseAdapter`; implement the abstract methods; set `capabilities = AdapterCapabilities(...)`.
2. Register a schema builder (if models are not Pydantic) and a `ModelIntrospector` (for FK selects, list defaults,
   relation filters, search defaults).
3. `adapter_registry.register(TheirBase, TheirAdapter, **connection_kwargs)` before `admin.register(...)`.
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
| **1. Capabilities** | `AdapterCapabilities`, `LEGACY_CAPABILITIES`, `capabilities_of()`, `BaseAdapter.capabilities = None`, `requires_sql_session`, `create_many`/`atomic` defaults. `SQLModelAdapter`/`SQLAlchemyAdapter` declare their profiles (equal to today's behaviour). Router reads flags only for the startup decisions in §3.3, each of which is a no-op under the SQL profiles. | none | none; new tests for each flag and for the legacy profile |
| **2. Errors** | `AdapterError`, `UniqueViolation` in `core/adapters.py`; views catch `(SQLAlchemyError, AdapterError)` and `(IntegrityError, UniqueViolation)`. SQL adapters keep raising SQLAlchemy errors. | none | none |
| **3. Relations + registry kwargs** | `RelationInfo`, `BaseAdapter.relations()` (default reads `inspector`), `is_loaded()`; views (`base.py`, `inline.py`, `relations.py`, `list_view.py`) call them. `adapter_registry.register(..., **adapter_kwargs)`, `adapter_kwargs_for`, routing and `for_model` forward them. | none: the default reads the same mapper attributes | none: the `inspector` fakes in `test_dependent_select.py`, `test_dynamic_choices_endpoint.py`, `test_multiselect_binding.py`, `test_select_widget_pipeline.py` keep working through the default |
| **4. Introspector registry** | `ModelIntrospector`, `introspector_registry` in `core/introspection.py`; the SQLAlchemy code from `core/introspection.py`, `core/fields.py:_inspect_orm_field`, the FK branch of `core/discovery.py` and `_search.detect_search_columns` moves to `adapters/introspector.py` (new), registered in `adapters/__init__.py`. Public functions keep names and signatures and delegate. `core/` then imports no SQLAlchemy for adapter-facing behaviour. | none: same code, new location | **move:** `test_select_widget_pipeline.py` (3 tests patch `hyperadmin.core.fields.sa_inspect` / `_HAS_SQLALCHEMY`), `test_file_field_classification.py` (patches `core.fields._HAS_FILE_TYPES`), `test_core_field_classification.py` (if it patches the same names; it imports `classify_field`, which stays) retarget their `patch(...)` strings. `test_introspection.py`, `test_discovery.py`, `test_filter_metadata_cache.py`, `test_json_list_preview.py`, `test_adapters_schema_misannotated.py` import public names only and do not change. |
| **5. Tortoise adapter** (st-orm-02) | `adapters/tortoise.py` + introspector + schema builder + filter compiler; extra `tortoise`. | none | new tests only |
| **6. ODMantic adapter** (st-orm-03) | `adapters/odmantic.py` on top of a private `adapters/_mongo.py` (filter/search/keyset/CAS against a PyMongo-compatible collection); extra `odmantic`. | none | new tests only |
| **7. Docs** (st-orm-04) | Support matrix generated from `capabilities_of`, guide, compatibility page. | none | new docs test |

Stage 1–4 total: no existing assertion changes; at most three test files change a `patch()` target string. No
public name is removed or renamed. `public_api_snapshot.txt` already tracks every `BaseAdapter` member, so it gains
`BaseAdapter.capabilities`, `BaseAdapter.relations`, `BaseAdapter.is_loaded`, `BaseAdapter.create_many`,
`BaseAdapter.atomic` and `BaseAdapter.requires_sql_session`, plus whichever of the new module-level names
(`AdapterCapabilities`, `capabilities_of`, `RelationInfo`, `AdapterError`, `UniqueViolation`) the snapshot
generator picks up. `adapter_registry` is tracked only as an instance, so the widened `register` signature and
`adapter_kwargs_for` do not change the snapshot; they get their own tests. Each stage updates the snapshot
deliberately in the same PR.

**Semver.** Every change is an addition with a default that reproduces 1.x, so it ships in a minor release. A
subclass that already defines a method called `relations`, `is_loaded`, `create_many` or `atomic` with another
meaning would shadow the new hook; the release notes list the four names.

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
| A view still reads the SQL mapper somewhere the inventory missed | medium | Stage 4 ends with a test that imports every `hyperadmin.views` and `hyperadmin.core` module with `sqlalchemy.inspect` patched to raise, and renders list/detail/form for a fake adapter that sets no `inspector` |
| Third-party subclass defines a method with a new hook's name | low | Release notes list the names; the hooks are called only by new code paths |
| Tortoise `__` lookups turn a filter field into a join | medium | Compiler refuses `__` and unknown fields (§5.1); a test submits `customer__name__gte` |
| Tortoise 1.x context isolation: an init done in another task is invisible | **verified** | `Tortoise.init()` without `_enable_global_fallback=True` leaves request tasks with `RuntimeError: No TortoiseContext is currently active` (A.1.8). The guide shows `RegisterTortoise` (which enables the fallback) or a `TortoiseContext` passed to the adapter via registry kwargs |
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

All additive (listed in §8): `AdapterCapabilities`, `LEGACY_CAPABILITIES`, `capabilities_of`, `RelationInfo`,
`AdapterError`, `UniqueViolation`, `ModelIntrospector`, `introspector_registry`, `introspector_for`; on
`BaseAdapter`: `capabilities`, `requires_sql_session`, `relations()`, `is_loaded()`, `create_many()`, `atomic()`; on
`AdapterRegistry`: `register(..., **adapter_kwargs)`, `adapter_kwargs_for()`.

### Configuration Changes

No new `Admin()` or `AdminOptions` parameters. Backend connections are passed through
`adapter_registry.register(..., **adapter_kwargs)`. New package extras: `tortoise`, `odmantic`.

## Edge Cases & Error Handling

| Case | Handling |
|---|---|
| Undeclared capabilities (1.x subclass) | `LEGACY_CAPABILITIES`: identical behaviour to 1.x |
| `enforce_occ=True` on a backend with `occ=False` | `ConcurrencyConfigurationError` at startup |
| `pagination_mode="cursor"` on a backend without keyset | One startup warning, offset pages (declared adapters only) |
| Relation filter option on a backend with `relation_filters=False` | `ValueError` at startup naming the option |
| Malformed `ObjectId` in a URL | `InvalidPrimaryKey` → 404 (TypeAdapter raises `ValidationError`) |
| Unique index violation (Tortoise `IntegrityError`, ODMantic `DuplicateKeyError`) | adapter raises `UniqueViolation(field)` → field error |
| Filter field with `__` on Tortoise | refused by the compiler (`ValueError` → 400) |
| Reference to a deleted document (MongoDB) | `$unwind` with `preserveNullAndEmptyArrays` keeps the row; the reference renders empty |
| `create` with a reference given as an id (ODMantic) | adapter loads the referenced instance first (ODMantic `Reference()` needs an instance), or writes the raw document with `insert_one`; st-orm-03 picks one and tests it |
| `isnull` on MongoDB | matches null and missing keys (documented difference) |

## Migration & Backward Compatibility

No migration required. Every addition has a default that reproduces 1.x; `SQLModelAdapter` and
`SQLAlchemyAdapter` keep their statements, errors and public signatures; `public_api_snapshot.txt` only gains lines.

## Open Questions

- [ ] **Owner:** MongoDB scope (§9): ODMantic only as recommended (with the `< 3.14` marker and the
      `from __future__ import annotations` workaround), or also a Beanie binding, or Beanie instead.
- [ ] **Owner:** apply the two CI jobs in §10.2 when st-orm-02 / st-orm-03 open (the bot cannot edit workflows).
- [ ] Should `relation_filters=False` also hide equality filters on the stored reference id, or keep them (current
      proposal: keep them, they are plain field filters)?
- [ ] Is a startup `ValueError` for `search_fields` on a `text_search=False` backend too strict for a 1.x subclass
      that declares capabilities later? (Proposal: yes, only declared adapters reach this check.)

## Decision Log

| Decision | Rationale | Alternatives considered |
|---|---|---|
| Capabilities as a frozen dataclass with a legacy profile for `None` | Additive, readable in templates and docs, no behaviour change for undeclared adapters | Boolean class attributes on `BaseAdapter` (clutters the public surface, 7 snapshot lines); a `supports(name)` method (stringly typed) |
| Keep `AsyncSessionLike` / `SessionFactory` untouched | Documented public names since the session-factory change (CHANGELOG), used by auth services; non-SQL adapters simply never call `_session()` | A backend-neutral `Connection` protocol (breaking, no gain) |
| `relations()` with a default that reads `inspector` | Third-party adapters and tests already fake `inspector`; this keeps them working | Require every adapter to implement `relations()` (breaking) |
| Introspector registry beside `schema_registry` | Same pattern already accepted in `core/schema.py`; removes `sa_inspect` from `core/` | Put introspection methods on `BaseAdapter` (but `core/fields`, `core/introspection` and `core/discovery` only see the model class) |
| Connection via `adapter_registry.register(**adapter_kwargs)` | One place, also used by `for_model`; no `Admin()` change | A new `Admin(backends=...)` parameter (public API churn); globals per adapter module |
| Tortoise OCC as one `UPDATE ... WHERE version=` with all columns | Atomic without a transaction; row count verified | Port `claim_version`'s two-step write (needs `in_transaction`) |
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
