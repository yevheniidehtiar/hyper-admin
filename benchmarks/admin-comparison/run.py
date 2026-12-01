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
``summary.md``.

The numbers are only comparable on an idle machine: before every Locust run the idle gate of
``database.py`` waits for a quiet host (``--no-idle-gate`` skips it, for smoke runs only).
"""

from __future__ import annotations

import argparse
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
from seed import add_delete_pool, seed
from tools import FUNCTIONS, LABELS, TOOLS, Context, Tool, Unsupported
from verify import Checker

if TYPE_CHECKING:
    from collections.abc import Iterator

BENCH_DIR = Path(__file__).resolve().parent
ROOT = BENCH_DIR.parents[1]
USERNAME = "bench"
PASSWORD = "bench-password"  # noqa: S105 - the throwaway benchmark user
MIB = 1024 * 1024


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


def _ms(value: float) -> str:
    return f"{value:.0f} ms"


def _cell_row(label: str, title: str, outcome: dict[str, Any]) -> str:
    status = outcome["status"]
    if status == "unsupported":
        return f"| {label} | {title} | not supported ([docs]({outcome['doc']})) | | | | |"
    if status == "failed":
        return f"| {label} | {title} | failed: {outcome['reason']} | | | | |"
    fig = outcome["figures"]
    return (
        f"| {label} | {title} | {fig['rps']:.1f} | {_ms(fig['p50'])} | {_ms(fig['p95'])} | "
        f"{_ms(fig['p99'])} | {fig['error_rate']:.1%} ({fig['failures']}) |"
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
            f"uvicorn worker per app, page size 25, {facts['database']}, {facts['machine']}. "
            f"Idle gate: {'on' if facts['idle_gate'] else 'OFF (numbers not comparable)'}."
        ),
        "",
        "Method: docs/specs/admin-comparison-benchmark.md. Configs: apps/CONFIG.md.",
        "",
        "| Function | Contender | req/s | Median | p95 | p99 | Errors |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for function in facts["functions"]:
        for result in results.values():
            outcome = result["functions"].get(function)
            if outcome is not None:
                title = f"{result['title']} {result['version']}"
                lines.append(_cell_row(LABELS[function], title, outcome))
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
    return "\n".join(lines) + "\n"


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


# -- contender environment and app ---------------------------------------------------------


def ensure_venv(key: str, python: str, venvs: Path) -> Path:
    """The interpreter of ``key``'s virtualenv, built from ``envs/<key>.txt`` when it changed."""
    requirements = BENCH_DIR / "envs" / f"{key}.txt"
    digest = hashlib.sha256(requirements.read_bytes() + python.encode()).hexdigest()
    venv = venvs / key
    marker = venv / ".requirements.sha256"
    interpreter = venv / "bin" / "python"
    if marker.exists() and marker.read_text() == digest and interpreter.exists():
        return interpreter
    uv = shutil.which("uv")
    if uv is None:
        msg = "uv is not on PATH: it builds the contender environments"
        raise SystemExit(msg)
    _log(f"   building {venv} from {requirements.name}")
    subprocess.run([uv, "venv", "--quiet", "--python", python, str(venv)], check=True)  # noqa: S603
    subprocess.run(  # noqa: S603 - fixed argv
        [uv, "pip", "install", "--quiet", "--python", str(interpreter), "-r", str(requirements)],
        check=True,
    )
    marker.write_text(digest)
    return interpreter


