# Contender configuration

Every setting below differs from the tool's default, with the reason and the documentation that
describes it. A setting not listed here is the tool's default. The method is in
[`docs/specs/admin-comparison-benchmark.md`](../../../docs/specs/admin-comparison-benchmark.md).

Shared by every contender (not a tool setting):

| Setting | Value | Why |
|---|---|---|
| Server | `uvicorn` with one worker, `uvloop` + `httptools` (pinned in `envs/<tool>.txt`); the two WSGI tools behind `a2wsgi` with 15 threads | Same server stack, one process to measure (see "Serving the two WSGI baselines") |
| Database driver | `asyncpg`, SQLAlchemy's default pool (5 + 10 overflow); FastAdmin `psycopg` 3 in async mode (see its section); the WSGI tools `psycopg` 3 with at most 15 connections | Same connection ceiling for every tool |
| Foreign key to `supplier` (600 rows) in the product form | Loaded lazily (autocomplete or AJAX), never a `<select>` of every supplier | Each tool's documented option for a large related table; HyperAdmin does this by default |
| Schema and indexes | `models.py`, `models.INDEXES` (checked after every seed) | The numbers differ because of the admin, not the data |
| Template database | `VACUUM (FREEZE, ANALYZE)` after the load, before any copy | Each contender's copy (`CREATE DATABASE ... TEMPLATE`) starts with every page frozen and all-visible and with the same planner statistics, so no tool pays for hint bits or a first vacuum under load |
| Login | On, one user `bench`, password hashed with Argon2 (`argon2-cffi` defaults) | An admin without login is not a comparable deployment |
| Argon2 check in the login backends this benchmark wrote (SQLAdmin, Starlette-Admin, FastAdmin) | In a worker thread (`anyio.to_thread.run_sync`) | The check is CPU-bound and blocks an event loop; an async application runs it off the loop. HyperAdmin's built-in `SessionAuthBackend` checks on the event loop, and is measured as it ships (see "Where the password is checked") |
| Main list columns | id, SKU, name, price, created on, supplier | Same columns, same relation shown |
| Search | `Product.name`, substring (`ILIKE '%term%'`), served by the `pg_trgm` GIN index | Same searchable column. Checked per run: `verify.py` sends one search and reads the index and table scan counters around it (`search_plan` in `results.json`; a search the index does not serve is named in the summary) |
| Page size | 25 | Method rule |

## HyperAdmin 1.0.0

App: [`hyperadmin_app.py`](hyperadmin_app.py). Pins: [`../envs/hyperadmin.txt`](../envs/hyperadmin.txt).

