import threading
from collections.abc import Callable
from typing import Any

from hyperadmin.adapters.registry import adapter_registry
from hyperadmin.core.options import AdminOptions

#: ``AdminOptions`` list fields a ``ModelAdmin`` subclass may also declare as
#: plain class attributes.
_CLASS_LEVEL_LIST_OPTIONS = (
    "list_display",
    "search_fields",
    "list_filter",
    "list_editable",
    "readonly_fields",
)


class SiteRegistry:
    """A central, thread-safe registry for managing administrative models.

    This registry acts as a single source of truth for all models that HyperAdmin
    manages. It uses a `threading.Lock` to ensure that registrations and other
    operations are atomic, making it safe for use in multi-threaded web applications.
    """

    def __init__(self) -> None:
        self._registry: dict[Any, Any] = {}
        self._lock = threading.Lock()
        #: ``Admin.dispatch_hook`` of the mounted admin; ``None`` until one mounts.
        self._hook_dispatcher: Callable[..., None] | None = None

    def attach_hook_dispatcher(self, dispatcher: Callable[..., None] | None) -> None:
        """Route ``on_model_register`` to ``dispatcher`` (the latest mounted admin wins).

        Models registered before the attach (host ``site.register()`` calls at
        import time) fire once, now; later ``register()`` calls fire as they happen.
        """
        with self._lock:
            self._hook_dispatcher = dispatcher
            pending = list(self._registry.items()) if dispatcher is not None else []
        for model, admin_class in pending:
            self._fire_model_register(model, admin_class)

    def _fire_model_register(self, model: Any, admin_class: Any) -> None:
        dispatcher = self._hook_dispatcher
        if dispatcher is not None:
            dispatcher("on_model_register", model=model, options=admin_class.options)

    def register(
        self,
        model: Any,
        admin_class: Any = None,
        options: AdminOptions | None = None,
        app_label: str | None = None,
    ) -> None:
        """
        Registers a model with an optional admin class and admin options.

        This method also discovers the appropriate adapter for the model and attaches
        it to the admin instance.

        Args:
            model: The model class or instance to register.
            admin_class: The admin class to associate with the model. If None,
                ModelAdmin will be used.
            options: The admin options to associate with the model. If None,
                default options will be used.
            app_label: The label of the application that the model belongs to.

        Raises:
            ValueError: If the model is already registered.
            AdapterNotFoundError: If no suitable adapter can be found for the model.
        """
        if admin_class is None:
            from hyperadmin.core.model import ModelAdmin

            # A per-model subclass: register() sets ``options``/``app_label`` on the
            # class, which must never leak onto the shared ModelAdmin base.
            admin_class = type(f"{model.__name__}Admin", (ModelAdmin,), {})

        if options is None:
            options = getattr(admin_class, "options", None) or AdminOptions()
        assert options is not None  # noqa: S101 — narrow the type for downstream

        # ModelAdmin subclasses may declare list options as class attributes
        # (``list_display = [...]``); they fill any option the explicit
        # ``options`` left unset. Explicit ``options`` always wins.
        class_level = {
            name: list(value)
            for name in _CLASS_LEVEL_LIST_OPTIONS
            if (value := getattr(admin_class, name, None)) and not getattr(options, name)
        }
        if class_level:
            options = options.model_copy(update=class_level)

        conflicting = sorted(set(options.list_editable) & set(options.readonly_fields))
        if conflicting:
            raise ValueError(
                f"{model.__name__}: fields cannot be both read-only and list_editable: "
                f"{', '.join(conflicting)}"
            )

        with self._lock:
            if model in self._registry:
                raise ValueError(f"Model {model} is already registered.")

            admin_class.app_label = app_label
            admin_class.options = options
            admin_class.adapter_class = adapter_registry.find_adapter_for_model(model)
            self._registry[model] = admin_class

        # After the lock is released: a plugin may read the registry from its hook.
        self._fire_model_register(model, admin_class)

    def unregister(self, model: Any) -> None:
        """
        Unregisters a model.

        Args:
            model: The model class or instance to unregister.

        Raises:
            ValueError: If the model is not registered.
        """
        with self._lock:
            if model not in self._registry:
                raise ValueError(f"Model {model} is not registered.")
            del self._registry[model]

    def get_registered_models(self) -> list[Any]:
        """
        Returns a list of all registered models.

        Returns:
            A list of registered models.
        """
        with self._lock:
            return list(self._registry.keys())


site = SiteRegistry()
