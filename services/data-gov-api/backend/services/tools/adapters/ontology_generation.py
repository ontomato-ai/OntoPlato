"""Harness adapters for ontology-bound synthetic data generation."""

from __future__ import annotations

import logging
import os
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.models import (
    OntologyGenerationRun,
    OntologyMappingBundle,
    OntologyModel,
    OntologyRevision,
    OntologyVersion,
    utc_now,
)
from services.ontology_contracts import normalize_attribute_contract
from services.ontology_generation_service import generate_preview, validate_generated_tables
from services.ontology_revision_service import content_hash

logger = logging.getLogger(__name__)


_PLAN_SNAPSHOT_RESERVED_KEYS = {
    "generator_contract_version",
    "generation_plan",
    "plan_hash",
    "preview",
}

# 「必须先有固定本体修订」是本域能力的硬契约（不允许解析 latest，保证同一修订产出同一份
# 数据）。这两条错误必须**可执行**：只报「未找到」会让 Agent 反复重试同一个不存在的 ID，
# 或干脆放弃退回脚本造数（真实事故：无源建模完成后造数连调 3 次失败、Harness 无工具自救）。
_MISSING_REVISION_ERROR = (
    "缺少 ontology_revision_id：按本体生成/校验必须绑定一个固定的本体修订（不允许用 latest，"
    "以保证同一修订产出同一份数据）。若项目还没有任何修订，请先把当前本体提交为一个固定修订，"
    "再带着返回的修订 ID 重试。"
)
_UNKNOWN_REVISION_ERROR = (
    "未找到指定本体修订：该修订 ID 不属于当前项目的这个本体，或者该本体从未固化成修订。"
    "请先提交一个固定本体修订，再用返回的修订 ID 重试。"
)


def _project_id(payload: dict[str, Any], conversation=None) -> int | None:
    value = payload.get("project_id")
    if value is None and isinstance(payload.get("page_context"), dict):
        value = payload["page_context"].get("project_id")
    if value is None and conversation is not None:
        value = getattr(conversation, "project_id", None)
    return int(value) if value is not None else None


def _runtime_user_id(payload: dict[str, Any], conversation=None) -> int | None:
    value = payload.get("current_user_id")
    if value is None and conversation is not None:
        value = getattr(conversation, "owner_user_id", None) or getattr(conversation, "created_by", None)
    return int(value) if value is not None else None


async def _revision(db, *, project_id: int, ontology_id: int, revision_id: int) -> OntologyRevision | None:
    return await db.scalar(select(OntologyRevision).where(
        OntologyRevision.project_id == project_id,
        OntologyRevision.ontology_id == ontology_id,
        OntologyRevision.id == revision_id,
    ))


async def _release(
    db,
    *,
    project_id: int,
    ontology_id: int,
    release_id: int | None,
) -> OntologyVersion | None:
    if release_id is None:
        return None
    return await db.scalar(
        select(OntologyVersion)
        .join(OntologyModel, OntologyModel.id == OntologyVersion.ontology_id)
        .where(
            OntologyVersion.id == release_id,
            OntologyVersion.ontology_id == ontology_id,
            OntologyVersion.release_kind == "published",
            OntologyModel.project_id == project_id,
        )
    )


async def _mapping_bundle(
    db,
    *,
    project_id: int,
    ontology_id: int,
    mapping_bundle_id: int | None,
) -> OntologyMappingBundle | None:
    if mapping_bundle_id is None:
        return None
    return await db.scalar(
        select(OntologyMappingBundle).where(
            OntologyMappingBundle.id == mapping_bundle_id,
            OntologyMappingBundle.project_id == project_id,
            OntologyMappingBundle.ontology_id == ontology_id,
        )
    )