@contextlib.contextmanager
def app_process(
    interpreter: Path, key: str, database_url: str, log: Path
) -> Iterator[tuple[str, int]]:
    """Start ``apps/<key>_app.py`` with one uvicorn worker; yield its URL and process id."""
    port = free_port()
    with log.open("w") as out:
        proc = subprocess.Popen(  # noqa: S603 - fixed argv
            [
                str(interpreter),
                *("-m", "uvicorn", f"apps.{key}_app:app"),
                *("--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"),
            ],
            cwd=BENCH_DIR,
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": os.environ.get("HOME", ""),
                "BENCH_DATABASE_URL": database_url,
                "BENCH_USERNAME": USERNAME,
                "BENCH_PASSWORD": PASSWORD,
            },
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(120):
            with (
                contextlib.suppress(OSError),
                urllib.request.urlopen(base + TOOLS[key].login_path, timeout=2) as resp,  # noqa: S310
            ):
                if resp.status == 200:  # noqa: PLR2004 - HTTP OK
                    break
            if proc.poll() is not None:
                msg = f"{key} app exited, see {log}"
                raise SystemExit(msg)
            time.sleep(1)
        else:
            msg = f"{key} app did not come up, see {log}"
            raise SystemExit(msg)
        yield base, proc.pid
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
    key: str, function: str, base: str, out: Path, args: argparse.Namespace, extra: dict[str, str]
) -> dict[str, Any]:
    out.unlink(missing_ok=True)
    # An idle Mac can sleep mid-run: the clock stops and the run measures nothing.
    awake = ["/usr/bin/caffeinate", "-i"] if Path("/usr/bin/caffeinate").exists() else []
    spawn_rate = max(args.users / max(args.ramp, 0.1), 0.1)
    run = subprocess.run(  # noqa: S603 - fixed argv
        [
            *awake,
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
        capture_output=True,
        text=True,
        check=False,
    )
    if not out.exists():
        msg = f"locust {key} {function} wrote no figures:\n{run.stderr[-2000:]}"
        raise RuntimeError(msg)
    figures: dict[str, Any] = json.loads(out.read_text())
    return figures


def measure_tool(
    tool: Tool,
    functions: list[str],
    interpreter: Path,
    server: Server,
    args: argparse.Namespace,
    gate: Gate | None,
) -> dict[str, Any]:
    key = tool.key
    database = f"bench_{key}"
    server.recreate(database, TEMPLATE_DB)
    outcomes: dict[str, Any] = {}
    peaks: list[dict[str, float | None]] = []
    run_dir = args.out / key
    run_dir.mkdir(parents=True, exist_ok=True)
    with app_process(interpreter, key, server.url(database, "asyncpg"), run_dir / "app.log") as (
        base,
        pid,
    ):
        problems = Checker(tool, base, server.url(database), args.rows, USERNAME, PASSWORD)
        checks = problems.check_all(functions)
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
                sampler = Sampler(pid, server)
                sampler.start()
                try:
                    figures = run_locust(
                        key, function, base, run_dir / f"{function}-{i + 1}.json", args, extra
                    )
                except RuntimeError as exc:
                    sampler.stop()
                    outcomes[function] = {"status": "failed", "reason": str(exc).splitlines()[0]}
                    break
                figures["resources"] = sampler.stop()
                (run_dir / f"{function}-{i + 1}.json").write_text(json.dumps(figures, indent=2))
                fig = figures["figures"]
                _log(
                    f"   {key} {function} run {i + 1}: {fig['rps']:.1f} req/s, "
                    f"median {fig['p50']:.0f} ms, p95 {fig['p95']:.0f} ms, "
                    f"errors {fig['error_rate']:.1%}"
                )
                outcomes[function] = {"status": "ok", **figures}  # the last run counts
            if outcomes[function]["status"] == "ok":
                peaks.append(outcomes[function]["resources"])
    return {
        "title": tool.title,
        "version": pinned_version((BENCH_DIR / "envs" / f"{key}.txt").read_text(), tool.package),
        "functions": outcomes,
        "resources": merge_peaks(peaks),
    }


def _probe_context(rows: int) -> Context:
    """A context to ask a tool whether it supports a function at all."""
    return Context(rows=rows, rng=random.Random(0), delete_id=1)  # noqa: S311 - not security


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
    parser.add_argument("--wait", default="0.2,0.6", help="think time between tasks, min,max s")
    parser.add_argument("--delete-pool", type=int, default=50_000, help="rows to delete")
    parser.add_argument("--python", default="3.12", help="Python of the contender venvs")
    parser.add_argument("--database-url", help="a PostgreSQL server to use instead of Docker")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "admin-comparison")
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
    except ValueError as exc:
        parser.error(str(exc))
    gate = (
        Gate(args.max_load, args.min_idle, args.hold, args.quiet_wait) if args.idle_gate else None
    )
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
    server: Server = ExternalPostgres(args.database_url) if args.database_url else DockerPostgres()
    try:
        facts["database"] = server.version()
        started = time.perf_counter()
        counts = seed(server.recreate(TEMPLATE_DB), args.rows)
        facts["seed"] = {"rows": counts, "seconds": round(time.perf_counter() - started, 1)}
        _log(f"== seeded {sum(counts.values()):,} rows in {facts['seed']['seconds']} s")
        for key in tools:
            _log(f"== {key}")
            interpreter = ensure_venv(key, args.python, args.out / "venvs")
            results[key] = measure_tool(TOOLS[key], functions, interpreter, server, args, gate)
    finally:
        server.stop()
        (args.out / "results.json").write_text(
            json.dumps({"facts": facts, "results": results}, indent=2)
        )
    summary = render_summary(results, facts)
    (args.out / "summary.md").write_text(summary)
    _log("\n" + summary)


if __name__ == "__main__":
    main()
