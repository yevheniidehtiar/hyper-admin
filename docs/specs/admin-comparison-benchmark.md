# SDD: Admin comparison benchmark (method)

| Field | Value |
|---|---|
| Author | HyperAdmin maintainers |
| Status | Draft |
| Issue | st-bench-01, st-bench-02, st-bench-03, st-bench-04 (epic `epic-admin-comparison-benchmark`) |
| Milestone | Admin comparison benchmark |
| Created | 2026-12-01 |
| Last updated | 2026-12-02 |

---

## Problem

People choosing a Python admin ask how the tools compare on a large table, and the only numbers
around are each project's own, measured on different data, machines and settings. HyperAdmin's
own load tests (`scripts/loadtest_scale.py`) measure HyperAdmin alone. Without a shared method a
comparison is an opinion; with one, every cell of the table can be traced to a rule here, and a
maintainer can rerun it and correct their tool's configuration.

This document fixes the rules before any number exists: which tools, which functions, which
numbers, which load, which machine, and what counts as a fair configuration. The harness is
`benchmarks/admin-comparison/`; its `README.md` says how to run it.

## Goals

- One schema, one deterministic seed, one database server and one load scenario for every tool.
- Every tool configured as its documentation recommends for production, with every non-default
  setting published in `benchmarks/admin-comparison/apps/CONFIG.md`.
- A table of requests per second, median, p95, p99 and error rate per function and tool, plus
  peak CPU and memory of the app and the database, with the raw JSON next to it.
- Failures and unsupported functions shown in the table, never left blank.

## Non-Goals

- Ranking features or ergonomics. This measures throughput and latency of the same functions.
- Tuning PostgreSQL per tool, or tuning a tool past what its documentation describes.
- Multi-worker or multi-host deployments: one worker isolates the admin's own cost.
- Running on CI runners: shared runners measure the runner, not the tool.

## BDD Scenarios

```
Scenario: the seed is identical for every contender
  Given the benchmark database is created from the seed script with a fixed random seed
  When  the script is run twice on empty databases
  Then  both databases hold the same row counts and the same values for the same primary keys

Scenario: the indexes are the same for every contender
  Given the seed script has run
  When  the indexes of the main table are listed
  Then  they are exactly the ones named in this document, including the pg_trgm index

Scenario: every contender shows the same list
  Given the shared database is seeded
  When  the first list page of the main model is requested from each contender
  Then  each shows the same rows in the same order for the same sort column
  And   the count(*) of the query, an estimate marked as one, or no total where the tool
        documents that as its fast option
  And   the summary marks every cell that shows an estimate or no total

Scenario: a missing feature is recorded, not hidden
  Given a contender has no substring search or no date filter
  When  its app is built
  Then  the function is listed as "not supported" with a link to the tool's docs

Scenario: the same scenario runs against every contender
  Given a contender's app is running on the seeded database
  When  the benchmark runner starts 20 users for 60 seconds on one function
  Then  it records actions and requests per second, median, p95, p99 and the error rate
  And   it records peak CPU and resident memory of the app process and of the database

Scenario: a busy machine refuses to measure
  Given the one-minute load average is above the gate
  When  the runner is about to start a measurement
  Then  it waits for quiet and gives up after the wait limit, printing the busiest processes
```

## Design

### Contenders

| Lane | Tool | Status |
|---|---|---|
| SQLAlchemy | HyperAdmin | Built (`apps/hyperadmin_app.py`) |
| SQLAlchemy | SQLAdmin | Built (`apps/sqladmin_app.py`), pinned at 0.32.0 |
| SQLAlchemy | Starlette-Admin | Built (`apps/starlette_admin_app.py`), pinned at 1.0.4; no foreign-key filter |
| SQLAlchemy | FastAdmin | Built (`apps/fastadmin_app.py`), pinned at 0.10.0; measured through its JSON API; driver `psycopg` 3 (async), since `asyncpg` refuses the string ids of its detail, edit and delete; the date filter fails on PostgreSQL with either driver (`apps/CONFIG.md`) |
| Baseline | Flask-Admin | Built (`apps/flask_admin_app.py`), pinned at 2.2.1: the tool many users migrate from; WSGI |
| Baseline | Django admin | Built (`apps/django_admin_app.py`, `apps/django_bench/`), pinned at 6.1.3: the reference most users know; unmanaged Django models of the same tables; WSGI |
| Second lane | FastAPI Admin (Tortoise ORM) | Documented, not built now: own ORM, same table definitions |
| Second lane | Piccolo Admin (Piccolo ORM) | Documented, not built now: own ORM, same table definitions |

