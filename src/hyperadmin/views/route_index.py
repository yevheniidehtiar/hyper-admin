"""Find a route by name without walking the whole route table.

Starlette's ``Router.url_path_for`` tries every route in order, and each
route that does not match raises and catches ``NoMatchFound``. With many
models a single ``url_for`` costs milliseconds. :func:`url_path_for` gives
the same answer from an index built once per router:

- Every route that can answer a name is listed under that name, in route
  order. Several routes may share a name; they are tried in order, like
  Starlette does, and the first one whose params match wins.
- A param-free ``Mount`` is looked through: its inner routes are indexed
  under ``"<mount name>:<name>"`` and the path is built exactly as
  ``starlette.routing.Mount.url_path_for`` builds it.
- FastAPI's lazily included routers (``include_router`` on newer FastAPI)
  are looked through via their ``effective_candidates()`` method. That
  method is private to FastAPI; it is used only when present, otherwise the
  included router is tried as a whole, which is still correct.
- Anything else (a ``Host``, a mount with path params, an unknown route
  type) is kept as an opaque candidate and asked directly, so it can never
  be skipped wrongly.

Any miss falls back to the router's own ``url_path_for``, so results and
error types match Starlette exactly.

Invalidation: the top-level ``routes`` list is checked on every lookup by
identity and length; the lists on the way down to a found route are checked
the same way before its URL is returned. A change seen this way drops the
index and the lookup falls back. This does not detect a route replaced in
place at the same length (``routes[i] = other``), nor a new route with a
*duplicate* name added to a nested list that is not on the found route's
path (the older route keeps winning until an indexed list changes). A route
with a new name added anywhere is always found, through the fallback.

Indexes are kept in a module-level map that holds each router only through
a weak reference (FastAPI's ``APIRouter`` is not hashable, so a
``WeakKeyDictionary`` cannot be used); an entry goes away with its router.
Nothing is stored on ``app.state``.
"""

from __future__ import annotations

import weakref
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, cast

