"""The runner's pure parts: pinned versions, the report, the idle gate and the page checks."""

from __future__ import annotations

import subprocess

import database
import pytest
import run
import verify

_FIGURES = {"rps": 41.25, "p50": 12.0, "p95": 30.0, "p99": 55.0, "error_rate": 0.0, "failures": 0}


def _facts(**overrides: object) -> dict[str, object]:
    facts: dict[str, object] = {
        "date": "2026-12-01",
        "rows": 1_000_000,
        "users": 20,
        "ramp": 10.0,
        "seconds": 60.0,
        "repeats": 2,
        "database": "postgres (PostgreSQL) 17.7",
        "machine": "Apple M1 Pro, 10 CPUs",
        "idle_gate": True,
        "functions": ["sign_in", "search", "filter_date", "delete"],
    }
    facts.update(overrides)
    return facts


def test_the_pinned_version_comes_from_the_requirements_file() -> None:
    """
    Scenario: the table names the exact version that ran
      Given a requirements file pinning sqladmin and its dependencies
      When  the version of a package is looked up, however its name is spelled
      Then  the pin is returned, or "unpinned" when there is none
    """
    requirements = "# comment\nSQLAdmin==0.32.0  # the contender\nhyper_admin[pg]==1.0.0\nfoo>=1\n"

    assert run.pinned_version(requirements, "sqladmin") == "0.32.0"
    assert run.pinned_version(requirements, "hyper-admin") == "1.0.0"
    assert run.pinned_version(requirements, "foo") == "unpinned"


def test_the_contender_and_function_lists_are_checked() -> None:
    """
    Scenario: the command line selects contenders and functions in method order
      Given the comma-separated names "search,sign_in"
      When  they are parsed against the function list
      Then  they come back in method order, and an unknown name is refused
    """
    assert run.parse_list("search, sign_in", ("sign_in", "list_first", "search"), "functions") == [
        "sign_in",
        "search",
    ]
    with pytest.raises(ValueError, match="unknown tools: nope"):
        run.parse_list("hyperadmin,nope", ["hyperadmin"], "tools")


def test_the_summary_shows_figures_unsupported_and_failed_cells() -> None:
    """
    Scenario: a missing feature or a failure is reported, never blank
      Given one contender with a measured, an unsupported and a failed function
      When  the summary is rendered
      Then  each function has a row: the figures, "not supported" with the docs link, and
            "failed" with the reason, followed by the resource peaks
    """
    results = {
        "tool": {
            "title": "Tool",
            "version": "1.2.3",
            "functions": {
                "sign_in": {"status": "ok", "figures": _FIGURES},
                "search": {
                    "status": "unsupported",
                    "doc": "https://example.org/search",
                    "reason": "no search",
                },
                "filter_date": {"status": "failed", "reason": "2026 is missing from the page"},
            },
            "resources": {"app_cpu": 97.4, "app_rss": 150 * run.MIB, "db_cpu": None},
        }
    }

    summary = run.render_summary(results, _facts())

    assert summary.startswith("# Admin comparison, 2026-12-01\n")
    assert "1,000,000 products, 20 users (ramp 10 s), 60 s per function, last of 2 runs" in summary
    assert "| Sign in | Tool 1.2.3 | 12 ms | 30 ms | 55 ms | 0.0% (0) | not counted | 41.2 |" in (
        summary
    )
    unsupported = next(line for line in summary.splitlines() if "Substring search" in line)
    assert unsupported.startswith(
        "| Substring search | Tool 1.2.3 | not supported ([docs](https://example.org/search))"
    )
    failed = next(line for line in summary.splitlines() if "Filter by date range" in line)
    assert failed.startswith(
        "| Filter by date range | Tool 1.2.3 | failed: 2026 is missing from the page |"
    )
    # Every row has the ten columns of the header, whatever its status.
    header = next(line for line in summary.splitlines() if line.startswith("| Function"))
    assert unsupported.count("|") == failed.count("|") == header.count("|") == 11
    assert "Delete" not in summary  # selected but never reached: no row is invented
    assert "| Tool 1.2.3 | 97 % | 150 MiB | not measured | not measured |" in summary
    assert "Idle gate: on." in summary


