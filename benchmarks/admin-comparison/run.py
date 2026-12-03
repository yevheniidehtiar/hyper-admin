"""Run the admin comparison: one database, one seed, every contender, every function.

::

    uv sync --all-extras
    uv run python benchmarks/admin-comparison/run.py                      # the full method
    uv run python benchmarks/admin-comparison/run.py --tools sqladmin \\
        --rows 20000 --duration 10 --users 3 --no-idle-gate               # a smoke run

Steps: start PostgreSQL 17 in Docker (or use ``--database-url``), seed ``--rows`` products into
a template database, then per contender: create its virtualenv from ``envs/<tool>.txt`` with
``uv``, copy the template into a fresh database, start ``apps/<tool>_app.py`` with one uvicorn
worker, and run every function ``--repeats`` times through ``locustfile.py``; the last run
counts. While Locust runs, the peak CPU and resident memory of the app process and of the
database are sampled. Results land in ``--out``: one JSON file per run, ``results.json`` and
``summary.md``, written even when the run stops early.

A contender that crashes or never starts gets "failed" cells with the reason, and the run goes
on with the next one. Ctrl-C or ``SIGTERM`` stops the run: the app, Locust and the database
container are stopped, and the report of what was measured so far is written.

The numbers are only comparable on an idle machine: before every Locust run the idle gate of
``database.py`` waits for a quiet host (``--no-idle-gate`` skips it, for smoke runs only).
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import hashlib
import json
import os
import platform
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from database import (
    TEMPLATE_DB,
    DockerPostgres,
    ExternalPostgres,
    Gate,
    Server,
    free_port,
    host_sample,
    wait_for_quiet,
)
from models import DEFAULT_PRODUCTS
from seed import SEED, add_delete_pool, seed
from tools import (
    FILTERED_FUNCTIONS,
    FUNCTIONS,
    LABELS,
    TOOLS,
    Context,
    Tool,
    Unsupported,
    cache_hit_rate,
    count_cache_keys,
)
from verify import Checker

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

BENCH_DIR = Path(__file__).resolve().parent
ROOT = BENCH_DIR.parents[1]
USERNAME = "bench"
PASSWORD = "bench-password"  # noqa: S105 - the throwaway benchmark user
MIB = 1024 * 1024
WSGI_THREADS = 15


class ContenderError(RuntimeError):
    """A contender's app could not be started or measured; the run goes on without it."""


