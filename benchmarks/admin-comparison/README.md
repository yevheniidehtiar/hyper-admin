# Admin comparison benchmark

The same twelve functions (sign in, list, deep page, two sorts, search, two filters, detail,
edit, create, delete) measured against several Python admin tools on one PostgreSQL 17 database
with about 1 million products. The rules (contenders, functions, load, fairness) are in
[`docs/specs/admin-comparison-benchmark.md`](../../docs/specs/admin-comparison-benchmark.md);
every non-default setting of every tool is in [`apps/CONFIG.md`](apps/CONFIG.md).

Built: HyperAdmin, SQLAdmin, Starlette-Admin and FastAdmin (keys `hyperadmin`, `sqladmin`,
`starlette_admin`, `fastadmin`), HyperAdmin again with its count cache on as a row of its own
(`hyperadmin_cached`, filtered lists only), and the two WSGI baselines Flask-Admin and Django admin
(`flask_admin`, `django_admin`), served by the same uvicorn worker through `a2wsgi`
(see `apps/CONFIG.md`).

## Run it

Needs `uv`, Docker (or a PostgreSQL server you run, see `--database-url`) and an idle machine.

```bash
uv sync --all-extras    # the runner's own tools: SQLAlchemy, psycopg, Locust, psutil

# The full method: 1,000,000 products, 20 users, 60 s per function, two runs each.
uv run python benchmarks/admin-comparison/run.py

# A smoke run: small table, short runs, no idle gate (the report says the numbers are not
# comparable).
uv run python benchmarks/admin-comparison/run.py --tools hyperadmin,sqladmin \
    --rows 20000 --duration 10 --users 3 --ramp 2 --warmup 2 --delete-pool 2000 --no-idle-gate
```

What `run.py` does:

1. Starts `postgres:17` in Docker on a free port (removed at the end), or uses `--database-url`.
2. Seeds `--rows` products into a template database with `seed.py` and checks the index set.
3. Per contender: builds `reports/admin-comparison/venvs/<tool>` from `envs/<tool>.txt` with
   `uv` (rebuilt only when the file changes), copies the template into a fresh database, and
   starts `apps/<tool>_app.py` with one uvicorn worker. The copy is dropped once the
   contender is measured, so only one copy is on disk at a time.
4. Sends every function once and checks the answer against the database (`verify.py`): rows,
   total, saved values. A function that shows the wrong rows is reported as failed and not
   measured. One more search, sent alone, records whether the trigram index served it.
5. Runs every function `--repeats` times (2) through `locustfile.py`; the last run counts. Before
   each run the idle gate waits for a quiet host. Peak CPU and memory of the app and of the
   database are sampled during the run.
6. Writes `--out` (`reports/admin-comparison/`): `<tool>/<function>-<n>.json` per run,
   `<tool>/app.log`, `results.json` and `summary.md`, also when the run stops early. A
   contender that does not start gets failed cells and the run goes on.

The default load has think time (0.2 to 0.6 s), so the rates are bounded by the client and
the latencies are the result; `summary.md` prints the ceiling. For throughput, run again
with `--wait 0,0` into another `--out`.

Main options (`run.py --help` lists them all):

| Option | Default | Meaning |
|---|---|---|
| `--tools` | all built | Comma-separated contenders (`hyperadmin,sqladmin`) |
| `--functions` | all twelve | Comma-separated functions (`sign_in,list_first,...`) |
| `--rows` | 1000000 | Products in the main table |
| `--users`, `--ramp`, `--warmup`, `--duration` | 20, 10 s, 5 s, 60 s | Load shape |
| `--repeats` | 2 | Runs per function; the last counts |
| `--wait` | 0.2,0.6 | Think time between a user's actions, min and max seconds; `0,0` for throughput |
| `--database-url` | none | A PostgreSQL server to use instead of Docker (needs `CREATE DATABASE`) |
| `--python` | 3.12 | Python of the contender virtualenvs |
| `--keep-seed` | off | Keep the seeded template for later runs with the same `--rows` (Docker: in the volume `hyperadmin-bench-seed-<rows>`) and reuse one that is there. A seed is reused only when the rows, the seed number, `models.py` and `seed.py` are the same |
| `--no-idle-gate` | gate on | Skip the quiet-host wait (smoke runs only) |

## Files

| File | Purpose |
|---|---|
| `models.py` | The shared schema: plain SQLAlchemy 2.0, no admin import |
| `seed.py` | Deterministic seed (`--seed`, `--rows`), `COPY` load, index check |
| `database.py` | Docker PostgreSQL 17 on a free port, and the idle-host gate |
| `tools.py` | Per contender: login form, CSRF, and the requests of each function, or "not supported" |
| `verify.py` | The correctness check before the load |
| `locustfile.py` | The one Locust scenario: one function per run |
| `run.py` | Everything above in order, and the report |
| `apps/<app>_app.py` | The contender's app over the shared models |
| `apps/django_bench/` | Django admin's app: unmanaged models of the shared tables, its admin and URLs |
| `apps/CONFIG.md` | Every non-default setting per contender, with the doc link |
| `envs/<tool>.txt` | The contender's pinned dependency set |

The seed can also run alone:

```bash
uv run python benchmarks/admin-comparison/seed.py \
    --url postgresql+psycopg://bench:bench@127.0.0.1:5432/bench --rows 1000000
```

## Adding a contender

1. `apps/<key>_app.py`: an ASGI (or WSGI behind `a2wsgi`, 15 threads) app named `app`, reading
   `BENCH_DATABASE_URL`, `BENCH_USERNAME` and `BENCH_PASSWORD`, with login on.
2. `envs/<key>.txt`: the tool and its whole dependency set, every line pinned with `==`.
3. A `Tool` subclass in `tools.py` and its entry in `TOOLS`; a function it cannot do returns
   `Unsupported(reason, doc)`.
4. Its settings in `apps/CONFIG.md`.

Unit tests of the pure parts live in `tests/unit/benchmarks/`. Do not publish numbers from a run
without the idle gate, and give each maintainer a review window first.
