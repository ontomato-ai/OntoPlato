"""问数语义资产手工维护 API。

这里只提供确定性的项目内 CRUD，AI 生成与发布仍通过现有 Tool 执行。
"""

from __future__ import annotations

from typing import Any, Literal
import hashlib
import logging
import httpx

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.config import settings
from app.deps import get_current_user
from app.models import AnalyticsSemanticAsset, BusinessQuestion, User
from app.schemas_base import BaseResponse
from app.time_utils import utc_datetime_iso, utc_now
from services.tools.adapters.analytics_semantics import (
    adapter_apply_analytics_semantic_operations,
    adapter_compare_analytics_semantics_with_smartqa,
    adapter_load_analytics_semantic_context,
    adapter_publish_analytics_semantics_to_smartqa,
    adapter_pull_analytics_semantics_from_smartqa,
    adapter_validate_question_semantics,
)

from app.services.authz.project_access import verify_project_access

from .ontology._common import _ensure_global_ontology_edit

router = APIRouter(prefix="/analytics-semantics", tags=["analytics-semantics"])
logger = logging.getLogger(__name__)

AssetType = Literal["term", "rule", "metric"]
VALID_ASSET_TYPES = {"term", "rule", "metric"}


class AnalyticsSemanticAssetPayload(BaseModel):
    project_id: int = Field(..., gt=0)
    asset_type: AssetType
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = ""
    aliases: list[Any] = Field(default_factory=list)
    # Metric assets: calculation definition (口径) and structured dimension /
    # filter conditions. Term and rule assets keep these columns empty.
    expression: str | None = ""
    conditions: list[Any] = Field(default_factory=list)
    ontology_refs: list[Any] = Field(default_factory=list)
    field_refs: list[Any] = Field(default_factory=list)
    question_refs: list[Any] = Field(default_factory=list)
    evidence_refs: list[Any] = Field(default_factory=list)
    confidence: float = 0
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_metric_contract(self) -> "AnalyticsSemanticAssetPayload":
        if self.asset_type == "metric" and not (self.expression or "").strip():
            raise ValueError("指标卡片必须填写计算口径（expression）")
        return self


class AnalyticsSemanticSmartqaPullPayload(BaseModel):
    project_id: int = Field(..., gt=0)
    target_id: int | None = None
    asset_type: AssetType | None = None


class AnalyticsSemanticSyncPayload(BaseModel):
    project_id: int = Field(..., gt=0)
    asset_type: AssetType | None = None
    asset_ids: list[int] = Field(default_factory=list)
    target_id: int | None = None
    external_id: str | None = None
    dry_run: bool = False
    delete_remote: bool = False
    name: str | None = None


class NativeSemanticPublishRequest(BaseModel):
    project_id: int = Field(..., gt=0)


def _platform_knowledge_id(project_id: int, asset_id: int) -> str:
    return "semantic_" + hashlib.sha256(f"{project_id}:{asset_id}".encode()).hexdigest()[:32]


def _platform_semantic_text(row: AnalyticsSemanticAsset) -> str:
    kind = {"term": "业务术语", "rule": "业务规则"}.get(row.asset_type, "问数语义")
    lines = [f"【{kind}】{row.name.strip()}"]
    if str(row.description or "").strip():
        lines.append("定义：" + str(row.description).strip())
    aliases = [str(item).strip() for item in _as_list(row.aliases) if str(item).strip()]
    if aliases:
        lines.append("同义词：" + "、".join(aliases))
    return "\n".join(lines)


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _ref_question_key(ref: Any) -> str:
    if isinstance(ref, str):
        return ref
    if isinstance(ref, dict):
        return str(ref.get("question_id") or ref.get("questionId") or ref.get("ref") or "").strip()
    return ""


def _enrich_question_refs(refs: list[Any], question_by_key: dict[str, BusinessQuestion] | None = None) -> list[Any]:
    if not question_by_key:
        return refs
    enriched: list[Any] = []
    for ref in refs:
        key = _ref_question_key(ref)
        question = question_by_key.get(key)
        if not question:
            enriched.append(ref)
            continue
        ref_payload = dict(ref) if isinstance(ref, dict) else {"question_id": key}
        ref_payload.setdefault("title", question.title)
        ref_payload.setdefault("question_text", question.question_text)
        ref_payload.setdefault("summary", question.question_text or question.title)
        enriched.append(ref_payload)
    return enriched


