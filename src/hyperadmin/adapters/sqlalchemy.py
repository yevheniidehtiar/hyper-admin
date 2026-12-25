import builtins
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import selectinload
from sqlmodel import SQLModel

from hyperadmin.adapters._columns import read_column_values, sort_clauses
from hyperadmin.adapters._estimate import estimate_table_rows
from hyperadmin.adapters._occ import claim_version
from hyperadmin.adapters._relation_loading import relation_load_options
from hyperadmin.adapters._search import contains_clause, detect_search_columns
from hyperadmin.adapters._search_page import matches_first_applies, matches_first_page
from hyperadmin.adapters.filtering import build_clauses
from hyperadmin.adapters.introspection import coerce_column_value, introspect_primary_key
from hyperadmin.adapters.introspection import datetime_kind as _introspect_datetime_kind
from hyperadmin.core.adapters import (
    BaseAdapter,
    SessionFactory,
    run_save_hook,
    scoped_queryset_filters,
)
from hyperadmin.core.choices import ChoiceItem
from hyperadmin.core.display import get_display_name
from hyperadmin.core.filtering import FilterCondition, normalize_filters
from hyperadmin.core.inlines import InlineModelSpec
from hyperadmin.core.primary_key import InvalidPrimaryKey
from hyperadmin.core.schema import schema_for
from hyperadmin.core.sensitive import effective_sensitive_field_names

if TYPE_CHECKING:
    from hyperadmin.core.timezones import DateTimeKind

_MAX_CHOICES_LIMIT = 200


