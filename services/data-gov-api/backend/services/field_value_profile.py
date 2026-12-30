"""表/字段/值的确定性画像（值域标签）刷新与回填。

为什么需要：`field_type_evidence/v1` 里的 `value_tags`（空率/唯一率/最高频值/疑似枚举
与枚举值域/取值范围/长度区间）只在**新产生**的字段类型画像里才有；存量数据源读表结构时
只能拿到兼容口径的「去重已封顶」，而**在线关系型/API 源压根没有值域画像**（平台只保存
元数据与受控采样）。这里提供两条确定性路径把标签补齐，并如实标明依据是「全量」还是
「受控样本」：

- 文件型源：按项目已物化的**全量行**流式重扫（单遍、常量内存、逐表顺序），把
  `value_tags` 合并进既有 `type_evidence`（basis=full_scan）。**只动标签**，不改
  `recommended_type` / `status` / `confidence` 等类型裁决——回填不应引发连锁判断变化；
  没有 `type_evidence` 的列写独立 `value_profile`，不假装拥有全量类型依据。
- 在线关系型/API 源：按**受控样本**跑同一个累加器，结果写独立 `value_profile`
  （basis=controlled_sample + sample_size），**不写** `type_evidence`——避免让「需要
  全量值域依据」的发布门禁误以为已具备全量依据。

性能：文件重扫走 `SourceDataReader.iter_table_rows`（batch 5000，内存恒定、逐表顺序）；
在线源按表并发但受信号量约束（默认 2，实测源端连接数受限），每表一次受控采样、单表失败按表隔离。
两条路径都只写列画像，不改任何业务事实。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from services.datasource_types import API_SOURCE_TYPES, DATABASE_SOURCE_TYPES

logger = logging.getLogger(__name__)

# 在线源受控采样：每表采样行数与并发上限（远端往返，必须设界）
SAMPLE_ROWS = 200
# 并发默认 1（顺序）：实测本机 MySQL 源在并发 4 / 2 时都会偶发
# (1040, 'Too many connections')——源端连接数是共享资源，画像只是后台补标签，
# 不值得为省几秒把业务连接挤掉；单表失败按表隔离、如实记进 failures。
# 需要更快时由调用方显式提高 concurrency（源端 max_connections 允许的前提下）。
SAMPLE_CONCURRENCY = 1
# 文件源流式重扫的批大小（常量内存）
SCAN_BATCH_SIZE = 5000

VALUE_PROFILE_KEY = "value_profile"
VALUE_TAGS_KEY = "value_tags"


def merge_value_tags(column: Mapping[str, Any], tags: Mapping[str, Any]) -> dict[str, Any]:
    """把值域标签合并进一列（纯函数）：有 type_evidence 就并入其 value_tags，
    否则写独立 value_profile（不伪造 field_type_evidence/v1）。"""
    updated = dict(column)
    if not tags:
        return updated
    evidence = updated.get("type_evidence")
    if isinstance(evidence, Mapping) and evidence:
        merged_evidence = dict(evidence)
        merged_evidence[VALUE_TAGS_KEY] = dict(tags)
        updated["type_evidence"] = merged_evidence
        return updated
    updated[VALUE_PROFILE_KEY] = dict(tags)
    return updated


def _profile_columns(table: TableSchema) -> list[str]:
    columns: list[str] = []
    for column in table.columns or []:
        if not isinstance(column, Mapping):
            continue
        if column.get("synthetic") is True:  # 平台合成列不参与值域画像
            continue
        name = str(
            column.get("name") or column.get("field_name") or column.get("column_name") or ""
        ).strip()
        if name and name not in columns:
            columns.append(name)
    return columns


def _apply_tags_to_table(
    table: TableSchema,
    *,
    tags_by_column: Mapping[str, Mapping[str, Any]],
    storage: str,
) -> int:
    """把标签写回表列；JSON 列必须整体重赋值（就地改内层骗不过变更检测）。"""
    if not tags_by_column:
        return 0
    updated_columns: list[Any] = []
    changed = 0
    for column in table.columns or []:
        if not isinstance(column, Mapping):
            updated_columns.append(column)
            continue
        name = str(
            column.get("name") or column.get("field_name") or column.get("column_name") or ""
        ).strip()
        tags = tags_by_column.get(name)
        if not tags:
            updated_columns.append(column)
            continue
        payload = dict(tags)
        payload["basis"] = storage
        merged = merge_value_tags(column, payload)
        if merged != dict(column):
            changed += 1
        updated_columns.append(merged)
    if changed:
        table.columns = updated_columns
    return changed


async def refresh_file_value_tags(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_names: Sequence[str] | None = None,
    batch_size: int = SCAN_BATCH_SIZE,
    max_tables: int | None = None,
) -> dict[str, Any]:
    """文件型源：按已物化全量行流式重扫，回填 value_tags（basis=full_scan）。"""
    from services.field_type_contract import FieldTypeAccumulator
    from services.source_data_reader import SourceDataReader

    datasource = await _load_datasource(db, project_id=project_id, datasource_id=datasource_id)
    if datasource is None:
        return {"success": False, "error": "数据源不存在或不属于当前项目"}
    requested = {str(item).strip() for item in (table_names or []) if str(item).strip()}
    rows = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource_id))
            .order_by(TableSchema.id.asc())
        )
    ).scalars().all()
    if requested:
        rows = [row for row in rows if str(row.table_name or "").strip() in requested]
    if max_tables is not None:
        rows = list(rows)[: int(max_tables)]

    started = time.perf_counter()
    reader = SourceDataReader(db)
    tables_scanned = 0
    columns_tagged = 0
    row_total = 0
    failures: list[dict[str, Any]] = []
    for table in rows:
        column_names = _profile_columns(table)
        if not column_names:
            continue
        accumulators = {name: FieldTypeAccumulator() for name in column_names}
        try:
            async for _index, row in reader.iter_table_rows(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=str(table.table_name or ""),
                purpose="value_tag_refresh",
                batch_size=int(batch_size),
            ):
                row_total += 1
                for name, accumulator in accumulators.items():
                    accumulator.add(row.get(name))
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其他表
            failures.append({"table_name": str(table.table_name or ""), "error": str(exc)[:200]})
            logger.warning(
                "value tag refresh failed ds=%s table=%s: %s",
                datasource_id,
                table.table_name,
                str(exc)[:200],
            )
            continue
        tags_by_column = {
            name: accumulator.value_tags() for name, accumulator in accumulators.items()
        }
        changed = _apply_tags_to_table(
            table, tags_by_column=tags_by_column, storage="full_scan"
        )
        columns_tagged += changed
        tables_scanned += 1
        # 逐表提交：长任务可观测、失败不回退已完成的表
        await db.commit()
    return {
        "success": True,
        "datasource_id": int(datasource_id),
        "datasource_type": str(datasource.type or ""),
        "basis": "full_scan",
        "tables_scanned": tables_scanned,
        "columns_tagged": columns_tagged,
        "rows_scanned": row_total,
        "failures": failures,
        "elapsed_sec": round(time.perf_counter() - started, 2),
    }


async def refresh_sampled_value_profile(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_names: Sequence[str] | None = None,
    sample_rows: int = SAMPLE_ROWS,
    concurrency: int = SAMPLE_CONCURRENCY,
    max_tables: int | None = None,
) -> dict[str, Any]:
    """在线关系型/API 源：按受控样本打标签（basis=controlled_sample，写 value_profile）。"""
    datasource = await _load_datasource(db, project_id=project_id, datasource_id=datasource_id)
    if datasource is None:
        return {"success": False, "error": "数据源不存在或不属于当前项目"}
    datasource_type = str(datasource.type or "").strip().lower()
    if datasource_type not in {
        str(item).strip().lower() for item in (*DATABASE_SOURCE_TYPES, *API_SOURCE_TYPES)
    }:
        return {"success": False, "error": "该数据源类型不走受控样本画像"}
    requested = {str(item).strip() for item in (table_names or []) if str(item).strip()}
    rows = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource_id))
            .order_by(TableSchema.id.asc())
        )
    ).scalars().all()
    if requested:
        rows = [row for row in rows if str(row.table_name or "").strip() in requested]
    if max_tables is not None:
        rows = list(rows)[: int(max_tables)]

    started = time.perf_counter()
    table_specs = [
        (int(table.id), str(table.table_name or ""), _profile_columns(table))
        for table in rows
        if _profile_columns(table)
    ]
    semaphore = asyncio.Semaphore(max(1, int(concurrency)))

    async def _sample_one(table_schema_id: int, table_name: str, columns: list[str]):
        async with semaphore:
            return await _sample_table_tags(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_schema_id=table_schema_id,
                table_name=table_name,
                columns=columns,
                sample_rows=int(sample_rows),
            )

    results = await asyncio.gather(
        *(_sample_one(schema_id, name, columns) for schema_id, name, columns in table_specs)
    )
    tables_scanned = 0
    columns_tagged = 0
    failures: list[dict[str, Any]] = []
    for (schema_id, table_name, _columns), (tags_by_column, error) in zip(table_specs, results):
        if error:
            failures.append({"table_name": table_name, "error": error})
            continue
        table = next((item for item in rows if int(item.id) == int(schema_id)), None)
        if table is None:
            continue
        changed = _apply_tags_to_table(
            table, tags_by_column=tags_by_column, storage="controlled_sample"
        )
        columns_tagged += changed
        tables_scanned += 1
    await db.commit()
    return {
        "success": True,
        "datasource_id": int(datasource_id),
        "datasource_type": datasource_type,
        "basis": "controlled_sample",
        "sample_rows": int(sample_rows),
        "concurrency": int(concurrency),
        "tables_scanned": tables_scanned,
        "columns_tagged": columns_tagged,
        "failures": failures,
        "elapsed_sec": round(time.perf_counter() - started, 2),
    }


async def _sample_table_tags(
    *,
    project_id: int,
    datasource_id: int,
    table_schema_id: int,
    table_name: str,
    columns: list[str],
    sample_rows: int,
) -> tuple[dict[str, dict[str, Any]], str | None]:
    """单表受控采样并产出标签（独立会话：共享 AsyncSession 不能并发使用）。"""
    from app.database import AsyncSessionLocal
    from services.field_type_contract import FieldTypeAccumulator
    from services.source_data_reader import SourceDataReader

    try:
        async with AsyncSessionLocal() as own_db:
            read = await SourceDataReader(own_db).read_table_sample(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=table_name,
                limit=int(sample_rows),
                purpose="value_profile_sampling",
                # A single bounded LIMIT query per table is enough for optional
                # value tags. "spread" performs up to 30 primary-key seeks per
                # table and made a 28-table source spend ~12s before completion.
                strategy="first_n",
            )
            sampled = list(getattr(read, "rows", None) or [])
    except Exception as exc:  # noqa: BLE001 - 单表采样失败按表隔离
        logger.info(
            "value profile sampling unavailable ds=%s table=%s reason=%s",
            datasource_id,
            table_name,
            str(exc)[:200],
        )
        return {}, str(exc)[:200]
    accumulators = {name: FieldTypeAccumulator() for name in columns}
    for row in sampled:
        if not isinstance(row, Mapping):
            continue
        for name, accumulator in accumulators.items():
            accumulator.add(row.get(name))
    tags_by_column: dict[str, dict[str, Any]] = {}
    for name, accumulator in accumulators.items():
        tags = accumulator.value_tags()
        # 受控样本不谎称全量：basis 由写入方统一标注，这里补采样规模
        tags["sampled_rows"] = len(sampled)
        tags_by_column[name] = tags
    return tags_by_column, None


async def _load_datasource(
    db: AsyncSession, *, project_id: int, datasource_id: int
) -> DataSource | None:
    return (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()


async def refresh_datasource_value_profile(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_names: Sequence[str] | None = None,
    max_tables: int | None = None,
) -> dict[str, Any]:
    """按数据源类型自动选路径：文件源走全量重扫，在线源走受控样本画像。"""
    datasource = await _load_datasource(db, project_id=project_id, datasource_id=datasource_id)
    if datasource is None:
        return {"success": False, "error": "数据源不存在或不属于当前项目"}
    datasource_type = str(datasource.type or "").strip().lower()
    online_types = {
        str(item).strip().lower() for item in (*DATABASE_SOURCE_TYPES, *API_SOURCE_TYPES)
    }
    if datasource_type in online_types:
        return await refresh_sampled_value_profile(
            db,
            project_id=int(project_id),
            datasource_id=int(datasource_id),
            table_names=table_names,
            max_tables=max_tables,
        )
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

    local_types = {str(item).strip().lower() for item in LOCAL_STRUCTURED_SOURCE_TYPES}
    if datasource_type not in local_types:
        # 文档型源没有行值域可打标签；未知类型不擅自做「全量重扫」，如实回报
        return {
            "success": False,
            "datasource_id": int(datasource_id),
            "datasource_type": datasource_type,
            "error": "该数据源类型不支持值域画像（文档型或未知类型）",
        }
    return await refresh_file_value_tags(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        table_names=table_names,
        max_tables=max_tables,
    )


def iter_project_datasource_ids(datasources: Iterable[Any]) -> list[int]:
    """项目数据源 id 列表（保持既有顺序、去重）。"""
    seen: list[int] = []
    for item in datasources or []:
        try:
            value = int(getattr(item, "id", None) or item)
        except (TypeError, ValueError):
            continue
        if value not in seen:
            seen.append(value)
    return seen
