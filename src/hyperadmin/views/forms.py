from __future__ import annotations

import json
import types
import uuid
from dataclasses import dataclass
from dataclasses import field as dc_field
from datetime import date, datetime, tzinfo
from datetime import timezone as dt_timezone
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Union, get_args, get_origin

from markupsafe import Markup
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from hyperadmin.core.choices import ChoiceItem
from hyperadmin.core.display import get_enum_label
from hyperadmin.core.primary_key import DEFAULT_PK, InvalidPrimaryKey, PrimaryKeyInfo
from hyperadmin.core.schema import dump_instance, schema_for
from hyperadmin.core.sensitive import effective_sensitive_field_names
from hyperadmin.core.timezones import (
    annotation_datetime_kind,
    format_datetime_input,
    is_auto_now_factory,
    parse_datetime_input,
)
from hyperadmin.i18n import gettext_lazy, translate_error_lazy

try:
    from hyperadmin.core.fields import classify_field as _classify_field

    _HAS_CLASSIFY = True
except ImportError:
    _classify_field = None  # type: ignore[assignment]
    _HAS_CLASSIFY = False

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from starlette.requests import Request
    from starlette.templating import Jinja2Templates

    from hyperadmin.core.fieldsets import FieldsetSpec
    from hyperadmin.core.inlines import InlineModelSpec
    from hyperadmin.core.layouts import FormLayout
    from hyperadmin.core.timezones import DateTimeKind

# Type alias: errors can be lazy-translated proxies or plain strings.
# ``babel.support.LazyProxy`` satisfies the string protocol via ``__str__``.
ErrorList = list[Any]

# Row error for an inline ``<prefix>-<i>-pk`` the inline model's codec rejects.
_INVALID_PK_MESSAGE = gettext_lazy("Invalid primary key.")

# Field error for a datetime input that is not a valid ISO-8601 date/time.
_INVALID_DATETIME_MESSAGE = gettext_lazy("Enter a valid date/time")

# Field error for a JSON textarea whose text is not valid JSON.
_INVALID_JSON_MESSAGE = gettext_lazy("Enter valid JSON")

# Field error for a binary field whose text is not hexadecimal.
_INVALID_HEX_MESSAGE = gettext_lazy("Enter hexadecimal digits")

# Plain-language replacements for pydantic's wording on the errors users hit most.
# Keyed by the pydantic error ``type``; anything else keeps ``translate_error_lazy``.
_FRIENDLY_MESSAGES: dict[str, Any] = {
    "missing": gettext_lazy("This field is required"),
    "int_parsing": gettext_lazy("Enter a whole number"),
    "int_type": gettext_lazy("Enter a whole number"),
    "int_from_float": gettext_lazy("Enter a whole number"),
    "float_parsing": gettext_lazy("Enter a number"),
    "float_type": gettext_lazy("Enter a number"),
    "decimal_parsing": gettext_lazy("Enter a number"),
    "bool_parsing": gettext_lazy("Choose yes or no"),
    "datetime_parsing": gettext_lazy("Enter a valid date and time"),
    "datetime_from_date_parsing": gettext_lazy("Enter a valid date and time"),
    "datetime_type": gettext_lazy("Enter a valid date and time"),
    "uuid_parsing": gettext_lazy("Enter a valid identifier"),
    "url_parsing": gettext_lazy("Enter a valid URL"),
}
_FRIENDLY_DATE_TYPES = frozenset({"date_parsing", "date_from_datetime_parsing", "date_type"})
_ENTER_A_DATE = gettext_lazy("Enter a date")
_ENTER_A_VALID_DATE = gettext_lazy("Enter a valid date")


def friendly_error(error: Mapping[str, Any]) -> Any:
    """Return a user-facing message for one pydantic error.

    Common types (missing, number and date parsing) get plain wording; an empty
    date or text input reads "Enter a date" / "This field is required". Other
    types fall back to :func:`translate_error_lazy`.
    """
    err_type = error.get("type")
    entered = error.get("input")
    blank = isinstance(entered, str) and not entered.strip()
    if err_type in _FRIENDLY_DATE_TYPES:
        return _ENTER_A_DATE if blank else _ENTER_A_VALID_DATE
    if err_type == "string_too_short" and blank:
        return _FRIENDLY_MESSAGES["missing"]
    if err_type in _FRIENDLY_MESSAGES:
        return _FRIENDLY_MESSAGES[err_type]
    return translate_error_lazy(error)


def _unwrap_optional(annotation: Any) -> Any:
    """Return the first non-``None`` member of an optional union, else ``annotation``.

    Handles both ``typing.Optional[X]`` / ``Union[X, None]`` and PEP 604 ``X | None``
    (``types.UnionType``), so ``datetime | None`` picks the same widget as ``datetime``.
    """
    origin = get_origin(annotation)
    args = get_args(annotation)
    if (origin is Union or origin is types.UnionType) and type(None) in args:
        return next(arg for arg in args if arg is not type(None))
    return annotation


def _is_json_annotation(annotation: Any) -> bool:
    """Whether ``annotation`` holds JSON: ``dict``, ``list`` (parametrised or not) or a union
    with one of them, such as the ``dict | list | Any`` built for a ``JSON`` column."""
    origin = get_origin(annotation)
    if origin is Union or origin is types.UnionType:
        return any(_is_json_annotation(arg) for arg in get_args(annotation))
    return (origin or annotation) in (dict, list)


def _is_datetime_annotation(annotation: Any) -> bool:
    """Whether ``annotation`` is a datetime: ``datetime`` (or a subclass),
    ``AwareDatetime``, ``NaiveDatetime`` or ``Annotated[datetime, ...]``."""
    return annotation_datetime_kind(annotation) is not None


