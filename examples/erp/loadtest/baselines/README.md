# Load-test baselines

Recorded Locust baselines (per-endpoint p50/p95/p99, throughput, error rate) are written here as JSON by `examples/erp/loadtest/baselines.py`.

The `Load Test` workflow (`.github/workflows/loadtest.yml`) compares each run against one file per job:

| Job | Baseline file |
|---|---|
| Smoke (SQLite, 10 users, 30s) | `smoke-sqlite.json` |
| Nightly (PostgreSQL, 100 users, 5m) | `nightly-postgres.json` |

Neither file is committed. When the file is missing, the run records itself as the baseline (it still fails if the error rate exceeds the limit) and nothing is compared. In CI that file exists only in the runner's checkout, so those runs record and do not compare. To gate on a baseline, record it and commit it.

## Record or refresh a baseline

Run Locust with `--csv loadtest` against the same setup the job uses, then:

```bash
uv run python -m examples.erp.loadtest.baselines \
  --stats loadtest_stats.csv \
  --baseline examples/erp/loadtest/baselines/smoke-sqlite.json \
  --update-baseline
```

Without `--baseline`, the default is `baselines/baseline.json`. A run is a regression when an endpoint's p95 exceeds `--p95-factor` (default 2.0) times the baseline p95, or its error rate exceeds `--max-error-rate` (default 0.01).
