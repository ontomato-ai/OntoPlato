"""知识库查询路由。"""
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import NotFoundException
from app.log_config import get_logger
from app.services.authz.project_access import verify_project_access
from app.models import (
    KnowledgeExtractionJob,
    KnowledgeEvidence,
    KnowledgeFlow,
    KnowledgeCanonicalEntity,
    KnowledgeObject,
    KnowledgeObjectAttribute,
    KnowledgeRule,
    KnowledgeRelation,
    OntologyKnowledgeReference,
    OntologyQuestionReference,
    BusinessQuestion,
    KnowledgeSource,
    KnowledgeTerm,
    KnowledgeChangeRecord,
    OntologyModel,
    User,
)
from app.schemas_base import BaseResponse, KnowledgeSearchRequest
from app.schemas.knowledge_v2 import (
    KnowledgeFlowCreateRequest,
    KnowledgeObjectCreateRequest,
    KnowledgeRelationCreateRequest,
    KnowledgeRuleCreateRequest,
    KnowledgeTermCreateRequest,
)
from services import knowledge_query_service as query_service
from services.knowledge_adoption import status_fields

logger = get_logger(__name__)

def _knowledge_object_to_dict(item: KnowledgeObject, *, adoption: Optional[dict] = None) -> dict:
    return {
        "id": item.id,
        "name": item.display_name or item.canonical_name,
        "canonical_name": item.canonical_name,
        "display_name": item.display_name,
        "english_name": item.english_name,
        "domain": item.domain,
        "object_type": item.object_type,
        "definition": item.definition,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "is_core": item.is_core,
        "merge_decision": item.merge_decision or {},
        "merge_strategy": item.merge_strategy,
        "source_summary": item.source_summary or {},
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        **status_fields(item, adoption),
        # 动作/函数候选（业务流程活动/事件节点沉淀），未预加载时返回空列表
        "actions": [
            {
                "id": action.id,
                "name": action.name,
                "display_name": action.display_name,
                "kind": action.kind,
                "definition": action.definition,
                "source_summary": action.source_summary or {},
                "confidence": action.confidence,
            }
            for action in (item.actions if item.actions is not None else [])
        ],
    }


def _knowledge_term_to_dict(item: KnowledgeTerm, *, adoption: Optional[dict] = None) -> dict:
    return {
        "id": item.id,
        "name": item.term,
        "term": item.term,
        "aliases": item.aliases_json or [],
        "english_name": item.english_name,
        "definition": item.definition,
        "domain": item.domain,
        "related_object_id": item.related_object_id,
        "field_mapping_hint": item.field_mapping_hint,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "merge_decision": item.merge_decision or {},
        "merge_strategy": item.merge_strategy,
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        **status_fields(item, adoption),
    }


def _knowledge_rule_to_dict(item: KnowledgeRule, *, adoption: Optional[dict] = None) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "rule_kind": item.rule_kind,
        "description": item.description,
        "applicable_scope": item.applicable_scope,
        "applicable_object_id": item.applicable_object_id,
        "condition_expression": item.condition_expression,
        "business_formula": item.business_formula,
        "severity": item.severity,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "merge_decision": item.merge_decision or {},
        "merge_strategy": item.merge_strategy,
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        **status_fields(item, adoption),
    }


def _knowledge_relation_to_dict(
    item: KnowledgeRelation,
    *,
    adoption: Optional[dict] = None,
    subject_object_name: str = None,
    object_object_name: str = None,
) -> dict:
    return {
        "id": item.id,
        "subject_object_id": item.subject_object_id,
        "subject_object_name": subject_object_name or str(item.subject_object_id),
        "predicate": item.predicate,
        "object_object_id": item.object_object_id,
        "object_object_name": object_object_name or str(item.object_object_id),
        "relation_type": item.relation_type,
        "description": item.description,
        "evidence_type": item.evidence_type,
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "merge_decision": item.merge_decision or {},
        "merge_strategy": item.merge_strategy,
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        **status_fields(item, adoption),
    }


def _knowledge_flow_to_dict(item: KnowledgeFlow, *, adoption: Optional[dict] = None) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "flow_type": item.flow_type,
        "description": item.description,
        "participants": item.participants_json or [],
        "nodes": item.nodes_json or [],
        "edges": item.edges_json or [],
        "lane_positions": item.lane_positions_json or {},
        "confidence": item.confidence,
        "has_risk": bool(item.has_risk),
        "risk_reasons": item.risk_reasons or [],
        "merge_decision": item.merge_decision or {},
        "merge_strategy": item.merge_strategy,
        "created_from_job_id": item.created_from_job_id,
        "extraction_task_id": item.created_from_job_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        **status_fields(item, adoption),
    }


def _evidence_to_dict(item: KnowledgeEvidence) -> dict:
    return {
        "id": item.id,
        "evidence_type": item.evidence_type,
        "artifact_uri": item.artifact_uri,
        "snippet": item.snippet,
        "locator": item.locator_json or {},
        "payload": item.structured_payload_json or {},
        "confidence": item.confidence,
    }


__all__ = [name for name in globals() if not name.startswith("__")]
