"""The streaming writer contract every export format implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, ClassVar

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence


class ExportWriter(ABC):
    """Writes one table as bytes, a batch of rows at a time.

    The caller sends :meth:`begin`, then :meth:`write` for each batch, then every
    chunk of :meth:`finish`. A writer keeps no more than one batch in memory,
    except :class:`~hyperadmin.exports.xlsx.XlsxWriter`, which spools to a
    temporary file.

    Args:
        columns: The header: one name per cell of every row.
        title: A human name for the table (the XLSX sheet title).
    """

    #: ``Content-Type`` of the file.
    media_type: ClassVar[str]
    #: File-name extension, without the dot.
    extension: ClassVar[str]

    def __init__(self, columns: Sequence[str], *, title: str = "Export") -> None:
        self.columns = list(columns)
        self.title = title

    @abstractmethod
    def begin(self) -> bytes:
        """The bytes before the first row (the header)."""

    @abstractmethod
    def write(self, rows: Iterable[Sequence[Any]]) -> bytes:
        """The bytes of one batch of rows (each row has one value per column)."""

    @abstractmethod
    def finish(self) -> Iterator[bytes]:
        """The bytes after the last row."""