def _suggestion_form_payload(contract: dict[str, Any]) -> dict[str, Any]:
    constraints = dict(contract.get("constraint_spec") or {})
    generation = dict(contract.get("generation_spec") or {})
    range_spec = dict(constraints.get("range") or {})
    physical = dict(constraints.get("physical") or {})
    format_spec = dict(constraints.get("format") or {})
    null_allowed = bool(constraints.get("null_policy", {}).get("allowed", True))
    return {
        "allowNull": null_allowed,
        "unique": bool(constraints.get("cardinality", {}).get("unique", False)),
        "enumValues": list(constraints.get("enum") or []),
        "min": range_spec.get("min"),
        "max": range_spec.get("max"),
        "minInclusive": bool(range_spec.get("min_inclusive", True)),
        "maxInclusive": bool(range_spec.get("max_inclusive", True)),
        "minLength": physical.get("min_length"),
        "maxLength": physical.get("max_length"),
        "pattern": str(format_spec.get("pattern") or ""),
        "strategy": str(generation.get("strategy") or ""),
        "template": str(generation.get("template") or ""),
        "nullRate": float(generation.get("null_rate") or 0),
        "trueRate": float(generation.get("true_rate", 0.5)),
        "candidateValues": list(
            generation.get("candidate_values")
            or generation.get("value_pool")
            or []
        ),
    }


