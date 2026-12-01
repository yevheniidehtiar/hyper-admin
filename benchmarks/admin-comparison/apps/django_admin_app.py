"""Django admin over the shared tables, configured from Django's deployment documentation.

Started by ``run.py`` from the benchmark directory in its own virtualenv
(``envs/django_admin.txt``), like every other contender::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python -m uvicorn apps.django_admin_app:app

The models (``apps/django_bench/models.py``) are unmanaged models of the seeded tables, the
way ``inspectdb`` writes them. Django's own tables (users, permissions, content types, the
admin log) are created by ``migrate`` at start-up, and the one superuser signs in through the
admin's own login page.

Django admin's views are synchronous, so the WSGI application is served: ``app`` is Django's
WSGI handler behind ``a2wsgi``'s ``WSGIMiddleware``, run by the same single uvicorn worker as
every contender, each request on a thread of a pool of :data:`THREADS` (one per persistent
connection, as many as SQLAlchemy's default pool opens for the other tools).
``apps/CONFIG.md`` says why this is the comparable choice, and lists every setting.
"""

from __future__ import annotations

import os
from urllib.parse import unquote, urlsplit

import django
from a2wsgi import WSGIMiddleware
from django.conf import settings

USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")
#: Request threads, each holding one persistent database connection.
THREADS = 15

_url = urlsplit(os.environ["BENCH_DATABASE_URL"])
settings.configure(
    DEBUG=False,
    SECRET_KEY=os.environ.get("BENCH_SECRET", "admin-comparison-benchmark-secret"),
    ALLOWED_HOSTS=["127.0.0.1", "localhost"],
    INSTALLED_APPS=[
        "django.contrib.admin",
        "django.contrib.auth",
        "django.contrib.contenttypes",
        "django.contrib.sessions",
        "django.contrib.messages",
        "apps.django_bench",
    ],
    MIDDLEWARE=[
        "django.middleware.security.SecurityMiddleware",
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "django.middleware.clickjacking.XFrameOptionsMiddleware",
    ],
    ROOT_URLCONF="apps.django_bench.urls",
    TEMPLATES=[
        {
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "APP_DIRS": True,
            "OPTIONS": {
                "context_processors": [
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                ]
            },
        }
    ],
    DATABASES={
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _url.path.lstrip("/"),
            "USER": unquote(_url.username or ""),
            "PASSWORD": unquote(_url.password or ""),
            "HOST": _url.hostname or "127.0.0.1",
            "PORT": str(_url.port or 5432),
            # Persistent connections: each request thread keeps its connection open.
            "CONN_MAX_AGE": None,
        }
    },
    # A signed cookie, the session store of every other contender (no session table read).
    SESSION_ENGINE="django.contrib.sessions.backends.signed_cookies",
    PASSWORD_HASHERS=["apps.django_bench.hashers.BenchArgon2PasswordHasher"],
    USE_TZ=True,
    STATIC_URL="/static/",
    DEFAULT_AUTO_FIELD="django.db.models.AutoField",
)
django.setup()


def _prepare() -> None:
    """Django's own tables and the superuser to sign in with."""
    from django.contrib.auth import get_user_model  # noqa: PLC0415 - after django.setup()
    from django.core.management import call_command  # noqa: PLC0415
    from django.db import connections  # noqa: PLC0415

    call_command("migrate", interactive=False, verbosity=0)
    user_model = get_user_model()
    if not user_model.objects.filter(username=USERNAME).exists():
        user_model.objects.create_superuser(USERNAME, f"{USERNAME}@example.com", PASSWORD)
    connections.close_all()  # the start-up thread's connection is not a request thread's


_prepare()

from django.core.wsgi import get_wsgi_application  # noqa: E402 - after settings.configure()

app = WSGIMiddleware(get_wsgi_application(), workers=THREADS)  # type: ignore[arg-type]
