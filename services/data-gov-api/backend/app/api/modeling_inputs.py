"""建模输入路由。"""
from typing import List, Optional
import re

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import NotFoundException
from app.services.authz.project_access import verify_project_access
from app.models import (
    ArtifactBundle,
    ConfirmedLogicalTable,
    DataSource,
    KnowledgeSource,
    ModelingInputSnapshot,
    SemanticHintSet,
    TableSchema,
    User,
)
from app.schemas.modeling_input import (
    ConfirmedLogicalTableResponse,
    ModelingInputDetail,
    ModelingInputSummary,
    SemanticHintResponse,
)
from app.schemas_base import BaseResponse

router = APIRouter(prefix="/modeling-inputs", tags=["建模输入"])

def _artifact_uri_map(bundle: ArtifactBundle) -> dict:
    """将 bundle.items 转为 artifact_type -> uri。"""
    return {
        item.artifact_type: item.storage_uri
        for item in bundle.items
        if item.storage_uri
    }


def _normalize_semantic_hints(semantic_inline: Optional[dict]) -> List[dict]:
    if not isinstance(semantic_inline, dict):
        return []
    normalized: List[dict] = [
        item for item in list(semantic_inline.get("hints") or [])
        if isinstance(item, dict)
    ]

    semantics = semantic_inline.get("semantics") or {}
    if not isinstance(semantics, dict):
        return normalized

    field_meanings = semantics.get("field_meanings") or {}
    for field_name, business_name in field_meanings.items():
        if not field_name or not business_name:
            continue
        normalized.append({
            "hint_type": "field_meaning",
            "subject_name": str(business_name).strip(),
            "field": field_name,
            "column_name": field_name,
            "business_name": business_name,
            "confidence": 0.72,
        })

    field_meaning_map = {
        str(field_name): str(business_name)
        for field_name, business_name in field_meanings.items()
        if field_name and business_name
    }

    for enum in semantics.get("enums") or []:
        if not isinstance(enum, dict):
            continue
        field_name = enum.get("field")
        values = enum.get("values") or []
        if not field_name or not values:
            continue
        normalized.append({
            "hint_type": "enum_constraint",
            "subject_name": field_meaning_map.get(str(field_name)) or field_name,
            "field": field_name,
            "column_name": field_name,
            "enum_values": values,
            "confidence": float(enum.get("confidence", 0.82) or 0.82),
        })

    for issue in semantics.get("quality_issues") or []:
        if not isinstance(issue, dict):
            continue
        field_name = issue.get("field")
        issue_name = issue.get("issue")
        if not field_name or not issue_name:
            continue
        normalized.append({
            "hint_type": "quality_issue",
            "subject_name": field_meaning_map.get(str(field_name)) or field_name,
            "field": field_name,
            "column_name": field_name,
            "issue": issue_name,
            "detail": issue.get("detail"),
            "severity": issue.get("severity") or "warning",
            "confidence": float(issue.get("confidence", 0.66) or 0.66),
        })
    return normalized


def _build_synthetic_snapshot_summary(
    datasource: DataSource,
    schemas: List[TableSchema],
) -> dict:
    """基于现有表结构生成兜底建模输入摘要。"""
    return {
        "synthetic_mode": "table_schema_fallback",
        "datasource_id": datasource.id,
        "datasource_name": datasource.name,
        "connector_type": datasource.type,
        "table_count": len(schemas),
        "table_names": [item.table_name for item in schemas],
        "quality_score": 60.0,
        "diagnosis_confidence": 55.0,
        "semantic_confidence": 35.0,
        "recommended_reason": "当前尚无 Artifact Bundle，使用现有表结构生成建模输入快照",
    }


def _is_document_source(datasource: DataSource) -> bool:
    config = datasource.config or {}
    capabilities = config.get("capabilities") or {}
    return (
        str(datasource.type or "").lower() == "document_source"
        or config.get("storage_mode") == "document"
        or bool(capabilities.get("has_document_chunks"))
    )


def _safe_document_preview_text(value: object, limit: int = 300) -> str:
    text = str(value or "")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


