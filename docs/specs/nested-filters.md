# SDD: Nested AND/OR Filter Tree, its Limits and its Cost Guard

| Field | Value |
|---|---|
| Author | HyperAdmin maintainers |
| Status | Draft |
| Issue | st-filter-01 (epic ep-filter-01, `.meta/epics/epic-nested-filters/`) |
| Milestone | Not assigned |
| Created | 2026-12-01 |
| Last updated | 2026-12-01 |

---

## Problem

The list page filters rows through the sidebar (`AdminOptions.list_filter`): legacy field names
parsed by `parse_filter_params` in `src/hyperadmin/core/filtering.py`, and `FilterDef` objects
(`src/hyperadmin/filters/base.py`, `FilterDef.parse` / `FilterDef.compile`). Both pipelines end
as a flat list of `FilterCondition` objects (`ListViewMixin._list_filters` in
`src/hyperadmin/views/dynamic/list_view.py`), and every adapter applies that list as separate
`WHERE` clauses (`SQLModelAdapter._scoped_query` in `src/hyperadmin/adapters/sqlmodel.py`; the
same in `SQLAlchemyAdapter.list` in `src/hyperadmin/adapters/sqlalchemy.py`). So every sidebar
filter is ANDed with every other. The only OR that exists is `any_of`, which library code builds
for `IsOwnerFilter` and which the URL can never reach (`URL_FILTER_OPS` in
`core/filtering.py`).

A user who needs "status is paid AND (customer is Acme OR total over 10,000)" cannot say it.
Starlette-Admin can.

A free-form tree is also the easiest way to hurt the database: on a table of a million rows a
user can build a tree that scans the whole table on every page view, or a tree large enough to
make parsing and planning a cost of its own. This document settles the tree, its encoding, its
limits, how it compiles and the cost guard **before** any code is written, and grounds the
limits in measurements on a 1.2-million-row PostgreSQL 17 table (Appendix A).

## Goals

- A filter tree: groups (AND / OR, optionally negated) of conditions (field, operator, value),
  carried in one URL parameter so it can be shared and stored in a saved view.
- A whitelist: only fields the list shows or filters on, never sensitive fields, only operators
  that are valid for the field's type, values always bound as parameters.
- Hard limits with defaults and a reason for each: depth, number of conditions, encoded length.
- A cost guard: a per-statement timeout on PostgreSQL with a clear message when a query is
  cancelled, no unanchored `contains` on a large table unless the admin declares an index for
  it, and a capped count instead of `COUNT(*)` on large tables.
- Row-level security cannot be widened: the tree is always ANDed inside the `get_queryset`
  scope.
- The performance budget is set from measurement against the comparison-benchmark baseline
  (ep-bench-01), not guessed.

## Non-Goals

- Conditions across relations (`customer.region = EU`): they need joins or `EXISTS` subqueries,
  and their cost profile is different. A foreign-key column itself (`customer_id`) is in scope.
- Free-text query languages (`status:paid AND total>10000`). The builder produces the tree; a
  query language can come later on top of the same structure.
- Full-text search, regular expressions, case-sensitive matching.
- Replacing the sidebar. The sidebar stays and is ANDed with the tree.
- Statement timeouts on MySQL/MariaDB and SQLite in the first stage (see Rollout).
- Code. This is a design document; st-filter-02, st-filter-03 and st-filter-04 implement it.

## BDD Scenarios

From st-filter-02 (server side):

```
Scenario: a nested tree filters correctly
  Given invoices with various statuses and totals
  When  the list is requested with the tree `status = paid AND (customer = Acme OR total > 10000)`
  Then  only matching rows are returned, with the right total

Scenario: a tree over the depth limit is refused
  Given the maximum depth is 3
  When  a request carries a tree nested 4 deep
  Then  the response is 400 with a message naming the limit, and no query runs

Scenario: a tree over the condition limit is refused
  Given the maximum number of conditions is 20
  When  a request carries a tree with 21 conditions
  Then  the response is 400 with a message naming the limit, and no query runs

Scenario: an encoded tree over the length limit is refused
  Given the maximum encoded length is 4096 characters
  When  a request carries a 4097-character tree parameter
  Then  the response is 400 and the parameter is not decoded

Scenario: an unknown field or operator is refused
  Given a tree that references a field not in the list's visible fields
  When  the list is requested
  Then  the response is 400 and no query runs

Scenario: a sensitive field is refused even when named in the options
  Given `password_hash` is a sensitive field listed in `filter_tree.fields`
  When  a tree references `password_hash`
  Then  the response is 400 and no query runs

Scenario: an operator that does not fit the field type is refused
  Given `is_active` is a boolean field
  When  a tree carries `is_active contains "tr"`
  Then  the response is 400 naming the field and the operator

Scenario: contains on a large table without a declared index is refused
  Given the product table holds 1.2 million rows by the planner estimate
  And   `name` is not listed in `filter_tree.contains_fields`
  When  a tree carries `name contains "0123"`
  Then  the response is 400 with a message that names the field and suggests "equals"

Scenario: a slow query is cancelled
  Given a PostgreSQL table of 1 million rows and a tree with no usable index
  When  the query exceeds the statement timeout
  Then  it is cancelled and the list shows a message suggesting narrower filters, not a 500

Scenario: the timeout does not leak to the next request
  Given a request whose list query was cancelled by the statement timeout
  When  the next request runs on the same pooled connection
  Then  its statements run without the timeout

Scenario: row-level security cannot be widened
  Given `get_queryset` limits a user to their own rows
  When  that user sends a tree with an OR that matches other users' rows
  Then  only the user's own rows are returned

Scenario: the tree combines with the sidebar, search and sort
  Given a sidebar filter `warehouse = 3`, a search term and a sort on `price`
  When  a tree is applied as well
  Then  the rows match the sidebar AND the search AND the tree, in price order

Scenario: cursor pagination keeps the tree
  Given a model with `pagination_mode="cursor"`
  When  the user follows "Next" on a list filtered by a tree
  Then  the next page is keyset-paged and still filtered by the tree

Scenario: a large result shows a capped total
  Given a table above `count_estimate_threshold` and a tree that matches 960,000 rows
  When  the list is requested
  Then  the pager shows "10,000+" results instead of an exact count
```

From st-filter-03 (builder):

```
Scenario: build a nested filter
  Given the invoice list
  When  the user adds a condition, adds a group, switches it to OR and applies
  Then  the list shows the matching rows and the URL carries the tree

Scenario: the builder is usable with the keyboard
  Given the builder is open
  When  the user tabs through it and uses Enter and Escape
  Then  every control is reachable, labelled and announced, and focus returns to the trigger on close

Scenario: a saved view keeps the tree
  Given a built tree
  When  the user saves it as a view and opens it later
  Then  the same tree is applied

Scenario: a saved view whose field was removed explains itself
  Given a saved view whose tree references `discount`
  And   `discount` has since been removed from the list's fields
  When  the user opens the saved view
  Then  the response is 400 with a message naming `discount`, and the view can be deleted
```

