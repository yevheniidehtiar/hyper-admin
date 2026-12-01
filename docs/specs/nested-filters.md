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
- Hard limits with defaults and a reason for each: depth, number of conditions, number of bound
  values, encoded length.
- A cost guard: a per-request deadline on PostgreSQL enforced through the statement timeout,
  with a clear message when a query is cancelled; a cap on tree queries running at once; no
  unanchored `contains` on a large table unless the admin declares an index for it; and a capped
  count instead of `COUNT(*)` on large tables, on by default.
- Row-level security cannot be widened: the tree is always ANDed inside the `get_queryset`
  scope.
- The performance budget is measured, not guessed: every shape and its baseline on the same
  application with the same harness, with ep-bench-01 as an external cross-check.

## Non-Goals

- Conditions across relations (`customer.region = EU`): they need joins or `EXISTS` subqueries,
  and their cost profile is different. A foreign-key column itself (`customer_id`) is in scope.
- Free-text query languages (`status:paid AND total>10000`). The builder produces the tree; a
  query language can come later on top of the same structure.
- Full-text search, regular expressions, case-sensitive matching.
- Range operators (`gt`, `gte`, `lt`, `lte`) on text columns. Lexical order on codes such as SKUs
  is rarely what a user means, and it is not offered (see Operators per field type).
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

Scenario: a tree over the bound-value limit is refused
  Given the maximum number of bound values per tree is 500
  When  a request carries six `in` conditions of 100 values each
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

Scenario: a JSON number value filters an integer field
  Given invoices for customers 42 and 43
  When  a tree carries `["customer_id", "eq", 42]` with 42 as a JSON number
  Then  only customer 42's invoices are returned, the same rows as for the string "42"

Scenario: a JSON value of the wrong kind is refused
  Given `customer_id` is an integer field
  When  a tree carries `["customer_id", "eq", true]`
  Then  the response is 400 naming the field, and no query runs

Scenario: a date after a day on a datetime field excludes that whole day
  Given invoices created at 2026-01-01 10:00 and 2026-01-02 09:00 local time
  When  a tree carries `created_at gt "2026-01-01"`
  Then  only the invoice of 2026-01-02 is returned

Scenario: a date equality inside an OR group keeps the group's meaning
  Given invoices created on 2026-01-01 and on 2026-01-05, and one with total 20000
  When  a tree carries `created_at eq "2026-01-01" OR total gt 10000`
  Then  the invoice of 2026-01-01 and the one with total 20000 are returned
  And   the date equality counts as one condition and adds no depth

Scenario: contains matches a literal percent sign on SQLite
  Given a SQLite database with products named "50% off" and "500 units"
  When  a tree carries `name contains "50%"`
  Then  only "50% off" is returned

Scenario: contains on a large table without a declared index is refused
  Given the product table holds 1.2 million rows by the planner estimate
  And   `name` is not listed in `filter_tree.contains_fields`
  When  a tree carries `name contains "0123"`
  Then  the response is 400 with a message that names the field and suggests "equals"

Scenario: contains on a never-analyzed PostgreSQL table is treated as large
  Given a PostgreSQL table whose planner statistic reads 0 rows (never analyzed)
  And   `name` is not listed in `filter_tree.contains_fields`
  When  a tree carries `name contains "0123"`
  Then  the response is 400 naming the field, and no COUNT(*) of the table runs

Scenario: the table-size check runs at most once per cache period
  Given a SQLite table and a table-size cache period of 300 seconds
  When  ten requests carrying `contains` arrive within that period
  Then  the bounded size probe runs once

Scenario: a slow query is cancelled
  Given a PostgreSQL table of 1 million rows and a tree with no usable index
  When  the query exceeds the request deadline
  Then  it is cancelled and the list shows a message suggesting narrower filters, not a 500

Scenario: a cancelled count stops the request
  Given a tree whose count is cancelled by the request deadline
  When  the list is requested
  Then  the page query does not run and the cancel banner is shown

Scenario: the timeout does not leak to the next request
  Given a request whose list query was cancelled by the statement timeout
  When  the next request runs on the same pooled connection
  Then  its statements run without the timeout

Scenario: tree queries beyond the concurrency cap are turned away
  Given the cap is 2 tree queries in flight for the product list
  And   two tree requests on that list are still running
  When  a third tree request on that list arrives
  Then  the response is 429 with a "busy" banner and no query runs
  And   a request for the same list without a tree runs normally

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

Scenario: a large result shows a capped total with the default configuration
  Given `filter_tree` is set with its defaults and `count_estimate_threshold` is not set
  And   the table holds at least 1,000,000 rows by the planner estimate
  When  a tree that matches 960,000 rows is applied
  Then  the pager shows "10,000+" results instead of an exact count

Scenario: a damaged shared link renders the list with a clear-filter link
  Given a list URL whose `ft` value is not valid base64url
  When  the URL is opened as a full page
  Then  the response is 400 with the full list layout, an empty table and the filter error
  And   the page offers a link to the same list without `ft`, and the saved-views panel renders
```

From st-filter-03 (builder):

```
Scenario: build a nested filter
  Given the invoice list
  When  the user adds a condition, adds a group, switches it to OR and applies
  Then  the list shows the matching rows and the URL carries the tree

Scenario: clicking a sort header keeps the tree
  Given a list filtered by a tree
  When  the user clicks the `total` sort header
  Then  the list is sorted by total and still filtered by the tree, and the URL carries `ft`

Scenario: searching keeps the tree
  Given a list filtered by a tree
  When  the user types a search term
  Then  the rows match the search AND the tree, and the URL carries `ft`

Scenario: changing the page size keeps the tree
  Given a list filtered by a tree
  When  the user picks 50 rows per page
  Then  the list shows 50 rows per page, still filtered by the tree

Scenario: an invalid tree on a pager request shows the error
  Given a list whose `ft` became invalid since the page loaded (a field was removed)
  When  the user clicks "Next"
  Then  the 400 answer is swapped into the list body and the filter error is announced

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
  Given the baseline file holds a recorded p95 for "5 conditions with one OR group, indexed"
  When  a load-test run measures that shape above its recorded p95 times k
  Then  the run exits non-zero and names the shape

Scenario: a shape over its ship ceiling blocks the builder release
  Given the ship ceiling for T20 is 2 x B
  When  the first measured p95 of T20 is above 2 x B
  Then  the run exits non-zero naming T20 and its ceiling
  And   stage 3 does not ship until the default limit is lowered or the ceiling is met
