import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from examples.erp.db import engine
from examples.erp.reports.pivots import register_reports
from examples.erp.reports.plugin import ErpPagesPlugin
from examples.erp.showcase.models import showcase_storage
from hyperadmin import Admin, NavGroup
from hyperadmin.auth.permissions import ModelPermissionChecker, PermissionSyncService
from hyperadmin.auth.session import SessionAuthBackend
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.realtime import RealtimeSettings

# Hosted public demo: seeds a limited ``demo`` account and shows its credentials on the
# login page (the superuser password then comes from HYPERADMIN_ADMIN_PASSWORD).
DEMO_MODE = os.environ.get("HYPERADMIN_DEMO") == "1"

# Arbitrary app-wide key for pg_advisory_lock (any bigint unique to this app works).
_STARTUP_LOCK_KEY = 0x48594552


@asynccontextmanager
async def _startup_lock():
    """Serialise schema creation and seeding across uvicorn workers.

    With ``--workers N`` every worker runs the lifespan at once; on PostgreSQL the
    concurrent ``CREATE TYPE``/``CREATE TABLE`` statements and seed inserts collide.
    SQLite runs single-process here, so no lock is taken.
    """
    if engine.dialect.name != "postgresql":
        yield
        return
    async with engine.connect() as conn:
        await conn.execute(text("SELECT pg_advisory_lock(:key)"), {"key": _STARTUP_LOCK_KEY})
        try:
            yield
        finally:
            await conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _STARTUP_LOCK_KEY})


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with _startup_lock():
        # 1. Create tables
        await admin._create_db_and_tables()

        # 2. Sync permissions (required for auth)
        await admin._sync_permissions()

        # 3. Seed data
        from examples.erp.seed import seed_db, seed_demo_user, seed_groups  # noqa: PLC0415

        await seed_db()
        # Groups for the permissions matrix, in every mode (they have no members).
        await seed_groups()
        if DEMO_MODE:
            await seed_demo_user()
    yield


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory="src/hyperadmin/static"), name="static")

# Auth setup
auth_backend = SessionAuthBackend(engine=engine)
permission_registry = PermissionSyncService(engine=engine)
permission_checker = ModelPermissionChecker(engine=engine)

# Path to custom templates for this ERP app
base_dir = os.path.dirname(__file__)
template_dir = os.path.join(base_dir, "templates")

# All scalar config lives in HyperAdminSettings.
# Set HYPERADMIN_SECRET_KEY in your environment or .env file.
settings = HyperAdminSettings(
    secret_key=os.environ.get("HYPERADMIN_SECRET_KEY", "super-secret-erp-key"),
    create_tables=False,
    discover_apps=[
        "examples.erp.contacts",
        "examples.erp.sales",
        "examples.erp.purchases",
        "examples.erp.accounting",
        "examples.erp.showcase",
        "hyperadmin.auth",
    ],
    template_dirs=[template_dir],
    debug=bool(os.environ.get("HYPERADMIN_DEBUG", "")),
)


def _realtime_settings() -> RealtimeSettings | None:
    """Realtime config of the demo: on by default, ``DEMO_REALTIME=0`` turns it off.

    Without ``REDIS_URL`` pub/sub and presence stay in memory (one process). With it, both
    go through Redis so several uvicorn workers fan events out to each other.
    """
    if os.environ.get("DEMO_REALTIME") == "0":
        return None
    redis_url = os.environ.get("REDIS_URL")
    return RealtimeSettings(pubsub_redis_url=redis_url, presence_redis_url=redis_url)


# Pivot reports for the reports plugin's "All reports" page; registered before Admin()
# is built, because the plugin declares each report's permission and sidebar link on load.
register_reports()

admin = Admin(
    app,
    engine=engine,
    settings=settings,
    auth_backend=auth_backend,
    permission_checker=permission_checker,
    permission_registry=permission_registry,
    storage=showcase_storage,
    realtime=_realtime_settings(),
    # Sidebar groups: their order, icon and initial state. Models join a group with
    # ``nav_group`` on their admin class; plugin pages join the group named by their
    # section. Groups not declared here still appear, after these.
    nav_groups=[
        NavGroup("Sales", icon="shopping-cart", order=0),
        NavGroup("Purchases", icon="truck", order=1),
        NavGroup("Accounting", icon="wallet", order=2),
        NavGroup("Contacts", icon="users", order=3),
        NavGroup("Reports", icon="bar-chart-3", order=4),
        NavGroup("Field showcase", icon="sparkles", order=5, collapsed=True),
        NavGroup("Tasks", icon="list-checks", order=6, collapsed=True),
        NavGroup("Access", icon="shield-check", order=7, collapsed=True),
    ],
)
# The P&L report: a page mounted inside the admin and linked from the "Reports" group.
admin.plugins.register(ErpPagesPlugin(), admin=admin)

# Credentials prefilled on the login page (examples/erp/templates/login.html).
admin.templates.env.globals["login_hint"] = ("demo", "demo") if DEMO_MODE else ("admin", "admin")
if DEMO_MODE:
    admin.templates.env.globals["login_hint_accounts"] = (
        ("demo2", "demo2", "watch live updates in a second window"),
        ("demo_ro", "demo_ro", "read-only"),
    )

# Store admin on app state so custom views can access it (e.g. for templates)
app.state.admin = admin

admin.mount(path="/admin")


@app.get("/")
def read_root():
    return {"message": "Go to /admin to see the ERP admin interface."}