def _asset_payload(row: AnalyticsSemanticAsset, question_by_key: dict[str, BusinessQuestion] | None = None) -> dict[str, Any]:
    metadata = _as_dict(row.metadata_json)
    smartqa = _as_dict(metadata.get("smartqa"))
    question_refs = _as_list(row.question_refs)
    return {
        "id": row.id,
        "project_id": row.project_id,
        "asset_type": row.asset_type,
        "name": row.name,
        "description": row.description or "",
        "aliases": _as_list(row.aliases),
        "ontology_refs": _as_list(row.ontology_refs),
        "field_refs": _as_list(row.field_refs),
        "question_refs": _enrich_question_refs(question_refs, question_by_key),
        "evidence_refs": _as_list(row.evidence_refs),
        "confidence": float(row.confidence or 0),
        "expression": row.expression or "",
        "conditions": _as_list(row.conditions),
        "metadata": metadata,
        "sync_status": smartqa.get("sync_status") or "",
        "remote_missing": bool(smartqa.get("remote_missing")),
        "created_at": utc_datetime_iso(row.created_at) or "",
        "updated_at": utc_datetime_iso(row.updated_at) or "",
    }


def _apply_payload(row: AnalyticsSemanticAsset, payload: AnalyticsSemanticAssetPayload, user: User) -> None:
    row.asset_type = payload.asset_type
    row.name = payload.name.strip()
    row.description = payload.description or ""
    row.aliases = payload.aliases
    if payload.asset_type == "metric":
        row.expression = (payload.expression or "").strip()
        row.conditions = _as_list(payload.conditions)
    else:
        row.expression = ""
        row.conditions = []
    row.ontology_refs = payload.ontology_refs
    row.field_refs = payload.field_refs
    row.question_refs = payload.question_refs
    row.evidence_refs = payload.evidence_refs
    row.status = "confirmed"
    row.confidence = float(payload.confidence or 0)
    row.metadata_json = payload.metadata or {}
    if not row.created_by:
        row.created_by = user.id
    row.updated_at = utc_now()


async def _resolve_sync_asset_ids(db: AsyncSession, payload: AnalyticsSemanticSyncPayload) -> list[int]:
    explicit_ids = [int(asset_id) for asset_id in payload.asset_ids if asset_id]
    if explicit_ids:
        return explicit_ids
    if not payload.asset_type:
        return []
    rows = (
        await db.execute(
            select(AnalyticsSemanticAsset.id).where(
                AnalyticsSemanticAsset.project_id == payload.project_id,
                AnalyticsSemanticAsset.asset_type == payload.asset_type,
            )
        )
    ).scalars().all()
    return [int(row_id) for row_id in rows]


