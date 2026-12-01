# Contender configuration

Every setting below differs from the tool's default, with the reason and the documentation that
describes it. A setting not listed here is the tool's default. The method is in
[`docs/specs/admin-comparison-benchmark.md`](../../../docs/specs/admin-comparison-benchmark.md).

Shared by every contender (not a tool setting):

| Setting | Value | Why |
|---|---|---|
| Server | `uvicorn` with one worker, `uvloop` + `httptools` (pinned in `envs/<tool>.txt`) | Same server stack, one process to measure |
| Database driver | `asyncpg`, SQLAlchemy's default pool (5 + 10 overflow) | Same pool for every tool |
| Schema and indexes | `models.py`, `models.INDEXES` (checked after every seed) | The numbers differ because of the admin, not the data |
| Login | On, one user `bench`, password hashed with Argon2 (`argon2-cffi` defaults) | An admin without login is not a comparable deployment |
| Main list columns | id, SKU, name, price, created on, supplier | Same columns, same relation shown |
| Search | `Product.name`, substring (`ILIKE '%term%'`), served by the `pg_trgm` GIN index | Same searchable column |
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
| `ProductAdmin.count_estimate_threshold` | `100_000` | `None` | Documented fast option: an unfiltered list above 100,000 rows shows the planner's estimate, marked as one, instead of `count(*)` | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |
| `ProductAdmin.count_cache_ttl` | `60` | `0` | Documented fast option: a filtered total is cached for a minute | [Large tables and performance](https://yevheniidehtiar.github.io/hyper-admin/guides/performance/) |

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

- **Filter by foreign key**: a relation field (`supplier`) offers only the "is null" and "is not
  null" filters; filtering by one supplier would need the raw `supplier_id` column shown as a list
  column, which changes the shared columns. Reported as "not supported"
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
| `ProductAdmin.list_display` | the shared columns | `__str__` only | Same columns for every tool | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.search_fields` | `("name",)` | none (no search) | Same searchable column | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.list_filter` | supplier, created on | none | The two filters of the method; the page sends `supplier__in` and `created_on__gte` / `__lte` | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.ordering` | `("id",)` | none | Without it the list query has no `ORDER BY` and its pages are not stable | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `ProductAdmin.list_per_page` | `25` | `10` | Page size of the method | [Model admins](https://vsdudakov.github.io/fastadmin/guides/model-admins/) |
| `SupplierAdmin`, `WarehouseAdmin`, `MovementAdmin` | registered, their own columns | not registered | The supplier and warehouse pickers of the form list them | [Registering models](https://vsdudakov.github.io/fastadmin/guides/registering-models/) |

Fails on the shared stack (PostgreSQL 17 + `asyncpg`), found by the correctness check of a smoke
run and reported as "failed", not as "not supported", because the documentation says these work:

- **Filter by date range**: the `created_on__gte` / `__lte` values reach the query as strings,
  and PostgreSQL refuses `date >= character varying` (HTTP 500).
- **Detail, edit and save, delete**: FastAdmin's routes type the id as `UUID | int | str`, so the
  id arrives as the string `"10612"` and `asyncpg` refuses it for an integer primary key
  (HTTP 500).

Both come from FastAdmin 0.10.0 passing request strings to the query unconverted. A driver that sends untyped text parameters might let PostgreSQL cast
them, but the method keeps `asyncpg` for every tool, and that was not tried here.

Known differences, recorded rather than hidden:

- The list always runs an exact `count(*)` over the filtered query; the documentation describes
  no estimate or cached total.
- `list_select_related` is not set: the list serializes the supplier as its id (no join is
  needed), and the option would add a `selectinload` query the response does not use.
- No CSRF token: the session cookie is `SameSite=Lax`, FastAdmin's documented protection.
- Every API call checks the signed session token and reads the signed-in user's row (FastAdmin's
  own behaviour, not configurable).
- Create is one request: the add form needs no server round trip before the save.

## Not built

- **Flask-Admin, Django admin**: planned in the method, not built yet.
- **FastAPI Admin (Tortoise), Piccolo Admin**: the second lane of the method, on their own ORMs.
- **FastAPI Amis Admin**: excluded by the owner's decision.
