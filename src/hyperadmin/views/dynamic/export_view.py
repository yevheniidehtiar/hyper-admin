"""``GET {prefix}/export``: the current list as CSV, XLSX or JSON, streamed (st-io-01).

The export repeats the list's own pipeline: the same filters
(``_list_filters``), search fields, sort whitelist (``_list_order``) and
``get_queryset`` row scoping, so the file holds exactly the rows the list
shows on all its pages. Rows are read in keyset batches through
``adapter.iter_batches`` and written as they arrive; nothing holds the whole
table, and the file stops at ``AdminOptions.export_max_rows``.
"""

from collections.abc import AsyncGenerator, AsyncIterator
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Query, Request
from markupsafe import Markup
from starlette.responses import StreamingResponse

from hyperadmin.core.filtering import FilterCondition
from hyperadmin.exports import ExportWriter, writer_for
from hyperadmin.views.dynamic.helpers import _request_scoped
from hyperadmin.views.dynamic.list_view import ListViewMixin

#: Rows read per query. Small enough to keep memory flat, large enough to keep round trips few.
EXPORT_BATCH_SIZE = 500


def _plain(value: Any) -> Any:
    """``value`` as a file holds it: a computed column's ``Markup`` loses its tags."""
    return str(value.striptags()) if isinstance(value, Markup) else value


class ExportViewMixin(ListViewMixin):
    """The list export endpoint."""

    @_request_scoped
    async def export_view(
        self,
        request: Request,
        fmt: str = Query("csv", alias="format"),
        search: str = Query(""),
        sort_by: str = Query(None),
        sort_direction: str = Query("asc", pattern="^(asc|desc)$"),
    ) -> StreamingResponse:
        """Stream the list, as the same querystring shows it, in ``?format=``.

        Needs ``view_<model>`` and ``export_<model>`` (403 otherwise); an unknown or
        unavailable format is a 404. With an ``object_permission_checker`` each row
        is checked for ``view`` and left out when it fails.
        """
        await self._check_permission(request, "view")
        await self._check_permission(request, "export")
        if fmt not in self._export_formats():
            raise HTTPException(status_code=404, detail="Unsupported export format")
        if (
            getattr(self.options, "object_permission_checker", None) is not None
            and getattr(request.state, "user", None) is None
        ):
            raise HTTPException(status_code=403, detail="Authentication required")
        conditions = self._list_filters(request).conditions
        _sort_by, _direction, order_by = self._list_order(sort_by, sort_direction)
        columns = self._export_columns()
        writer = writer_for(fmt, columns, title=self._verbose_labels()["verbose_name_plural"])
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        filename = f"{self._model_name_lower}-{stamp}.{writer.extension}"
        body = self._export_stream(
            request, writer, columns, search=search, filters=conditions, order_by=order_by
        )
        return StreamingResponse(
            body,
            media_type=writer.media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def _export_stream(
        self,
        request: Request,
        writer: ExportWriter,
        columns: list[str],
        *,
        search: str,
        filters: list[FilterCondition],
        order_by: str,
    ) -> AsyncIterator[bytes]:
        """The file's bytes: header, one chunk per batch of rows, then the writer's tail.

        The response body runs after the handler has returned, so each batch is read
        and turned into cells inside the request's own queryset and sensitive-field
        scope, entered per batch so no scope is held open across a ``yield``.
        """
        yield writer.begin()
        batches: AsyncGenerator[list[Any], None] = self.adapter.iter_batches(  # type: ignore[assignment]
            search=search or None,
            filters=filters,
            order_by=order_by,
            search_fields=self.search_fields,
            batch_size=EXPORT_BATCH_SIZE,
            limit=self.options.export_max_rows,
            **self._list_load_kwargs(columns),
        )
        file_fields = self._get_file_fields()
        try:
            while True:
                with self._request_queryset_filter(request):
                    batch = await anext(batches, None)
                    if batch is None:
                        break
                    items = await self._exportable(request, batch)
                    values = await self._expression_values(items)
                    rows = [
                        [_plain(self._column_value(item, c, file_fields, values)) for c in columns]
                        for item in items
                    ]
                yield writer.write(rows)
        finally:
            await batches.aclose()
        for chunk in writer.finish():
            yield chunk

    async def _exportable(self, request: Request, items: list[Any]) -> list[Any]:
        """``items`` the object-permission checker lets this user view (all without one)."""
        checker = getattr(self.options, "object_permission_checker", None)
        if checker is None:
            return items
        user = request.state.user
        return [item for item in items if await checker.has_object_permission(user, item, "view")]