async def _quality_constraint_evidence(db, *, project_id: int, entity_key: str, attribute_key: str) -> list[dict[str, Any]]:
    """读取该属性来源字段所在数据源的最新质量报告，提取对应口径候选作为建模依据。

    质量评估产出的约束候选是确定性数据事实（样本枚举/Schema 长度/注释枚举等），
    供 AI 提议属性约束时参考，避免纯 LLM 猜测；候选不直接生效。
    """

    from app.models import OntologyAttribute, OntologyEntity, OntologyModel, QualityReport

    try:
        attribute = (
            await db.execute(
                select(OntologyAttribute)
                .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
                .join(OntologyModel, OntologyModel.id == OntologyAttribute.ontology_id)
                .where(
                    OntologyModel.project_id == int(project_id),
                    OntologyEntity.entity_key == entity_key,
                    OntologyAttribute.attr_key == attribute_key,
                )
                .limit(1)
            )
        ).scalars().first()
        if attribute is None:
            return []
        refs = attribute.source_field_refs
        if isinstance(refs, Mapping) and isinstance(refs.get("fields"), list):
            raw_fields = refs.get("fields") or []
        elif isinstance(refs, Mapping):
            raw_fields = [refs]
        elif isinstance(refs, list):
            raw_fields = refs
        else:
            return []
        evidence: list[dict[str, Any]] = []
        seen_sources: set[int] = set()
        for ref in raw_fields:
            if not isinstance(ref, Mapping):
                continue
            datasource_id = int(ref.get("datasource_id") or 0)
            table_name = str(ref.get("table_name") or "").strip()
            field_name = str(ref.get("field_name") or "").strip()
            if not datasource_id or not table_name or not field_name or datasource_id in seen_sources:
                continue
            seen_sources.add(datasource_id)
            report = (
                await db.execute(
                    select(QualityReport).where(QualityReport.datasource_id == datasource_id)
                    .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            report_data = report.report_data if report is not None and isinstance(report.report_data, Mapping) else {}
            suggestions = report_data.get("profiles", {}).get("constraint_suggestions", {}) if isinstance(report_data.get("profiles"), Mapping) else {}
            items = suggestions.get("items") if isinstance(suggestions, Mapping) else []
            for item in items or []:
                if not isinstance(item, Mapping):
                    continue
                if str(item.get("table_name") or "") == table_name and str(item.get("field_name") or "") == field_name:
                    evidence.append({
                        "source": "quality_assessment",
                        "kind": str(item.get("kind") or ""),
                        "values": item.get("values"),
                        "min": item.get("min"),
                        "max": item.get("max"),
                        "p5": item.get("p5"),
                        "p95": item.get("p95"),
                        "max_length": item.get("max_length"),
                        "evidence": str(item.get("evidence") or ""),
                        "confidence": str(item.get("confidence") or ""),
                        "rationale": str(item.get("rationale") or ""),
                        "sample_size": int(item.get("sample_size") or 0),
                    })
        return evidence[:10]
    except Exception:
        return []


async def adapter_validate_ontology_attribute_contract(
    db,
    *,
    payload,
    conversation=None,
    session_id: str = "",
):
    project_id = _project_id(payload, conversation)
    ontology_id = int(payload.get("ontology_id") or 0)
    entity_key = str(payload.get("entity_key") or "").strip()
    attribute_key = str(payload.get("attribute_key") or "").strip()
    data_type = str(payload.get("data_type") or "").strip()
    if not project_id or not ontology_id or not entity_key or not attribute_key or not data_type:
        return {
            "success": False,
            "error": "缺少 project_id、ontology_id、entity_key、attribute_key 或 data_type",
        }, "failed", False
    required = payload.get("required")
    quality_evidence = await _quality_constraint_evidence(
        db,
        project_id=project_id,
        entity_key=entity_key,
        attribute_key=attribute_key,
    )
    try:
        contract = normalize_attribute_contract(
            data_type,
            payload.get("constraint_spec"),
            payload.get("generation_spec"),
            required=bool(required) if required is not None else None,
        )
    except ValueError as exc:
        return {
            "kind": "attribute_contract_suggestion",
            "project_id": project_id,
            "ontology_id": ontology_id,
            "entity_key": entity_key,
            "attribute_key": attribute_key,
            "data_type": data_type,
            "valid": False,
            "issues": [{"code": "invalid_attribute_contract", "message": str(exc)}],
            "proposed": {},
            "evidence": list(payload.get("evidence") or []),
            "quality_evidence": quality_evidence,
            "reason": str(payload.get("reason") or ""),
            "pending_confirmation": True,
        }, "completed", True
    confidence = payload.get("confidence")
    normalized_confidence = None
    if confidence is not None:
        normalized_confidence = min(1.0, max(0.0, float(confidence)))
    return {
        "kind": "attribute_contract_suggestion",
        "project_id": project_id,
        "ontology_id": ontology_id,
        "entity_key": entity_key,
        "attribute_key": attribute_key,
        "data_type": contract["data_type"],
        "valid": True,
        "issues": [],
        "proposed": _suggestion_form_payload(contract),
        "normalized_contract": contract,
        "evidence": list(payload.get("evidence") or []),
        "quality_evidence": quality_evidence,
        "reason": str(payload.get("reason") or ""),
        "confidence": normalized_confidence,
        "pending_confirmation": True,
    }, "completed", True


async def adapter_get_ontology_generation_context(db, *, payload, conversation=None, session_id: str = ""):
    from services.ontology_generation_service import (
        recommend_root_candidates,
        summarize_semantic_coverage,
    )

    project_id = _project_id(payload, conversation)
    ontology_id = int(payload.get("ontology_id") or 0)
    revision_id = int(payload.get("ontology_revision_id") or 0)
    if not project_id or not ontology_id or not revision_id:
        return {"success": False, "error": _MISSING_REVISION_ERROR}, "failed", False
    revision = await _revision(db, project_id=project_id, ontology_id=ontology_id, revision_id=revision_id)
    if revision is None:
        return {"success": False, "error": _UNKNOWN_REVISION_ERROR}, "not_found", False
    snapshot = revision.snapshot or {}
    scope = payload.get("scope_entity_keys")
    scope_keys = [str(item).strip() for item in scope if str(item).strip()] if isinstance(scope, list) else None
    return {
        "project_id": project_id,
        "ontology_id": ontology_id,
        "ontology_revision_id": revision.id,
        "snapshot": snapshot,
        "content_hash": revision.content_hash,
        # 主对象（规模锚点）候选：必选锚点由「入度为 0」确定，另给可选锚点与规模预估。
        "root_candidates": recommend_root_candidates(snapshot, scope_entity_keys=scope_keys),
        # 取值依据覆盖：哪些属性有依据、哪些**没有依据会留空**（2026-10-14 起平台不再
        # 用内置语义池编值）。这份 missing_evidence 清单是补值（候选值/字典/种子行）的行动清单。
        "semantic_coverage": summarize_semantic_coverage(snapshot, scope_entity_keys=scope_keys),
    }, "completed", True


async def adapter_validate_ontology_generation_contract(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _project_id(payload, conversation)
    ontology_id = int(payload.get("ontology_id") or 0)
    revision_id = int(payload.get("ontology_revision_id") or 0)
    release_id = payload.get("ontology_release_id")
    if not project_id or not ontology_id or not revision_id:
        return {"success": False, "error": _MISSING_REVISION_ERROR}, "failed", False
    revision = await _revision(db, project_id=project_id, ontology_id=ontology_id, revision_id=revision_id)
    if revision is None:
        return {"success": False, "error": _UNKNOWN_REVISION_ERROR}, "not_found", False
    release = await _release(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        release_id=int(release_id) if release_id else None,
    )
    issues: list[dict[str, Any]] = []
    if release_id and release is None:
        issues.append({"code": "release_not_found", "message": "未找到当前项目的正式发布版本"})
    if release is not None and release.semantic_revision_id and release.semantic_revision_id != revision.id:
        issues.append({"code": "release_revision_mismatch", "message": "发布版本与修订不一致"})
    requested_mapping_bundle_id = payload.get("mapping_bundle_id")
    mapping_bundle_id = requested_mapping_bundle_id or (release.mapping_bundle_id if release is not None else None)
    mapping_bundle = await _mapping_bundle(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        mapping_bundle_id=int(mapping_bundle_id) if mapping_bundle_id else None,
    )
    if mapping_bundle_id and mapping_bundle is None:
        issues.append({"code": "mapping_bundle_not_found", "message": "未找到当前项目的映射包"})
    if release is not None and requested_mapping_bundle_id and release.mapping_bundle_id != int(requested_mapping_bundle_id):
        issues.append({"code": "release_mapping_mismatch", "message": "发布版本与映射包不一致"})
    if mapping_bundle is not None and mapping_bundle.semantic_revision_id != revision.id:
        issues.append({"code": "mapping_revision_mismatch", "message": "映射包与修订不一致"})
    classes = [item for item in (revision.snapshot or {}).get("classes") or [] if isinstance(item, dict)]
    if not classes:
        issues.append({"code": "empty_classes", "message": "修订中没有对象定义"})
    return {
        "valid": not issues,
        "issues": issues,
        "ontology_revision_id": revision.id,
        "ontology_release_id": release.id if release is not None else None,
        "mapping_bundle_id": mapping_bundle.id if mapping_bundle is not None else None,
    }, "completed", True



async def adapter_generate_sample_data(db, *, payload, conversation=None, session_id: str = ""):
    from services.ontology_generation_service import (
        GENERATOR_CONTRACT_VERSION,
        describe_generation_tables,
        estimate_generation,
        generate_preview,
        iter_generated_blocks,
        normalize_generation_plan,
    )
    project_id = _project_id(payload, conversation)
    user_id = _runtime_user_id(payload, conversation)
    ontology_id = int(payload.get("ontology_id") or 0)
    revision_id = int(payload.get("ontology_revision_id") or 0)
    if not project_id or not ontology_id or not revision_id:
        return {"success": False, "error": _MISSING_REVISION_ERROR}, "failed", False
    if not user_id:
        return {"success": False, "error": "缺少可信的运行时用户上下文，不能生成样例数据"}, "failed", False

    revision = await _revision(db, project_id=project_id, ontology_id=ontology_id, revision_id=revision_id)
    if revision is None:
        return {"success": False, "error": _UNKNOWN_REVISION_ERROR}, "not_found", False
    release_id = int(payload.get("ontology_release_id") or 0) or None
    release = await _release(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        release_id=release_id,
    )
    if release_id and release is None:
        return {"success": False, "error": "未找到当前项目的正式发布版本"}, "not_found", False
    if release is not None and release.semantic_revision_id != revision.id:
        return {"success": False, "error": "发布版本与本体修订不一致"}, "failed", False
    requested_mapping_bundle_id = int(payload.get("mapping_bundle_id") or 0) or None
    if requested_mapping_bundle_id and release is not None and release.mapping_bundle_id != requested_mapping_bundle_id:
        return {"success": False, "error": "发布版本与映射包不一致"}, "failed", False
    mapping_bundle_id = requested_mapping_bundle_id or (release.mapping_bundle_id if release is not None else None)
    mapping_bundle = await _mapping_bundle(
        db,
        project_id=project_id,
        ontology_id=ontology_id,
        mapping_bundle_id=mapping_bundle_id,
    )
    if mapping_bundle_id and mapping_bundle is None:
        return {"success": False, "error": "未找到当前项目的映射包"}, "not_found", False
    if mapping_bundle is not None and mapping_bundle.semantic_revision_id != revision.id:
        return {"success": False, "error": "映射包与本体修订不一致"}, "failed", False

    snapshot = revision.snapshot or {}
    raw_plan = payload.get("plan")
    plan = dict(raw_plan) if isinstance(raw_plan, dict) else {}
    raw_output = payload.get("output")
    output = dict(raw_output) if isinstance(raw_output, dict) else {}
    workbook_path = str(output.get("workbook_path") or payload.get("workbook_path") or "").strip()
    # 2026-10-15 真机（项目 504，会话 conv_5ce1a31d9a34）：模型按提示传 `outputs/xxx.xlsx`，
    # 导出直接按**进程 CWD** 解析 → `[Errno 13] Permission denied: 'outputs'`（还试了 `/outputs`），
    # 连续失败后整轮以 error 结束 —— **AI 造数第一步就出不了工作簿**。
    # 会话工作区的相对路径必须用沙箱解析（与「导入归一化工作簿」读文件同一套 API），
    # 并且要先把目录建出来（新会话的 outputs/ 可能还不存在）。
    if workbook_path and not os.path.isabs(workbook_path):
        try:
            from services.tools.adapters.workspace import (
                _get_sandbox,
                _normalize_workspace_file_path,
            )

            normalized, top_dir = _normalize_workspace_file_path(workbook_path)
            if top_dir != "outputs":
                return {
                    "success": False,
                    "error": (
                        f"工作簿必须写到会话工作区的 outputs/ 目录：收到 {workbook_path!r}。"
                        "请传 outputs/<文件名>.xlsx。"
                    ),
                }, "failed", False
            sandbox = _get_sandbox(
                int(project_id),
                conversation_id=str(getattr(conversation, "conversation_id", "") or session_id or ""),
            )
            resolved = sandbox.assert_writable(normalized)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            workbook_path = str(resolved)
        except Exception as exc:  # noqa: BLE001 - 解析不了就如实报，别让它再猜路径
            return {
                "success": False,
                "error": (
                    f"工作簿输出路径不可用：{workbook_path!r}（{exc}）。"
                    "请传会话工作区相对路径 outputs/<文件名>.xlsx。"
                ),
            }, "failed", False
    chunk_size = payload.get("chunk_size")
    # 2026-10-14（S2）：造数不再直接写库；`target` 写回已退役。传了就直接报错，
    # 避免"以为写进去了、其实什么都没发生"。
    if isinstance(payload.get("target"), dict) and payload.get("target"):
        return {
            "success": False,
            "error": (
                "造数已不再直接写数据源（staging 容器退役）。请改用 output.workbook_path："
                "平台把生成结果写成三行表头模板工作簿，交付用户确认后再用「导入归一化工作簿」落成数据源。"
            ),
        }, "failed", False
    export_requested = bool(workbook_path)

    try:
        normalized = normalize_generation_plan(snapshot, plan)
        estimated = estimate_generation(snapshot, plan)
        structure = describe_generation_tables(snapshot, plan)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}, "failed", False

    snapshot_hash = content_hash(snapshot)
    user_plan_snapshot = {
        str(key): value
        for key, value in plan.items()
        if key not in _PLAN_SNAPSHOT_RESERVED_KEYS
    }
    generation_plan = {
        "ontology_revision_id": revision.id,
        "ontology_snapshot_hash": snapshot_hash,
        "ontology_release_id": release.id if release is not None else None,
        "mapping_bundle_id": mapping_bundle.id if mapping_bundle is not None else None,
        "mode": normalized["mode"],
        "seed": normalized["seed"],
        "roots": normalized["roots"],
        "fanout": normalized["fanout"],
        "default_fanout": normalized["default_fanout"],
        "orphan_policy": normalized["orphan_policy"],
    }
    plan_hash = content_hash({
        "generator_contract_version": GENERATOR_CONTRACT_VERSION,
        **generation_plan,
    })

    if not export_requested:
        # 只给预览（dry-run）：不产出文件、不落库；要交付工作簿就传 output.workbook_path。
        preview = generate_preview(snapshot, plan=plan, chunk_size=chunk_size)
        # 关系数据集（2026-09-17 用户拍板 A）：桥表驱动的两跳关系按连接表的真实行产出边，
        # 连接表不需要建成对象；没有可用行时如实标注（不影响发布），不是错误。
        try:
            from services.ontology_generation_service import _classes, _entity_key
            from services.relationship_edge_dataset import build_relationship_edge_datasets

            edge_datasets = await build_relationship_edge_datasets(
                db,
                project_id=project_id,
                namespace=str(snapshot.get("namespace") or ""),
                snapshot=snapshot,
                entities={_entity_key(entity): entity for entity in _classes(snapshot)},
            )
        except Exception:
            logger.exception("Failed to build relationship edge datasets for project %s", project_id)
            edge_datasets = []
        preview["relations"] = edge_datasets
        table_summaries = [
            {
                "table_name": table["table_name"],
                "row_count": len(table.get("rows") or []),
                "columns": table.get("columns") or [],
            }
            for table in preview["tables"]
        ]
        sample_rows = {
            table["table_name"]: (table.get("rows") or [])[:20]
            for table in preview["tables"]
        }
        saved_plan_snapshot = {
            **user_plan_snapshot,
            "generator_contract_version": GENERATOR_CONTRACT_VERSION,
            "generation_plan": generation_plan,
            "plan_hash": plan_hash,
            "row_estimate": estimated["total_estimate"],
            "expected_counts": estimated["expected_counts"],
            "table_summaries": table_summaries,
            "sample_rows": sample_rows,
            "validation": preview.get("validation") or {},
        }
        run = OntologyGenerationRun(
            run_id=f"ogr_sample_{uuid4().hex}",
            project_id=project_id,
            ontology_id=ontology_id,
            ontology_revision_id=revision.id,
            ontology_release_id=release.id if release is not None else None,
            mapping_bundle_id=mapping_bundle.id if mapping_bundle is not None else None,
            ontology_snapshot_hash=snapshot_hash,
            mode=normalized["mode"],
            seed=normalized["seed"],
            requested_counts=estimated["expected_counts"],
            plan_snapshot=saved_plan_snapshot,
            status="preview",
            validation_summary=preview.get("validation") or {},
            created_by=user_id,
        )
        db.add(run)
        await db.flush()
        return {
            "run_id": run.run_id,
            "status": run.status,
            "ontology_revision_id": revision.id,
            "ontology_release_id": release.id if release is not None else None,
            "mapping_bundle_id": mapping_bundle.id if mapping_bundle is not None else None,
            "generator_contract_version": GENERATOR_CONTRACT_VERSION,
            "plan_hash": plan_hash,
            "row_estimate": estimated["total_estimate"],
            "expected_counts": estimated["expected_counts"],
            "table_summaries": table_summaries,
            "sample_rows": sample_rows,
            "validation": preview.get("validation") or {},
            "semantic_summary": preview.get("semantic_summary") or {},
            # 关系数据集：与对象表并列返回；每条关系带 status/row_count/rows/note
            "relations": preview.get("relations") or [],
            "relation_summary": {
                "total": len(preview.get("relations") or []),
                "available": sum(
                    1 for item in (preview.get("relations") or [])
                    if str((item or {}).get("status") or "") == "available"
                ),
                "edge_row_count": sum(
                    int((item or {}).get("row_count") or 0)
                    for item in (preview.get("relations") or [])
                ),
            },
        }, "completed", True

    # ---- 导出：生成结果 → 三行表头模板工作簿（唯一写入路径的第一步，2026-10-14 S2）----
    # 造数不再直写数据源：落库交给「导入归一化工作簿」（无损校验 + 格式校验 + 行准入 + 行物化），
    # 用户先在交付的工作簿上确认，再由导入链路落成文件型数据源。
    from services.sample_workbook_export import export_generated_tables_to_workbook

    preview = generate_preview(snapshot, plan=plan, chunk_size=chunk_size)
    # 关系辅助说明（2026-10-15 用户：「不只是名单，还有关系的辅助说明 sheet，AI 导入的时候也应该有」）：
    # 每条连接条件写成一行「原表/原字段/目标表/目标字段/关系中文名」，导入端按它落关系与中文名。
    relationship_rows: list[dict[str, Any]] = []
    for dataset in preview.get("relations") or []:
        if not isinstance(dataset, dict):
            continue
        name_zh = str(
            dataset.get("edge_name")
            or dataset.get("predicate_zh")
            or dataset.get("relationship_key")
            or ""
        ).strip()
        for clause in dataset.get("clauses") or []:
            if not isinstance(clause, dict):
                continue
            source_table = str(clause.get("left_table") or "").strip()
            target_table = str(clause.get("right_table") or "").strip()
            source_field = str(clause.get("left_field") or "").strip()
            target_field = str(clause.get("right_field") or "").strip()
            if not (source_table and target_table and source_field and target_field):
                continue
            relationship_rows.append({
                "source_table": source_table,
                "source_field": source_field,
                "target_table": target_table,
                "target_field": target_field,
                "relationship_name": name_zh,
            })
    try:
        exported = export_generated_tables_to_workbook(
            preview["tables"], file_path=workbook_path, relationships=relationship_rows
        )
    except (OSError, ValueError) as exc:
        return {"success": False, "error": f"导出模板工作簿失败：{exc}"}, "failed", False

    # 造数锚点（2026-10-15 用户口径：「造数的时候需要有锚点，造的数据才能和本体匹配上」）：
    # 平台造数本来就是按本体修订生成的（表名=对象键、列名=属性键，真机在项目 504 上核对过），
    # 但**锚点必须随产物与交付说明落下来**，并且当场核对"生成结果与本体对象/属性是否一一对上"——
    # 否则对不上只能在导入后由发布检查报（「引用了不存在的源字段 / 未落库字段映射」）。
    try:
        from services.generation_anchor import build_generation_anchor, check_generation_anchor

        anchor = build_generation_anchor(snapshot, preview["tables"])
        anchor_check = check_generation_anchor(anchor, preview["tables"])
        exported["anchor"] = anchor
        exported["anchor_check"] = anchor_check
    except Exception as exc:  # noqa: BLE001 - 锚点整理失败不影响导出结果本身
        exported["anchor_error"] = str(exc)

    run = OntologyGenerationRun(
        run_id=f"ogr_sample_{uuid4().hex}",
        project_id=project_id,
        ontology_id=ontology_id,
        ontology_revision_id=revision.id,
        ontology_release_id=release.id if release is not None else None,
        mapping_bundle_id=mapping_bundle.id if mapping_bundle is not None else None,
        ontology_snapshot_hash=snapshot_hash,
        mode=normalized["mode"],
        seed=normalized["seed"],
        requested_counts=estimated["expected_counts"],
        plan_snapshot={
            **user_plan_snapshot,
            "generator_contract_version": GENERATOR_CONTRACT_VERSION,
            "generation_plan": generation_plan,
            "plan_hash": plan_hash,
            "row_estimate": estimated["total_estimate"],
            "expected_counts": estimated["expected_counts"],
            "export": exported,
        },
        status="preview",
        validation_summary=preview.get("validation") or {},
        created_by=user_id,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)
    return {
        "run_id": run.run_id,
        "status": run.status,
        "ontology_revision_id": revision.id,
        "ontology_release_id": release.id if release is not None else None,
        "mapping_bundle_id": mapping_bundle.id if mapping_bundle is not None else None,
        "generator_contract_version": GENERATOR_CONTRACT_VERSION,
        "plan_hash": plan_hash,
        "row_estimate": estimated["total_estimate"],
        "expected_counts": estimated["expected_counts"],
        "exported": exported,
        "validation": preview.get("validation") or {},
        "semantic_summary": preview.get("semantic_summary") or {},
        # 唯一写入路径：交付 → 用户确认 → 导入。没有确认就不要落库。
        "next_step": (
            "把这份工作簿交付给用户确认（登记成可预览可下载的项目产物），确认后用"
            "「导入归一化工作簿」落成数据源；用户没有确认前不要落库。"
        ),
    }, "completed", True


async def adapter_validate_synthetic_data(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _project_id(payload, conversation)
    ontology_id = int(payload.get("ontology_id") or 0)
    revision_id = int(payload.get("ontology_revision_id") or 0)
    if not project_id or not ontology_id or not revision_id:
        return {"success": False, "error": _MISSING_REVISION_ERROR}, "failed", False
    revision = await _revision(db, project_id=project_id, ontology_id=ontology_id, revision_id=revision_id)
    if revision is None:
        return {"success": False, "error": _UNKNOWN_REVISION_ERROR}, "not_found", False
    tables = [item for item in payload.get("tables") or [] if isinstance(item, dict)]
    return validate_generated_tables(revision.snapshot or {}, tables), "completed", True


async def adapter_commit_ontology_revision(db, *, payload, conversation=None, session_id: str = ""):
    """把当前本体工作稿固化成不可变修订，返回「固定修订 ID」供下游确定性能力使用。

    存在的理由：造数/校验类能力强制要求固定 ``ontology_revision_id``（不允许解析 latest，
    以保证同一修订 + 同一计划产出同一份数据），而修订此前只在「创建发布候选」等非 Harness
    路径产生 —— 草稿本体因此永远拿不到修订，能力直接不可用（真实事故：无源建模完成后
    造数连调 3 次失败、Harness 无工具可自救，只能回头问用户）。

    本工具只固化快照：不发布、不改对象/属性/关系/映射；内容未变时幂等复用已有修订。
    """
    from services.ontology_repository import OntologyRepository
    from services.ontology_revision_service import ensure_revision_for_snapshot
    from services.ontology_snapshot_service import OntologySnapshotService

    project_id = _project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少项目上下文，无法提交本体修订"}, "failed", False
    repo = OntologyRepository(db)
    ontology = await repo.get_model(
        project_id=project_id,
        ontology_id=int(payload.get("ontology_id") or 0) or None,
    )
    if ontology is None:
        return {
            "success": False,
            "error": "项目内没有可固化的本体；请先完成本体建模，再提交修订。",
        }, "not_found", False

    snapshot = await OntologySnapshotService(repo).export_snapshot(
        project_id=project_id,
        ontology_id=int(ontology.id),
        prepare_legacy=False,
    )
    classes = [item for item in snapshot.get("classes") or [] if isinstance(item, dict)]
    if not classes:
        return {
            "success": False,
            "error": "当前本体还没有任何对象，固化出来的修订没有内容；请先完成本体建模。",
        }, "failed", False

    digest = content_hash(snapshot)
    existing = await db.scalar(select(OntologyRevision).where(
        OntologyRevision.project_id == project_id,
        OntologyRevision.ontology_id == int(ontology.id),
        OntologyRevision.content_hash == digest,
    ))
    revision = await ensure_revision_for_snapshot(
        db,
        project_id=project_id,
        ontology_id=int(ontology.id),
        snapshot=snapshot,
        created_by=_runtime_user_id(payload, conversation),
    )
    await db.commit()
    await db.refresh(revision)

    attribute_count = sum(len(item.get("attributes") or []) for item in classes)
    relationship_count = len([
        item for item in snapshot.get("relationships") or [] if isinstance(item, dict)
    ])
    reused = existing is not None
    return {
        "success": True,
        "project_id": project_id,
        "ontology_id": int(ontology.id),
        "ontology_revision_id": int(revision.id),
        "revision_no": int(revision.revision_no or 0),
        "content_hash": revision.content_hash,
        "reused": reused,
        "entity_count": len(classes),
        "attribute_count": attribute_count,
        "relationship_count": relationship_count,
        "display": {
            "title": "提交本体修订",
            "summary": (
                f"已复用本体修订 #{revision.revision_no}" if reused
                else f"已固化本体修订 #{revision.revision_no}"
            ) + f"（{len(classes)} 对象 / {attribute_count} 属性 / {relationship_count} 关系）。",
            "block_kind": "tool",
            "presentation_kind": "artifact",
        },
        "refresh_events": ["refresh_ontology"],
    }, "completed", True
