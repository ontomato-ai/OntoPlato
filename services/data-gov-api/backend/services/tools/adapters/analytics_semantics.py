"""Adapters for query-oriented analytics semantics.

These tools are deterministic persistence/read helpers. The Harness Agent owns
semantic extraction and reasoning; this module only stores, searches, validates
and packages structured facts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, or_, select

from app.models import (
    AnalyticsSemanticAsset,
    AnalyticsSemanticEvidenceReference,
    AnalyticsSemanticOntologyReference,
    AnalyticsSemanticQuestionReference,
    BusinessQuestion,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeTerm,
    TableSchema,
)
from app.time_utils import utc_now
from services.analytics_semantic_overlap import (
    build_semantic_overlap_report,
    normalize_ontology_ref,
)
from services.data_sync_plugin_client import data_sync_plugin_client


ASSET_TYPES = {"term", "rule"}
# 建模依据清单里单条正文的截断长度（够判断语义，不至于把上下文撑爆）
EVIDENCE_TEXT_LIMIT = 300


def _clip_text(value: Any, limit: int = EVIDENCE_TEXT_LIMIT) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "…"


# 列载荷里只保留业务判断用得上的字段：Excel 物理坐标（`source_ref`）与类型画像
# （`type_evidence`）是排障/类型校验用的管道信息，真机实测它们占了 schema_tables
# 94% 的体积（项目 217：859 KB → 瘦身后几十 KB），会把工具结果顶到 offload 阈值
# 以上，逼模型再花十几二十轮 grep/execute 把结果读回来。需要这些细节时有专门的
# 结构画像/类型证据读取能力。
_SCHEMA_COLUMN_KEYS = (
    "name",
    "display_name",
    "semantic_name",
    "semantic_description",
    "comment",
    "type",
    "data_type",
    "enum_summary",
    "nullable",
    "primary_key",
)


def _schema_column_payload(column: Any) -> dict[str, Any]:
    if not isinstance(column, dict):
        return {"name": str(column or "")}
    payload = {key: column.get(key) for key in _SCHEMA_COLUMN_KEYS if column.get(key) not in (None, "", [], {})}
    if not payload.get("comment") and column.get("comment"):
        payload["comment"] = column.get("comment")
    return payload


def _as_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _asset_payload(row: AnalyticsSemanticAsset) -> dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "asset_type": row.asset_type,
        "name": row.name,
        "description": row.description or "",
        "aliases": _as_list(row.aliases),
        "ontology_refs": _as_list(row.ontology_refs),
        "field_refs": _as_list(row.field_refs),
        "question_refs": _as_list(row.question_refs),
        "evidence_refs": _as_list(row.evidence_refs),
        "status": row.status,
        "confidence": float(row.confidence or 0),
        "metadata": _as_dict(row.metadata_json),
        "sync_status": _as_dict(_as_dict(row.metadata_json).get("smartqa")).get("sync_status") or "",
        "remote_missing": bool(_as_dict(_as_dict(row.metadata_json).get("smartqa")).get("remote_missing")),
        "updated_at": row.updated_at.isoformat() if row.updated_at else "",
    }


def _business_question_metadata(row: BusinessQuestion) -> dict[str, Any]:
    return {
        "question_id": row.question_id,
        "question_type": row.question_type,
        "complexity_level": row.complexity_level,
        "scenario_type": row.scenario_type,
        "priority": row.priority,
        "origin": row.origin,
        "confidence_score": row.confidence_score,
        "evidence_summary": row.evidence_summary,
        "expected_answer_shape": _as_dict(row.expected_answer_shape),
        "expected_entities": _as_list(row.expected_entities),
        "expected_relations": _as_list(row.expected_relations),
        "expected_attributes": _as_list(row.expected_attributes),
        "expected_datasources": _as_list(row.expected_datasources),
        "notes": row.notes,
    }


async def _replace_detail_refs(db, *, asset: AnalyticsSemanticAsset) -> None:
    await db.execute(delete(AnalyticsSemanticQuestionReference).where(AnalyticsSemanticQuestionReference.asset_id == asset.id))
    await db.execute(delete(AnalyticsSemanticOntologyReference).where(AnalyticsSemanticOntologyReference.asset_id == asset.id))
    await db.execute(delete(AnalyticsSemanticEvidenceReference).where(AnalyticsSemanticEvidenceReference.asset_id == asset.id))

    for ref in _as_list(asset.question_refs):
        ref_dict = _as_dict(ref)
        question_id = _as_int(ref_dict.get("question_id") or ref_dict.get("id"))
        db.add(
            AnalyticsSemanticQuestionReference(
                project_id=asset.project_id,
                asset_id=asset.id,
                question_id=question_id,
                question_key=str(ref_dict.get("question_key") or ref_dict.get("key") or ref_dict.get("title") or ""),
                role=str(ref_dict.get("role") or "supports"),
                confidence=float(ref_dict.get("confidence") or asset.confidence or 0),
                metadata_json=ref_dict,
                created_at=utc_now(),
            )
        )

    for ref in _as_list(asset.ontology_refs):
        ref_dict = _as_dict(ref)
        # Agent 常按 {"entity_key": ..., "attribute_key": ...} 写引用；缺 target_type 时
        # 旧实现直接丢弃，导致明细引用表几乎为空。这里统一归一化后再落库。
        normalized = normalize_ontology_ref(ref_dict or ref)
        if not normalized:
            continue
        db.add(
            AnalyticsSemanticOntologyReference(
                project_id=asset.project_id,
                asset_id=asset.id,
                target_type=normalized["target_type"],
                target_key=normalized["target_key"],
                role=str(ref_dict.get("role") or normalized.get("role") or "explains"),
                confidence=float(ref_dict.get("confidence") or asset.confidence or 0),
                metadata_json=normalized["metadata"],
                created_at=utc_now(),
            )
        )

    for ref in _as_list(asset.evidence_refs):
        ref_dict = _as_dict(ref)
        evidence_ref = str(
            ref_dict.get("evidence_ref")
            or ref_dict.get("ref")
            or ref_dict.get("id")
            or ref_dict.get("knowledge_id")
            or (ref if not isinstance(ref, dict) else "")
        ).strip()
        if not evidence_ref:
            continue
        db.add(
            AnalyticsSemanticEvidenceReference(
                project_id=asset.project_id,
                asset_id=asset.id,
                evidence_type=str(ref_dict.get("evidence_type") or ref_dict.get("type") or "unknown"),
                evidence_ref=evidence_ref,
                excerpt=str(ref_dict.get("excerpt") or ref_dict.get("summary") or ""),
                confidence=float(ref_dict.get("confidence") or asset.confidence or 0),
                metadata_json=ref_dict,
                created_at=utc_now(),
            )
        )


async def adapter_load_analytics_semantic_context(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法读取问数语义上下文。"}, "failed", False

    limit = max(1, min(_as_int(payload.get("limit")) or 50, 200))
    assets = (
        await db.execute(
            select(AnalyticsSemanticAsset)
            .where(
                AnalyticsSemanticAsset.project_id == project_id,
                AnalyticsSemanticAsset.asset_type.in_(ASSET_TYPES),
            )
            .order_by(AnalyticsSemanticAsset.updated_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    questions = (
        await db.execute(
            select(BusinessQuestion)
            .where(BusinessQuestion.project_id == project_id)
            .order_by(BusinessQuestion.updated_at.desc())
            .limit(30)
        )
    ).scalars().all()
    tables = (
        await db.execute(
            select(TableSchema)
            .join(TableSchema.data_source)
            .where(TableSchema.data_source.has(project_id=project_id))
            .limit(50)
        )
    ).scalars().all()
    modeling_evidence = {
        "candidate_concepts": (await db.execute(select(KnowledgeObject).where(KnowledgeObject.project_id == project_id).limit(30))).scalars().all(),
        "candidate_terms": (await db.execute(select(KnowledgeTerm).where(KnowledgeTerm.project_id == project_id).limit(30))).scalars().all(),
        "candidate_rules": (await db.execute(select(KnowledgeRule).where(KnowledgeRule.project_id == project_id).limit(30))).scalars().all(),
        "candidate_relations": (await db.execute(select(KnowledgeRelation).where(KnowledgeRelation.project_id == project_id).limit(30))).scalars().all(),
        "business_flows": (await db.execute(select(KnowledgeFlow).where(KnowledgeFlow.project_id == project_id).limit(30))).scalars().all(),
    }
    # 只给计数等于没给：模型看到「有 17 条规则」却读不到规则正文，就会把同一条口径
    # 在知识层和问数语义里各写一遍。这里把建模依据序列化成有界可读清单。
    relation_object_ids = {
        int(value)
        for row in modeling_evidence["candidate_relations"]
        for value in (row.subject_object_id, row.object_object_id)
        if value
    }
    object_names: dict[int, str] = {}
    if relation_object_ids:
        object_rows = (
            await db.execute(
                select(KnowledgeObject.id, KnowledgeObject.display_name, KnowledgeObject.canonical_name).where(
                    KnowledgeObject.id.in_(relation_object_ids)
                )
            )
        ).all()
        object_names = {
            int(row.id): str(row.display_name or row.canonical_name or "").strip()
            for row in object_rows
        }
    modeling_evidence_items = {
        "objects": [
            {
                "name": row.display_name or row.canonical_name,
                "english_name": row.english_name,
                "domain": row.domain,
                "definition": _clip_text(row.definition),
            }
            for row in modeling_evidence["candidate_concepts"]
        ],
        "terms": [
            {
                "term": row.term,
                "aliases": _as_list(row.aliases_json),
                "english_name": row.english_name,
                "domain": row.domain,
                "definition": _clip_text(row.definition),
            }
            for row in modeling_evidence["candidate_terms"]
        ],
        "rules": [
            {
                "name": row.name,
                "rule_kind": row.rule_kind,
                "applicable_scope": row.applicable_scope,
                "description": _clip_text(row.description),
            }
            for row in modeling_evidence["candidate_rules"]
        ],
        "relations": [
            {
                "subject": object_names.get(int(row.subject_object_id or 0), ""),
                "predicate": row.predicate,
                "object": object_names.get(int(row.object_object_id or 0), ""),
                "description": _clip_text(row.description),
            }
            for row in modeling_evidence["candidate_relations"]
        ],
        "flows": [
            {
                "name": row.name,
                "flow_type": row.flow_type,
                "description": _clip_text(row.description),
            }
            for row in modeling_evidence["business_flows"]
        ],
    }

    include_evidence = payload.get("include_modeling_evidence", True) is not False
    include_schema = payload.get("include_schema", True) is not False
    include_questions = payload.get("include_questions", True) is not False

    return {
        "summary": (
            f"已读取 {len(assets)} 条问数语义资产、{len(questions)} 个业务问题和 {len(tables)} 张表结构；"
            f"建模依据：对象 {len(modeling_evidence_items['objects'])}、"
            f"术语 {len(modeling_evidence_items['terms'])}、"
            f"规则 {len(modeling_evidence_items['rules'])}。"
        ),
        "data": {
            "analytics_semantics": [_asset_payload(row) for row in assets],
            "business_questions": [
                {
                    "id": row.id,
                    "title": row.title,
                    "question_text": row.question_text,
                    "status": row.status,
                    "metadata": _business_question_metadata(row),
                }
                for row in questions
            ]
            if include_questions
            else [],
            "schema_tables": [
                {
                    "id": row.id,
                    "table_name": row.table_name,
                    "schema_name": row.schema_name,
                    "table_comment": row.table_comment,
                    "columns": [_schema_column_payload(column) for column in (row.columns or [])],
                }
                for row in tables
            ]
            if include_schema
            else [],
            "modeling_evidence": modeling_evidence_items if include_evidence else {},
            "modeling_evidence_counts": (
                {key: len(value) for key, value in modeling_evidence.items()} if include_evidence else {}
            ),
        },
    }, "completed", True


async def adapter_apply_analytics_semantic_operations(db, *, payload, conversation=None, session_id: str = ""):
    op = str(payload.get("op") or "").strip()
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法写入问数语义。"}, "failed", False

    if op == "upsert_assets":
        created = 0
        updated = 0
        skipped: list[dict[str, Any]] = []
        saved: list[dict[str, Any]] = []
        for item in _as_list(payload.get("assets")):
            data = _as_dict(item)
            asset_type = str(data.get("asset_type") or "").strip()
            name = str(data.get("name") or data.get("term") or data.get("title") or "").strip()
            if asset_type not in ASSET_TYPES or not name:
                skipped.append({"name": name, "asset_type": asset_type, "reason": "缺少名称或类型不在允许范围内"})
                continue
            asset_id = _as_int(data.get("id"))
            row = None
            if asset_id:
                row = (
                    await db.execute(
                        select(AnalyticsSemanticAsset).where(
                            AnalyticsSemanticAsset.id == asset_id,
                            AnalyticsSemanticAsset.project_id == project_id,
                        )
                    )
                ).scalar_one_or_none()
            if row is None:
                row = (
                    await db.execute(
                        select(AnalyticsSemanticAsset).where(
                            AnalyticsSemanticAsset.project_id == project_id,
                            AnalyticsSemanticAsset.asset_type == asset_type,
                            AnalyticsSemanticAsset.name == name,
                        )
                    )
                ).scalar_one_or_none()
            if row is None:
                row = AnalyticsSemanticAsset(project_id=project_id, asset_type=asset_type, name=name, created_at=utc_now())
                db.add(row)
                created += 1
            else:
                updated += 1
            row.description = str(data.get("description") or data.get("definition") or "")
            row.aliases = _as_list(data.get("aliases"))
            row.expression = ""
            row.conditions = []
            row.ontology_refs = _as_list(data.get("ontology_refs"))
            row.field_refs = _as_list(data.get("field_refs"))
            row.question_refs = _as_list(data.get("question_refs"))
            row.evidence_refs = _as_list(data.get("evidence_refs"))
            row.status = "confirmed"
            row.confidence = float(data.get("confidence") or 0)
            row.created_by_agent_run_id = str(data.get("agent_run_id") or session_id or "")
            row.metadata_json = _as_dict(data.get("metadata") or data.get("metadata_json"))
            row.updated_at = utc_now()
            await db.flush()
            await _replace_detail_refs(db, asset=row)
            saved.append(_asset_payload(row))

        # 保存后立刻做一次确定性印证：引用能不能解析到本体、内容是否与本体说明或
        # 已有语义重复。只给清单，不阻断保存（是不是同一件事由模型裁决）。
        report = await build_semantic_overlap_report(db, project_id=project_id, assets=saved)
        unresolved_refs = report["unresolved_ontology_refs"]
        overlap_candidates = report["overlap_candidates"]
        summary = f"问数语义已保存：新增 {created} 条，更新 {updated} 条，跳过 {len(skipped)} 条。"
        if unresolved_refs:
            summary += (
                f" 另有 {len(unresolved_refs)} 条本体引用在本体里找不到对应对象/属性"
                "（见 unresolved_ontology_refs）。"
            )
        overlap_count = int(overlap_candidates.get("counts", {}).get("with_overlap") or 0)
        if overlap_count:
            summary += (
                f" 发现 {overlap_count} 条与本体说明或已有语义重复的候选"
                "（见 overlap_candidates，需你逐条裁决改写或删除）。"
            )
        return {
            "summary": summary,
            "created_count": created,
            "updated_count": updated,
            "skipped": skipped,
            "assets": saved,
            "unresolved_ontology_refs": unresolved_refs,
            "overlap_candidates": overlap_candidates,
            "business_refresh_events": ["analytics_semantics_updated"],
        }, "completed", True

    if op == "mark_status":
        return {"error": "问数语义不支持状态流转；如不再需要某条术语或规则，请直接删除。"}, "failed", False

    if op == "delete_assets":
        asset_ids = [_as_int(value) for value in _as_list(payload.get("asset_ids"))]
        asset_ids = [value for value in asset_ids if value]
        if not asset_ids:
            return {"error": "delete_assets 需要 asset_ids。"}, "failed", False
        result = await db.execute(
            delete(AnalyticsSemanticAsset).where(
                AnalyticsSemanticAsset.project_id == project_id,
                AnalyticsSemanticAsset.id.in_(asset_ids),
            )
        )
        return {"summary": f"已删除 {result.rowcount or 0} 条问数语义资产。", "deleted_count": result.rowcount or 0}, "completed", True

    return {"error": f"不支持的问数语义操作：{op}"}, "failed", False


async def adapter_search_analytics_semantics(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法搜索问数语义。"}, "failed", False
    query = str(payload.get("query") or "").strip()
    asset_type = str(payload.get("asset_type") or "").strip()
    limit = max(1, min(_as_int(payload.get("limit")) or 20, 100))

    stmt = select(AnalyticsSemanticAsset).where(
        AnalyticsSemanticAsset.project_id == project_id,
        AnalyticsSemanticAsset.asset_type.in_(ASSET_TYPES),
    )
    if asset_type:
        stmt = stmt.where(AnalyticsSemanticAsset.asset_type == asset_type)
    if query:
        like = f"%{query}%"
        stmt = stmt.where(or_(AnalyticsSemanticAsset.name.ilike(like), AnalyticsSemanticAsset.description.ilike(like)))
    rows = (await db.execute(stmt.order_by(AnalyticsSemanticAsset.updated_at.desc()).limit(limit))).scalars().all()
    return {
        "summary": f"找到 {len(rows)} 条问数语义结果。",
        "results": [_asset_payload(row) for row in rows],
    }, "completed", True


async def adapter_validate_question_semantics(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法校验问数语义。"}, "failed", False
    raw_question_id = payload.get("question_id")
    question_pk = _as_int(raw_question_id)
    question_key = "" if question_pk else str(raw_question_id or "").strip()
    question_text = str(payload.get("question_text") or payload.get("question") or "").strip()
    if (question_pk or question_key) and not question_text:
        identity_clause = (
            BusinessQuestion.id == question_pk
            if question_pk
            else BusinessQuestion.question_id == question_key
        )
        question = (
            await db.execute(
                select(BusinessQuestion).where(
                    BusinessQuestion.project_id == project_id,
                    identity_clause,
                )
            )
        ).scalar_one_or_none()
        question_text = question.question_text if question else ""
    assets = (
        await db.execute(
            select(AnalyticsSemanticAsset).where(
                AnalyticsSemanticAsset.project_id == project_id,
                AnalyticsSemanticAsset.asset_type.in_(ASSET_TYPES),
            )
        )
    ).scalars().all()
    matched = []
    normalized_question = question_text.lower()
    for row in assets:
        terms = [row.name, *[str(alias) for alias in _as_list(row.aliases)]]
        if not question_text or any(term and str(term).lower() in normalized_question for term in terms):
            matched.append(row)
    has_rule = any(row.asset_type == "rule" for row in matched)
    issues = []
    if question_text and not matched:
        issues.append("当前问题没有命中的问数语义资产，可能需要补充术语、口径或默认筛选条件。")
    if matched and not has_rule:
        issues.append("已命中术语，但缺少问数规则说明。")
    return {
        "summary": "问数语义校验完成。" if not issues else "问数语义校验发现缺口。",
        "question_text": question_text,
        "matched_assets": [_asset_payload(row) for row in matched],
        "issues": issues,
        "status": "answerable" if not issues else "needs_semantic_enrichment",
    }, "completed", True


async def _plugin_semantic_assets(db, *, project_id: int, asset_type: str = "", asset_ids: list[int] | None = None) -> list[dict[str, Any]]:
    stmt = select(AnalyticsSemanticAsset).where(
        AnalyticsSemanticAsset.project_id == project_id,
        AnalyticsSemanticAsset.asset_type.in_(ASSET_TYPES),
    )
    if asset_type:
        stmt = stmt.where(AnalyticsSemanticAsset.asset_type == asset_type)
    if asset_ids:
        stmt = stmt.where(AnalyticsSemanticAsset.id.in_(asset_ids))
    rows = (await db.execute(stmt.order_by(AnalyticsSemanticAsset.asset_type, AnalyticsSemanticAsset.name))).scalars().all()
    return [_asset_payload(row) for row in rows]


async def _apply_plugin_asset_changes(db, *, project_id: int, result: dict[str, Any]) -> None:
    for item in _as_list(result.get("asset_updates")):
        data = _as_dict(item)
        asset_id = _as_int(data.get("asset_id"))
        if not asset_id:
            continue
        row = await db.scalar(
            select(AnalyticsSemanticAsset).where(
                AnalyticsSemanticAsset.id == asset_id,
                AnalyticsSemanticAsset.project_id == project_id,
            )
        )
        if row is not None:
            row.metadata_json = _as_dict(data.get("metadata"))
            row.updated_at = utc_now()

    for item in _as_list(result.get("asset_mutations")):
        data = _as_dict(item)
        operation = str(data.get("operation") or "")
        row = None
        asset_id = _as_int(data.get("asset_id"))
        if asset_id:
            row = await db.scalar(
                select(AnalyticsSemanticAsset).where(
                    AnalyticsSemanticAsset.id == asset_id,
                    AnalyticsSemanticAsset.project_id == project_id,
                )
            )
        if operation == "create":
            row = AnalyticsSemanticAsset(
                project_id=project_id,
                asset_type=str(data.get("asset_type") or ""),
                name=str(data.get("name") or ""),
                created_at=utc_now(),
            )
            db.add(row)
        if row is None:
            continue
        row.description = str(data.get("description") or row.description or "")
        row.aliases = _as_list(data.get("aliases")) if "aliases" in data else _as_list(row.aliases)
        row.metadata_json = _as_dict(data.get("metadata"))
        row.updated_at = utc_now()
    await db.flush()


async def adapter_pull_analytics_semantics_from_smartqa(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法从问数系统更新语义。"}, "failed", False
    asset_type = str(payload.get("asset_type") or "").strip()
    assets = await _plugin_semantic_assets(db, project_id=project_id, asset_type=asset_type)
    try:
        result = await data_sync_plugin_client.semantic_operation(
            "sync-from-smartqa",
            {**dict(payload), "project_id": project_id, "assets": assets},
        )
        await _apply_plugin_asset_changes(db, project_id=project_id, result=result)
        return {**result, "business_refresh_events": ["analytics_semantics_updated"]}, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_compare_analytics_semantics_with_smartqa(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法对比问数语义。"}, "failed", False
    asset_type = str(payload.get("asset_type") or "").strip()
    assets = await _plugin_semantic_assets(db, project_id=project_id, asset_type=asset_type)
    try:
        result = await data_sync_plugin_client.semantic_operation(
            "smartqa/diff",
            {**dict(payload), "project_id": project_id, "assets": assets},
        )
        return result, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False


async def adapter_publish_analytics_semantics_to_smartqa(db, *, payload, conversation=None, session_id: str = ""):
    project_id = _as_int(payload.get("project_id"))
    if not project_id:
        return {"error": "缺少 project_id，无法发布问数语义。"}, "failed", False
    asset_type = str(payload.get("asset_type") or "").strip()
    asset_ids = [value for value in (_as_int(item) for item in _as_list(payload.get("asset_ids"))) if value]
    assets = await _plugin_semantic_assets(db, project_id=project_id, asset_type=asset_type, asset_ids=asset_ids)
    try:
        result = await data_sync_plugin_client.semantic_operation(
            "publish-to-smartqa",
            {**dict(payload), "project_id": project_id, "assets": assets},
        )
        if not bool(payload.get("dry_run")):
            await _apply_plugin_asset_changes(db, project_id=project_id, result=result)
        return {**result, "business_refresh_events": ["analytics_semantics_published"]}, "completed", True
    except Exception as exc:
        return {"error": str(exc)}, "failed", False

