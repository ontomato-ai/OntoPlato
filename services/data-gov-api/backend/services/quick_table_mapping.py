"""数据源树「一键映射为本体对象」：按**选中的表**做确定性 1:1 直映建模。

背景（2026-09-29 用户需求）：手动建模此前主要面向文件型数据源（整源预填），
数据库类型的表在资源树里没有直接入口。这里把「整源 1:1 直映」细化到**表粒度**，
并支持跨数据源多选：

- 复用 `direct_mapping_proposal.generate_direct_mapping_proposal` 生成整源提案，
  再按用户选中的表裁剪（对象/属性/关系/业务域），保证对象命名、身份规则、外键候选
  与既有直映链路**完全同口径**，不新造第二套命名/推导规则；
- 关系只保留两端都「会存在」的候选：本次选中的表（将新建）或本体里已有对象（复用），
  且至少一端在本次选中——否则写入侧会因「本体对象不存在」整批拒写；
- 端点对象已存在的同名关系不再重写（只汇报「已存在」），避免把用户在别处改过的
  关系规则用提案默认值覆盖回去；
- 不在建模范围（被排除）或在范围清单里定位不到的表，在预览阶段就如实标出并跳过，
  而不是让整个数据源写入失败。

`preview_table_mapping` 只读；`commit_table_mapping` 逐数据源确定性写入并逐源汇报，
单个数据源失败不影响其它数据源已经写入的结果（每个数据源自带事务边界）。
"""
from __future__ import annotations

import logging
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from services.direct_mapping_commit import commit_direct_mapping
from services.direct_mapping_proposal import generate_direct_mapping_proposal
from services.ontology_modeling_scope import ModelingScopeError
from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

logger = logging.getLogger(__name__)

ENGINE_KEY = "quick_table_mapping/v1"

STATUS_CREATE = "create"
STATUS_REUSE = "reuse"
STATUS_SKIPPED = "skipped"

STATUS_LABELS = {
    STATUS_CREATE: "将新建对象",
    STATUS_REUSE: "复用已有对象",
    STATUS_SKIPPED: "跳过",
}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _norm_key(value: Any) -> str:
    """对象键归一：只留字母数字，用于「同名关系是否已存在」的比较。"""
    return "".join(ch for ch in _text(value).lower() if ch.isalnum())


def normalize_selections(selections: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """把前端的选择收敛成 `[{datasource_id, table_names}]`：按数据源合并、去重且保序。"""
    merged: dict[int, list[str]] = {}
    order: list[int] = []
    for raw in selections or []:
        if not isinstance(raw, Mapping):
            continue
        try:
            datasource_id = int(raw.get("datasource_id") or 0)
        except (TypeError, ValueError):
            continue
        if datasource_id <= 0:
            continue
        raw_names = raw.get("table_names")
        if isinstance(raw_names, str):
            raw_names = [raw_names]
        if not isinstance(raw_names, (list, tuple)):
            continue
        if datasource_id not in merged:
            merged[datasource_id] = []
            order.append(datasource_id)
        bucket = merged[datasource_id]
        for name in raw_names:
            text = _text(name)
            if text and text not in bucket:
                bucket.append(text)
    return [
        {"datasource_id": datasource_id, "table_names": merged[datasource_id]}
        for datasource_id in order
        if merged[datasource_id]
    ]


def _empty_summary() -> dict[str, int]:
    return {
        "table_count": 0,
        "create_entity_count": 0,
        "reuse_entity_count": 0,
        "attribute_count": 0,
        "new_attribute_count": 0,
        "relationship_count": 0,
        "existing_relationship_count": 0,
        "skipped_table_count": 0,
    }


async def _classify_scope(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    table_names: Sequence[str],
    scope_hash: str,
) -> tuple[set[str], dict[str, str]]:
    """用写入门禁同一套范围校验，返回 (可写入的表, {被挡下的表: 原因})。

    直接复用 `OntologyModelingScopeGuard.validate_refs`（写入侧用的就是它），
    避免预览与写入两套口径——预览说能写、写入却被拒是最伤人的体验。
    """
    names = [_text(name) for name in table_names if _text(name)]
    if not names:
        return set(), {}
    refs = [{"datasource_id": int(datasource_id), "table_name": name} for name in names]
    try:
        await OntologyModelingScopeGuard(db).validate_refs(
            project_id=int(project_id),
            refs=refs,
            expected_scope_hash=scope_hash or None,
            read_only=True,
        )
    except ModelingScopeError as error:
        details = error.details or {}
        blocked: dict[str, str] = {}
        for item in details.get("excluded_refs") or []:
            name = _text(item.get("table_name")) if isinstance(item, Mapping) else ""
            if name:
                blocked[name] = "该表被排除在建模范围外，可在数据源树的「建模范围」里恢复后重试"
        for item in details.get("unresolved_refs") or []:
            name = _text(item.get("table_name")) if isinstance(item, Mapping) else ""
            if name:
                blocked[name] = "在当前项目建模范围清单里找不到该表，请先重新识别结构"
        if not blocked:
            reason = _text(error.message) or "建模范围校验未通过"
            blocked = {name: reason for name in names}
        # 只挡下有问题的表：同一次选择里的其它表照常可写（范围门禁是按引用逐条判的）
        return {name for name in names if name not in blocked}, blocked
    except Exception as error:  # noqa: BLE001 - 范围服务异常不阻断预览，按「全挡下」如实汇报
        logger.warning("读取建模范围失败: %s", error)
        reason = f"读取建模范围失败：{_text(error) or error.__class__.__name__}"
        return set(), {name: reason for name in names}
    return set(names), {}


async def _load_existing_relationship_pairs(
    db: AsyncSession,
    *,
    project_id: int,
) -> set[tuple[str, str]]:
    """当前本体里已存在的关系端点对（归一后的对象键），用于跳过重写。"""
    from app.models import OntologyEntity, OntologyModel, OntologyRelationship

    model_id = (
        await db.execute(
            select(OntologyModel.id)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if model_id is None:
        return set()
    entities = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(model_id),
            )
        )
    ).scalars().all()
    key_by_id = {int(row.id): _norm_key(row.entity_key) for row in entities}
    relationships = (
        await db.execute(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == int(project_id),
                OntologyRelationship.ontology_id == int(model_id),
            )
        )
    ).scalars().all()
    pairs: set[tuple[str, str]] = set()
    for row in relationships:
        source_key = key_by_id.get(int(row.source_entity_id or 0), "")
        target_key = key_by_id.get(int(row.target_entity_id or 0), "")
        if source_key and target_key:
            pairs.add((source_key, target_key))
    return pairs