FastAPI Amis Admin is excluded by the owner's decision.

Each tool is pinned to an exact version with its whole dependency set in
`benchmarks/admin-comparison/envs/<tool>.txt` and installed into its own virtualenv by the runner,
because the tools' pins conflict with each other and with HyperAdmin's development environment.
The version in the table is read from that file. HyperAdmin is measured as released on PyPI, not
from the working tree.

### Schema and seed

`benchmarks/admin-comparison/models.py` holds plain SQLAlchemy 2.0 models (`DeclarativeBase`, no
admin import), shaped after `tests/e2e/apps/scalability_models.py`:

| Table | Rows | Role |
|---|---|---|
| `warehouse` | 5 | Foreign key to a small table |
| `supplier` | 600 | Foreign key to a table too large for one `<select>`; the foreign-key filter |
| `product` | `--rows`, 1,000,000 by default | The main table: every function runs against it |
| `movement` | a quarter of `product` | Rows pointing at products, so delete is not trivially cheap |

`seed.py` draws every value from `random.Random(f"{seed}-{table}")` with a fixed default seed and
writes each row's primary key explicitly, so two runs hold the same values under the same keys.
SKU and name are functions of the primary key (`SKU-0001233`, `Oak Hinge 0001233`), so the load
script can find and re-save a seeded row without reading the database. Rows are streamed with
`COPY`; indexes are built after the load; the sequences are moved past the seeded keys and the
database gets `VACUUM (FREEZE, ANALYZE)` on an autocommit connection. The seed goes into one
template database and each tool gets a fresh copy (`CREATE DATABASE ... TEMPLATE`), so one
tool's writes never reach the next, and every copy starts with the same frozen, all-visible
pages and the same planner statistics.

Indexes (the full list, checked after every seed; the seed fails if the set differs):

| Index | Serves |
|---|---|
| primary keys | detail, edit, delete, list order |
| `ix_product_sku` (unique) | sort by an indexed column |
| `ix_product_name_trgm` (`pg_trgm` GIN on `name`) | substring search |
| `ix_product_created_on` | filter by a date range |
| `ix_product_supplier_id` | filter by a foreign key |
| `ix_product_warehouse_id`, `ix_movement_product_id` | the other foreign keys |

`product.price` has no index on purpose: it is the "sort by an unindexed column" function.

### Database and machine

- PostgreSQL 17 (`postgres:17` image) in Docker on a free local port, removed when the run ends.
  Settings: `shared_buffers=256MB`, `work_mem=16MB`, `effective_cache_size=1GB`,
  `max_connections=200`, the same for every tool. `--database-url` uses a server you run instead.
- The owner's development Mac, lid open, nothing else running. The machine model and CPU count
  are written into every report.

### Functions

The same list for every tool that can do it. A function is what one person's action costs, so a
write includes opening its form.

| Function | Requests |
|---|---|
| Sign in | GET the login page (CSRF token if the tool has one), POST the credentials |
| List, first page | GET the product list, default order |
| List, deep page | GET the page at offset 500,000 (half the table when smaller), or the tool's equivalent (HyperAdmin: offset pagination, its default; `apps/CONFIG.md` says why not cursor) |
| Sort, indexed column | GET the list sorted by SKU, descending |
| Sort, unindexed column | GET the list sorted by price, descending |
| Substring search | GET the list searching five digits of a random product number in `name` |
| Filter by foreign key | GET the list filtered to one random supplier |
| Filter by date range | GET the list filtered to a random inclusive seven-day window of `created_on` |
| Detail | GET a random product's detail page |
| Edit and save | GET a random product's edit form, submit it with new price, stock and date |
| Create | GET the create form, submit a new product |
| Delete | DELETE one product from a pool of rows added for the purpose |

A tool that cannot do a function (no filter UI, no search) gets "not supported" with a link to
its documentation, never a blank. Before the load, the runner sends each function once with a
fixed random seed and checks the answer against the database: a list must show the row the same
SQL query returns first and must not show a row the filter excludes; a write must be visible in
the database. A function that fails the check is reported as failed with the reason and is not
measured, because a fast wrong answer would look like a fast tool.