from fastapi.routing import APIRoute
from starlette.datastructures import URLPath
from starlette.routing import (
    Host,
    Mount,
    NoMatchFound,
    Route,
    Router,
    WebSocketRoute,
    replace_params,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


@dataclass(frozen=True, slots=True)
class _Watch:
    """One routes list the index read, with its length at that time."""

    owner: Any
    routes: list[Any]
    length: int

    def fresh(self) -> bool:
        return (
            getattr(self.owner, "routes", None) is self.routes and len(self.routes) == self.length
        )


@dataclass(frozen=True, slots=True)
class _Leaf:
    """A route that may answer a name, with what it takes to call it.

    ``strip`` is the length of the ``"<mount>:"`` prefixes in front of the
    route's own name; ``mounts`` are the looked-through mounts, outermost
    first; ``watches`` are the routes lists on the way down to this route.
    """

    order: int
    call: Callable[..., URLPath]
    strip: int
    mounts: tuple[Mount, ...]
    watches: tuple[_Watch, ...]


@dataclass(slots=True)
class _Index:
    routes: list[Any]
    length: int
    exact: dict[str, list[_Leaf]] = field(default_factory=dict)
    prefixed: dict[str, list[_Leaf]] = field(default_factory=dict)
    by_name: dict[str, tuple[_Leaf, ...]] = field(default_factory=dict)

    def candidates(self, name: str) -> tuple[_Leaf, ...]:
        found = self.by_name.get(name)
        if found is None:
            leaves = list(self.exact.get(name, ()))
            leaves.extend(self.prefixed.get("", ()))
            for position, char in enumerate(name):
                if char == ":":
                    leaves.extend(self.prefixed.get(name[: position + 1], ()))
            found = tuple(sorted(leaves, key=lambda leaf: leaf.order))
            self.by_name[name] = found
        return found


#: ``id(router)`` -> (weak reference to the router, its index).
_INDEXES: dict[int, tuple[weakref.ref[Router], _Index]] = {}


def _forget(key: int, ref: weakref.ref[Router]) -> None:
    """Drop the entry for a router that was garbage collected."""
    entry = _INDEXES.get(key)
    if entry is not None and entry[0] is ref:
        del _INDEXES[key]


def _stored(router: Router) -> _Index | None:
    entry = _INDEXES.get(id(router))
    if entry is not None and entry[0]() is router:
        return entry[1]
    return None


class _Builder:
    """Flattens a route table, in Starlette's lookup order, into an :class:`_Index`."""

    def __init__(self, index: _Index) -> None:
        self.index = index
        self.order = 0

    def _add(
        self,
        table: dict[str, list[_Leaf]],
        key: str,
        call: Callable[..., URLPath],
        chain: str,
        mounts: tuple[Mount, ...],
        watches: tuple[_Watch, ...],
    ) -> None:
        leaf = _Leaf(self.order, call, len(chain), mounts, watches)
        self.order += 1
        table.setdefault(key, []).append(leaf)

    def routes(
        self,
        routes: Iterable[Any],
        chain: str,
        mounts: tuple[Mount, ...],
        watches: tuple[_Watch, ...],
    ) -> None:
        for route in routes:
            self.route(route, chain, mounts, watches)

    def route(
        self, route: Any, chain: str, mounts: tuple[Mount, ...], watches: tuple[_Watch, ...]
    ) -> None:
        exact, prefixed = self.index.exact, self.index.prefixed
        method = getattr(type(route), "url_path_for", None)
        if method is Route.url_path_for or method is WebSocketRoute.url_path_for:
            self._add(exact, chain + route.name, route.url_path_for, chain, mounts, watches)
        elif method is Mount.url_path_for:
            self._mount(route, chain, mounts, watches)
        elif method is Host.url_path_for and route.name is not None:
            self._add(exact, chain + route.name, route.url_path_for, chain, mounts, watches)
            self._add(prefixed, f"{chain}{route.name}:", route.url_path_for, chain, mounts, watches)
        elif _is_included_router(route):
            self._included(route, chain, mounts, watches)
        else:
            self._add(prefixed, chain, route.url_path_for, chain, mounts, watches)

    def _mount(
        self, mount: Mount, chain: str, mounts: tuple[Mount, ...], watches: tuple[_Watch, ...]
    ) -> None:
        exact, prefixed = self.index.exact, self.index.prefixed
        inner_chain = chain if mount.name is None else f"{chain}{mount.name}:"
        if mount.name is not None:
            self._add(exact, chain + mount.name, mount.url_path_for, chain, mounts, watches)
        if set(mount.param_convertors) != {"path"}:
            # A mount with its own path params: ask it as a whole.
            self._add(prefixed, inner_chain, mount.url_path_for, chain, mounts, watches)
            return
        inner = mount.routes
        if inner:
            watch = _Watch(mount, inner, len(inner))
            self.routes(inner, inner_chain, (*mounts, mount), (*watches, watch))

    def _included(
        self, included: Any, chain: str, mounts: tuple[Mount, ...], watches: tuple[_Watch, ...]
    ) -> None:
        owner = included.original_router
        own = owner.routes
        watches = (*watches, _Watch(owner, own, len(own)))
        for candidate in included.effective_candidates():
            if _is_included_router(candidate):
                self._included(candidate, chain, mounts, watches)
            elif isinstance(candidate.original_route, APIRoute):
                key = chain + candidate.name
                self._add(self.index.exact, key, candidate.url_path_for, chain, mounts, watches)
            elif candidate.starlette_route is not None:
                self.route(candidate.starlette_route, chain, mounts, watches)
            else:
                self._add(
                    self.index.prefixed, chain, candidate.url_path_for, chain, mounts, watches
                )


def _is_included_router(route: Any) -> bool:
    """True for FastAPI's lazily included router (private ``_IncludedRouter``)."""
    return callable(getattr(route, "effective_candidates", None)) and hasattr(
        route, "original_router"
    )


def _index_for(router: Router) -> _Index:
    routes = router.routes
    index = _stored(router)
    if index is None or index.routes is not routes or index.length != len(routes):
        index = _Index(routes=routes, length=len(routes))
        _Builder(index).routes(routes, "", (), ())
        key = id(router)
        _INDEXES[key] = (weakref.ref(router, lambda ref: _forget(key, ref)), index)
    return index


def _through_mounts(leaf: _Leaf, depth: int, name: str, path_params: dict[str, Any]) -> URLPath:
    """Call ``leaf`` through its mounts, building the path like ``Mount.url_path_for``."""
    if depth == len(leaf.mounts):
        return leaf.call(name, **path_params)
    mount = leaf.mounts[depth]
    path_kwarg = path_params.get("path")
    path_params["path"] = ""
    path_prefix, remaining_params = replace_params(
        mount.path_format, mount.param_convertors, path_params
    )
    if path_kwarg is not None:
        remaining_params["path"] = path_kwarg
    url = _through_mounts(leaf, depth + 1, name, remaining_params)
    # ``URLPath.protocol`` is typed ``str`` but only ever holds one of the allowed literals.
    protocol = cast("Literal['http', 'websocket', '']", url.protocol)
    return URLPath(path=path_prefix.rstrip("/") + str(url), protocol=protocol)


def url_path_for(router: Router, name: str, /, **path_params: Any) -> URLPath:
    """Return ``router.url_path_for(name, **path_params)``, found through an index.

    Same result and same errors as Starlette's ``Router.url_path_for``; see
    the module docstring for how the index is kept current.
    """
    if type(router).url_path_for is not Router.url_path_for:
        return router.url_path_for(name, **path_params)
    index = _index_for(router)
    for leaf in index.candidates(name):
        try:
            url = _through_mounts(leaf, 0, name[leaf.strip :], dict(path_params))
        except NoMatchFound:
            continue
        if all(watch.fresh() for watch in leaf.watches):
            return url
        _INDEXES.pop(id(router), None)
        break
    return router.url_path_for(name, **path_params)
