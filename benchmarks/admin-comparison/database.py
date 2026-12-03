"""The PostgreSQL server of the benchmark and the idle-host gate in front of every measurement.

:class:`DockerPostgres` starts ``postgres:17`` on a free local port and removes the container
again; :class:`ExternalPostgres` uses a server you already run (``--database-url``), for a host
without Docker. Either way the seed goes into one template database and every contender gets a
fresh copy of it (``CREATE DATABASE ... TEMPLATE``), so writes by one tool never reach the next.

The gate is the one of ``scripts/loadtest_scale.py``: wait until the 1-minute load average is
below ``max_load`` and CPU idle above ``min_idle``, held for ``hold`` seconds; give up after
``quiet_wait`` seconds and print the busiest processes.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

PG_IMAGE = "postgres:17"
PG_USER = "bench"
PG_PASSWORD = "bench"  # noqa: S105 - a throwaway local container
TEMPLATE_DB = "bench_seed"
_SIZE = re.compile(r"([\d.]+)\s*([KMGT]?i?B)", re.IGNORECASE)
_UNITS = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000**2,
    "mib": 1024**2,
    "gb": 1000**3,
    "gib": 1024**3,
    "tb": 1000**4,
    "tib": 1024**4,
}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _log(message: str) -> None:
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def parse_size(raw: str) -> int:
    """Bytes in a Docker size such as ``"150.2MiB"`` or ``"1.5GB"``."""
    match = _SIZE.search(raw)
    if match is None:
        msg = f"not a size: {raw!r}"
        raise ValueError(msg)
    return round(float(match.group(1)) * _UNITS[match.group(2).lower()])


def parse_docker_stats(line: str) -> tuple[float, int]:
    """``(cpu percent, memory bytes)`` from a ``{{.CPUPerc}};{{.MemUsage}}`` stats line."""
    cpu, memory = line.strip().split(";", 1)
    return float(cpu.rstrip("%")), parse_size(memory.split("/", 1)[0])


def with_database(url: str, database: str, driver: str | None = None) -> str:
    """``url`` pointing at ``database``, with ``driver`` (``psycopg``, ``asyncpg``) if given."""
    parts = urlsplit(url)
    scheme = parts.scheme if driver is None else f"postgresql+{driver}"
    return urlunsplit((scheme, parts.netloc, f"/{database}", parts.query, parts.fragment))


class Server:
    """A PostgreSQL server the benchmark may create and drop databases on."""

    #: ``postgresql+psycopg://user:password@host:port/postgres``
    admin_url: str

    def url(self, database: str, driver: str = "psycopg") -> str:
        return with_database(self.admin_url, database, driver)

    def execute(self, *statements: str) -> None:
        """Run ``statements`` on the ``postgres`` database outside a transaction."""
        from sqlalchemy import create_engine, text  # noqa: PLC0415 - runner-only dependency

        engine = create_engine(self.admin_url, isolation_level="AUTOCOMMIT")
        try:
            with engine.connect() as conn:
                for statement in statements:
                    conn.execute(text(statement))
        finally:
            engine.dispose()

    def recreate(self, database: str, template: str | None = None) -> str:
        """Drop ``database`` if present, create it (from ``template``) and return its URL."""
        source = f" TEMPLATE {template}" if template else ""
        self.execute(
            f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)',
            f'CREATE DATABASE "{database}"{source}',
        )
        return self.url(database)

    def stamp(self, database: str) -> str | None:
        """The comment on ``database`` (what it was seeded with), or ``None`` without one."""
        from sqlalchemy import create_engine, text  # noqa: PLC0415 - runner-only dependency

        engine = create_engine(self.admin_url, isolation_level="AUTOCOMMIT")
        try:
            with engine.connect() as conn:
                found: str | None = conn.execute(
                    text(
                        "SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                        "WHERE datname = :name"
                    ),
                    {"name": database},
                ).scalar()
                return found
        finally:
            engine.dispose()

    def set_stamp(self, database: str, stamp: str) -> None:
        """Write ``stamp`` as the comment on ``database``."""
        quoted = stamp.replace("'", "''")
        self.execute(f"COMMENT ON DATABASE \"{database}\" IS '{quoted}'")

    def drop(self, database: str) -> None:
        """Drop ``database`` if present (a contender's copy, once it is measured)."""
        self.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')

    def version(self) -> str:
        return "PostgreSQL (external server)"

    def stats(self) -> tuple[float, int] | None:
        """``(cpu percent, memory bytes)`` of the server now, or ``None`` if not measurable."""
        return None

    def stop(self) -> None:
        """Release the server (nothing to do for one the benchmark did not start)."""


class ExternalPostgres(Server):
    """A server you run yourself; ``url`` must allow ``CREATE DATABASE``."""

    def __init__(self, url: str) -> None:
        self.admin_url = with_database(url, "postgres", "psycopg")


class DockerPostgres(Server):
    """A throwaway ``postgres:17`` container on a free local port.

    With ``volume`` the data lives in that named Docker volume, which stays when the container
    is removed, so a later run finds the seeded template again.
    """

    def __init__(self, volume: str | None = None) -> None:
        self.volume = volume
        docker = shutil.which("docker")
        if docker is None:
            msg = "docker is not on PATH: pass --database-url to use a server you run"
            raise SystemExit(msg)
        self.docker = docker
        self.name = f"hyperadmin-bench-{os.getpid()}"
        self.port = free_port()
        self.admin_url = (
            f"postgresql+psycopg://{PG_USER}:{PG_PASSWORD}@127.0.0.1:{self.port}/postgres"
        )
        try:
            self._start()
        except BaseException:
            # Ctrl-C, SIGTERM or a timeout while the image is pulled or the server starts:
            # ``--rm`` removes a container only once it stops, so remove it before giving up
            # (``docker rm -f`` of a container never created does nothing).
            self.stop()
            raise

    def _start(self) -> None:
        docker = self.docker
        subprocess.run(  # noqa: S603 - fixed argv
            [
                *(docker, "run", "-d", "--rm", "--name", self.name),
                *("-e", f"POSTGRES_USER={PG_USER}", "-e", f"POSTGRES_PASSWORD={PG_PASSWORD}"),
                *("-e", "POSTGRES_DB=postgres", "-p", f"127.0.0.1:{self.port}:5432"),
                # Parallel queries share memory in /dev/shm; Docker's 64 MB is too small for
                # the larger tables ("could not resize shared memory segment").
                "--shm-size=1g",
                *(("-v", f"{self.volume}:/var/lib/postgresql/data") if self.volume else ()),
                PG_IMAGE,
                *("-c", "shared_buffers=256MB", "-c", "work_mem=16MB"),
                *("-c", "effective_cache_size=1GB", "-c", "max_connections=200"),
            ],
            check=True,
            capture_output=True,
        )
        for _ in range(120):
            ready = subprocess.run(  # noqa: S603 - fixed argv
                [docker, "exec", self.name, "pg_isready", "-U", PG_USER, "-d", "postgres"],
                capture_output=True,
                check=False,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            msg = "PostgreSQL did not become ready"
            raise SystemExit(msg)
        time.sleep(2)  # the image restarts the server once after its init scripts

    def version(self) -> str:
        return subprocess.run(  # noqa: S603 - fixed argv
            [self.docker, "exec", self.name, "postgres", "--version"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()

    def stats(self) -> tuple[float, int] | None:
        out = subprocess.run(  # noqa: S603 - fixed argv
            [
                *(self.docker, "stats", "--no-stream"),
                *("--format", "{{.CPUPerc}};{{.MemUsage}}", self.name),
            ],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        try:
            return parse_docker_stats(out)
        except ValueError:
            return None

    def stop(self) -> None:
        subprocess.run(  # noqa: S603 - fixed argv
            # -v: the image keeps its data in an anonymous volume, which would stay behind.
            [self.docker, "rm", "-f", "-v", self.name],
            capture_output=True,
            check=False,
        )


# -- idle gate -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Gate:
    """When the host counts as quiet enough to measure."""

    max_load: float = 2.0
    min_idle: float = 85.0
    hold: float = 60.0
    quiet_wait: float = 25 * 60.0

    def quiet(self, load: float, idle: float | None) -> bool:
        return load < self.max_load and (idle is None or idle > self.min_idle)


def cpu_idle() -> float | None:
    """CPU idle percent over the next two seconds (macOS ``top``, Linux ``/proc/stat``)."""
    if sys.platform == "darwin":
        out = subprocess.run(
            ["/usr/bin/top", "-l", "2", "-n", "0", "-s", "2"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        found = re.findall(r"([\d.]+)% idle", out)
        return float(found[-1]) if found else None
    stat = Path("/proc/stat")
    if not stat.exists():
        return None
    before = [int(x) for x in stat.read_text().split()[1:8]]
    time.sleep(2)
    after = [int(x) for x in stat.read_text().split()[1:8]]
    delta = [b - a for a, b in zip(before, after, strict=True)]
    return 100 * (delta[3] + delta[4]) / max(sum(delta), 1)


def host_sample() -> dict[str, float | None]:
    return {"load": os.getloadavg()[0], "idle": cpu_idle()}


def wait_for_quiet(gate: Gate) -> None:
    """Block until the host has been quiet for ``gate.hold`` seconds, or stop the run."""
    deadline = time.monotonic() + gate.quiet_wait
    since: float | None = None
    while True:
        sample = host_sample()
        now = time.monotonic()
        load = sample["load"] or 0.0
        _log(f"   host load {load:.2f}, idle {sample['idle']}%")
        since = (since or now) if gate.quiet(load, sample["idle"]) else None
        if since is not None and now - since >= gate.hold:
            return
        if now > deadline:
            top = subprocess.run(
                ["/bin/ps", "-Ao", "pcpu,comm", "-r"], capture_output=True, text=True, check=False
            ).stdout.splitlines()[:12]
            raise SystemExit("host never got quiet; busiest processes:\n" + "\n".join(top))
        time.sleep(15)