### Numbers

Per function and tool: median, p95 and p99 response time, error rate (and error count), actions
per second, requests per second and requests per action. An action is every request of one
function, answered as expected, counted by the load script. For a function of two requests
(sign in, edit and save, create: open the page, then submit it), the percentiles are over all
requests of the function together and mix the two; a contender whose function takes a
different number of requests (FastAdmin's create is one) is marked in the table, and
actions per second is the rate to compare.

The rates are bounded by the client. With think time the load is a closed loop: 20 users
waiting 0.4 s on average offer at most 50 actions per second, whatever the tool, so at that
load the latencies are the result and the rates follow from them. The summary prints this
ceiling above the table. Throughput is a separate run without think time (`--wait 0,0`),
whose summary says so.

Every cell carries notes on what is not comparable: a JSON API instead of rendered HTML, a
total that is estimated, cached or absent, Django's change form as the detail page, where
the sign-in checks the password, and a search the trigram index did not serve. For the whole run per tool: peak CPU and
peak resident memory of the app process (with its children, sampled every second with `psutil`)
and of the database container (`docker stats`). Locust measures from the client side, on the
same machine.

### Load shape

- 20 concurrent users, ramp-up 10 s, then a 5 s settle, then 60 s measured per function.
- Think time 0.2 to 0.6 s between a user's actions.
- Every user signs in once before the function starts; for "sign in" itself, signing in is the
  measured action.
- Each function runs twice and the second run counts (the first warms the caches), the
  convention of `scripts/loadtest_scale.py`.
- One uvicorn worker per app, SQLAlchemy's default pool, `asyncpg` (FastAdmin: async `psycopg`,
  see `apps/CONFIG.md`; the WSGI baselines: see the note below).
- Methodology note, the WSGI baselines: Flask-Admin and Django admin are synchronous WSGI apps.
  They run in the same single uvicorn worker behind `a2wsgi`'s `WSGIMiddleware`, each request on
  a thread of a pool of 15: the connection ceiling of SQLAlchemy's default pool (5 + 10) that
  the ASGI tools get, so no tool may hold more database connections than another. Flask-Admin
  uses that same pool and Django one persistent connection per thread (`CONN_MAX_AGE=None`),
  both through `psycopg` 3, since `asyncpg` has no synchronous API. This keeps the HTTP server,
  parser and event loop identical for all six tools; gunicorn (`gthread`) would have put a
  different server in front of two of them, and Django under ASGI runs synchronous views one at
  a time. Details in `apps/CONFIG.md`.
- Page size 25 everywhere (a tool without 25 uses its nearest setting, written in `CONFIG.md`).
- Login on for every tool; the cost of the session check is part of the number.

### Fair configuration

- Each tool runs with its author-recommended production settings. Where a tool documents a slow
  default and a fast option (a count estimate, a disabled total, an index), the fast option is
  used and listed in `CONFIG.md`.