@router.get("", response_model=BaseResponse)
async def list_analytics_semantics(
    project_id: int,
    asset_type: str | None = None,
    query: str | None = None,
    limit: int = 200,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    safe_limit = max(1, min(int(limit or 200), 500))
    stmt = select(AnalyticsSemanticAsset).where(
        AnalyticsSemanticAsset.project_id == project_id,
        AnalyticsSemanticAsset.asset_type.in_(VALID_ASSET_TYPES),
    )
    if asset_type:
        stmt = stmt.where(AnalyticsSemanticAsset.asset_type == asset_type)
    if query:
        like = f"%{query.strip()}%"
        stmt = stmt.where(or_(
            AnalyticsSemanticAsset.name.ilike(like),
            AnalyticsSemanticAsset.description.ilike(like),
        ))
    rows = (
        await db.execute(stmt.order_by(AnalyticsSemanticAsset.asset_type.asc(), AnalyticsSemanticAsset.updated_at.desc()).limit(safe_limit))
    ).scalars().all()
    question_keys = {
        key
        for row in rows
        for ref in _as_list(row.question_refs)
        for key in [_ref_question_key(ref)]
        if key
    }
    question_by_key: dict[str, BusinessQuestion] = {}
    if question_keys:
        questions = (
            await db.execute(
                select(BusinessQuestion).where(
                    BusinessQuestion.project_id == project_id,
                    BusinessQuestion.question_id.in_(question_keys),
                )
            )
        ).scalars().all()
        question_by_key = {question.question_id: question for question in questions}
    return BaseResponse.ok(data={"items": [_asset_payload(row, question_by_key) for row in rows], "total": len(rows)})


@router.post("", response_model=BaseResponse)
async def create_analytics_semantic(
    payload: AnalyticsSemanticAssetPayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, payload.project_id)
    row = AnalyticsSemanticAsset(
        project_id=payload.project_id,
        asset_type=payload.asset_type,
        name=payload.name.strip(),
        created_by=current_user.id,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    _apply_payload(row, payload, current_user)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return BaseResponse.ok(message="问数语义资产已新增", data={"asset": _asset_payload(row)})


@router.put("/{asset_id}", response_model=BaseResponse)
async def update_analytics_semantic(
    asset_id: int,
    payload: AnalyticsSemanticAssetPayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, payload.project_id)
    row = (
        await db.execute(
            select(AnalyticsSemanticAsset).where(
                AnalyticsSemanticAsset.id == asset_id,
                AnalyticsSemanticAsset.project_id == payload.project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return BaseResponse.fail(code=404, message="问数语义资产不存在")
    _apply_payload(row, payload, current_user)
    await db.commit()
    await db.refresh(row)
    return BaseResponse.ok(message="问数语义资产已保存", data={"asset": _asset_payload(row)})


@router.post("/publish-to-smartqa", response_model=BaseResponse)
async def publish_analytics_semantics_to_smartqa(
    payload: AnalyticsSemanticSyncPayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, payload.project_id)
    tool_payload = payload.model_dump()
    tool_payload["asset_ids"] = await _resolve_sync_asset_ids(db, payload)
    result, status, success = await adapter_publish_analytics_semantics_to_smartqa(
        db,
        payload=tool_payload,
        session_id=f"user-{current_user.id}",
    )
    if not success:
        return BaseResponse.fail(
            code=400,
            message=str(result.get("error") or "同步到问数系统失败"),
            error_detail=str(result),
        )
    if not payload.dry_run:
        await db.commit()
    return BaseResponse.ok(message=result.get("summary") or ("问数系统发布预览完成" if payload.dry_run else "已同步到问数系统"), data=result)


@router.get("/native-status", response_model=BaseResponse)
async def native_semantic_status(
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    count = await db.scalar(select(func.count(AnalyticsSemanticAsset.id)).where(
        AnalyticsSemanticAsset.project_id == project_id,
        AnalyticsSemanticAsset.asset_type.in_(["term", "rule"]),
        AnalyticsSemanticAsset.status.in_(["confirmed", "active", "published", "enabled", "approved", "synced"]),
    ))
    return BaseResponse.ok(data={"destination": "ontoplato", "ready": True, "source_count": int(count or 0)})


@router.post("/publish-native", response_model=BaseResponse)
async def publish_analytics_semantics_native(
    payload: NativeSemanticPublishRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Project confirmed terms/rules into OntoPlato's domain knowledge index."""
    if payload.project_id <= 0:
        raise HTTPException(status_code=400, detail="project_id is required")
    project = await verify_project_access(payload.project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, payload.project_id)
    rows = (await db.execute(select(AnalyticsSemanticAsset).where(
        AnalyticsSemanticAsset.project_id == payload.project_id,
        AnalyticsSemanticAsset.asset_type.in_(["term", "rule"]),
        AnalyticsSemanticAsset.status.in_(["confirmed", "active", "published", "enabled", "approved", "synced"]),
    ).order_by(AnalyticsSemanticAsset.id))).scalars().all()
    domain_id = str((project.config or {}).get("platform_domain_id") or "").strip()
    if not domain_id:
        raise HTTPException(status_code=409, detail="当前项目没有 OntoPlato 平台域，无法发布问数语义")
    token = str(settings.ONTOMATO_QUERY_SERVICE_TOKEN or "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="OntoPlato 内部问数服务凭据未配置")
    assets = [{"id": _platform_knowledge_id(payload.project_id, int(row.id)), "type": row.asset_type,
               "name": row.name, "description": row.description or "", "aliases": _as_list(row.aliases)}
              for row in rows]
    body = {"project_id": payload.project_id, "domain_id": domain_id, "assets": [
        {**item, "text": _platform_semantic_text(row)} for item, row in zip(assets, rows, strict=True)
    ]}
    url = str(settings.DATA_ENGINE_INTERNAL_URL or "").rstrip("/") + "/internal/platform/semantic-publications"
    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(url, headers={
                "X-Ontomato-Query-Service-Token": token,
                "X-Ontoplato-Domain-Id": domain_id,
            }, json=body)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"OntoPlato 内部问数服务不可用：{str(exc)[:240]}") from exc
    try:
        result = response.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"OntoPlato 内部问数服务返回非 JSON：HTTP {response.status_code}") from exc
    if response.status_code >= 400 or result.get("success") is False:
        raise HTTPException(status_code=502, detail=str(result.get("message") or result.get("detail") or "OntoPlato 内部问数语义发布失败"))
    return BaseResponse.ok(message="问数语义已发布到 OntoPlato", data={
        "destination": "ontoplato", "project_id": payload.project_id,
        "published_count": int((result.get("data") or {}).get("published_count", len(rows))),
        "skipped_count": int((result.get("data") or {}).get("skipped_count", 0)),
    })


@router.post("/smartqa/diff", response_model=BaseResponse)
async def compare_analytics_semantics_with_smartqa(
    payload: AnalyticsSemanticSyncPayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    result, status, success = await adapter_compare_analytics_semantics_with_smartqa(
        db,
        payload=payload.model_dump(),
        session_id=f"user-{current_user.id}",
    )
    if not success:
        return BaseResponse.fail(
            code=400,
            message=str(result.get("error") or "问数系统差异查询失败"),
            error_detail=str(result),
        )
    return BaseResponse.ok(message=result.get("summary") or "问数系统差异已查询", data=result)


@router.post("/sync-from-smartqa", response_model=BaseResponse)
async def sync_analytics_semantics_from_smartqa(
    payload: AnalyticsSemanticSmartqaPullPayload,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, payload.project_id)
    result, status, success = await adapter_pull_analytics_semantics_from_smartqa(
        db,
        payload=payload.model_dump(),
        session_id=f"user-{current_user.id}",
    )
    if not success:
        return BaseResponse.fail(
            code=400,
            message=str(result.get("error") or "从问数系统更新失败"),
            error_detail=str(result),
        )
    await db.commit()
    return BaseResponse.ok(message=result.get("summary") or "已从问数系统更新", data=result)


@router.delete("/{asset_id}", response_model=BaseResponse)
async def delete_analytics_semantic(
    asset_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    result = await db.execute(
        delete(AnalyticsSemanticAsset).where(
            AnalyticsSemanticAsset.id == asset_id,
            AnalyticsSemanticAsset.project_id == project_id,
        )
    )
    await db.commit()
    return BaseResponse.ok(message="问数语义资产已删除", data={"deleted": result.rowcount or 0})


class BatchDeleteAnalyticsSemanticsPayload(BaseModel):
    asset_ids: list[int] = Field(default_factory=list)


@router.post("/batch-delete", response_model=BaseResponse)
async def batch_delete_analytics_semantics(
    payload: BatchDeleteAnalyticsSemanticsPayload,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除问数语义资产（工作台资源树批量操作）。"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    ids = sorted({int(value) for value in payload.asset_ids})
    if not ids:
        return BaseResponse.ok(message="批量删除完成", data={"deleted": 0, "refresh_events": ["refresh_analytics_semantics"]})
    result = await db.execute(
        delete(AnalyticsSemanticAsset).where(
            AnalyticsSemanticAsset.id.in_(ids),
            AnalyticsSemanticAsset.project_id == project_id,
        )
    )
    await db.commit()
    return BaseResponse.ok(
        message="批量删除问数语义资产完成",
        data={"deleted": result.rowcount or 0, "refresh_events": ["refresh_analytics_semantics"]},
    )


@router.post("/context", response_model=BaseResponse)
async def load_analytics_semantic_context(
    payload: dict = Body(default={}),
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """原生 Agent 读取有界的问数语义、问题、Schema 与建模依据上下文。"""
    await verify_project_access(project_id, current_user, db)
    body = {**dict(payload or {}), "project_id": project_id}
    result, _status, ok = await adapter_load_analytics_semantic_context(db, payload=body)
    if not ok:
        raise HTTPException(status_code=400, detail=str(result.get("error") or "问数语义上下文读取失败"))
    return BaseResponse.ok(data=result)


@router.post("/validate", response_model=BaseResponse)
async def validate_analytics_question_semantics(
    payload: dict = Body(default={}),
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """校验一个业务问题当前命中的问数术语/口径，不修改业务数据。"""
    await verify_project_access(project_id, current_user, db)
    body = {**dict(payload or {}), "project_id": project_id}
    result, _status, ok = await adapter_validate_question_semantics(db, payload=body)
    if not ok:
        raise HTTPException(status_code=400, detail=str(result.get("error") or "问数语义校验失败"))
    return BaseResponse.ok(data=result)


@router.post("/apply", response_model=BaseResponse)
async def apply_analytics_semantic_operations(
    payload: dict = Body(default={}),
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用旧 Harness 的确定性写入适配器保存/删除问数语义，并返回引用校验报告。"""
    await verify_project_access(project_id, current_user, db)
    await _ensure_global_ontology_edit(db, current_user, project_id)
    body = {**dict(payload or {}), "project_id": project_id}
    result, _status, ok = await adapter_apply_analytics_semantic_operations(db, payload=body)
    if not ok:
        await db.rollback()
        raise HTTPException(status_code=400, detail=str(result.get("error") or "问数语义写入失败"))
    await db.commit()
    return BaseResponse.ok(message=str(result.get("summary") or "问数语义操作完成"), data=result)
