"""Put ``benchmarks/admin-comparison`` on ``sys.path``.

The benchmark is a directory of scripts, not a package: its modules import each other by bare
name (``from models import ...``), as they do when ``run.py`` starts them. The tests here cover
the pure parts only (seed rows, the request map, the report); Docker, PostgreSQL, the contender
apps and Locust stay out of the unit suite.
"""

from __future__ import annotations

import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parents[3] / "benchmarks" / "admin-comparison"

if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))