- Same columns in the list, same searchable column, same filters where the tool has them.
- No tool is handicapped by the shared indexes: every search must be SQL the `pg_trgm` index
  serves (Django needs a custom `ILIKE` lookup for it), and the 600-row supplier relation
  loads lazily in every product form, as HyperAdmin does by default. Each run checks the
  search: before the load, `verify.py` sends one search on its own and reads the trigram
  index's scan counter and the product table's sequential-scan counter before and after it
  (after 11 s, the time PostgreSQL takes to publish an idle session's counters). The counts
  go into `results.json` (`search_plan`), and a search the index did not serve is named in the
  summary.
- A total cache only one tool has is not part of its comparison row. HyperAdmin's
  `count_cache_ttl` would answer most of the supplier filter's totals from memory (600 keys),
  so the comparison row runs without it and "HyperAdmin + count cache" is a row of its own,
  with the expected hit rate in its notes (`apps/CONFIG.md`).
- Passwords are hashed with Argon2 by every tool that leaves hashing to the application, so
  sign-in compares like with like. The login backends this benchmark writes run the check in a
  worker thread, as an async application would; HyperAdmin's built-in backend runs it on the
  event loop, as it ships. The WSGI baselines check on 15 threads at once (argon2-cffi
  releases the GIL), so their sign-in uses more than one core; the summary says so.

### Honesty rules

- Pinned versions, published configuration (`apps/*.py`, `apps/CONFIG.md`, `envs/*.txt`).
- Raw JSON of every run next to the table, and the run date on the table.
- Errors and failures shown; HyperAdmin's weak cells are shown too, and a bad number becomes a
  story, not a dropped row.
- The idle gate of `scripts/loadtest_scale.py`: before every measurement the 1-minute load average
  must be below 2.0 and CPU idle above 85 %, held for 60 s; after 25 minutes the run gives up and
  prints the busiest processes. A run without the gate says so on the table.
- Each maintainer gets a review window of at least a week, with their app file and the results,
  before anything is published.

### Data Model Changes

No data model changes in HyperAdmin. The benchmark's own models live in
`benchmarks/admin-comparison/models.py`.

### API / Protocol Changes

No API changes.

### Configuration Changes

No configuration changes. The runner's options are in `benchmarks/admin-comparison/README.md`.

## Edge Cases & Error Handling

| Case | Handling |
|---|---|
| A tool cannot do a function | "not supported" with a docs link in the table |
| A function answers but shows the wrong rows | Failed with the reason, not measured |
| Locust writes no figures (app crashed, timeout) | Failed with the first line of the error |
| An app does not start, or crashes during its checks | Its remaining functions are failed with the reason; the run goes on with the next contender |
| A check's request makes the app drop its connection | Every check request uses a new connection, so the next check reports its own answer |
| The delete pool runs out during a run | Users idle; the count is in the run's JSON (`delete_pool_exhausted`) |
| Docker is not installed | `--database-url` uses a PostgreSQL server you run |
| The host is busy | The idle gate waits, then gives up and prints the busiest processes |
| A run is interrupted | The app, Locust (its whole process group) and the container are stopped, also while the container starts; `results.json` and `summary.md` hold what was measured (`SIGTERM` unwinds like Ctrl-C) |
| A pinned file changes | The contender's virtualenv is recreated (`uv venv --clear`) and synced to exactly the pinned set |

## Migration & Backward Compatibility

No migration required: nothing in the library changes.

## Open Questions

- [ ] Whether the second lane (FastAPI Admin, Piccolo Admin) is published in the same table or a
      separate one.

## Decision Log

| Decision | Rationale | Alternatives considered |
|---|---|---|
| SQLAlchemy lane first, own-ORM tools in a second lane | Same models and seed make the SQLAlchemy tools directly comparable | One table mixing ORMs |
| FastAPI Amis Admin excluded | Owner's decision | Including it in the SQLAlchemy lane |
| PostgreSQL 17 only | The production database of the large-table guide; SQLite numbers mostly measure the file lock | SQLite as well |
| Login on for every tool | An admin without login is not a comparable deployment | Measuring anonymous access |
| Second of two runs counts | Same convention as `scripts/loadtest_scale.py`; the first warms caches | Mean of several runs |
| Correctness check before the load | A wrong fast answer must not win | Status codes only |
| One virtualenv per tool from pinned files | The tools' pins conflict | One shared environment |
| HyperAdmin's count cache in a row of its own | The 600-supplier key space makes a 60 s cache answer most filtered totals; no other contender has one | One row with the cache on; one row with it off only |
| Rates reported with their client-side ceiling, latency as the result | With think time the load is a closed loop, so the rate follows from the think time | Requests per second as the headline figure |
| Flask-Admin and Django admin as baselines | The tools most users know or migrate from | SQLAlchemy-lane tools only |
| WSGI baselines in uvicorn through `a2wsgi`, 15 threads | Same server stack and process model for every tool; 15 threads match the 15-connection ceiling of the async tools' pool | gunicorn with one `gthread` worker; Django as ASGI (serialises sync views) |
| Django searches with a custom `ILIKE` lookup | Its default `icontains` is `UPPER(name::text) LIKE ...`, which the shared trigram index cannot serve; an extra index for one tool would break "same indexes" | Django's `icontains` on a sequential scan; an `UPPER(name)` trigram index for Django only |
| Large foreign keys load lazily in every form | HyperAdmin's default autocomplete loads only the chosen supplier; SQLAdmin (`form_ajax_refs`), Flask-Admin (`form_ajax_refs`) and Django (`autocomplete_fields`) document the same fast option | Each tool's default `<select>` of all 600 suppliers |