From st-filter-04 (budget):

```
Scenario: a shape that regresses beyond its budget fails the load test
  Given the budget file holds a p95 for "5 conditions with one OR group, indexed"
  When  a load-test run measures that shape above its budget
  Then  the run exits non-zero and names the shape
```

## Current Behaviour (verified in the code)

| Area | What the code does today | Where |
|---|---|---|
| Typed conditions | `FilterCondition(field, op, value)`; ops `exact`, `gte`, `lte`, `in`, `isnull`, `any_of` | `FilterCondition`, `FilterOp` in `core/filtering.py` |
| URL ops | `URL_FILTER_OPS = FILTER_OPS - {"any_of"}`; the list view narrows this further to `exact` | `core/filtering.py`; `_LIST_FILTER_OPS` in `views/dynamic/helpers.py` |
| `in` cap | 100 values (`MAX_IN_VALUES`), enforced again in `build_clause` | `core/filtering.py`; `build_clause` in `adapters/filtering.py` |
| Bad sidebar values | Dropped and reported in `ParsedFilters.errors`, the rest still applies | `parse_filter_params` in `core/filtering.py` |
| Compile | `build_clause` turns one condition into a SQLAlchemy clause; `any_of` is an `or_()` | `build_clause`, `build_clauses` in `adapters/filtering.py` |
| Row scoping | `get_queryset()` returns `{column: value}`; applied as equality `WHERE` clauses before the view filters | `BaseAdapter._resolve_queryset_filters` in `core/adapters.py`; `SQLModelAdapter._scoped_query` |
| Search | `ILIKE '%term%'` per search column (`LIKE` on SQLite), ORed, ANDed with the filters; pattern bound as `String` | `contains_clause`, `_Contains` in `adapters/_search.py`; `_scoped_query` |
| Sort | `sort_by` must be a displayed, non-sensitive model field, else the default sort (first non-sensitive field) | `ListViewMixin.list_view`; `_sortable_fields`, `_default_sort_field` in `views/dynamic/base.py` |
| Filterable fields | `list_filter` strings that are model fields and not sensitive | `_filterable_fields` in `views/dynamic/base.py` |
| Totals | `COUNT(*)` over the filtered subquery; the planner estimate is used **only for unfiltered lists** (no filters, no search, no queryset filters) at or above `count_estimate_threshold` | `BaseAdapter._cached_count`, `_estimated_total` in `core/adapters.py`; `estimate_table_rows` in `adapters/_estimate.py` |
| Count cache | Keyed on `tuple(filters)`, search and queryset filters; bypassed for unhashable values | `BaseAdapter._cached_count` |
| Keyset | `WHERE (sort_col, pk) > key ORDER BY sort_col, pk LIMIT n+1` on the same scoped query (filters and search included); a NULL probe on a nullable sort column; only `SQLModelAdapter` | `SQLModelAdapter.list_paginated`, `_keyset_page` |
| DB errors | Any `SQLAlchemyError` during the list query becomes a `list_error` banner: HTTP 500 for a full page, 200 for HTMX | `ListViewMixin.list_view` |
| Saved views | The normalized querystring (sorted pairs, no `page`/`view`) in an unbounded text column; `?view=<id>` redirects to the list URL with it | `normalize_querystring`, `SavedView` in `filters/saved_views.py`; `_resolve_saved_view` in `views/dynamic/saved_views.py` |
| Statement timeouts | None anywhere in `src/` | `grep statement_timeout src/` finds nothing |
| HTMX | 1.9.10; a 4xx answer is not swapped by default | `static/js/vendor/htmx-1.9.10.min.js` |

Two consequences shape the design:

1. **A tree today would always be counted exactly.** `_cached_count` skips the estimate as soon
   as any filter is present, so the "existing estimated count" in the epic text does not apply
   to a filtered list. The design adds a capped count instead (see Cost guard).
2. **A cancelled query today is a generic list error.** The measured cancellation (Appendix A.4)
   is an `sqlalchemy.exc.DBAPIError` (asyncpg) or `OperationalError` (psycopg), both
   `SQLAlchemyError`, so it lands in the `list_error` banner with a 500 on a full page. The
   design adds a dedicated error.

## Design

### The tree

```
Group     = { op: "and" | "or", negate: bool, children: [Node, ...] }   (1 or more children)
Node      = Group | Condition
Condition = { field: str, op: Operator, value: JSON scalar | [JSON scalar, ...] | null }
```

- The root is always a group. Depth counts groups: the root is depth 1, a group inside it
  depth 2. `status = paid AND (customer = Acme OR total > 10000)` is depth 2.
- `negate` is a flag on a group, not a level: NOT does not count towards depth. A single
  negated condition is a negated group of one.
- Empty groups are invalid (an empty AND is "everything", an empty OR "nothing"; both surprise
  users more than they help).

### Encoding

**One query parameter, `ft`, holding unpadded base64url of compact JSON**, the same technique as
the pagination cursor (`encode_cursor` / `decode_cursor` in `core/adapters.py`):

```json
{"v":1,"and":[["status","eq","paid"],{"or":[["customer_id","eq",42],["total","gt","10000"]]}]}
```

- A group is an object with exactly one of `and` / `or` (a list of nodes) and an optional
  `"not": true`. A condition is a three-item array `[field, op, value]`.
- `v` is the payload version, only on the root. Another version is a 400, as with cursors.
- The example is 94 characters of JSON, 126 base64url and 190 percent-encoded. A 20-condition
  tree (the shape S6 in Appendix A) is 556 JSON, 742 base64url and 994 percent-encoded
  characters.

Why base64url and not plain JSON in the URL, or flattened parameters:

| Option | Survives copy-paste and chat apps | Survives proxies and WAFs | Readable | Size (20 conditions) |
|---|---|---|---|---|
| base64url JSON (chosen) | Yes: only `A-Z a-z 0-9 - _` | Yes: no quotes, brackets or parentheses | No (chips describe it) | 742 |
| Percent-encoded JSON | Often broken: `%22`, `%5B` get decoded or re-encoded by chat clients and autolinkers stop at `)` | Quotes and parentheses in a query string trip common SQL-injection rules in WAF rule sets | Partly | 994 |
| Flattened (`ft[0][or][1][field]=...`) | Yes | Yes | Partly | Larger, and order and nesting are implicit in key names |

