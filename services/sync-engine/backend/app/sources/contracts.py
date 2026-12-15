"""Runtime source reader contracts."""
from __future__ import annotations

from typing import Any, Iterator, Protocol


class SourceReader(Protocol):
    candidate_cursor: dict[str, Any]

    def iter_rows(
        self,
        *,
        project_id: int,
        datasource_id: int,
        table_name: str,
        storage: str,
        after_row_index: int,
        batch_size: int,
        include_deleted: bool = False,
    ) -> Iterator[dict[str, Any]]: ...


__all__ = ["SourceReader"]
