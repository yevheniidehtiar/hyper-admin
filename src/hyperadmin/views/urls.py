"""Namespace-aware URL resolution for the isolated sub-app mount (BYOA SDD C.1).

When ``Admin.mount()`` attaches HyperAdmin as a named sub-app
(``app.mount(path, sub_app, name=settings.route_namespace)``), every admin
route name is registered under that namespace, so Starlette resolves it only
as ``f"{namespace}:{name}"`` — the plain name raises ``NoMatchFound`` from
inside the sub-app. In today's legacy "router" mode (``include_router``,
no sub-app), route names stay un-namespaced, and so does every *host* route
in either mode.

``admin_url_for`` and the Jinja ``url_for`` override it installs try the
namespaced name first and fall back to the plain name, so the ~25 existing
``url_for(...)`` calls in HyperAdmin's own templates need no editing, and a
host-overridden template that links to a host route keeps working.

The namespace is read from ``request.scope["hyperadmin"]``, never from
``app.state`` — in isolated mode ``state`` is shared with the host
(``sub_app.state = app.state``), so admin-private routing data must not live
there.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from jinja2 import pass_context

# FastAPI itself imports ``get_route_path`` from here (see core/lifecycle.py).
from starlette._utils import get_route_path
from starlette.applications import Starlette
from starlette.routing import NoMatchFound, Router

from hyperadmin.views.route_index import url_path_for

if TYPE_CHECKING:
    from jinja2 import Environment
    from jinja2.runtime import Context
    from starlette.datastructures import URL
    from starlette.requests import Request
    from starlette.types import ASGIApp, Receive, Scope, Send

#: Key under ``request.scope`` that carries the admin's own routing data
#: (currently ``{"namespace": str | None}``), set by the mount machinery.
#: Never ``app.state``, which an isolated mount shares with the host.
SCOPE_KEY = "hyperadmin"


def _namespace(request: Request) -> str | None:
    """Return the admin route namespace for this request, if any."""
    info = request.scope.get(SCOPE_KEY)
    if isinstance(info, dict):
        namespace = info.get("namespace")
        if isinstance(namespace, str) and namespace:
            return namespace
    return None


def admin_url_for(request: Request, name: str, /, **path_params: Any) -> URL:
    """Resolve ``name`` to a URL, preferring the admin's own namespaced route.

    Tries ``f"{namespace}:{name}"`` when ``request.scope["hyperadmin"]``
    carries a namespace, then falls back to the plain ``name`` — which
    resolves an un-namespaced admin route (legacy "router" mount mode) and
    any host route exactly as ``request.url_for`` would.

    ``request`` and ``name`` are positional-only (matching Starlette's own
    ``url_for``, and the SDD's pinned signature) so a route with a path
    param literally named ``name`` or ``request`` resolves through
    ``**path_params`` instead of colliding with this function's own
    parameters.

    Routes are found through :func:`hyperadmin.views.route_index.url_path_for`
    instead of Starlette's walk over every route; the result is the same.
    """
    namespace = _namespace(request)
    if namespace:
        try:
            return _url_for(request, f"{namespace}:{name}", path_params)
        except NoMatchFound:
            pass
    return _url_for(request, name, path_params)


def _url_for(request: Request, name: str, path_params: dict[str, Any]) -> URL:
    """``request.url_for`` with the route found through the route index.

    Uses the same router as Starlette's ``Request.url_for`` (``scope["router"]``,
    else ``scope["app"]``) and builds the absolute URL the same way.
    """
    provider = request.scope.get("router") or request.scope.get("app")
    router: Router | None = None
    if isinstance(provider, Router):
        router = provider
    elif isinstance(provider, Starlette) and (
        type(provider).url_path_for is Starlette.url_path_for
    ):
        router = provider.router
    if router is None:
        return request.url_for(name, **path_params)
    url_path = url_path_for(router, name, **path_params)
    return url_path.make_absolute_url(base_url=request.base_url)


def install_namespaced_url_for(env: Environment) -> None:
    """Replace the Jinja ``url_for`` global with a namespace-aware wrapper.

    Starlette's ``Jinja2Templates`` installs a plain ``url_for`` global with
    ``setdefault``; this overrides it so every ``{{ url_for(...) }}`` call in
    an admin template resolves through :func:`admin_url_for`.
    """

    @pass_context
    def url_for(ctx: Context, name: str, /, **path_params: Any) -> URL:
        request: Request = ctx["request"]
        return admin_url_for(request, name, **path_params)

    env.globals["url_for"] = url_for


def admin_base_path(request: Request) -> str:
    """Return the per-request external admin path, honouring the host's root_path.

    A host may itself run under a ``root_path`` (for example behind an
    ingress serving it at ``/api``), so the browser-visible admin path is not
    always the mount prefix string passed to ``admin.mount(prefix)``:

    - **Isolated mode** (the default, C.1): ``app.mount(prefix, sub_app)``
      already extends ``scope["root_path"]`` to the full external prefix, so
      it is returned as-is.
    - **Router mode** (legacy, ``include_router``): there is no sub-app to
      extend ``root_path``, so the admin prefix — kept on
      ``scope["hyperadmin"]["prefix"]`` by the mount machinery — is appended
      to the host's own ``root_path``.

    Returns ``scope["root_path"]`` unchanged when ``scope["hyperadmin"]``
    carries no namespace and no prefix, which is always true before
    ``admin.mount()`` has wired either (today's state).
    """
    scope = request.scope
    root_path = scope.get("root_path", "") or ""
    info = scope.get(SCOPE_KEY)
    if isinstance(info, dict) and info.get("namespace"):
        return root_path
    prefix = info.get("prefix", "") if isinstance(info, dict) else ""
    return f"{root_path}{prefix}"


def request_admin_path(request: Request, default: str) -> str:
    """Return :func:`admin_base_path` for a mounted admin request, else ``default``.

    Only requests tagged by :class:`AdminScopeMiddleware` (every request that
    reaches a mounted admin) carry the routing data ``admin_base_path`` needs.
    An untagged request — a view called directly, outside ``admin.mount()`` —
    keeps the static mount prefix it was given.
    """
    if SCOPE_KEY not in request.scope:
        return default
    return admin_base_path(request)


def admin_prefix_context(request: Request) -> dict[str, Any]:
    """Jinja2Templates context processor exposing the per-request ``admin_prefix``.

    Overrides the static ``admin_prefix`` template global with
    :func:`admin_base_path` for mounted admin requests, so every
    ``{{ admin_prefix }}/...`` link follows the host's ``root_path`` (SDD C.1).
    Untagged requests add nothing, leaving the static global in charge.
    """
    if SCOPE_KEY not in request.scope:
        return {}
    return {"admin_prefix": admin_base_path(request)}


class AdminScopeMiddleware:
    """Pure-ASGI middleware that records the admin's routing data on the scope.

    Writes ``scope["hyperadmin"] = {"namespace": ..., "prefix": ...}``, which
    :func:`admin_url_for`, the Jinja ``url_for`` override and
    :func:`admin_base_path` read:

    - **Isolated mode**: installed on the private sub-app with the route
      namespace and no prefix, so every request reaching it is tagged (it
      only ever sees admin requests).
    - **Router mode**: installed on the host app with ``namespace=None`` and
      the admin ``prefix``; it tags only requests whose route path is the
      prefix itself or lies below it on a segment boundary, so a host's
      ``/administrator`` stays untagged.
    """

    def __init__(self, app: ASGIApp, *, namespace: str | None, prefix: str = "") -> None:
        self.app = app
        self._namespace = namespace
        self._prefix = prefix

    def _applies(self, scope: Scope) -> bool:
        if scope["type"] not in ("http", "websocket"):
            return False
        if not self._prefix:
            return True
        path = get_route_path(scope)
        return path == self._prefix or path.startswith(self._prefix + "/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self._applies(scope):
            scope[SCOPE_KEY] = {"namespace": self._namespace, "prefix": self._prefix}
        await self.app(scope, receive, send)