async def _build_document_snapshot_summary(
    datasource: DataSource,
    db: AsyncSession,
) -> dict:
    config = datasource.config or {}
    metadata = dict(config.get("document_metadata") or {})
    parse_result = dict(config.get("document_parse_result") or {})
    source_result = await db.execute(
        select(KnowledgeSource)
        .where(
            KnowledgeSource.project_id == datasource.project_id,
            KnowledgeSource.datasource_id == datasource.id,
            KnowledgeSource.source_kind == "document_source",
        )
        .order_by(KnowledgeSource.created_at.desc(), KnowledgeSource.id.desc())
    )
    knowledge_source = source_result.scalars().first()
    source_metadata = dict(knowledge_source.metadata_json or {}) if knowledge_source else {}
    chunks = parse_result.get("chunks") or source_metadata.get("chunks") or []
    chapters = parse_result.get("chapters") or source_metadata.get("chapters") or []
    chunk_count = int(metadata.get("chunk_count") or source_metadata.get("chunk_count") or len(chunks) or 0)
    chapter_count = int(metadata.get("chapter_count") or source_metadata.get("chapter_count") or len(chapters) or 0)
    source_content_length = len(knowledge_source.content or "") if knowledge_source else 0
    char_count = int(metadata.get("char_count") or source_content_length or 0)
    return {
        "synthetic_mode": "document_source_fallback",
        "source_type": "document_source",
        "evidence_mode": "document_evidence",
        "sync_supported": False,
        "datasource_id": datasource.id,
        "datasource_name": datasource.name,
        "connector_type": datasource.type,
        "file_name": metadata.get("file_name") or config.get("file_name") or datasource.name,
        "mime_type": metadata.get("mime_type") or (knowledge_source.content_type if knowledge_source else None),
        "encoding": metadata.get("encoding"),
        "parse_status": metadata.get("parse_status") or "uploaded",
        "knowledge_status": metadata.get("knowledge_status") or "pending",
        "chapter_count": chapter_count,
        "chunk_count": chunk_count,
        "char_count": char_count,
        "chapter_titles": [item.get("title") for item in chapters[:20] if isinstance(item, dict) and item.get("title")],
        "chunk_preview": [
            {
                "chunk_index": item.get("chunk_index"),
                "chapter_title": item.get("chapter_title"),
                "content": _safe_document_preview_text(item.get("content"), 300),
            }
            for item in chunks[:5]
            if isinstance(item, dict)
        ],
        "quality_score": 70.0 if chunk_count else 45.0,
        "diagnosis_confidence": 65.0 if chunk_count else 40.0,
        "semantic_confidence": 60.0 if chunk_count else 35.0,
        "recommended_reason": "文档型建模源使用解析后的章节、分块和知识来源作为本体建模依据，不需要源分析快照。",
    }


async def _ensure_document_source_snapshot(
    project_id: int,
    datasource: DataSource,
    db: AsyncSession,
) -> Optional[ModelingInputSnapshot]:
    """为文档型建模源生成可直接建模的轻量快照。"""
    if not _is_document_source(datasource):
        return None

    bundle_code = f"document-source-{datasource.id}"
    result = await db.execute(
        select(ModelingInputSnapshot).where(ModelingInputSnapshot.bundle_id == bundle_code)
    )
    snapshot = result.scalar_one_or_none()
    summary = await _build_document_snapshot_summary(datasource, db)

    if snapshot:
        snapshot.datasource_id = datasource.id
        snapshot.project_id = project_id
        snapshot.status = "ready"
        snapshot.review_required = False
        snapshot.recommended_next_action = "direct_modeling"
        snapshot.quality_score = summary["quality_score"]
        snapshot.diagnosis_confidence = summary["diagnosis_confidence"]
        snapshot.semantic_confidence = summary["semantic_confidence"]
        snapshot.summary_json = summary
        await db.commit()
        await db.refresh(snapshot)
        return snapshot

    snapshot = ModelingInputSnapshot(
        project_id=project_id,
        datasource_id=datasource.id,
        bundle_id=bundle_code,
        analysis_run_id=bundle_code,
        manifest_uri="memory://document-source-modeling-input.json",
        source_analysis_uri=None,
        logical_tables_uri="memory://document-source-logical-tables.json",
        semantic_hints_uri=None,
        profiling_report_uri=None,
        review_required=False,
        recommended_next_action="direct_modeling",
        status="ready",
        quality_score=summary["quality_score"],
        diagnosis_confidence=summary["diagnosis_confidence"],
        semantic_confidence=summary["semantic_confidence"],
        summary_json=summary,
    )
    db.add(snapshot)
    await db.commit()
    await db.refresh(snapshot)
    return snapshot


