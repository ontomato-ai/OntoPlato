"""Deterministic persistence and readback for verified source relationships."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, Project, SourceRelationshipFact, TableSchema
from app.time_utils import utc_now


def _value(item: Any, *keys: str) -> Any:
    for key in keys:
        if isinstance(item, Mapping):
            candidate = item.get(key)
        else:
            candidate = getattr(item, key, None)
        if candidate not in (None, ""):
            return candidate
    return None


def _json_object(value: Any) -> dict[str, Any]:
    """Normalize optional evidence metadata without allowing malformed input to crash a batch."""
    return dict(value) if isinstance(value, Mapping) else {}


def _endpoint(item: Any, *, role: str) -> dict[str, Any]:
    endpoint = _value(item, role, f"{role}_endpoint") or {}
    if not isinstance(endpoint, Mapping):
        endpoint = {}
    datasource_id = _value(
        endpoint,
        "datasource_id",
        "data_source_id",
        "source_datasource_id" if role == "source" else "target_datasource_id",
    )
    if datasource_id in (None, ""):
        datasource_id = _value(item, f"{role}_datasource_id", f"{role}_data_source_id")
    table_name = _value(endpoint, "table_name", "table", "table_ref")
    field_name = _value(endpoint, "field_name", "column_name", "column", "field")
    if not table_name:
        table_name = _value(item, f"{role}_table_name", f"{role}_table", f"{role}_table_ref")
    if not field_name:
        field_name = _value(item, f"{role}_field_name", f"{role}_column_name", f"{role}_column")
    try:
        normalized_datasource_id = (
            int(datasource_id) if datasource_id not in (None, "") else None
        )
    except (TypeError, ValueError):
        normalized_datasource_id = None
    return {
        "datasource_id": normalized_datasource_id,
        "table_name": str(table_name or "").strip(),
        "field_name": str(field_name or "").strip(),
    }


def _stable_key(project_id: int, source: Mapping[str, Any], target: Mapping[str, Any]) -> str:
    raw = json.dumps(
        [project_id, source["datasource_id"], source["table_name"], source["field_name"], target["datasource_id"], target["table_name"], target["field_name"]],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"source_rel_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


async def _project_datasources(db: AsyncSession, project_id: int) -> dict[int, DataSource]:
    result = await db.execute(select(DataSource).where(DataSource.project_id == int(project_id)))
    return {int(item.id): item for item in result.scalars().all()}


async def _table_map(
    db: AsyncSession,
    datasource_ids: set[int],
) -> dict[tuple[int, str], TableSchema | None]:
    if not datasource_ids:
        return {}
    result = await db.execute(select(TableSchema).where(TableSchema.data_source_id.in_(datasource_ids)))
    table_map: dict[tuple[int, str], TableSchema | None] = {}
    for item in result.scalars().all():
        key = (int(item.data_source_id), str(item.table_name).strip().casefold())
        if key in table_map:
            # The endpoint contract has no schema_name field. Never choose an
            # arbitrary table when two schemas expose the same table name.
            table_map[key] = None
            continue
        table_map[key] = item
    return table_map


def _field_exists(table: TableSchema | None, field_name: str) -> bool:
    if table is None:
        return False
    wanted = field_name.strip().casefold()
    for field in list(table.columns or []):
        if not isinstance(field, Mapping):
            continue
        names = {
            str(field.get(key) or "").strip().casefold()
            for key in ("name", "column_name", "field_name", "physical_key")
        }
        if wanted in names:
            return True
    return False


def _canonical_field_name(table: TableSchema, field_name: str) -> str | None:
    """Resolve aliases to the physical field name stored in the schema."""
    wanted = str(field_name or "").strip().casefold()
    if not wanted:
        return None
    for field in list(table.columns or []):
        if not isinstance(field, Mapping):
            continue
        aliases = {
            str(field.get(key) or "").strip().casefold()
            for key in ("name", "column_name", "field_name", "physical_key")
        }
        if wanted not in aliases:
            continue
        return str(
            field.get("name")
            or field.get("column_name")
            or field.get("field_name")
            or field.get("physical_key")
            or ""
        ).strip() or None
    return None


def _as_record(item: SourceRelationshipFact) -> dict[str, Any]:
    return {
        "id": int(item.id),
        "project_id": int(item.project_id),
        "relationship_key": item.relationship_key,
        "source": {
            "datasource_id": int(item.source_datasource_id),
            "table_name": item.source_table_name,
            "field_name": item.source_field_name,
        },
        "target": {
            "datasource_id": int(item.target_datasource_id),
            "table_name": item.target_table_name,
            "field_name": item.target_field_name,
        },
        "status": item.status,
        "semantic_reason": item.semantic_reason,
        "validation_evidence": _json_object(item.validation_evidence),
        "origin_metadata": _json_object(item.origin_metadata),
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


async def upsert_project_source_relationship_facts(
    db: AsyncSession,
    *,
    project_id: int,
    relationships: Sequence[Any],
) -> dict[str, Any]:
    """Validate explicit endpoints and idempotently persist verified facts."""
    # Serialize endpoint/key allocation for one project. A read-then-insert
    # implementation without a scope lock can race under two Harness/tool
    # requests and surface a raw unique-constraint error instead of an
    # idempotent update.
    await db.execute(
        select(Project.id)
        .where(Project.id == int(project_id))
        .with_for_update()
    )
    datasources = await _project_datasources(db, int(project_id))
    normalized: list[tuple[dict[str, Any], dict[str, Any], Any]] = []
    saved: list[tuple[SourceRelationshipFact, bool]] = []
    rejections: list[dict[str, Any]] = []
    for index, raw in enumerate(list(relationships or [])):
        source = _endpoint(raw, role="source")
        target = _endpoint(raw, role="target")
        prefix = {"index": index, "source": source, "target": target}
        if source["datasource_id"] not in datasources:
            rejections.append({**prefix, "reason": "source_datasource_not_in_project"})
            continue
        if target["datasource_id"] not in datasources:
            rejections.append({**prefix, "reason": "target_datasource_not_in_project"})
            continue
        if not source["table_name"] or not source["field_name"]:
            rejections.append({**prefix, "reason": "source_endpoint_incomplete"})
            continue
        if not target["table_name"] or not target["field_name"]:
            rejections.append({**prefix, "reason": "target_endpoint_incomplete"})
            continue
        normalized.append((source, target, raw))

    tables = await _table_map(db, {item for source, target, _ in normalized for item in (source["datasource_id"], target["datasource_id"])})
    for source, target, raw in normalized:
        source_table_key = (source["datasource_id"], source["table_name"].casefold())
        target_table_key = (target["datasource_id"], target["table_name"].casefold())
        source_table = tables.get(source_table_key)
        target_table = tables.get(target_table_key)
        prefix = {"source": source, "target": target}
        if source_table is None:
            rejections.append({
                **prefix,
                "reason": (
                    "source_table_ambiguous"
                    if source_table_key in tables
                    else "source_table_not_found"
                ),
            })
            continue
        if target_table is None:
            rejections.append({
                **prefix,
                "reason": (
                    "target_table_ambiguous"
                    if target_table_key in tables
                    else "target_table_not_found"
                ),
            })
            continue
        source_field_name = _canonical_field_name(source_table, source["field_name"])
        if not source_field_name:
            rejections.append({**prefix, "reason": "source_field_not_found"})
            continue
        target_field_name = _canonical_field_name(target_table, target["field_name"])
        if not target_field_name:
            rejections.append({**prefix, "reason": "target_field_not_found"})
            continue

        # Store the schema's canonical names. This keeps repeated calls with
        # case/alias variants idempotent and makes the endpoint uniqueness
        # constraint reflect one physical relationship.
        source["table_name"] = str(source_table.table_name).strip()
        source["field_name"] = source_field_name
        target["table_name"] = str(target_table.table_name).strip()
        target["field_name"] = target_field_name

        relationship_key = str(
            _value(raw, "relationship_key", "key")
            or _stable_key(int(project_id), source, target)
        ).strip()
        key_result = await db.execute(
            select(SourceRelationshipFact).where(
                SourceRelationshipFact.project_id == int(project_id),
                SourceRelationshipFact.relationship_key == relationship_key,
            )
        )
        key_owner = key_result.scalar_one_or_none()
        if key_owner is not None and (
            key_owner.source_datasource_id != source["datasource_id"]
            or key_owner.source_table_name != source["table_name"]
            or key_owner.source_field_name != source["field_name"]
            or key_owner.target_datasource_id != target["datasource_id"]
            or key_owner.target_table_name != target["table_name"]
            or key_owner.target_field_name != target["field_name"]
        ):
            rejections.append({
                "source": source,
                "target": target,
                "relationship_key": relationship_key,
                "reason": "relationship_key_conflicts_with_other_endpoints",
            })
            continue
        result = await db.execute(
            select(SourceRelationshipFact).where(
                SourceRelationshipFact.project_id == int(project_id),
                SourceRelationshipFact.source_datasource_id == source["datasource_id"],
                SourceRelationshipFact.source_table_name == source["table_name"],
                SourceRelationshipFact.source_field_name == source["field_name"],
                SourceRelationshipFact.target_datasource_id == target["datasource_id"],
                SourceRelationshipFact.target_table_name == target["table_name"],
                SourceRelationshipFact.target_field_name == target["field_name"],
            )
        )
        fact = result.scalar_one_or_none()
        created = fact is None
        if fact is None:
            fact = SourceRelationshipFact(
                project_id=int(project_id),
                relationship_key=relationship_key,
                source_datasource_id=source["datasource_id"],
                source_table_name=source["table_name"],
                source_field_name=source["field_name"],
                target_datasource_id=target["datasource_id"],
                target_table_name=target["table_name"],
                target_field_name=target["field_name"],
            )
            db.add(fact)
        fact.relationship_key = relationship_key
        fact.status = str(_value(raw, "status") or "verified")
        fact.semantic_reason = str(_value(raw, "semantic_reason", "reason") or "").strip() or None
        fact.validation_evidence = _json_object(
            _value(raw, "validation_evidence", "relationship_evidence", "evidence")
        )
        origin_metadata = _json_object(_value(raw, "origin_metadata", "metadata"))
        relationship_id = str(_value(raw, "relationship_id") or "").strip()
        if relationship_id:
            origin_metadata.setdefault("verification_relationship_id", relationship_id)
        fact.origin_metadata = origin_metadata
        if source["datasource_id"] == target["datasource_id"]:
            existing = [item for item in list(source_table.foreign_keys or []) if isinstance(item, Mapping)]
            legacy = {
                "column": source["field_name"],
                "referenced_table": target["table_name"],
                "referenced_column": target["field_name"],
                "relationship_key": relationship_key,
            }
            if not any(
                item.get("column") == legacy["column"]
                and item.get("referenced_table") == legacy["referenced_table"]
                and item.get("referenced_column") == legacy["referenced_column"]
                for item in existing
            ):
                source_table.foreign_keys = [*existing, legacy]
        await db.flush()
        saved.append((fact, created))

    facts = [item for item, _ in saved]
    return {
        # A mixed batch must commit accepted facts and report rejected entries;
        # returning success for the accepted portion prevents the gateway from
        # rolling back valid facts merely because another candidate was bad.
        "success": bool(facts) or not rejections,
        "saved_count": len(facts),
        "created_count": sum(1 for _, created in saved if created),
        "updated_count": sum(1 for _, created in saved if not created),
        "rejected_count": len(rejections),
        "facts": [_as_record(item) for item in facts],
        "rejections": rejections,
    }


async def delete_project_source_relationship_fact(
    db: AsyncSession,
    *,
    project_id: int,
    source: Mapping[str, Any],
    target: Mapping[str, Any],
) -> dict[str, Any]:
    """删除一条项目级来源事实（仅平台识别/人工来源，DDL 声明外键不走本接口）。

    同源事实落库时会把端点镜像进 TableSchema.foreign_keys（legacy 项），
    删除时同步移除该镜像，避免画布上残留幽灵外键。
    """
    from sqlalchemy import delete

    source_endpoint = _endpoint({"source": source}, role="source")
    target_endpoint = _endpoint({"target": target}, role="target")
    key = _stable_key(int(project_id), source_endpoint, target_endpoint)
    result = await db.execute(
        delete(SourceRelationshipFact).where(
            SourceRelationshipFact.project_id == int(project_id),
            SourceRelationshipFact.relationship_key == key,
        )
    )
    removed = int(result.rowcount or 0)
    # 同步移除 TableSchema.foreign_keys 中的 legacy 镜像
    if removed and source_endpoint["datasource_id"] == target_endpoint["datasource_id"]:
        table = (
            await db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == int(source_endpoint["datasource_id"]),
                    TableSchema.table_name == source_endpoint["table_name"],
                )
            )
        ).scalar_one_or_none()
        if table is not None:
            keys = [
                item
                for item in list(table.foreign_keys or [])
                if not (
                    isinstance(item, Mapping)
                    and item.get("relationship_key") == key
                )
            ]
            if len(keys) != len(list(table.foreign_keys or [])):
                table.foreign_keys = keys
    if removed:
        from services.object_relationship_service import refresh_project_identity_references

        await refresh_project_identity_references(db, project_id=project_id)
    await db.commit()
    return {"success": bool(removed), "removed_count": removed}


async def update_project_source_relationship_fact(
    db: AsyncSession,
    *,
    project_id: int,
    source: Mapping[str, Any],
    target: Mapping[str, Any],
    semantic_reason: str | None = None,
    new_source: Mapping[str, Any] | None = None,
    new_target: Mapping[str, Any] | None = None,
    edited_by: int | None = None,
) -> dict[str, Any]:
    """编辑平台/人工来源的关系事实（DDL 声明外键不在本表，天然不可编辑）。

    - 只改说明：直接更新 semantic_reason；
    - 改端点：先按新端点做与新增一致的确定性校验写入，成功后删除旧事实，
      保留人工来源标记，避免画布残留幽灵边。
    """
    source_endpoint = _endpoint({"source": source}, role="source")
    target_endpoint = _endpoint({"target": target}, role="target")
    if (
        source_endpoint["datasource_id"] is None
        or target_endpoint["datasource_id"] is None
        or not source_endpoint["table_name"]
        or not source_endpoint["field_name"]
        or not target_endpoint["table_name"]
        or not target_endpoint["field_name"]
    ):
        return {"success": False, "error": "关系两端不完整"}
    key = _stable_key(int(project_id), source_endpoint, target_endpoint)
    fact = (
        await db.execute(
            select(SourceRelationshipFact).where(
                SourceRelationshipFact.project_id == int(project_id),
                SourceRelationshipFact.relationship_key == key,
            )
        )
    ).scalar_one_or_none()
    if fact is None:
        return {"success": False, "error": "关系事实不存在或已被删除"}

    next_source = (
        _endpoint({"source": new_source}, role="source") if new_source else source_endpoint
    )
    next_target = (
        _endpoint({"target": new_target}, role="target") if new_target else target_endpoint
    )
    endpoints_changed = (
        next_source["datasource_id"] != source_endpoint["datasource_id"]
        or next_source["table_name"] != source_endpoint["table_name"]
        or next_source["field_name"] != source_endpoint["field_name"]
        or next_target["datasource_id"] != target_endpoint["datasource_id"]
        or next_target["table_name"] != target_endpoint["table_name"]
        or next_target["field_name"] != target_endpoint["field_name"]
    )

    if endpoints_changed:
        if (
            next_source["datasource_id"] is None
            or next_target["datasource_id"] is None
            or not next_source["table_name"]
            or not next_source["field_name"]
            or not next_target["table_name"]
            or not next_target["field_name"]
        ):
            return {"success": False, "error": "新端点不完整"}
        if (
            next_source["datasource_id"] == next_target["datasource_id"]
            and next_source["table_name"].casefold() == next_target["table_name"].casefold()
        ):
            return {"success": False, "error": "暂不支持同一张表内的自关联"}
        reason = (
            str(semantic_reason or "").strip()
            or str(fact.semantic_reason or "").strip()
            or None
        )
        previous_origin = _json_object(fact.origin_metadata)
        upserted = await upsert_project_source_relationship_facts(
            db,
            project_id=int(project_id),
            relationships=[{
                "source": next_source,
                "target": next_target,
                "semantic_reason": reason,
                "validation_evidence": _json_object(fact.validation_evidence),
                "origin_metadata": {
                    **previous_origin,
                    "origin": "manual_confirmation",
                    "edited_from_relationship_key": key,
                    "edited_by": edited_by,
                },
            }],
        )
        if not upserted.get("success") and upserted.get("rejected_count"):
            return {
                "success": False,
                "error": "新端点未通过校验，关系保持不变",
                "rejections": upserted.get("rejections") or [],
            }
        await db.delete(fact)
        await db.flush()
        from services.object_relationship_service import refresh_project_identity_references

        await refresh_project_identity_references(db, project_id=project_id)
        await db.commit()
        return {
            "success": True,
            "endpoints_changed": True,
            "saved_count": int(upserted.get("saved_count") or 0),
            "updated_count": int(upserted.get("updated_count") or 0),
            "facts": upserted.get("facts") or [],
        }

    fact.semantic_reason = str(semantic_reason or "").strip() or None
    fact.updated_at = utc_now()
    await db.commit()
    return {
        "success": True,
        "endpoints_changed": False,
        "fact": _as_record(fact),
    }


async def list_project_source_relationship_facts(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int | None = None,
) -> list[dict[str, Any]]:
    query = select(SourceRelationshipFact).where(SourceRelationshipFact.project_id == int(project_id)).order_by(SourceRelationshipFact.id.asc())
    if datasource_id is not None:
        query = query.where(
            (SourceRelationshipFact.source_datasource_id == int(datasource_id))
            | (SourceRelationshipFact.target_datasource_id == int(datasource_id))
        )
    result = await db.execute(query)
    return [_as_record(item) for item in result.scalars().all()]


# 声明外键的字段别名：同一条外键在不同写入方里字段名不同，读侧必须同口径识别。
# - 在线关系型数据源原生 FK（连接器读取）：column / referenced_table / referenced_column（+ constraint_name）
# - 文件源模板「关系 Sheet」与 AI 关系分析落库后投影：source_column / referenced_table /
#   referenced_column（+ relation_type / relationship_evidence）
# 与 `tools/adapters/data_access._compact_schema_foreign_key` 的别名集合保持一致。
_DECLARED_FK_SOURCE_COLUMN_KEYS = ("column", "source_column", "from_field")
_DECLARED_FK_TARGET_TABLE_KEYS = (
    "target_table",
    "referenced_table_ref",
    "referenced_table",
    "to_table_hint",
)
_DECLARED_FK_TARGET_COLUMN_KEYS = (
    "referenced_column",
    "target_column",
    "to_field_hint",
)


def normalize_declared_foreign_key(
    foreign_key: Any,
    *,
    datasource_id: int,
    table_name: str,
) -> dict[str, Any] | None:
    """把一条 `table_schemas.foreign_keys` 记录归一化成来源关系事实形状。

    源字段与目标表缺一不可；缺少任一端的记录不是可用关系依据，直接丢弃。
    """
    if not isinstance(foreign_key, Mapping):
        return None
    field_name = str(_value(foreign_key, *_DECLARED_FK_SOURCE_COLUMN_KEYS) or "").strip()
    target_table = str(_value(foreign_key, *_DECLARED_FK_TARGET_TABLE_KEYS) or "").strip()
    if not field_name or not target_table:
        return None
    evidence = foreign_key.get("relationship_evidence")
    try:
        target_ds = int(foreign_key.get("target_datasource_id", datasource_id))
    except (TypeError, ValueError):
        return None
    return {
        "target_datasource_id": target_ds,
        "datasource_id": int(datasource_id),
        "table_name": str(table_name or "").strip(),
        "field_name": field_name,
        "target_table_name": target_table,
        "target_field_name": str(
            _value(foreign_key, *_DECLARED_FK_TARGET_COLUMN_KEYS) or ""
        ).strip(),
        "constraint_name": str(foreign_key.get("constraint_name") or "").strip(),
        "relation_type": str(foreign_key.get("relation_type") or "").strip(),
        # 带受控样本核验依据的声明外键（AI 关系分析落库后投影）证据更强
        "has_validation_evidence": isinstance(evidence, Mapping) and bool(evidence),
        "origin": (
            "declared_foreign_key"
            if not foreign_key.get("relationship_evidence")
            else "declared_foreign_key_verified"
        ),
    }


async def list_project_declared_foreign_keys(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: Sequence[int] | None = None,
) -> list[dict[str, Any]]:
    """回读项目内结构化表的「声明外键」——它们与人工来源事实一样是可用的关系依据。

    两类来源：① 在线关系型数据源的原生 FK（连接器读取）；② 文件源模板「关系 Sheet」
    与 AI 关系分析落库后投影到该表 `foreign_keys` 的声明外键。完成校验据此不再提示
    「从未做过关系线索扫描」——项目本来就有可回读的来源关系事实。
    """
    from services.datasource_types import DOCUMENT_SOURCE_TYPES

    query = (
        select(TableSchema)
        .join(DataSource, TableSchema.data_source_id == DataSource.id)
        .where(
            DataSource.project_id == int(project_id),
            ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
        )
        .order_by(TableSchema.data_source_id.asc(), TableSchema.table_name.asc())
    )
    if datasource_ids:
        query = query.where(
            TableSchema.data_source_id.in_([int(item) for item in datasource_ids])
        )
    rows = (await db.execute(query)).scalars().all()
    facts: list[dict[str, Any]] = []
    for row in rows:
        for foreign_key in list(getattr(row, "foreign_keys", None) or []):
            normalized = normalize_declared_foreign_key(
                foreign_key,
                datasource_id=int(row.data_source_id),
                table_name=str(row.table_name or ""),
            )
            if normalized is not None:
                facts.append(normalized)
    return facts
