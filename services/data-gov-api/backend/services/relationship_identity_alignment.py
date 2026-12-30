"""关系端点 ID 表达式的**确定性对齐**（2026-10-15 用户拍板「按你的建议全部整改」）。

问题（真机，项目 506）：发布检查报 `relationship_endpoint_identity_mismatch`
（「部分关系的连接字段与对象标识不一致」）并**阻断发布**，逐条只给「编辑关系」——
用户既看不懂、也不知道该怎么改。关系端点的 `from/to_id_expression` 应与两端对象
当前的身份规则一致，已声明的合法分表键也属于该规则。

为什么会悬空：对齐逻辑原先只存在于两个"写入时刻"
（`direct_mapping_commit._fill_relationship_identity_expressions`、Harness 工具侧
`_normalize_relationship_identity_expressions`）。**对象身份在这之后被改动**
（AI 建模里改身份 / 造数导入后来源重算 / 手工编辑对象标识）时，没有任何路径回填关系端点。

本模块提供两个调用点：
1. `align_relationship_identity_expressions(..., dry_run=False)`：发布候选创建前的**确定性收尾**
   （上游任何路径漏掉都在这里兜住，用户不再看到这条阻断）；
2. 身份规则写库后调用同一函数（更早一步，避免中间态不一致）。

口径（与写入门禁同一实现，不另算一套）：
- 只改 `from_id_expression` / `to_id_expression`；
- 只在**该端对象有身份表达式**时改；缺身份的对象保持原样（交由门禁报 `relationship_endpoint_identity_missing`，
  前端据此把用户指向"去给对象定唯一标识"，而不是让用户改关系）；
- `semantic_only` 关系跳过（往空规则里补表达式会让 `semantic_only_relationship_rule_forbidden` 拒写）。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from services.ontology_relationship_contract import non_materialized_relationship

logger = get_logger(__name__)


async def align_relationship_identity_expressions(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    dry_run: bool = False,
) -> dict[str, Any]:
    """把关系端点 ID 表达式对齐到对象当前身份规则；返回改动明细。"""

    from app.models import OntologyEntity, OntologyRelationship
    from services.direct_mapping_commit import (
        _fill_relationship_identity_expressions,
        _persisted_identity_rules_by_entity,
    )

    identities = await _persisted_identity_rules_by_entity(
        db, project_id=int(project_id), ontology_id=int(ontology_id)
    )
    rows = (
        await db.execute(
            select(OntologyRelationship)
            .where(
                OntologyRelationship.project_id == int(project_id),
                OntologyRelationship.ontology_id == int(ontology_id),
            )
            .order_by(OntologyRelationship.id.asc())
        )
    ).scalars().all()

    # 端点键：关系行只存 entity_id，展示/表达式对齐要用实体键（与快照同一口径）。
    entity_keys: dict[int, str] = {}
    entity_rows = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    for entity in entity_rows:
        key = str(getattr(entity, "entity_key", "") or "").strip()
        if key:
            entity_keys[int(entity.id)] = key

    payloads: list[dict[str, Any]] = []
    for row in rows:
        rule = row.relationship_rule if isinstance(row.relationship_rule, dict) else {}
        payloads.append({
            "relationship_key": str(row.relationship_key or ""),
            "materialization_mode": str(row.materialization_mode or ""),
            "relationship_definition": getattr(row, "relationship_definition", None),
            "source_entity_key": entity_keys.get(int(row.source_entity_id or 0), ""),
            "target_entity_key": entity_keys.get(int(row.target_entity_id or 0), ""),
            "relationship_rule": dict(rule),
        })

    _fill_relationship_identity_expressions(identities, payloads)

    aligned: list[dict[str, Any]] = []
    for row, payload in zip(rows, payloads):
        before = row.relationship_rule if isinstance(row.relationship_rule, dict) else {}
        after = payload["relationship_rule"]
        if dict(before) == after:
            continue
        aligned.append({
            "relationship_key": payload["relationship_key"],
            "from_id_expression": str(after.get("from_id_expression") or ""),
            "to_id_expression": str(after.get("to_id_expression") or ""),
            "before_from_id_expression": str(before.get("from_id_expression") or ""),
            "before_to_id_expression": str(before.get("to_id_expression") or ""),
        })
        if not dry_run:
            # JSON 列必须整体赋值才会标记为已改（就地改 dict 不触发脏检查）。
            row.relationship_rule = dict(after)

    if aligned and not dry_run:
        await db.flush()

    # 仍无法对齐的（该端对象没有身份规则）：不在这里糊表达式，交给门禁如实报缺。
    unresolvable = [
        {
            "relationship_key": payload["relationship_key"],
            "missing_endpoints": [
                endpoint
                for mode, endpoint in (
                    (payload["source_entity_key"], "source"),
                    (payload["target_entity_key"], "target"),
                )
                if not mode or mode.lower() not in identities
            ],
        }
        for payload in payloads
        if not non_materialized_relationship(payload)
    ]
    unresolvable = [item for item in unresolvable if item["missing_endpoints"]]

    result = {
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "dry_run": bool(dry_run),
        "identity_expression_count": len(identities),
        "aligned_count": len(aligned),
        "aligned": aligned,
        "unresolvable_count": len(unresolvable),
        "unresolvable": unresolvable,
    }
    if aligned:
        logger.info(
            "关系端点 ID 表达式已按对象当前身份规则对齐：project=%s ontology=%s 条数=%s dry_run=%s",
            project_id, ontology_id, len(aligned), dry_run,
        )
    return result


__all__ = [
    "align_relationship_identity_expressions",
    "align_relationship_endpoints_to_expressions",
]

async def align_relationship_endpoints_to_expressions(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
    identities_by_entity: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """把关系端点 ID 表达式对齐到**计划中的**新身份表达式（同一事务、不提交）。

    背景（2026-10-19，手动建模画布）：画布写入是"先写对象、再写关系"两步；
    而写入门禁要求「对象身份变更必须与依赖它的关系端点在**同一次**提交里」，
    于是任何"画布上改了对象身份"的自动保存都会被整批拒绝（提示还是 AI 工具口径，用户无法处理）。

    做法：在实体写入**之前**，先把计划里的新表达式写进依赖这些对象的关系端点
    （只 `flush`，不 `commit`）。外层实体写入失败会整体 `rollback`，不会留下中间态；
    实体写入成功时，门禁看到的就是"对象新身份 + 关系新端点"的最终一致图。

    `identities_by_entity` 的键可以是实体键 / 英文名 / 中文名（大小写不敏感），值是计划中的完整身份规则。
    """
    from app.models import OntologyEntity, OntologyRelationship
    from services.direct_mapping_commit import _fill_relationship_identity_expressions
    from services.ontology_repository import _merge_identity_rule_forward
    from services.tools.adapters.ontology import _extract_persisted_identity_rule

    planned = {
        str(key or "").strip().lower(): identity_rule
        for key, identity_rule in identities_by_entity.items()
        if str(key or "").strip() and str(identity_rule.get("id_expression") or "").strip()
    }
    if not planned:
        return {"aligned_count": 0, "aligned": []}

    entity_rows = (
        await db.execute(
            select(OntologyEntity).where(
                OntologyEntity.project_id == int(project_id),
                OntologyEntity.ontology_id == int(ontology_id),
            )
        )
    ).scalars().all()
    # 计划里的键（class_name/entity_key/name_zh…）→ 库内实体键（关系端点表达式按它索引）
    resolved: dict[str, dict[str, Any]] = {}
    entity_keys: dict[int, str] = {}
    for entity in entity_rows:
        entity_key = str(getattr(entity, "entity_key", "") or "").strip()
        if not entity_key:
            continue
        entity_keys[int(entity.id)] = entity_key
        for alias in (
            entity_key,
            getattr(entity, "name_en", ""),
            getattr(entity, "name_zh", ""),
        ):
            name = str(alias or "").strip().lower()
            if name and name in planned:
                resolved[entity_key.lower()] = _merge_identity_rule_forward(
                    planned[name],
                    _extract_persisted_identity_rule(getattr(entity, "source_refs", None)),
                )
    if not resolved:
        return {"aligned_count": 0, "aligned": []}

    rows = (
        await db.execute(
            select(OntologyRelationship)
            .where(
                OntologyRelationship.project_id == int(project_id),
                OntologyRelationship.ontology_id == int(ontology_id),
            )
            .order_by(OntologyRelationship.id.asc())
        )
    ).scalars().all()
    if not rows:
        return {"aligned_count": 0, "aligned": []}

    payloads: list[dict[str, Any]] = []
    for row in rows:
        rule = row.relationship_rule if isinstance(row.relationship_rule, dict) else {}
        payloads.append({
            "relationship_key": str(row.relationship_key or ""),
            "materialization_mode": str(row.materialization_mode or ""),
            "relationship_definition": getattr(row, "relationship_definition", None),
            "source_entity_key": entity_keys.get(int(row.source_entity_id or 0), ""),
            "target_entity_key": entity_keys.get(int(row.target_entity_id or 0), ""),
            "relationship_rule": dict(rule),
        })
    _fill_relationship_identity_expressions(resolved, payloads)

    aligned: list[dict[str, Any]] = []
    for row, payload in zip(rows, payloads):
        before = row.relationship_rule if isinstance(row.relationship_rule, dict) else {}
        after = payload["relationship_rule"]
        if dict(before) == after:
            continue
        aligned.append({
            "relationship_key": payload["relationship_key"],
            "from_id_expression": str(after.get("from_id_expression") or ""),
            "to_id_expression": str(after.get("to_id_expression") or ""),
        })
        # JSON 列整体赋值才会触发脏检查
        row.relationship_rule = dict(after)
    if aligned:
        await db.flush()
        logger.info(
            "关系端点已按画布计划的身份表达式预对齐：project=%s ontology=%s 条数=%s",
            project_id, ontology_id, len(aligned),
        )
    return {"aligned_count": len(aligned), "aligned": aligned}