async def _ensure_synthetic_snapshot(
    project_id: int,
    datasource: DataSource,
    db: AsyncSession,
) -> Optional[ModelingInputSnapshot]:
    """当项目尚未产生 ArtifactBundle 时，基于表结构兜底生成快照。"""
    if _is_document_source(datasource):
        return await _ensure_document_source_snapshot(project_id, datasource, db)

    schema_result = await db.execute(
        select(TableSchema)
        .where(TableSchema.data_source_id == datasource.id)
        .order_by(TableSchema.table_name.asc())
    )
    schemas = list(schema_result.scalars().all())
    if not schemas:
        return None

    bundle_code = f"synthetic-datasource-{datasource.id}"
    result = await db.execute(
        select(ModelingInputSnapshot).where(ModelingInputSnapshot.bundle_id == bundle_code)
    )
    snapshot = result.scalar_one_or_none()
    summary = _build_synthetic_snapshot_summary(datasource, schemas)

    if snapshot:
        snapshot.summary_json = summary
        snapshot.datasource_id = datasource.id
        snapshot.project_id = project_id
        snapshot.status = "ready"
        snapshot.review_required = False
        snapshot.recommended_next_action = "direct_modeling"
        await db.commit()
        await db.refresh(snapshot)
        return snapshot

    snapshot = ModelingInputSnapshot(
        project_id=project_id,
        datasource_id=datasource.id,
        bundle_id=bundle_code,
        analysis_run_id=bundle_code,
        manifest_uri="memory://synthetic-modeling-input.json",
        source_analysis_uri=None,
        logical_tables_uri="memory://synthetic-logical-tables.json",
        semantic_hints_uri=None,
        profiling_report_uri=None,
        review_required=False,
        recommended_next_action="direct_modeling",
        status="ready",
        quality_score=summary["quality_score"],
        diagnosis_confidence=summary["diagnosis_confidence"],
        semantic_confidence=summary["semantic_confidence"],
        summary_json=summary,
    )
    db.add(snapshot)
    await db.commit()
    await db.refresh(snapshot)
    return snapshot


def _build_synthetic_logical_table_rows(
    project_id: int,
    datasource_id: int,
    schemas: List[TableSchema],
) -> List[dict]:
    """将 TableSchema 退化成 ConfirmedLogicalTable 的稳定响应结构。"""
    rows: List[dict] = []
    for schema in schemas:
        columns = list(schema.columns or [])
        primary_key_fields = [
            item.get("name")
            for item in columns
            if item.get("name") and (
                item.get("is_primary_key")
                or item.get("primary_key")
                or item.get("pk")
            )
        ]
        rows.append({
            "id": schema.id,
            "confirmed_table_id": f"synthetic-{datasource_id}-{schema.table_name}",
            "project_id": project_id,
            "datasource_id": datasource_id,
            "name": schema.table_name,
            "display_name": schema.table_comment or schema.table_name,
            "source_object_ref": {
                "schema_name": schema.schema_name,
                "table_name": schema.table_name,
                "table_ref": schema.table_ref,
            },
            "columns": columns,
            "primary_key_strategy": "source_declared" if primary_key_fields else "none",
            "primary_key_fields": primary_key_fields,
            "surrogate_key_enabled": False,
            "profiling_summary": {"row_count": schema.row_count},
            "semantic_summary": {"synthetic_mode": True},
            "status": "confirmed",
            "confirmed_at": schema.updated_at or schema.created_at,
        })
    return rows


