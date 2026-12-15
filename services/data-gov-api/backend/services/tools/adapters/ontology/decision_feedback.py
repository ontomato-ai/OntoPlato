"""本体建模决策反馈：把下游确定性信号聚合为建模前可回读的紧凑档案。

信号包括：当前关系的物化/身份质量事实（零物化、端点身份失败、基数问题等）、
当前孤立对象、关系候选复核队列（pending/近期拒绝）、未解决字段映射与开放
质量发现。本服务只读、不调用大模型；反馈用于驱动下一轮建模修复，而不是
代替建模决策本身。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select

from app.models import (
    OntologyEntity,
    OntologyQualityFinding,
    OntologyRelationship,
)

logger = logging.getLogger(__name__)


async def build_modeling_decision_feedback(
    db,
    *,
    project_id: int,
    ontology_id: int,
) -> dict[str, Any]:
    """聚合当前本体的下游反馈档案。"""
    from services.relationship_candidate_review import (
        list_review_candidates,
        pending_review_count,
    )
    from services.relationship_quality_facts import (
        load_latest_project_relationship_quality_facts,
    )
    from services.ontology_workbench_coverage import (
        build_workbench_coverage_summary,
    )

    relationships = list(
        (
            await db.execute(
                select(OntologyRelationship).where(
                    OntologyRelationship.ontology_id == int(ontology_id),
                    OntologyRelationship.project_id == int(project_id),
                )
            )
        ).scalars().all()
    )
    relationship_keys = [
        str(getattr(row, "relationship_key", "") or "").strip()
        for row in relationships
        if str(getattr(row, "relationship_key", "") or "").strip()
    ]

    quality_facts: dict[str, Any] = {}
    if relationship_keys:
        quality_facts = await load_latest_project_relationship_quality_facts(
            db,
            project_id=int(project_id),
            relationship_keys=relationship_keys,
        )
    open_relationship_feedback = {
        str(key): fact
        for key, fact in quality_facts.items()
        if isinstance(fact, dict) and fact.get("issue_kinds")
    }
    issue_kind_counts: dict[str, int] = {}
    for fact in open_relationship_feedback.values():
        for kind in fact.get("issue_kinds") or []:
            issue_kind_counts[str(kind)] = issue_kind_counts.get(str(kind), 0) + 1

    entities = list(
        (
            await db.execute(
                select(OntologyEntity).where(
                    OntologyEntity.ontology_id == int(ontology_id)
                )
            )
        ).scalars().all()
    )
    linked_entity_ids = {
        int(entity_id)
        for row in relationships
        for entity_id in (
            getattr(row, "source_entity_id", None),
            getattr(row, "target_entity_id", None),
        )
        if entity_id is not None
    }
    isolated_entities = [
        {
            "entity_key": str(getattr(row, "entity_key", "") or "").strip(),
            "name_zh": str(getattr(row, "name_zh", "") or "").strip(),
        }
        for row in entities
        if int(row.id) not in linked_entity_ids
    ]

    review_pending = await pending_review_count(db, project_id=int(project_id))
    rejected_recent = await list_review_candidates(
        db,
        project_id=int(project_id),
        status="rejected",
        limit=5,
    )

    open_quality_finding_count = int(
        await db.scalar(
            select(func.count(OntologyQualityFinding.id)).where(
                OntologyQualityFinding.project_id == int(project_id),
                OntologyQualityFinding.ontology_id == int(ontology_id),
                OntologyQualityFinding.status == "open",
            )
        )
        or 0
    )

    coverage = await build_workbench_coverage_summary(
        db,
        project_id=int(project_id),
        ontology_id=int(ontology_id),
    )
    unresolved_fields = []
    for item in coverage.get("datasource_coverage") or []:
        if int(item.get("unresolved_field_count") or 0) > 0:
            unresolved_fields.append(
                {
                    "datasource_id": item.get("datasource_id"),
                    "datasource_name": item.get("datasource_name"),
                    "unresolved_field_count": int(
                        item.get("unresolved_field_count") or 0
                    ),
                }
            )

    return {
        "success": True,
        "project_id": int(project_id),
        "ontology_id": int(ontology_id),
        "relationship_feedback": {
            "issue_kind_counts": issue_kind_counts,
            "open_facts": [
                {
                    "relationship_key": key,
                    "issue_kinds": fact.get("issue_kinds"),
                    "disposition": fact.get("disposition"),
                    "materialized_relation_count": fact.get(
                        "materialized_relation_count"
                    ),
                    "endpoint_id_failure_count": fact.get(
                        "endpoint_id_failure_count"
                    ),
                }
                for key, fact in list(open_relationship_feedback.items())[:20]
            ],
        },
        "isolated_entities": isolated_entities[:20],
        "isolated_entity_count": len(isolated_entities),
        "review_queue": {
            "pending": review_pending,
            "rejected_recent": [
                {
                    "review_id": item["id"],
                    "source": item["source"],
                    "target": item["target"],
                    "reject_reason": item.get("reject_reason") or "",
                }
                for item in rejected_recent.get("items") or []
            ],
        },
        "field_mapping_unresolved": unresolved_fields[:20],
        "open_quality_finding_count": open_quality_finding_count,
        "display": {
            "title": "本体建模决策反馈",
            "summary": (
                f"下游反馈：{len(open_relationship_feedback)} 条关系存在物化/身份问题，"
                f"{len(isolated_entities)} 个孤立对象，{review_pending} 条待确认关系候选；"
                "只读盘点，不修改任何事实。"
            ),
            "presentation_kind": "analysis",
        },
    }


async def adapter_get_ontology_modeling_decision_feedback(
    db,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """只读回读本体建模的下游决策反馈档案。"""
    del session_id
    project_id = payload.get("project_id") or (
        getattr(conversation, "project_id", None) if conversation else None
    )
    ontology_id = payload.get("ontology_id")
    if not project_id:
        return {
            "success": False,
            "error": "缺少 project_id，无法回读决策反馈。",
        }, "missing_params", False
    if not ontology_id:
        # Agent 常常不知道 ontology_id；从项目最新本体模型兜底解析，避免只读回读无谓失败。
        from services.ontology_repository import OntologyRepository

        latest = await OntologyRepository(db).get_latest_model(project_id=int(project_id))
        ontology_id = latest.id if latest is not None else None
    if not ontology_id:
        return {
            "success": False,
            "error": "项目尚无本体模型，无法回读决策反馈。",
        }, "missing_params", False
    try:
        result = await build_modeling_decision_feedback(
            db,
            project_id=int(project_id),
            ontology_id=int(ontology_id),
        )
        return result, "completed", True
    except Exception as exc:
        logger.warning(
            "modeling decision feedback build failed: %s",
            str(exc)[:200],
        )
        return {
            "success": False,
            "error": f"决策反馈聚合失败：{str(exc)[:200]}",
        }, "failed", False