class _FormData(dict):
    """Submitted values handed to schema validation.

    SQLModel table models read their relationships back with ``getattr(data, name)``;
    on a plain dict a relationship named ``items``, ``keys`` or ``values`` resolves
    to the dict method and is assigned to the relationship. Lookups of the model's
    relationship names raise ``AttributeError`` here so SQLModel skips them.
    """

    def __init__(self, data: dict[str, Any], model: type) -> None:
        super().__init__(data)
        self._hidden = frozenset(getattr(model, "__sqlmodel_relationships__", ()))

    def __getattribute__(self, name: str) -> Any:
        if name in object.__getattribute__(self, "_hidden"):
            raise AttributeError(name)
        return super().__getattribute__(name)


def _placeholder_key(annotation: Any) -> Any:
    """A value ``annotation`` accepts, standing in for a parent key not yet assigned.

    A new parent has no key while its inline rows are validated; the real key
    replaces this one when the rows are saved. Returns ``None`` when no
    candidate validates, which leaves the field to report its own error.
    """
    adapter = TypeAdapter(annotation)
    for candidate in (0, uuid.UUID(int=0), ""):
        try:
            adapter.validate_python(candidate)
        except ValidationError:
            continue
        return candidate
    return None


@dataclass(slots=True)
class HtmxWidget:
    """A minimal widget abstraction capable of rendering via a Jinja template.

    template_path: path to template included under the project templates directory.
    static_list: optional JS/CSS assets to include once per page.
    htmx_attrs: optional HTMX attributes to include on the input element.
    input_type: HTML input type string returned to templates (e.g. ``"text"``, ``"number"``).
    """

    template_path: str
    static_list: tuple[str, ...] = ()
    htmx_attrs: Mapping[str, str] | None = None
    input_type: ClassVar[str] = "text"

    def render(self, templates: Jinja2Templates, form_field: FormField, request: Request) -> Markup:
        """Render ``template_path`` with ``request``, the bound ``field`` and this ``widget``."""
        context = {
            "request": request,
            "field": form_field,
            "widget": self,
        }
        return Markup(templates.get_template(self.template_path).render(context))  # noqa: S704


class ReadOnlyWidget(HtmxWidget):
    """Shows a field's value as text, with no input.

    ``inner`` is the widget the field would otherwise use: it supplies the choice
    labels and keeps the field's label.
    """

    def __init__(self, inner: HtmxWidget):
        super().__init__(template_path="widgets/readonly.html")
        self.inner = inner

    def selected_labels(self, form_field: FormField) -> list[str]:
        """Labels of the choices that match the field's value."""
        choices = getattr(self.inner, "choices", None) or []
        return [c["label"] for c in choices if form_field.is_selected(c["value"])]


class TextInput(HtmxWidget):
    input_type: ClassVar[str] = "text"

    def __init__(self):
        super().__init__(template_path="widgets/text_input.html")


class NumberInput(HtmxWidget):
    input_type: ClassVar[str] = "number"

    def __init__(self):
        super().__init__(template_path="widgets/number_input.html")


class FloatInput(HtmxWidget):
    input_type: ClassVar[str] = "number"

    def __init__(self):
        super().__init__(template_path="widgets/float_input.html")


class Textarea(HtmxWidget):
    def __init__(self):
        super().__init__(template_path="widgets/textarea.html")


class EncodedTextarea(Textarea):
    """A textarea for a value whose text form is not ``str(value)``.

    ``dump`` turns the stored value into the text shown, ``parse`` turns the submitted text
    back into the value (raising ``ValueError`` when it cannot). Without them a ``dict`` or
    ``bytes`` column is shown as a Python repr, and the repr is what an edit writes back.
    """

    error_message: ClassVar[Any] = _INVALID_JSON_MESSAGE
    error_type: ClassVar[str] = "json_invalid"

    def __init__(self) -> None:
        HtmxWidget.__init__(self, template_path="widgets/encoded_textarea.html")

    @staticmethod
    def encode(value: Any) -> str:
        """The text form of a stored (non-``None``, non-``str``) value."""
        raise NotImplementedError

    @staticmethod
    def parse(raw: str) -> Any:
        """The value for submitted text; ``ValueError`` when the text is not valid."""
        raise NotImplementedError

    @classmethod
    def dump(cls, value: Any) -> str:
        """The text shown in the textarea: re-submitted text as typed, else the encoded value."""
        if value is None:
            return ""
        if isinstance(value, str):
            return value
        return cls.encode(value)


class JsonTextarea(EncodedTextarea):
    """A textarea for ``dict`` / ``list`` fields: indented JSON in, ``json.loads`` out."""

    @staticmethod
    def encode(value: Any) -> str:
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)

    @staticmethod
    def parse(raw: str) -> Any:
        return json.loads(raw)


class HexTextarea(EncodedTextarea):
    """A textarea for ``bytes`` fields: the bytes as hex digits, parsed back with ``fromhex``."""

    error_message: ClassVar[Any] = _INVALID_HEX_MESSAGE
    error_type: ClassVar[str] = "bytes_invalid"

    @staticmethod
    def encode(value: Any) -> str:
        return bytes(value).hex()

    @staticmethod
    def parse(raw: str) -> Any:
        return bytes.fromhex(raw)


class CheckboxInput(HtmxWidget):
    input_type: ClassVar[str] = "checkbox"

    def __init__(self):
        super().__init__(template_path="widgets/checkbox_input.html")


class SelectInput(HtmxWidget):
    def __init__(self):
        super().__init__(template_path="widgets/select_input.html")


class SelectWidget(HtmxWidget):
    """Widget for a single-select with a pre-built choices list."""

    choices: list[ChoiceItem]

    def __init__(self, choices: list[ChoiceItem] | None = None) -> None:
        # HtmxWidget is slots=True; bypass super().__init__ to avoid the
        # zero-arg super() cell-variable issue introduced by @dataclass(slots=True).
        object.__setattr__(self, "template_path", "widgets/select_input.html")
        object.__setattr__(self, "static_list", ())
        object.__setattr__(self, "htmx_attrs", None)
        self.choices = choices or []


