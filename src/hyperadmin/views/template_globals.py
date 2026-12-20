"""Template globals that Jinja can compare in C (cuts the fixed cost of a page render).

Each ``{% import %}`` or ``{% from ... import %}`` made without context runs
``ctx.globals_keys - template.globals.keys()`` in Jinja (``Template._get_default_module``)
to learn whether the importing template has globals the imported one lacks. Jinja makes
``template.globals`` a :class:`collections.ChainMap` of the template's own globals over the
environment globals. A set minus a ChainMap ``KeysView`` calls ``ChainMap.__contains__``,
written in Python, once per global: about 40 calls for every import, and an edit form makes
some 25 imports per render, one per widget and icon user.

:class:`TemplateGlobals` is that same ChainMap, except that ``keys()`` returns the keys view
of a plain ``dict`` built from the maps, so the set difference runs in C. Keys, values and
lookups are unchanged, so every page renders byte for byte as before.
"""

from __future__ import annotations

from collections import ChainMap
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import KeysView, MutableMapping

    from jinja2 import Environment


class TemplateGlobals(ChainMap[str, Any]):
    """A template's globals over the environment globals, with a C-level ``keys()`` view."""

    def keys(self) -> KeysView[str]:
        """Return the keys of all maps as a ``dict`` keys view taken now.

        The view does not follow later changes to the maps; Jinja only takes it for one set
        difference.
        """
        merged: dict[str, Any] = {}
        for mapping in reversed(self.maps):
            merged.update(mapping)
        return merged.keys()


def install_template_globals(env: Environment) -> None:
    """Make every template that ``env`` loads from now on use :class:`TemplateGlobals`.

    It mirrors :meth:`jinja2.Environment.make_globals`: the template's own globals overlay
    the environment globals, which stay shared and live. Call it before the first template
    loads, as ``Admin.__init__`` does: templates already in the cache keep their globals.
    """

    def make_globals(d: MutableMapping[str, Any] | None) -> MutableMapping[str, Any]:
        return TemplateGlobals({} if d is None else d, env.globals)

    env.make_globals = make_globals  # type: ignore[method-assign]