The parameter is never echoed raw into the page; the builder and the chips render from the
parsed tree.

### Operators per field type

The field's type comes from the same place the sidebar takes it: the model annotation through
`schema_for(model).model_fields` (and the mapped column type for plain SQLAlchemy models, as
`parse_filter_params` does with `annotation_of`). Values coerce through
`coerce_filter_value` / `_FieldContext` in `core/filtering.py`, so a date on a datetime column
is a whole local day exactly as in the sidebar.

| Field type | Operators | Notes |
|---|---|---|
| Text (`str`, not an enum) | `eq`, `ne`, `in`, `contains`, `isnull` | `contains` is refused on a large table unless declared (below); its term must be at least 3 characters |
| Integer, float, `Decimal` | `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `isnull` | |
| `date`, `datetime` | `eq`, `gt`, `gte`, `lt`, `lte`, `isnull` | A date-only value on a datetime is a local day, as in `parse_filter_params` |
| `bool` | `eq`, `isnull` | |
| Enum / choices | `eq`, `ne`, `in`, `isnull` | Never `contains`: PostgreSQL has no `ILIKE` on native enums (see `detect_search_columns`) |
| Foreign key column | `eq`, `ne`, `in`, `isnull` | Values typed by the primary-key type; the builder picks them with the existing autocomplete |
| UUID | `eq`, `ne`, `in`, `isnull` | |
| JSON, arrays, files, sensitive fields | none | Not filterable |

Semantics, chosen so that every negative is the exact complement of its positive:

- `ne` compiles to `col IS DISTINCT FROM :v` (rows where the column is NULL match "is not").
- A negated group compiles to `(group) IS NOT TRUE`, so `G OR NOT G` is every row even when a
  column in `G` is NULL. Plain `NOT (...)` would drop those rows silently.
- `isnull` takes `true` / `false`.
- `contains` compiles through `contains_clause` (`ILIKE`, `LIKE` on SQLite), with the term
  bound as a plain `String` and `%`, `_` and `\` in the term escaped (`contains_clause` does
  not escape them today, so a search for `50%` also matches `500`; the tree passes an escaped
  pattern with `ESCAPE '\'`).
- `in` keeps the 100-value cap (`MAX_IN_VALUES`).

`FilterOp` gains `ne`, `gt`, `lt` and `contains`. `URL_FILTER_OPS` becomes an explicit set equal
to today's, so the sidebar's `filter_<field>__<op>` syntax does not silently grow new operators.

### Limits

| Limit | Default | Reason |
|---|---|---|
| `max_depth` | 3 | The motivating example needs 2. A third level covers `A AND (B OR (C AND D))`, which is as deep as a tree stays readable in a builder with indentation on a phone screen. Planning cost is not the reason: a 20-condition tree with two OR groups planned in 0.05 ms (Appendix A, S6). |
| `max_conditions` | 20 | Fits one screen of the builder. The measured 20-condition shape (S6) cost 0.47 ms for the page and 8.5 ms for the count, so the limit is about the user, not the planner. It also bounds bound parameters: 20 x 100 `in` values = 2,000, far below SQLite's and PostgreSQL's limits. |
| `max_length` | 4096 characters of the encoded `ft` value | A 20-condition tree measured 742 characters; 4096 leaves room for long text values and `in` lists. With the rest of the query string the request line stays under 8 KB, the default request-line limit of common reverse proxies. Checked before decoding, so an oversized value costs nothing. |
| `contains` term length | at least 3 characters | A trigram index cannot serve a term under 3 characters: with the GIN index in place, `ILIKE '%12%'` still scanned the table (S16t: 98.9 ms count, seq scan). |
| `in` values | 100 per condition | Existing `MAX_IN_VALUES`. |

The limits live on a new `FilterTreeOptions` (per model, through `AdminOptions.filter_tree`),
with the defaults above as module constants in `hyperadmin/filters/tree.py`. A limit can be
lowered or raised per model; it cannot be disabled (each must be a positive integer).

### Validation and compilation

```
list_view ──► FilterTreeMixin._parse_tree(request)           (views/dynamic/filter_tree.py, new)
                 │  length check → base64url → JSON → shape
                 │  → whitelist (fields, ops per type) → coerce values → limits
                 ▼
              filters/tree.py: parse_filter_tree(...) → FilterGroup        (pure, no ORM)
                 ▼
              core/filtering.py: FilterGroup, FilterCondition              (pure types)
                 ▼
              adapter.list / list_paginated(filters=[...sidebar..., tree])
                 ▼
              adapters/filtering.py: build_clause(model, FilterGroup)      (recursive and_/or_)
              adapters/_timeout.py: apply_statement_timeout(session, ms)   (new)
```

- Parsing is all-or-nothing. Any error is a `FilterTreeError` with a code and a translated
  message, answered with **400 before any query runs**. This differs from the sidebar, which
  drops a bad value and applies the rest; for a tree that would be wrong in both directions
  (dropping a condition from an AND widens the result, from an OR narrows it).
- The tree reaches the adapter as one more element of the existing `filters` sequence, so the
  `BaseAdapter.list` / `list_paginated` signatures do not change. `normalize_filters` passes a
  `FilterGroup` through, and `build_clause` compiles it recursively with `and_` / `or_`
  (SQLAlchemy parenthesizes nested boolean lists itself).
- Third-party adapters that do not know `FilterGroup` must not receive one: a new class
  attribute `BaseAdapter.supports_filter_tree = False` (True on `SQLModelAdapter` and
  `SQLAlchemyAdapter`), and the view refuses a tree with 400 "Advanced filters are not available
  for this list" when the adapter does not support it.
- Field names are resolved with `getattr(model, name)` only after the whitelist check; operators
  dispatch on a closed enum; values are Python objects passed to SQLAlchemy operators, so they
  are always bound parameters. Nothing a user types reaches SQL as text. st-filter-02 adds a
  fuzz test: random trees and random bytes never produce a 500, and every compiled statement
  references only whitelisted columns.

### Permissions

- **Field whitelist.** `FilterTreeOptions.fields`, or when `None`, the list's sortable fields
  (`_sortable_fields`: displayed, real, non-sensitive) plus its filterable fields
  (`_filterable_fields`). Sensitive fields (`_sensitive_fields`) are removed even when named
  explicitly. Fields outside the whitelist are a 400.
- **Row scoping cannot be widened.** The tree is one clause. `_scoped_query` already applies the
  `get_queryset()` equalities first, as separate `.where()` calls, and then each filter clause;
  SQLAlchemy ANDs `.where()` calls, so the SQL is `scope AND sidebar AND (tree)`. An OR inside the
  tree is inside its own parentheses and cannot reach outside. The same holds for the count
  (same scoped query) and for keyset pages (`_keyset_page` builds on `scoped`).