async def _ensure_snapshot(bundle: ArtifactBundle, db: AsyncSession) -> ModelingInputSnapshot:
    """基于现有 ArtifactBundle 惰性生成建模输入快照。"""
    result = await db.execute(
        select(ModelingInputSnapshot).where(ModelingInputSnapshot.bundle_id == bundle.bundle_id)
    )
    snapshot = result.scalar_one_or_none()
    if snapshot:
        return snapshot

    artifact_map = _artifact_uri_map(bundle)
    summary = bundle.summary or {}
    snapshot = ModelingInputSnapshot(
        project_id=bundle.project_id,
        datasource_id=bundle.data_source_id,
        bundle_id=bundle.bundle_id,
        analysis_run_id=bundle.analysis_run_id,
        manifest_uri=bundle.manifest_uri or artifact_map.get("artifact_manifest") or "",
        source_analysis_uri=artifact_map.get("source_analysis"),
        logical_tables_uri=artifact_map.get("logical_tables"),
        semantic_hints_uri=artifact_map.get("semantic_hints"),
        profiling_report_uri=artifact_map.get("profiling_report"),
        review_required=bool(bundle.review_required),
        recommended_next_action=bundle.recommended_next_action,
        status="review_required" if bundle.review_required else "ready",
        quality_score=float(summary.get("quality_score", 0.0) or 0.0),
        diagnosis_confidence=float(summary.get("diagnosis_confidence", 0.0) or 0.0),
        semantic_confidence=float(summary.get("semantic_confidence", 0.0) or 0.0),
        summary_json=summary,
    )
    db.add(snapshot)
    await db.flush()

    semantic_inline = next(
        (item.inline_summary for item in bundle.items if item.artifact_type == "semantic_hints" and item.inline_summary),
        None,
    )
    hints = _normalize_semantic_hints(semantic_inline)
    for hint in hints:
        db.add(
            SemanticHintSet(
                project_id=bundle.project_id,
                datasource_id=bundle.data_source_id,
                snapshot_id=snapshot.id,
                table_key=hint.get("table_key") or hint.get("table") or hint.get("table_name"),
                hint_type=hint.get("hint_type") or hint.get("type") or "semantic_hint",
                subject_name=hint.get("subject_name") or hint.get("subject"),
                payload_json=hint,
                confidence=float(hint.get("confidence", 0.0) or 0.0),
                status="ready",
            )
        )

    await db.commit()
    await db.refresh(snapshot)
    return snapshot


