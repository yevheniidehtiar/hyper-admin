"""This module will contain the base HyperAdminModel class."""

import abc
from typing import TYPE_CHECKING, Any, Self, Union

from pydantic import BaseModel

from hyperadmin.core.adapters import BaseAdapter
from hyperadmin.core.display import humanize_class_name, pluralize

if TYPE_CHECKING:
    from collections.abc import Sequence

    import babel.support
    from starlette.requests import Request


class HyperAdminModel(BaseModel, abc.ABC):
    """A base class for creating administrative models in HyperAdmin.

    This class provides the core functionality for integrating Pydantic models
    with the HyperAdmin interface. It serves as a foundation for defining
    how models are displayed, validated, and managed in the admin panel.

    It includes abstract methods for CRUD operations and two save hooks,
    :meth:`before_save` and :meth:`after_save`, which the built-in adapters await
    on every create and update. This class is not part of the documented public
    API; plugin lifecycle hooks are the supported extension point.
    """

    class Meta:
        """Inner class for model-specific configuration.

        This class allows for the customization of the admin behavior for each
        model, such as specifying the list of fields to display or defining
        custom actions.
        """

    @classmethod
    @abc.abstractmethod
    async def create(cls, data: dict[str, Any]) -> Self:
        """Creates a new model instance."""
        raise NotImplementedError

    @classmethod
    @abc.abstractmethod
    async def get(cls, pk: Any) -> Self | None:
        """Retrieves a model instance by its primary key."""
        raise NotImplementedError

    @abc.abstractmethod
    async def update(self, data: dict[str, Any]) -> None:
        """Updates the model instance."""
        raise NotImplementedError

    @abc.abstractmethod
    async def delete(self) -> None:
        """Deletes the model instance."""
        raise NotImplementedError

    async def before_save(self) -> None:
        """Run just before a create or update commits; the row holds the new values.

        Change attributes here to have them saved; raising aborts the save.
        """

    async def after_save(self) -> None:
        """Run after a create or update has committed and the row was refreshed."""


from hyperadmin.views.static import ModelView

#: Type alias for values accepted as verbose_name / verbose_name_plural.
#: Either a plain ``str`` or a ``babel.support.LazyProxy`` from
#: :func:`hyperadmin.i18n.gettext_lazy`.
VerboseNameType = Union[str, "babel.support.LazyProxy"]


class ModelAdmin:
    """Base class for registering a model with the HyperAdmin site.

    Subclass this and set class-level attributes to customise the admin
    behaviour for a model.

    Translatable labels
    -------------------
    ``verbose_name`` and ``verbose_name_plural`` accept either a plain string
    or a lazy proxy returned by :func:`hyperadmin.i18n.gettext_lazy`.  Lazy
    values are *not* pre-evaluated; they render in the active locale at
    template-render time.

    Example::

        from hyperadmin import gettext_lazy as _


        class UserAdmin(ModelAdmin):
            verbose_name = _("User")
            verbose_name_plural = _("Users")
    """

    view_class = ModelView
    adapter_class: type[BaseAdapter]

    #: Human-readable singular name for the model.
    #: Defaults to the model class name when ``None``.
    verbose_name: VerboseNameType | None = None

    #: Human-readable plural name for the model.
    #: Defaults to the pluralised verbose name (see :meth:`get_verbose_name_plural`).
    verbose_name_plural: VerboseNameType | None = None

    #: Sidebar icon: a Lucide name from ``static/icons`` (e.g. ``"receipt"``).
    #: Empty shows the generic ``"layout-grid"`` icon; an icon-font class still renders.
    icon: str = ""

    #: Sidebar group label (plain or lazy). ``None`` falls back to the ``app_label``
    #: passed to ``site.register``, then to the unnamed group at the top. Declare the
    #: group's order and icon with ``HyperAdmin(nav_groups=[NavGroup(...)])``.
    nav_group: VerboseNameType | None = None

    #: Position inside the sidebar group; items with the same order sort by label.
    nav_order: int = 0

    #: Extra ``(codename, name)`` permissions for this model, for checks your own code
    #: makes (``[("refund_order", "Can refund orders")]``). Built-in auth creates them at
    #: startup next to the CRUD, ``@action`` and detail-panel codenames, and the
    #: permissions matrix shows them as extra columns.
    permissions: "Sequence[tuple[str, str]]" = ()

    def __init__(self, model: Any) -> None:
        self.model = model

    def get_queryset(self, request: "Request | None" = None) -> dict[str, Any]:  # noqa: ARG002
        """Return additional equality filters merged into list/detail queries.

        Override in a subclass to implement row-level scoping at the
        ``ModelAdmin`` level (e.g. ``return {"owner_id": request.state.user.id}``).
        The returned mapping has the shape ``{column_name: value}`` and is merged
        into the same ``WHERE`` clause as
        :meth:`hyperadmin.core.adapters.BaseAdapter.get_queryset` by the view layer
        (see C2-C: ``views/dynamic.py``).

        Default behaviour returns an empty dict, which is a no-op (backward
        compatible).

        Args:
            request: The active Starlette/FastAPI request, when available.
                ``None`` is permitted so the hook is callable from contexts
                without an HTTP request (e.g. management scripts, tests).

        Returns:
            A dict of column-name to value pairs to be ANDed into the query's
            ``WHERE`` clause. Returns ``{}`` by default.
        """
        return {}

    def get_readonly_fields(
        self,
        request: "Request",  # noqa: ARG002
        instance: Any = None,  # noqa: ARG002
    ) -> "Sequence[str]":
        """Return fields that are read-only for this request and record.

        They add to ``AdminOptions.readonly_fields``, so an override cannot unlock a
        field declared there. ``instance`` is the stored record, or ``None`` on a
        create form.

        Example::

            def get_readonly_fields(self, request, instance=None):
                if instance is not None and instance.status == "sent":
                    return ["customer_id", "total", "status"]
                return []
        """
        return ()

    @classmethod
    def get_verbose_name(cls, model: Any) -> VerboseNameType:
        """Return the singular verbose name, lazily evaluated.

        Uses :attr:`verbose_name` when set; otherwise falls back to the
        model's ``__name__``.  The return value is *not* coerced to
        ``str`` so lazy proxies remain lazy.
        """
        if cls.verbose_name is not None:
            return cls.verbose_name
        return model.__name__

    @classmethod
    def get_verbose_name_plural(cls, model: Any) -> VerboseNameType:
        """Return the plural verbose name, lazily evaluated.

        Uses :attr:`verbose_name_plural` when set. Otherwise a plain-string
        :attr:`verbose_name` is pluralised by the regular English rules
        (``"Address"`` -> ``"Addresses"``), and with no ``verbose_name`` the
        model's CamelCase name is split first (``JournalEntry`` ->
        ``"Journal entries"``). A lazy ``verbose_name`` gets ``"s"`` appended so
        it stays lazy; the return value is *not* coerced to ``str``.
        """
        if cls.verbose_name_plural is not None:
            return cls.verbose_name_plural
        if cls.verbose_name is None:
            return pluralize(humanize_class_name(model.__name__))
        if isinstance(cls.verbose_name, str):
            return pluralize(cls.verbose_name)
        # Concatenation with a plain string keeps LazyProxy objects lazy
        # because babel.support.LazyProxy.__add__ returns another proxy.
        return cls.verbose_name + "s"  # type: ignore[operator]