class MultiSelectWidget(HtmxWidget):
    """Widget for a multi-select with a pre-built choices list."""

    choices: list[ChoiceItem]

    def __init__(self, choices: list[ChoiceItem] | None = None) -> None:
        object.__setattr__(self, "template_path", "widgets/multiselect_input.html")
        object.__setattr__(self, "static_list", ())
        object.__setattr__(self, "htmx_attrs", None)
        self.choices = choices or []


class DateTimeInput(HtmxWidget):
    input_type: ClassVar[str] = "datetime-local"

    def __init__(self):
        super().__init__(template_path="widgets/datetime_input.html")


class DateInput(HtmxWidget):
    """A native ``<input type="date">`` for ``date`` fields; submits ISO ``YYYY-MM-DD``."""

    input_type: ClassVar[str] = "date"

    def __init__(self):
        super().__init__(template_path="widgets/date_input.html")


class FileInputWidget(HtmxWidget):
    """Widget for file upload fields (``FileType`` / ``ImageType`` columns)."""

    input_type: ClassVar[str] = "file"
    is_image: bool
    current_file: str | None

    def __init__(
        self,
        is_image: bool = False,
        current_file: str | None = None,
    ) -> None:
        object.__setattr__(self, "template_path", "widgets/file_input.html")
        object.__setattr__(self, "static_list", ())
        object.__setattr__(self, "htmx_attrs", None)
        self.is_image = is_image
        self.current_file = current_file


class ImagePreviewWidget(FileInputWidget):
    """``ImageType`` widget: drag-and-drop zone with an instant client-side preview."""

    thumbnail_url: str | None

    def __init__(self, current_file: str | None = None, thumbnail_url: str | None = None) -> None:
        super().__init__(is_image=True, current_file=current_file)
        self.thumbnail_url = thumbnail_url
        object.__setattr__(self, "template_path", "widgets/image_input.html")


class RelationSelectWidget(HtmxWidget):
    """Widget for a single FK relation field — supports preload and lazy (HTMX) strategies."""

    choices: list[ChoiceItem]
    choices_url: str
    preload: bool
    dependent_on: str | None

    def __init__(
        self,
        choices_url: str,
        choices: list[ChoiceItem] | None = None,
        preload: bool = True,
        dependent_on: str | None = None,
    ) -> None:
        object.__setattr__(self, "template_path", "widgets/relation_select_input.html")
        object.__setattr__(self, "static_list", ())
        object.__setattr__(self, "htmx_attrs", None)
        self.choices = choices or []
        self.choices_url = choices_url
        self.preload = preload
        self.dependent_on = dependent_on


class RelationMultiSelectWidget(HtmxWidget):
    """Widget for a M2M relation field — supports preload and lazy (HTMX) strategies."""

    choices: list[ChoiceItem]
    choices_url: str
    preload: bool
    dependent_on: str | None

    def __init__(
        self,
        choices_url: str,
        choices: list[ChoiceItem] | None = None,
        preload: bool = True,
        dependent_on: str | None = None,
    ) -> None:
        object.__setattr__(self, "template_path", "widgets/relation_multiselect_input.html")
        object.__setattr__(self, "static_list", ())
        object.__setattr__(self, "htmx_attrs", None)
        self.choices = choices or []
        self.choices_url = choices_url
        self.preload = preload
        self.dependent_on = dependent_on


class _AutocompleteMixin:
    """Search input + populated ``<select>`` (+ optional "+" popup) for a relation (H6).

    The search input GETs ``choices_url?q=`` debounced and swaps the returned
    ``<option>`` fragment into the select. ``dependent_on`` adds an
    ``hx-include`` of the parent field and re-fetches when the parent changes.
    ``popup_url`` renders the "+" button that loads the create popup into
    ``#ha-popup-root``; it is ``None`` when the related model is not registered.
    """

    multiple: ClassVar[bool] = False
    placeholder: str | None
    popup_url: str | None

    def _init_autocomplete(self, placeholder: str | None, popup_url: str | None) -> None:
        object.__setattr__(self, "template_path", "widgets/autocomplete.html")
        self.placeholder = placeholder
        self.popup_url = popup_url


class AutocompleteWidget(_AutocompleteMixin, RelationSelectWidget):
    """Autocomplete widget for a single FK relation field."""

    def __init__(
        self,
        choices_url: str,
        choices: list[ChoiceItem] | None = None,
        preload: bool = True,
        dependent_on: str | None = None,
        placeholder: str | None = None,
        popup_url: str | None = None,
    ) -> None:
        super().__init__(choices_url, choices, preload, dependent_on)
        self._init_autocomplete(placeholder, popup_url)


class AutocompleteMultiWidget(_AutocompleteMixin, RelationMultiSelectWidget):
    """Autocomplete widget for a M2M relation field (multi-select list)."""

    multiple: ClassVar[bool] = True

    def __init__(
        self,
        choices_url: str,
        choices: list[ChoiceItem] | None = None,
        preload: bool = True,
        dependent_on: str | None = None,
        placeholder: str | None = None,
        popup_url: str | None = None,
    ) -> None:
        super().__init__(choices_url, choices, preload, dependent_on)
        self._init_autocomplete(placeholder, popup_url)


def relation_widget(
    *,
    choices_url: str,
    choices: list[ChoiceItem],
    preload: bool,
    multiple: bool,
    dependent_on: str | None = None,
    autocomplete: bool = False,
    placeholder: str | None = None,
    popup_url: str | None = None,
) -> HtmxWidget:
    """Return the widget for a relation field: autocomplete when enabled, else the plain select."""
    if autocomplete:
        cls: type[AutocompleteWidget] | type[AutocompleteMultiWidget] = (
            AutocompleteMultiWidget if multiple else AutocompleteWidget
        )
        return cls(
            choices_url=choices_url,
            choices=choices,
            preload=preload,
            dependent_on=dependent_on,
            placeholder=placeholder,
            popup_url=popup_url,
        )
    plain = RelationMultiSelectWidget if multiple else RelationSelectWidget
    return plain(
        choices_url=choices_url, choices=choices, preload=preload, dependent_on=dependent_on
    )


