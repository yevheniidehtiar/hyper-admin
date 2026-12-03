"""What the admin comparison prints next to its numbers, and how the runner survives failures."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

import database
import pytest
import requests
import run
import tools
import verify

_FIGURES = {
    "rps": 9.0,
    "aps": 9.0,
    "p50": 20.0,
    "p95": 40.0,
    "p99": 60.0,
    "error_rate": 0.0,
    "failures": 0,
}


def _facts(**overrides: object) -> dict[str, Any]:
    facts: dict[str, Any] = {
        "date": "2026-12-01",
        "rows": 1_000_000,
        "users": 20,
        "ramp": 10.0,
        "seconds": 60.0,
        "repeats": 2,
        "wait": "0.2,0.6",
        "database": "postgres 17",
        "machine": "test machine",
        "idle_gate": True,
        "functions": ["create", "filter_fk"],
    }
    facts.update(overrides)
    return facts


def _row(summary: str, text: str) -> str:
    return next(line for line in summary.splitlines() if text in line)


# -- the load and the rates ----------------------------------------------------------------


def test_the_summary_says_the_rate_is_bounded_by_the_client() -> None:
    """
    Scenario: req/s is not presented as the tool's throughput under think time
      Given a run of 20 users waiting 0.2 to 0.6 s between actions
      When  the summary is rendered
      Then  it states the offered-load ceiling of 50 actions/s and points to --wait 0,0
    """
    summary = run.render_summary({}, _facts())

    assert "the client offers at most 50 actions/s whatever the contender" in summary
    assert "run with `--wait 0,0`" in summary


def test_a_run_without_think_time_reports_throughput() -> None:
    """
    Scenario: a throughput run says what its rate means
      Given a run with --wait 0,0
      When  the summary is rendered
      Then  it says actions/s is the throughput at that many concurrent users
    """
    summary = run.render_summary({}, _facts(wait="0,0"))

    assert "actions/s is the contender's throughput at 20 concurrent users" in summary


def test_a_different_request_count_and_the_api_are_marked_in_the_cell() -> None:
    """
    Scenario: FastAdmin's one-request create is not read as a slower create
      Given two HTML contenders whose create takes two requests and FastAdmin's taking one
      When  the summary is rendered
      Then  FastAdmin's create cell shows actions/s, 1 request per action against the
            others' 2, and that it is a JSON API
    """
    results = {}
    for key in ("sqladmin", "starlette_admin", "fastadmin"):
        tool = tools.tool(key)
        result = run.new_result(tool, "1.0")
        result["functions"]["create"] = {
            "status": "ok",
            "figures": _FIGURES,
            **run.describe(tool, "create", 1_000_000),
        }
        results[key] = result

    summary = run.render_summary(results, _facts(functions=["create"]))

    fast = _row(summary, "FastAdmin 1.0")
    assert "| 9.0 | 9.0 | 1 |" in fast
    assert "JSON API, not rendered HTML" in fast
    assert "1 request per action (others 2)" in fast
    assert "per action" not in _row(summary, "SQLAdmin 1.0")
    assert "FastAdmin is measured through the JSON API" in summary


def test_the_list_total_and_the_detail_page_kind_are_marked() -> None:
    """
    Scenario: cells that do different work say so
      Given HyperAdmin, Flask-Admin and Django admin on a table of 1,000,000 rows
      When  their notes are asked for
      Then  HyperAdmin's unfiltered list shows an estimate, its filtered one counts exactly,
            Flask-Admin shows no total and Django's detail is the change form
    """
    ha, flask, django = (tools.tool(k) for k in ("hyperadmin", "flask_admin", "django_admin"))

    assert ha.total("list_first", 1_000_000) == "estimate"
    assert ha.total("list_first", 20_000) == "exact"
    assert ha.total("search", 1_000_000) == "exact"
    assert ha.total("detail", 1_000_000) is None
    assert "total: the planner's estimate, marked ~" in ha.notes("sort_indexed", 1_000_000)
    assert flask.total("filter_fk", 1_000_000) == "none"
    assert flask.total("detail", 1_000_000) is None
    assert "no total" in flask.notes("list_first", 1_000)
    assert "the change form (no read-only page)" in django.notes("detail", 1_000)
    assert django.notes("list_first", 1_000) == []


def test_the_sign_in_cell_says_where_the_password_is_checked() -> None:
    """
    Scenario: the sign-in row does not hide the thread pool of the WSGI baselines
      Given an ASGI contender, HyperAdmin and a WSGI baseline
      When  their sign-in notes are asked for
      Then  each says whether Argon2 runs on the event loop, a worker thread or 15 threads
    """
    assert tools.tool("sqladmin").notes("sign_in", 1) == [
        "Argon2 checked in a worker thread (login written for the benchmark)"
    ]
    assert "on the event loop" in tools.tool("hyperadmin").notes("sign_in", 1)[0]
    assert "15 threads" in tools.tool("django_admin").notes("sign_in", 1)[0]
    summary = run.render_summary({"d": run.new_result(tools.tool("django_admin"), "6")}, _facts())
    assert "their app CPU can pass 100 %" in summary


# -- HyperAdmin's count cache --------------------------------------------------------------


def test_the_count_cache_is_a_row_of_its_own() -> None:
    """
    Scenario: the cache only HyperAdmin has does not decide the comparison row
      Given the HyperAdmin rows of the benchmark
      When  their settings are read
      Then  the comparison row caches no total, and the cached row runs the same app with
            count_cache_ttl=60 on the search and the two filters only
    """
    plain, cached = tools.tool("hyperadmin"), tools.tool("hyperadmin_cached")

    assert plain.count_cache_ttl == 0
    assert plain.app_key == "hyperadmin"
    assert plain.app_env == {}
    assert cached.app_key == "hyperadmin"
    assert cached.app_env == {"BENCH_COUNT_CACHE_TTL": "60"}
    assert [f for f in tools.FUNCTIONS if cached.measures(f)] == [
        "search",
        "filter_fk",
        "filter_date",
    ]
    assert plain.measures("delete")
    assert "total cached 60 s" in cached.notes("filter_fk", 1_000_000)


def test_the_expected_cache_hit_rate_follows_from_the_key_space() -> None:
    """
    Scenario: the cache hit rate of each filter is recorded
      Given 45 requests a second, a 60 s cache and the method's key spaces
      When  the expected hit rates are computed
      Then  the supplier filter mostly hits (600 keys) and the search almost never does
    """
    assert tools.count_cache_keys("filter_fk", 1_000_000) == 600
    assert tools.count_cache_keys("filter_date", 1_000_000) == 2183
    assert tools.count_cache_keys("search", 1_000_000) == 100_000
    assert tools.count_cache_keys("search", 20_000) == 20_000
    with pytest.raises(ValueError, match="no filtered total"):
        tools.count_cache_keys("list_first", 1)

    assert tools.cache_hit_rate(600, 45.0, 60.0) == pytest.approx(4.5 / 5.5)
    assert tools.cache_hit_rate(100_000, 45.0, 60.0) < 0.03

    tool = tools.tool("hyperadmin_cached")
    result = run.new_result(tool, "1.0.0")
    result["functions"]["filter_fk"] = {
        "status": "ok",
        "figures": {**_FIGURES, "rps": 45.0, "aps": 45.0},
        **run.describe(tool, "filter_fk", 1_000_000),
    }
    summary = run.render_summary({"c": result}, _facts(functions=["filter_fk"]))
    assert "expected cache hits about 82% (600 keys)" in summary


# -- the search plan -----------------------------------------------------------------------


def test_the_scan_counters_say_whether_the_trigram_index_served_the_search() -> None:
    """
    Scenario: a search the shared index does not serve is shown, not assumed
      Given the trigram index and product sequential-scan counters around one search
      When  the verdict is computed and the search cell rendered
      Then  an index scan without a table scan passes, and a table scan is named in Notes
    """
    assert verify.scan_verdict((3, 10), (4, 10)) == {
        "trigram_index_scans": 1,
        "product_seq_scans": 0,
        "served_by_trigram_index": True,
    }
    seq = verify.scan_verdict((3, 10), (3, 11))
    assert seq["served_by_trigram_index"] is False

    outcome = {"status": "ok", "figures": _FIGURES, "search_plan": seq}
    assert run.cell_notes(outcome, None) == [
        "search not served by the trigram index (1 sequential scans of product)"
    ]
    assert run.cell_notes({**outcome, "search_plan": {"error": "GET answered 500"}}, None) == [
        "search plan not probed: GET answered 500"
    ]
    assert run.cell_notes({**outcome, "search_plan": verify.scan_verdict((0, 0), (1, 0))}, 1) == []


class _Checker(verify.Checker):
    """A checker whose HTTP and database calls are scripted."""

    def __init__(self, tool: tools.Tool, counts: list[tuple[int, int]], answer: object) -> None:
        super().__init__(tool, "http://app", "postgresql+psycopg://x@h/db", 20_000, "u", "p")
        self.counts, self.answer = counts, answer

    def scan_counts(self) -> tuple[int, int]:
        return self.counts.pop(0)

    def _send_all(self, plan: list[tools.Call]) -> Any:
        return self.answer


def test_the_search_probe_reads_the_counters_around_one_search() -> None:
    """
    Scenario: the probe measures the tool's own search request
      Given a contender whose search is served by the index, one that fails, and one without
            a search
      When  the search probe runs
      Then  the verdict, the failure or nothing comes back
    """
    ha = tools.tool("hyperadmin")
    assert _Checker(ha, [(0, 5), (2, 5)], object()).search_scans(settle=0)[
        "served_by_trigram_index"
    ]
    assert _Checker(ha, [(0, 5)], "GET /admin/product answered 500").search_scans(settle=0) == {
        "error": "GET /admin/product answered 500"
    }

    class NoSearch(tools.HyperAdmin):
        def plan(self, function: str, ctx: tools.Context) -> Any:
            return tools.Unsupported("no search", "https://example.org")

    assert _Checker(NoSearch(), [], None).search_scans(settle=0) is None


# -- the list total ------------------------------------------------------------------------


def test_the_total_on_the_page_is_checked_as_the_tool_promises() -> None:
    """
    Scenario: every contender shows the same total, an estimate marked as one, or no total
      Given a query whose count(*) is 1234567
      When  pages are checked for an exact, an estimated or no total
      Then  the count passes in any thousands spelling, a wrong count or an unmarked
            estimate is named, and a tool without a total is not asked for one
    """
    assert verify.total_problem("of 1234567 results", "exact", 1_234_567) is None
    assert verify.total_problem("of 1,234,567 items", "exact", 1_234_567) is None
    assert verify.total_problem('{"total": 1234567}', "exact", 1_234_567) is None
    assert verify.total_problem("of 12345678 results", "exact", 1_234_567) == (
        "the page does not show the total 1234567"
    )
    assert verify.total_problem("of ~1234567 results", "exact", 1_234_567) is not None
    assert verify.total_problem("of 25 results", "exact", 25) is None
    assert verify.total_problem("of ~1000123 results", "estimate", 1_000_000) is None
    assert verify.total_problem("of 1000000 results", "estimate", 1_000_000) == (
        "the page shows no total marked as an estimate (~)"
    )
    assert verify.total_problem("Next", "none", 1_000_000) is None
    assert verify.total_problem("", None, 0) is None


# -- the check's connections ---------------------------------------------------------------


def test_every_check_request_uses_a_new_connection() -> None:
    """
    Scenario: one check's dropped connection never becomes the next check's failure
      Given a checker for a contender
      When  it is created
      Then  its requests ask the app to close the connection after each answer
    """
    checker = verify.Checker(
        tools.tool("fastadmin"), "http://app", "postgresql+psycopg://h/db", 1, "u", "p"
    )

    assert checker.session.headers["Connection"] == "close"


def test_a_sign_in_without_an_answer_is_a_reason_not_a_crash(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Scenario: an app that drops the login page's connection fails its cells
      Given an app that closes the connection on the login page
      When  the checker signs in
      Then  it returns the reason instead of raising
    """
    checker = verify.Checker(
        tools.tool("sqladmin"), "http://app", "postgresql+psycopg://h/db", 1, "u", "p"
    )

    def drop(*_a: object, **_k: object) -> None:
        raise requests.ConnectionError

    monkeypatch.setattr(checker.session, "get", drop)

    assert checker.sign_in() == "GET /admin/login got no answer (ConnectionError)"


