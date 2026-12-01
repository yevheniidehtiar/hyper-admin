"""Flask-Admin over the shared models, configured from its documentation.

Started by ``run.py`` from the benchmark directory in its own virtualenv
(``envs/flask_admin.txt``), like every other contender::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python -m uvicorn apps.flask_admin_app:app

Flask-Admin is a WSGI application. ``app`` is that application behind ``a2wsgi``'s
``WSGIMiddleware``, so the same single uvicorn worker serves it and each request runs on a
thread of a pool of :data:`THREADS`, one per database connection SQLAlchemy's default pool can
open (5 + 10 overflow). ``apps/CONFIG.md`` says why this is the comparable choice.

Flask-Admin has no login of its own; its documentation protects the views with Flask-Login
(``is_accessible``) and a login view on the index view, which is what this app does. The one
user lives in its own table with an Argon2 hash, the same algorithm and cost HyperAdmin's
built-in login uses. Every setting that differs from Flask-Admin's defaults is listed in
``apps/CONFIG.md``.
"""

from __future__ import annotations

import os
from typing import Any, ClassVar

from a2wsgi import WSGIMiddleware
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from flask import Flask, redirect, render_template_string, request, url_for
from flask_admin import Admin, AdminIndexView, expose
from flask_admin.contrib.sqla import ModelView
from flask_admin.form import SecureForm
from flask_login import LoginManager, UserMixin, current_user, login_user
from flask_sqlalchemy import SQLAlchemy
from models import Movement, Product, Supplier, Warehouse
from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from wtforms import PasswordField, StringField

USERNAME = os.environ.get("BENCH_USERNAME", "bench")
PASSWORD = os.environ.get("BENCH_PASSWORD", "bench-password")
#: Request threads: as many as SQLAlchemy's default pool has connections (5 + 10 overflow).
THREADS = 15

flask_app = Flask(__name__)
flask_app.config.update(
    SECRET_KEY=os.environ.get("BENCH_SECRET", "admin-comparison-benchmark-secret"),
    # The same server as every contender, through the synchronous driver (psycopg 3).
    SQLALCHEMY_DATABASE_URI=os.environ["BENCH_DATABASE_URL"].replace("+asyncpg", "+psycopg"),
)
db = SQLAlchemy(flask_app)
hasher = PasswordHasher()
login_manager = LoginManager(flask_app)


class _AuthBase(DeclarativeBase):
    pass


class BenchUser(_AuthBase, UserMixin):
    __tablename__ = "flask_admin_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))


@login_manager.user_loader
def _load_user(user_id: str) -> BenchUser | None:
    return db.session.get(BenchUser, int(user_id))


class LoginForm(SecureForm):
    username = StringField()
    password = PasswordField()


_LOGIN_PAGE = """<!doctype html>
<title>Sign in</title>
<form method="post">
  {{ form.csrf_token }}
  <label>Username {{ form.username }}</label>
  <label>Password {{ form.password }}</label>
  {% if error %}<p>{{ error }}</p>{% endif %}
  <button type="submit">Sign in</button>
</form>
"""


class BenchIndexView(AdminIndexView):
    """The admin home, with the login view of Flask-Admin's authentication example.

    The index view stays reachable (its login view must be); the home page itself sends an
    anonymous visitor to the login form.
    """

    @expose("/")
    def index(self) -> Any:
        if not current_user.is_authenticated:
            return redirect(url_for(".login_view"))
        return super().index()

    @expose("/login/", methods=("GET", "POST"))
    def login_view(self) -> Any:
        form = LoginForm(request.form)
        error = None
        if request.method == "POST" and form.validate():
            user = db.session.execute(
                select(BenchUser).where(BenchUser.username == form.username.data)
            ).scalar_one_or_none()
            try:
                if user is None:
                    raise VerificationError
                hasher.verify(user.password_hash, form.password.data or "")
            except VerificationError:
                error = "Invalid username or password"
            else:
                login_user(user)
                return redirect(url_for(".index"))
        return render_template_string(_LOGIN_PAGE, form=form, error=error)


class SignedInView(ModelView):
    """A model view only a signed-in user reaches, with CSRF-protected forms."""

    form_base_class = SecureForm

    def is_accessible(self) -> bool:
        return bool(current_user.is_authenticated)

    def inaccessible_callback(self, name: str, **kwargs: Any) -> Any:  # noqa: ARG002
        return redirect(url_for("admin.login_view"))


class ProductView(SignedInView):
    column_list = ("id", "sku", "name", "price", "created_on", "supplier")
    column_default_sort = "id"
    column_sortable_list = ("id", "sku", "price", "created_on")
    column_searchable_list = ("name",)
    column_filters = ("supplier_id", "created_on")
    named_filter_urls = True
    page_size = 25
    simple_list_pager = True
    can_view_details = True
    form_columns = ("sku", "name", "price", "stock", "created_on", "supplier", "warehouse")
    form_ajax_refs: ClassVar[dict[str, dict[str, Any]]] = {
        "supplier": {"fields": ("name",), "page_size": 10}
    }


class SupplierView(SignedInView):
    column_list = ("id", "name", "country")


class WarehouseView(SignedInView):
    column_list = ("id", "name", "city")


class MovementView(SignedInView):
    column_list = ("id", "reference", "quantity", "product")
    form_ajax_refs: ClassVar[dict[str, dict[str, Any]]] = {"product": {"fields": ("sku",)}}


admin = Admin(flask_app, name="Admin comparison", index_view=BenchIndexView(url="/admin"))
for model, view in (
    (Product, ProductView),
    (Supplier, SupplierView),
    (Warehouse, WarehouseView),
    (Movement, MovementView),
):
    admin.add_view(view(model, db))


def _create_user() -> None:
    with flask_app.app_context():
        _AuthBase.metadata.create_all(db.engine)
        found = db.session.execute(select(BenchUser).where(BenchUser.username == USERNAME))
        if found.first() is None:
            db.session.add(BenchUser(username=USERNAME, password_hash=hasher.hash(PASSWORD)))
            db.session.commit()


_create_user()
app = WSGIMiddleware(flask_app, workers=THREADS)  # type: ignore[arg-type]