def field_is_required(field: Any) -> bool:
    """Whether a pydantic ``FieldInfo`` is required.

    ``FieldInfo.is_required`` is a method; ``bool()`` of the bound method is
    always ``True``, which marked every optional field as required. Plain
    ``is_required`` booleans (lightweight field stand-ins) are honoured too.
    """
    is_required = getattr(field, "is_required", False)
    return bool(is_required() if callable(is_required) else is_required)


def _is_untouched_datetime(raw: str, original: datetime, tz: tzinfo) -> bool:
    """Whether ``raw`` is the rendered input value of ``original``.

    The input shows ``original`` at second precision in ``tz``; a browser
    submits a zero-seconds value in its short form (``2026-07-01T10:00``), so
    the comparison is between parsed wall-clock times, not strings. Input with
    an explicit offset was not produced by the widget and never matches.
    """
    try:
        entered = datetime.fromisoformat(raw.strip())
    except ValueError:
        return False
    shown = datetime.fromisoformat(format_datetime_input(original, tz))
    return entered.tzinfo is None and entered == shown


def _accepts_none(field: Any) -> bool:
    """Whether a field's annotation is optional (``X | None``), so ``""`` may become ``None``.

    An optional field with a non-``None`` default (``notes: str = ""``) keeps
    the empty string: ``None`` would fail validation.
    """
    return type(None) in get_args(getattr(field, "annotation", None))


@dataclass(slots=True)
class FormField:
    name: str
    model_field: FieldInfo
    widget: HtmxWidget
    value: Any | None = None
    errors: ErrorList | None = None
    #: A checkbox whose stored value is ``NULL``: it cannot show "unset", so the form
    #: posts a marker and an unchecked box keeps the ``NULL`` instead of writing ``False``.
    keeps_null: bool = False

    @property
    def label(self) -> str:
        t = getattr(self.model_field, "title", None)
        if t:
            return t
        name = self.name
        widget = self.widget.inner if isinstance(self.widget, ReadOnlyWidget) else self.widget
        # A foreign-key picker is labelled by what it points at, not by its column.
        if isinstance(widget, RelationSelectWidget) and name.endswith("_id") and len(name) > 3:
            name = name[: -len("_id")]
        return name.replace("_", " ").capitalize()

    @property
    def readonly(self) -> bool:
        """Whether the field is shown as text and ignores submitted values."""
        return isinstance(self.widget, ReadOnlyWidget)

    @property
    def required(self) -> bool:
        return field_is_required(self.model_field)

    def is_selected(self, choice_value: Any) -> bool:
        """Whether ``choice_value`` is (one of) this field's current value(s).

        Compares as text, so a stored enum member, a raw enum value and a
        re-submitted form string all match their ``<option value>``.
        """
        if self.value is None:
            return False
        values = (
            self.value if isinstance(self.value, list | tuple | set | frozenset) else [self.value]
        )
        current = {str(v.value if isinstance(v, Enum) else v) for v in values}
        return str(choice_value) in current

    @property
    def help_text(self) -> str | None:
        return getattr(self.model_field, "description", None)

    @property
    def input_type(self) -> str:
        ann = getattr(self.model_field, "annotation", None)
        try:
            return ann.__name__ if ann else "text"
        except AttributeError:
            return "text"


@dataclass(slots=True)
class FieldsetGroup:
    """A resolved group of ``FormField`` instances for template rendering.

    Attributes:
        name: Display heading for the fieldset.
        fields: The ``FormField`` instances belonging to this group.
        collapsed: Whether the fieldset starts collapsed.
        description: Optional help text shown under the heading.
        slug: URL-safe identifier derived from *name*, used in ``data-testid``.
    """

    name: str
    fields: list[FormField]
    collapsed: bool = False
    description: str | None = None
    slug: str = ""

    def __post_init__(self) -> None:
        if not self.slug:
            self.slug = self.name.lower().replace(" ", "-")


