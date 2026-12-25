"""Workbench business question support summary.

This read model answers one practical question for the ontology workbench:
can the current ontology support the confirmed business questions? It only
aggregates persisted questions and validation results.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import AnalyticsSemanticAsset, User
from app.time_utils import utc_datetime_iso
from app.models.business_question import (
    BusinessQuestion,
    BusinessQuestionSet,
    OntologyQuestionReference,
    OntologyQuestionValidation,
)
from services.ontology_repository import OntologyRepository


STATUS_LABELS = {
    "answerable": "可回答",
    "partially_answerable": "部分可回答",
    "not_answerable": "不可回答",
    "ambiguous": "口径不清",
    "not_validated": "未验证",
}
ANALYTICS_SEMANTIC_BUCKETS = {
    "term": "terms",
    "rule": "rules",
}


def _rate(part: int, total: int) -> float:
    return round((part / total) * 100, 1) if total else 0.0


def _avg(values: Iterable[float]) -> float:
    rows = [float(value or 0) for value in values]
    return round(sum(rows) / len(rows), 1) if rows else 0.0


def _normalize_status(status: str | None) -> str:
    value = str(status or "").strip().lower()
    return value if value in STATUS_LABELS else "not_validated"


def _status_rank(status: str) -> int:
    return {
        "not_answerable": 0,
        "ambiguous": 1,
        "partially_answerable": 2,
        "not_validated": 3,
        "answerable": 4,
    }.get(status, 5)


def _priority_rank(priority: str | None) -> int:
    return {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(str(priority or "").lower(), 2)


def _latest_validation_by_question(validations: Iterable[OntologyQuestionValidation]) -> Dict[int, OntologyQuestionValidation]:
    latest: Dict[int, OntologyQuestionValidation] = {}
    for row in validations:
        existing = latest.get(row.question_id)
        if not existing or (row.validated_at, row.id) > (existing.validated_at, existing.id):
            latest[row.question_id] = row
    return latest


def _gap(category: str, name: str, question: BusinessQuestion, validation: OntologyQuestionValidation) -> Dict[str, Any]:
    return {
        "category": category,
        "name": str(name or ""),
        "question_id": question.question_id,
        "question_title": question.title,
        "validation_id": validation.validation_id,
        "status": "待补齐",
        "suggestion": "补齐对应本体要素后重新执行业务问题验证。",
    }


def _question_reference_target(item: OntologyQuestionReference) -> Dict[str, Any]:
    metadata = item.metadata_json or {}
    target_type = str(item.target_type or "").strip().lower()
    target_key = str(item.target_key or "").strip()
    class_name = str(metadata.get("className") or metadata.get("class_name") or "").strip()
    attribute_name = str(metadata.get("attributeName") or metadata.get("attribute_name") or "").strip()
    relation_key = str(metadata.get("relationKey") or metadata.get("relation_key") or "").strip()
    if target_type == "object" and not class_name:
        class_name = target_key
    if target_type == "attribute" and target_key and "." in target_key:
        parts = target_key.split(".")
        class_name = class_name or parts[0]
        attribute_name = attribute_name or ".".join(parts[1:])
    if target_type in {"relation", "relationship"} and not relation_key:
        relation_key = target_key
    return {
        "id": item.id,
        "targetType": target_type,
        "target_type": target_type,
        "targetKey": target_key,
        "target_key": target_key,
        "className": class_name,
        "class_name": class_name,
        "attributeName": attribute_name,
        "attribute_name": attribute_name,
        "relationKey": relation_key,
        "relation_key": relation_key,
        "supportRole": item.support_role,
        "support_role": item.support_role,
        "validationStatus": item.validation_status,
        "validation_status": item.validation_status,
        "missingReason": item.missing_reason,
        "missing_reason": item.missing_reason,
        "confidence": float(item.confidence or 0),
        "source": item.source,
        "reason": item.reason,
        "evidenceRefs": item.evidence_refs or [],
        "evidence_refs": item.evidence_refs or [],
        "metadata": metadata,
    }


def _question_reference_payload(items: Iterable[OntologyQuestionReference]) -> Dict[str, Any]:
    targets = [_question_reference_target(item) for item in items]
    class_names: List[str] = []
    relation_keys: List[str] = []
    for target in targets:
        class_name = str(target.get("className") or "").strip()
        relation_key = str(target.get("relationKey") or "").strip()
        if class_name and class_name not in class_names:
            class_names.append(class_name)
        if relation_key and relation_key not in relation_keys:
            relation_keys.append(relation_key)
    return {
        "referenced": bool(targets),
        "referenceCount": len(targets),
        "reference_count": len(targets),
        "targets": targets,
        "classNames": class_names,
        "class_names": class_names,
        "relationKeys": relation_keys,
        "relation_keys": relation_keys,
        "relationKey": relation_keys[0] if relation_keys else "",
        "relation_key": relation_keys[0] if relation_keys else "",
    }


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def _analytics_asset_payload(row: AnalyticsSemanticAsset) -> Dict[str, Any]:
    return {
        "id": row.id,
        "assetType": row.asset_type,
        "asset_type": row.asset_type,
        "name": row.name,
        "description": row.description or "",
        "aliases": row.aliases or [],
        "expression": row.expression or "",
        "conditions": row.conditions or [],
        "fieldRefs": row.field_refs or [],
        "field_refs": row.field_refs or [],
        "ontologyRefs": row.ontology_refs or [],
        "ontology_refs": row.ontology_refs or [],
        "status": row.status,
        "confidence": float(row.confidence or 0),
        "metadata": row.metadata_json or {},
    }


def _empty_analytics_semantics_payload() -> Dict[str, Any]:
    return {
        "summary": {
            "total": 0,
            "terms": 0,
            "rules": 0,
        },
        "terms": [],
        "rules": [],
    }


def _question_ref_matches(ref: Any, question: BusinessQuestion) -> bool:
    if isinstance(ref, dict):
        candidates = {
            str(ref.get("question_id") or ref.get("id") or "").strip(),
            str(ref.get("question_key") or ref.get("key") or "").strip(),
            str(ref.get("questionId") or "").strip(),
            str(ref.get("title") or ref.get("question_title") or "").strip(),
        }
    else:
        candidates = {str(ref or "").strip()}
    expected = {
        str(question.id),
        str(question.question_id or ""),
        str(question.title or ""),
        str(question.question_text or ""),
    }
    return bool(candidates.intersection(expected))


def _build_analytics_semantics_by_question(
    questions: Iterable[BusinessQuestion],
    assets: Iterable[AnalyticsSemanticAsset],
) -> Dict[int, Dict[str, Any]]:
    result: Dict[int, Dict[str, Any]] = {question.id: _empty_analytics_semantics_payload() for question in questions}
    question_by_id = {question.id: question for question in questions}
    for asset in assets:
        bucket = ANALYTICS_SEMANTIC_BUCKETS.get(str(asset.asset_type or ""))
        if not bucket:
            continue
        payload = _analytics_asset_payload(asset)
        for question in question_by_id.values():
            if not any(_question_ref_matches(ref, question) for ref in _as_list(asset.question_refs)):
                continue
            question_payload = result.setdefault(question.id, _empty_analytics_semantics_payload())
            question_payload[bucket].append(payload)

    for payload in result.values():
        summary = payload["summary"]
        summary["terms"] = len(payload["terms"])
        summary["rules"] = len(payload["rules"])
        summary["total"] = summary["terms"] + summary["rules"]
    return result


async def build_workbench_question_summary(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int,
) -> Dict[str, Any]:
    """Aggregate business-question answerability facts for the workbench."""
    repo = OntologyRepository(db)
    model = await repo.get_model(project_id=project_id, ontology_id=ontology_id)
    if not model:
        return {
            "ontology_id": ontology_id,
            "question_support": {
                "total_question_count": 0,
                "validated_question_count": 0,
                "answerable_count": 0,
                "partially_answerable_count": 0,
                "not_answerable_count": 0,
                "ambiguous_count": 0,
                "not_validated_count": 0,
                "answerable_rate": 0.0,
                "average_answerability_score": 0.0,
                "average_coverage_score": 0.0,
            },
            "question_rows": [],
            "question_rows_total": 0,
            "question_rows_truncated": False,
            "question_rows_next_offset": None,
            "model_gaps": [],
            "model_gaps_total": 0,
            "question_sets": [],
            "actions": [],
        }

    question_sets = (
        await db.execute(
            select(BusinessQuestionSet)
            .where(BusinessQuestionSet.project_id == project_id)
            .order_by(BusinessQuestionSet.created_at.desc(), BusinessQuestionSet.id.desc())
        )
    ).scalars().all()
    questions = (
        await db.execute(
            select(BusinessQuestion)
            .options(selectinload(BusinessQuestion.question_set))
            .where(
                BusinessQuestion.project_id == project_id,
                BusinessQuestion.status != "archived",
            )
        )
    ).scalars().all()
    creator_ids = {int(question.created_by) for question in questions if question.created_by is not None}
    creators = {}
    if creator_ids:
        creator_rows = (
            await db.execute(select(User).where(User.id.in_(creator_ids)))
        ).scalars().all()
        creators = {
            int(user.id): (user.full_name or user.username or f"用户 {user.id}")
            for user in creator_rows
        }
    validations = (
        await db.execute(
            select(OntologyQuestionValidation)
            .where(
                OntologyQuestionValidation.project_id == project_id,
                OntologyQuestionValidation.ontology_version_id == model.id,
            )
            .order_by(OntologyQuestionValidation.validated_at.desc(), OntologyQuestionValidation.id.desc())
        )
    ).scalars().all()
    latest_validations = _latest_validation_by_question(validations)
    question_refs = (
        await db.execute(
            select(OntologyQuestionReference)
            .where(
                OntologyQuestionReference.project_id == project_id,
                OntologyQuestionReference.ontology_id == model.id,
                OntologyQuestionReference.question_id.in_([question.id for question in questions]),
            )
            .order_by(
                OntologyQuestionReference.question_id.asc(),
                OntologyQuestionReference.validation_status.desc(),
                OntologyQuestionReference.target_type.asc(),
                OntologyQuestionReference.target_key.asc(),
            )
        )
    ).scalars().all()
    refs_by_question: Dict[int, List[OntologyQuestionReference]] = {}
    for ref in question_refs:
        refs_by_question.setdefault(ref.question_id, []).append(ref)
    analytics_assets = (
        await db.execute(
            select(AnalyticsSemanticAsset)
            .where(
                AnalyticsSemanticAsset.project_id == project_id,
                AnalyticsSemanticAsset.asset_type.in_(ANALYTICS_SEMANTIC_BUCKETS.keys()),
            )
            .order_by(AnalyticsSemanticAsset.asset_type.asc(), AnalyticsSemanticAsset.updated_at.desc())
        )
    ).scalars().all()
    analytics_semantics_by_question = _build_analytics_semantics_by_question(questions, analytics_assets)

    rows: List[Dict[str, Any]] = []
    gaps: List[Dict[str, Any]] = []
    for question in questions:
        validation = latest_validations.get(question.id)
        status = _normalize_status(validation.validation_status if validation else None)
        missing_entities = list(validation.missing_entities or []) if validation else []
        missing_relations = list(validation.missing_relations or []) if validation else []
        missing_attributes = list(validation.missing_attributes or []) if validation else []

        if validation:
            for item in missing_entities:
                gaps.append(_gap("缺少对象", item, question, validation))
            for item in missing_relations:
                gaps.append(_gap("缺少关系", item, question, validation))
            for item in missing_attributes:
                gaps.append(_gap("缺少属性", item, question, validation))

        question_reference_payload = _question_reference_payload(refs_by_question.get(question.id, []))
        rows.append(
            {
                "question_id": question.question_id,
                "question_db_id": question.id,
                "title": question.title,
                "question_text": question.question_text,
                "scenario_type": question.scenario_type,
                "question_type": question.question_type,
                "complexity_level": question.complexity_level,
                "priority": question.priority,
                "notes": question.notes or "",
                "origin": question.origin,
                "created_by": question.created_by,
                "created_by_name": creators.get(int(question.created_by)) if question.created_by is not None else None,
                "created_at": utc_datetime_iso(question.created_at),
                "updated_at": utc_datetime_iso(question.updated_at),
                "evidence_summary": question.evidence_summary or "",
                "expected_answer_shape": question.expected_answer_shape or {},
                "expected_entities": list(question.expected_entities or []),
                "expected_relations": list(question.expected_relations or []),
                "expected_attributes": list(question.expected_attributes or []),
                "expected_datasources": list(question.expected_datasources or []),
                "question_set_id": question.question_set_id,
                "question_set_name": question.question_set.name if question.question_set else "",
                "validation_id": validation.validation_id if validation else None,
                "validation_status": status,
                "status_label": STATUS_LABELS[status],
                "answerability_score": float(validation.answerability_score or 0) if validation else 0.0,
                "coverage_score": float(validation.coverage_score or 0) if validation else 0.0,
                "missing_entities": missing_entities,
                "missing_relations": missing_relations,
                "missing_attributes": missing_attributes,
                "ambiguity_notes": validation.ambiguity_notes if validation else "",
                "suggested_repairs": list(validation.suggested_repairs or []) if validation else [],
                "evidence_path": list(validation.evidence_path or []) if validation else [],
                "questionOntologyReferences": question_reference_payload,
                "question_ontology_references": question_reference_payload,
                "analyticsSemantics": analytics_semantics_by_question.get(question.id, _empty_analytics_semantics_payload()),
                "analytics_semantics": analytics_semantics_by_question.get(question.id, _empty_analytics_semantics_payload()),
                "validated_at": utc_datetime_iso(validation.validated_at) if validation else None,
            }
        )

    rows.sort(key=lambda item: (_priority_rank(item.get("priority")), _status_rank(item["validation_status"]), item.get("title") or ""))

    status_counts = Counter(row["validation_status"] for row in rows)
    validated_count = sum(1 for row in rows if row["validation_status"] != "not_validated")
    answerable_count = status_counts["answerable"]
    partial_count = status_counts["partially_answerable"]
    total_count = len(rows)

    question_set_payloads = [
        {
            "id": item.id,
            "question_set_id": item.question_set_id,
            "name": item.name,
            "scope_type": item.scope_type,
            "status": item.status,
            "question_count": sum(1 for question in questions if question.question_set_id == item.id),
        }
        for item in question_sets
    ]

    gap_counter = Counter((gap["category"], gap["name"]) for gap in gaps)
    compact_gaps = []
    seen_gap_keys = set()
    for gap in gaps:
        key = (gap["category"], gap["name"])
        if key in seen_gap_keys:
            continue
        seen_gap_keys.add(key)
        compact_gaps.append(
            {
                **gap,
                "affected_question_count": gap_counter[key],
            }
        )

    return {
        "ontology_id": model.id,
        "generated_from": "business_question_validations",
        "question_support": {
            "total_question_count": total_count,
            "validated_question_count": validated_count,
            "answerable_count": answerable_count,
            "partially_answerable_count": partial_count,
            "not_answerable_count": status_counts["not_answerable"],
            "ambiguous_count": status_counts["ambiguous"],
            "not_validated_count": status_counts["not_validated"],
            "answerable_rate": _rate(answerable_count, total_count),
            "supported_rate": _rate(answerable_count + partial_count, total_count),
            "average_answerability_score": _avg(row["answerability_score"] for row in rows if row["validation_status"] != "not_validated"),
            "average_coverage_score": _avg(row["coverage_score"] for row in rows if row["validation_status"] != "not_validated"),
        },
        "question_rows": rows,
        "question_rows_total": total_count,
        "question_rows_truncated": False,
        "question_rows_next_offset": None,
        "model_gaps": compact_gaps,
        "model_gaps_total": len(compact_gaps),
        "question_sets": question_set_payloads,
        "actions": [
            {"key": "validate_business_questions", "label": "AI 验证业务问题"},
            {"key": "repair_question_gaps", "label": "让 AI 修复问题缺口"},
        ],
    }