def test_the_summary_flags_a_run_without_the_idle_gate() -> None:
    """
    Scenario: a smoke run cannot pass for a measurement
      Given a run started with --no-idle-gate
      When  the summary is rendered
      Then  it says the numbers are not comparable
    """
    summary = run.render_summary({}, _facts(idle_gate=False))

    assert "Idle gate: OFF (numbers not comparable)." in summary


def test_resource_peaks_merge_to_the_highest_value() -> None:
    """
    Scenario: the run's peak CPU and memory are the highest of its functions
      Given the peaks of two functions, one of them without a database figure
      When  they are merged
      Then  each resource keeps its maximum, and one never measured stays None
    """
    merged = run.merge_peaks(
        [
            {"app_cpu": 50.0, "app_rss": 10.0, "db_cpu": None},
            {"app_cpu": 80.0, "app_rss": 5.0, "db_cpu": None},
        ]
    )

    assert merged == {"app_cpu": 80.0, "app_rss": 10.0, "db_cpu": None}


def test_docker_sizes_and_stats_are_parsed() -> None:
    """
    Scenario: the database's memory is read from docker stats
      Given a stats line "12.50%;150.2MiB / 7.6GiB"
      When  it is parsed
      Then  the CPU percent and the bytes in use come back, and garbage is refused
    """
    assert database.parse_docker_stats("12.50%;150.2MiB / 7.6GiB\n") == (
        12.5,
        round(150.2 * 1024**2),
    )
    assert database.parse_size("1.5GB") == 1_500_000_000
    assert database.parse_size("512B") == 512
    with pytest.raises(ValueError, match="not a size"):
        database.parse_size("--")


def test_a_url_is_pointed_at_another_database_and_driver() -> None:
    """
    Scenario: every contender gets its own copy of the seeded database
      Given the server's admin URL
      When  the URL of database bench_sqladmin with the asyncpg driver is built
      Then  only the path and the driver change
    """
    url = "postgresql+psycopg://bench:bench@127.0.0.1:5999/postgres"

    assert database.with_database(url, "bench_sqladmin", "asyncpg") == (
        "postgresql+asyncpg://bench:bench@127.0.0.1:5999/bench_sqladmin"
    )
    assert database.with_database(url, "x") == "postgresql+psycopg://bench:bench@127.0.0.1:5999/x"
    assert database.ExternalPostgres(url.replace("/postgres", "/bench")).url("seed") == (
        "postgresql+psycopg://bench:bench@127.0.0.1:5999/seed"
    )


@pytest.mark.parametrize(
    ("load", "idle", "quiet"),
    [(0.5, 95.0, True), (0.5, None, True), (2.5, 95.0, False), (0.5, 60.0, False)],
)
def test_a_busy_machine_is_not_quiet(load: float, idle: float | None, quiet: bool) -> None:
    """
    Scenario: a busy machine refuses to measure
      Given the gate of scripts/loadtest_scale.py (load below 2.0, CPU idle above 85%)
      When  a host sample is judged
      Then  only a low load with enough idle CPU (or no idle figure) counts as quiet
    """
    assert database.Gate().quiet(load, idle) is quiet


def test_wait_for_quiet_gives_up_and_names_the_busiest_processes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Scenario: the runner gives up after the wait limit on a busy host
      Given a host whose load stays above the gate
      When  the runner waits for quiet with no time to wait
      Then  it stops with the busiest processes in the message
    """
    monkeypatch.setattr(database, "host_sample", lambda: {"load": 9.0, "idle": 10.0})
    monkeypatch.setattr(
        database.subprocess,
        "run",
        lambda *_a, **_k: type("Done", (), {"stdout": "%CPU COMM\n99.0 busy-thing\n"})(),
    )

    with pytest.raises(SystemExit, match="busy-thing"):
        database.wait_for_quiet(database.Gate(quiet_wait=-1.0))


def test_wait_for_quiet_returns_once_the_host_held_quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a quiet machine is measured
      Given a host below the gate
      When  the runner waits for quiet with no hold time
      Then  it returns at once
    """
    monkeypatch.setattr(database, "host_sample", lambda: {"load": 0.1, "idle": 99.0})

    database.wait_for_quiet(database.Gate(hold=0.0))