class SQLAlchemyAdapter(BaseAdapter):
    """Data adapter for plain SQLAlchemy declarative models (async engine or session factory).

    Cursor (keyset) pagination is not implemented here: a list request with a cursor is served
    as a page-numbered ``OFFSET`` page and emits
    :class:`~hyperadmin.core.adapters.KeysetFallbackWarning`. Only
    :class:`~hyperadmin.adapters.sqlmodel.SQLModelAdapter` pages by keyset.
    """

    def __init__(
        self,
        model: type[SQLModel],
        engine: AsyncEngine | None = None,
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(model=model, engine=engine, session_factory=session_factory)
        self.inspector = inspect(model)
        if self.inspector is None:
            raise ValueError("Could not inspect model. Is it a valid SQLAlchemy model?")
        self.pk = introspect_primary_key(model)

    def datetime_kind(self, field: str) -> "DateTimeKind | None":
        """Return the column-introspected datetime kind for ``field``.

        Overrides :meth:`BaseAdapter.datetime_kind` (annotation-only) with the
        full rule set in :func:`hyperadmin.adapters.introspection.datetime_kind`,
        which also inspects the mapped column type.
        """
        try:
            return _introspect_datetime_kind(self.model, field)
        except KeyError:
            return None

    async def get(self, pk: Any, *, load_relations: builtins.list[str] | None = None) -> Any:
        """Retrieve an object by primary key, applying any ``get_queryset`` filters.

        Filters returned by :meth:`get_queryset` are ANDed with the primary-key
        predicate so excluded rows resolve to ``None`` (not raised). ``pk`` that
        does not parse as this model's key type also resolves to ``None``.

        ``load_relations`` names relations to eager-load with ``selectinload``; ``None``
        and ``[]`` load none, and an unknown name raises :class:`ValueError`.

        Raises:
            NotImplementedError: For a composite primary key.
        """
        try:
            parsed_pk = self.pk.parse(pk)
        except InvalidPrimaryKey:
            return None
        queryset_filters = self._resolve_queryset_filters()
        options = relation_load_options(self.model, load_relations) if load_relations else []
        async with self._session() as session:
            if not queryset_filters and not options:
                return await session.get(self.model, parsed_pk)
            pk_col = getattr(self.model, self.pk.attr)
            conditions = [pk_col == parsed_pk]
            for key, value in queryset_filters.items():
                conditions.append(getattr(self.model, key) == value)
            query = select(self.model).where(and_(*conditions)).options(*options)
            result = await session.execute(query)
            return result.unique().scalar_one_or_none()

    async def list(
        self,
        page: int = 1,
        page_size: int = 10,
        search: str | None = None,
        filters: Mapping[str, Any] | Sequence[FilterCondition] | None = None,
        order_by: str | None = None,
        search_fields: list[str] | None = None,
        load_relations: builtins.list[str] | None = None,
    ) -> tuple[list[Any], int]:
        """Retrieve a paginated, filtered, searched and ordered list of objects.

        ``load_relations`` names the relations to eager-load with ``selectinload``;
        ``None`` and ``[]`` load none, and an unknown name raises :class:`ValueError`.

        ``filters`` accepts either the legacy ``{column: value}`` equality
        mapping or a ``Sequence[FilterCondition]``; both are resolved through
        :func:`hyperadmin.core.filtering.normalize_filters` and compiled to
        clauses via :mod:`hyperadmin.adapters.filtering`, shared with
        :class:`~hyperadmin.adapters.sqlmodel.SQLModelAdapter`.
        """
        queryset_filters = self._resolve_queryset_filters()
        where_conditions = [
            getattr(self.model, key) == value for key, value in queryset_filters.items()
        ]
        where_conditions.extend(build_clauses(self.model, normalize_filters(filters)))

        if search and self.inspector:
            # An explicit empty list disables search; None falls back to detection.
            fields_to_search = (
                search_fields
                if search_fields is not None
                else detect_search_columns(self.model, self.inspector)
            )
            search_clauses = [
                contains_clause(getattr(self.model, name), search)
                for name in fields_to_search
                if getattr(self.model, name, None) is not None
            ]
            if search_clauses:
                where_conditions.append(or_(*search_clauses))

        scoped = select(self.model)
        if where_conditions:
            scoped = scoped.where(and_(*where_conditions))
        options = relation_load_options(self.model, load_relations) if load_relations else []
        items_query = scoped.options(*options)

        count_query = select(func.count()).select_from(self.model)
        if where_conditions:
            count_query = count_query.where(and_(*where_conditions))

        if order_by:
            clauses = sort_clauses(
                self.model, self.sort_expressions, order_by, pk_attr=self.pk.attr
            )
            items_query = items_query.order_by(*clauses)

        offset = (page - 1) * page_size

        async with self._session() as session:

            async def compute_total() -> int:
                return (await session.execute(count_query)).scalar_one()

            total_count = await self._cached_count(
                compute_total,
                filters=normalize_filters(filters),
                search=search,
                search_fields=search_fields,
                queryset_filters=queryset_filters,
            )

            column_sort = order_by
            if column_sort and column_sort.lstrip("-") in self.sort_expressions:
                column_sort = None  # matches-first paging sorts by model columns only
            if column_sort and await matches_first_applies(
                session, search=search, total=total_count, composite=self.pk.composite
            ):
                paginated_items_query = matches_first_page(
                    scoped,
                    self.model,
                    pk_attr=self.pk.attr,
                    order_by=column_sort,
                    offset=offset,
                    limit=page_size,
                ).options(*options)
            else:
                paginated_items_query = items_query.offset(offset).limit(page_size)

            items_result = await session.execute(paginated_items_query)
            items = items_result.unique().scalars().all()

            return list(items), total_count

    async def column_values(
        self, pks: Sequence[Any], expressions: Mapping[str, Any]
    ) -> dict[Any, dict[str, Any]]:
        """``{pk: {column: value}}`` of ``expressions`` for the rows in ``pks``, in one query."""
        async with self._session() as session:
            return await read_column_values(
                session, self.model, pks, expressions, pk_attr=self.pk.attr
            )

    async def estimate_row_count(self) -> int:
        """Approximate whole-table row count; see :func:`estimate_table_rows`."""
        async with self._session() as session:
            rows, self.estimates_row_count = await estimate_table_rows(
                session, self.model.__table__
            )
        return rows

    async def create(self, data: dict[str, Any]) -> Any:
        # SQLModel validates through its own class; plain mapped classes take the data as is
        # (the form already validated it against the generated schema).
        db_obj = (
            schema_for(self.model).model_validate(data)
            if issubclass(self.model, SQLModel)
            else self.model(**data)
        )
        await run_save_hook(db_obj, "before_save")
        async with self._session() as session:
            session.add(db_obj)
            await session.commit()
            await self.invalidate_count_cache()
            await session.refresh(db_obj)
        await run_save_hook(db_obj, "after_save")
        return db_obj

    async def update(
        self, pk: Any, data: dict[str, Any], *, expected_version: Any | None = None
    ) -> Any:
        """Update an existing object.

        Primary-key attributes in ``data`` are dropped before assignment, so the
        key is always immutable through this method.

        Raises:
            InvalidPrimaryKey: If ``pk`` does not parse as this model's key type.
            NotImplementedError: For a composite primary key.
            StaleRecordError: ``expected_version`` no longer matches the stored row.
        """
        parsed_pk = self.pk.parse(pk)
        data = {key: value for key, value in data.items() if key not in self.pk.attrs}
        async with self._session() as session:
            if expected_version is not None and self.version_field:
                # Raises StaleRecordError before any other column is written.
                db_obj = await claim_version(
                    session,
                    self.model,
                    self.pk.attr,
                    parsed_pk,
                    self.version_field,
                    expected_version,
                )
                data = {k: v for k, v in data.items() if k != self.version_field}
            else:
                db_obj = await session.get(self.model, parsed_pk)
            if db_obj:
                for key, value in data.items():
                    setattr(db_obj, key, value)
                await run_save_hook(db_obj, "before_save")
                session.add(db_obj)
                await session.commit()
                await self.invalidate_count_cache()
                await session.refresh(db_obj)
                await run_save_hook(db_obj, "after_save")
            return db_obj

    async def delete(self, pk: Any) -> None:
        """Delete an object by primary key.

        Raises:
            InvalidPrimaryKey: If ``pk`` does not parse as this model's key type.
            NotImplementedError: For a composite primary key.
        """
        parsed_pk = self.pk.parse(pk)
        async with self._session() as session:
            db_obj = await session.get(self.model, parsed_pk)
            if db_obj:
                await session.delete(db_obj)
                await session.commit()
                await self.invalidate_count_cache()

    async def get_related(self, pk: Any, field: str) -> builtins.list[Any]:
        """Retrieve related objects for a given object and field.

        Returns ``[]`` if not found, or if ``pk`` does not parse as this
        model's key type.

        Raises:
            NotImplementedError: For a composite primary key.
        """
        if not self.inspector or not hasattr(self.model, field):
            return []
        try:
            parsed_pk = self.pk.parse(pk)
        except InvalidPrimaryKey:
            return []
        queryset_filters = self._resolve_queryset_filters()
        async with self._session() as session:
            query = (
                select(self.model)
                .where(getattr(self.model, self.pk.attr) == parsed_pk)
                .options(selectinload(getattr(self.model, field)))
            )
            for key, value in queryset_filters.items():
                query = query.where(getattr(self.model, key) == value)
            result = await session.execute(query)
            db_obj = result.unique().scalar_one_or_none()

            if not db_obj:
                return []

            try:
                related = getattr(db_obj, field)
                if related is None:
                    return []
                if isinstance(related, list):
                    return list(related)
                return [related]
            except AttributeError:
                return []

    async def get_schema(self) -> dict[str, Any]:
        return self.model.model_json_schema()

    async def get_choices(
        self,
        field: str,
        q: str = "",
        limit: int = 50,
        offset: int = 0,
        label_fn: Callable[[Any], str] | None = None,
        **filters: Any,
    ) -> builtins.list[ChoiceItem]:
        """Return paginated, searchable choices for a relation field.

        Performs a single SELECT on the related model — no N+1.
        """
        if limit > _MAX_CHOICES_LIMIT:
            raise ValueError(f"limit {limit} exceeds maximum of {_MAX_CHOICES_LIMIT}")

        if not self.inspector:
            return []

        target_model = None
        for rel in self.inspector.relationships:
            if rel.key == field:
                target_model = rel.mapper.class_
                break

        if target_model is None:
            return []

        target_inspector = inspect(target_model)
        if target_inspector is None:  # Optional in SQLAlchemy < 2.0.2x type stubs
            return []
        target_pk = introspect_primary_key(target_model)
        async with self._session() as session:
            query = select(target_model)

            if q:
                # Never match on sensitive columns (q would be a substring oracle).
                str_cols = [
                    getattr(target_model, name)
                    for name in detect_search_columns(target_model, target_inspector)
                ]
                if str_cols:
                    query = query.where(or_(*[contains_clause(c, q) for c in str_cols[:3]]))

            # Row scoping of the target model's admin (tenant / RLS) always applies.
            for key, value in scoped_queryset_filters(target_model).items():
                query = query.where(getattr(target_model, key) == value)

            # Cascade filters: the view forwards only keys declared by the widget.
            target_sensitive = effective_sensitive_field_names(target_model)
            for key, value in filters.items():
                if hasattr(target_model, key) and key not in target_sensitive:
                    try:
                        coerced = coerce_column_value(target_inspector, key, value)
                    except ValueError:
                        # An unparseable cascade value (e.g. '' or 'garbage' for a
                        # UUID FK) matches no row rather than raising a 500 — '' is
                        # what a dependent select sends while its parent is blank.
                        return []
                    query = query.where(getattr(target_model, key) == coerced)

            query = query.offset(offset).limit(limit)
            result = await session.execute(query)
            items = result.unique().scalars().all()

        return [
            ChoiceItem(
                # The target's own key codec, not a hardcoded "id": canonical for
                # any key kind (UUIDs become lowercase, hyphenated strings).
                value=target_pk.to_str(target_pk.value_of(item)),
                # Never str(item): SQLModel's default __str__ prints every column.
                label=label_fn(item) if label_fn else get_display_name(item),
                selected=False,
            )
            for item in items
        ]

    async def save_inline_rows(
        self,
        spec: InlineModelSpec,
        rows: builtins.list[dict[str, Any]],
        parent_pk: Any,
    ) -> None:
        """Persist validated inline rows — create, update, or delete as needed.

        Args:
            spec: The ``InlineModelSpec`` describing the related model and FK field.
            rows: Validated row dicts, each optionally containing ``_pk`` (for
                update/delete) and ``_delete`` (for deletion).
            parent_pk: The primary key of the parent object to associate new rows with.

        Raises:
            InlineRowNotOwnedError: Before any write, when a submitted ``_pk`` is not an
                existing child of ``parent_pk``.
        """
        await self.ensure_inline_rows_owned(spec, rows, parent_pk)
        inline_adapter = self.for_model(spec.model)
        for row in rows:
            row_pk = row.get("_pk")
            if row.get("_delete") and row_pk is not None:
                await inline_adapter.delete(pk=row_pk)
            elif row_pk is not None:
                # Keys are immutable and the row stays attached to its parent;
                # inline_adapter.update() drops any pk attrs from row_data itself.
                row_data = {
                    k: v for k, v in row.items() if k not in ("_pk", "_delete", spec.fk_field)
                }
                await inline_adapter.update(pk=row_pk, data=row_data)
            elif not row.get("_delete"):
                row_data = {k: v for k, v in row.items() if k not in ("_pk", "_delete")}
                row_data[spec.fk_field] = parent_pk
                await inline_adapter.create(data=row_data)

    async def inline_child_pks(self, spec: InlineModelSpec, parent_pk: Any) -> set[Any]:
        """Return the primary keys of ``spec.model`` rows owned by ``parent_pk``."""
        pk_col = inspect(spec.model).primary_key[0]
        async with self._session() as session:
            result = await session.execute(
                select(pk_col).where(getattr(spec.model, spec.fk_field) == parent_pk)
            )
            return set(result.scalars().all())
