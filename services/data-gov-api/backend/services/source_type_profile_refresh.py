"""按表使持久化本地源的类型画像失效，并在类型消费者读取前按需更新。"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models import DataSource, DatasourceRow, TableSchema
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.field_type_contract import FieldTypeAccumulator, canonical_source_kind
from services.typed_values import decode_persisted_row

TYPE_PROFILE_STALE_KEY = "type_profile_stale"


def _metadata(schema: TableSchema) -> dict[str, Any]:
    return dict(schema.semantic_metadata) if isinstance(schema.semantic_metadata, dict) else {}


def _is_stale(schema: TableSchema) -> bool:
    return _metadata(schema).get(TYPE_PROFILE_STALE_KEY) is True


def mark_locked_type_profile_stale(schema: TableSchema) -> None:
    """只有持有表结构行锁的本地源写事务可直接标记 ORM 实例。"""
    if not _is_stale(schema):
        schema.semantic_metadata = {**_metadata(schema), TYPE_PROFILE_STALE_KEY: True}


def _target_schemas(datasource_id: int, table_names: Sequence[str]):
    return (
        select(TableSchema)
        .where(TableSchema.data_source_id == int(datasource_id), TableSchema.table_name.in_(set(table_names)))
        .order_by(TableSchema.id)
        .execution_options(populate_existing=True)
    )


async def invalidate_local_source_type_profiles(
    db: AsyncSession, *, datasource_id: int, table_names: Sequence[str],
) -> None:
    """写端：在行/结构变更所在事务内标记实际受影响的技术表名；不扫描、不提交。"""
    if not table_names:
        return
    await db.flush()
    datasource_type = await db.scalar(select(DataSource.type).where(DataSource.id == int(datasource_id)))
    if canonical_source_kind(datasource_type) not in LOCAL_STRUCTURED_SOURCE_TYPES:
        return
    schemas = await db.scalars(_target_schemas(datasource_id, table_names).with_for_update())
    for schema in schemas:
        if not _is_stale(schema):
            mark_locked_type_profile_stale(schema)
            # 画像标记不是一次结构编辑；已提交的行数/结构更新单独保留其时间。
            flag_modified(schema, "updated_at")
    await db.flush()


def _field_keys(column: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        name for key in ("name", "field_name", "column_name")
        if isinstance(name := column.get(key), str) and name
    ))


async def _stream_profiles(
    db: AsyncSession, schema: TableSchema, field_keys: dict[int, tuple[str, ...]],
) -> dict[int, FieldTypeAccumulator]:
    """全量活动行只流式读一遍；字段别名逐行解析，缺失的稀疏单元格计空。"""
    profiles = {index: FieldTypeAccumulator() for index in field_keys}
    if not profiles:
        return profiles
    rows = await db.stream(
        select(DatasourceRow.row_data, DatasourceRow.source_row_ref)
        .where(DatasourceRow.datasource_id == schema.data_source_id,
               DatasourceRow.table_name == schema.table_name,
               DatasourceRow.row_state == "active")
        .order_by(DatasourceRow.row_index)
        .execution_options(yield_per=5000)
    )
    try:
        async for payload, source_row_ref in rows:
            values = decode_persisted_row(payload, source_row_ref)
            for index, keys in field_keys.items():
                value = next((values[key] for key in keys if key in values), None)
                profiles[index].add(value)
    finally:
        await rows.close()
    return profiles


def _refresh_evidence(column: dict[str, Any], profile: FieldTypeAccumulator, source_kind: str) -> None:
    previous = column.get("type_evidence")
    previous = previous if isinstance(previous, Mapping) else {}
    semantics = column.get("type_semantics")
    # 解释当前值域时继续使用原有声明与人工语义，不能把已推导出的列类型当作新声明。
    evidence = profile.build_evidence(
        declared_type=column.get("declared_type") or previous.get("declared_type") or "",
        physical_type=column.get("physical_type") or previous.get("physical_type") or "",
        type_semantics=semantics if isinstance(semantics, Mapping) else None,
        source_kind=source_kind,
    )
    evidence["observation_only_refresh"] = True
    column["type_evidence"] = evidence
    column["type_validation_status"] = evidence["status"]


async def ensure_local_source_type_profiles(
    db: AsyncSession, *, datasource_id: int, table_names: Sequence[str],
) -> dict[str, Any]:
    """读端：只刷新显式标脏的技术表名。旧源缺证据的兼容路径不变，由调用者提交事务。"""
    updated_tables: list[str] = []
    result = {"datasource_id": int(datasource_id), "table_count": 0, "tables": updated_tables}
    if not table_names:
        return result
    await db.flush()
    source_kind = canonical_source_kind(await db.scalar(select(DataSource.type).where(DataSource.id == int(datasource_id))))
    if source_kind not in LOCAL_STRUCTURED_SOURCE_TYPES:
        return result

    # 第一遍不加锁：无变化的表不流式扫描，也不扩大读事务的写锁范围。
    schemas = (await db.scalars(_target_schemas(datasource_id, table_names))).all()
    stale_ids = [schema.id for schema in schemas if _is_stale(schema)]
    if not stale_ids:
        return result
    locked_schemas = (await db.scalars(
        _target_schemas(datasource_id, table_names).where(TableSchema.id.in_(stale_ids)).with_for_update()
    )).all()
    for schema in locked_schemas:
        # 锁等待后 ORM 重新读取；其他读者可能已经更新，或写者刚提交新值。
        if not _is_stale(schema):
            continue
        columns = list(schema.columns or [])
        keys = {index: names for index, column in enumerate(columns)
                if isinstance(column, dict) and (names := _field_keys(column))}
        profiles = await _stream_profiles(db, schema, keys)
        for index, profile in profiles.items():
            column = dict(columns[index])
            _refresh_evidence(column, profile, source_kind)
            columns[index] = column
        schema.columns = columns
        # 写端也持有同一结构行锁直到提交，因此并发写入不会丢失下一次失效。
        metadata = _metadata(schema)
        metadata.pop(TYPE_PROFILE_STALE_KEY, None)
        schema.semantic_metadata = metadata
        flag_modified(schema, "updated_at")  # 不触发结构更新时间的 onupdate
        updated_tables.append(schema.table_name)
    await db.flush()
    result["table_count"] = len(updated_tables)
    return result


async def ensure_local_source_type_profiles_for_refs(
    db: AsyncSession, *, refs: Iterable[tuple[int, str]],
) -> dict[int, list[str]]:
    """归并调用端已经解析好的技术表名，按数据源/结构行固定顺序加锁。"""
    tables_by_source: dict[int, set[str]] = {}
    for datasource_id, table_name in refs:
        if table_name:
            tables_by_source.setdefault(int(datasource_id), set()).add(table_name)
    updated: dict[int, list[str]] = {}
    for datasource_id, table_names in sorted(tables_by_source.items()):
        result = await ensure_local_source_type_profiles(db, datasource_id=datasource_id, table_names=sorted(table_names))
        if result["tables"]:
            updated[datasource_id] = result["tables"]
    return updated