def test_a_page_check_names_what_is_wrong() -> None:
    """
    Scenario: a fast wrong answer is not counted as a result
      Given the SKU a list page must show and one it must not
      When  a page body is checked
      Then  a missing or a wrongly included row is named, a correct page passes
    """
    body = "<td>SKU-0000001</td><td>SKU-0000002</td>"

    assert verify.page_problem(body, "SKU-0000001", "SKU-0000009") is None
    assert verify.page_problem(body, "SKU-0000005", None) == "SKU-0000005 is missing from the page"
    assert verify.page_problem(body, "SKU-0000001", "SKU-0000002") == (
        "SKU-0000002 is on the page but the query excludes it"
    )
    assert verify.page_problem(body, "", None) == "the database has no row for this query"


_LOCUST_STDERR = """\
[2026-12-02 07:25:34,626] host/INFO/locust.main: Starting Locust 2.46.7
[2026-12-02 07:25:34,630] host/ERROR/locust.user.users:
Traceback (most recent call last):
  File "locustfile.py", line 63, in on_start
    raise StopUser
locust.exception.StopUser

[2026-12-02 07:25:42,480] host/INFO/locust.main: --run-time limit reached, shutting down
Type     Name    # reqs      # fails
GET      _sign in     2   2(100.00%)

Error report
# occurrences      Error
------------------|----------------------------------------------------------------
2                  GET _sign in: ConnectionRefusedError(61, 'Connection refused')
2                  POST _sign in: POST answered 0
------------------|----------------------------------------------------------------
"""


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        (_LOCUST_STDERR, "GET _sign in: ConnectionRefusedError(61, 'Connection refused')"),
        (
            (
                'Traceback (most recent call last):\n  File "locustfile.py", line 1\n'
                "ModuleNotFoundError: No module named 'gevent'\n"
            ),
            "ModuleNotFoundError: No module named 'gevent'",
        ),
        (
            "[t] host/INFO/locust.main: Starting\n[t] host/ERROR/locust.main: bad host\n",
            "bad host",
        ),
        (
            (
                "[t] host/INFO/locust.main: Starting\n"
                "[t] host/INFO/locust.main: --run-time limit reached, shutting down\n"
            ),
            "--run-time limit reached, shutting down",
        ),
        ("INFO:     Started server\nKilled: 9\n", "Killed: 9"),
        ("\n  \n", None),
    ],
)
def test_the_reason_of_a_failed_run_is_its_first_meaningful_line(
    output: str, reason: str | None
) -> None:
    """
    Scenario: a run without figures keeps its reason
      Given what Locust or the app printed before it stopped
      When  the reason is picked from it
      Then  it is the request error of Locust's error report, else the exception of a traceback,
            else the first error log message, else the last log message or line
    """
    assert run.failure_reason(output) == reason


def test_a_run_without_figures_names_the_app_crash_or_what_locust_printed() -> None:
    """
    Scenario: a failed cell says why Locust wrote no figures
      Given a Locust run that wrote no figures
      When  the app had exited, or was still running, or Locust printed nothing
      Then  the reason is the app's exit code and error, or Locust's own reason, or its exit code
    """
    locust = subprocess.CompletedProcess(["locust"], 1, "", _LOCUST_STDERR)
    silent = subprocess.CompletedProcess(["locust"], 2, "", "")
    app_log = "ERROR:    Exception in ASGI application\nRuntimeError: pool exhausted\n"

    assert run.no_figures_reason(locust, 137, app_log) == (
        "the app exited with code 137: RuntimeError: pool exhausted"
    )
    assert run.no_figures_reason(locust, 1, "") == "the app exited with code 1: no output"
    assert run.no_figures_reason(locust, -9, "") == "the app was killed by signal 9: no output"
    assert run.no_figures_reason(locust, None, "") == (
        "locust wrote no figures: GET _sign in: ConnectionRefusedError(61, 'Connection refused')"
    )
    assert run.no_figures_reason(silent, None, "") == (
        "locust wrote no figures: exit code 2, no output"
    )


def test_a_failed_reason_cannot_split_its_table_row() -> None:
    """
    Scenario: a reason quoted from a log keeps the table intact
      Given a failed cell whose reason holds a "|"
      When  the summary is rendered
      Then  the "|" is escaped and the row keeps the columns of the header
    """
    results = {
        "tool": {
            "title": "Tool",
            "version": "1.0",
            "functions": {"search": {"status": "failed", "reason": "Type | Name"}},
        }
    }

    summary = run.render_summary(results, _facts(functions=["search"]))

    row = next(line for line in summary.splitlines() if "Substring search" in line)
    assert "failed: Type \\| Name" in row
    assert row.count("|") - row.count("\\|") == 11
