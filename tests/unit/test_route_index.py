"""Unit tests for ``hyperadmin.views.route_index`` (find routes by name via an index).

The index must give exactly the URL Starlette's own ``url_path_for`` walk
gives, for every route a mounted admin registers, while skipping the walk.
"""

from __future__ import annotations

import gc
import uuid
import warnings
import weakref
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import APIRouter, FastAPI
from sqlmodel import Field, SQLModel
from starlette.applications import Starlette
from starlette.datastructures import URLPath
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import BaseRoute, Host, Mount, NoMatchFound, Route, Router
from starlette.staticfiles import StaticFiles

from hyperadmin.core.app import Admin
from hyperadmin.core.registry import site
from hyperadmin.core.settings import HyperAdminSettings
from hyperadmin.views import route_index
from hyperadmin.views.route_index import url_path_for
from hyperadmin.views.urls import admin_url_for

if TYPE_CHECKING:
    from collections.abc import Iterator


class RouteIndexWidget(SQLModel, table=True):
    __tablename__ = "route_index_widget"

    id: int | None = Field(default=None, primary_key=True)
    title: str = ""


@pytest.fixture(autouse=True)
def _clean_registry() -> Iterator[None]:
    saved = dict(site._registry)
    yield
    site._registry = saved


async def _ok(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def _request(app: Any, *, root_path: str = "", namespace: str | None = None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "root_path": root_path,
        "headers": [],
        "query_string": b"",
        "server": ("testserver", 80),
        "scheme": "http",
        "app": app,
        "router": getattr(app, "router", app),
    }
    if namespace is not None:
        scope["hyperadmin"] = {"namespace": namespace, "prefix": ""}
    return Request(scope)


def _sample(convertor: Any) -> Any:
    kind = type(convertor).__name__
    if kind == "IntegerConvertor":
        return 7
    if kind == "UUIDConvertor":
        return uuid.UUID(int=1)
    if kind == "PathConvertor":
        return "css/site.css"
    return "abc"


def _named_routes(routes: list[Any], chain: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """Every (full name, sample params) a route table can resolve, found by walking it."""
    for route in routes:
        if isinstance(route, Mount):
            if route.name is not None:
                yield chain + route.name, {"path": "css/site.css"}
            inner = chain if route.name is None else f"{chain}{route.name}:"
            yield from _named_routes(route.routes, inner)
        elif hasattr(route, "effective_route_contexts"):
            yield from _named_routes(list(route.effective_route_contexts()), chain)
        elif getattr(route, "starlette_route", None) is not None and not hasattr(
            route.original_route, "response_model"
        ):
            yield from _named_routes([route.starlette_route], chain)
        elif getattr(route, "name", None) and getattr(route, "param_convertors", None) is not None:
            params = {key: _sample(conv) for key, conv in route.param_convertors.items()}
            yield chain + route.name, params


def _mounted_admin(mode: Any) -> FastAPI:
    app = FastAPI()

    @app.get("/host-page", name="host-page")
    async def host_page() -> dict[str, bool]:
        return {"ok": True}

    site.register(RouteIndexWidget)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        admin = Admin(app=app, settings=HyperAdminSettings(create_tables=False, mount_mode=mode))
        admin.mount("/admin")
    return app


@pytest.mark.parametrize("mode", ["isolated", "router"])
def test_every_admin_route_resolves_to_the_same_url_as_request_url_for(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Scenario: the index gives the same URL as Starlette for every admin route
      Given an admin with one model mounted at /admin in <mode> mode
      And   the host runs under root_path "/api"
      When  every registered route name is resolved through the index
      Then  each URL equals what request.url_for returns
      And   Starlette's router walk is never needed
    """
    app = _mounted_admin(mode)
    request = _request(app, root_path="/api")
    cases = list(_named_routes(app.router.routes))
    names = {name for name, _ in cases}
    assert "host-page" in names
    assert "routeindexwidget-detail" in {name.split(":")[-1] for name in names}
    assert any(name.endswith("static") for name in names)

    expected = {name: str(request.url_for(name, **params)) for name, params in cases}

    walks: list[str] = []
    original = Router.url_path_for

    def counting(self: Router, name: str, /, **params: Any) -> URLPath:
        walks.append(name)
        return original(self, name, **params)

    monkeypatch.setattr(Router, "url_path_for", counting)
    for name, params in cases:
        assert str(route_index_url(request, name, params)) == expected[name], name
    assert walks == []


def route_index_url(request: Request, name: str, params: dict[str, Any]) -> Any:
    return url_path_for(request.scope["router"], name, **params).make_absolute_url(
        base_url=request.base_url
    )


def test_admin_url_for_uses_the_index_and_honours_root_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Scenario: admin_url_for finds a namespaced admin route without the walk
      Given an isolated admin mounted at /admin under root_path "/api"
      When  admin_url_for resolves "routeindexwidget-detail" with item_id 3
      Then  the URL is http://testserver/api/admin/routeindexwidget/3
      And   Starlette's router walk is not called
    """
    app = _mounted_admin("isolated")
    request = _request(app, root_path="/api", namespace="hyperadmin")
    calls: list[str] = []
    original = Router.url_path_for

    def counting(self: Router, name: str, /, **params: Any) -> URLPath:
        calls.append(name)
        return original(self, name, **params)

    monkeypatch.setattr(Router, "url_path_for", counting)
    url = admin_url_for(request, "routeindexwidget-detail", item_id=3)
    assert str(url) == "http://testserver/api/admin/routeindexwidget/3"
    assert calls == []


def test_host_route_outside_the_admin_still_resolves() -> None:
    """
    Scenario: a host route resolves from inside an isolated admin
      Given an isolated admin and a host route named "host-page"
      When  admin_url_for resolves "host-page"
      Then  the URL is the host route's URL
    """
    app = _mounted_admin("isolated")
    request = _request(app, namespace="hyperadmin")
    assert str(admin_url_for(request, "host-page")) == "http://testserver/host-page"


def test_unknown_name_still_raises_no_match_found() -> None:
    """
    Scenario: an unknown route name raises NoMatchFound
      Given a mounted admin
      When  admin_url_for resolves "no-such-route"
      Then  NoMatchFound is raised
    """
    app = _mounted_admin("isolated")
    with pytest.raises(NoMatchFound):
        admin_url_for(_request(app, namespace="hyperadmin"), "no-such-route")


def test_duplicate_names_pick_the_first_route_whose_params_match() -> None:
    """
    Scenario: two routes share a name with different params
      Given routes "/items" and "/items/{pk}" both named "items"
      When  "items" is resolved without params and then with pk=5
      Then  the first gives "/items" and the second "/items/5"
    """
    router = Router(
        routes=[Route("/items", _ok, name="items"), Route("/items/{pk:int}", _ok, name="items")]
    )
    assert url_path_for(router, "items") == "/items"
    assert url_path_for(router, "items", pk=5) == "/items/5"
    with pytest.raises(NoMatchFound):
        url_path_for(router, "items", other=1)


def test_route_added_after_the_first_lookup_resolves() -> None:
    """
    Scenario: a route added after the first lookup is found
      Given a router that has resolved "a" once
      When  a route "b" is appended and "b" is resolved
      Then  its URL is returned
    """
    router = Router(routes=[Route("/a", _ok, name="a")])
    assert url_path_for(router, "a") == "/a"
    router.routes.append(Route("/b", _ok, name="b"))
    assert url_path_for(router, "b") == "/b"


def test_route_added_to_a_nested_list_off_the_lookup_path_resolves() -> None:
    """
    Scenario: a route added inside a mounted sub-router is found
      Given a mount "sub" whose router has resolved "sub:a" once
      When  a route "b" is appended to the mounted router
      Then  "sub:b" resolves to "/sub/b"
    """
    inner = Router(routes=[Route("/a", _ok, name="a")])
    router = Router(routes=[Mount("/sub", app=inner, name="sub")])
    assert url_path_for(router, "sub:a") == "/sub/a"
    inner.routes.append(Route("/b", _ok, name="b"))
    assert url_path_for(router, "sub:b") == "/sub/b"


def test_route_removed_from_a_nested_list_is_not_returned() -> None:
    """
    Scenario: a removed route is never returned from a stale index
      Given a mount "sub" whose route "a" has been resolved once
      When  that route is removed from the mounted router
      Then  resolving "sub:a" raises NoMatchFound
    """
    inner = Router(routes=[Route("/a", _ok, name="a"), Route("/c", _ok, name="c")])
    router = Router(routes=[Mount("/sub", app=inner, name="sub")])
    assert url_path_for(router, "sub:a") == "/sub/a"
    inner.routes.pop(0)
    with pytest.raises(NoMatchFound):
        url_path_for(router, "sub:a")


def test_unusual_routes_resolve_like_starlette() -> None:
    """
    Scenario: hosts, mounts with params, unnamed mounts and custom routes match Starlette
      Given a router with a named and an unnamed Host, a mount with a path param,
            an unnamed mount and a custom route type
      When  each of their names is resolved through the index
      Then  every URL equals Router.url_path_for's
    """

    class Custom(BaseRoute):
        def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
            if name == "custom":
                return URLPath("/custom")
            raise NoMatchFound(name, path_params)

    leaf = Router(routes=[Route("/leaf", _ok, name="leaf")])
    router = Router(
        routes=[
            Host("api.example.com", app=leaf, name="api"),
            Host("{sub}.example.com", app=Router(routes=[Route("/h", _ok, name="h")])),
            Mount("/t/{tenant}", app=leaf, name="tenant"),
            Mount("/plain", app=Router(routes=[Route("/p", _ok, name="p")])),
            Custom(),
            Mount("/files", app=StaticFiles(directory=".", check_dir=False), name="files"),
        ]
    )
    cases: list[tuple[str, dict[str, Any]]] = [
        ("api:leaf", {}),
        ("api", {"path": "/x"}),
        ("h", {"sub": "eu"}),
        ("tenant:leaf", {"tenant": "acme"}),
        ("tenant", {"tenant": "acme", "path": "x"}),
        ("p", {}),
        ("custom", {}),
        ("files", {"path": "a.css"}),
    ]
    for name, params in cases:
        assert url_path_for(router, name, **params) == router.url_path_for(name, **params)
        assert url_path_for(router, name, **params).host == router.url_path_for(name, **params).host


def test_included_router_entries_resolve_like_starlette() -> None:
    """
    Scenario: plain and mounted routes inside an included router resolve
      Given a FastAPI router with a Starlette route and a static mount, included with a prefix
      When  both names are resolved through the index
      Then  the URLs equal FastAPI's own url_path_for
    """
    sub = APIRouter()
    sub.add_route("/raw", _ok, name="raw")
    sub.mount("/assets", StaticFiles(directory=".", check_dir=False), name="assets")
    app = FastAPI()
    app.include_router(sub, prefix="/inc")
    for name, params in (("raw", {}), ("assets", {"path": "x.js"})):
        # Older FastAPI drops a sub-router's mounts on include; both sides then raise.
        assert _outcome(lambda n, p: url_path_for(app.router, n, **p), name, params) == (
            _outcome(lambda n, p: app.url_path_for(n, **p), name, params)
        )


def _outcome(resolve: Any, name: str, params: dict[str, Any]) -> str:
    try:
        return str(resolve(name, params))
    except NoMatchFound:
        return "NoMatchFound"


def test_included_entry_without_a_starlette_route_is_asked_directly() -> None:
    """
    Scenario: an included-router entry the index cannot classify is still asked
      Given an included router whose entry has no Starlette route of its own
      When  its name is resolved
      Then  the entry's own url_path_for answers
    """

    class Entry:
        original_route = object()
        starlette_route = None

        def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
            if name == "odd":
                return URLPath("/odd")
            raise NoMatchFound(name, path_params)

    class Included(BaseRoute):
        def __init__(self) -> None:
            self.original_router = Router(routes=[])

        def effective_candidates(self) -> list[Any]:
            return [Entry()]

        def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
            return Entry().url_path_for(name, **path_params)

    router = Router(routes=[Included()])
    assert url_path_for(router, "odd") == "/odd"


def test_router_with_its_own_url_path_for_is_asked_directly() -> None:
    """
    Scenario: a router subclass that overrides url_path_for is not indexed
      Given a router subclass whose url_path_for always answers "/own"
      When  any name is resolved
      Then  "/own" is returned
    """

    class OwnRouter(Router):
        def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
            return URLPath("/own")

    assert url_path_for(OwnRouter(routes=[]), "x") == "/own"


def test_admin_url_for_reads_the_router_from_the_app_when_scope_has_none() -> None:
    """
    Scenario: a request carrying only the app still resolves
      Given a Starlette app with a route "a" and a request scope without "router"
      When  admin_url_for resolves "a"
      Then  the URL is http://testserver/a
    """
    app = Starlette(routes=[Route("/a", _ok, name="a")])
    request = _request(app)
    del request.scope["router"]
    assert str(admin_url_for(request, "a")) == "http://testserver/a"


def test_admin_url_for_defers_to_request_url_for_for_unknown_providers() -> None:
    """
    Scenario: an app that resolves names its own way is left to request.url_for
      Given a Starlette app subclass whose url_path_for returns "/custom"
      When  admin_url_for resolves any name
      Then  the URL is http://testserver/custom
    """

    class OwnApp(Starlette):
        def url_path_for(self, name: str, /, **path_params: Any) -> URLPath:
            return URLPath("/custom")

    request = _request(OwnApp())
    del request.scope["router"]
    assert str(admin_url_for(request, "anything")) == "http://testserver/custom"


def test_index_is_dropped_with_its_router() -> None:
    """
    Scenario: the index does not keep a router alive
      Given a router that has resolved a name once
      When  the router is garbage collected
      Then  its index entry is gone
    """
    router = Router(routes=[Route("/a", _ok, name="a")])
    url_path_for(router, "a")
    key = id(router)
    assert key in route_index._INDEXES
    del router
    gc.collect()
    assert key not in route_index._INDEXES


def test_forget_leaves_a_newer_entry_for_a_reused_id_alone() -> None:
    """
    Scenario: a late callback for a dead router does not drop a newer router's index
      Given a router with an index entry
      When  the cleanup runs with a different weak reference for the same id
      Then  the entry stays
    """
    router = Router(routes=[Route("/a", _ok, name="a")])
    url_path_for(router, "a")
    other = Router(routes=[])
    route_index._forget(id(router), weakref.ref(other))
    assert id(router) in route_index._INDEXES
