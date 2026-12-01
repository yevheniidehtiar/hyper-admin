"""Who may export a list, which formats and columns, and the list page's Export menu (st-io-01)."""

from typing import Any
from urllib.parse import urlencode

from fastapi import Request

from hyperadmin.exports import available_formats
from hyperadmin.views.dynamic.base import DynamicModelViewBase

#: Querystring keys that page the list; an export always starts at the first row.
EXPORT_IGNORED_KEYS = frozenset({"page", "page_size", "cursor", "view", "format"})


def export_query(request: Request) -> str:
    """The list's querystring without its paging keys: what an export of this list repeats."""
    pairs = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key not in EXPORT_IGNORED_KEYS
    ]
    return urlencode(pairs)


class ExportMenuMixin(DynamicModelViewBase):
    """The export rules the list page and the export endpoint share."""

    def _export_formats(self) -> list[str]:
        """``options.export_formats`` this install can write (XLSX needs ``openpyxl``)."""
        available = available_formats()
        return [f for f in getattr(self.options, "export_formats", ()) if f in available]

    def _export_columns(self) -> list[str]:
        """``options.export_fields`` (else the list's columns), sensitive fields left out.

        A dotted column is dropped when its first hop is sensitive; deeper sensitive
        hops read as empty (see ``_follow_accessor``).
        """
        fields = getattr(self.options, "export_fields", None)
        columns = list(self.column_list if fields is None else fields)
        sensitive = self._sensitive_fields
        return [c for c in columns if c.split(".", 1)[0] not in sensitive]

    async def _user_can_export(self, request: Request) -> bool:
        """Whether this user may export: a format is on and they hold ``export_<model>``."""
        return bool(self._export_formats()) and await self._has_permission(
            request, f"export_{self._model_name_lower}"
        )

    async def _export_menu(
        self, request: Request, pagination: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The Export menu's context, or ``None`` when this user may not export.

        ``query`` is the list's own querystring (search, filters, sort), so the file
        holds what the list shows. ``total`` is the list's row count (``None`` for a
        keyset list, which never counts); the menu warns when it exceeds ``max_rows``.
        """
        if not await self._user_can_export(request):
            return None
        return {
            "formats": self._export_formats(),
            "query": export_query(request),
            "max_rows": self.options.export_max_rows,
            "total": pagination.get("total_items"),
        }
