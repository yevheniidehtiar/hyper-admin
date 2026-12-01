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

## Not built

- **Starlette-Admin, FastAdmin, Flask-Admin, Django admin**: planned in the method, not built
  yet.
- **FastAPI Admin (Tortoise), Piccolo Admin**: the second lane of the method, on their own ORMs.
- **FastAPI Amis Admin**: excluded by the owner's decision.