class PydanticForm:
    """A form over a Pydantic or SQLModel class: picks a widget per field, binds and validates.

    The admin builds one per create and update page. ``bind`` fills the fields with values,
    ``validate`` turns submitted strings into a model instance or per-field error lists.
    """

    def __init__(
        self,
        model: type[BaseModel],
        *,
        widgets: dict[str, HtmxWidget] | None = None,
        include: list[str] | None = None,
        exclude: list[str] | None = None,
        initial: dict[str, Any] | None = None,
        choices_base_url: str = "",
        fieldsets: list[FieldsetSpec] | None = None,
        form_layout: FormLayout | None = None,
        form_fields: list[str] | None = None,
        pk_attr: str = "id",
        pk_editable: bool = False,
        timezone: tzinfo = dt_timezone.utc,
        datetime_kind: Callable[[str], DateTimeKind | None] | None = None,
        readonly: Collection[str] = (),
    ) -> None:
        """Build a form over ``model``'s fields.

        Args:
            pk_attr: The model's primary-key attribute; skipped unless ``pk_editable``.
            pk_editable: Render the primary key as an input. Set only on create
                forms of models whose key is not generated (a natural key).
            timezone: The display timezone for datetime input.
            datetime_kind: Resolves a field to ``"aware"`` or ``"naive"``
                (typically ``adapter.datetime_kind``). Fields it returns ``None``
                for fall back to their annotation.
            readonly: Fields shown as text; :meth:`bind` leaves their value alone.
        """
        self.model = model
        self.pk_attr = pk_attr
        self.pk_editable = pk_editable
        self.timezone = timezone
        self.datetime_kind = datetime_kind
        self.readonly = frozenset(readonly)
        self.widgets = widgets or {}
        self.include = set(include or [])
        self.exclude = set(exclude or [])
        self.initial = initial or {}
        self.choices_base_url = choices_base_url
        self.errors: dict[str, ErrorList] = {}
        #: Field -> pydantic error types of the last ``validate`` (never input values).
        self.error_types: dict[str, list[str]] = {}
        self._fields: list[FormField] = []
        self._fieldset_specs: list[FieldsetSpec] = fieldsets or []
        self._form_layout: FormLayout | None = form_layout
        self._form_fields: list[str] = form_fields or []

    @staticmethod
    def _enum_choices(enum_cls: type[Enum]) -> list[ChoiceItem]:
        return [
            ChoiceItem(
                value=member.value,
                label=get_enum_label(member),
                selected=False,
            )
            for member in enum_cls
        ]

    @staticmethod
    def _literal_choices(annotation: Any, field: FieldInfo) -> list[ChoiceItem]:
        """Options for a ``Literal[...]`` of strings; a blank first when ``None`` is accepted."""
        choices = [ChoiceItem(value=m, label=m, selected=False) for m in get_args(annotation)]
        if _accepts_none(field):
            choices.insert(0, ChoiceItem(value="", label="", selected=False))
        return choices

    def _pick_widget(self, name: str, field: FieldInfo) -> HtmxWidget:  # noqa: PLR0911, PLR0912
        if name in self.widgets:
            return self.widgets[name]

        # --- classify_field auto-detection (requires SQLAlchemy) ---
        if _HAS_CLASSIFY and _classify_field is not None:
            from hyperadmin.core.choices import SelectFieldMeta  # noqa: PLC0415
            from hyperadmin.core.uploads import FileFieldMeta  # noqa: PLC0415

            raw_meta = _classify_field(field, self.model)
            if isinstance(raw_meta, FileFieldMeta):
                if raw_meta.is_image:
                    return ImagePreviewWidget()
                return FileInputWidget()
            if isinstance(raw_meta, SelectFieldMeta):
                meta = raw_meta
                choices_url = f"{self.choices_base_url}/{name}" if self.choices_base_url else ""
                if meta.choices_source == "enum":
                    # Extract enum type for choices
                    ann = _unwrap_optional(getattr(field, "annotation", None))
                    # Unwrap list[Enum]
                    if get_origin(ann) is list and get_args(ann):
                        ann = get_args(ann)[0]
                    enum_choices = (
                        self._enum_choices(ann)
                        if isinstance(ann, type) and issubclass(ann, Enum)
                        else []
                    )
                    if meta.multiple:
                        return MultiSelectWidget(choices=enum_choices)
                    return SelectWidget(choices=enum_choices)
                if meta.choices_source == "static" and meta.multiple:
                    return MultiSelectWidget()
                if meta.choices_source == "relation":
                    if meta.multiple:
                        return RelationMultiSelectWidget(
                            choices_url=choices_url,
                            preload=meta.preload,
                            dependent_on=meta.dependent_on,
                        )
                    return RelationSelectWidget(
                        choices_url=choices_url,
                        preload=meta.preload,
                        dependent_on=meta.dependent_on,
                    )

        # --- Legacy heuristics ---
        lower = name.lower()
        if lower in {"description", "text", "body", "content"}:
            return Textarea()

        ann = _unwrap_optional(getattr(field, "annotation", None))

        if ann is bool:
            return CheckboxInput()
        if ann is int:
            return NumberInput()
        if ann is float:
            return FloatInput()
        if _is_datetime_annotation(ann):
            return DateTimeInput()
        if ann is date:
            return DateInput()
        if isinstance(ann, type) and issubclass(ann, Enum):
            return SelectInput()
        if get_origin(ann) is Literal and all(isinstance(a, str) for a in get_args(ann)):
            return SelectWidget(choices=self._literal_choices(ann, field))
        if _is_json_annotation(ann):
            return JsonTextarea()
        if ann is bytes:
            return HexTextarea()
        return TextInput()

    @staticmethod
    def _is_auto_now_field(field: FieldInfo) -> bool:
        if isinstance(field, FieldInfo):
            # SQLModel keeps the column kwargs on the FieldInfo; schemas generated for plain
            # SQLAlchemy models carry the same hint in json_schema_extra.
            extra = field.json_schema_extra if isinstance(field.json_schema_extra, dict) else {}
            sa_column_kwargs = getattr(field, "sa_column_kwargs", None) or extra.get(
                "sa_column_kwargs"
            )
            if (
                sa_column_kwargs
                and isinstance(sa_column_kwargs, dict)
                and ("server_default" in sa_column_kwargs or "onupdate" in sa_column_kwargs)
            ):
                return True
            if is_auto_now_factory(field.default_factory):
                return True
        return False

    @property
    def auto_now_field_names(self) -> frozenset[str]:
        """Names of model fields hidden from the form because they stamp "now".

        An update must not write these: validation would fill them from their
        default factory and overwrite the stored timestamp.
        """
        return frozenset(
            name
            for name, field in schema_for(self.model).model_fields.items()
            if self._is_auto_now_field(field)
        )

    def _build_all_fields(self) -> dict[str, FormField]:
        """Build all eligible form fields as a name->FormField mapping."""
        field_map: dict[str, FormField] = {}
        for name, field in schema_for(self.model).model_fields.items():
            if self.include and name not in self.include:
                continue
            if name in self.exclude:
                continue
            if name == self.pk_attr and not self.pk_editable:
                continue
            if self._is_auto_now_field(field):
                continue
            widget = self._pick_widget(name, field)
            default_val = getattr(field, "default", None)
            if str(default_val) == "PydanticUndefined":
                default_val = None
            value = self.initial.get(name, default_val if default_val is not None else None)
            if isinstance(value, (set, frozenset)):
                # A MySQL SET column loads as a Python set; its text form is comma separated.
                value = ",".join(sorted(value))
            keeps_null = (
                isinstance(widget, CheckboxInput) and name in self.initial and value is None
            )
            if name in self.readonly:
                widget, keeps_null = ReadOnlyWidget(widget), False
            field_map[name] = FormField(
                name=name, model_field=field, widget=widget, value=value, keeps_null=keeps_null
            )
        return field_map

    @property
    def fields(self) -> list[FormField]:
        if self._fields:
            return self._fields

        field_map = self._build_all_fields()

        # If form_fields is specified, use that ordering (and only those fields)
        if self._form_fields:
            for name in self._form_fields:
                if name in field_map:
                    self._fields.append(field_map[name])
        else:
            # Default: model-definition order
            self._fields = list(field_map.values())

        return self._fields

    @property
    def fieldset_groups(self) -> list[FieldsetGroup]:
        """Return form fields grouped according to the configured fieldsets.

        If no fieldsets are configured, returns a single group containing all fields.
        Fields referenced in a fieldset spec but not present in the form are silently
        skipped. Fields not covered by any fieldset are collected into a trailing
        "Other fields" group.
        """
        all_fields = self.fields
        if not self._fieldset_specs:
            return [FieldsetGroup(name="", fields=all_fields, slug="")]

        field_map = {f.name: f for f in all_fields}
        claimed: set[str] = set()
        groups: list[FieldsetGroup] = []

        for spec in self._fieldset_specs:
            group_fields: list[FormField] = []
            for fname in spec.fields:
                if fname in field_map:
                    group_fields.append(field_map[fname])
                    claimed.add(fname)
            if group_fields:
                groups.append(
                    FieldsetGroup(
                        name=spec.name,
                        fields=group_fields,
                        collapsed=spec.collapsed,
                        description=spec.description,
                    )
                )

        # Collect unclaimed fields into a default group
        remaining = [f for f in all_fields if f.name not in claimed]
        if remaining:
            groups.append(FieldsetGroup(name="Other fields", fields=remaining))

        return groups

    def bind(self, data: dict[str, Any]) -> None:
        """Set each field's value from ``data`` (missing keys become ``None``)."""
        for f in self.fields:
            if not f.readonly:
                f.value = data.get(f.name)

    def _field_datetime_kind(self, form_field: FormField) -> DateTimeKind | None:
        """The datetime kind of a datetime-annotated field, else ``None``.

        The resolver (the adapter's column introspection) decides; its ``None``
        falls back to the annotation. A non-datetime field is never parsed here.
        """
        declared = annotation_datetime_kind(getattr(form_field.model_field, "annotation", None))
        if declared is None:
            return None
        kind = self.datetime_kind(form_field.name) if self.datetime_kind else None
        return kind or declared

    def _clean_datetimes(self, cleaned_data: dict[str, Any]) -> dict[str, ErrorList]:
        """Parse submitted datetime strings in place; return the fields that failed.

        Aware columns localise naive input in ``self.timezone`` and store UTC;
        naive columns keep the wall-clock value. A string naming the same second
        as the formatted initial value (browsers submit ``10:00`` for
        ``10:00:00``) keeps the original datetime, so an untouched field does
        not lose its sub-second precision on edit.
        """
        errors: dict[str, ErrorList] = {}
        for f in self.fields:
            raw = cleaned_data.get(f.name)
            if not isinstance(raw, str) or not raw.strip():
                continue
            kind = self._field_datetime_kind(f)
            if kind is None:
                continue
            original = self.initial.get(f.name)
            if isinstance(original, datetime) and _is_untouched_datetime(
                raw, original, self.timezone
            ):
                cleaned_data[f.name] = original
                continue
            try:
                cleaned_data[f.name] = parse_datetime_input(raw, kind=kind, tz=self.timezone)
            except ValueError:
                errors[f.name] = [_INVALID_DATETIME_MESSAGE]
        return errors

    def _clean_encoded(self, cleaned_data: dict[str, Any]) -> dict[str, tuple[ErrorList, str]]:
        """Parse the text of each encoded textarea in place; return the fields that failed.

        Each failure maps to its error list and its error type.
        """
        errors: dict[str, tuple[ErrorList, str]] = {}
        for f in self.fields:
            raw = cleaned_data.get(f.name)
            if not isinstance(f.widget, EncodedTextarea) or not isinstance(raw, str):
                continue
            if not raw.strip():
                continue
            try:
                cleaned_data[f.name] = f.widget.parse(raw)
            except ValueError:
                errors[f.name] = ([f.widget.error_message], f.widget.error_type)
        return errors

    def validate(self, data: dict[str, Any]) -> tuple[BaseModel | None, dict[str, ErrorList]]:
        """Validate submitted ``data`` against the model.

        Blank optional inputs become ``None`` and datetimes are parsed in the form's
        timezone first. Returns ``(instance, {})`` on success, or ``(None, errors)`` with
        the error list of each failing field (also stored on the fields for re-rendering).
        """
        cleaned_data = data.copy()
        for f in self.fields:
            if not f.required and cleaned_data.get(f.name) == "" and _accepts_none(f.model_field):
                cleaned_data[f.name] = None
        datetime_errors = self._clean_datetimes(cleaned_data)
        encoded_errors = self._clean_encoded(cleaned_data)

        instance: BaseModel | None = None
        errs: dict[str, ErrorList] = {}
        error_types: dict[str, list[str]] = {}
        try:
            instance = schema_for(self.model).model_validate(_FormData(cleaned_data, self.model))
        except ValidationError as e:
            for error in e.errors():
                loc = error["loc"][0]
                key = str(loc)
                errs.setdefault(key, []).append(friendly_error(error))
                error_types.setdefault(key, []).append(error["type"])
        # A datetime, JSON or hex text the form could not parse replaces pydantic's message.
        errs.update(datetime_errors)
        for name in datetime_errors:
            error_types[name] = ["datetime_parsing"]
        for name, (messages, error_type) in encoded_errors.items():
            errs[name] = messages
            error_types[name] = [error_type]
        self.error_types = error_types
        self.errors = errs
        if not errs:
            return instance, {}
        for f in self.fields:
            f.errors = errs.get(f.name)
        return None, errs

    @property
    def media(self) -> tuple[str, ...]:
        seen: set[str] = set()
        assets: list[str] = []
        for f in self.fields:
            for path in f.widget.static_list:
                if path not in seen:
                    seen.add(path)
                    assets.append(path)
        return tuple(assets)

    @property
    def layout_css_class(self) -> str:
        """Return the CSS class for the form layout.

        Returns ``ha-form-grid-2`` for two-column layout, empty string for single.
        """
        from hyperadmin.core.layouts import FormLayout  # noqa: PLC0415

        if self._form_layout == FormLayout.TWO_COLUMN:
            return "ha-form-grid-2"
        return ""