- **View permission.** The list's `view_<model>` gate (`_check_permission(request, "view")`) runs
  first, unchanged. A tree reads nothing the list does not already show.

### Cost guard

1. **Statement timeout (PostgreSQL).** When a tree is active, the adapter runs
   `SELECT set_config('statement_timeout', :ms, true)` at the start of the list session's
   transaction. `set_config(..., true)` is the function form of `SET LOCAL`: it binds the value
   as a parameter instead of formatting it into SQL text. It ends with the transaction, so it
   cannot leak to the next user of the pooled connection (measured with `SET LOCAL` on asyncpg
   and psycopg, Appendix A.4; the `set_config` form is the same setting by PostgreSQL's
   documentation and st-filter-02 tests it on both drivers). It also works behind PgBouncer in
   transaction mode, where a session-level `SET` would not.
   - Default **3,000 ms**. The slowest measured list query on 1.2 million rows (S14, a
     two-column `contains` that matches nothing) took 509 ms server-side on a warm cache; 3 s is
     about six times that, which leaves room for a cold cache or a larger table, and stays an
     order of magnitude below the default connection-pool timeout of 30 s, so cancelled queries
     return their connections long before other requests give up waiting for one.
   - The timeout applies per statement. One list request runs the count and the rows (and in
     cursor mode a NULL probe), all in one session (`SQLModelAdapter.list`), so the worst case is
     two (three) timeouts.
2. **Cancellation becomes a typed error, not a 500.** Both drivers report SQLSTATE `57014`
   (measured: `exc.orig.sqlstate == "57014"` on asyncpg and psycopg, Appendix A.4). The adapter
   catches `DBAPIError` with that SQLSTATE and raises a new
   `hyperadmin.core.adapters.QueryTimeoutError`, so the view does not inspect driver details.
   The view renders the list with a banner, "This filter took longer than 3 seconds and was
   stopped. Add a condition on an indexed field, or remove 'contains'.", HTTP 200 for both full
   page and HTMX (the page itself rendered correctly and the builder stays usable), and logs one
   WARNING with the tree's shape (fields and operators, never values). The connection stays
   usable after a cancel (measured).
3. **No unanchored `contains` on a large table unless declared.** `contains` on a field is
   allowed when the table's planner estimate (`estimate_row_count`, cached per process for
   `filter_cache_ttl`) is below `contains_scan_rows` (default 1,000,000), or when the field is in
   `FilterTreeOptions.contains_fields`, by which the admin declares a trigram index (or accepts
   the scan). Otherwise 400 with a message naming the field. Evidence: without an index, one
   `contains` read the whole table (S10: 107 ms for an empty page, 17,734 buffers) and two
   columns took 509 ms (S14); with `pg_trgm` GIN indexes the same shapes took 0.01 ms (S10t,
   S14t). Numeric comparisons on unindexed columns are not refused: the same full read with a
   numeric predicate took 29 ms (S13), and the timeout bounds the rest. The default of 1,000,000
   matches the threshold the performance guide recommends for `count_estimate_threshold`.
4. **Capped count on large tables.** When a tree is active and the table is at or above
   `count_estimate_threshold`, the total is `SELECT count(*) FROM (... LIMIT cap + 1)`, with
   `capped_count` defaulting to 10,000. At the cap the pager shows "10,000+" and page links stop
   at the cap. Evidence: for a tree matching 958,239 rows, the full count took 32.8 ms (S12),
   the capped count 0.8 ms (Appendix A.5). The planner estimate under a tree was rejected: it
   was off by 12x on a `contains` (S9: 120 estimated, 1,440 actual) and reported 120 rows for
   queries that match none (S10, S13). The capped count does not help when few rows match (it
   still reads the table: 102 ms for a no-match `contains`); the timeout covers that case.
   Below the threshold, and on lists without a tree, totals stay as they are.

**SQLite.** SQLite has no server-side timeout. `aiosqlite` 0.22.1 exposes
`set_progress_handler` and `interrupt` (checked in this environment), which can abort a running
statement; that is stage 4 below, after a probe confirms how the interruption surfaces through
SQLAlchemy. Until then SQLite trees run with the limits and the `contains` guard but without a
timeout, and the docs say so. A lower row cap is not a substitute: the worst queries are the ones
that match nothing (S10, S13, S14), where no `LIMIT` is ever reached.

**MySQL / MariaDB.** Not measured. MySQL has `max_execution_time` (SELECT only) and MariaDB
`max_statement_time`; both are stage 4.

### Interaction with the rest of the list

| Feature | Behaviour with a tree |
|---|---|
| Sidebar filters | ANDed: `sidebar AND (tree)`. Both stay visible. The tree adds one chip, "Advanced filter (N conditions)", whose clear link drops `ft`. |
| Search | ANDed, unchanged (`_scoped_query`). |
| Sort | Unchanged: the sort whitelist and default sort apply after filtering. |
| Keyset pagination | Works, does not force offset: the tree is part of `scoped`, which `_keyset_page` pages. Pager links carry `ft` (like `_explicit_query` carries explicit filters). The page cost under a tree was measured only for the first page (Appendix A); later keyset pages add `pk > key` to the same plan and are measured by st-filter-04. |
| Totals | Capped count above `count_estimate_threshold`, exact count below (see Cost guard). The unfiltered-list estimate is unchanged. |
| Count cache | The tree is part of `filters`, so it is part of the cache key; `FilterGroup` is a frozen dataclass of tuples and therefore hashable. |
| Saved views | `ft` is one more querystring pair; `normalize_querystring` keeps it, `SavedView.querystring` is unbounded text. No schema change. A saved tree is re-validated on every load, so a view that names a removed field is a 400 that names the field, with the delete control still on the page. |
| HTMX | The builder's apply targets the list body like the sidebar (`_wants_list_body`) and pushes the URL. A 400 is swapped by the builder's own `htmx:beforeSwap` handler (as `autocomplete.js` does), because htmx 1.9 does not swap 4xx answers. |

### Data Model Changes

No database changes. New in-memory types in `core/filtering.py`:

```python
@dataclass(frozen=True)
class FilterGroup:
    op: Literal["and", "or"]
    children: tuple[FilterCondition | FilterGroup, ...]
    negate: bool = False

FilterNode = FilterCondition | FilterGroup
```

`FilterOp` gains `"ne"`, `"gt"`, `"lt"`, `"contains"`. `URL_FILTER_OPS` keeps today's members.

### API / Protocol Changes

Public additions (st-filter-02 updates `tests/unit/public_api_snapshot.txt` deliberately):

