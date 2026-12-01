"""One Locust scenario for every contender: one function, measured after the ramp-up.

``run.py`` starts it once per (contender, function, repeat); the environment says which::

    BENCH_TOOL=hyperadmin BENCH_FUNCTION=search BENCH_ROWS=1000000 BENCH_USERS=20 \\
    BENCH_SECONDS=60 BENCH_OUT=search.json \\
        locust -f locustfile.py --headless -u 20 -r 2 -t 200s --host http://127.0.0.1:8000

The requests come from ``tools.py``. Every user signs in once in ``on_start`` (for the
"sign in" function, signing in is the task instead). Once all users are in, the run waits
``BENCH_WARMUP`` seconds, resets the statistics, measures for ``BENCH_SECONDS`` and writes the
figures of the function's requests to ``BENCH_OUT`` (JSON) before it stops. Requests named
with a leading ``_`` (the sign-in of the other functions) never reach the figures.

Besides the requests, the run counts completed actions: one action is every request of the
function, answered as expected. ``aps`` (actions per second) compares contenders whose
function takes a different number of requests (``requests_per_action``).
"""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
from typing import Any

import gevent
from locust import HttpUser, between, events, task
from locust.exception import StopUser
from locust.stats import StatsEntry
from tools import Call, Context, Unsupported, tool

TOOL = tool(os.environ.get("BENCH_TOOL", "hyperadmin"))
FUNCTION = os.environ.get("BENCH_FUNCTION", "list_first")
ROWS = int(os.environ.get("BENCH_ROWS", "1000000"))
USERS = int(os.environ.get("BENCH_USERS", "20"))
WARMUP = float(os.environ.get("BENCH_WARMUP", "5"))
SECONDS = float(os.environ.get("BENCH_SECONDS", "60"))
OUT = Path(os.environ.get("BENCH_OUT", "bench.json"))
USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")
WAIT_MIN, WAIT_MAX = (float(x) for x in os.environ.get("BENCH_WAIT", "0.2,0.6").split(","))
_DELETE_FIRST = int(os.environ.get("BENCH_DELETE_FIRST", "0"))
_DELETE_LAST = int(os.environ.get("BENCH_DELETE_LAST", "-1"))
PERCENTILES = (0.5, 0.95, 0.99)

_ready = 0  # users that finished on_start
_delete_ids = iter(range(_DELETE_FIRST, _DELETE_LAST + 1))
_pool_exhausted = 0
_actions = 0  # actions completed since the statistics were last reset


class AdminUser(HttpUser):
    wait_time = between(WAIT_MIN, WAIT_MAX)

    def on_start(self) -> None:
        global _ready  # noqa: PLW0603 - per-process counter shared by all users
        self.rng = random.Random()  # noqa: S311 - load shape, not security
        self.token = ""  # the CSRF token, set at sign-in
        if FUNCTION != "sign_in" and not self._sign_in("_sign in"):
            raise StopUser
        _ready += 1

    def _send(self, call: Call, name: str) -> bool:
        if TOOL.csrf_cookie is not None and TOOL.csrf_header is not None:
            self.client.headers[TOOL.csrf_header] = TOOL.csrf_token("", self.client.cookies)
        call = TOOL.with_csrf(call, self.token)
        with self.client.request(
            call.method,
            call.path,
            params=call.params or None,
            data=call.data,
            json=call.json,
            name=name,
            allow_redirects=False,
            catch_response=True,
        ) as resp:
            if resp.status_code not in call.ok:
                resp.failure(f"{call.method} answered {resp.status_code}")
                return False
            if call.reject is not None and call.reject in resp.text:
                resp.failure(f"{call.method} answered {call.reject!r}")
                return False
            resp.success()
            return True

    def _sign_in(self, name: str) -> bool:
        self.client.cookies.clear()
        page = self.client.get(TOOL.login_path, name=name)
        self.token = TOOL.csrf_token(page.text, self.client.cookies)
        if TOOL.csrf_header is not None:
            self.client.headers[TOOL.csrf_header] = self.token
        return self._send(TOOL.login(USERNAME, PASSWORD, self.token), name)

    @task
    def run_function(self) -> None:
        global _pool_exhausted, _actions  # noqa: PLW0603 - per-process counters
        if FUNCTION == "sign_in":
            if self._sign_in(FUNCTION):
                _actions += 1
            return
        ctx = Context(rows=ROWS, rng=self.rng)
        if FUNCTION == "delete":
            delete_id = next(_delete_ids, None)
            if delete_id is None:
                _pool_exhausted += 1
                gevent.sleep(1)
                return
            ctx.delete_id = delete_id
        calls = TOOL.plan(FUNCTION, ctx)
        if isinstance(calls, Unsupported):
            raise StopUser
        for call in calls:
            if not self._send(call, FUNCTION):
                return
        _actions += 1


def _row(entry: Any, seconds: float, actions: int) -> dict[str, Any]:
    return {
        "actions": actions,
        "aps": actions / seconds,
        "requests": entry.num_requests,
        "failures": entry.num_failures,
        "rps": entry.num_requests / seconds,
        "error_rate": entry.num_failures / entry.num_requests if entry.num_requests else 0.0,
        **{f"p{round(p * 100)}": entry.get_response_time_percentile(p) for p in PERCENTILES},
    }


def _measure(environment: Any) -> None:
    global _actions  # noqa: PLW0603 - per-process counter
    while _ready < USERS:
        gevent.sleep(0.1)
    gevent.sleep(WARMUP)
    environment.runner.stats.reset_all()
    _actions = 0
    started = time.monotonic()
    gevent.sleep(SECONDS)
    seconds = time.monotonic() - started
    actions = _actions
    stats = environment.runner.stats
    entries = [
        entry
        for (name, _), entry in stats.entries.items()
        if name == FUNCTION and entry.num_requests
    ]
    function = StatsEntry(stats, FUNCTION, "")
    for entry in entries:
        function.extend(entry)
    errors = [
        {"method": e.method, "name": e.name, "error": str(e.error), "occurrences": e.occurrences}
        for e in stats.errors.values()
    ]
    OUT.write_text(
        json.dumps(
            {
                "tool": TOOL.key,
                "function": FUNCTION,
                "users": USERS,
                "seconds": seconds,
                "figures": _row(function, seconds, actions),
                "errors": errors[:20],
                "delete_pool_exhausted": _pool_exhausted,
            },
            indent=2,
        )
    )
    environment.runner.quit()


@events.test_start.add_listener
def _start_measuring(environment: Any, **_kwargs: Any) -> None:
    gevent.spawn(_measure, environment)