async def _load_missing_field_descriptions(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_names: Sequence[str],
) -> dict[str, list[str]]:
    """哪些表的哪些字段缺少「正式字段说明」（**写入前就要看清的风险**）。

    口径与写入侧 `_expand_source_field_attribute_batches` 的
    `source_field_semantics_missing` 一致：`semantic_description` / `comment` 至少有一个；
    缺了它整张表的字段批次会被门禁**整批拒写**（不是丢几个字段），所以预览就要如实标出，
    否则用户点完确认只会收到一句「未通过校验」。
    """
    from app.models import TableSchema
    from services.synthetic_row_identity import is_synthetic_source_field

    names = [_text(name) for name in table_names if _text(name)]
    if not names:
        return {}
    rows = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(datasource_id),
                TableSchema.table_name.in_(names),
            )
        )
    ).scalars().all()
    missing: dict[str, list[str]] = {}
    for row in rows:
        table_name = _text(row.table_name)
        names_missing: list[str] = []
        for column in row.columns or []:
            if not isinstance(column, Mapping) or is_synthetic_source_field(column):
                continue
            field_name = _text(column.get("name") or column.get("field_name") or column.get("column_name"))
            if not field_name:
                continue
            description = _text(column.get("semantic_description") or column.get("comment"))
            if not description:
                names_missing.append(field_name)
        if names_missing:
            missing[table_name] = names_missing
    return missing


def _table_row(entity: Mapping[str, Any], table_name: str) -> dict[str, Any]:
    attributes = [item for item in (entity.get("attributes") or []) if isinstance(item, Mapping)]
    existing_attributes = [item for item in attributes if item.get("existing_attribute") is True]
    is_existing = bool(entity.get("existing"))
    identity_fields = [_text(field) for field in (entity.get("primary_keys") or []) if _text(field)]
    return {
        "table_name": table_name,
        "class_name": _text(entity.get("class_name")),
        "name_zh": _text(entity.get("name_zh")) or table_name,
        "table_comment": _text(entity.get("description")),
        "status": STATUS_REUSE if is_existing else STATUS_CREATE,
        "status_label": STATUS_LABELS[STATUS_REUSE if is_existing else STATUS_CREATE],
        "existing_entity": is_existing,
        "attribute_count": len(attributes),
        "new_attribute_count": len(attributes) - len(existing_attributes),
        "existing_attribute_count": len(existing_attributes),
        "identity_field_count": len(identity_fields),
        "identity_fields": identity_fields,
        "domain": _text(entity.get("domain")) or "默认域",
    }