```

## Current Behaviour (verified in the code)

| Area | What the code does today | Where |
|---|---|---|
| Typed conditions | `FilterCondition(field, op, value)`; ops `exact`, `gte`, `lte`, `in`, `isnull`, `any_of` | `FilterCondition`, `FilterOp` in `core/filtering.py` |
| URL ops | `URL_FILTER_OPS = FILTER_OPS - {"any_of"}`; the list view narrows this further to `exact` | `core/filtering.py`; `_LIST_FILTER_OPS` in `views/dynamic/helpers.py` |
| `in` cap | 100 values (`MAX_IN_VALUES`), enforced again in `build_clause`. Its comment records the driver limits: SQLite 999 to 32,766 host parameters depending on build, PostgreSQL 65,535 | `core/filtering.py`; `build_clause` in `adapters/filtering.py` |
| Bad sidebar values | Dropped and reported in `ParsedFilters.errors`, the rest still applies | `parse_filter_params` in `core/filtering.py` |
| Value coercion | `coerce_filter_value(annotation, raw: str)` strips and parses a **string**; `_FieldContext.conditions` special-cases a date-only value on a datetime only for `exact` (two conditions: `gte` start, `lte` end) and `lte` (end of day) | `core/filtering.py` |
| Adapter `filters` argument | Annotated `Mapping[str, Any] \| Sequence[FilterCondition] \| None` on `list` / `list_paginated` of `BaseAdapter`, `SQLModelAdapter` and `SQLAlchemyAdapter`; `normalize_filters` returns `list[FilterCondition]` and raises `TypeError` on anything else; custom adapters are told to call it (`docs/api/adapters.md`) | `core/adapters.py`, `adapters/*.py`, `core/filtering.py`; `tests/unit/public_api_snapshot.txt` |
| Compile | `build_clause` turns one condition into a SQLAlchemy clause; `any_of` is an `or_()`; `build_clauses` maps a `Sequence[FilterCondition]` | `build_clause`, `build_clauses` in `adapters/filtering.py` |
| Row scoping | `get_queryset()` returns `{column: value}`; applied as equality `WHERE` clauses before the view filters | `BaseAdapter._resolve_queryset_filters` in `core/adapters.py`; `SQLModelAdapter._scoped_query` |
| Search | `ILIKE '%term%'` per search column (`LIKE` on SQLite), ORed, ANDed with the filters. `contains_clause(column, text)` wraps the raw text in `%...%` and `_Contains` compiles to `ILIKE` / `LIKE` with **no `ESCAPE`**, so `%` and `_` in a term are wildcards | `contains_clause`, `_Contains` in `adapters/_search.py`; `_scoped_query` |
| Sort | `sort_by` must be a displayed, non-sensitive model field, else the default sort (first non-sensitive field) | `ListViewMixin.list_view`; `_sortable_fields`, `_default_sort_field` in `views/dynamic/base.py` |
| List links | Sort headers, page-size links and pager links build their URLs from `filter_params` plus `filter_query` (the `_explicit_query` output). The search input's `hx-get` sends only `search` | `components/sortable_header.html`, `components/pagination.html`, `components/search_input.html` |
| Filterable fields | `list_filter` strings that are model fields and not sensitive | `_filterable_fields` in `views/dynamic/base.py` |
| Totals | `COUNT(*)` over the filtered subquery; the planner estimate is used **only for unfiltered lists** (no filters, no search, no queryset filters) at or above `count_estimate_threshold`, which defaults to `None` (off) | `BaseAdapter._cached_count`, `_estimated_total` in `core/adapters.py`; `AdminOptions.count_estimate_threshold` |
| Count query shape | `SQLModelAdapter.list` applies `order_by` to the query **before** it builds `select(func.count()).select_from(query.subquery())`, so the count subquery carries `ORDER BY <sort>`. `SQLAlchemyAdapter.list` builds its count without ordering | `adapters/sqlmodel.py`, `adapters/sqlalchemy.py` |
| Table size | `estimate_row_count()` opens a session on every call and is not cached. `estimate_table_rows` reads `pg_class.reltuples` on PostgreSQL, and falls back to an exact `SELECT count(*)` of the whole table on every other dialect and on PostgreSQL when `reltuples <= 0`. It writes the shared instance attribute `estimates_row_count` | `adapters/sqlmodel.py`, `adapters/sqlalchemy.py`, `adapters/_estimate.py` |
| `filter_cache_ttl` | TTL of the related-model option rows cache (filter choices), not of any table estimate; `AdminOptions` default 60, adapter attribute default 0 | `core/options.py`, `core/adapters.py` |
| Count cache | Keyed on `tuple(filters)`, search and queryset filters; bypassed for unhashable values | `BaseAdapter._cached_count` |
| Keyset | `WHERE (sort_col, pk) > key ORDER BY sort_col, pk LIMIT n+1` on the same scoped query (filters and search included); a NULL probe on a nullable sort column; only `SQLModelAdapter` | `SQLModelAdapter.list_paginated`, `_keyset_page` |
| DB errors | Any `SQLAlchemyError` during the list query becomes a `list_error` banner: HTTP 500 for a full page, 200 for HTMX | `ListViewMixin.list_view` |
| Saved views | The normalized querystring (sorted pairs, no `page`/`view`) in an unbounded text column; `?view=<id>` redirects to the list URL with it | `normalize_querystring`, `SavedView` in `filters/saved_views.py`; `_resolve_saved_view` in `views/dynamic/saved_views.py` |
| Statement timeouts | None anywhere in `src/` | `grep statement_timeout src/` finds nothing |
| Connection pool | Hosts and the scalability app use SQLAlchemy's default pool (5 connections + 10 overflow, 30 s checkout timeout) unless they configure one | `create_async_engine` defaults; `tests/e2e/apps/scalability.py` |
| HTMX | 1.9.10; a 4xx answer is not swapped by default | `static/js/vendor/htmx-1.9.10.min.js` |

Four consequences shape the design:

1. **A tree today would always be counted exactly.** `_cached_count` skips the estimate as soon
   as any filter is present, so the "existing estimated count" in the epic text does not apply
   to a filtered list. The design adds a capped count instead (see Cost guard).
2. **A cancelled query today is a generic list error.** The measured cancellation (Appendix A.4)
   is an `sqlalchemy.exc.DBAPIError` (asyncpg) or `OperationalError` (psycopg), both
   `SQLAlchemyError`, so it lands in the `list_error` banner with a 500 on a full page. The
   design adds a dedicated error.
3. **The count carries a useless `ORDER BY`.** On a broad match the planner then walks the
   primary key to produce an order nobody reads: 119 ms against 14 ms without the `ORDER BY` for
   the 240,154 rows of `warehouse_id = 3` (Appendix A.2, S1). st-filter-02 drops the ordering from
   the count subquery in `SQLModelAdapter` (`query.order_by(None)`) for every list, with or without
   a tree; `SQLAlchemyAdapter` already counts without it.
4. **There is no cheap, cached table-size signal.** The existing estimate is uncached and counts
   exactly where statistics are missing, so the design adds one (see Cost guard, item 4).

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
- The example is 94 characters of JSON, 126 base64url and 190 percent-encoded. The 20-condition
  tree of Appendix A (S6, written as a tree) is 538 JSON, 718 base64url and 968 percent-encoded
  characters.

Why base64url and not plain JSON in the URL, or flattened parameters:

| Option | Survives copy-paste and chat apps | Survives proxies and WAFs | Readable | Size (20 conditions) |
|---|---|---|---|---|
| base64url JSON (chosen) | Yes: only `A-Z a-z 0-9 - _` | Yes: no quotes, brackets or parentheses | No (chips describe it) | 718 |
| Percent-encoded JSON | Often broken: `%22`, `%5B` get decoded or re-encoded by chat clients and autolinkers stop at `)` | Quotes and parentheses in a query string trip common SQL-injection rules in WAF rule sets | Partly | 968 |
| Flattened (`ft[0][or][1][field]=...`) | Yes | Yes | Partly | Larger, and order and nesting are implicit in key names |

The parameter is never echoed raw into the page; the builder and the chips render from the
parsed tree.

### Operators per field type

The field's type comes from the same place the sidebar takes it: the model annotation through
`schema_for(model).model_fields` (and the mapped column type for plain SQLAlchemy models, as
`parse_filter_params` does with `annotation_of`).

| Field type | Operators | Notes |
|---|---|---|
| Text (`str`, not an enum) | `eq`, `ne`, `in`, `contains`, `isnull` | No range operators (Non-Goals). `contains` is refused on a large table unless declared (below); its term must be at least 3 characters |
| Integer, float, `Decimal` (the primary key included when it is whitelisted) | `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `isnull` | |
| `date`, `datetime` | `eq`, `gt`, `gte`, `lt`, `lte`, `isnull` | A date-only value on a datetime is a local day (below) |
| `bool` | `eq`, `isnull` | |
| Enum / choices | `eq`, `ne`, `in`, `isnull` | Never `contains`: PostgreSQL has no `ILIKE` on native enums (see `detect_search_columns`) |
| Foreign key column | `eq`, `ne`, `in`, `isnull` | Values typed by the primary-key type; the builder picks them with the existing autocomplete |
| UUID | `eq`, `ne`, `in`, `isnull` | |
| JSON, arrays, files, sensitive fields | none | Not filterable |

**Value contract.** `coerce_filter_value` takes a string, so the tree parser checks the JSON kind
of every value before coercion and converts it to the string form the sidebar would have sent;
a value of the wrong kind is a 400 naming the field (`FilterTreeError`, code `bad_value`), never
an exception from inside coercion.

| Field type | Accepted JSON values | Passed to `coerce_filter_value` as |
|---|---|---|
| Text, enum, UUID, `date`, `datetime` | string | the string |
| Integer, float, `Decimal`, foreign key with a numeric key | number or string; `true` / `false` refused (a JSON boolean is a Python `int`) | `str(int)` for an integer, `repr(float)` for a float, the string as is |
| `bool` | `true` / `false`, or a string `_coerce_bool` accepts | `"true"` / `"false"`, or the string |
| `isnull` (any type) | `true` / `false` | `"true"` / `"false"` |
| `in` | an array of 1 to 100 values, each by the row above | each element |
| Anything else (object, array outside `in`, `null`) | refused | |

**Date-only values on a datetime column.** A date `d` is the local day `[start, end]` that
`_day_bounds` already computes for the sidebar (`start = d 00:00`, `end = d 23:59:59.999999` in
the display timezone, converted to UTC on aware columns). Each tree operator uses the bound that
makes it mean "the whole day":

| Operator | Compiles to | Note |
|---|---|---|
| `eq` | `start <= col AND col <= end` | one inline `and_()` |
| `gt` | `col > end` | after the whole day |
| `gte` | `col >= start` | from the start of the day |
| `lt` | `col < start` | before the day |
| `lte` | `col <= end` | through the end of the day |

The tree does not reuse `_FieldContext.conditions` for this, because it handles only `exact` and
`lte`. `filters/tree.py` maps each operator to a bound with `_day_bounds` as above. The expanded
`eq` is one `FilterCondition`-equivalent leaf that compiles to an inline `and_()`; it counts as
one condition and adds no depth, and inside an OR group it is parenthesized by SQLAlchemy like any
nested boolean list. On a `date` column, and for a full datetime value, operators compare the value
directly.

Semantics, chosen so that every negative is the exact complement of its positive:

- `ne` compiles to `col IS DISTINCT FROM :v` (rows where the column is NULL match "is not").
- A negated group compiles to `(group) IS NOT TRUE`, so `G OR NOT G` is every row even when a
  column in `G` is NULL. Plain `NOT (...)` would drop those rows silently. Both forms were
  measured (Appendix A.2, S11/S12 against S11p/S12p): the same plans as `NOT`.
- `isnull` takes `true` / `false`.
- `in` keeps the 100-value cap (`MAX_IN_VALUES`).
- `contains` escapes the term and compiles with an explicit escape character:
  - `_Contains` gains an `escape: str | None = None` argument, and both of its `@compiles`
    functions (the default `ILIKE` and the SQLite `LIKE`) append `ESCAPE '\'` when it is set. The
    escape character is a constant from the code, never user input.
  - A new helper `contains_term_clause(column, term)` in `adapters/_search.py` escapes `\`, `%`
    and `_` in the term (in that order), wraps it in `%...%`, binds it as a plain `String` and
    passes `escape="\\"`. The tree compiles `contains` through it.
  - SQLite `LIKE` has no default escape character, so without the `ESCAPE` clause a
    backslash-escaped term would silently match nothing there; the SQLite scenario above covers it.
  - `contains_clause` keeps its signature. **List search adopts `contains_term_clause` too**, in
    its own commit inside st-filter-02 with a "Fixed" CHANGELOG entry: today a search for `50%`
    also matches `500`, which is a bug, and two escaping rules for the same `contains` would be
    confusing.

`FilterOp` gains `ne`, `gt`, `lt` and `contains`. `URL_FILTER_OPS` becomes an explicit set equal
to today's, so the sidebar's `filter_<field>__<op>` syntax does not silently grow new operators.

### Limits

| Limit | Default | Reason |
|---|---|---|
| `max_depth` | 3 | The motivating example needs 2. A third level covers `A AND (B OR (C AND D))`, which is as deep as a tree stays readable in a builder with indentation on a phone screen. Planning cost is not the reason: the measured 20-condition tree with two OR groups planned in 0.18 ms (Appendix A, S6). |
| `max_conditions` | 20 | Fits one screen of the builder. The measured 20-condition tree (S6, built only from operators the design allows) cost 0.53 ms for the page and 13 ms for the count, so the limit is about the user, not the planner. An expanded date `eq` counts as one condition. |
| `max_values` | 500 bound values per tree | Every scalar counts 1 and every element of an `in` list counts 1. 20 conditions x 100 `in` values would be 2,000 bound parameters, plus the sidebar's (up to 100 per `in`), the queryset scope, one per search column and the keyset key. SQLite builds before 3.32 default to 999 host parameters (`MAX_IN_VALUES`'s own comment); over it the driver raises and the list shows an error. 500 leaves the rest of the statement at least 499. Checked in `parse_filter_tree` with a 400 before any query runs. |
| `max_length` | 4096 characters of the encoded `ft` value | The 20-condition tree measured 718 characters; 4096 leaves room for long text values and `in` lists. With the rest of the query string the request line stays under 8 KB, the default request-line limit of common reverse proxies. Checked before decoding, so an oversized value costs nothing. |
| `contains` term length | at least 3 characters | A trigram index cannot serve a term under 3 characters: with the GIN index in place, `ILIKE '%12%'` still scanned the table (S16t: 135 ms count, seq scan). |
| `in` values | 100 per condition | Existing `MAX_IN_VALUES`. |

The limits live on a new `FilterTreeOptions` (per model, through `AdminOptions.filter_tree`),
with the defaults above as module constants in `hyperadmin/filters/tree.py`. A limit can be
lowered or raised per model; it cannot be disabled (each must be a positive integer).

### Validation and compilation

```
list_view ──► FilterTreeMixin._parse_tree(request)           (views/dynamic/filter_tree.py, new)
                 │  length check → base64url → JSON → shape
                 │  → whitelist (fields, ops per type) → value kinds → coerce → limits
                 ▼
              filters/tree.py: parse_filter_tree(...) → FilterGroup        (pure, no ORM)
                 ▼
              core/filtering.py: FilterGroup, FilterCondition              (pure types)
                 ▼
              adapter.list / list_paginated(filters=[...sidebar..., tree])
                 ▼
              core/filtering.py: normalize_filter_nodes(filters) → list[FilterNode]
                 ▼
              adapters/filtering.py: build_clause(model, node)             (recursive and_/or_)
              adapters/_timeout.py: RequestDeadline, apply_statement_timeout(session, ms) (new)
```

- Parsing is all-or-nothing. Any error is a `FilterTreeError` with a code and a translated
  message, answered with **400 before any query runs** (rendering below). This differs from the
  sidebar, which drops a bad value and applies the rest; for a tree that would be wrong in both
  directions (dropping a condition from an AND widens the result, from an OR narrows it).
- The tree reaches the adapter as one more element of the existing `filters` sequence. This
  **widens public signatures**; st-filter-02 updates `tests/unit/public_api_snapshot.txt` for each
  of them deliberately:
  - `filters: Mapping[str, Any] | Sequence[FilterNode] | None` on `BaseAdapter.list`,
    `BaseAdapter.list_paginated`, `SQLModelAdapter.list`, `SQLModelAdapter.list_paginated`,
    `SQLAlchemyAdapter.list` and `SQLAlchemyAdapter.list_paginated` (six snapshot lines);
  - `build_clauses(model, conditions: Sequence[FilterNode])` (snapshot) and
    `build_clause(model, condition: FilterNode)` (module function, not in the snapshot);
  - the private `_cached_count(..., filters: Sequence[FilterNode])` and
    `SQLModelAdapter._scoped_query`.
  `FilterCondition` is a `FilterNode`, so every existing call stays valid.
- **`normalize_filters` keeps its contract.** It still returns `list[FilterCondition]` and still
  raises `TypeError` on anything else, including a `FilterGroup`, so a custom adapter that follows
  `docs/api/adapters.md` keeps receiving only conditions or fails loudly. A new
  `normalize_filter_nodes(filters) -> list[FilterNode]` passes groups through; only the two
  built-in adapters call it. `docs/api/adapters.md` gains a paragraph on opting in.
- Third-party adapters must not receive a `FilterGroup` by accident: a new class attribute
  `BaseAdapter.supports_filter_tree = False` (True on `SQLModelAdapter` and
  `SQLAlchemyAdapter`), and the view refuses a tree with 400 "Advanced filters are not available
  for this list" when the adapter does not support it. An adapter that sets the flag must call
  `normalize_filter_nodes`.
- `build_clause` compiles a group recursively with `and_` / `or_` (SQLAlchemy parenthesizes
  nested boolean lists itself) and wraps a negated group as `(...) IS NOT TRUE`.
- Field names are resolved with `getattr(model, name)` only after the whitelist check; operators
  dispatch on a closed enum; values are Python objects passed to SQLAlchemy operators, so they
  are always bound parameters. Nothing a user types reaches SQL as text. st-filter-02 adds a
  fuzz test: random trees and random bytes never produce a 500, and every compiled statement
  references only whitelisted columns.

### Rendering an invalid tree

- **Full page** (no `HX-Request`): HTTP 400 with the **full list layout**: navigation, the sidebar,
  the saved-views panel, an empty table, the error summary (`filter-tree-error`) with the
  translated message, and a link to the same list URL without `ft` (`filter-tree-clear`). This is
  the common case of a damaged or stale shared link, and the user can recover without editing
  the URL. No adapter query runs; the sidebar's choice lists render as usual.
- **HTMX list-body request** (builder apply, pager, page size, sort header, sidebar, search):
  HTTP 400 with the list body fragment holding the same error summary and clear link. htmx 1.9
  does not swap 4xx answers, so a list-level `htmx:beforeSwap` handler in `static/js/` (not the
  builder's own script) sets `shouldSwap = true` and `isError = false` for a 400 or a 429 whose
  target is the list body, the way `autocomplete.js` handles its own. It is loaded on every list
  page, whether the builder is open or not.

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

1. **A per-request deadline, enforced by the statement timeout (PostgreSQL).** When a tree is
   active, the adapter creates a `RequestDeadline(statement_timeout_ms)` at the start of the list
   session and, **before each statement**, runs
   `SELECT set_config('statement_timeout', :ms, true)` with `ms` = the time left until the
   deadline (at least 1). `set_config(..., true)` is the function form of `SET LOCAL`: it binds
   the value as a parameter instead of formatting it into SQL text, and it ends with the
   transaction, so it cannot leak to the next user of the pooled connection (measured on asyncpg
   and psycopg, Appendix A.4). It also works behind PgBouncer in transaction mode, where a
   session-level `SET` would not.
   - **Order and stop rule.** One list request runs, in one session, the count (unless the count
     cache answers), then the rows, and in cursor mode the NULL probe. Each one gets only the time
     that is left. When a statement is cancelled the adapter raises `QueryTimeoutError` at once and
     runs nothing after it: a cancelled count never starts the page query (PostgreSQL would refuse
     it anyway, the transaction is aborted). When the time left is already zero before a
     statement, the adapter raises without running it.
   - So the database time of a tree request is bounded by `statement_timeout_ms` as a whole, not
     per statement; the request adds the round trips of the `set_config` calls and the
     rendering, which st-filter-04 measures (Performance Budget Method).
   - Default **3,000 ms. This is a policy choice, not a derived value.** It keeps an interactive
     page under a few seconds, and it stays an order of magnitude below the default pool checkout
     timeout of 30 s. For scale: the slowest measured shape the guard lets a tree run on 1.2
     million rows, a numeric predicate that matches nothing (S13), took 45 ms for the page and
     19 ms for the count on a warm cache, 90 ms and 43 ms with parallelism off. Cold caches and
     larger tables were not measured (A.7), so there is no claim about how much headroom 3 s
     leaves there.
2. **Cancellation becomes a typed error, not a 500.** Both drivers report SQLSTATE `57014`
   (measured: `exc.orig.sqlstate == "57014"` on asyncpg and psycopg, Appendix A.4). The adapter
   catches `DBAPIError` with that SQLSTATE and raises a new
   `hyperadmin.core.adapters.QueryTimeoutError`, so the view does not inspect driver details.
   The view renders the list with a banner, "This filter took longer than 3 seconds and was
   stopped. Add a condition on an indexed field, or remove 'contains'.", HTTP 200 for both full
   page and HTMX (the page itself rendered correctly and the builder stays usable), and logs one
   WARNING with the tree's shape (fields and operators, never values). The connection stays
   usable after a cancel (measured).
3. **A cap on tree queries in flight.** Per-request limits do not bound concurrency: with the
   default pool of 15 connections and each tree request able to hold one for up to 3 s, about 15
   concurrent tree requests (several tabs, a scripted URL, repeated applies) would starve every
   admin page of connections. So:
   - `FilterTreeOptions.max_concurrent` (default **2**) is a per-model, per-process
     `asyncio.Semaphore` around the adapter call of a request that carries a tree. Acquisition does
     not wait: when the semaphore is full the request answers **429** with the list layout (full
     page) or list body (HTMX) and a banner, "Another advanced filter on this list is still
     running. Try again in a moment." (`filter-tree-busy`), and no query runs. Lists without a
     tree are never limited. With `W` worker processes and `M` models with a tree, tree queries
     hold at most `2 x M x W` connections; the performance guide says to size the pool above that.
   - The builder's apply form and every list-body trigger use `hx-sync="#model-list:replace"`,
     so a new apply aborts the browser's pending one instead of stacking. This only drops the stale
     response; the server query still runs to its end or its deadline, which is why the semaphore
     is the actual bound.
   - st-filter-04 measures the effect (shape T-crowd below).
4. **No unanchored `contains` on a large table unless declared**, decided from a cached table-size
   signal:
   - **The signal.** A new `BaseAdapter.table_size(*, at_least: int) -> tuple[int, bool] | None`
     returns `(rows, is_estimate)` or `None` when the adapter cannot tell. It never writes a shared
     attribute (the existing `estimates_row_count` is written by concurrent requests, so its value
     belongs to whichever request ran last). The result is cached per adapter instance, keyed on
     `at_least`, for `FilterTreeOptions.table_size_ttl` seconds (default **300**), with an
     `asyncio.Lock` so concurrent requests share one lookup. The cache is per process, like the
     count cache. `filter_cache_ttl` is not involved.
   - **PostgreSQL** reads only `pg_class.reltuples`, one catalog lookup. When `reltuples <= 0`
     (never analyzed, or just bulk-loaded) the table is treated as **large**: the guard never counts
     a table to decide.
   - **SQLite and other dialects** run a bounded probe once per cache period:
     `SELECT count(*) FROM (SELECT 1 FROM t LIMIT :at_least)`, which reads at most `at_least` rows
     and answers "small" exactly when fewer exist. This is not the full-table `COUNT(*)` of
     `estimate_table_rows`.
   - **Decision.** `contains` on a field is allowed when the field is in
     `FilterTreeOptions.contains_fields` (the admin declares a trigram index, or accepts the scan),
     or when the signal says the table has fewer than `contains_scan_rows` rows (default
     1,000,000). It is refused with a 400 naming the field when the signal says large, and also
     when it is `None` (a third-party adapter that does not implement `table_size`, or raises
     `NotImplementedError`): unknown means undeclared `contains` is refused.
   - Evidence: without an index, one `contains` read the whole table (S10: 166 ms for an empty
     page, 17,549 buffers) and two columns took 658 ms (S14); with `pg_trgm` GIN indexes the same
     shapes took 0.01 ms (S10t, S14t). On like-for-like count plans (all parallel sequential
     scans), one `ILIKE` cost 7.5x a numeric predicate on the same table and two cost 11x (S10,
     S14 vs S13); with parallelism off, 9x and 15x (A.2, serial rows). Numeric comparisons on
     unindexed columns are not refused: the deadline bounds them. The default of 1,000,000 matches
     the threshold the performance guide recommends for `count_estimate_threshold`.
5. **Capped count on large tables, on by default.** When a tree is active and the table-size
   signal says the table holds at least the capped-count threshold, the total is
   `SELECT count(*) FROM (SELECT 1 FROM ... WHERE ... LIMIT cap + 1)` (no `ORDER BY`), with
   `capped_count` defaulting to 10,000. At the cap the pager shows "10,000+" and page links stop at
   the cap.
   - **Threshold.** `count_estimate_threshold` when the admin set it, otherwise
     `FilterTreeOptions.capped_count_rows` (default **1,000,000**). `count_estimate_threshold`
     defaults to `None`, so without this second threshold the capped count would silently never
     apply; with it, `filter_tree` with defaults caps counts on tables of a million rows (scenario
     "a large result shows a capped total with the default configuration").
   - It uses the same table-size signal as the `contains` guard, so it works on every dialect, and
     when the signal is `None` the count is capped (where few rows match, a capped count costs about
     what the full count costs, A.5, so capping an unknown table loses nothing measurable).
   - Evidence, measured with the same method for all forms (Appendix A.5): for a tree matching
     958,239 rows, the count as `SQLModelAdapter` emits it today (with `ORDER BY`) took 123 ms, the
     count without `ORDER BY` 34 ms, and the capped count 1.7 ms. The planner estimate under a tree
     was rejected: it was off by 12x on a `contains` (S9: 120 estimated, 1,440 actual) and reported
     120 rows for queries that match none (S10, S13). The capped count does not help when few rows
     match (it still reads the table: 146 ms for a no-match `contains`); the deadline covers that
     case.
   - Below the threshold, and on lists without a tree, totals stay as they are (apart from the
     dropped `ORDER BY`, consequence 3).

**SQLite.** SQLite has no server-side timeout. `aiosqlite` 0.22.1 exposes
`set_progress_handler` and `interrupt` (checked in this environment), which can abort a running
statement; that is stage 4 below, after a probe confirms how the interruption surfaces through
SQLAlchemy. Until then SQLite trees run with the limits, the `contains` guard, the capped count
and the concurrency cap but without a deadline, and the docs say so. A lower row cap is not a
substitute: the worst queries are the ones that match nothing (S10, S13, S14), where no `LIMIT`
is ever reached.

**MySQL / MariaDB.** Not measured. MySQL has `max_execution_time` (SELECT only) and MariaDB
`max_statement_time`; both are stage 4.

### Interaction with the rest of the list

| Feature | Behaviour with a tree |
|---|---|
| Sidebar filters | ANDed: `sidebar AND (tree)`. Both stay visible. The tree adds one chip, "Advanced filter (N conditions)", whose clear link drops `ft`. |
| URL plumbing | `ft` is appended to `filter_query`, the string `_explicit_query` builds and that the pager, the page-size links and the sort headers already append. So every one of those links keeps the tree without a template change of its own. |
| Search | ANDed (`_scoped_query`). The search input's `hx-get` sends only `search` today, so the search component gains a hidden `ft` input that the request includes (`hx-include`), rendered only when a tree is active. Scenario "searching keeps the tree". |
| Sort | The sort whitelist and default sort apply after filtering; the sort headers keep `ft` through `filter_query`. Scenario "clicking a sort header keeps the tree". |
| Keyset pagination | Works, does not force offset: the tree is part of `scoped`, which `_keyset_page` pages. Pager links carry `ft` through `filter_query`. The page cost under a tree was measured only for the first page (Appendix A); later keyset pages add `pk > key` to the same plan and are measured by st-filter-04. |
| Totals | Capped count above the threshold, exact count below (see Cost guard). The unfiltered-list estimate is unchanged. |
| Count cache | The tree is part of `filters`, so it is part of the cache key; `FilterGroup` is a frozen dataclass of tuples and therefore hashable. |
| Saved views | `ft` is one more querystring pair; `normalize_querystring` keeps it, `SavedView.querystring` is unbounded text. No schema change. A saved tree is re-validated on every load, so a view that names a removed field renders as an invalid tree (above): 400 naming the field, with the saved-views panel and its delete control on the page. |
| HTMX | The builder's apply targets the list body like the sidebar (`_wants_list_body`) and pushes the URL. 400 and 429 answers are swapped by the list-level `htmx:beforeSwap` handler, for every list-body request. |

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
| `hyperadmin.core.filtering.normalize_filter_nodes(filters) -> list[FilterNode]` | function |
| `hyperadmin.core.adapters.QueryTimeoutError` | exception (subclass of `RuntimeError`) |
| `BaseAdapter.supports_filter_tree: bool = False`, `BaseAdapter.statement_timeout_ms: int \| None = None` | class attributes; the router sets the second from the options |
| `BaseAdapter.table_size(*, at_least: int) -> tuple[int, bool] \| None` | method; implemented by `SQLModelAdapter` and `SQLAlchemyAdapter`, `None` by default |
| `hyperadmin.filters.tree.parse_filter_tree(raw, *, fields, limits) -> FilterGroup` | function |
| `hyperadmin.filters.tree.encode_filter_tree(group) -> str` | function |
| `hyperadmin.filters.tree.operators_for(annotation) -> frozenset[str]` | function |
| `hyperadmin.filters.tree.FilterTreeError` (`ValueError`, with `code` and `field`) | exception |
| `hyperadmin.filters.tree.FILTER_TREE_PARAM = "ft"` | constant |
| `hyperadmin.core.options.FilterTreeOptions` | options model |

Deliberate changes to existing snapshot lines (widened, backward compatible for callers):

| Symbol | Change |
|---|---|
| `BaseAdapter.list`, `BaseAdapter.list_paginated` | `filters: Mapping[str, Any] \| Sequence[FilterNode] \| None` |
| `SQLModelAdapter.list`, `SQLModelAdapter.list_paginated` | same |
| `SQLAlchemyAdapter.list`, `SQLAlchemyAdapter.list_paginated` | same |
| `hyperadmin.adapters.filtering.build_clauses` | `conditions: Sequence[FilterNode]` |

Unchanged on purpose: `hyperadmin.core.filtering.normalize_filters` (still `-> list[FilterCondition]`,
still `TypeError` on a group). `build_clause` (not in the snapshot) accepts a `FilterNode`.
Private: `contains_term_clause` and the `escape` argument of `_Contains` in `adapters/_search.py`,
`RequestDeadline` in `adapters/_timeout.py`.

No new HTTP endpoint: the tree is a parameter of the existing list route. Status codes: 400 for
an invalid tree, 429 when the concurrency cap is full, 200 with a banner for a cancelled query.

### Configuration Changes

```python
class OrderAdmin(ModelAdmin):
    options = AdminOptions(
        filter_tree=FilterTreeOptions(
            fields=None,                 # None: displayed + list_filter fields, never sensitive
            contains_fields=("number",), # trigram-indexed (or small) text columns
            max_depth=3,
            max_conditions=20,
            max_values=500,              # bound values across the whole tree
            max_length=4096,
            statement_timeout_ms=3000,   # PostgreSQL per-request deadline; None disables
            max_concurrent=2,            # tree queries in flight per model and process
            contains_scan_rows=1_000_000,
            capped_count=10_000,
            capped_count_rows=1_000_000, # used when count_estimate_threshold is None
            table_size_ttl=300,          # seconds the table-size signal is cached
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
- **Apply.** The apply request uses `hx-sync` with `replace` (Cost guard, item 3), so a second
  apply aborts the first in the browser.
- **WCAG 2.1 AA.** Contrast in both themes, text labels for AND / OR (colour is never the only
  cue), 24 px minimum targets, usable at 320 px width. Visual baselines in both themes.
- **No new JS dependency**; a small script in `static/js/`, plus the list-level 4xx swap handler.
  New `data-testid`s follow the `<view>-<element>` pattern and go into the table in `CLAUDE.md`
  with the story that adds them: `filter-tree-toggle`, `filter-tree`, `filter-tree-group`,
  `filter-tree-condition`, `filter-tree-add-condition`, `filter-tree-add-group`,
  `filter-tree-apply`, `filter-tree-count` (st-filter-03); `filter-tree-error`,
  `filter-tree-clear`, `filter-tree-busy`, `list-query-cancelled` (st-filter-02, which renders
  them first).

## Edge Cases & Error Handling

| Case | Handling |
|---|---|
| `ft` longer than `max_length` | 400 "This filter is too long (more than 4096 characters)."; not decoded |
| Not base64url, not JSON, wrong shape, unknown `v` | 400 "This filter link is damaged." with the clear link |
| Depth, condition count or bound-value count over the limit | 400 naming the limit and its value |
| Unknown or non-whitelisted field, sensitive field | 400 naming the field (the field name, which the user sent, is echoed escaped; nothing about the model is revealed beyond that it is not filterable) |
| Operator not valid for the type | 400 naming field and operator |
| Value of the wrong JSON kind (object, boolean for a number, `null`) | 400 naming the field (`bad_value`) |
| Value that does not coerce | 400 naming the field (same coercion messages as the sidebar) |
| `contains` term under 3 characters, or on a large or unknown-size table without declaration | 400 naming the field |
| Empty group | 400 |
| `in` with more than 100 values | 400 (existing cap) |
| Adapter without `supports_filter_tree` | 400 "Advanced filters are not available for this list." |
| Concurrency cap full | 429 with the busy banner; no query runs |
| Any 400 / 429 on a full page | Full list layout, empty table, error or busy banner, clear link (400), saved-views panel |
| Any 400 / 429 on an HTMX list-body request | List body fragment, swapped by the list-level `htmx:beforeSwap` handler |
| `filter_tree=None` and an `ft` in the URL | Ignored, as any unknown parameter is today |
| Deadline reached | `QueryTimeoutError`, banner, HTTP 200, WARNING log with the shape; no statement after the cancelled one |
| Other database errors | Unchanged `list_error` path |
| Saved view with a stale tree | 400 naming the field; the saved-views panel still renders so the view can be deleted |
| Total above the cap | Pager shows "10,000+"; page links end at the cap |
| Timeout on SQLite / MySQL | Not applied in stage 1; documented |

All new user-facing messages go through the i18n catalogue like the existing filter messages.

## Migration & Backward Compatibility

No migration. The feature is off unless `filter_tree` is set. `FilterOp` gains members, which is
additive for callers. The widened `filters` annotations accept everything they accepted before.
Third-party adapters never receive a `FilterGroup` because of `supports_filter_tree`, and
`normalize_filters` keeps its return type, so adapters written to `docs/api/adapters.md` are
unaffected. `URL_FILTER_OPS` keeps its members. The sidebar's behaviour (drop bad values, keep
the rest) is unchanged.

Two changes reach lists without a tree, each in its own commit with a CHANGELOG entry: the count
subquery of `SQLModelAdapter` loses its `ORDER BY` (same totals, cheaper), and list search escapes
`%`, `_` and `\` (a search for `50%` no longer matches `500`).

## Rollout

| Stage | Story | What ships | Gate |
|---|---|---|---|
| 0 | st-filter-01 | This SDD | Owner approval |
| 1 | st-filter-02 | Types, parser, value contract, compiler, limits, escaped `contains` (tree and search), count without `ORDER BY`, table-size signal, `contains` guard, capped count, concurrency cap, PostgreSQL deadline and `QueryTimeoutError`, invalid-tree rendering; URL only, no UI; off by default | Scenarios pass on SQLite and PostgreSQL; fuzz test; 100% patch coverage |
| 2 | st-filter-04 | Tree shapes in `scripts/loadtest_scale.py`, first baseline file in `examples/erp/loadtest/baselines/`, numbers in `docs/guides/performance.md` | Ship ceilings met (below) |
| 3 | st-filter-03 | Builder UI, `ft` on search, saved views, docs and screenshots | E2E and WCAG checks; not released before stage 2 passes |
| 4 | follow-up | SQLite interrupt via progress handler, MySQL/MariaDB timeouts, optional startup check that declared `contains_fields` have a trigram index on PostgreSQL | Probe like Appendix A.4 per driver |

The builder is not enabled in a release until stage 2 has met its ship ceilings; that is the
epic's "ships with limits and a budget, or not at all".

## Performance Budget Method

The numbers in Appendix A are server-side EXPLAIN timings on a warm cache. They justify the
limits and the guard; they are **not** the budget. The budget is an HTTP p95 under load, set
by st-filter-04 as follows.

1. **One application, one harness.** The baseline `B` and every tree shape are measured on the
   scalability app (`tests/e2e/apps/scalability.py`) with `scripts/loadtest_scale.py`, on its
   `postgres` and `postgres-trgm` configurations, in the same run, with its idle gate (load
   average, CPU idle, held). `B` is the p95 of the list page with one sidebar filter on an indexed
   column (`warehouse_id = 3`) and no tree. No budget number is written before that run exists.
   The ep-bench-01 run (st-bench-04, the shared 1-million-row app through one Locust scenario) is
   an **external cross-check only**: its HyperAdmin p95 for the same kind of request is recorded
   next to `B` to show the two harnesses agree in order of magnitude, and never enters a budget.
2. **Shapes**, each a fixed URL on the scalability app, built only from operators this design
   allows:
   - T1: the same predicate as `B` written as a 1-condition tree (the difference from `B` is the
     cost of parsing and compiling a tree)
   - T5: 5 conditions, AND only, indexed (S3)
   - T5-or: 5 conditions with one OR group, indexed (S5)
   - T20: 20 conditions (the limit), indexed (S6)
   - T-rare: an unindexed range that matches few rows (the `ORDER BY pk LIMIT` walk; S8)
   - T-scan: a tree with an unindexed column that matches nothing (expected to hit the deadline)
   - T-contains: `contains` on a text column, with `pg_trgm` and declared; without it the request
     must be refused with 400
   - T-crowd: T1 measured while 8 concurrent clients send T-scan requests to the same list
3. **Ship gate (stage 3 is blocked until it passes).** Ceilings stated here as policy:

   | Shape | Ceiling on the first measured p95 | When it is exceeded |
   |---|---|---|
   | T1 | `1.2 x B` | The tree parsing or compiling path is too slow: fix it; stage 3 is blocked |
   | T5, T5-or | `2 x B` | Investigate the plan; stage 3 is blocked |
   | T20 | `2 x B` | Lower the default `max_conditions` to the largest condition count that passes, record it in the SDD and the guide |
   | T-rare | `statement_timeout_ms / 2` | Not a reason to raise the deadline: document in the guide that such shapes need an index; stage 3 is blocked only if T-rare requests are cancelled by the deadline |
   | T-scan | every request ends within `statement_timeout_ms + O`, answers 200 with the cancel banner | Fix the deadline handling; stage 3 is blocked |
   | T-contains (indexed) | `2 x B` | As T5 |
   | T-crowd | T1's p95 during the crowd within its own ceiling (`1.2 x B`), and the excess T-scan requests answered 429 | Lower the default `max_concurrent`; stage 3 is blocked until it passes |

   `O` is the per-request overhead outside the database (the `set_config` round trips, rendering,
   the harness), measured in the same run as the p95 of request time minus database time on T1
   and recorded; it is not a fixed number.
4. **Regression gate (every later run).** The first passing run records each shape's p95 in the
   baseline JSON in `examples/erp/loadtest/baselines/`, with the machine, date, data size and
   PostgreSQL settings. A later run fails, naming the shape, when a shape exceeds
   `k x` its own recorded p95, with `k = max(1.5, p95 of B over 5 runs / median of B over 5
   runs)` measured in the recording run so that noise does not trip the gate. The ceilings of the
   ship gate stay in force as well.
5. **Recorded.** The p95 per shape, `B`, `O`, `k` and the ep-bench-01 cross-check go into
   `docs/guides/performance.md`.

## Open Questions

- [ ] Status for a cancelled query: 200 with a banner (proposed) or 503. 503 is more honest for
      monitoring; 200 keeps the builder usable and avoids the request-failure toast
      (`request_errors.js` reacts to 5xx).
- [ ] Should the deadline apply to every list query, not only to trees? Search alone can scan a
      large table (S14 is the search shape).
- [ ] `ne` as `IS DISTINCT FROM` and NOT as `IS NOT TRUE` (complement semantics, proposed) versus
      plain SQL `<>` / `NOT` (NULL rows silently excluded). `IS NOT TRUE` measured the same plans
      as `NOT` (S11/S12 against S11p/S12p); `IS DISTINCT FROM` was measured only inside S3 and S6,
      not against `<>`.
- [ ] Capped count: apply to sidebar-filtered lists too, or keep it to trees in this epic?
- [ ] Should `max_concurrent` be per user as well as per model? Per model is simpler and bounds
      the pool; per user would stop one user from taking both slots.
- [ ] Re-measure with the seeder's skewed foreign keys (`hyperadmin.loadtest`) instead of the
      uniform data used in Appendix A.

## Decision Log

| Decision | Rationale | Alternatives considered |
|---|---|---|
| One `ft` parameter, base64url JSON | Survives copy-paste and WAFs; same technique as cursors; 718 characters for 20 conditions | Percent-encoded JSON (breaks in chat apps, trips WAF rules); flattened parameters (long, implicit order) |
| Depth 3, 20 conditions, 500 bound values, 4096 characters | Readability, URL size and SQLite's host-parameter limit, not planner cost (0.18 ms planning at 20 conditions) | Depth 2 (too tight for `A AND (B OR (C AND D))`); 50 conditions (no screen holds them); a minimum SQLite version instead of a value cap |
| No range operators on text | Lexical ranges on codes are rarely meant; keeps the operator table small | Offer `gt`/`lt` on text |
| Typed value contract before coercion | `coerce_filter_value` takes strings; JSON numbers and booleans would crash it | Coerce whatever arrives |
| Date-only bounds per operator | `gt` a day must exclude that day; the sidebar helper handles only `exact` and `lte` | Reuse `_FieldContext.conditions` |
| Escaped `contains` with `ESCAPE '\'`, adopted by search | A literal `%` or `_` must match itself on every dialect, SQLite included | Escape only in the tree (two rules for one operator) |
| All-or-nothing 400, full list layout on a full page | Dropping one condition changes the meaning of a tree in either direction; a broken shared link must be recoverable | Sidebar behaviour (drop and continue); a bare error page |
| Tree as one element of `filters`, widened annotations | No new argument; `get_queryset` scope stays outside; callers unaffected | A new `tree=` argument on `list()` |
| `normalize_filters` unchanged, `normalize_filter_nodes` added | Custom adapters keep the documented contract | Let `normalize_filters` pass groups through |
| `supports_filter_tree` capability flag | Third-party adapters never receive a type they do not know | Raising inside unknown adapters |
| `set_config('statement_timeout', :ms, true)` with the time left before each statement | Transaction-scoped (measured not to leak), value bound; bounds the whole request, not each statement | One fixed timeout per statement (two or three timeouts per request); session `SET` (leaks across pooled connections and PgBouncer); driver-side timeouts (leave the query running on the server) |
| 3,000 ms default | Policy: an interactive page within a few seconds, far below the 30 s pool timeout | A value derived from measurements that do not cover cold caches |
| Per-model concurrency cap, non-blocking, 429 | Per-request limits do not bound how many tree queries hold connections | No cap; queueing (holds the request open instead) |
| Typed `QueryTimeoutError` from the adapter | The view stays free of driver details | Checking SQLSTATE in the view |
| Refuse undeclared `contains` on tables of 1,000,000 rows or more, or of unknown size | On like-for-like count plans text scans cost about 7x to 15x a numeric scan of the same table (S10, S14 vs S13, parallel and serial); trigram makes them free (S10t, S14t) | Refuse every unindexed operator (numeric scans are cheap and bounded by the deadline); introspect indexes per request |
| Cached table-size signal: `reltuples` on PostgreSQL (non-positive = large), bounded probe elsewhere | Never counts a whole table to decide; one lookup per 5 minutes | `estimate_row_count` as is (uncached, exact count fallback, shared attribute) |
| Capped count with its own default threshold | 1.7 ms vs 34 ms (123 ms as emitted today) for 958,239 matches; on by default | Rely on `count_estimate_threshold` (off by default); planner estimate under the tree (off by 12x; 120 for empty results) |
| Count without `ORDER BY` for every list | Same total; the ordered form walks the primary key on broad matches (S1: 119 ms vs 14 ms) | Keep the ordered count |
| Budget measured on one app with one harness; ep-bench-01 as a cross-check | A baseline from another app and harness is not comparable | `k x B` with `B` from ep-bench-01 |
| Ship ceilings per shape plus a recorded-p95 regression gate | A single multiplier on `B` would fail shapes that are legitimately costlier on their first run, with no rule for what to do | One `k x B` for every shape |
| Off by default, UI after the budget | The epic's condition for shipping | Ship the UI first |

---

## Appendix A: Measurements

### A.1 Setup

- **Date:** 2026-12-01. This is the second run: the first run measured S3, S5 and S6 with range
  operators on `sku` and with `<>`, which this design does not allow, and timed its count without
  the `ORDER BY` the adapter emits. Every number below comes from the second run.
- **Machine:** Apple M3 Pro (11 cores, 18 GB RAM), macOS (Darwin 25.5.0), Docker 29.10.1
  with a 9-CPU VM. The host was **not idle**: load average 2.2 at the start, rising to 14.8 during
  the runs (other jobs on the same host), and the idle gate of `scripts/loadtest_scale.py` was not
  applied. Treat the timings as relative evidence (index versus scan, one plan versus another),
  not as absolute latencies.
- **Database:** `postgres:17` image (PostgreSQL 17, aarch64), started with
  `-c shared_buffers=512MB -c work_mem=16MB`, `max_parallel_workers_per_gather = 2` (default)
  except for the serial rows, which set it to 0 for the session. A throwaway container, removed
  after the runs.
- **Data:** the scalability schema of `tests/e2e/apps/scalability_models.py` (same tables,
  columns and indexes: unique `sku`, indexes on `supplier_id` and `warehouse_id`, no index on
  `name` or `price`), generated directly with SQL (A.6) at 1,200,000 `e2e_sc_product` rows,
  600 suppliers and 5 warehouses, then `VACUUM ANALYZE`. Values follow the shapes of
  `build_plan` (`SKU-0000000`, `Product 0000000`, price uniform in 1 to 500), but foreign keys are
  **uniform**, not the seeder's pool sampling. The product table with its indexes is 166 MB,
  so it fits in `shared_buffers`: every timing is **warm-cache**.
- **Method:** each query run 5 times with `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` through
  psycopg 3.3.6; the table shows the median server-side execution time, the buffers (shared
  hit + read) of the last run and the planning time of the page query. Network, driver,
  SQLAlchemy and rendering are not included. A.5 uses a second method for all of its forms
  (stated there).
- **Query templates.** The page and the "as emitted" count are what `SQLModelAdapter.list`
  emits today for the default sort on the primary key (ordering applied before the count
  subquery is built); the "no `ORDER BY`" count is the form this design proposes:

```sql
-- page
SELECT id, sku, name, price, supplier_id, warehouse_id FROM e2e_sc_product
WHERE <where> ORDER BY id LIMIT 20 OFFSET 0;
-- count as emitted today (SQLModelAdapter)
SELECT count(*) FROM (SELECT id, sku, name, price, supplier_id, warehouse_id
                      FROM e2e_sc_product WHERE <where> ORDER BY id) AS anon_1;
-- count without ORDER BY (proposed; also SQLAlchemyAdapter's form today)
SELECT count(*) FROM (SELECT id, sku, name, price, supplier_id, warehouse_id
                      FROM e2e_sc_product WHERE <where>) AS anon_1;
-- planner estimate
EXPLAIN (FORMAT JSON) SELECT 1 FROM e2e_sc_product WHERE <where>;
```

### A.2 Results

| Key | Shape | Rows matched | Planner estimate | Page ms | Page buffers | Page plan | Count ms as emitted (plan) | Count ms, no `ORDER BY` (plan) |
|---|---|---:|---:|---:|---:|---|---|---|
| S1 | 1 condition, indexed (today's sidebar filter) | 240,154 | 238,000 | 0.03 | 4 | Index Scan pkey | 119.40 (Index Scan pkey) | 13.67 (Gather, Index Only Scan warehouse_id) |
| S2 | AND of 2, indexed, selective | 394 | 394 | 5.95 | 873 | Index Scan pkey + filter | 5.13 (Sort, BitmapAnd) | 4.73 (BitmapAnd) |
| S3 | AND of 5, indexed | 512 | 787 | 3.27 | 413 | Index Scan pkey + filter | 6.96 (Sort, BitmapAnd) | 5.63 (BitmapAnd) |
| S4 | OR of 2, indexed | 2,002 | 1,986 | 1.17 | 129 | Index Scan pkey + filter | 2.20 (Sort, **BitmapOr**) | 2.59 (**BitmapOr** supplier_id, sku) |
| S5 | 5 conditions with one OR group, indexed | 522 | 525 | 2.17 | 309 | Index Scan pkey + filter | 6.12 (Sort, BitmapAnd over BitmapOr) | 4.88 (BitmapAnd over **BitmapOr**) |
| S6 | 20 conditions (the limit), two OR groups, indexed | 9,610 | 6,128 | 0.53 | 26 | Index Scan pkey + filter | 12.49 (Sort, BitmapOr) | 13.14 (**BitmapOr**, 8 index scans) |
| S7 | OR with an unindexed column | 4,436 | 4,308 | 0.31 | 53 | Index Scan pkey + filter | 24.87 (Gather Merge, Seq Scan) | 25.91 (Gather, Seq Scan) |
| S8 | 1 condition, unindexed, rare match | 217 | 145 | 16.79 | 3,447 | Gather Merge, Index Scan pkey | 18.79 (Gather Merge, Seq Scan) | 20.53 (Gather, Seq Scan) |
| S9 | `contains` on name, no trigram index | 1,440 | 120 | 38.23 | 1,478 | Gather Merge, Index Scan pkey | 131.26 (Gather Merge, Seq Scan) | 131.50 (Gather, Seq Scan) |
| S10 | `contains` on name, no match | 0 | 120 | 165.85 | 17,549 | Gather Merge, Index Scan pkey | 138.18 (Gather Merge, Seq Scan) | 142.10 (Gather, Seq Scan) |
| S11 | negated group of an indexed equality (`IS NOT TRUE`) | 959,846 | 962,000 | 0.03 | 4 | Index Scan pkey | 162.28 (Index Scan pkey) | 46.14 (Gather, Index Only Scan warehouse_id) |
| S11p | S11 written as plain `NOT (...)` | 959,846 | 962,000 | 0.02 | 4 | Index Scan pkey | 144.74 (Index Scan pkey) | 31.89 (Gather, Index Only Scan warehouse_id) |
| S12 | negated OR group, indexed (`IS NOT TRUE`) | 958,239 | 960,408 | 0.04 | 4 | Index Scan pkey | 171.42 (Index Scan pkey) | 45.71 (Gather, Seq Scan) |
| S12p | S12 written as plain `NOT (...)` | 958,239 | 960,408 | 0.01 | 4 | Index Scan pkey | 158.47 (Index Scan pkey) | 39.58 (Gather, Seq Scan) |
| S13 | 1 condition, unindexed, no match | 0 | 120 | 44.97 | 17,540 | Gather Merge, Index Scan pkey | 22.14 (Gather Merge, Seq Scan) | 18.87 (Gather, Seq Scan) |
| S14 | OR of `contains` on 2 columns, no match (the search shape) | 0 | 240 | **657.85** | 14,496 | Index Scan pkey + filter (not parallel) | 207.17 (Gather Merge, Seq Scan) | 212.08 (Gather, Seq Scan) |
| S15 | AND of indexed equality and unindexed range | 482 | 509 | 2.84 | 487 | Index Scan pkey + filter | 29.93 (Gather Merge, Bitmap Heap Scan warehouse_id) | 26.56 (Gather, Bitmap Heap Scan warehouse_id) |
| S10 serial | S10, `max_parallel_workers_per_gather = 0` | 0 | 120 | 416.66 | 14,496 | Index Scan pkey + filter | 328.85 (Sort, Seq Scan) | 389.62 (Seq Scan) |
| S13 serial | S13, parallelism off | 0 | 120 | 90.42 | 14,496 | Index Scan pkey + filter | 46.81 (Sort, Seq Scan) | 43.04 (Seq Scan) |
| S14 serial | S14, parallelism off | 0 | 240 | 662.85 | 14,496 | Index Scan pkey + filter | 736.79 (Sort, Seq Scan) | 636.94 (Seq Scan) |
| S9t | S9 with `pg_trgm` GIN on name | 1,440 | 120 | 1.09 | 174 | Sort over Bitmap Heap Scan name_trgm | 0.99 (Sort, Bitmap Index Scan name_trgm) | 0.81 (Bitmap Index Scan name_trgm) |
| S10t | S10 with `pg_trgm` GIN on name | 0 | 120 | 0.01 | 3 | Sort over Bitmap Heap Scan name_trgm | 0.01 | 0.01 (Bitmap Index Scan name_trgm) |
| S14t | S14 with `pg_trgm` GIN on sku and name | 0 | 240 | 0.01 | 6 | Sort over BitmapOr (sku_trgm, name_trgm) | 0.01 | 0.01 (BitmapOr) |
| S16t | `contains` with a 2-character term, `pg_trgm` GIN | 67,042 | 84,848 | 0.25 | 14 | Index Scan pkey + filter | 159.81 (Gather Merge, Seq Scan) | 134.68 (Gather, Seq Scan; index unusable) |

Planning time of the page query was 0.02 to 0.25 ms for every shape, 0.18 ms for the
20-condition S6.

What the table shows:

- **The count as emitted today is the expensive part on broad matches.** With `ORDER BY id` inside
  the count subquery the planner walks the primary key over every matching row (S1, S11, S12:
  119 to 171 ms); without it the same counts take 14 to 46 ms. On selective shapes the ordering
  adds a Sort node and costs little. Hence consequence 3.
- **The planner uses BitmapOr for an OR on indexed columns** (S4, S5, S6 counts), and BitmapAnd
  for ANDs. An OR that includes an unindexed column turns the count into a sequential scan (S7).
- **The page query, not the count, is the risk when few or no rows match.** With
  `ORDER BY id LIMIT 20` the planner walks the primary key and filters until it has 20 rows; when
  few or none match it reads the whole table in pk order (S13: 45 ms page against a 19 ms count;
  S14: 658 ms, not parallel, against a 212 ms count). When an indexed range narrows the walk
  (S3, S5 with `id` ranges) the page stays at 2 to 3 ms.
- **Text scans are the expensive scans.** On the same plan shape (parallel sequential scan
  counts) one `ILIKE` costs 7.5x a numeric predicate (S10 142 ms vs S13 19 ms) and two cost 11x
  (S14 212 ms); with parallelism off, 9x and 15x (S10 390 ms, S14 637 ms vs S13 43 ms). Page
  timings are not used for this ratio: the S14 page lost parallelism (the planner chose a
  non-parallel Index Scan), so its 658 ms mixes the cost of `ILIKE` with the loss of parallel
  workers. A trigram index removes the cost (S9t, S10t, S14t) except for terms under 3
  characters (S16t).
- **`IS NOT TRUE` plans like `NOT`** (S11/S12 against S11p/S12p: same plans; the timing
  differences are within the noise of this loaded host).
- **Planner estimates under a tree are unreliable exactly where it matters**: 12x low on a
  `contains` (S9), 120 instead of 0 for empty results (S10, S13), 36% low on the 20-condition
  tree (S6). They are good for broad indexed predicates (S1, S11, S12).
- On this warm, 1.2-million-row table nothing exceeded 0.75 s. Cold caches and larger tables are
  not measured here, and the 3 s default deadline does not rest on them.

### A.3 Shapes (exact `WHERE` clauses)

Every shape uses only operators the design allows for the column's type (`sku` and `name` are
text: `eq`, `ne`, `in`, `contains`, `isnull`; `id`, `price`, `supplier_id`, `warehouse_id` are
numeric or foreign keys). `ne` is written as `IS DISTINCT FROM`, a negated group as
`(...) IS NOT TRUE`, as the tree compiles them.

```sql
-- S1   warehouse_id = 3
-- S2   supplier_id = 17 AND warehouse_id = 3
-- S3   supplier_id IN (17, 18, 19) AND warehouse_id = 3 AND id >= 100000
--      AND id < 900000 AND supplier_id IS DISTINCT FROM 18
-- S4   supplier_id = 17 OR sku = 'SKU-0500000'
-- S5   warehouse_id = 3 AND id >= 100000 AND id < 900000
--      AND (supplier_id = 17 OR supplier_id = 42 OR sku = 'SKU-0500000')
-- S6   warehouse_id IN (1, 2, 3, 4) AND id >= 100 AND id < 1190000
--      AND (supplier_id = 3 OR supplier_id = 17 OR supplier_id = 42 OR supplier_id = 99
--           OR supplier_id = 150 OR supplier_id = 201 OR supplier_id = 333 OR supplier_id = 404)
--      AND (warehouse_id = 1 OR warehouse_id = 2 OR warehouse_id = 3 OR sku = 'SKU-0500000'
--           OR sku = 'SKU-0600000' OR sku = 'SKU-0700000')
--      AND supplier_id IS DISTINCT FROM 500 AND supplier_id IS NOT NULL
--      AND warehouse_id IS NOT NULL
--      (20 conditions: 1 + 2 + 8 + 6 + 3; depth 2)
-- S7   supplier_id = 17 OR price > 499.0
-- S8   price > 499.9
-- S9   name ILIKE '%0123%'
-- S10  name ILIKE '%zzz%'
-- S11  (warehouse_id = 3) IS NOT TRUE
-- S11p NOT (warehouse_id = 3)
-- S12  (supplier_id = 17 OR warehouse_id = 3) IS NOT TRUE
-- S12p NOT (supplier_id = 17 OR warehouse_id = 3)
-- S13  price > 1000
-- S14  sku ILIKE '%zzz%' OR name ILIKE '%zzz%'
-- S15  warehouse_id = 3 AND price >= 100 AND price <= 101
--      (measured as BETWEEN, which PostgreSQL rewrites to the same two comparisons)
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
`p = '%zzz%'`), in two forms:

```sql
-- form 1 (first run)
SET LOCAL statement_timeout = '100ms';                    -- inside the session's transaction
-- form 2 (second run; the form this design uses)
SELECT set_config('statement_timeout', :ms, true);       -- :ms = '100', bound
<the query>
-- rollback, then on the same session and pooled connection:
SHOW statement_timeout;
SELECT 1;
```

| Driver | Form | Untimed | Cancelled after | SQLAlchemy exception | `exc.orig` | SQLSTATE | Next transaction | Connection usable |
|---|---|---:|---:|---|---|---|---|---|
| asyncpg 0.32.0 | `SET LOCAL` | 588 ms | 102 ms | `sqlalchemy.exc.DBAPIError` | `sqlalchemy.dialects.postgresql.asyncpg.Error` (cause `asyncpg.exceptions.QueryCanceledError`) | `57014` | `statement_timeout = 0` | yes |
| psycopg 3.3.6 | `SET LOCAL` | 562 ms | 101 ms | `sqlalchemy.exc.OperationalError` | `psycopg.errors.QueryCanceled` | `57014` | `statement_timeout = 0` | yes |
| asyncpg 0.32.0 | `set_config(..., true)` | not re-measured | 101 ms | `sqlalchemy.exc.DBAPIError` | as above | `57014` | `statement_timeout = 0` | yes |
| psycopg 3.3.6 | `set_config(..., true)` | not re-measured | 101 ms | `sqlalchemy.exc.OperationalError` | as above | `57014` | `statement_timeout = 0` | yes |

Message on both: `canceling statement due to statement timeout`. The exception classes differ
between drivers; `exc.orig.sqlstate == "57014"` is the common test. These times are client-side
wall clock and include the driver round trip.

### A.5 Capped count versus `COUNT(*)`

```sql
-- capped
SELECT count(*) FROM (SELECT 1 FROM e2e_sc_product WHERE <where> LIMIT 10001) AS c;
```

The full counts are the two count templates of A.1. All three forms were measured with **both**
methods, on the same table in the same run:

- **Server:** `EXPLAIN (ANALYZE, TIMING OFF)`, median of 5 runs (`TIMING OFF` removes the per-row
  timing overhead of `EXPLAIN ANALYZE`, which is large on a 958,239-row scan).
- **Client:** wall clock through psycopg 3.3.6, one warm-up run and then the median of 5.

| Where | Rows | Full count as emitted (`ORDER BY`), server / client | Full count, no `ORDER BY`, server / client | Capped count, server / client |
|---|---:|---:|---:|---:|
| `warehouse_id = 3` | 240,154 | 100.58 / 96.72 ms | 8.19 / 7.41 ms | 0.62 / 1.78 ms |
| `(supplier_id = 17 OR warehouse_id = 3) IS NOT TRUE` (S12) | 958,239 | 123.43 / 127.88 ms | 34.30 / 31.11 ms | 1.67 / 1.19 ms |
| `name ILIKE '%zzz%'` (S10) | 0 | 132.23 / 118.47 ms | 121.60 / 117.56 ms | 146.14 / 148.70 ms (still a full scan) |

`reltuples` for the table read 1,200,000.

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
  the docstring of `_Contains` in `adapters/_search.py`: about 40 ms alone). The escaped
  `LIKE ... ESCAPE '\'` form and the bounded size probe are tested by st-filter-02, not timed here.
- MySQL / MariaDB.
- `IS DISTINCT FROM` against `<>` in isolation (it appears only inside S3 and S6).
- The per-request deadline (time left before each statement) end to end; A.4 measures one
  statement.
- Keyset pages after the first, cold caches, the seeder's skewed data, HTTP latency under
  concurrent load and the concurrency cap. These belong to st-filter-04.
