"""Revision-bound metadata and writer for optional columnar snapshots."""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import Any, Iterable, Mapping


@dataclass(frozen=True)
class ColumnarSnapshotRef:
    datasource_id: int
    source_revision: str
    table_name: str
    snapshot_path: str
    schema_digest: str
    row_count: int
    storage_format: str = "parquet"


async def write_columnar_snapshot(
    rows: Iterable[Mapping[str, Any]],
    *,
    root: str | Path,
    datasource_id: int,
    source_revision: str,
    table_name: str,
    schema_digest: str,
    batch_size: int = 10_000,
) -> ColumnarSnapshotRef:
    """Write a revision-bound Parquet snapshot with bounded batch memory."""

    return await asyncio.to_thread(
        _write_columnar_snapshot_sync,
        rows,
        root=Path(root),
        datasource_id=int(datasource_id),
        source_revision=str(source_revision),
        table_name=str(table_name),
        schema_digest=str(schema_digest),
        batch_size=max(1, min(int(batch_size), 100_000)),
    )


def _write_columnar_snapshot_sync(
    rows: Iterable[Mapping[str, Any]],
    *,
    root: Path,
    datasource_id: int,
    source_revision: str,
    table_name: str,
    schema_digest: str,
    batch_size: int,
) -> ColumnarSnapshotRef:
    import pyarrow as pa
    import pyarrow.parquet as pq

    safe_revision = _safe_path_token(source_revision)
    safe_table = _safe_path_token(table_name)
    target_dir = (root / "quality-snapshots" / str(datasource_id) / safe_revision).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target = (target_dir / f"{safe_table}.parquet").resolve()
    if target_dir not in target.parents:
        raise ValueError("columnar snapshot path escaped its root")
    if target.exists():
        row_count = int(pq.ParquetFile(target).metadata.num_rows)
        return ColumnarSnapshotRef(
            datasource_id=datasource_id,
            source_revision=source_revision,
            table_name=table_name,
            snapshot_path=str(target),
            schema_digest=schema_digest,
            row_count=row_count,
        )

    temp_target = target.with_suffix(f".parquet.tmp-{os.getpid()}")
    writer = None
    row_count = 0
    try:
        iterator = iter(rows)
        while True:
            batch = [
                dict(row)
                for row in islice(iterator, batch_size)
                if isinstance(row, Mapping)
            ]
            if not batch:
                break
            table = pa.Table.from_pylist(batch)
            if writer is None:
                metadata = dict(table.schema.metadata or {})
                metadata[b"datagov.source_revision"] = source_revision.encode("utf-8")
                metadata[b"datagov.schema_digest"] = schema_digest.encode("utf-8")
                table = table.replace_schema_metadata(metadata)
                writer = pq.ParquetWriter(temp_target, table.schema)
            writer.write_table(table)
            row_count += len(batch)
        if writer is None:
            empty = pa.table({"_empty": pa.array([], type=pa.string())})
            metadata = {
                b"datagov.source_revision": source_revision.encode("utf-8"),
                b"datagov.schema_digest": schema_digest.encode("utf-8"),
            }
            writer = pq.ParquetWriter(temp_target, empty.schema.with_metadata(metadata))
        writer.close()
        os.replace(temp_target, target)
    finally:
        if writer is not None:
            try:
                writer.close()
            except Exception:
                pass
        if temp_target.exists():
            temp_target.unlink()
    return ColumnarSnapshotRef(
        datasource_id=datasource_id,
        source_revision=source_revision,
        table_name=table_name,
        snapshot_path=str(target),
        schema_digest=schema_digest,
        row_count=row_count,
    )


def _safe_path_token(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "").strip())
    token = token.strip("._")
    return token or "unknown"


__all__ = ["ColumnarSnapshotRef", "write_columnar_snapshot"]