@dataclass(slots=True)
class InlineFormRow:
    """A single row within an inline formset.

    Attributes:
        index: The row index (0-based) within the formset.
        fields: The form fields for this row.
        pk: The primary key of an existing inline record, or ``None`` for new rows.
            A submitted key the inline model's codec rejects is kept raw.
        delete: Whether this row is marked for deletion.
        pk_errors: Errors for a submitted key the codec rejected.
    """

    index: int
    fields: list[FormField]
    pk: Any = None
    delete: bool = False
    pk_errors: ErrorList | None = None

    @property
    def has_errors(self) -> bool:
        """Whether the row's key or any of its fields carries a validation error."""
        return bool(self.pk_errors) or any(field.errors for field in self.fields)


@dataclass
class InlineFormset:
    """Manages a set of inline model rows for a parent form.

    Provides methods to build empty rows, populate from existing data,
    validate submitted data, and extract structured results.

    ``pk`` is the *inline* model's primary-key codec (from its adapter). Every
    submitted ``<prefix>-<i>-pk`` is parsed through it; a value it rejects is a
    row error. A parsed key is still only a claim: the adapter's ownership
    check rejects any key that is not an existing child of the parent.
    """

    spec: InlineModelSpec
    rows: list[InlineFormRow] = dc_field(default_factory=list)
    errors: dict[int, dict[str, ErrorList]] = dc_field(default_factory=dict)
    add_row_url: str = ""
    pk: PrimaryKeyInfo = DEFAULT_PK
    #: Stored values of the existing child rows by key, for read-only fields.
    stored: dict[Any, dict[str, Any]] = dc_field(default_factory=dict)

    @property
    def prefix(self) -> str:
        """Return the form field name prefix for this inline."""
        return self.spec.model_name

    @property
    def display_fields(self) -> list[str]:
        """Return field names shown in each row."""
        fields = self.spec.get_display_fields(pk_attr=self.pk.attr)
        if not self.spec.readonly_fields:
            return fields
        # A sensitive read-only field has nothing to show and nothing to enter.
        hidden = self.sensitive_fields.intersection(self.spec.readonly_fields)
        return [name for name in fields if name not in hidden]

    @property
    def sensitive_fields(self) -> set[str]:
        """Sensitive fields of the inline model (write-only: never rendered with a value)."""
        return effective_sensitive_field_names(self.spec.model)

    @property
    def field_labels(self) -> list[str]:
        """Return human-readable labels for each display field."""
        model_fields = schema_for(self.spec.model).model_fields
        labels = []
        for name in self.display_fields:
            fi = model_fields.get(name)
            title = getattr(fi, "title", None) if fi else None
            labels.append(title or name.replace("_", " ").capitalize())
        return labels

    @property
    def title(self) -> str:
        return self.spec.title

    @property
    def max_num(self) -> int:
        return self.spec.max_num

    def _build_row(
        self, index: int, values: dict[str, Any] | None = None, pk: Any = None
    ) -> InlineFormRow:
        """Build a single ``InlineFormRow`` for the given index."""
        model_fields = schema_for(self.spec.model).model_fields
        vals = values or {}
        sensitive = self.sensitive_fields
        fields: list[FormField] = []
        for name in self.display_fields:
            fi = model_fields.get(name)
            if fi is None:
                continue
            widget = _pick_inline_widget(name, fi)
            # Sensitive values are write-only: an empty input keeps the stored value.
            value = None if name in sensitive else vals.get(name)
            if name in self.spec.readonly_fields:
                if name not in vals:
                    value = fi.get_default(call_default_factory=False)
                    value = None if value is PydanticUndefined else value
                widget = ReadOnlyWidget(widget)
            fields.append(FormField(name=name, model_field=fi, widget=widget, value=value))
        return InlineFormRow(index=index, fields=fields, pk=pk)

    def build_empty_rows(self, count: int | None = None) -> None:
        """Populate ``self.rows`` with empty rows.

        Args:
            count: Number of empty rows. Defaults to ``spec.extra``.
        """
        n = count if count is not None else self.spec.extra
        start = len(self.rows)
        for i in range(n):
            self.rows.append(self._build_row(start + i))

    def populate_from_instances(self, instances: list[Any]) -> None:
        """Populate rows from existing related model instances."""
        self.rows = []
        for i, inst in enumerate(instances):
            vals = dump_instance(inst)
            pk = self.pk.value_of(inst)
            self.rows.append(self._build_row(i, values=vals, pk=pk))
        # Add extra empty rows
        self.build_empty_rows()

    def extract_submitted_data(self, form_data: Any) -> list[dict[str, Any]]:
        """Parse submitted form data into a list of row dicts.

        Form fields are named ``{prefix}-{index}-{field_name}``.
        Returns only rows that have at least one non-empty value and are not
        marked for deletion.
        """
        prefix = self.prefix
        results: list[dict[str, Any]] = []
        # Discover max index present in form data
        max_index = -1
        for key in form_data:
            if key.startswith(f"{prefix}-") and key.count("-") >= 2:
                parts = key.split("-", 2)
                try:
                    idx = int(parts[1])
                    max_index = max(max_index, idx)
                except (ValueError, IndexError):
                    pass

        for i in range(max_index + 1):
            # Check deletion flag
            delete_key = f"{prefix}-{i}-DELETE"
            if form_data.get(delete_key):
                # Collect pk for deletion
                pk_key = f"{prefix}-{i}-pk"
                pk_val = form_data.get(pk_key)
                if pk_val is not None:
                    results.append({"_delete": True, **self._submitted_pk(pk_val)})
                continue

            row_data: dict[str, Any] = {}
            pk_key = f"{prefix}-{i}-pk"
            pk_val = form_data.get(pk_key)
            if pk_val is not None:
                row_data.update(self._submitted_pk(pk_val))

            has_data = False
            for field_name in self.display_fields:
                if field_name in self.spec.readonly_fields:
                    continue
                key = f"{prefix}-{i}-{field_name}"
                val = form_data.get(key, "")
                row_data[field_name] = val
                if val not in ("", None):
                    has_data = True

            if has_data:
                results.append(row_data)

        return results

    def validate_rows(
        self,
        rows_data: list[dict[str, Any]],
        parent_pk: Any = None,
    ) -> tuple[list[dict[str, Any]], dict[int, dict[str, ErrorList]]]:
        """Validate each row's data against the inline model.

        Returns:
            A tuple of (valid_rows, errors_by_index).
            Each valid row is a dict ready for adapter.create/update.
        """
        valid: list[dict[str, Any]] = []
        errors: dict[int, dict[str, ErrorList]] = {}

        for i, row in enumerate(rows_data):
            if "_pk_invalid" in row:
                errors[i] = {"pk": [_INVALID_PK_MESSAGE]}
                continue
            if row.get("_delete"):
                valid.append(row)
                continue

            # Build full data dict including FK
            readonly = self.spec.readonly_fields
            data = {k: v for k, v in row.items() if not k.startswith("_") and k not in readonly}
            # An existing row validates with its stored read-only values.
            stored = self.stored.get(row.get("_pk"), {})
            data.update({k: stored[k] for k in readonly if k in stored})
            if parent_pk is not None:
                data[self.spec.fk_field] = parent_pk
            else:
                fk_info = schema_for(self.spec.model).model_fields.get(self.spec.fk_field)
                if fk_info is not None and fk_info.is_required():
                    data.setdefault(self.spec.fk_field, _placeholder_key(fk_info.annotation))

            # Clean empty strings to None for optional fields
            model_fields = schema_for(self.spec.model).model_fields
            for field_name, val in list(data.items()):
                fi = model_fields.get(field_name)
                if fi and not fi.is_required() and val == "":
                    data[field_name] = None

            try:
                instance = schema_for(self.spec.model).model_validate(
                    _FormData(data, self.spec.model)
                )
                # Read-only values are never written.
                result = instance.model_dump(exclude=set(readonly))
                if "_pk" in row:
                    result["_pk"] = row["_pk"]
                valid.append(result)
            except ValidationError as e:
                row_errors: dict[str, ErrorList] = {}
                for error in e.errors():
                    loc = str(error["loc"][0])
                    row_errors.setdefault(loc, []).append(friendly_error(error))
                errors[i] = row_errors

        self.errors = errors
        return valid, errors

    def rebuild_from_submitted(self, form_data: Any) -> None:
        """Rebuild rows from submitted form data for re-rendering on validation errors."""
        prefix = self.prefix
        max_index = -1
        for key in form_data:
            if key.startswith(f"{prefix}-") and key.count("-") >= 2:
                parts = key.split("-", 2)
                try:
                    idx = int(parts[1])
                    max_index = max(max_index, idx)
                except (ValueError, IndexError):
                    pass

        self.rows = []
        for i in range(max_index + 1):
            vals: dict[str, Any] = {}
            for field_name in self.display_fields:
                key = f"{prefix}-{i}-{field_name}"
                vals[field_name] = form_data.get(key, "")

            pk_key = f"{prefix}-{i}-pk"
            pk_val = form_data.get(pk_key)
            pk_info = self._submitted_pk(pk_val) if pk_val is not None else {}
            pk = pk_info.get("_pk", pk_info.get("_pk_invalid"))
            for name in self.spec.readonly_fields:
                vals.pop(name, None)
                if name in self.stored.get(pk_info.get("_pk"), {}):
                    vals[name] = self.stored[pk_info["_pk"]][name]

            row = self._build_row(i, values=vals, pk=pk)
            if "_pk_invalid" in pk_info:
                row.pk_errors = [_INVALID_PK_MESSAGE]

            # Apply field-level errors
            if i in self.errors:
                for field in row.fields:
                    field.errors = self.errors.get(i, {}).get(field.name)

            delete_key = f"{prefix}-{i}-DELETE"
            row.delete = bool(form_data.get(delete_key))

            self.rows.append(row)

    def _submitted_pk(self, raw: Any) -> dict[str, Any]:
        """Parse a submitted ``<prefix>-<i>-pk`` with the inline model's codec.

        Returns ``{"_pk": <typed key>}``, or ``{"_pk_invalid": <raw str>}`` when
        the codec rejects it (e.g. ``"zzz"`` for a UUID key). A ``str`` key keeps
        its exact text, so ``"007"`` is never turned into ``7``.
        """
        try:
            return {"_pk": self.pk.parse(raw)}
        except InvalidPrimaryKey:
            return {"_pk_invalid": str(raw)}


def _pick_inline_widget(name: str, field_info: FieldInfo) -> HtmxWidget:
    """Pick a simple widget for an inline field (no relation support yet)."""
    ann = _unwrap_optional(getattr(field_info, "annotation", None))

    if ann is bool:
        return CheckboxInput()
    if ann is int:
        return NumberInput()
    if ann is float:
        return FloatInput()
    if _is_datetime_annotation(ann):
        return DateTimeInput()
    if isinstance(ann, type) and issubclass(ann, Enum):
        return SelectInput()

    lower = name.lower()
    if lower in {"description", "text", "body", "content"}:
        return Textarea()
    return TextInput()