def _log(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


# -- pure helpers --------------------------------------------------------------------------


def pinned_version(requirements: str, package: str) -> str:
    """The ``==`` version of ``package`` in a requirements file, or ``"unpinned"``."""
    wanted = re.sub(r"[-_.]+", "-", package).lower()
    for line in requirements.splitlines():
        name, sep, version = line.split("#", 1)[0].strip().partition("==")
        if sep and re.sub(r"[-_.]+", "-", name.split("[", 1)[0]).lower() == wanted:
            return version.strip()
    return "unpinned"


def parse_list(raw: str, allowed: tuple[str, ...] | list[str], what: str) -> list[str]:
    """Comma-separated names from ``raw``, each one of ``allowed``, in ``allowed`` order."""
    names = [n.strip() for n in raw.split(",") if n.strip()]
    unknown = sorted(set(names) - set(allowed))
    if unknown:
        msg = f"unknown {what}: {', '.join(unknown)}; expected some of {', '.join(allowed)}"
        raise ValueError(msg)
    return [n for n in allowed if n in names]


def parse_wait(raw: str) -> tuple[float, float]:
    """``(min, max)`` seconds of think time from ``"0.2,0.6"``."""
    low, high = (float(x) for x in raw.split(","))
    return low, high


def offered_load(users: int, wait: str) -> str:
    """What the load shape lets the figures say: the sentence above the table."""
    low, high = parse_wait(wait)
    mean = (low + high) / 2
    if mean <= 0:
        return (
            f"Load: no think time. Each of the {users} users sends its next action as soon as "
            "the last one is answered, so actions/s is the contender's throughput at "
            f"{users} concurrent users."
        )
    return (
        f"Load: a closed loop of {users} users, each waiting {low:g} to {high:g} s between "
        f"actions, so the client offers at most {users / mean:.0f} actions/s whatever the "
        f"contender (users / mean think time). Actions/s and req/s follow from that ceiling "
        "and the latency: compare the latencies at this load, not the rates. For throughput, "
        "run with `--wait 0,0`."
    )


def _ms(value: float) -> str:
    return f"{value:.0f} ms"


def cell_notes(outcome: dict[str, Any], usual_requests: int | None) -> list[str]:
    """The notes of a measured cell: the tool's own, the request count when it differs from
    the other contenders', the expected count-cache hit rate and the search plan."""
    notes = list(outcome.get("notes", []))
    requests = outcome.get("requests_per_action")
    if usual_requests is not None and requests is not None and requests != usual_requests:
        plural = "s" if requests != 1 else ""
        notes.append(f"{requests} request{plural} per action (others {usual_requests})")
    cache = outcome.get("count_cache")
    if cache:
        rate = cache_hit_rate(cache["keys"], outcome["figures"]["rps"], cache["ttl"])
        notes.append(f"expected cache hits about {rate:.0%} ({cache['keys']:,} keys)")
    scans = outcome.get("search_plan")
    if scans is not None:
        if "error" in scans:
            notes.append(f"search plan not probed: {scans['error']}")
        elif not scans["served_by_trigram_index"]:
            notes.append(
                "search not served by the trigram index "
                f"({scans['product_seq_scans']} sequential scans of product)"
            )
    return notes


def _usual_requests(results: dict[str, dict[str, Any]], function: str) -> int | None:
    """The most common number of requests per action of ``function`` over the contenders."""
    counts = collections.Counter(
        outcome["requests_per_action"]
        for result in results.values()
        if (outcome := result["functions"].get(function)) is not None
        and "requests_per_action" in outcome
    )
    return counts.most_common(1)[0][0] if counts else None


def _cell_row(label: str, title: str, outcome: dict[str, Any], usual: int | None) -> str:
    status = outcome["status"]
    blank = " | " * 7
    if status == "unsupported":
        return f"| {label} | {title} | not supported ([docs]({outcome['doc']})){blank}|"
    if status == "failed":
        # A reason quoted from a log may hold a "|", which would split the table row.
        reason = str(outcome["reason"]).replace("|", "\\|")
        return f"| {label} | {title} | failed: {reason}{blank}|"
    fig = outcome["figures"]
    aps = f"{fig['aps']:.1f}" if "aps" in fig else "not counted"
    return (
        f"| {label} | {title} | {_ms(fig['p50'])} | {_ms(fig['p95'])} | {_ms(fig['p99'])} | "
        f"{fig['error_rate']:.1%} ({fig['failures']}) | {aps} | {fig['rps']:.1f} | "
        f"{outcome.get('requests_per_action', '')} | {'; '.join(cell_notes(outcome, usual))} |"
    )


def _peak(value: float | None, unit: str) -> str:
    if value is None:
        return "not measured"
    return f"{value:.0f} %" if unit == "%" else f"{value / MIB:.0f} MiB"


def render_summary(results: dict[str, dict[str, Any]], facts: dict[str, Any]) -> str:
    """The Markdown report of a run: one row per function and contender, then resources."""
    lines = [
        f"# Admin comparison, {facts['date']}",
        "",
        (
            f"{facts['rows']:,} products, {facts['users']} users (ramp {facts['ramp']:.0f} s), "
            f"{facts['seconds']:.0f} s per function, last of {facts['repeats']} runs, one "
            f"uvicorn worker per app, page size 25, {facts.get('database', 'no database')}, "
            f"{facts['machine']}. "
            f"Idle gate: {'on' if facts['idle_gate'] else 'OFF (numbers not comparable)'}."
        ),
        "",
        offered_load(facts["users"], facts.get("wait", "0.2,0.6")),
        "",
        (
            "Method: docs/specs/admin-comparison-benchmark.md. Configs: apps/CONFIG.md. "
            "Latencies are over every request of the function; an action is all the requests "
            "of one function (Req/action), so compare actions/s across contenders."
        ),
        "",
        (
            "| Function | Contender | Median | p95 | p99 | Errors | Actions/s | req/s "
            "| Req/action | Notes |"
        ),
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for function in facts["functions"]:
        usual = _usual_requests(results, function)
        for result in results.values():
            outcome = result["functions"].get(function)
            if outcome is not None:
                title = f"{result['title']} {result['version']}"
                lines.append(_cell_row(LABELS[function], title, outcome, usual))
    lines += [
        "",
        "| Contender | App CPU peak | App RSS peak | DB CPU peak | DB memory peak |",
        "|---|---:|---:|---:|---:|",
    ]
    for result in results.values():
        res = result.get("resources", {})
        lines.append(
            f"| {result['title']} {result['version']} | {_peak(res.get('app_cpu'), '%')} | "
            f"{_peak(res.get('app_rss'), 'B')} | {_peak(res.get('db_cpu'), '%')} | "
            f"{_peak(res.get('db_mem'), 'B')} |"
        )
    caveats = [c for result in results.values() for c in result.get("caveats", [])]
    if any(result.get("wsgi") for result in results.values()):
        caveats.append(
            f"The WSGI baselines run each request on one of {WSGI_THREADS} threads in one "
            "process. argon2-cffi and libpq release the GIL, so they check passwords and wait "
            "for the database on several cores at once, and their app CPU can pass 100 %; the "
            "ASGI apps run Python on one core (sign-in: see Notes)."
        )
    if caveats:
        lines += ["", "Read before comparing:", ""]
        lines += [f"- {caveat}" for caveat in caveats]
    return "\n".join(lines) + "\n"


#: A Locust log line: ``[time] host/LEVEL/logger: message``.
_LOG_LINE = re.compile(r"^\[[^\]]+\] [^/]+/(?P<level>[A-Z]+)/[^:]+:\s?(?P<message>.*)$")
#: The last line of a traceback: ``ValueError: ...``, ``sqlalchemy.exc.ProgrammingError: ...``.
_EXCEPTION_LINE = re.compile(r"^(?:\w+\.)*\w*(?:Error|Exception|Exit)(?::.*)?$")
_ERROR_ROW = re.compile(r"^\d+\s{2,}(?P<error>\S.*)$")


def failure_reason(output: str) -> str | None:
    """The first line of ``output`` (a process's stderr and stdout) that says what went wrong.

    In this order: the first entry of Locust's "Error report" (the request that failed and
    why), the first exception line of a traceback, the first ``ERROR`` or ``CRITICAL`` log
    message, the last log message, the last non-empty line. ``None`` for empty output.
    """
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if "Error report" in lines:
        for line in lines[lines.index("Error report") + 1 :]:
            if row := _ERROR_ROW.match(line):
                return row["error"].strip()
    for line in lines:
        if _EXCEPTION_LINE.match(line):
            return line
    logs = [found for line in lines if (found := _LOG_LINE.match(line))]
    for log in logs:
        if log["level"] in {"ERROR", "CRITICAL"} and log["message"].strip():
            return log["message"].strip()
    if logs and logs[-1]["message"].strip():
        return logs[-1]["message"].strip()
    return lines[-1] if lines else None


def no_figures_reason(
    locust: subprocess.CompletedProcess[str], app_exit: int | None, app_log: str
) -> str:
    """Why a Locust run wrote no figures, for the failed cell: the app's crash if it exited,
    else what Locust printed."""
    if app_exit is not None:
        detail = failure_reason(app_log) or "no output"
        how = (
            f"was killed by signal {-app_exit}" if app_exit < 0 else f"exited with code {app_exit}"
        )
        return f"the app {how}: {detail}"
    detail = failure_reason(f"{locust.stderr}\n{locust.stdout}")
    return f"locust wrote no figures: {detail or f'exit code {locust.returncode}, no output'}"


def merge_peaks(peaks: list[dict[str, float | None]]) -> dict[str, float | None]:
    """The highest value of each resource over several runs (``None`` when never measured)."""
    merged: dict[str, float | None] = {}
    for peak in peaks:
        for key, value in peak.items():
            if value is not None:
                current = merged.get(key)
                merged[key] = value if current is None else max(current, value)
            else:
                merged.setdefault(key, None)
    return merged


def requests_per_action(tool: Tool, function: str, rows: int) -> int | None:
    """How many requests one action of ``function`` sends (``None``: not supported)."""
    if function == "sign_in":
        return 2  # the login page, then the credentials
    plan = tool.plan(function, _probe_context(rows))
    return None if isinstance(plan, Unsupported) else len(plan)


def describe(tool: Tool, function: str, rows: int) -> dict[str, Any]:
    """What the report prints next to a cell of ``tool``, whatever its figures."""
    info: dict[str, Any] = {
        "notes": tool.notes(function, rows),
        "requests_per_action": requests_per_action(tool, function, rows),
    }
    if tool.count_cache_ttl and function in FILTERED_FUNCTIONS:
        info["count_cache"] = {
            "ttl": tool.count_cache_ttl,
            "keys": count_cache_keys(function, rows),
        }
    return info


def new_result(tool: Tool, version: str) -> dict[str, Any]:
    """The empty result of a contender, filled in as its functions are measured."""
    return {
        "title": tool.title,
        "version": version,
        "functions": {},
        "resources": {},
        "caveats": [tool.caveat] if tool.caveat else [],
        "wsgi": tool.wsgi,
    }


def fail_remaining(
    tool: Tool, functions: list[str], result: dict[str, Any], reason: str, rows: int
) -> None:
    """Give every function of ``tool`` not measured yet a "failed" (or "not supported") cell."""
    for function in functions:
        if function in result["functions"]:
            continue
        plan = [] if function == "sign_in" else tool.plan(function, _probe_context(rows))
        if isinstance(plan, Unsupported):
            outcome = {"status": "unsupported", "doc": plan.doc, "reason": plan.reason}
        else:
            outcome = {"status": "failed", "reason": reason}
        result["functions"][function] = outcome


# -- processes -----------------------------------------------------------------------------


def _kill_group(proc: subprocess.Popen[Any]) -> None:
    """Stop ``proc`` and everything it started (its own process group)."""
    for sig, wait in ((signal.SIGTERM, 10.0), (signal.SIGKILL, 5.0)):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=wait)
            return


def run_group(
    argv: Sequence[str], *, cwd: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """``subprocess.run`` in a process group of its own, killed as a whole on any exception.

    ``subprocess.run`` kills only the child it started; a grandchild (a wrapper's child, a
    worker) would outlive a Ctrl-C or ``SIGTERM`` of the runner and keep loading the host.
    """
    proc = subprocess.Popen(  # noqa: S603 - fixed argv
        list(argv),
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate()
    except BaseException:
        _kill_group(proc)
        raise
    return subprocess.CompletedProcess(list(argv), proc.returncode, out, err)


def keep_awake() -> subprocess.Popen[bytes] | None:
    """On macOS, keep the host from idle sleep until this process exits.

    An idle Mac can sleep mid-run: the clock stops and the run measures nothing.
    ``caffeinate -w`` watches this process and ends with it, however it ends.
    """
    caffeinate = Path("/usr/bin/caffeinate")
    if not caffeinate.exists():
        return None
    return subprocess.Popen([str(caffeinate), "-i", "-w", str(os.getpid())])  # noqa: S603


# -- contender environment and app ---------------------------------------------------------


def ensure_venv(name: str, python: str, venvs: Path) -> Path:
    """The interpreter of the virtualenv of ``envs/<name>.txt``, rebuilt when it changed."""
    requirements = BENCH_DIR / "envs" / f"{name}.txt"
    digest = hashlib.sha256(requirements.read_bytes() + python.encode()).hexdigest()
    venv = venvs / name
    marker = venv / ".requirements.sha256"
    interpreter = venv / "bin" / "python"
    if marker.exists() and marker.read_text() == digest and interpreter.exists():
        return interpreter
    uv = shutil.which("uv")
    if uv is None:
        msg = "uv is not on PATH: it builds the contender environments"
        raise SystemExit(msg)
    _log(f"   building {venv} from {requirements.name}")
    # --clear: an earlier pin, Python or a failed install left a venv there; start over.
    subprocess.run(  # noqa: S603 - fixed argv
        [uv, "venv", "--quiet", "--clear", "--python", python, str(venv)], check=True
    )
    # sync, not install: exactly the pinned set, nothing left from an earlier file.
    subprocess.run(  # noqa: S603 - fixed argv
        [uv, "pip", "sync", "--quiet", "--python", str(interpreter), str(requirements)],
        check=True,
    )
    marker.write_text(digest)
    return interpreter


@contextlib.contextmanager
def app_process(
    interpreter: Path, tool: Tool, database_url: str, log: Path
) -> Iterator[tuple[str, subprocess.Popen[bytes]]]:
    """Start ``apps/<app>_app.py`` with one uvicorn worker; yield its URL and process."""
    port = free_port()
    with log.open("w") as out:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv
            [
                str(interpreter),
                *("-m", "uvicorn", f"apps.{tool.app_key}_app:app"),
                *("--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"),
            ],
            cwd=BENCH_DIR,
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": os.environ.get("HOME", ""),
                "BENCH_DATABASE_URL": database_url,
                "BENCH_USERNAME": USERNAME,
                "BENCH_PASSWORD": PASSWORD,
                **tool.app_env,
            },
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            with (
                contextlib.suppress(OSError),
                urllib.request.urlopen(base + tool.login_path, timeout=2) as resp,  # noqa: S310
            ):
                if resp.status == 200:  # noqa: PLR2004 - HTTP OK
                    break
            if proc.poll() is not None:
                msg = f"the app exited at start-up, see {log}"
                raise ContenderError(msg)
            time.sleep(1)
        else:
            msg = f"the app did not answer its login page in 120 s, see {log}"
            raise ContenderError(msg)
        yield base, proc
    finally:
        proc.terminate()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=10)
        if proc.poll() is None:
            proc.kill()


class Sampler(threading.Thread):
    """Peak CPU and RSS of the app process (and its children) and of the database server."""

    def __init__(self, pid: int, server: Server) -> None:
        super().__init__(daemon=True)
        import psutil  # noqa: PLC0415 - runner-only dependency

        self.process = psutil.Process(pid)
        self.server = server
        self.stopped = threading.Event()
        self.peaks: dict[str, float | None] = {
            "app_cpu": None,
            "app_rss": None,
            "db_cpu": None,
            "db_mem": None,
        }

    def _bump(self, key: str, value: float) -> None:
        current = self.peaks[key]
        self.peaks[key] = value if current is None else max(current, value)

    def run(self) -> None:
        import psutil  # noqa: PLC0415 - runner-only dependency

        processes = [self.process, *self.process.children(recursive=True)]
        for proc in processes:
            proc.cpu_percent(None)
        while not self.stopped.wait(1.0):
            try:
                self._bump("app_cpu", sum(p.cpu_percent(None) for p in processes))
                self._bump("app_rss", sum(p.memory_info().rss for p in processes))
            except psutil.Error:
                return
            db = self.server.stats()
            if db is not None:
                self._bump("db_cpu", db[0])
                self._bump("db_mem", db[1])

    def stop(self) -> dict[str, float | None]:
        self.stopped.set()
        self.join(timeout=10)
        return dict(self.peaks)


# -- Locust --------------------------------------------------------------------------------


def run_locust(
    key: str,
    function: str,
    base: str,
    out: Path,
    args: argparse.Namespace,
    extra: dict[str, str],
    app: subprocess.Popen[bytes] | None = None,
) -> dict[str, Any]:
    """Run Locust for one function and return its figures.

    Raises :class:`RuntimeError` with the reason (:func:`no_figures_reason`) when it wrote
    none; ``app`` is the app process, whose crash is then the reason.
    """
    out.unlink(missing_ok=True)
    spawn_rate = max(args.users / max(args.ramp, 0.1), 0.1)
    run = run_group(
        [
            *(sys.executable, "-m", "locust"),
            *("-f", str(BENCH_DIR / "locustfile.py"), "--headless", "--only-summary"),
            *("-u", str(args.users), "-r", f"{spawn_rate:.3f}"),
            *("-t", f"{int(args.ramp + args.warmup + args.duration) + 120}s"),
            *("--host", base),
        ],
        cwd=BENCH_DIR,
        env={
            **os.environ,
            "BENCH_TOOL": key,
            "BENCH_FUNCTION": function,
            "BENCH_ROWS": str(args.rows),
            "BENCH_USERS": str(args.users),
            "BENCH_WARMUP": str(args.warmup),
            "BENCH_SECONDS": str(args.duration),
            "BENCH_OUT": str(out),
            "BENCH_USERNAME": USERNAME,
            "BENCH_PASSWORD": PASSWORD,
            "BENCH_WAIT": args.wait,
            **extra,
        },
    )
    if not out.exists():
        app_exit = app.poll() if app is not None else None
        log = args.out / key / "app.log"
        app_log = log.read_text(errors="replace") if app_exit is not None and log.exists() else ""
        raise RuntimeError(no_figures_reason(run, app_exit, app_log))
    figures: dict[str, Any] = json.loads(out.read_text())
    return figures


def seed_stamp(rows: int) -> dict[str, Any]:
    """What identifies a seed: the row count, the seed number and the code that writes it."""
    code = hashlib.sha256()
    for name in ("models.py", "seed.py"):
        code.update((BENCH_DIR / name).read_bytes())
    return {"rows": rows, "seed": SEED, "code": code.hexdigest()[:16]}


def seed_template(server: Server, rows: int, *, reuse: bool) -> dict[str, Any]:
    """Seed the template database, or with ``reuse`` keep one a former run seeded the same
    way. Returns the ``seed`` facts of the report."""
    wanted = seed_stamp(rows)
    if reuse:
        try:
            found = json.loads(server.stamp(TEMPLATE_DB) or "{}")
        except ValueError:
            found = {}
        if {key: found.get(key) for key in wanted} == wanted:
            counts = found["counts"]
            _log(f"== reusing the seed of {sum(counts.values()):,} rows")
            return {"rows": counts, "seconds": 0.0, "reused": True}
    started = time.perf_counter()
    counts = seed(server.recreate(TEMPLATE_DB), rows)
    seconds = round(time.perf_counter() - started, 1)
    # Written last: a seed that was interrupted has no stamp and is never reused.
    server.set_stamp(TEMPLATE_DB, json.dumps({**wanted, "counts": counts}))
    _log(f"== seeded {sum(counts.values()):,} rows in {seconds} s")
    return {"rows": counts, "seconds": seconds, "reused": False}


def _drop_copy(server: Server, database: str) -> None:
    """Drop a measured contender's database; a failure is logged, not raised."""
    try:
        server.drop(database)
    except Exception as exc:
        _log(f"   could not drop {database}: {_reason(exc)}")


def measure_tool(
    tool: Tool,
    functions: list[str],
    interpreter: Path,
    server: Server,
    args: argparse.Namespace,
    gate: Gate | None,
    result: dict[str, Any],
) -> None:
    """Check and measure every function of ``tool``, filling ``result`` as it goes."""
    key = tool.key
    database = f"bench_{key}"
    server.recreate(database, TEMPLATE_DB)
    outcomes: dict[str, Any] = result["functions"]
    run_dir = args.out / key
    run_dir.mkdir(parents=True, exist_ok=True)
    with app_process(interpreter, tool, server.url(database, "asyncpg"), run_dir / "app.log") as (
        base,
        app,
    ):
        problems = Checker(tool, base, server.url(database), args.rows, USERNAME, PASSWORD)
        checks = problems.check_all(functions)
        result["search_plan"] = problems.search_plan
        for function in functions:
            # Every tool signs in (the method requires login); the rest may be unsupported.
            plan = [] if function == "sign_in" else tool.plan(function, _probe_context(args.rows))
            if isinstance(plan, Unsupported):
                outcomes[function] = {
                    "status": "unsupported",
                    "doc": plan.doc,
                    "reason": plan.reason,
                }
                continue
            if checks.get(function):
                # A fast wrong answer would look like a fast tool: not measured.
                outcomes[function] = {"status": "failed", "reason": f"check: {checks[function]}"}
                _log(f"   {key} {function} failed its check: {checks[function]}")
                continue
            for i in range(args.repeats):
                extra: dict[str, str] = {}
                if function == "delete":
                    first, last = add_delete_pool(
                        server.url(database), args.delete_pool, f"{i + 1}"
                    )
                    extra = {"BENCH_DELETE_FIRST": str(first), "BENCH_DELETE_LAST": str(last)}
                if gate is not None:
                    wait_for_quiet(gate)
                sampler = Sampler(app.pid, server)
                sampler.start()
                try:
                    figures = run_locust(
                        key, function, base, run_dir / f"{function}-{i + 1}.json", args, extra, app
                    )
                except RuntimeError as exc:
                    sampler.stop()
                    outcomes[function] = {"status": "failed", "reason": str(exc)}
                    _log(f"   {key} {function} failed: {exc}")
                    break
                figures["resources"] = sampler.stop()
                (run_dir / f"{function}-{i + 1}.json").write_text(json.dumps(figures, indent=2))
                fig = figures["figures"]
                _log(
                    f"   {key} {function} run {i + 1}: {fig.get('aps', 0):.1f} actions/s, "
                    f"{fig['rps']:.1f} req/s, median {fig['p50']:.0f} ms, "
                    f"p95 {fig['p95']:.0f} ms, errors {fig['error_rate']:.1%}"
                )
                # The last run counts.
                outcomes[function] = {
                    "status": "ok",
                    **figures,
                    **describe(tool, function, args.rows),
                }
                if function == "search":
                    outcomes[function]["search_plan"] = problems.search_plan
            if outcomes[function]["status"] == "ok":
                result["resources"] = merge_peaks(
                    [result["resources"], outcomes[function]["resources"]]
                )


def _probe_context(rows: int) -> Context:
    """A context to ask a tool whether it supports a function at all."""
    return Context(rows=rows, rng=random.Random(0), delete_id=1)  # noqa: S311 - not security


def _reason(exc: BaseException) -> str:
    lines = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {lines[0] if lines else 'no message'}"


def write_report(out: Path, results: dict[str, dict[str, Any]], facts: dict[str, Any]) -> str:
    """Write ``results.json`` and ``summary.md``; return the summary."""
    (out / "results.json").write_text(json.dumps({"facts": facts, "results": results}, indent=2))
    summary = render_summary(results, facts)
    (out / "summary.md").write_text(summary)
    return summary


# -- main ----------------------------------------------------------------------------------


def _machine() -> str:
    try:
        chip = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        chip = platform.processor() or sys.platform
    return f"{chip}, {os.cpu_count()} CPUs"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tools", default=",".join(TOOLS), help="comma-separated contenders")
    parser.add_argument("--functions", default=",".join(FUNCTIONS), help="comma-separated")
    parser.add_argument("--rows", type=int, default=DEFAULT_PRODUCTS, help="product rows")
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--ramp", type=float, default=10.0, help="seconds to start all users")
    parser.add_argument("--warmup", type=float, default=5.0, help="seconds after the ramp")
    parser.add_argument("--duration", type=float, default=60.0, help="seconds per function")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument(
        "--wait",
        default="0.2,0.6",
        help="think time between a user's actions, min,max s (0,0 measures throughput)",
    )
    parser.add_argument("--delete-pool", type=int, default=50_000, help="rows to delete")
    parser.add_argument("--python", default="3.12", help="Python of the contender venvs")
    parser.add_argument("--database-url", help="a PostgreSQL server to use instead of Docker")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "admin-comparison")
    parser.add_argument(
        "--keep-seed",
        action="store_true",
        help="keep the seeded template for later runs with the same --rows (Docker: in the "
        "volume hyperadmin-bench-seed-<rows>) and reuse one that is there",
    )
    parser.add_argument("--max-load", type=float, default=2.0)
    parser.add_argument("--min-idle", type=float, default=85.0)
    parser.add_argument("--hold", type=float, default=60.0)
    parser.add_argument("--quiet-wait", type=float, default=25 * 60.0)
    parser.add_argument(
        "--no-idle-gate",
        dest="idle_gate",
        action="store_false",
        help="run on a busy host anyway (the numbers are then not comparable)",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        tools = parse_list(args.tools, list(TOOLS), "tools")
        functions = parse_list(args.functions, FUNCTIONS, "functions")
        parse_wait(args.wait)
    except ValueError as exc:
        parser.error(str(exc))
    gate = (
        Gate(args.max_load, args.min_idle, args.hold, args.quiet_wait) if args.idle_gate else None
    )
    args.out = args.out.resolve()  # the apps start in another directory
    args.out.mkdir(parents=True, exist_ok=True)
    facts: dict[str, Any] = {
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "rows": args.rows,
        "users": args.users,
        "ramp": args.ramp,
        "seconds": args.duration,
        "repeats": args.repeats,
        "wait": args.wait,
        "machine": _machine(),
        "idle_gate": args.idle_gate,
        "functions": functions,
        "host_at_start": host_sample(),
    }
    results: dict[str, dict[str, Any]] = {}
    # SIGTERM unwinds like Ctrl-C, so the apps stop and the container is removed.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    awake = keep_awake()
    server: Server | None = None
    try:
        volume = f"hyperadmin-bench-seed-{args.rows}" if args.keep_seed else None
        server = (
            ExternalPostgres(args.database_url) if args.database_url else DockerPostgres(volume)
        )
        facts["database"] = server.version()
        facts["seed"] = seed_template(server, args.rows, reuse=args.keep_seed)
        for key in tools:
            tool = TOOLS[key]
            own = [f for f in functions if tool.measures(f)]
            if not own:
                continue
            _log(f"== {key}")
            requirements = (BENCH_DIR / "envs" / f"{tool.app_key}.txt").read_text()
            result = results[key] = new_result(tool, pinned_version(requirements, tool.package))
            try:
                interpreter = ensure_venv(tool.app_key, args.python, args.out / "venvs")
                measure_tool(tool, own, interpreter, server, args, gate, result)
            except Exception as exc:
                _log(f"   {key} stopped: {_reason(exc)}")
                fail_remaining(tool, own, result, _reason(exc), args.rows)
            finally:
                # One copy at a time: with a large table every kept copy fills the disk.
                _drop_copy(server, f"bench_{key}")
    finally:
        if server is not None:
            server.stop()
        if awake is not None:
            awake.terminate()
        summary = write_report(args.out, results, facts)
    _log("\n" + summary)


if __name__ == "__main__":
    main()