async def _resolve_ontology_id(db: AsyncSession, *, project_id: int, ontology_id: int) -> int:
    """没传本体 id 时取项目最近的本体。

    资源树的右键入口只知道表，不知道当前本体 id（项目可能还没建本体、也可能已有多版）；
    这里按「项目最近一版本体」解析，才能让提案读到本体里已有的对象并标 reuse——
    否则同一个对象会被再写一遍（用户改过的中文名会被表注释覆盖回原样）。
    """
    if int(ontology_id or 0) > 0:
        return int(ontology_id)
    from app.models import OntologyModel

    model_id = (
        await db.execute(
            select(OntologyModel.id)
            .where(OntologyModel.project_id == int(project_id))
            .order_by(OntologyModel.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return int(model_id or 0)


async def _build_source_plan(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    ontology_id: int,
    table_names: Sequence[str],
    existing_pairs: set[tuple[str, str]],
) -> dict[str, Any]:
    """单个数据源的「选中表 → 本体对象」计划（只读，不写库）。"""
    plan: dict[str, Any] = {
        "datasource_id": int(datasource_id),
        "datasource_name": "",
        "datasource_type": "",
        "success": True,
        "error": "",
        "tables": [],
        "skipped_tables": [],
        "relationships": [],
        "existing_relationships": [],
        "entities": [],
        "domains": [],
        "summary": _empty_summary(),
    }
    proposal = await generate_direct_mapping_proposal(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        ontology_id=await _resolve_ontology_id(
            db, project_id=int(project_id), ontology_id=int(ontology_id or 0)
        ) or None,
        include_expected_match=False,
    )
    if proposal.get("success") is False:
        error = _text(proposal.get("error")) or "直映提案生成失败"
        plan["success"] = False
        plan["error"] = error
        plan["skipped_tables"] = [
            {"table_name": _text(name), "reason": error}
            for name in table_names
            if _text(name)
        ]
        plan["summary"]["skipped_table_count"] = len(plan["skipped_tables"])
        return plan

    plan["datasource_name"] = _text(proposal.get("datasource_name"))
    plan["datasource_type"] = _text(proposal.get("datasource_type"))
    scope_hash = _text(proposal.get("scope_hash"))
    requested = [_text(name) for name in table_names if _text(name)]
    in_scope, blocked = await _classify_scope(
        db,
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        table_names=requested,
        scope_hash=scope_hash,
    )

    entities_by_table: dict[str, Mapping[str, Any]] = {}
    for entity in proposal.get("entities") or []:
        if not isinstance(entity, Mapping):
            continue
        table = _text(entity.get("table_name"))
        if table:
            entities_by_table[table] = entity

    class_by_table: dict[str, str] = {}
    existing_tables: set[str] = set()
    for table, entity in entities_by_table.items():
        class_name = _text(entity.get("class_name"))
        if class_name:
            class_by_table[table] = class_name
        if entity.get("existing"):
            existing_tables.add(table)

    selected_tables: list[str] = []
    for name in requested:
        if name in blocked:
            plan["skipped_tables"].append({"table_name": name, "reason": blocked[name]})
            continue
        if name not in in_scope:
            continue
        entity = entities_by_table.get(name)
        if entity is None:
            plan["skipped_tables"].append({
                "table_name": name,
                "reason": "提案里没有这张表的对象候选（可能是空表，或字段都被排除）",
            })
            continue
        selected_tables.append(name)
        plan["entities"].append(dict(entity))
        plan["tables"].append(_table_row(entity, name))

    # 字段说明门禁：缺说明的表在写入侧会被整批拒写，这里先挪进「跳过」并给出可执行的下一步
    missing_descriptions = await _load_missing_field_descriptions(
        db, datasource_id=int(datasource_id), table_names=selected_tables
    )
    if missing_descriptions:
        kept_entities: list[dict[str, Any]] = []
        kept_tables: list[dict[str, Any]] = []
        for entity, row in zip(plan["entities"], plan["tables"]):
            table_name = _text(row.get("table_name"))
            missing_fields = missing_descriptions.get(table_name) or []
            if not missing_fields:
                kept_entities.append(entity)
                kept_tables.append(row)
                continue
            sample = "、".join(missing_fields[:5])
            more = f" 等 {len(missing_fields)} 个" if len(missing_fields) > 5 else ""
            plan["skipped_tables"].append({
                "table_name": table_name,
                "reason": (
                    f"字段缺少正式字段说明（{sample}{more}），直映写入会被门禁拒写；"
                    "请先对该数据源执行「语义识别」或补字段注释后重试"
                ),
                "missing_fields": missing_fields,
            })
        plan["entities"] = kept_entities
        plan["tables"] = kept_tables
        selected_tables = [_text(row.get("table_name")) for row in kept_tables]

    selected_set = set(selected_tables)

    # 业务域：只留含本次选中表的域，并带上这些表的落库对象键
    for domain in proposal.get("domains") or []:
        if not isinstance(domain, Mapping):
            continue
        domain_name = _text(domain.get("name"))
        tables = [
            _text(item) for item in (domain.get("tables") or [])
            if _text(item) in selected_set
        ]
        if not domain_name or not tables:
            continue
        plan["domains"].append({
            "name": domain_name,
            "domain_key": domain_name,
            "name_zh": domain_name,
            "description": _text(domain.get("description")) or "由数据源 schema 确定性归组",
            "entity_keys": [class_by_table[item] for item in tables if item in class_by_table],
        })

    # 关系：两端都会存在（本次选中的表或本体已有对象），且至少一端在本次选中
    for candidate in proposal.get("relationships") or []:
        if not isinstance(candidate, Mapping):
            continue
        source_table = _text(candidate.get("source_table"))
        target_table = _text(candidate.get("target_table"))
        source_class = class_by_table.get(source_table, "")
        target_class = class_by_table.get(target_table, "")
        if not source_class or not target_class:
            continue
        if source_table not in selected_set and target_table not in selected_set:
            continue
        source_resolvable = source_table in selected_set or source_table in existing_tables
        target_resolvable = target_table in selected_set or target_table in existing_tables
        if not (source_resolvable and target_resolvable):
            continue
        payload = dict(candidate)
        # 端点对象键显式带上：写入侧对不在本次 payload 里的已有对象靠它解析，
        # 否则整条关系会因为「本体对象不存在」被丢弃或拒写。
        payload["source_class"] = source_class
        payload["target_class"] = target_class
        if (_norm_key(source_class), _norm_key(target_class)) in existing_pairs:
            plan["existing_relationships"].append(payload)
            continue
        plan["relationships"].append(payload)

    summary = plan["summary"]
    summary["table_count"] = len(plan["tables"])
    summary["create_entity_count"] = sum(1 for row in plan["tables"] if row["status"] == STATUS_CREATE)
    summary["reuse_entity_count"] = sum(1 for row in plan["tables"] if row["status"] == STATUS_REUSE)
    summary["attribute_count"] = sum(int(row["attribute_count"]) for row in plan["tables"])
    summary["new_attribute_count"] = sum(int(row["new_attribute_count"]) for row in plan["tables"])
    summary["relationship_count"] = len(plan["relationships"])
    summary["existing_relationship_count"] = len(plan["existing_relationships"])
    summary["skipped_table_count"] = len(plan["skipped_tables"])
    plan["scope_hash"] = scope_hash
    return plan


async def _build_plans(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    selections: Sequence[Mapping[str, Any]] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    normalized = normalize_selections(selections)
    if not normalized:
        return [], []
    existing_pairs = await _load_existing_relationship_pairs(db, project_id=int(project_id))
    plans: list[dict[str, Any]] = []
    for item in normalized:
        plans.append(
            await _build_source_plan(
                db,
                project_id=int(project_id),
                datasource_id=int(item["datasource_id"]),
                ontology_id=int(ontology_id or 0),
                table_names=item["table_names"],
                existing_pairs=existing_pairs,
            )
        )
    return plans, normalized


def _aggregate(plans: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    summary = _empty_summary()
    summary["datasource_count"] = len(plans)
    for plan in plans:
        plan_summary = plan.get("summary") or {}
        for key in ("table_count", "create_entity_count", "reuse_entity_count",
                    "attribute_count", "new_attribute_count", "relationship_count",
                    "existing_relationship_count", "skipped_table_count"):
            summary[key] += int(plan_summary.get(key) or 0)
    return summary


async def preview_table_mapping(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int = 0,
    selections: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """只读预览：选中的这些表会新建/复用哪些对象、带出哪些关系。"""
    plans, normalized = await _build_plans(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), selections=selections
    )
    if not normalized:
        return {"success": False, "error": "没有选择任何数据表"}
    warnings: list[str] = []
    for plan in plans:
        if plan.get("success") is False:
            label = plan.get("datasource_name") or "数据源 {}".format(plan.get("datasource_id"))
            warnings.append("{}：{}".format(label, plan.get("error")))
    summary = _aggregate(plans)
    return {
        "success": True,
        "engine": ENGINE_KEY,
        "project_id": int(project_id),
        "ontology_id": int(ontology_id or 0),
        "scope_hash": _text((plans[0].get("scope_hash") if plans else "")) or "",
        "datasources": plans,
        "summary": summary,
        "warnings": warnings,
    }


async def commit_table_mapping(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    ontology_id: int = 0,
    selections: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """按选中的表确定性写入本体；逐数据源提交，失败源不影响已写入的源。"""
    plans, normalized = await _build_plans(
        db, project_id=int(project_id), ontology_id=int(ontology_id or 0), selections=selections
    )
    if not normalized:
        return {"success": False, "error": "没有选择任何数据表"}

    results: list[dict[str, Any]] = []
    for plan in plans:
        datasource_id = int(plan.get("datasource_id") or 0)
        result: dict[str, Any] = {
            "datasource_id": datasource_id,
            "datasource_name": plan.get("datasource_name") or f"数据源 {datasource_id}",
            "success": True,
            "written": False,
            "entity_count": 0,
            "relationship_count": 0,
            "skipped_tables": plan.get("skipped_tables") or [],
            "error": "",
        }
        if plan.get("success") is False:
            result["success"] = False
            result["error"] = _text(plan.get("error")) or "直映提案生成失败"
            results.append(result)
            continue
        if not plan.get("entities"):
            result["error"] = ""
            result["message"] = "选中的表都不在建模范围或没有可用字段，未写入任何对象"
            results.append(result)
            continue
        commit_result = await commit_direct_mapping(
            db,
            project_id=int(project_id),
            datasource_id=datasource_id,
            user_id=int(user_id),
            entities=list(plan.get("entities") or []),
            relationships=list(plan.get("relationships") or []),
            domains=list(plan.get("domains") or []),
            scope_hash=_text(plan.get("scope_hash")),
        )
        if commit_result.get("success") is False:
            # 单个数据源失败不能把已写入的其它数据源一起回滚掉
            await db.rollback()
            result["success"] = False
            result["error"] = _text(commit_result.get("error")) or "写入本体失败"
            result["detail"] = commit_result
            results.append(result)
            continue
        await db.commit()
        result["written"] = True
        result["entity_count"] = int(commit_result.get("entity_count") or 0)
        result["relationship_count"] = int(commit_result.get("relationship_count") or 0)
        result["domain_count"] = int(commit_result.get("domain_count") or 0)
        results.append(result)

    failed = [item for item in results if item.get("success") is False]
    succeeded = [item for item in results if item.get("success") is True]
    written = [item for item in results if item.get("written")]
    summary = _aggregate(plans)
    summary["datasource_count"] = len(results)
    summary["succeeded_count"] = len(succeeded)
    summary["failed_count"] = len(failed)
    summary["written_datasource_count"] = len(written)
    summary["written_entity_count"] = sum(int(item.get("entity_count") or 0) for item in written)
    summary["written_relationship_count"] = sum(int(item.get("relationship_count") or 0) for item in written)

    if failed and not written:
        message = f"没有写入任何对象（{len(failed)} 个数据源失败）"
    elif failed:
        message = (
            f"已完成 {len(written)} 个数据源的映射"
            f"（{summary['written_entity_count']} 个对象、{summary['written_relationship_count']} 条关系），"
            f"{len(failed)} 个数据源失败"
        )
    elif written:
        message = "已映射 {} 张表{}".format(
            summary["table_count"],
            "：" + "、".join(
                part for part in (
                    f"新建 {summary['create_entity_count']} 个对象" if summary["create_entity_count"] else "",
                    f"复用 {summary['reuse_entity_count']} 个对象" if summary["reuse_entity_count"] else "",
                    f"新增 {summary['written_relationship_count']} 条关系" if summary["written_relationship_count"] else "",
                ) if part
            ) or "",
        )
    else:
        message = "选中的表都没有可写入的对象"

    return {
        "success": not failed,
        "engine": ENGINE_KEY,
        "project_id": int(project_id),
        "ontology_id": int(ontology_id or 0),
        "results": results,
        "failed": [
            {
                "datasource_id": item.get("datasource_id"),
                "datasource_name": item.get("datasource_name"),
                "error": item.get("error"),
                "detail": item.get("detail"),
            }
            for item in failed
        ],
        "summary": summary,
        "message": message,
    }