| Symbol | Kind |
|---|---|
| `hyperadmin.core.filtering.FilterGroup`, `FilterNode` | types |
| `hyperadmin.core.adapters.QueryTimeoutError` | exception (subclass of `RuntimeError`) |
| `BaseAdapter.supports_filter_tree: bool = False`, `BaseAdapter.statement_timeout_ms: int \| None = None` | class attributes; the router sets the second from the options |
| `hyperadmin.filters.tree.parse_filter_tree(raw, *, fields, limits) -> FilterGroup` | function |
| `hyperadmin.filters.tree.encode_filter_tree(group) -> str` | function |
| `hyperadmin.filters.tree.operators_for(annotation) -> frozenset[str]` | function |
| `hyperadmin.filters.tree.FilterTreeError` (`ValueError`, with `code` and `field`) | exception |
| `hyperadmin.filters.tree.FILTER_TREE_PARAM = "ft"` | constant |
| `hyperadmin.core.options.FilterTreeOptions` | options model |

`build_clause` / `build_clauses` accept a `FilterGroup` wherever they accept a `FilterCondition`.
No new HTTP endpoint: the tree is a parameter of the existing list route. Status codes: 400 for
an invalid tree, 200 with a banner for a cancelled query.

### Configuration Changes

```python
class OrderAdmin(ModelAdmin):
    options = AdminOptions(
        filter_tree=FilterTreeOptions(
            fields=None,                 # None: displayed + list_filter fields, never sensitive
            contains_fields=("number",), # trigram-indexed (or small) text columns
            max_depth=3,
            max_conditions=20,
            max_length=4096,
            statement_timeout_ms=3000,   # PostgreSQL; None disables
            contains_scan_rows=1_000_000,
            capped_count=10_000,
        ),
    )
```

`AdminOptions.filter_tree` defaults to `None`: the feature is off and the `ft` parameter is
ignored, so existing lists do not change.

## Builder UI: Accessibility and Keyboard (st-filter-03)

- **Structure.** A disclosure panel above the table, opened by an "Advanced filter" button with
  `aria-expanded` / `aria-controls` (like the Filters toggle). Each group is a `<fieldset>` whose
  `<legend>` reads "Group 2: match any of". The AND / OR switch is a labelled `<select>` ("Match
  all of" / "Match any of"), and NOT is a labelled checkbox ("Exclude rows that match").
- **Conditions.** Each row has a field select, an operator select (refilled for the field's
  type) and a value input whose type follows the field (date input, number input, the existing
  autocomplete for foreign keys). Every control has a label, visible or `aria-label` with the
  row number ("Condition 3 value").
- **Buttons** have names that say what they act on: "Add condition to group 2", "Remove
  condition 3: status equals paid", "Remove group 2".
- **Focus.** After "Add condition" focus moves to the new row's field select; after "Remove" to
  the previous row, or the group's add button. Escape closes the panel and returns focus to the
  trigger. Enter in a value input applies. No drag and drop is needed for anything.
- **Announcements.** A polite live region announces "Condition added", "Group removed" and the
  result count after apply.
- **Limits are visible.** "12 of 20 conditions" next to the add buttons; at a limit the button
  is `aria-disabled` with the reason as its description. A 400 from the server shows in an error
  summary that links to the offending row (the pattern of `error_summary.js`).
- **WCAG 2.1 AA.** Contrast in both themes, text labels for AND / OR (colour is never the only
  cue), 24 px minimum targets, usable at 320 px width. Visual baselines in both themes.
- **No new JS dependency**; a small script in `static/js/`. New `data-testid`s follow the
  `<view>-<element>` pattern and go into the table in `CLAUDE.md` with st-filter-03:
  `filter-tree-toggle`, `filter-tree`, `filter-tree-group`, `filter-tree-condition`,
  `filter-tree-add-condition`, `filter-tree-add-group`, `filter-tree-apply`,
  `filter-tree-count`, `filter-tree-error`, `list-query-cancelled`.

## Edge Cases & Error Handling

| Case | Handling |
|---|---|
| `ft` longer than `max_length` | 400 "This filter is too long (more than 4096 characters)."; not decoded |
| Not base64url, not JSON, wrong shape, unknown `v` | 400 "This filter link is damaged." |
| Depth or condition count over the limit | 400 naming the limit and its value |
| Unknown or non-whitelisted field, sensitive field | 400 naming the field (the field name, which the user sent, is echoed escaped; nothing about the model is revealed beyond that it is not filterable) |
| Operator not valid for the type | 400 naming field and operator |
| Value that does not coerce | 400 naming the field (same coercion messages as the sidebar) |
| `contains` term under 3 characters, or on a large table without declaration | 400 naming the field |
| Empty group | 400 |
| `in` with more than 100 values | 400 (existing cap) |
| Adapter without `supports_filter_tree` | 400 "Advanced filters are not available for this list." |
| `filter_tree=None` and an `ft` in the URL | Ignored, as any unknown parameter is today |
| Statement timeout | `QueryTimeoutError`, banner, HTTP 200, WARNING log with the shape |
| Other database errors | Unchanged `list_error` path |
| Saved view with a stale tree | 400 naming the field; the saved-views panel still renders so the view can be deleted |
| Total above the cap | Pager shows "10,000+"; page links end at the cap |
| Timeout on SQLite / MySQL | Not applied in stage 1; documented |

All new user-facing messages go through the i18n catalogue like the existing filter messages.

## Migration & Backward Compatibility

No migration. The feature is off unless `filter_tree` is set. `FilterOp` gains members, which is
additive for callers; third-party adapters never receive a `FilterGroup` because of
`supports_filter_tree`. `URL_FILTER_OPS` keeps its members. The sidebar's behaviour (drop bad
values, keep the rest) is unchanged.

## Rollout

| Stage | Story | What ships | Gate |
|---|---|---|---|
| 0 | st-filter-01 | This SDD | Owner approval |
| 1 | st-filter-02 | Types, parser, compiler, limits, `contains` guard, capped count, PostgreSQL timeout and `QueryTimeoutError`; URL only, no UI; off by default | Scenarios pass on SQLite and PostgreSQL; fuzz test; 100% patch coverage |
| 2 | st-filter-04 | Tree shapes in `scripts/loadtest_scale.py` and `examples/erp/loadtest/endpoints.py`, first budget file in `examples/erp/loadtest/baselines/`, numbers in `docs/guides/performance.md` | Budget set from the ep-bench-01 baseline (below) |
| 3 | st-filter-03 | Builder UI, saved views, docs and screenshots | E2E and WCAG checks; not released before stage 2 passes |
| 4 | follow-up | SQLite interrupt via progress handler, MySQL/MariaDB timeouts, optional startup check that declared `contains_fields` have a trigram index on PostgreSQL | Probe like Appendix A.4 per driver |

