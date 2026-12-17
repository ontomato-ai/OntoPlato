"""本体删除的依赖清理：把 `ON DELETE SET NULL` 的隐式残留变成显式处置。

背景（2026-10-09 用户报告 + 真机核查）：「一键删除本体模型」走的 `DELETE /ontology/{id}`
在 DB 层已经靠外键带走了 38 张子表（发布候选、**发布校验快照 + 逐条发现 + 豁免决定/项**、
映射包与映射规则版本、结构化本体、变更集、图谱布局、本体质量发现、知识引用、
应用蓝图/绑定、分发订阅、问题引用、建模草稿/报告…），这部分是干净的。

但下面这些是 `ON DELETE SET NULL`（或根本没有外键），删除后会静默留下来，
用户「重新建模」时又会被读到：

| 残留 | 现存机制 | 处置口径（2026-10-09 用户拍板） |
|---|---|---|
| `field_modeling_advice` | `ontology_id` SET NULL | **删**：可重建的字段建模建议缓存 |
| `ontology_validation_reports` | `ontology_id` SET NULL | **删**：本体维度的质量校验报告，本体没了即无意义 |
| `ontology_modeling_sessions` | `ontology_id` SET NULL | **删**：建模会话属过程态 |
| `governance_quality_findings`（`source_ref.ontology_id` 仅存于 JSON） | 无外键 | **删**：否则未关闭的问题永远挂在待办/质量中心（项目 198 那类缺口） |
| `modeling_tasks` | `ontology_id` SET NULL | **保留**：属历史运行记录，删用户可见的历史比留一条已清空的引用更糟 |

调用方必须在 `db.delete(ontology)` **之前**、同一事务内调用。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, or_, select

from app.log_config import get_logger
from app.models import (
    AuditLog,
    FieldModelingAdvice,
    GovernanceQualityFinding,
    ModelingTask,
    OntologyDomain,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyMappingRuleVersion,
    OntologyModelingSession,
    OntologyModel,
    OntologyRelationship,
    OntologyValidationReport,
)
from app.time_utils import utc_now
from services.ontology_governance_dispositions import purge_dispositions_for_deleted_targets

logger = get_logger(__name__)

# 由 DB 外键 CASCADE 负责的表：这里只统计影响面，供删除前提示用（不在本服务里删）。
CASCADE_COUNT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("field_mappings", "OntologyFieldMapping", "ontology_id"),
    ("mapping_rule_versions", "OntologyMappingRuleVersion", "ontology_id"),
    ("mapping_bundles", "OntologyMappingBundle", "ontology_id"),
    ("release_candidates", "OntologyReleaseCandidate", "ontology_id"),
    ("release_validation_snapshots", "OntologyReleaseValidationSnapshot", "ontology_id"),
    ("release_waiver_decisions", "OntologyReleaseWaiverDecision", "ontology_id"),
    ("ontology_versions", "OntologyVersion", "ontology_id"),
    ("revisions", "OntologyRevision", "ontology_id"),
    ("entities", "OntologyEntity", "ontology_id"),
    ("attributes", "OntologyAttribute", "ontology_id"),
    ("domains", "OntologyDomain", "ontology_id"),
    ("relationships", "OntologyRelationship", "ontology_id"),
    ("change_sets", "OntologyChangeSet", "ontology_id"),
    ("data_preview_snapshots", "OntologyDataPreviewSnapshot", "ontology_id"),
    ("knowledge_references", "OntologyKnowledgeReference", "ontology_id"),
    ("quality_findings", "OntologyQualityFinding", "ontology_id"),
    ("modeling_drafts", "OntologyModelingDraft", "ontology_id"),
    ("modeling_reports", "OntologyModelingReport", "ontology_id"),
    ("application_bindings", "OntologyApplicationBinding", "ontology_id"),
    ("graph_layouts", "OntologyGraphLayout", "ontology_id"),
)


def _model_by_name(name: str) -> Any:
    """按类名解析模型：清单里任一表被别的会话重命名时只丢那一项，不整体失败。"""
    import app.models as models

    return getattr(models, name, None)


async def collect_ontology_deletion_impact(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
) -> dict[str, Any]:
    """删除前的影响面：级联会带走什么、本服务会显式删什么、什么会保留。只读。"""
    project_id = int(project_id)
    ontology_id = int(ontology_id)
    ontology = await db.scalar(
        select(OntologyModel).where(
            OntologyModel.id == ontology_id,
            OntologyModel.project_id == project_id,
        )
    )
    if ontology is None:
        return {
            "project_id": project_id,
            "ontology_id": ontology_id,
            "found": False,
            "cascade_counts": {},
            "explicit_counts": {},
            "kept": {},
            "notes": [],
        }
    cascade_counts: dict[str, int] = {}
    for label, model_name, column_name in CASCADE_COUNT_SPECS:
        model = _model_by_name(model_name)
        if model is None:
            continue
        count = await db.scalar(
            select(func.count()).select_from(model).where(
                getattr(model, column_name) == ontology_id
            )
        )
        cascade_counts[label] = int(count or 0)
    explicit_counts = {
        "field_modeling_advice": int(
            await db.scalar(
                select(func.count(FieldModelingAdvice.id)).where(
                    FieldModelingAdvice.project_id == project_id,
                    FieldModelingAdvice.ontology_id == ontology_id,
                )
            )
            or 0
        ),
        "ontology_validation_reports": int(
            await db.scalar(
                select(func.count(OntologyValidationReport.id)).where(
                    OntologyValidationReport.ontology_id == ontology_id
                )
            )
            or 0
        ),
        "ontology_modeling_sessions": int(
            await db.scalar(
                select(func.count(OntologyModelingSession.id)).where(
                    OntologyModelingSession.project_id == project_id,
                    OntologyModelingSession.ontology_id == ontology_id,
                )
            )
            or 0
        ),
        "governance_quality_findings": int(
            await db.scalar(
                select(func.count(GovernanceQualityFinding.id)).where(
                    GovernanceQualityFinding.project_id == project_id,
                    or_(
                        GovernanceQualityFinding.ontology_id == ontology_id,
                        GovernanceQualityFinding.source_ref["ontology_id"].as_string()
                        == str(ontology_id),
                    ),
                )
            )
            or 0
        ),
    }
    kept_modeling_tasks = int(
        await db.scalar(
            select(func.count(ModelingTask.id)).where(
                ModelingTask.project_id == project_id,
                ModelingTask.ontology_id == ontology_id,
            )
        )
        or 0
    )
    return {
        "project_id": project_id,
        "ontology_id": ontology_id,
        "found": True,
        "namespace": str(ontology.namespace or ""),
        "status": str(ontology.status or ""),
        "cascade_counts": cascade_counts,
        "explicit_counts": explicit_counts,
        "kept": {"modeling_tasks": kept_modeling_tasks},
        "notes": [
            "已发布到目标系统（M3 / SmartQA）的数据不会随本体删除而撤销，在途同步批次也不会自动取消。",
            "建模任务记录作为历史运行保留，但其中的本体引用会被清空。",
        ],
    }


async def _purge_ontology_dispositions(
    db: Any, *, project_id: int, ontology_id: int, finding_ids: list[str]
) -> list[str]:
    # 旧处置的 token 不带本体 ID。同项目还有本体使用同名 token 时保留，避免误删其处置。
    deleted_tokens = {f"finding:{finding_id}" for finding_id in finding_ids}
    retained_tokens: set[str] = set()
    deleted_prefixes: set[str] = set()
    retained_prefixes: set[str] = set()
    entities = await db.execute(
        select(OntologyEntity.ontology_id, OntologyEntity.entity_key,
               OntologyEntity.name_en, OntologyEntity.name_zh)
        .where(OntologyEntity.project_id == project_id)
    )
    for owner_id, *names in entities:
        tokens, prefixes = (
            (deleted_tokens, deleted_prefixes) if owner_id == ontology_id
            else (retained_tokens, retained_prefixes)
        )
        tokens.update(f"entity:{name}" for name in names if name)
        prefixes.update(f"attribute:{name}." for name in names if name)

    for model, key, prefix in (
        (OntologyDomain, OntologyDomain.domain_key, "domain"),
        (OntologyRelationship, OntologyRelationship.relationship_key, "relationship"),
        (OntologyFieldMapping, OntologyFieldMapping.mapping_key, "mapping"),
        (OntologyMappingRuleVersion, OntologyMappingRuleVersion.mapping_definition_id, "mapping"),
    ):
        rows = await db.execute(
            select(model.ontology_id, key).where(model.project_id == project_id, key.is_not(None))
        )
        for owner_id, value in rows:
            tokens = deleted_tokens if owner_id == ontology_id else retained_tokens
            tokens.add(f"{prefix}:{value}")

    return await purge_dispositions_for_deleted_targets(
        db,
        project_id=project_id,
        dropped_tokens=deleted_tokens - retained_tokens,
        dropped_token_prefixes=deleted_prefixes - retained_prefixes,
    )


async def purge_ontology_dependents(
    db: Any,
    *,
    project_id: int,
    ontology_id: int,
    user_id: int | None,
) -> dict[str, Any]:
    """在 `db.delete(ontology)` **之前**显式清掉 SET NULL 残留；返回摘要并写审计。"""
    project_id = int(project_id)
    ontology_id = int(ontology_id)
    now = utc_now()

    advice_result = await db.execute(
        delete(FieldModelingAdvice).where(
            FieldModelingAdvice.project_id == project_id,
            FieldModelingAdvice.ontology_id == ontology_id,
        )
    )
    report_result = await db.execute(
        delete(OntologyValidationReport).where(
            OntologyValidationReport.ontology_id == ontology_id
        )
    )
    session_result = await db.execute(
        delete(OntologyModelingSession).where(
            OntologyModelingSession.project_id == project_id,
            OntologyModelingSession.ontology_id == ontology_id,
        )
    )
    # 治理质量问题：列上有外键的会被 CASCADE 带走，只挂在 source_ref JSON 里的不会被带走，
    # 两条一起删，保证「本体没了但问题还挂在待办上」不再发生。
    finding_result = await db.execute(
        delete(GovernanceQualityFinding).where(
            GovernanceQualityFinding.project_id == project_id,
            or_(
                GovernanceQualityFinding.ontology_id == ontology_id,
                GovernanceQualityFinding.source_ref["ontology_id"].as_string()
                == str(ontology_id),
            ),
        ).returning(GovernanceQualityFinding.finding_id)
    )
    finding_ids = list(finding_result.scalars())
    removed_dispositions = await _purge_ontology_dispositions(
        db, project_id=project_id, ontology_id=ontology_id, finding_ids=finding_ids
    )
    summary = {
        "ontology_id": ontology_id,
        "field_modeling_advice": max(0, int(getattr(advice_result, "rowcount", 0) or 0)),
        "ontology_validation_reports": max(0, int(getattr(report_result, "rowcount", 0) or 0)),
        "ontology_modeling_sessions": max(0, int(getattr(session_result, "rowcount", 0) or 0)),
        "governance_quality_findings": len(finding_ids),
        "workbench_issue_dispositions_removed": len(removed_dispositions),
    }
    db.add(
        AuditLog(
            user_id=int(user_id) if user_id is not None else None,
            action="ontology.delete_dependents",
            module="ontology",
            resource_type="OntologyModel",
            resource_id=ontology_id,
            new_value={"project_id": project_id, "purged_at": now.isoformat(), **summary},
        )
    )
    await db.flush()
    return summary


__all__ = [
    "CASCADE_COUNT_SPECS",
    "collect_ontology_deletion_impact",
    "purge_ontology_dependents",
]