@router.get("")
async def list_modeling_inputs(
    project_id: int = Query(..., description="项目 ID"),
    datasource_id: Optional[int] = Query(None, description="数据源 ID"),
    status: Optional[str] = Query(None, description="快照状态"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出可直接用于本体建模的事实输入。"""
    await verify_project_access(project_id, current_user, db)

    bundle_query = (
        select(ArtifactBundle)
        .options(selectinload(ArtifactBundle.items))
        .where(ArtifactBundle.project_id == project_id)
        .where(ArtifactBundle.status.in_(["ready", "completed", "confirmed"]))
        .order_by(ArtifactBundle.created_at.desc())
    )
    if datasource_id is not None:
        bundle_query = bundle_query.where(ArtifactBundle.data_source_id == datasource_id)

    bundle_result = await db.execute(bundle_query)
    bundles = bundle_result.scalars().unique().all()

    items: List[ModelingInputSummary] = []
    for bundle in bundles:
        snapshot = await _ensure_snapshot(bundle, db)
        if status and snapshot.status != status:
            continue
        items.append(ModelingInputSummary.model_validate(snapshot))

    if not items:
        datasource_query = (
            select(DataSource)
            .where(DataSource.project_id == project_id)
            .order_by(DataSource.updated_at.desc(), DataSource.id.desc())
        )
        if datasource_id is not None:
            datasource_query = datasource_query.where(DataSource.id == datasource_id)
        datasource_result = await db.execute(datasource_query)
        datasources = datasource_result.scalars().all()
        for datasource in datasources:
            snapshot = await _ensure_synthetic_snapshot(project_id, datasource, db)
            if snapshot is None:
                continue
            if status and snapshot.status != status:
                continue
            items.append(ModelingInputSummary.model_validate(snapshot))

    return BaseResponse.ok(
        message="建模输入列表已查询",
        data={"items": [item.model_dump() for item in items], "total": len(items)},
    )


@router.get("/{snapshot_id}")
async def get_modeling_input(
    snapshot_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取单个建模输入详情。"""
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(ModelingInputSnapshot).where(
            ModelingInputSnapshot.id == snapshot_id,
            ModelingInputSnapshot.project_id == project_id,
        )
    )
    snapshot = result.scalar_one_or_none()
    if not snapshot:
        raise NotFoundException("ModelingInputSnapshot", snapshot_id)

    return BaseResponse.ok(
        message="建模输入详情已查询",
        data=ModelingInputDetail.model_validate(snapshot).model_dump(),
    )


@router.get("/{snapshot_id}/logical-tables")
async def list_logical_tables(
    snapshot_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出某个快照下的确认逻辑表。"""
    await verify_project_access(project_id, current_user, db)

    snapshot_result = await db.execute(
        select(ModelingInputSnapshot).where(
            ModelingInputSnapshot.id == snapshot_id,
            ModelingInputSnapshot.project_id == project_id,
        )
    )
    snapshot = snapshot_result.scalar_one_or_none()
    if not snapshot:
        raise NotFoundException("ModelingInputSnapshot", snapshot_id)

    bundle_result = await db.execute(
        select(ArtifactBundle).where(ArtifactBundle.bundle_id == snapshot.bundle_id)
    )
    bundle = bundle_result.scalar_one_or_none()

    result = await db.execute(
        select(ConfirmedLogicalTable)
        .where(
            ConfirmedLogicalTable.project_id == project_id,
            ConfirmedLogicalTable.data_source_id == snapshot.datasource_id,
            ConfirmedLogicalTable.status == "confirmed",
        )
        .order_by(ConfirmedLogicalTable.created_at.desc())
    )
    tables = result.scalars().all()
    if bundle is not None:
        tables = [table for table in tables if table.bundle_id == bundle.id]
    if bundle is None and str(snapshot.bundle_id).startswith("synthetic-datasource-"):
        schema_result = await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == snapshot.datasource_id)
            .order_by(TableSchema.table_name.asc())
        )
        schema_rows = list(schema_result.scalars().all())
        items = _build_synthetic_logical_table_rows(project_id, snapshot.datasource_id, schema_rows)
    else:
        items = [
            ConfirmedLogicalTableResponse.model_validate(
                {
                    "id": item.id,
                    "confirmed_table_id": item.confirmed_table_id,
                    "project_id": item.project_id,
                    "datasource_id": item.data_source_id,
                    "name": item.name,
                    "display_name": item.display_name,
                    "source_object_ref": item.source_object_ref or {},
                    "columns": item.columns or [],
                    "primary_key_strategy": item.primary_key_strategy,
                    "primary_key_fields": item.primary_key_fields or [],
                    "surrogate_key_enabled": bool(item.surrogate_key_enabled),
                    "profiling_summary": item.profiling_summary,
                    "semantic_summary": item.semantic_summary,
                    "status": item.status,
                    "confirmed_at": item.confirmed_at,
                }
            ).model_dump()
            for item in tables
        ]

    return BaseResponse.ok(
        message="确认逻辑表列表已查询",
        data={"items": items, "total": len(items)},
    )


@router.get("/{snapshot_id}/semantic-hints")
async def list_semantic_hints(
    snapshot_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出某个快照下的语义提示。"""
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(SemanticHintSet).where(
            SemanticHintSet.snapshot_id == snapshot_id,
            SemanticHintSet.project_id == project_id,
        )
    )
    hints = result.scalars().all()

    items = [
        SemanticHintResponse(
            table_key=item.table_key,
            hint_type=item.hint_type,
            subject_name=item.subject_name,
            payload=item.payload_json or {},
            confidence=item.confidence,
            status=item.status,
        ).model_dump()
        for item in hints
    ]
    return BaseResponse.ok(
        message="语义提示列表已查询",
        data={"items": items, "total": len(items)},
    )