| Setting | Value | Default | Why | Docs |
|---|---|---|---|---|
| `HyperAdminSettings.items_per_page` | `25` | `10` | Page size of the method | [Application settings](https://yevheniidehtiar.github.io/hyper-admin/api/application/) |
| `HyperAdminSettings.create_tables` | `False` | `True` | The seed creates the schema; HyperAdmin creates only its own auth tables at start-up | [Application settings](https://yevheniidehtiar.github.io/hyper-admin/api/application/) |
| `HyperAdminSettings.auto_discover` | `False` | `True` | The four models are registered explicitly | [Application settings](https://yevheniidehtiar.github.io/hyper-admin/api/application/) |
| `HyperAdminSettings.user_cache_ttl` | `60` | `0` | Documented production setting: the signed-in user and its permissions are read once a minute, not on every request | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |
| `auth_backend` | `SessionAuthBackend` (built-in login, CSRF-protected form) | none | Login on | [Authentication](https://yevheniidehtiar.github.io/hyper-admin/api/auth/) |
| `ProductAdmin.list_display` | the shared columns | all columns | Same columns for every tool | [Views](https://yevheniidehtiar.github.io/hyper-admin/api/views/) |
| `ProductAdmin.list_select_related` | `["supplier"]` | `None` | The supplier column is loaded in the list query, not per row | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |
| `ProductAdmin.search_fields` | `["name"]` | every string column | Same searchable column | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |
| `ProductAdmin.list_filter` | `supplier_id`, `DateRangeFilter("created_on", presets=())` | none | The two filters of the method | [Filters](https://yevheniidehtiar.github.io/hyper-admin/guides/filters/) |
| `ProductAdmin.count_estimate_threshold` | `100_000` | `None` | Documented fast option: an unfiltered list of 100,000 rows or more shows the planner's estimate, marked `~`, instead of `count(*)`. Why not the guide's `1_000_000`: see below | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |
| `ProductAdmin.count_cache_ttl` | `0` (the default) in the comparison row; `60` in the separate "HyperAdmin + count cache" row | `0` | See below | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |

Why the estimate threshold is 100,000. The guide recommends "around `1_000_000` on tables that
large", and the estimate applies to a table the planner estimates at that many rows or more.
The seeded table is exactly 1,000,000 rows, so at `1_000_000` the estimate would apply or not
depending on whether the planner's sample lands a few rows above or below. `100_000` makes the
documented behaviour certain at the method's size; it changes nothing for a search or a
filter, which count exactly at any threshold. The other tools' equivalents are used too:
Flask-Admin's `simple_list_pager` shows no total at all, Django's `show_full_result_count`
drops the second count.

The count cache is a row of its own. No other contender caches a total, and the method's key
space is small: the supplier filter draws from 600 suppliers, so at about 45 requests a second
a 60-second cache would answer most filtered totals while every other tool runs `count(*)`.
The comparison row (`hyperadmin`) therefore runs with the cache off. The guide's option is
published beside it as "HyperAdmin + count cache" (`hyperadmin_cached`: the same app with
`BENCH_COUNT_CACHE_TTL=60`, measured on the search and the two filters only). Expected cache
hits, for `k` keys at `r` requests a second and a TTL of `t` seconds, are `x / (1 + x)` with
`x = r * t / k` (`tools.cache_hit_rate`); the summary prints them from the measured rate. At
45 requests a second:

| Function | Keys | Expected cache hits |
|---|---:|---:|
| Filter by foreign key | 600 suppliers | about 82 % |
| Filter by date range | 2,183 seven-day windows | about 55 % |
| Substring search | 100,000 five-digit terms | about 3 % |

Pagination of the deep page: offset. HyperAdmin runs with `pagination_mode="offset"`, the
default, so "List, deep page" is `?page=20001` (a 1,000,000-row table): an `OFFSET 500000`
query, the same work every other contender does for that page. The guide's
`pagination_mode="cursor"` is not used, for two reasons. It cannot open a page by number
(`?page=N` is ignored; page 20,001 is reached by clicking Next 20,000 times), so it cannot do
this function as the method defines it. And it needs `SQLModelAdapter`, while this app uses
`SQLAlchemyAdapter` over the plain SQLAlchemy models every tool shares; with that adapter a
cursor request falls back to a numbered `OFFSET` page anyway
([Deep pages](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/#deep-pages)).
The deep-page row therefore measures `OFFSET`, which no contender avoids.

Where the password is checked. HyperAdmin's built-in `SessionAuthBackend` verifies Argon2
synchronously on the event loop, so concurrent sign-ins wait for each other on one core. The
number is shown as it ships, and the summary's sign-in notes say so.

## SQLAdmin 0.32.0

App: [`sqladmin_app.py`](sqladmin_app.py). Pins: [`../envs/sqladmin.txt`](../envs/sqladmin.txt).

| Setting | Value | Default | Why | Docs |
|---|---|---|---|---|
| `authentication_backend` | `PasswordAuth`: one user row in `sqladmin_user`, Argon2 check in `login()`, session flag in `authenticate()` | none | SQLAdmin leaves the credential check to the application; this is the documented backend shape with the same hash HyperAdmin uses | [Authentication](https://aminalaee.github.io/sqladmin/authentication/) |
| `ProductView.column_list` | the shared columns | all columns | Same columns for every tool | [Model view](https://aminalaee.github.io/sqladmin/configurations/) |
| `ProductView.column_searchable_list` | `[Product.name]` | none (no search box) | Same searchable column | [Model view](https://aminalaee.github.io/sqladmin/configurations/) |
| `ProductView.column_sortable_list` | id, SKU, price, created on | none (no sorting) | The two sort functions need SKU and price | [Model view](https://aminalaee.github.io/sqladmin/configurations/) |
| `ProductView.column_filters` | `ForeignKeyFilter(supplier_id)`, two `OperationColumnFilter(created_on)` | none | The two filters of the method; a date range is two operation filters (after, before) | [Model view filters](https://aminalaee.github.io/sqladmin/configurations/) |
| `ProductView.page_size` | `25` | `10` | Page size of the method | [Model view](https://aminalaee.github.io/sqladmin/configurations/) |
| `ProductView.form_ajax_refs` | `supplier` by name | none (a `<select>` of every supplier) | Documented option for a relation to a large table: the form loads the chosen supplier, not all 600, as HyperAdmin's autocomplete does above its preload threshold | [Model view](https://aminalaee.github.io/sqladmin/configurations/#form-options) |
| `SupplierView`, `WarehouseView`, `MovementView` `column_list` | their own columns | all columns | Registered so the relations render as links, as in HyperAdmin | [Model view](https://aminalaee.github.io/sqladmin/configurations/) |

Known differences, recorded rather than hidden:

- SQLAdmin's list always runs an exact `count(*)`; it documents no estimate or cached total.
- SQLAdmin has no CSRF token on its forms, so its sign-in and saves are one field shorter.
- SQLAdmin's operation filters compare strictly (`greater_than`, `less_than`), so the
  inclusive seven-day window of the method is sent as "after the day before" and "before the
  day after" (`tools.py`); the rows returned are the same.

## Starlette-Admin 1.0.4

App: [`starlette_admin_app.py`](starlette_admin_app.py). Pins:
[`../envs/starlette_admin.txt`](../envs/starlette_admin.txt).

| Setting | Value | Default | Why | Docs |
|---|---|---|---|---|
| `Admin(auth_provider=...)` | `PasswordAuth(AuthProvider)`: one user row in `starlette_admin_user`, Argon2 check in `login()`, session flag in `authenticate()` | none (admin public) | Login on. Starlette-Admin's built-in login page calls the provider; checking credentials is the application's job | [Authentication](https://jowilf.github.io/starlette-admin/user-guide/auth/) |
| `SessionMiddleware` on the app | Starlette's, same secret | none | Required by the documented provider: it keeps the signed-in state between requests | [Authentication](https://jowilf.github.io/starlette-admin/user-guide/auth/) |
| `Admin(secret_key=...)` | fixed key | a random key per start | Signs the CSRF and flash cookies; without a fixed key they are lost on every restart | [Admin](https://jowilf.github.io/starlette-admin/user-guide/admin/) |
| `ProductView.fields` | id, SKU, name, price, stock, created on, supplier, warehouse | every column | The form needs the eight fields; the list shows the shared six | [Views](https://jowilf.github.io/starlette-admin/user-guide/views/) |
| `ProductView.exclude_fields_from_list` | stock, warehouse | none | Same list columns for every tool | [Views](https://jowilf.github.io/starlette-admin/user-guide/views/) |
| `ProductView.searchable_fields` | name, created on | every non-relation field | Filters are offered only on searchable fields; the search box only reads the string ones, so it searches `name` alone and `created_on` gets the date filters | [Filters](https://jowilf.github.io/starlette-admin/user-guide/filters/) |
| `ProductView.sortable_fields` | id, SKU, price, created on | every non-relation field | The two sort functions need SKU and price | [Views](https://jowilf.github.io/starlette-admin/user-guide/views/) |
| `ProductView.page_size` | `25` | `10` | Page size of the method | [Views](https://jowilf.github.io/starlette-admin/user-guide/views/) |
| `ProductView.page_size_options` | `[25, 50, 100]` | `[10, 25, 50, 100]` | The default size must be one of the options | [Views](https://jowilf.github.io/starlette-admin/user-guide/views/) |
| `SupplierView`, `WarehouseView`, `MovementView` `fields` | their own columns | every column | Registered so the relations resolve, as in the other tools | [Views](https://jowilf.github.io/starlette-admin/user-guide/views/) |

Not supported, recorded rather than hidden:

- **Filter by foreign key**. Starlette-Admin 1.0.4 has no `where` JSON any more: the list takes
  one `filter` parameter that its filter builder writes, and the rules it accepts come from the
  field types. Checked in the 1.0.4 source and on a running app:
  - A relation field (`supplier`, a `HasOne`) gets only "is null" and "is not null"
    (`SqlaFilterRegistry.relation_filters` in `contrib/sqla/filters.py`); no built-in filter
    compares a relation with a key.
  - A field is filterable only while it is shown in the list (`_parse_filter_param` reads the
    list's fields), so a hidden `supplier_id` field cannot be filtered. On the running app,
    `filter=supplier__eq=5` and `filter=supplier_id__eq=5` both answer `400 Invalid 'filter'
    parameter: unknown filter field`.
  - The two ways left are not the tool's own: show `supplier_id` as a list column (it changes
    the shared columns), or write a `BaseFilter` subclass with its own SQL and attach it with
    the field's `filters=` (the docs show the extension point, not a relation filter; the SQL
    measured would be the benchmark's, not the tool's).

  Reported as "not supported"
  ([Filters](https://jowilf.github.io/starlette-admin/user-guide/filters/)).

Known differences:

- The list always runs an exact `count(*)`; the documentation describes no estimate or cached
  total.
- The CSRF protection is a signed double-submit cookie: the token comes from the login page and
  goes back in the `X-CSRFToken` header, as the admin's own JavaScript sends it.
- Delete is the row action (`POST /admin/_api/product/row-action?name=delete`), the request the
  list page's delete button sends.
- `authenticate()` trusts the session flag, as the SQLAdmin backend does; it reads no user row
  per request.

## FastAdmin 0.10.0

App: [`fastadmin_app.py`](fastadmin_app.py). Pins: [`../envs/fastadmin.txt`](../envs/fastadmin.txt).

FastAdmin is a React page over a JSON API. The page is a static file the browser caches; every
function is measured as the API call the page makes for it (`/admin/api/list/Product`,
`/admin/api/retrieve/Product/{id}`, `/admin/api/change/...`, `/admin/api/add/...`,
`/admin/api/delete/...`), so a list response is JSON rows, not rendered HTML.

| Setting | Value | Default | Why | Docs |
|---|---|---|---|---|
| `ADMIN_USER_MODEL`, `ADMIN_USER_MODEL_USERNAME_FIELD` | `BenchUser`, `username` | none (required) | Login on: sign-in calls `authenticate()` of the admin registered for this model | [Settings](https://vsdudakov.github.io/fastadmin/guides/settings/) |
| `ADMIN_SECRET_KEY` | fixed key | none (required) | Signs the session token | [Settings](https://vsdudakov.github.io/fastadmin/guides/settings/) |
| `ADMIN_SESSION_COOKIE_SECURE` | `false` | `true` | The benchmark speaks plain HTTP on the loopback, where a `Secure` cookie never comes back; behind HTTPS it stays `true`. No effect on the work per request | [Settings](https://vsdudakov.github.io/fastadmin/guides/settings/) |
| `BenchUserAdmin.authenticate` | one user row in `fastadmin_user`, Argon2 check | none (required) | The documented shape, with the same hash HyperAdmin uses | [Authentication](https://vsdudakov.github.io/fastadmin/guides/authentication/) |
| `@register(..., sqlalchemy_sessionmaker=...)` | `async_sessionmaker(engine)` | none (required) | How FastAdmin's SQLAlchemy admins reach the database | [Registering models](https://vsdudakov.github.io/fastadmin/guides/registering-models/) |
| Database driver | `postgresql+psycopg://` (psycopg 3, async) | none (the application's choice) | See below: with `asyncpg` its detail, edit and delete fail | [Registering models](https://vsdudakov.github.io/fastadmin/guides/registering-models/) |
| `ProductAdmin.list_display` | the shared columns | `__str__` only | Same columns for every tool | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.search_fields` | `("name",)` | none (no search) | Same searchable column | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.list_filter` | supplier, created on | none | The two filters of the method; the page sends `supplier__in` and `created_on__gte` / `__lte` | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.ordering` | `("id",)` | none | Without it the list query has no `ORDER BY` and its pages are not stable | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.list_per_page` | `25` | `10` | Page size of the method | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `SupplierAdmin`, `WarehouseAdmin`, `MovementAdmin` | registered, their own columns | not registered | The supplier and warehouse pickers of the form list them | [Registering models](https://vsdudakov.github.io/fastadmin/guides/registering-models/) |

Why psycopg and not `asyncpg`. FastAdmin's routes type the id as `UUID | int | str`, so the id
of a detail, edit or delete request reaches `session.get()` as the string `"10612"`. SQLAlchemy
sends `WHERE product.id = $1::INTEGER` and `asyncpg` refuses to encode a Python `str` as an
integer (`invalid input for query argument $1: '10612' ('str' object cannot be interpreted as
an integer)`, HTTP 500). psycopg sends the string as text and PostgreSQL casts it, so these
three work. The driver is the only change: same server, same SQLAlchemy pool (5 + 10).

Still fails with the released 0.10.0, on either driver, found by the correctness check and
reported as "failed", not as "not supported", because the documentation lists the filter:

- **Filter by date range**. The page sends `created_on__gte` / `created_on__lte` (its range
  picker formats a date as a string), and FastAdmin passes the string to `created_on >= value`
  unconverted (`orm_get_list` in `fastadmin/models/orms/sqlalchemy.py` converts only integer
  columns). SQLAlchemy types a bound Python `str` as `VARCHAR`, and both PostgreSQL drivers
  render that type as a cast: `WHERE product.created_on >= %(param_1)s::VARCHAR`. PostgreSQL
  has no `date >= character varying` operator (`UndefinedFunction`, HTTP 500). Checked on a
  running app with `2023-08-19` and with the page's own format `2023-08-19T00:00:00+00:00`.
  Making it work needs a change to FastAdmin or an override of its query method in the app,
  and the method measures the tool as released.

Known differences, recorded rather than hidden:

- The list always runs an exact `count(*)` over the filtered query; the documentation describes
  no estimate or cached total.
- `list_select_related` is not set: the list serializes the supplier as its id (no join is
  needed), and the option would add a `selectinload` query the response does not use.
- No CSRF token: the session cookie is `SameSite=Lax`, FastAdmin's documented protection.
- Every API call checks the signed session token and reads the signed-in user's row (FastAdmin's
  own behaviour, not configurable).
- Create is one request: the add form needs no server round trip before the save. The summary
  shows requests per action and actions per second, and marks the cell, so the one-request
  create is not read as half the rate of the others' two.
- The responses are JSON, not rendered HTML: every FastAdmin cell is marked "JSON API".

## Serving the two WSGI baselines

Flask-Admin and Django admin are synchronous WSGI applications; every other contender is ASGI.
Both are served the same way: `apps/<tool>_app.py` wraps the WSGI application in `a2wsgi`'s
`WSGIMiddleware`, and `run.py` starts it like every other app, with one uvicorn worker
(`uvloop` + `httptools`). Each request runs on a thread of a pool of 15 threads.

| Choice | Value | Why |
|---|---|---|
| Server | uvicorn, one worker, `a2wsgi.WSGIMiddleware` | The same process model, HTTP parser and event loop as the ASGI contenders, so the difference measured is the admin and its framework, not the HTTP server; one process for the CPU and memory sampler |
| Threads | 15 | Concurrency of a synchronous app is its thread count. 15 is the connection ceiling the ASGI contenders get from SQLAlchemy's default pool (5 + 10 overflow): Flask-Admin gets the same pool, and Django one persistent connection per thread, so no tool may hold more database connections than another |
| Driver | `psycopg` 3 (synchronous) | `asyncpg` is asynchronous only; psycopg 3 is Django's PostgreSQL driver and SQLAlchemy's synchronous one |

One worker is not one core for these two. `argon2-cffi` and libpq release the GIL, so the 15
threads check passwords and wait for the database on several cores at once, and the app's CPU
peak can pass 100 %. The ASGI contenders run their Python on one event loop: the login
backends written for this benchmark (SQLAdmin, Starlette-Admin, FastAdmin) move the Argon2
check to a worker thread, as an async application would, and HyperAdmin's built-in backend
checks on the loop. The sign-in row therefore compares a thread pool with an event loop; the
summary prints this under the table and in the sign-in notes.

Considered and not chosen: gunicorn with one `gthread` worker and 15 threads, the deployment
both projects' docs show first. It would put a different HTTP server in front of two of the six
tools, and its sync request parsing would be measured as part of their numbers. Django under
uvicorn as ASGI was not chosen either: the admin's views are synchronous, and Django runs them
one at a time in a single thread under ASGI (`sync_to_async(thread_sensitive=True)`), which
would measure that adapter rather than the admin.

## Flask-Admin 2.2.1

App: [`flask_admin_app.py`](flask_admin_app.py). Pins: [`../envs/flask_admin.txt`](../envs/flask_admin.txt).

| Setting | Value | Default | Why | Docs |
|---|---|---|---|---|
| Login | Flask-Login; `is_accessible()` on every view; a login view on the `AdminIndexView` at `/admin/login/`; one user row in `flask_admin_user`, Argon2 check | none (admin public) | Flask-Admin leaves authentication to the application and shows this shape with Flask-Login | [Authentication](https://flask-admin.readthedocs.io/en/latest/introduction/#authorization-permissions) |
| `ModelView(model, db)` | Flask-SQLAlchemy's `db` over the shared models | none (required) | The documented, preferred session argument; SQLAlchemy's default pool (5 + 10) | [SQLAlchemy backend](https://flask-admin.readthedocs.io/en/latest/api/mod_contrib_sqla/) |
| `form_base_class` | `SecureForm` | `BaseForm` (no CSRF) | CSRF protection on every form, as the docs advise; the token is the login page's and goes in the `csrf_token` field | [CSRF](https://flask-admin.readthedocs.io/en/latest/advanced/#enabling-csrf-protection) |
| `ProductView.column_list` | the shared columns | all columns | Same columns for every tool | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.column_default_sort` | `"id"` | none (no `ORDER BY`) | Without it the pages are not stable; the other tools order by id | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.column_sortable_list` | id, SKU, price, created on | every list column | Same sortable columns as the other tools | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.column_searchable_list` | `("name",)` | none (no search) | Same searchable column | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.column_filters` | `supplier_id`, `created_on` | none | The two filters of the method; the date range is the "between" operation, inclusive | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.named_filter_urls` | `True` | `False` | Filters in the URL by name (`flt0_supplier_id_equals`) instead of position; no effect on the work per request | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.page_size` | `25` | `20` | Page size of the method | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.simple_list_pager` | `True` | `False` | Documented fast option: the list runs no `count(*)` and shows previous and next only | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.can_view_details` | `True` | `False` | The detail function needs the details page | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |
| `ProductView.form_ajax_refs` | `supplier` by name | none (a `<select>` of every supplier) | Documented option for a relation to a large table: the form loads the chosen supplier, not all 600, as HyperAdmin's autocomplete does | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_contrib_sqla/) |
| `SupplierView`, `WarehouseView`, `MovementView` `column_list` | their own columns | all columns | Registered as in the other tools | [Model views](https://flask-admin.readthedocs.io/en/latest/api/mod_model/) |

Known differences, recorded rather than hidden:

- The search is Flask-Admin's own SQL, `CAST(name AS VARCHAR) ILIKE '%term%'` (Starlette-Admin
  sends the same cast). The cast should change nothing for a `VARCHAR` column; each run checks
  it with the scan counters (`search_plan` in `results.json`) rather than assuming it.
- `column_auto_select_related` (on by default) loads the supplier in the list query.
- Flask-Login reads the signed-in user's row on every request (its `user_loader`).
- Delete is the list's delete button (`POST /admin/product/delete/`, field `id`). It redirects
  whether or not it deleted, so only the correctness check (which reads the database) can tell.
- With `simple_list_pager` the list shows no total, as the option documents. The correctness
  check asks it for none, and every Flask-Admin list cell is marked "no total".

## Django admin 6.1.3

App: [`django_admin_app.py`](django_admin_app.py), models and admin in
[`django_bench/`](django_bench/). Pins: [`../envs/django_admin.txt`](../envs/django_admin.txt).

The models are unmanaged (`managed = False`) Django models of the seeded tables, as
`inspectdb` writes them (`ForeignKey(..., DO_NOTHING)`), with the indexes of `models.INDEXES`
declared in `Meta`. Django does not create or migrate them; the seed's index check covers the
database. `migrate` creates Django's own tables (users, permissions, content types, the admin
log) at start-up.

| Setting | Value | Default | Why | Docs |
|---|---|---|---|---|
| `DEBUG` | `False` | `True` in a new project | Production setting | [Deployment checklist](https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/) |
| `DATABASES["default"]["CONN_MAX_AGE"]` | `None` (persistent) | `0` (a connection per request) | Documented production option: each request thread keeps its connection | [Persistent connections](https://docs.djangoproject.com/en/6.1/ref/databases/#persistent-connections) |
| `SESSION_ENGINE` | `signed_cookies` | `db` (a session row read per request) | The session store of every other contender (a signed cookie); documented | [Sessions](https://docs.djangoproject.com/en/6.1/topics/http/sessions/#using-cookie-based-sessions) |
| `PASSWORD_HASHERS` | `Argon2PasswordHasher` subclass at argon2-cffi's default cost | PBKDF2 | Same hash and cost as every other contender; Django documents both the Argon2 hasher and subclassing it to set the cost | [Password management](https://docs.djangoproject.com/en/6.1/topics/auth/passwords/#using-argon2-with-django) |
| Login | the admin's own login page, one superuser | same | Login on | [Admin site](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/) |
| `ProductAdmin.list_display` | the shared columns | `__str__` | Same columns for every tool | [ModelAdmin options](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#modeladmin-options) |
| `ProductAdmin.list_select_related` | `("supplier",)` | `False` (which also joins the foreign keys of `list_display`) | Stated explicitly, as for HyperAdmin | [ModelAdmin options](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#modeladmin-options) |
| `ProductAdmin.ordering` | `("id",)` | `-pk` | The default order of the method (id ascending) | [ModelAdmin options](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#modeladmin-options) |
| `ProductAdmin.search_fields` | `("name__ilike",)` with a custom `ilike` lookup | `()` (no search) | See below: Django's `icontains` cannot use the shared index | [search_fields](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#django.contrib.admin.ModelAdmin.search_fields), [Custom lookups](https://docs.djangoproject.com/en/6.1/howto/custom-lookups/) |
| `ProductAdmin.list_filter` | `supplier`, `created_on` | none | The two filters of the method; the date range is sent as the date filter's own `created_on__gte` / `created_on__lt` parameters | [list_filter](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/filters/) |
| `ProductAdmin.list_per_page` | `25` | `100` | Page size of the method | [ModelAdmin options](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#modeladmin-options) |
| `ProductAdmin.show_full_result_count` | `False` | `True` | Documented fast option: a filtered list does not count the whole table a second time | [ModelAdmin options](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#django.contrib.admin.ModelAdmin.show_full_result_count) |
| `ProductAdmin.autocomplete_fields` | `("supplier",)` | none (a `<select>` of every supplier) | Documented option for a relation to a large table, as HyperAdmin's autocomplete | [autocomplete_fields](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#django.contrib.admin.ModelAdmin.autocomplete_fields) |
| `SupplierAdmin.search_fields` | `("name",)` | `()` | Required by the supplier autocomplete | [autocomplete_fields](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#django.contrib.admin.ModelAdmin.autocomplete_fields) |
| `MovementAdmin.raw_id_fields` | `("product",)` | none | A product `<select>` would hold the whole main table | [raw_id_fields](https://docs.djangoproject.com/en/6.1/ref/contrib/admin/#django.contrib.admin.ModelAdmin.raw_id_fields) |

The search lookup. On PostgreSQL Django's default `icontains` is
`UPPER(name::text) LIKE UPPER('%term%')`, and the shared `pg_trgm` index is on `name`, so that
query reads the whole table. Giving Django an extra `UPPER(name)` index would break "the same
indexes for every contender"; instead the app registers a documented custom lookup, `ilike`,
which sends `name ILIKE '%term%'` (same rows, same escaping), the SQL HyperAdmin and SQLAdmin
send. Without it Django would be handicapped by a missing index the others do not need.

Known differences, recorded rather than hidden:

- Detail is the change page (`/admin/bench/product/<id>/change/`): Django admin shows a
  superuser the form, and has no separate read-only page for one.
- Delete posts the confirmation page's "Yes, I'm sure" (`post=yes`), one request like the other
  tools; Django still collects the related objects before it deletes.
- Every add, change and delete also writes a row to `django_admin_log` (Django's audit log, not
  configurable).
- The supplier filter in the sidebar lists the 600 suppliers on every list page
  (`RelatedFieldListFilter`, the default).
- The list runs an exact `count(*)` (Django's paginator); `show_full_result_count = False` only
  drops the second, unfiltered count.
- CSRF: Django rotates the token at sign-in, so the load script reads it from the `csrftoken`
  cookie before every request and sends it in `X-CSRFToken`, as Django's docs show for scripts.
- `AuthenticationMiddleware` reads the signed-in user's row on every request.

## Not built

- **FastAPI Admin (Tortoise), Piccolo Admin**: the second lane of the method, on their own ORMs.
- **FastAPI Amis Admin**: excluded by the owner's decision.
