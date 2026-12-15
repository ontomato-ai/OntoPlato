"""文件型数据源的表/字段中文注释维护与表移除（确定性服务，不触碰原始文件）。

用户对 AI 结构识别结果有最终裁量权：
- 修改表注释（TableSchema.table_comment）与字段中文名/语义描述
  （columns JSON 中的 display_name / semantic_description / comment），
  只写平台侧元数据，不改动用户原始 Excel/CSV 文件；
- 把识别错误的表（如误判为业务表的说明/质量检查 Sheet）从平台侧移除：
  删除表结构、物化行、关系事实与复核候选，并把表名/Sheet 名登记进
  schema_recognition_excluded_source_names，后续重新识别/重导入不会再生成；
  撤销排除后重新解析文件即可恢复（原始文件始终保留）。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from services.typed_values import decode_persisted_row, encode_persisted_row
from services.json_safety import row_to_json_safe
from services.source_change_lock import acquire_source_change_lock
from services.source_type_profile_refresh import mark_locked_type_profile_stale

from app.models import (
    ConfirmedLogicalTable,
    DataSource,
    DatasourceRow,
    LogicalTableCandidate,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyModel,
    PhysicalAsset,
    RelationshipCandidateReview,
    SourceRelationshipFact,
    TableSchema,
)

logger = logging.getLogger(__name__)


def _canonical_row_hash(row_data: Any) -> str:
    """行内容哈希：与托管数据服务同一算法（延迟导入避免循环依赖）。"""

    from services.managed_file_data_service import canonical_row_hash

    return canonical_row_hash(row_data)

from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES

# `staging` is a storage marker for prepared local file tables, not a separate user capability.
FILE_CURATION_TYPES = LOCAL_STRUCTURED_SOURCE_TYPES

# 治理类型 → 语义族的换算表**只有一份**：`services.source_type_adjudication`（2026-10-11 归一）。
# 类型裁决、导入收尾对齐、批量修正都走它，避免三处各写一张表后漂移。
from services.source_type_adjudication import (
    GOVERNANCE_TYPE_TO_SEMANTIC_FAMILY as _GOVERNANCE_TYPE_TO_SEMANTIC_FAMILY,
    USER_TYPE_DECLARATION,
    empty_domain_reason,
)

_SEMANTIC_FAMILY_TO_STORAGE_TYPE = {
    "text": "varchar", "identifier": "varchar", "numeric": "bigint",
    "date": "date", "timestamp": "timestamp", "boolean": "boolean",
}


def _fold(value: Any) -> str:
    return str(value or "").strip().casefold()


def _now_iso() -> str:
    return datetime.now().isoformat()


def _is_frozen_extraction(schema) -> bool:
    derived = (getattr(schema, 'semantic_metadata', None) or {}).get('instance_derivation') or {}
    return bool(derived.get('result_fingerprint') and (
        (derived.get('plan') or {}).get('kind') == 'joint_extract' or derived.get('frozen_parent')))


def require_mutable_table_contract(schema, error_type=ValueError):
    if _is_frozen_extraction(schema):
        raise error_type('此表是已经冻结的联合抽取版本。请在来源或抽取规则上修改，再生成新的结果版本。')


def _mark_user_edited(schema: TableSchema) -> None:
    """在表级语义元数据上登记人工编辑标记，供后续 AI 语义分析尊重。"""
    metadata = dict(schema.semantic_metadata or {}) if isinstance(schema.semantic_metadata, dict) else {}
    metadata["user_edited"] = True
    metadata["user_edited_at"] = _now_iso()
    schema.semantic_metadata = metadata


def _table_name_variants(schema: TableSchema) -> List[str]:
    """表的所有可辨识名称：技术表名、表引用与列源 Sheet 名（去重去空）。"""
    variants: List[str] = []
    for value in (schema.table_name, schema.table_ref):
        if value and str(value).strip():
            variants.append(str(value).strip())
    for column in schema.columns or []:
        if not isinstance(column, dict):
            continue
        source_ref = column.get("source_ref")
        if isinstance(source_ref, dict) and source_ref.get("sheet_name"):
            variants.append(str(source_ref["sheet_name"]).strip())
    seen: set[str] = set()
    unique: List[str] = []
    for value in variants:
        key = _fold(value)
        if value and key not in seen:
            seen.add(key)
            unique.append(value)
    return unique


async def load_curatable_datasource(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    allowed_types: set[str] | frozenset[str] | None = None,
) -> DataSource:
    """按项目与数据源类型解析可维护的本地结构化数据源。

    文件型及存量 staging 表均遵循统一能力。元数据编辑不修改原始文件，
    数据行的增删改仍通过托管数据操作显式提交。
    """
    datasource = await db.get(DataSource, int(datasource_id))
    if datasource is None or int(datasource.project_id) != int(project_id):
        raise ValueError("数据源不存在或不属于当前项目")
    allowed = allowed_types if allowed_types is not None else FILE_CURATION_TYPES
    if str(datasource.type or "").strip().lower() not in allowed:
        raise ValueError("此数据源类型不支持本地持久化表编辑")
    return datasource


async def find_file_table_schema(
    db: AsyncSession,
    *,
    datasource: DataSource,
    table_name: str,
) -> TableSchema | None:
    wanted = _fold(table_name)
    if not wanted:
        return None
    schemas = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(datasource.id)
            )
        )
    ).scalars().all()
    for schema in schemas:
        if _fold(schema.table_name) == wanted or _fold(schema.table_ref) == wanted:
            return schema
    for schema in schemas:
        if wanted in {_fold(value) for value in _table_name_variants(schema)}:
            return schema
    return None


async def _lock_curated_tables(db: AsyncSession, datasource_id: int, schema_ids: set[int]) -> None:
    """先按共享写事务顺序加锁，再重读列和元数据，避免覆盖并发画像。"""
    if not schema_ids:
        return
    await acquire_source_change_lock(db, datasource_id)
    await db.flush()
    locked = (await db.scalars(
        select(TableSchema)
        .where(TableSchema.data_source_id == int(datasource_id), TableSchema.id.in_(schema_ids))
        .order_by(TableSchema.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )).all()
    if {schema.id for schema in locked} != schema_ids:
        raise ValueError("表已被删除或不属于当前数据源")


async def update_file_table_comment(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    table_comment: str | None,
) -> Dict[str, Any]:
    """更新表中文注释；传 None/空串视为清空。"""
    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    schema.table_comment = (table_comment or "").strip() or None
    _mark_user_edited(schema)
    await _mirror_table_comment_to_logical_tables(db, datasource, schema)
    await db.flush()
    return {
        "table_name": schema.table_name,
        "table_comment": schema.table_comment,
        "user_edited": True,
    }


async def update_file_table_column(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    column_name: str,
    display_name: str | None = None,
    semantic_description: str | None = None,
    comment: str | None = None,
) -> Dict[str, Any]:
    """更新字段中文名/语义描述/注释；只允许提交的键被修改，物理列契约不动。"""
    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    wanted = _fold(column_name)
    columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
    target: Dict[str, Any] | None = None
    for column in columns:
        name = _fold(column.get("name") or column.get("field_name") or column.get("column_name"))
        if name == wanted:
            target = column
            break
    if target is None:
        raise ValueError(f"表中不存在字段 {column_name}")
    if display_name is not None:
        target["display_name"] = str(display_name).strip()
    if semantic_description is not None:
        target["semantic_description"] = str(semantic_description).strip()
    if comment is not None:
        target["comment"] = str(comment).strip()
    target["user_edited"] = True
    schema.columns = columns
    _mark_user_edited(schema)
    await _mirror_column_to_logical_tables(db, datasource, schema, target)
    await db.flush()
    return {
        "table_name": schema.table_name,
        "column_name": target.get("name") or target.get("field_name"),
        "display_name": target.get("display_name"),
        "semantic_description": target.get("semantic_description"),
        "comment": target.get("comment"),
        "user_edited": True,
    }


async def update_file_table_primary_key(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    primary_key_fields: list[str],
) -> Dict[str, Any]:
    """设置文件表的主键字段（仅限非关系型数据源）；传空列表清除主键。

    主键落在 TableSchema.primary_key（JSON 数组），同时同步 columns JSON 里
    对应列的 primary_key 标记，与结构识别的 primary_keys 口径一致。
    """
    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    require_mutable_table_contract(schema)
    columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
    col_names = {
        _fold(column.get("name") or column.get("field_name") or column.get("column_name"))
        for column in columns
    }
    requested = list(primary_key_fields or [])
    normalized = {_fold(field) for field in requested}
    invalid = [field for field in requested if _fold(field) not in col_names]
    if invalid:
        raise ValueError(f"表中不存在字段：{', '.join(invalid)}")
    schema.primary_key = [str(field).strip() for field in requested]
    for column in columns:
        name = _fold(column.get("name") or column.get("field_name") or column.get("column_name"))
        column["primary_key"] = name in normalized
    schema.columns = columns
    _mark_user_edited(schema)
    await db.flush()
    return {
        "table_name": schema.table_name,
        "primary_key": schema.primary_key,
        "user_edited": True,
    }


async def _stream_field_accumulators(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    field_lookups: Dict[str, tuple],
) -> Dict[str, Any]:
    """对一张表的活动行做单次流式扫描，为每个字段维护常量内存值域画像。

    每个字段的 lookup_keys 是其在 row_data 中可能的键（name/field_name/column_name）；
    首个匹配行解析出真实键后复用，避免每行重复尝试。内存只保留有界样本与计数，
    不受表行数（百万级/亿级）影响，也不把整表行拉入 Python 进程。
    """
    from services.field_type_contract import FieldTypeAccumulator

    accumulators: Dict[str, Any] = {
        field: FieldTypeAccumulator() for field in field_lookups
    }
    row_stream = await db.stream(
        select(DatasourceRow.row_data, DatasourceRow.source_row_ref)
        .where(
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == table_name,
            DatasourceRow.row_state == "active",
        )
        .order_by(DatasourceRow.row_index.asc())
        .execution_options(yield_per=5000, stream_results=True)
    )
    try:
        async for row_data, source_row_ref in row_stream:
            values = decode_persisted_row(row_data, source_row_ref)
            for field_name, lookup_keys in field_lookups.items():
                value = next((values[key] for key in lookup_keys if key and key in values), None)
                accumulators[field_name].add(value)
    finally:
        await row_stream.close()
    return accumulators


async def rebuild_staging_type_evidence(
    db: AsyncSession,
    *,
    datasource_id: int,
) -> dict[str, Any]:
    """staging 数据源的字段类型依据回填（历史入口，内部委托 local structured 实现）。"""

    return await rebuild_local_structured_type_evidence(db, datasource_id=datasource_id)


async def rebuild_local_structured_type_evidence(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_names: list[str] | None = None,
) -> dict[str, Any]:
    """对本地结构化数据源（staging / excel / csv / json / parquet / tsv / sql）的每张表，
    从**已物化行**重新画像字段类型依据（field_type_evidence/v1）。

    用途：① 存量 staging 数据源回填（无源建模早期版本没生成依据）；② 样例生成写回后行数变化
    时刷新依据；③ **编译前自动补依据**——字段定位到了但没有类型依据时，编译不该失败，而是
    先按同一口径（FieldTypeAccumulator + apply_type_evidence_to_column，无 LLM）把依据补齐。

    与文件接入流水线同一口径；没有持久化业务行的源不会被"凭空造依据"（accumulator 为空时
    仍按未取得依据处理）。
    """

    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
    from services.field_type_contract import apply_type_evidence_to_column

    datasource = await db.get(DataSource, datasource_id)
    if datasource is None:
        raise ValueError(f"数据源不存在：{datasource_id}")
    datasource_type = str(datasource.type or "").strip().lower()
    if datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES:
        raise ValueError("仅支持本地结构化数据源（staging/文件型）回填字段类型依据")

    schemas = (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
        )
    ).scalars().all()

    updated_tables: list[str] = []
    for schema in schemas:
        if table_names is not None and schema.table_name not in table_names:
            continue
        columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
        if not columns:
            continue
        field_lookups: Dict[str, tuple] = {
            str(column.get("name") or column.get("field_name") or column.get("column_name") or "").strip():
                tuple(
                    key
                    for key in (
                        column.get("name"),
                        column.get("field_name"),
                        column.get("column_name"),
                    )
                    if key
                )
            for column in columns
        }
        field_lookups = {key: value for key, value in field_lookups.items() if key and value}
        if not field_lookups:
            continue
        accumulators = await _stream_field_accumulators(
            db,
            datasource_id=int(datasource_id),
            table_name=schema.table_name,
            field_lookups=field_lookups,
        )
        updated_columns: list[Dict[str, Any]] = []
        for column in columns:
            name = str(
                column.get("name") or column.get("field_name") or column.get("column_name") or ""
            ).strip()
            accumulator = accumulators.get(name)
            candidate = dict(column)
            candidate["declared_type"] = (
                column.get("declared_type")
                or column.get("data_type")
                or column.get("type")
                or ""
            )
            updated = apply_type_evidence_to_column(
                candidate,
                accumulator,
                source_kind=datasource_type,
            )
            updated.pop("declared_type", None)
            if _is_frozen_extraction(schema):
                for key in ('type', 'data_type'):
                    if key in column:
                        updated[key] = column[key]
            updated_columns.append(updated)
        schema.columns = updated_columns
        updated_tables.append(schema.table_name)
    await db.flush()
    return {
        "datasource_id": int(datasource_id),
        "datasource_type": datasource_type,
        "table_count": len(updated_tables),
        "tables": updated_tables,
    }


def _apply_type_repair_to_target(
    target: Dict[str, Any],
    *,
    semantics: Dict[str, Any],
    accumulator: Any,
    datasource_type: str,
) -> tuple[Dict[str, Any], Dict[str, Any], bool]:
    """把新语义应用到目标列并用全量值域画像确认；返回 (updated, type_evidence, confirmed)。"""
    from services.field_type_contract import apply_type_evidence_to_column

    updated = dict(target)
    updated["type_semantics"] = semantics
    updated = apply_type_evidence_to_column(
        updated,
        accumulator,
        physical_type=target.get("physical_type") or "",
        source_kind=datasource_type,
    )
    evidence_result = updated.get("type_evidence")
    confirmed = (
        isinstance(evidence_result, dict)
        and str(evidence_result.get("status") or "") == "confirmed"
    )
    return updated, (evidence_result if isinstance(evidence_result, dict) else {}), confirmed


async def update_file_table_column_type(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    column_name: str,
    family: str,
    reason: str | None = None,
    evidence: List[str] | None = None,
    mode: str = "strict",
) -> Dict[str, Any]:
    """只改平台元数据；严格验证后才级联，显式空值域声明不级联。"""
    from services.field_type_contract import normalize_agent_type_semantics

    if mode not in ("strict", "declare_if_empty"):
        raise ValueError("未知的字段类型操作模式")
    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    require_mutable_table_contract(schema)
    wanted = _fold(column_name)
    columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
    target: Dict[str, Any] | None = None
    target_index: int | None = None
    for index, column in enumerate(columns):
        name = _fold(column.get("name") or column.get("field_name") or column.get("column_name"))
        if name == wanted:
            target = column
            target_index = index
            break
    if target is None or target_index is None:
        raise ValueError(f"表中不存在字段 {column_name}")

    lookup_keys = (
        target.get("name"),
        target.get("field_name"),
        target.get("column_name"),
    )
    accumulators = await _stream_field_accumulators(
        db,
        datasource_id=int(datasource.id),
        table_name=schema.table_name,
        field_lookups={column_name: lookup_keys},
    )
    accumulator = accumulators[column_name]
    if mode == "strict" and accumulator.non_null_count == 0 and accumulator.null_count == 0:
        raise ValueError("该表还没生成数据行，无法按真实值域校验字段类型")

    declaring = mode == "declare_if_empty" and accumulator.non_null_count == 0
    semantics = normalize_agent_type_semantics({
        "family": family,
        "reason": str(reason or "").strip() or ("用户声明字段类型" if declaring else "人工按字段值域画像确认类型"),
        "evidence": [str(item).strip() for item in (evidence or []) if str(item).strip()]
        or (["用户声明（未用数据验证）"] if declaring else ["字段值域画像"]),
    })
    if declaring:
        declared = _SEMANTIC_FAMILY_TO_STORAGE_TYPE[semantics["family"]]
        # 声明要在后续值域刷新后仍可区分，且不能伪造物理类型或样本。
        semantics["decision_source"] = USER_TYPE_DECLARATION
        evidence_result = accumulator.build_evidence(
            declared_type=declared, physical_type=target.get("physical_type") or "",
            type_semantics=semantics, source_kind=datasource.type,
        )
        evidence_result["decision_source"] = USER_TYPE_DECLARATION
        updated = {
            **target, "type": declared, "data_type": declared, "declared_type": declared,
            "type_semantics": semantics, "type_evidence": evidence_result,
            "type_validation_status": "insufficient",
        }
        confirmed = False
    else:
        updated, evidence_result, confirmed = _apply_type_repair_to_target(
            target, semantics=semantics, accumulator=accumulator, datasource_type=datasource.type,
        )
    if not declaring and not confirmed:
        samples = [
            str(value) for value in (evidence_result.get("sample_values") or [])
            if value is not None
        ][:5]
        recommended = str(evidence_result.get("recommended_type") or "").strip()
        hint = (
            f"，值域画像推荐类型为 {recommended}"
            if recommended
            else "，且值域依据不足"
        )
        if samples:
            hint += f"，样例值：{'、'.join(samples)}"
        raise ValueError(f"字段 {column_name} 的类型 {family} 与真实值域不一致{hint}")
    updated["user_edited"] = True
    updated["type_correction"] = {
        "family": str(semantics.get("family") or family),
        "reason": str(semantics.get("reason") or ""),
        "evidence": list(semantics.get("evidence") or []),
        "corrected_from": str(
            target.get("type") or target.get("data_type") or ""
        ).strip(),
        "corrected_to": str(updated.get("data_type") or "").strip(),
        "edited_at": _now_iso(),
    }
    columns[target_index] = updated
    schema.columns = columns
    _mark_user_edited(schema)
    await _mirror_column_to_logical_tables(db, datasource, schema, updated)
    cascade = None
    if confirmed:
        cascade = await _cascade_column_type_to_ontology(
            db,
            project_id=int(datasource.project_id),
            datasource_id=int(datasource.id),
            table_name=schema.table_name,
            field_name=column_name,
            new_data_type=updated.get("data_type") or "",
        )
    await db.flush()
    return {
        "table_name": schema.table_name,
        "column_name": updated.get("name") or updated.get("field_name") or column_name,
        "family": str(semantics.get("family") or family),
        "data_type": updated.get("data_type"),
        "type_evidence": evidence_result,
        "status": "declared_unverified" if declaring else "confirmed",
        "user_edited": True,
        "cascade": cascade,
    }


async def update_file_table_column_types_batch(
    db: AsyncSession,
    *,
    datasource: DataSource,
    repairs: List[Dict[str, Any]],
    mode: str = "strict",
) -> Dict[str, Any]:
    """默认整批严格校验；表级重新确认可显式跳过空值域，真实冲突仍原子拒绝。"""
    from services.field_type_contract import normalize_agent_type_semantics

    if mode not in ("strict", "confirm_available"):
        raise ValueError("未知的批量字段类型操作模式")
    if mode == "confirm_available" and any(str(repair.get("family") or "").strip() for repair in repairs):
        raise ValueError("表级重新确认只按实际数据判断，不可指定语义类别")
    schemas_by_name: dict[str, TableSchema] = {}
    for repair in repairs:
        table_name = str(repair.get("table_name") or "").strip()
        if table_name and table_name not in schemas_by_name:
            schema = await find_file_table_schema(db, datasource=datasource, table_name=table_name)
            if schema is None:
                raise ValueError(f"数据源 {datasource.id} 中不存在表 {table_name}")
            schemas_by_name[table_name] = schema
    await _lock_curated_tables(db, int(datasource.id), {schema.id for schema in schemas_by_name.values()})

    prepared: List[Dict[str, Any]] = []
    for index, repair in enumerate(repairs):
        table_name = str(repair.get("table_name") or "").strip()
        field_name = str(repair.get("field_name") or "").strip()
        family = str(repair.get("family") or "").strip()
        # family 允许缺省（2026-10-11）：缺省表示"**按该列的值域画像推荐类型**修正"，
        # 调用方（界面上的「按源类型修正属性类型」）不需要自己猜推荐类型；
        # 真正的取值在拿到全量值域（accumulator）之后解析，见下面的 resolve 段。
        if not (table_name and field_name):
            raise ValueError(f"repairs[{index}] 缺少 table_name 或 field_name")

        schema = schemas_by_name[table_name]
        require_mutable_table_contract(schema)

        wanted = _fold(field_name)
        columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
        target: Dict[str, Any] | None = None
        target_index: int | None = None
        for column_index, column in enumerate(columns):
            name = _fold(column.get("name") or column.get("field_name") or column.get("column_name"))
            if name == wanted:
                target = column
                target_index = column_index
                break
        if target is None or target_index is None:
            raise ValueError(f"表 {table_name} 中不存在字段 {field_name}")

        prepared.append({
            "repair_index": index,
            "schema": schema,
            "table_name": schema.table_name,
            "column_name": field_name,
            "target": target,
            "target_index": target_index,
            # family 可能为空串 = 按值域画像推荐（在拿到 accumulator 后解析成 semantics）
            "family": family,
            "reason": str(repair.get("reason") or "").strip(),
            "evidence": [
                str(item).strip() for item in (repair.get("evidence") or []) if str(item).strip()
            ],
        })

    by_table: Dict[str, Dict[str, Any]] = {}
    for item in prepared:
        group = by_table.setdefault(item["table_name"], {"schema": item["schema"], "items": []})
        group["items"].append(item)

    for table_name, group in by_table.items():
        field_lookups: Dict[str, tuple] = {}
        for item in group["items"]:
            target = item["target"]
            field_lookups[item["column_name"]] = (
                target.get("name"),
                target.get("field_name"),
                target.get("column_name"),
            )
        table_accumulators = await _stream_field_accumulators(
            db,
            datasource_id=int(datasource.id),
            table_name=table_name,
            field_lookups=field_lookups,
        )
        for item in group["items"]:
            item["accumulator"] = table_accumulators[item["column_name"]]

    updated_items: List[Dict[str, Any]] = []
    rejected_repairs: List[Dict[str, Any]] = []
    skipped_repairs: List[Dict[str, Any]] = []

    def receipt(item: Dict[str, Any], status: str, **details: Any) -> Dict[str, Any]:
        return {"repair_index": item["repair_index"], "table_name": item["table_name"],
                "field_name": item["column_name"], "status": status, **details}

    for item in prepared:
        # family 缺省 ⇒ 用该列的**值域画像推荐类型**（2026-10-11）：先探查画像拿
        # recommended_type 作为要修正到的类型；画像给不出推荐就整批拒绝并如实回报。
        if not item["family"]:
            # 只做"值域画像探查"：不带 semantics 直接取画像推荐类型（带空 semantics 会让
            # normalize_agent_type_semantics 抛错，也不该在这步改动语义）。
            probe_evidence = item["accumulator"].build_evidence(
                declared_type=item["target"].get("type") or item["target"].get("data_type") or "",
                physical_type=item["target"].get("physical_type") or "",
                source_kind=datasource.type,
            )
            empty_reason = empty_domain_reason(probe_evidence)
            if mode == "confirm_available":
                if empty_reason:
                    skipped_repairs.append(receipt(item, "skipped", reason_code=empty_reason, type_evidence=probe_evidence))
                    continue
                if probe_evidence.get("status") != "confirmed":
                    # 系统推荐不能被包装为人工语义声明，从而把混合原生值确认为文本。
                    rejected_repairs.append(receipt(
                        item, "rejected", reason_code="type_not_confirmed", type_evidence=probe_evidence,
                    ))
                    continue
            recommended = str(probe_evidence.get("recommended_type") or "").strip()
            # 推荐值是**治理类型**（varchar/double/date…），family 要的是**语义族**
            # （text/numeric/date/timestamp/boolean/identifier）——换算只认下面这张显式表。
            item["family"] = _GOVERNANCE_TYPE_TO_SEMANTIC_FAMILY.get(recommended.lower(), "")
            if not item["family"]:
                rejected_repairs.append(receipt(
                    item, "rejected", reason=f"值域画像推荐类型 {recommended or '未知'} 无法换算成语义族",
                    reason_code="unsupported_profile_type", type_evidence=probe_evidence,
                ))
                continue
        item["semantics"] = normalize_agent_type_semantics({
            "family": item["family"],
            "reason": item["reason"] or "按字段值域画像修正类型",
            "evidence": item["evidence"] or [f"值域画像推荐 {item['family']}"],
        })
        updated, evidence_result, confirmed = _apply_type_repair_to_target(
            item["target"],
            semantics=item["semantics"],
            accumulator=item["accumulator"],
            datasource_type=datasource.type,
        )
        if not confirmed:
            rejected_repairs.append(receipt(
                item, "rejected", reason_code=empty_domain_reason(evidence_result) or "type_not_confirmed",
                type_evidence=evidence_result,
            ))
            continue
        updated_items.append({
            **item,
            "updated": updated,
            "type_evidence": evidence_result,
        })

    if rejected_repairs:
        receipts = [*rejected_repairs, *skipped_repairs, *(
            receipt(item, "not_applied", reason_code="atomic_batch_rejected") for item in updated_items
        )]
        return {"updated_fields": [], "rejected_repairs": rejected_repairs, "skipped_repairs": skipped_repairs,
                "receipts": sorted(receipts, key=lambda item: item["repair_index"])}

    updated_fields: List[Dict[str, Any]] = []
    receipts = list(skipped_repairs)
    for item in updated_items:
        updated = item["updated"]
        updated["user_edited"] = True
        updated["type_correction"] = {
            "family": str(item["semantics"].get("family") or ""),
            "reason": str(item["semantics"].get("reason") or ""),
            "evidence": list(item["semantics"].get("evidence") or []),
            "corrected_from": str(
                item["target"].get("type") or item["target"].get("data_type") or ""
            ).strip(),
            "corrected_to": str(updated.get("data_type") or "").strip(),
            "edited_at": _now_iso(),
        }
        columns = [dict(column) for column in (item["schema"].columns or []) if isinstance(column, dict)]
        columns[item["target_index"]] = updated
        item["schema"].columns = columns
        _mark_user_edited(item["schema"])
        await _mirror_column_to_logical_tables(db, datasource, item["schema"], updated)
        cascade = await _cascade_column_type_to_ontology(
            db,
            project_id=int(datasource.project_id),
            datasource_id=int(datasource.id),
            table_name=item["table_name"],
            field_name=item["column_name"],
            new_data_type=updated.get("data_type") or "",
        )
        updated_fields.append({
            "table_name": item["table_name"],
            "column_name": updated.get("name") or updated.get("field_name") or item["column_name"],
            "family": str(item["semantics"].get("family") or ""),
            "data_type": updated.get("data_type"),
            "type_evidence": item["type_evidence"],
            "user_edited": True,
            "cascade": cascade,
        })
        receipts.append(receipt(item, "confirmed", data_type=updated.get("data_type")))
    await db.flush()
    return {"updated_fields": updated_fields, "rejected_repairs": [], "skipped_repairs": skipped_repairs,
            "receipts": sorted(receipts, key=lambda item: item["repair_index"])}


async def remove_file_table(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    reason: str | None = None,
) -> Dict[str, Any]:
    """平台侧移除识别错误的表：删结构/行/关系事实，登记排除，不动原始文件。"""
    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    variants = _table_name_variants(schema)
    folded = {_fold(value) for value in variants}
    datasource_id = int(datasource.id)

    rows_deleted = await db.execute(
        sa_delete(DatasourceRow).where(
            DatasourceRow.datasource_id == datasource_id,
            DatasourceRow.table_name == schema.table_name,
        )
    )

    fact_rows = (
        await db.execute(
            select(SourceRelationshipFact).where(
                SourceRelationshipFact.project_id == int(datasource.project_id),
                (
                    (
                        SourceRelationshipFact.source_datasource_id == datasource_id
                    )
                    & (SourceRelationshipFact.source_table_name.in_(variants))
                )
                | (
                    (SourceRelationshipFact.target_datasource_id == datasource_id)
                    & (SourceRelationshipFact.target_table_name.in_(variants))
                ),
            )
        )
    ).scalars().all()
    for fact in fact_rows:
        await db.delete(fact)

    review_rows = (
        await db.execute(
            select(RelationshipCandidateReview).where(
                RelationshipCandidateReview.project_id == int(datasource.project_id),
                (
                    (
                        RelationshipCandidateReview.source_datasource_id == datasource_id
                    )
                    & (RelationshipCandidateReview.source_table_name.in_(variants))
                )
                | (
                    (RelationshipCandidateReview.target_datasource_id == datasource_id)
                    & (RelationshipCandidateReview.target_table_name.in_(variants))
                ),
            )
        )
    ).scalars().all()
    for review in review_rows:
        await db.delete(review)

    logical_rows = (
        await db.execute(
            select(ConfirmedLogicalTable).where(
                ConfirmedLogicalTable.data_source_id == datasource_id,
                ConfirmedLogicalTable.name.in_(variants),
            )
        )
    ).scalars().all()
    for logical in logical_rows:
        await db.delete(logical)

    candidate_rows = (
        await db.execute(
            select(LogicalTableCandidate).where(
                LogicalTableCandidate.data_source_id == datasource_id,
                LogicalTableCandidate.sheet_name.in_(variants),
            )
        )
    ).scalars().all()
    for candidate in candidate_rows:
        await db.delete(candidate)

    asset_rows = (
        await db.execute(
            select(PhysicalAsset).where(
                PhysicalAsset.data_source_id == datasource_id,
                (
                    PhysicalAsset.sheet_name.in_(variants)
                    | PhysicalAsset.table_name.in_(variants)
                ),
            )
        )
    ).scalars().all()
    for asset in asset_rows:
        await db.delete(asset)

    await db.delete(schema)

    # 2026-11-07（真机项目 64）：删表后引用它的字段映射**必须**标记失效，
    # 否则会出现三类脏状态：①映射指向已不存在的表；②样例试跑报
    # `source_schema_not_found` 却挂在"待验证/未通过"里永远清不掉；③发布检查一直红。
    # 口径沿用 `datasource_purge`（2026-10-09 删除联动口径 §2 B：标记失效、保留行可追溯）。
    from sqlalchemy import update as sa_update

    from app.models import FieldMappingReviewCandidate, OntologyFieldMapping
    from app.time_utils import utc_now

    suppress_reason = "来源表已删除（table_deleted），该映射来源不再存在。"
    now = utc_now()
    suppressed = await db.execute(
        sa_update(OntologyFieldMapping)
        .where(
            OntologyFieldMapping.project_id == int(datasource.project_id),
            OntologyFieldMapping.datasource_id == datasource_id,
            OntologyFieldMapping.table_name.in_(variants),
            OntologyFieldMapping.scope_suppressed.is_(False),
        )
        .values(
            scope_suppressed=True,
            scope_suppressed_reason=suppress_reason,
            scope_suppressed_at=now,
        )
    )
    suppressed_mapping_count = max(0, int(getattr(suppressed, "rowcount", 0) or 0))
    superseded_reviews = await db.execute(
        sa_update(FieldMappingReviewCandidate)
        .where(
            FieldMappingReviewCandidate.project_id == int(datasource.project_id),
            FieldMappingReviewCandidate.datasource_id == datasource_id,
            FieldMappingReviewCandidate.table_name.in_(variants),
            FieldMappingReviewCandidate.status == "pending",
        )
        .values(
            status="superseded",
            reject_reason=suppress_reason,
            resolved_at=now,
            updated_at=now,
        )
    )
    superseded_review_count = max(0, int(getattr(superseded_reviews, "rowcount", 0) or 0))

    config = dict(datasource.config or {})
    excluded = [str(item).strip() for item in (config.get("schema_recognition_excluded_source_names") or []) if str(item).strip()]
    added: List[str] = []
    for value in variants:
        if _fold(value) not in {_fold(item) for item in excluded}:
            excluded.append(value)
            added.append(value)
    config["schema_recognition_excluded_source_names"] = excluded
    datasource.config = config
    await db.flush()
    logger.info(
        "file table removed datasource=%s table=%s variants=%s reason=%s",
        datasource_id,
        schema.table_name,
        added,
        reason,
    )
    return {
        "removed_table": schema.table_name,
        "removed_rows": int((rows_deleted.rowcount or 0) if hasattr(rows_deleted, "rowcount") else 0),
        "removed_relationship_facts": len(fact_rows),
        "removed_candidate_reviews": len(review_rows),
        "removed_logical_tables": len(logical_rows),
        "excluded_source_names": added,
        # 引用该表的字段映射已按删除联动口径标记失效（scope_suppressed），
        # 并同步 supersede 待处理的映射复核候选；返回计数供工具如实转述。
        "suppressed_field_mappings": suppressed_mapping_count,
        "superseded_mapping_reviews": superseded_review_count,
    }


_COLUMN_TYPE_ALIASES = {
    "string": "string",
    "varchar": "string",
    "text": "string",
    "char": "string",
    "int": "int",
    "integer": "int",
    "bigint": "bigint",
    "long": "bigint",
    "double": "double",
    "float": "double",
    "number": "double",
    "decimal": "decimal",
    "numeric": "decimal",
    "boolean": "boolean",
    "bool": "boolean",
    "date": "date",
    "timestamp": "timestamp",
    "datetime": "timestamp",
}


def _normalize_column_type(value: Any) -> str:
    """把字段类型收敛到平台契约里的家族名（与 field_type_contract 同一套口径）。"""

    raw = str(value or "string").strip().casefold()
    normalized = _COLUMN_TYPE_ALIASES.get(raw)
    if normalized is None:
        raise ValueError(
            f"不支持的字段类型 {value!r}；可用：{', '.join(sorted(set(_COLUMN_TYPE_ALIASES)))}"
        )
    return normalized


async def add_file_table_column(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    column_name: str,
    data_type: Any = "string",
    display_name: str | None = None,
    semantic_description: str | None = None,
    comment: str | None = None,
    nullable: bool = True,
    default_value: Any = None,
) -> Dict[str, Any]:
    """给托管表**追加一个字段**（只加结构，不动已有行数据）。

    本体新增属性、而数据源没有对应列时用它：不重建数据源、不动字段映射链。
    - `nullable=False` 必须同时给 `default_value`，平台会把默认值回填到已有活动行
      （否则已有行立刻违反「非空」约束，质量检查会红）。
    - 只声明结构、不编造行数据：不给默认值时已有行保持原样（该字段为空）。
    """

    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    require_mutable_table_contract(schema)
    name = str(column_name or "").strip()
    if not name:
        raise ValueError("字段名不能为空")
    wanted = _fold(name)
    columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
    for column in columns:
        if _fold(column.get("name") or column.get("field_name") or column.get("column_name")) == wanted:
            raise ValueError(f"表中已存在字段 {name}")
    normalized_type = _normalize_column_type(data_type)
    is_nullable = bool(nullable)
    if not is_nullable and default_value is None:
        raise ValueError(
            f"新增非空字段 {name} 必须提供默认值（已有行会立刻违反非空约束）；"
            "确实要留空请改回 nullable=true"
        )

    column: Dict[str, Any] = {
        "name": name,
        "type": normalized_type,
        "data_type": normalized_type,
        "nullable": is_nullable,
        "user_edited": True,
    }
    if display_name is not None:
        column["display_name"] = str(display_name).strip()
    if semantic_description is not None:
        column["semantic_description"] = str(semantic_description).strip()
    if comment is not None:
        column["comment"] = str(comment).strip()
    columns.append(column)
    schema.columns = columns
    _mark_user_edited(schema)

    backfilled = 0
    if default_value is not None:
        rows = (
            await db.execute(
                select(DatasourceRow).where(
                    DatasourceRow.datasource_id == int(datasource.id),
                    DatasourceRow.table_name == schema.table_name,
                    DatasourceRow.row_state != "deleted",
                )
            )
        ).scalars().all()
        for row in rows:
            data = decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None))
            if name in data:
                continue
            data[name] = default_value
            row.row_data, metadata = encode_persisted_row(data)
            row.source_row_ref = {**dict(row.source_row_ref or {}), 'typed_values': metadata}
            row.row_hash = _canonical_row_hash(row_to_json_safe(data))
            row.row_version = int(row.row_version or 1) + 1
            backfilled += 1
    mark_locked_type_profile_stale(schema)
    await db.flush()
    logger.info(
        "file table column added datasource=%s table=%s column=%s type=%s backfilled=%s",
        datasource.id,
        schema.table_name,
        name,
        normalized_type,
        backfilled,
    )
    return {
        "table_name": schema.table_name,
        "added_field": column,
        "backfilled_row_count": backfilled,
        "user_edited": True,
    }


async def _drop_column_from_logical_tables(
    db: AsyncSession,
    datasource: DataSource,
    schema: TableSchema,
    column_name: str,
) -> int:
    """把已删除的字段从「已确认逻辑表」列清单里一并移除，避免幽灵列。"""

    variants = _table_name_variants(schema)
    wanted = _fold(column_name)
    removed = 0
    rows = (
        await db.execute(
            select(ConfirmedLogicalTable).where(
                ConfirmedLogicalTable.data_source_id == int(datasource.id),
                ConfirmedLogicalTable.name.in_(variants),
            )
        )
    ).scalars().all()
    for row in rows:
        columns = [dict(column) for column in (row.columns or []) if isinstance(column, dict)]
        kept = [
            column
            for column in columns
            if _fold(column.get("name") or column.get("field_name") or column.get("column_name"))
            != wanted
        ]
        if len(kept) != len(columns):
            row.columns = kept
            removed += len(columns) - len(kept)
    return removed


async def remove_file_table_column(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema: TableSchema,
    column_name: str,
    reason: str | None = None,
) -> Dict[str, Any]:
    """从托管表**删除一个字段**：删结构 + 抹掉已有行里的该键 + 报告受影响的字段映射。

    这是破坏性动作（行里的值不可恢复），调用方必须先取得用户确认。
    - 主键字段不许直接删：先清主键，避免身份规则被悄悄破坏。
    - 字段映射事实**不静默删除**，只如实回报条数（与 `remove_file_table` 同一口径），
      让覆盖度/映射检查把它暴露出来，由用户/AI 决定怎么处置。
    """

    await _lock_curated_tables(db, int(datasource.id), {schema.id})
    require_mutable_table_contract(schema)
    name = str(column_name or "").strip()
    if not name:
        raise ValueError("字段名不能为空")
    wanted = _fold(name)
    columns = [dict(column) for column in (schema.columns or []) if isinstance(column, dict)]
    matched: Dict[str, Any] | None = None
    for column in columns:
        if _fold(column.get("name") or column.get("field_name") or column.get("column_name")) == wanted:
            matched = column
            break
    if matched is None:
        raise ValueError(f"表中不存在字段 {name}")
    primary_key = {_fold(field) for field in (schema.primary_key or []) if str(field).strip()}
    if wanted in primary_key:
        raise ValueError(f"字段 {name} 是表主键，不能直接删除；请先清除或调整主键")

    schema.columns = [column for column in columns if column is not matched]
    _mark_user_edited(schema)

    rows = (
        await db.execute(
            select(DatasourceRow).where(
                DatasourceRow.datasource_id == int(datasource.id),
                DatasourceRow.table_name == schema.table_name,
            )
        )
    ).scalars().all()
    affected = 0
    for row in rows:
        data = decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None))
        if name not in data:
            continue
        data.pop(name, None)
        row.row_data, metadata = encode_persisted_row(data)
        row.source_row_ref = {**dict(row.source_row_ref or {}), 'typed_values': metadata}
        row.row_hash = _canonical_row_hash(row_to_json_safe(data))
        row.row_version = int(row.row_version or 1) + 1
        affected += 1

    mapping_count = int(
        await db.scalar(
            select(func.count(OntologyFieldMapping.id)).where(
                OntologyFieldMapping.datasource_id == int(datasource.id),
                OntologyFieldMapping.table_name == schema.table_name,
                OntologyFieldMapping.field_name == name,
            )
        )
        or 0
    )
    logical_removed = await _drop_column_from_logical_tables(db, datasource, schema, name)
    mark_locked_type_profile_stale(schema)
    await db.flush()
    logger.info(
        "file table column removed datasource=%s table=%s column=%s rows=%s mappings=%s reason=%s",
        datasource.id,
        schema.table_name,
        name,
        affected,
        mapping_count,
        reason,
    )
    return {
        "table_name": schema.table_name,
        "removed_field": name,
        "affected_row_count": affected,
        "affected_field_mapping_count": mapping_count,
        "removed_logical_table_columns": logical_removed,
        "user_edited": True,
    }


def list_excluded_source_names(datasource: DataSource) -> List[str]:
    config = datasource.config or {}
    return [
        str(item).strip()
        for item in (config.get("schema_recognition_excluded_source_names") or [])
        if str(item).strip()
    ]


def restore_excluded_source_name(datasource: DataSource, name: str) -> List[str]:
    """撤销排除登记：重新解析文件后该表会重新生成（原始文件保留）。"""
    wanted = _fold(name)
    config = dict(datasource.config or {})
    kept: List[str] = []
    restored = False
    for item in config.get("schema_recognition_excluded_source_names") or []:
        value = str(item).strip()
        if value and _fold(value) == wanted:
            restored = True
            continue
        if value:
            kept.append(value)
    config["schema_recognition_excluded_source_names"] = kept
    datasource.config = config
    return {"restored": restored, "excluded_source_names": kept}


async def _mirror_table_comment_to_logical_tables(
    db: AsyncSession,
    datasource: DataSource,
    schema: TableSchema,
) -> None:
    """同步表注释到旧源分析路径的 ConfirmedLogicalTable（如存在），避免视图分叉。"""
    variants = _table_name_variants(schema)
    rows = (
        await db.execute(
            select(ConfirmedLogicalTable).where(
                ConfirmedLogicalTable.data_source_id == int(datasource.id),
                ConfirmedLogicalTable.name.in_(variants),
            )
        )
    ).scalars().all()
    for row in rows:
        if schema.table_comment:
            row.display_name = schema.table_comment


async def _mirror_column_to_logical_tables(
    db: AsyncSession,
    datasource: DataSource,
    schema: TableSchema,
    updated: Dict[str, Any],
) -> None:
    variants = _table_name_variants(schema)
    wanted = _fold(updated.get("name") or updated.get("field_name") or "")
    rows = (
        await db.execute(
            select(ConfirmedLogicalTable).where(
                ConfirmedLogicalTable.data_source_id == int(datasource.id),
                ConfirmedLogicalTable.name.in_(variants),
            )
        )
    ).scalars().all()
    for row in rows:
        columns = [dict(column) for column in (row.columns or []) if isinstance(column, dict)]
        for column in columns:
            name = _fold(column.get("name") or column.get("field_name") or "")
            if name != wanted:
                continue
            if updated.get("display_name") is not None:
                column["display_name"] = updated["display_name"]
            if updated.get("semantic_description") is not None:
                column["semantic_description"] = updated["semantic_description"]
            if updated.get("comment") is not None:
                column["comment"] = updated["comment"]
            if updated.get("data_type") is not None:
                column["type"] = updated["data_type"]
                column["data_type"] = updated["data_type"]
            if isinstance(updated.get("type_evidence"), dict):
                column["type_evidence"] = updated["type_evidence"]
            column["user_edited"] = True
        row.columns = columns


async def _cascade_column_type_to_ontology(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    field_name: str,
    new_data_type: str,
) -> Dict[str, int]:
    """列类型修正后级联更新本体属性 data_type 与字段映射 raw_payload。

    只改平台侧元数据（OntologyAttribute.data_type / source_field_refs.field_type
    / OntologyFieldMapping.raw_payload），不重建数据行、不重算映射类型。
    映射类型的重算留给后续的映射编译阶段。
    """
    datasource_id = int(datasource_id)
    table_key = str(table_name or "").strip().casefold()
    field_key = str(field_name or "").strip().casefold()

    # 1. 更新本体属性
    attr_rows = (
        await db.execute(
            select(OntologyAttribute)
            .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
            .where(OntologyEntity.project_id == int(project_id))
        )
    ).scalars().all()

    updated_attr_count = 0
    from services.generated_identity_attribute_contract import is_generated_identity_attribute
    fixed_target_type_ids = {
        attr.id for attr in attr_rows
        if is_generated_identity_attribute(attr)
        or (attr.constraint_spec or {}).get("enum")
        or (attr.constraint_spec or {}).get("enum_dictionary")
    }
    for attr in attr_rows:
        refs = attr.source_field_refs
        if not isinstance(refs, dict):
            continue
        fields = refs.get("fields")
        if not isinstance(fields, list):
            continue
        matched = False
        for f in fields:
            if not isinstance(f, dict):
                continue
            if (
                int(f.get("datasource_id") or 0) == datasource_id
                and str(f.get("table_name") or "").strip().casefold() == table_key
                and str(f.get("field_name") or "").strip().casefold() == field_key
            ):
                f["field_type"] = new_data_type
                matched = True
        if matched:
            if attr.id not in fixed_target_type_ids:
                attr.data_type = new_data_type
            attr.source_field_refs = refs
            updated_attr_count += 1

    # 2. 更新字段映射的 raw_payload
    mapping_rows = (
        await db.execute(
            select(OntologyFieldMapping).where(
                OntologyFieldMapping.project_id == int(project_id),
                OntologyFieldMapping.datasource_id == datasource_id,
                func.lower(OntologyFieldMapping.table_name) == table_key,
                func.lower(OntologyFieldMapping.field_name) == field_key,
            )
        )
    ).scalars().all()

    updated_mapping_count = 0
    for mapping in mapping_rows:
        raw = dict(mapping.raw_payload or {})
        source = dict(raw.get("source") or {})
        if source:
            source["field_type"] = new_data_type
        target = dict(raw.get("target") or {})
        if target:
            if mapping.attribute_id not in fixed_target_type_ids:
                target["target_type_final"] = new_data_type
        raw["source"] = source
        raw["target"] = target
        mapping.raw_payload = raw
        updated_mapping_count += 1

    return {
        "updated_attribute_count": updated_attr_count,
        "updated_mapping_count": updated_mapping_count,
    }


__all__ = [
    "FILE_CURATION_TYPES",
    "add_file_table_column",
    "find_file_table_schema",
    "list_excluded_source_names",
    "load_curatable_datasource",
    "remove_file_table",
    "remove_file_table_column",
    "restore_excluded_source_name",
    "update_file_table_column",
    "update_file_table_column_type",
    "update_file_table_column_types_batch",
    "update_file_table_comment",
]