The builder is not enabled in a release until stage 2 has set the budget; that is the epic's
"ships with limits and a budget, or not at all".

## Performance Budget Method

The numbers in Appendix A are server-side EXPLAIN timings on a warm cache. They justify the
limits and the guard; they are **not** the budget. The budget is an HTTP p95 under load, set
by st-filter-04 as follows.

1. **Baseline from ep-bench-01.** st-bench-04 runs the shared 1-million-row app with 20
   concurrent users through one Locust scenario. Its HyperAdmin p95 for "list page with one
   sidebar filter on an indexed column" is the baseline `B`, measured on the same machine with
   the idle gate of `scripts/loadtest_scale.py` (load average, CPU idle, held). No budget number
   is written before that run exists.
2. **Shapes**, each a fixed URL on the scalability app (`tests/e2e/apps/scalability.py`), on the
   `postgres` and `postgres-trgm` configurations of `scripts/loadtest_scale.py`:
   - T1: 1 condition, indexed (equals `B` by construction; checks the harness)
   - T5: 5 conditions, AND only, indexed
   - T5-or: 5 conditions with one OR group, indexed
   - T20: 20 conditions (the limit), indexed
   - T-rare: AND of an indexed equality and an unindexed rare range (the `ORDER BY pk LIMIT`
     walk; S3/S5/S15 show this costs more than the count)
   - T-scan: a tree with an unindexed column that matches nothing (expected to hit the timeout)
   - T-contains: `contains` on a text column, with and without `pg_trgm`
3. **Budget per shape.** For the indexed shapes (T1 to T-rare): `p95 <= k x B`, with `k` taken
   from the run-to-run spread of `B` itself (`k = max(1.5, p95 of B over 5 runs / median of B)`),
   so the gate is not tripped by noise. For T-scan: every request finishes within
   `statement_timeout_ms + 250 ms`, answers 200 with the cancel banner, and a T1 run straight
   after shows no change beyond `k`. For T-contains: with the index, the indexed budget; without
   it, the request is refused with 400 (the guard) unless declared.
4. **Recorded and enforced.** The p95 per shape, machine, date, data size and PostgreSQL
   settings go into `docs/guides/performance.md` and into the baseline JSON in
   `examples/erp/loadtest/baselines/`; the load test exits non-zero when a shape exceeds its
   budget.

## Open Questions

- [ ] Status for a cancelled query: 200 with a banner (proposed) or 503. 503 is more honest for
      monitoring; 200 keeps the builder usable and avoids the request-failure toast
      (`request_errors.js` reacts to 5xx).
- [ ] Should the statement timeout apply to every list query, not only to trees? Search alone
      can scan a large table (S14 is the search shape).
- [ ] `ne` as `IS DISTINCT FROM` and NOT as `IS NOT TRUE` (complement semantics, proposed) versus
      plain SQL `<>` / `NOT` (NULL rows silently excluded). The complement forms were not
      measured here; st-filter-04 measures them.
- [ ] Capped count: apply to sidebar-filtered lists too, or keep it to trees in this epic?
- [ ] Re-measure with the seeder's skewed foreign keys (`hyperadmin.loadtest`) instead of the
      uniform data used in Appendix A.

## Decision Log

| Decision | Rationale | Alternatives considered |
|---|---|---|
| One `ft` parameter, base64url JSON | Survives copy-paste and WAFs; same technique as cursors; 742 characters for 20 conditions | Percent-encoded JSON (breaks in chat apps, trips WAF rules); flattened parameters (long, implicit order) |
| Depth 3, 20 conditions, 4096 characters | Readability and URL size, not planner cost (0.05 ms planning at 20 conditions) | Depth 2 (too tight for `A AND (B OR (C AND D))`); 50 conditions (no screen holds them) |
| All-or-nothing 400 | Dropping one condition changes the meaning of a tree in either direction | Sidebar behaviour (drop and continue) |
| Tree as one element of `filters` | No adapter signature change; `get_queryset` scope stays outside | A new `tree=` argument on `list()` |
| `supports_filter_tree` capability flag | Third-party adapters never receive a type they do not know | Raising inside unknown adapters |
| `set_config('statement_timeout', :ms, true)` | Transaction-scoped like `SET LOCAL` (measured not to leak), value bound | Session `SET` (leaks across pooled connections and PgBouncer); driver-side timeouts (leave the query running on the server) |
| Typed `QueryTimeoutError` from the adapter | The view stays free of driver details | Checking SQLSTATE in the view |
| Refuse undeclared `contains` on tables of 1,000,000 rows or more | Text scans cost 4x to 18x a numeric scan of the same table (S10, S14 vs S13); trigram makes them free (S10t, S14t) | Refuse every unindexed operator (numeric scans are cheap and bounded by the timeout); introspect indexes per request |
| Capped count above `count_estimate_threshold` | 0.8 ms vs 32.8 ms for 958,239 matches | Planner estimate under the tree (off by 12x; 120 for empty results) |
| Off by default, UI after the budget | The epic's condition for shipping | Ship the UI first |

---

## Appendix A: Measurements

### A.1 Setup

- **Date:** 2026-12-01.
- **Machine:** Apple M3 Pro (11 cores, 18 GB RAM), macOS (Darwin 25.5.0), Docker 29.10.1
  with a 9-CPU, 6.3 GiB VM. The host was **not idle**: load average 3.9 to 4.6 during the runs,
  and the idle gate of `scripts/loadtest_scale.py` was not applied. Treat the timings as
  relative evidence (index versus scan, one plan versus another), not as absolute latencies.
- **Database:** `postgres:17` image (PostgreSQL 17.12, aarch64), started with
  `-c shared_buffers=512MB -c work_mem=16MB`, `max_parallel_workers_per_gather = 2` (default).
  A throwaway container, removed after the runs.
- **Data:** the scalability schema of `tests/e2e/apps/scalability_models.py` (same tables,
  columns and indexes: unique `sku`, indexes on `supplier_id` and `warehouse_id`, no index on
  `name` or `price`), generated directly with SQL (A.6) at 1,200,000 `e2e_sc_product` rows,
  600 suppliers and 5 warehouses, then `VACUUM ANALYZE`. Values follow the shapes of
  `build_plan` (`SKU-0000000`, `Product 0000000`, price uniform in 1 to 500), but foreign keys are
  **uniform**, not the seeder's pool sampling. The product table with its indexes is 166 MB,
  so it fits in `shared_buffers`: every timing is **warm-cache**.