# -- processes -----------------------------------------------------------------------------


def test_a_changed_environment_is_rebuilt_in_place(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Scenario: a pin bump rebuilds an existing contender environment
      Given a contender venv built from an older requirements file
      When  the runner needs the environment again
      Then  uv recreates the venv with --clear and syncs exactly the pinned set
    """
    venv = tmp_path / "sqladmin"
    (venv / "bin").mkdir(parents=True)
    (venv / ".requirements.sha256").write_text("old")
    calls: list[list[str]] = []
    monkeypatch.setattr(run.shutil, "which", lambda _name: "/bin/uv")
    monkeypatch.setattr(run.subprocess, "run", lambda argv, **_k: calls.append(argv))

    interpreter = run.ensure_venv("sqladmin", "3.12", tmp_path)

    assert interpreter == venv / "bin" / "python"
    assert calls[0][:4] == ["/bin/uv", "venv", "--quiet", "--clear"]
    assert calls[1][:3] == ["/bin/uv", "pip", "sync"]
    assert (venv / ".requirements.sha256").read_text() != "old"
    calls.clear()
    (venv / "bin" / "python").touch()
    assert run.ensure_venv("sqladmin", "3.12", tmp_path) == interpreter
    assert calls == []  # unchanged: not rebuilt


def test_a_stopped_run_kills_the_whole_locust_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Scenario: SIGTERM leaves no load generator behind
      Given a command that starts a child of its own
      When  the runner is interrupted while waiting for it
      Then  the command and its child are both gone
    """
    pid_file = tmp_path / "child.pid"
    script = f"sleep 60 & echo $! > {pid_file}; wait"
    real_communicate = subprocess.Popen.communicate

    def interrupted(self: subprocess.Popen[str], *a: object, **k: object) -> Any:
        while not pid_file.exists() or not pid_file.read_text().strip():
            pass
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run.run_group(["/bin/sh", "-c", script], cwd=tmp_path, env=dict(os.environ))
    monkeypatch.setattr(subprocess.Popen, "communicate", real_communicate)

    child = int(pid_file.read_text())
    for _ in range(200):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        # A killed child stays a zombie of init until reaped; check its state.
        state = subprocess.run(
            ["/bin/ps", "-o", "stat=", "-p", str(child)],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if not state or state.startswith("Z"):
            break
    else:
        pytest.fail("the child of the interrupted command is still running")

    done = run.run_group([sys.executable, "-c", "print('ok')"], cwd=tmp_path, env=dict(os.environ))
    assert (done.returncode, done.stdout) == (0, "ok\n")


def test_an_interrupted_database_start_removes_the_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Scenario: Ctrl-C while PostgreSQL starts leaves no container behind
      Given docker started the container
      When  the runner is interrupted while waiting for the server to be ready
      Then  the container is removed and the interruption goes on
    """
    commands: list[list[str]] = []

    def docker(argv: list[str], **_k: object) -> object:
        commands.append(argv)
        if "pg_isready" in argv:
            raise KeyboardInterrupt
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(database.shutil, "which", lambda _name: "/bin/docker")
    monkeypatch.setattr(database.subprocess, "run", docker)

    with pytest.raises(KeyboardInterrupt):
        database.DockerPostgres()

    assert commands[-1][:4] == ["/bin/docker", "rm", "-f", "-v"]


def test_a_server_that_never_gets_ready_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a database that never answers stops the run without leaving a container
      Given pg_isready never succeeds
      When  the runner starts PostgreSQL
      Then  it gives up and removes the container
    """
    commands: list[list[str]] = []

    def docker(argv: list[str], **_k: object) -> object:
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 1 if "pg_isready" in argv else 0, b"", b"")

    monkeypatch.setattr(database.shutil, "which", lambda _name: "/bin/docker")
    monkeypatch.setattr(database.subprocess, "run", docker)
    monkeypatch.setattr(database.time, "sleep", lambda _s: None)

    with pytest.raises(SystemExit, match="did not become ready"):
        database.DockerPostgres()

    assert commands[-1][:4] == ["/bin/docker", "rm", "-f", "-v"]


def test_a_broken_contender_fails_its_cells_and_the_run_goes_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Scenario: an app crash shows up as failed cells, not as a lost run
      Given two contenders, the first of which does not start
      When  the runner runs both
      Then  the first one's functions are failed with the reason (or not supported), the
            second is measured, and summary.md is written
    """

    class Server(database.Server):
        admin_url = "postgresql+psycopg://h/postgres"
        stopped = False

        def __init__(self, _url: str) -> None:
            pass

        def recreate(self, database: str, template: str | None = None) -> str:
            return self.url(database)

        def set_stamp(self, database: str, stamp: str) -> None:
            pass

        def drop(self, database: str) -> None:
            pass

        def stop(self) -> None:
            Server.stopped = True

    def measure(tool: tools.Tool, functions: list[str], *_a: object) -> None:
        result = _a[-1]
        assert isinstance(result, dict)
        if tool.key == "starlette_admin":
            raise run.ContenderError("the app exited at start-up, see app.log")
        for function in functions:
            result["functions"][function] = {"status": "ok", "figures": _FIGURES}

    monkeypatch.setattr(run, "ExternalPostgres", Server)
    monkeypatch.setattr(run, "seed", lambda _url, _rows: {"product": 10})
    monkeypatch.setattr(run, "ensure_venv", lambda *_a: Path("/python"))
    monkeypatch.setattr(run, "measure_tool", measure)
    monkeypatch.setattr(run, "keep_awake", lambda: None)
    monkeypatch.setattr(run, "host_sample", dict)
    monkeypatch.setattr(run.signal, "signal", lambda *_a: None)

    run.main(
        [
            *("--tools", "starlette_admin,sqladmin", "--functions", "sign_in,filter_fk"),
            *("--database-url", "postgresql://h/db", "--no-idle-gate", "--out", str(tmp_path)),
        ]
    )

    summary = (tmp_path / "summary.md").read_text()
    assert "| Sign in | Starlette-Admin 1.0.4 | failed: ContenderError: the app exited" in summary
    assert "| Filter by foreign key | Starlette-Admin 1.0.4 | not supported" in summary
    assert "| Sign in | SQLAdmin 0.32.0 | 20 ms |" in summary
    assert (tmp_path / "results.json").exists()
    assert Server.stopped


def test_an_interrupted_run_still_writes_its_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """
    Scenario: Ctrl-C keeps what was measured
      Given a run interrupted while seeding
      When  the interruption unwinds
      Then  results.json and summary.md are written and the keep-awake helper is stopped
    """

    class Awake:
        terminated = False

        def terminate(self) -> None:
            Awake.terminated = True

    def interrupted(*_a: object) -> None:
        raise KeyboardInterrupt

    class Server(database.Server):
        admin_url = "postgresql+psycopg://h/postgres"

        def recreate(self, database: str, template: str | None = None) -> str:
            return self.url(database)

    monkeypatch.setattr(run, "ExternalPostgres", lambda _url: Server())
    monkeypatch.setattr(run, "seed", interrupted)
    monkeypatch.setattr(run, "keep_awake", Awake)
    monkeypatch.setattr(run, "host_sample", dict)
    monkeypatch.setattr(run.signal, "signal", lambda *_a: None)

    with pytest.raises(KeyboardInterrupt):
        run.main(["--database-url", "postgresql://h/db", "--out", str(tmp_path)])

    assert "# Admin comparison" in (tmp_path / "summary.md").read_text()
    assert Awake.terminated


def test_keep_awake_watches_the_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: the Mac stays awake exactly as long as the runner runs
      Given caffeinate exists, or does not
      When  the runner asks to keep the host awake
      Then  caffeinate watches the runner's own process id, or nothing is started
    """
    started: list[list[str]] = []
    monkeypatch.setattr(run.Path, "exists", lambda _self: True)
    monkeypatch.setattr(run.subprocess, "Popen", lambda argv: started.append(argv) or "proc")

    assert run.keep_awake() == "proc"
    assert started == [["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())]]

    monkeypatch.setattr(run.Path, "exists", lambda _self: False)
    assert run.keep_awake() is None


def test_a_bad_think_time_is_refused() -> None:
    """
    Scenario: the think time must be two numbers
      Given --wait "fast"
      When  the command line is parsed
      Then  the runner refuses it
    """
    assert run.parse_wait("0,0") == (0.0, 0.0)
    with pytest.raises(SystemExit):
        run.main(["--wait", "fast"])


def test_remaining_functions_fail_only_once() -> None:
    """
    Scenario: a function measured before the crash keeps its figures
      Given a contender with sign-in measured
      When  the rest of its functions are failed
      Then  sign-in keeps its figures and the others get the reason
    """
    tool = tools.tool("sqladmin")
    result = run.new_result(tool, "1")
    result["functions"]["sign_in"] = {"status": "ok"}

    run.fail_remaining(tool, ["sign_in", "search"], result, "boom", 10)

    assert result["functions"]["sign_in"] == {"status": "ok"}
    assert result["functions"]["search"] == {"status": "failed", "reason": "boom"}
    assert run._reason(RuntimeError("")) == "RuntimeError: no message"
    assert signal.SIGTERM  # the runner's stop signal exists on this platform


def test_a_measured_copy_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a contender's database is dropped once it is measured
      Given a server holding the copy "bench_sqladmin"
      When  the runner drops the copy
      Then  the server runs DROP DATABASE for that copy only
    """
    ran: list[str] = []

    class Server(database.Server):
        admin_url = "postgresql+psycopg://h/postgres"

        def execute(self, *statements: str) -> None:
            ran.extend(statements)

    run._drop_copy(Server(), "bench_sqladmin")

    assert ran == ['DROP DATABASE IF EXISTS "bench_sqladmin" WITH (FORCE)']


def test_a_copy_that_cannot_be_dropped_does_not_stop_the_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """
    Scenario: a failed drop is logged and the run goes on
      Given a server that refuses to drop a database
      When  the runner drops a contender's copy
      Then  no error is raised
      And   the log says which copy stayed
    """

    class Server(database.Server):
        admin_url = "postgresql+psycopg://h/postgres"

        def execute(self, *statements: str) -> None:
            raise RuntimeError("the server is gone")

    run._drop_copy(Server(), "bench_sqladmin")

    out = capsys.readouterr()
    assert "could not drop bench_sqladmin" in out.out + out.err


class _SeedServer(database.Server):
    """A server that remembers the template's stamp and counts how often it is recreated."""

    admin_url = "postgresql+psycopg://h/postgres"

    def __init__(self, stamp: str | None = None) -> None:
        self.kept = stamp
        self.recreated = 0

    def recreate(self, database: str, template: str | None = None) -> str:
        self.recreated += 1
        return self.url(database)

    def stamp(self, database: str) -> str | None:
        return self.kept

    def set_stamp(self, database: str, stamp: str) -> None:
        self.kept = stamp


_COUNTS = {"warehouse": 5, "supplier": 600, "product": 1000, "movement": 250}


def test_a_seed_made_the_same_way_is_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: a kept seed with the same rows, seed number and code is reused
      Given a first run that seeded 1,000 products and kept the template
      When  a second run with the same rows asks to reuse the seed
      Then  nothing is seeded again
      And   the report says the seed was reused, with the same row counts
    """
    seeded: list[int] = []
    monkeypatch.setattr(run, "seed", lambda _url, rows: seeded.append(rows) or dict(_COUNTS))
    server = _SeedServer()
    first = run.seed_template(server, 1000, reuse=True)

    second = run.seed_template(server, 1000, reuse=True)

    assert first["reused"] is False
    assert second == {"rows": _COUNTS, "seconds": 0.0, "reused": True}
    assert seeded == [1000]
    assert server.recreated == 1


@pytest.mark.parametrize("stamp", [None, "not json", '{"rows": 2000, "seed": 1, "code": "x"}'])
def test_a_seed_made_another_way_is_replaced(
    monkeypatch: pytest.MonkeyPatch, stamp: str | None
) -> None:
    """
    Scenario: a template without a matching stamp is seeded again
      Given a template with no stamp, a broken stamp or the stamp of another row count
      When  a run asks to reuse the seed
      Then  the template is dropped and seeded again
    """
    monkeypatch.setattr(run, "seed", lambda _url, _rows: dict(_COUNTS))
    server = _SeedServer(stamp)

    facts = run.seed_template(server, 1000, reuse=True)

    assert facts["reused"] is False
    assert server.recreated == 1


def test_a_kept_seed_is_not_reused_unless_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: without the option every run seeds
      Given a template seeded the same way by a former run
      When  a run does not ask to reuse the seed
      Then  the template is seeded again
    """
    monkeypatch.setattr(run, "seed", lambda _url, _rows: dict(_COUNTS))
    server = _SeedServer()
    run.seed_template(server, 1000, reuse=False)

    facts = run.seed_template(server, 1000, reuse=False)

    assert facts["reused"] is False
    assert server.recreated == 2


def test_a_kept_seed_lives_in_a_named_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Scenario: the Docker server mounts the volume it is given
      Given Docker is installed
      When  the server starts with the volume "bench-seed"
      Then  docker run mounts it at PostgreSQL's data directory
    """
    commands: list[list[str]] = []

    def fake_run(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(database.shutil, "which", lambda _name: "/bin/docker")
    monkeypatch.setattr(database.subprocess, "run", fake_run)

    database.DockerPostgres("bench-seed")

    start = commands[0]
    assert start[start.index("-v") + 1] == "bench-seed:/var/lib/postgresql/data"
