# MySQL / MariaDB example

HyperAdmin on MySQL and MariaDB, with plain SQLAlchemy 2.0 models that hold one column of
almost every type the dialect offers. Checked on MySQL 8.4.13 and MariaDB 11.4.14, with
`aiomysql` 0.3.2, `pymysql` 1.1.3 and SQLAlchemy 2.0.54.

## Run

```bash
docker compose -f examples/mysql/docker-compose.yml up --build                    # MySQL: http://localhost:8000/admin
docker compose -f examples/mysql/docker-compose.yml --profile mariadb up --build  # also MariaDB: http://localhost:8001/admin
```

Or run the app on your machine against a database that is already up:

```bash
docker compose -f examples/mysql/docker-compose.yml up -d mysql
MYSQL_URL='mysql+aiomysql://hyperadmin:hyperadmin@127.0.0.1:3306/hyperadmin?charset=utf8mb4' \
    uv run --extra mysql uvicorn examples.mysql.main:app
```

MySQL listens on 3306 and MariaDB on 3307. Both servers start with `utf8mb4` as the server
charset (see the `command:` lines in the compose file).

## Probe

`probe.py` drives the app in-process, so it needs only the database:

```bash
MYSQL_URL='mysql+aiomysql://hyperadmin:hyperadmin@127.0.0.1:3306/hyperadmin?charset=utf8mb4' \
    uv run --extra mysql python -m examples.mysql.probe --strict
```

For every registered model it requests the list, a deep page, a search (plain and with
emoji), every column as a sort (both directions) and as a filter, the create form, and the
detail and edit pages of the first five rows. Then it reads each edit form, submits it
unchanged and compares the row before and after. A 5xx response is a failure. A column that
changed, or a form the server rejected, is a round-trip diff; `--strict` counts those too.

Set `PROBE_APP=examples.erp.main` (and its `DATABASE_URL`) to probe another app that exposes
`app` and `engine`. The probe edits rows, so start from a fresh database.

## What is covered

| Kind | Columns (`Gadget`, `Document`) |
|---|---|
| Integers | `TINYINT`, `SMALLINT`, `MEDIUMINT`, `INTEGER`, `BIGINT`, each signed and unsigned (up to `18446744073709551615`) |
| Booleans and bits | `BOOLEAN` (`TINYINT(1)`), nullable boolean, `BIT(1)`, `BIT(12)` |
| Fixed and floating point | `NUMERIC(10, 2)`, `DECIMAL(38, 10)`, unsigned `DECIMAL`, `FLOAT`, `DOUBLE`, `REAL`, `FLOAT(8, 3)` |
| Enumerations | Python `Enum` on a native `ENUM`, an `IntEnum` stored as `VARCHAR`, a bare `ENUM('a','b','c')`, a `SET` |
| Strings | `CHAR`, `VARCHAR`, `NVARCHAR`, `NCHAR`, a column collation, emoji and astral-plane text |
| Text | `TINYTEXT`, `TEXT`, `MEDIUMTEXT` (70 KB), `LONGTEXT` (300 KB), a `FULLTEXT` index |
| Binary | `BINARY(16)`, `VARBINARY(64)`, `TINYBLOB`, `BLOB`, `MEDIUMBLOB`, `LONGBLOB` |
| JSON | `mysql.JSON`, generic `JSON`, an object, an array |
| Temporal | `DATE`, `TIME`, `TIME(6)`, `DATETIME`, `DATETIME(6)`, a timezone-aware `DateTime`, `TIMESTAMP`, `YEAR`, `Interval` |
| Identifiers | `Uuid` as a column and as a primary key, a natural `VARCHAR` primary key, a composite primary key (list-only) |
| Server side | A generated (`Computed`) column, `server_default` timestamps, `ON UPDATE` timestamp |
| Relations | Foreign key, many to many, self-referencing tree |

## Things to know on MySQL

- **`mysql.DOUBLE`, `mysql.REAL` and `mysql.FLOAT(m, d)` return `Decimal` by default.** The
  dialect rounds the value to 10 places, so any edit of the row writes the rounded number
  back. Declare them with `asdecimal=False`, as `models.py` does.
- **Do not set only `mysql_charset` on one table.** MariaDB picks its own default collation for
  that charset, which differs from the server's, and a foreign key between the tables is then
  refused (`errno: 150`). Set the charset and collation on the server, as the compose file does.
- **`VARCHAR` needs a length.** MySQL refuses to create one without it. A SQLModel `str` field
  gets 255, but a type such as `fastapi_storages.FileType` does not; see `FileType` in
  `examples/erp/showcase/models.py` for a bounded subclass.
- **`pymysql` 1.2 breaks `aiomysql` 0.3.2.** Every `bytes` parameter raises
  `TypeError: 'str' object is not callable`. The `mysql` extra caps `pymysql` below 1.2.
- **Timezone-aware columns lose the zone.** MySQL `DATETIME` and `TIMESTAMP` keep no offset,
  so a `DateTime(timezone=True)` value comes back naive.

## How the forms treat these types

| Column | Form |
|---|---|
| `JSON` (object or array) | A textarea with indented JSON; the text is parsed on save. Invalid JSON is a field error. |
| `BINARY`, `VARBINARY`, `BLOB` family | A textarea with hex digits, parsed with `bytes.fromhex` on save. |
| `SET` | A text input with the members separated by commas. |
| Nullable `BOOLEAN` | A checkbox. A row whose value is `NULL` posts a marker, so saving without touching the box keeps `NULL`. |
| `ENUM` with a Python `Enum` | A select. A bare `ENUM('a','b')` with no Python class is a text input. |
| Generated column, `server_default` timestamp | Left out of the form. |