- **Method:** each query run 5 times with `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` through
  psycopg 3.3.6; the table shows the median server-side execution time and the buffers (shared
  hit + read) of the last run. Network, driver, SQLAlchemy and rendering are not included.
- **Query templates** (what `SQLModelAdapter.list` emits for the default sort on the primary key;
  `count` is the `_cached_count` subquery form):

```sql
-- page
SELECT id, sku, name, price, supplier_id, warehouse_id FROM e2e_sc_product
WHERE <where> ORDER BY id LIMIT 20 OFFSET 0;
-- count
SELECT count(*) FROM (SELECT id, sku, name, price, supplier_id, warehouse_id
                      FROM e2e_sc_product WHERE <where>) AS anon_1;
-- planner estimate
EXPLAIN (FORMAT JSON) SELECT 1 FROM e2e_sc_product WHERE <where>;
```

### A.2 Results

| Key | Shape | Rows matched | Planner estimate | Page ms | Page buffers | Page plan | Count ms | Count plan |
|---|---|---:|---:|---:|---:|---|---:|---|
| S1 | 1 condition, indexed (today's sidebar filter) | 240,154 | 243,840 | 0.07 | 4 | Index Scan pkey | 7.48 | Parallel Index Only Scan warehouse_id |
| S2 | AND of 2, indexed, selective | 394 | 404 | 4.44 | 873 | Index Scan pkey + filter | 3.69 | BitmapAnd (supplier_id, warehouse_id) |
| S3 | AND of 5, indexed | 512 | 811 | 20.43 | 1,620 | Index Scan pkey + filter | 4.31 | BitmapAnd |
| S4 | OR of 2, indexed | 2,002 | 1,989 | 0.79 | 129 | Index Scan pkey + filter | 0.82 | **BitmapOr** (supplier_id, sku) |
| S5 | 5 conditions with one OR group, indexed | 522 | 541 | 17.50 | 1,516 | Index Scan pkey + filter | 3.78 | BitmapAnd over **BitmapOr** |
| S6 | 20 conditions (the limit), two OR groups, indexed | 9,610 | 6,173 | 0.47 | 26 | Index Scan pkey + filter | 8.52 | **BitmapOr** (8 index scans) |
| S7 | OR with an unindexed column | 4,436 | 4,458 | 0.23 | 53 | Index Scan pkey + filter | 18.12 | Parallel Seq Scan |
| S8 | 1 condition, unindexed, rare match | 217 | 202 | 6.07 | 1,411 | Index Scan pkey + filter | 14.02 | Parallel Seq Scan |
| S9 | `contains` on name, no trigram index | 1,440 | 120 | 30.72 | 1,488 | Gather Merge, Index Scan pkey | 99.89 | Parallel Seq Scan |
| S10 | `contains` on name, no match | 0 | 120 | 106.66 | 17,734 | Gather Merge, Index Scan pkey | 95.90 | Parallel Seq Scan |
| S11 | NOT of an indexed equality | 959,846 | 956,160 | 0.01 | 4 | Index Scan pkey | 25.87 | Parallel Index Only Scan warehouse_id |
| S12 | NOT of an OR group, indexed | 958,239 | 954,576 | 0.01 | 4 | Index Scan pkey | 32.78 | Parallel Seq Scan |
| S13 | 1 condition, unindexed, no match | 0 | 120 | 28.73 | 17,690 | Gather Merge, Index Scan pkey | 14.12 | Parallel Seq Scan |
| S14 | OR of `contains` on 2 columns, no match (the search shape) | 0 | 240 | **508.90** | 14,496 | Index Scan pkey + filter (not parallel) | 171.16 | Parallel Seq Scan |
| S15 | AND of indexed equality and unindexed range | 482 | 496 | 2.37 | 487 | Index Scan pkey + filter | 16.92 | Bitmap Heap Scan warehouse_id |
| S9t | S9 with `pg_trgm` GIN on name | 1,440 | 120 | 1.67 | 174 | Sort over Bitmap Heap Scan name_trgm | 0.67 | Bitmap Index Scan name_trgm |
| S10t | S10 with `pg_trgm` GIN on name | 0 | 120 | 0.01 | 3 | Bitmap Heap Scan name_trgm | 0.01 | Bitmap Index Scan name_trgm |
| S14t | S14 with `pg_trgm` GIN on sku and name | 0 | 240 | 0.01 | 6 | BitmapOr (sku_trgm, name_trgm) | 0.01 | BitmapOr |
| S16t | `contains` with a 2-character term, `pg_trgm` GIN | 67,042 | 72,727 | 0.24 | 14 | Index Scan pkey + filter | 98.87 | Parallel Seq Scan (index unusable) |

Planning time was 0.01 to 0.12 ms for every shape, including the 20-condition S6 (0.05 ms).
Creating the two GIN trigram indexes took 1.9 s (name) and 1.4 s (sku).

What the table shows:

- **The planner uses BitmapOr for an OR on indexed columns** (S4, S5, S6 counts), and BitmapAnd
  for ANDs. An OR that includes an unindexed column turns the count into a sequential scan (S7).
- **The page query, not the count, is the risk on rare matches.** With `ORDER BY id LIMIT 20` the
  planner walks the primary key and filters until it has 20 rows; when few or no rows match it
  reads the table in pk order (S3, S5: 17 to 20 ms against 4 ms counts; S14: 509 ms, not
  parallel, against a 171 ms count).
- **Text scans are the expensive scans.** The same full read costs 29 ms with a numeric predicate
  (S13) and 107 ms with one `ILIKE` (S10), 509 ms with two (S14). A trigram index removes the
  cost (S9t, S10t, S14t) except for terms under 3 characters (S16t).
- **Planner estimates under a tree are unreliable exactly where it matters**: 12x low on a
  `contains` (S9), 120 instead of 0 for empty results (S10, S13), 36% low on the 20-condition
  tree (S6). They are good for broad indexed predicates (S1, S11, S12).
- On this warm, 1.2-million-row table nothing exceeded 0.6 s. The timeout exists for colder
  caches and larger tables than this one; that is not measured here.

### A.3 Shapes (exact `WHERE` clauses)

```sql
-- S1   warehouse_id = 3
-- S2   supplier_id = 17 AND warehouse_id = 3
-- S3   supplier_id IN (17, 18, 19) AND warehouse_id = 3 AND sku >= 'SKU-0100000'
--      AND sku < 'SKU-0900000' AND supplier_id <> 18
-- S4   supplier_id = 17 OR sku = 'SKU-0500000'
-- S5   warehouse_id = 3 AND sku >= 'SKU-0100000' AND sku < 'SKU-0900000'
--      AND (supplier_id = 17 OR supplier_id = 42 OR sku = 'SKU-0500000')
-- S6   warehouse_id IN (1, 2, 3, 4) AND sku >= 'SKU-0000100' AND sku < 'SKU-1190000'
--      AND (supplier_id = 3 OR supplier_id = 17 OR supplier_id = 42 OR supplier_id = 99
--           OR supplier_id = 150 OR supplier_id = 201 OR supplier_id = 333 OR supplier_id = 404)
--      AND (warehouse_id = 1 OR warehouse_id = 2 OR warehouse_id = 3 OR sku = 'SKU-0500000'
--           OR sku = 'SKU-0600000' OR sku = 'SKU-0700000')
--      AND supplier_id <> 500 AND supplier_id IS NOT NULL AND warehouse_id IS NOT NULL
-- S7   supplier_id = 17 OR price > 499.0
-- S8   price > 499.9
-- S9   name ILIKE '%0123%'
-- S10  name ILIKE '%zzz%'
-- S11  NOT (warehouse_id = 3)
-- S12  NOT (supplier_id = 17 OR warehouse_id = 3)
-- S13  price > 1000
-- S14  sku ILIKE '%zzz%' OR name ILIKE '%zzz%'
-- S15  warehouse_id = 3 AND price BETWEEN 100 AND 101
-- S16t name ILIKE '%12%'
-- S9t, S10t, S14t: as S9, S10, S14, after:
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX ix_e2e_sc_product_name_trgm ON e2e_sc_product USING gin (name gin_trgm_ops);
CREATE INDEX ix_e2e_sc_product_sku_trgm ON e2e_sc_product USING gin (sku gin_trgm_ops);
ANALYZE e2e_sc_product;
```

Literal values appear in the shapes for readability; the compiled tree binds them as
parameters.

### A.4 Statement timeout and how a cancel surfaces

Through SQLAlchemy 2.0.54 with an `AsyncSession` (pool of one connection), against a query that
defeats every index (`(name || '') ILIKE :p OR (sku || '') ILIKE :p ORDER BY id LIMIT 20`, with
`p = '%zzz%'`):

```sql
SET LOCAL statement_timeout = '100ms';   -- inside the session's transaction
<the query>
-- rollback, then on the same session and pooled connection:
SHOW statement_timeout;
SELECT 1;
```

| Driver | Untimed | Cancelled after | SQLAlchemy exception | `exc.orig` | SQLSTATE | Next transaction | Connection usable |
|---|---:|---:|---|---|---|---|---|
| asyncpg 0.32.0 | 588 ms | 102 ms | `sqlalchemy.exc.DBAPIError` | `sqlalchemy.dialects.postgresql.asyncpg.Error` (cause `asyncpg.exceptions.QueryCanceledError`) | `57014` | `statement_timeout = 0` | yes |
| psycopg 3.3.6 | 562 ms | 101 ms | `sqlalchemy.exc.OperationalError` | `psycopg.errors.QueryCanceled` | `57014` | `statement_timeout = 0` | yes |

Message on both: `canceling statement due to statement timeout`. The exception classes differ
between drivers; `exc.orig.sqlstate == "57014"` is the common test. These times are client-side
wall clock and include the driver round trip.

### A.5 Capped count versus `COUNT(*)`

```sql
SELECT count(*) FROM (SELECT 1 FROM e2e_sc_product WHERE <where> LIMIT 10001) AS c;
```

| Where | Full count (A.2) | Capped count (second run) |
|---|---:|---:|
| `warehouse_id = 3` (240,154 rows) | 7.48 ms | 0.48 ms |
| `NOT (supplier_id = 17 OR warehouse_id = 3)` (958,239 rows) | 32.78 ms | 0.81 ms |
| `(name \|\| '') ILIKE '%zzz%'` (0 rows) | not measured in this form | 102.4 ms (still a full scan) |

Capped counts were timed with psql `\timing` (client-side). `reltuples` for the table read
1,200,000.

### A.6 Seed

```sql
CREATE TABLE e2e_sc_warehouse (id SERIAL PRIMARY KEY, name VARCHAR(40) NOT NULL,
  city VARCHAR(40) NOT NULL);
CREATE TABLE e2e_sc_supplier (id SERIAL PRIMARY KEY, name VARCHAR(40) NOT NULL,
  country VARCHAR(2) NOT NULL);
CREATE TABLE e2e_sc_product (id SERIAL PRIMARY KEY, sku VARCHAR(20) NOT NULL,
  name VARCHAR(60) NOT NULL, price FLOAT NOT NULL,
  supplier_id INTEGER REFERENCES e2e_sc_supplier(id),
  warehouse_id INTEGER REFERENCES e2e_sc_warehouse(id));
CREATE UNIQUE INDEX ix_e2e_sc_product_sku ON e2e_sc_product (sku);
CREATE INDEX ix_e2e_sc_product_supplier_id ON e2e_sc_product (supplier_id);
CREATE INDEX ix_e2e_sc_product_warehouse_id ON e2e_sc_product (warehouse_id);
SELECT setseed(0.42);
INSERT INTO e2e_sc_warehouse (name, city)
  SELECT 'Warehouse ' || g, (ARRAY['Utrecht','Gdansk','Porto','Lyon','Tallinn'])[1 + (g - 1) % 5]
  FROM generate_series(1, 5) g;
INSERT INTO e2e_sc_supplier (name, country)
  SELECT 'Supplier ' || lpad(g::text, 4, '0'),
         (ARRAY['NL','PL','PT','FR','EE','DE'])[1 + floor(random() * 6)::int]
  FROM generate_series(1, 600) g;
INSERT INTO e2e_sc_product (sku, name, price, supplier_id, warehouse_id)
  SELECT 'SKU-' || lpad(g::text, 7, '0'), 'Product ' || lpad(g::text, 7, '0'),
         round((1 + random() * 499)::numeric, 2)::float,
         1 + floor(random() * 600)::int, 1 + floor(random() * 5)::int
  FROM generate_series(0, 1199999) g;
VACUUM ANALYZE;
```

### A.7 Not measured here

- SQLite (no timeout exists to measure; the cost of a `LIKE` scan on 900,000 rows is recorded in
  the docstring of `_Contains` in `adapters/_search.py`: about 40 ms alone).
- MySQL / MariaDB.
- `set_config('statement_timeout', ..., true)` (the proposed form; `SET LOCAL` was measured).
- `IS DISTINCT FROM` and `IS NOT TRUE` forms of the negations.
- Keyset pages after the first, cold caches, the seeder's skewed data, HTTP latency under
  concurrent load. These belong to st-filter-04 and to the benchmark baseline of ep-bench-01.
