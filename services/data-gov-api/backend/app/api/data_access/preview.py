"""数据接入 - 数据预览和 Schema 变更路由。"""
from typing import Annotated, Any, Iterable, Mapping, Optional
from datetime import datetime
import json
from decimal import Decimal
from fastapi import APIRouter, Body, Depends, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, func, not_, select

from app.database import get_db
from app.models import CDCEventRecord, DatasourceRow, File, HumanReviewTask, User, DataSource, SchemaChange, SourceDataChangeBatch, SourceDataRevision, TableSchema, OntologyReleaseCandidate
from app.schemas import DataPreviewResponse
from app.schemas_base import BaseResponse, SchemaChangeCreate, SchemaChangeResponse
from app.deps import get_current_user, require_permission
from app.exceptions import AppException, NotFoundException, BadRequestException, ConflictException
from app.services.project_policy_service import get_project_policy, save_project_policy
from services.source_data_reader import SourceDataReader
from services.typed_values import decode_persisted_row
from services.change_execution_service import change_execution_service
from services.source_change_proposal_service import (
    NON_RECLASSIFIABLE_PROPOSAL_STATUSES,
    ProposalStateError,
    SourceChangeProposalService,
    ensure_syncable_schema_change,
)
from services.source_change_policy import resolve_source_change_policy
from services.change_review_context import describe_batch_review, load_change_review_context, structure_review_required
from services.governance_change_set import (
    build_governance_change_set,
    build_incremental_release_scope,
    candidate_source_revision_matches,
)
from services.sync_execution_policy import normalize_sync_execution_policy
from services.data_sync_plugin_client import data_sync_plugin_client
from services.source_data_change_batch_service import (
    BatchApprovalError,
    BatchReleaseGateError,
    approve_data_change_batch,
    batch_is_approved,
    ensure_data_batch_release_eligible,
    normalize_batch_approval_status,
    reject_data_change_batch,
)
from services.source_change_refs import normalize_change_reference
from services.source_change_row_preview import event_preview, preview_columns, snapshot_preview
from services.source_change_impact_service import summarize_data_batch_impact

from .helpers import (
    _build_datasource_sync_readiness_payload,
    _build_schema_change_response,
)
from .helpers import verify_project_access

router = APIRouter()


def _reject_non_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _proposal_conflict(exc: ProposalStateError) -> ConflictException:
    """Preserve a stable conflict code while keeping legacy messages readable."""

    detail = {
        "code": str(getattr(exc, "code", "proposal_state_error") or "proposal_state_error"),
        "message": str(exc),
    }
    details = getattr(exc, "details", None)
    if isinstance(details, dict):
        detail.update(details)
    return ConflictException(detail)


def _source_data_batch_payload(
    batch: SourceDataChangeBatch,
    *,
    detail_ref: str | None = None,
    source_name: str | None = None,
) -> dict:
    """Serialize a data batch without inferring approval from ``status``."""

    approval_status = normalize_batch_approval_status(getattr(batch, "approval_status", None))
    approved_at = getattr(batch, "approved_at", None)
    table_names = _batch_table_names(batch)
    summary = dict(getattr(batch, "summary", None) or {})
    impact_payload = dict(
        getattr(batch, "impact_payload", None)
        or summary
        or {}
    )
    table_row_counts = dict(
        summary.get("table_row_counts")
        or impact_payload.get("table_row_counts")
        or {}
    )
    if not table_row_counts:
        # 2026-10-15 真机（变更待办 → 数据变更批次抽屉）：CDC 批次的 summary 只写了
        # `row_count` 与 `tables`（逐表条目），**没有 `table_row_counts`** ⇒ 「各表变更明细」
        # 永远是空的，用户看到「当前记录里没有各表行数明细」（而概览里明明写着 1 张表 / 204 行）。
        # 这里按逐表条目兜底推导（键名兼容多种写法），使明细区与概览口径一致。
        for item in (summary.get("tables") or []):
            if not isinstance(item, dict):
                continue
            name = str(
                item.get("table_name") or item.get("table") or item.get("name") or ""
            ).strip()
            if not name:
                continue
            count = item.get(
                "row_count",
                item.get("event_count", item.get("change_count", item.get("count"))),
            )
            if count is None:
                # CDC 的真实逐表形状是 {table_name, insert_count, update_count, delete_count}（真机核对），
                # 行数 = 三者之和；不要用"事件数"冒充行数。
                parts = [
                    item.get("insert_count"),
                    item.get("update_count"),
                    item.get("delete_count"),
                ]
                if any(part is not None for part in parts):
                    count = sum(int(part or 0) for part in parts)
            try:
                table_row_counts[name] = int(count or 0)
            except (TypeError, ValueError):
                table_row_counts[name] = 0
    if table_row_counts:
        impact_payload.setdefault("table_row_counts", table_row_counts)
        impact_payload.setdefault("table_rows", [
            {"table_name": str(name or "").strip(), "row_count": int(count or 0)}
            for name, count in table_row_counts.items()
            if str(name or "").strip()
        ])
    return {
        "id": detail_ref or f"batch:{batch.batch_id}",
        "kind": "data_batch",
        "detail_ref": detail_ref or f"data_batch:{batch.batch_id}",
        "project_id": batch.project_id,
        "data_source_id": batch.datasource_id,
        "source_name": source_name,
        "table_name": table_names[0] if len(table_names) == 1 else None,
        "table_names": table_names,
        "change_type": "data_batch",
        "batch_id": batch.batch_id,
        "origin": getattr(batch, "origin", None),
        "data_revision_id": batch.revision_after_id,
        "status": batch.status,
        "approval_status": approval_status,
        "approval_payload": dict(getattr(batch, "approval_payload", None) or {}),
        "approved_by": getattr(batch, "approved_by", None),
        "approved_at": approved_at.isoformat() if hasattr(approved_at, "isoformat") else approved_at,
        "release_batch_id": getattr(batch, "release_batch_id", None),
        "action_state": "review" if approval_status == "pending" else "read_only",
        "impact_status": str(
            (getattr(batch, "impact_payload", None) or {}).get("impact_status")
            or ("pending" if approval_status == "pending" else "approved")
        ),
        "impact_payload": impact_payload,
        "detected_at": batch.created_at.isoformat() if batch.created_at else None,
    }


async def _locked_data_batch(
    db: AsyncSession,
    *,
    project_id: int,
    batch_id: str,
) -> SourceDataChangeBatch | None:
    """Lock a data batch after taking the datasource lifecycle lock.

    Schema scans and CDC persistence use the datasource advisory lock as the
    outer serialization boundary. Approval/release operations must follow the
    same order before taking the batch row lock, otherwise concurrent requests
    can deadlock while updating a source's governance state.
    """

    statement = select(SourceDataChangeBatch).where(
        SourceDataChangeBatch.batch_id == str(batch_id),
        SourceDataChangeBatch.project_id == int(project_id),
    )
    batch = await db.scalar(statement)
    if batch is None:
        return None
    get_bind = getattr(db, "get_bind", None)
    if not callable(get_bind):
        return batch
    bind = get_bind()
    is_postgresql = getattr(getattr(bind, "dialect", None), "name", "") == "postgresql"
    if is_postgresql:
        from services.source_change_lock import acquire_source_change_lock

        await acquire_source_change_lock(db, getattr(batch, "datasource_id", None))
    locked = await db.scalar(statement.with_for_update())
    return locked if locked is not None else batch


def _record_data_batch_approval_audit(
    db: AsyncSession,
    *,
    batch: SourceDataChangeBatch,
    action: str,
    actor_id: int | None,
    old_approval_status: str,
) -> None:
    """Stage a batch approval transition audit row in the current transaction."""

    add = getattr(db, "add", None)
    if not callable(add):
        return
    from app.models import AuditLog

    add(AuditLog(
        user_id=int(actor_id) if actor_id is not None else None,
        action=f"source_change.data_batch.{str(action or '').strip().lower()}",
        module="data_access",
        resource_type="source_data_change_batch",
        resource_id=int(getattr(batch, "id", 0) or 0) or None,
        old_value={
            "batch_id": str(getattr(batch, "batch_id", "") or ""),
            "approval_status": str(old_approval_status or ""),
            "status": str(getattr(batch, "status", "") or ""),
        },
        new_value={
            "batch_id": str(getattr(batch, "batch_id", "") or ""),
            "approval_status": str(getattr(batch, "approval_status", "") or ""),
            "status": str(getattr(batch, "status", "") or ""),
            "action": str(action or "").strip().lower(),
            "actor_id": int(actor_id) if actor_id is not None else None,
        },
    ))


def _text_values(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        return []
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def _batch_table_names(batch: SourceDataChangeBatch) -> list[str]:
    """Return the bounded table scope recorded by a source data batch."""

    summary = getattr(batch, "summary", None)
    summary = summary if isinstance(summary, Mapping) else {}
    names = _text_values(summary.get("table_names"))
    names.extend(_text_values(summary.get("table_name")))
    for table in summary.get("tables") or []:
        if isinstance(table, Mapping):
            names.extend(_text_values(table.get("table_name") or table.get("table")))
        else:
            names.extend(_text_values(table))
    row_counts = summary.get("table_row_counts")
    if isinstance(row_counts, Mapping):
        names.extend(_text_values(row_counts.keys()))
    return list(dict.fromkeys(names))


def _data_change_list_payloads(
    *,
    batches: Iterable[SourceDataChangeBatch],
    events: Iterable[CDCEventRecord] = (),
    datasource_names: Mapping[int, str] | None = None,
    include_event_evidence: bool = False,
) -> list[dict]:
    """Build the workbench union list from governed data batches.

    CDC events remain retained evidence but are intentionally excluded from the
    default workbench list. A caller may request them explicitly for a
    diagnostic/evidence view without changing the approval unit.
    """

    names = {int(key): str(value or "") for key, value in (datasource_names or {}).items()}
    payloads: list[dict] = []
    for batch in batches:
        table_names = _batch_table_names(batch)
        datasource_id = int(getattr(batch, "datasource_id", 0) or 0)
        payloads.append({
            **_source_data_batch_payload(batch),
            "source_name": names.get(datasource_id) or None,
            "table_name": table_names[0] if len(table_names) == 1 else None,
            "table_names": table_names,
            "column_name": None,
            "description": (
                f"数据变更批次 {batch.batch_id} 已提交，"
                f"审批状态：{normalize_batch_approval_status(getattr(batch, 'approval_status', None))}"
            ),
            "risk_level": "low",
            "processed_at": None,
            "created_at": batch.created_at.isoformat() if batch.created_at else None,
        })
    if not include_event_evidence:
        return payloads

    for event in events:
        datasource_id = int(getattr(event, "data_source_id", 0) or 0)
        table_name = str(getattr(event, "table_name", "") or "").strip()
        payloads.append({
            "id": f"event:{event.event_id}",
            "kind": "data_event",
            "detail_ref": f"data_event:{event.event_id}",
            "action_state": "review",
            "project_id": event.project_id,
            "data_source_id": event.data_source_id,
            "source_name": names.get(datasource_id) or None,
            "change_type": f"row_{event.event_type}",
            "table_name": table_name or None,
            "table_names": [table_name] if table_name else [],
            "column_name": None,
            "description": f"数据行 {event.event_type} 事件",
            "risk_level": "low" if event.event_type in {"insert", "update"} else "medium",
            "status": event.processing_status or ("processed" if event.processed else "pending"),
            "event_id": event.event_id,
            "batch_id": event.batch_id,
            "data_revision_id": None,
            "impact_status": "warning",
            "impact_payload": {
                "before": event.before_data or {},
                "after": event.after_data or {},
                "source_position": event.source_position or {},
            },
            "detected_at": event.detected_at.isoformat() if event.detected_at else None,
            "processed_at": event.processed_at.isoformat() if event.processed_at else None,
            "created_at": event.detected_at.isoformat() if event.detected_at else None,
        })
    return payloads


@router.get("/sources/{datasource_id}/data-revisions")
async def list_data_revisions(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出托管数据版本和对应的变更批次。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await db.scalar(select(DataSource).where(DataSource.id == datasource_id, DataSource.project_id == project_id))
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    revisions = list((await db.execute(select(SourceDataRevision).where(
        SourceDataRevision.project_id == project_id,
        SourceDataRevision.datasource_id == datasource_id,
    ).order_by(SourceDataRevision.id.desc()).limit(limit))).scalars().all())
    batches = list((await db.execute(select(SourceDataChangeBatch).where(
        SourceDataChangeBatch.project_id == project_id,
        SourceDataChangeBatch.datasource_id == datasource_id,
    ).order_by(SourceDataChangeBatch.id.desc()).limit(limit))).scalars().all())
    return BaseResponse.ok(data={
        "datasource_id": datasource_id,
        "current_revision_id": datasource.current_data_revision_id,
        "revisions": [{
            "id": item.id,
            "parent_revision_id": item.parent_revision_id,
            "schema_snapshot_id": item.schema_snapshot_id,
            "content_fingerprint": item.content_fingerprint,
            "row_count": item.row_count,
            "origin": item.origin,
            "status": item.status,
            "created_by": item.created_by,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        } for item in revisions],
        "batches": [{
            "id": item.id,
            "batch_id": item.batch_id,
            "revision_before_id": item.revision_before_id,
            "revision_after_id": item.revision_after_id,
            "idempotency_key": item.idempotency_key,
            "origin": item.origin,
            "summary": item.summary or {},
            "status": item.status,
            "release_batch_id": item.release_batch_id,
            "created_by": item.created_by,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        } for item in batches],
    })


@router.get("/sources/{datasource_id}/raw-revisions")
async def list_raw_file_revisions(
    datasource_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出文件源可用于服务端重导入的不可变原始文件版本。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await db.scalar(select(DataSource).where(DataSource.id == datasource_id, DataSource.project_id == project_id))
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    config = dict(datasource.config or {})
    file_id = str(config.get("file_id") or "").strip()
    query = select(File).where(File.project_id == project_id, File.is_active.is_(True))
    if file_id:
        query = query.where(File.file_id == file_id)
    else:
        query = query.where(File.entity_type == "datasource", File.entity_id == str(datasource_id))
    rows = list((await db.execute(query.order_by(File.id.desc()))).scalars().all())
    return BaseResponse.ok(data={
        "datasource_id": datasource_id,
        "items": [{
            "raw_revision_id": int(row.id),
            "file_id": row.file_id,
            "version": int(row.version or 1),
            "file_name": row.file_name,
            "checksum": row.checksum,
            "file_size": row.file_size,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        } for row in rows],
    })


@router.get("/source-change-policy")
async def get_source_change_policy(
    project_id: int = Query(..., gt=0),
    source_id: Optional[int] = Query(None, gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回项目策略与可选数据源覆盖的合并结果及内容版本。"""
    await verify_project_access(project_id, current_user, db)
    project_policy = await get_project_policy(db, project_id)
    datasource = None
    if source_id is not None:
        datasource = await db.scalar(select(DataSource).where(DataSource.id == source_id, DataSource.project_id == project_id))
        if datasource is None:
            raise NotFoundException("DataSource", source_id)
    resolved, revision = resolve_source_change_policy(project_policy, datasource.config if datasource else None)
    project_level, _project_revision = resolve_source_change_policy(project_policy, None)
    return BaseResponse.ok(data={
        "scope": "datasource" if datasource else "project",
        "project_id": int(project_id),
        "datasource_id": int(datasource.id) if datasource else None,
        "policy": resolved,
        "policy_revision": revision,
        "project_policy": project_level,
        "override": dict((datasource.config or {}).get("source_change_policy") or {}) if datasource else {},
        "capability_report": dict((datasource.config or {}).get("cdc_capabilities") or {}) if datasource else {},
    })


@router.put("/source-change-policy")
async def update_source_change_policy(
    project_id: int = Query(..., gt=0),
    source_id: Optional[int] = Query(None, gt=0),
    policy_data: dict = Body(default={}),
    current_user: User = Depends(require_permission("project.settings.edit")),
    db: AsyncSession = Depends(get_db),
):
    """保存项目级策略或单个数据源覆盖，返回新 revision。"""
    await verify_project_access(project_id, current_user, db)
    if source_id is None:
        existing = await get_project_policy(db, project_id)
        normalized = await save_project_policy(db, project_id, {**existing, "sourceChange": policy_data.get("sourceChange", policy_data)})
        resolved, revision = resolve_source_change_policy(normalized, None)
        return BaseResponse.ok(message="项目数据源变更策略已更新", data={"scope": "project", "policy": resolved, "policy_revision": revision})
    datasource = await db.scalar(select(DataSource).where(DataSource.id == source_id, DataSource.project_id == project_id).with_for_update())
    if datasource is None:
        raise NotFoundException("DataSource", source_id)
    expected_revision = str(policy_data.get("expected_revision") or policy_data.get("policy_revision") or "").strip()
    if expected_revision:
        current_policy, current_revision = resolve_source_change_policy(await get_project_policy(db, project_id), datasource.config)
        if expected_revision != current_revision:
            raise ConflictException("数据源变更策略版本已过期，请重新读取后保存")
    config = dict(datasource.config or {})
    config["source_change_policy"] = dict(policy_data.get("sourceChange", policy_data) or {})
    datasource.config = config
    await db.commit()
    project_policy = await get_project_policy(db, project_id)
    resolved, revision = resolve_source_change_policy(project_policy, datasource.config)
    return BaseResponse.ok(message="数据源变更策略覆盖已更新", data={"scope": "datasource", "datasource_id": int(datasource.id), "policy": resolved, "policy_revision": revision, "override": config["source_change_policy"]})


async def _source_change_policy(db: AsyncSession, project_id: int, datasource_id: int | None = None) -> dict:
    project_policy = await get_project_policy(db, project_id)
    datasource_config = None
    if datasource_id:
        datasource = await db.scalar(select(DataSource).where(DataSource.id == int(datasource_id), DataSource.project_id == int(project_id)))
        datasource_config = datasource.config if datasource else None
    resolved, _revision = resolve_source_change_policy(project_policy, datasource_config)
    return resolved


async def _source_change_policy_revision(
    db: AsyncSession,
    project_id: int,
    datasource_id: int | None = None,
) -> str:
    """Resolve the current policy revision for proposal CAS checks."""

    project_policy = await get_project_policy(db, project_id)
    datasource_config = None
    if datasource_id:
        datasource = await db.scalar(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
        datasource_config = datasource.config if datasource else None
    _resolved, revision = resolve_source_change_policy(project_policy, datasource_config)
    return str(revision)


async def _current_scope_revision(db: AsyncSession, project_id: int) -> int | None:
    """Read the existing modeling-scope revision when a caller opts into CAS."""

    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope = await OntologyModelingScopeService(db).resolve_project(int(project_id))
    value = getattr(scope, "revision", None)
    return int(value) if value is not None else None


def _columns_from_schema(schema: TableSchema) -> list:
    columns = []
    for column in schema.columns or []:
        if isinstance(column, dict):
            column_name = column.get("name") or column.get("column_name")
        else:
            column_name = column
        if column_name:
            columns.append(str(column_name))
    return columns


async def _schema_only_preview_fallback(
    db: AsyncSession,
    *,
    datasource_id: int,
    table_name: str,
    table_ref: Optional[str],
    table_ref_was_explicit: bool,
    schema_name: Optional[str],
    limit: int,
    offset: int,
    strategy: Optional[str],
    include_row_metadata: bool = False,
):
    async def lookup_by_table_name():
        statement = select(TableSchema).where(
            TableSchema.data_source_id == datasource_id,
            TableSchema.table_name == table_name,
        )
        if schema_name:
            statement = statement.where(TableSchema.schema_name == schema_name)
        result = await db.execute(statement)
        return result.scalar_one_or_none()

    schema = None
    if table_ref:
        statement = select(TableSchema).where(
            TableSchema.data_source_id == datasource_id,
            TableSchema.table_ref == table_ref,
        )
        result = await db.execute(statement)
        schema = result.scalar_one_or_none()

    if table_ref_was_explicit and not schema:
        raise NotFoundException("TableSchema")

    if not schema:
        schema = await lookup_by_table_name()

    if not schema:
        raise NotFoundException("TableSchema")
    payload = DataPreviewResponse(
        schema_name=schema.schema_name,
        table_name=schema.table_name,
        table_ref=schema.table_ref,
        columns=_columns_from_schema(schema),
        rows=[],
        total_count=0,
        returned_count=0,
        limit=limit,
        offset=offset,
        strategy=strategy,
        sampled=False,
        sampling_meta={},
        row_metadata=[],
        issue_scope="none",
        filtered_count=None,
    ).model_dump(mode='json')
    if not include_row_metadata:
        for key in ("row_metadata", "issue_scope", "filtered_count"):
            payload.pop(key, None)
    return BaseResponse.ok(data=payload)


@router.get("/sources/{datasource_id}/preview")
async def preview_data(
    project_id: int,
    datasource_id: int,
    table_name: str = Query(..., description="表名"),
    table_ref: Optional[str] = Query(None, description="完整表引用，优先于 table_name"),
    schema_name: Optional[str] = Query(None, description="schema 名称，可与 table_name 组合使用"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    strategy: Optional[str] = Query(None, description="采样策略: spread/stratified/reservoir/random/first_n"),
    page_token: Annotated[Optional[str], Query(max_length=16_384, description="API 数据源预览续页凭据")] = None,
    filters: Annotated[Optional[str], Query(max_length=16_384, description="JSON 格式的结构化过滤条件数组")] = None,
    columns: Annotated[Optional[list[str]], Query(description="要返回的列，支持重复传参")] = None,
    order_by: Annotated[Optional[str], Query(max_length=4096, description="JSON 格式的排序条件数组")] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """预览数据（支持高级采样策略）。

    2026-10-14 用户要求：预览**不再返回行级"有问题"判定**（问题筛选与「状态」列已删除）——
    抽取类数据源几乎每行都被判有问题，既没有指导意义又让预览噪音很大。
    行级校验仍服务于文件准入与写入校验，只是不从这里输出。
    """
    await verify_project_access(project_id, current_user, db)

    explicit_table_ref = table_ref if isinstance(table_ref, str) and table_ref else None
    table_ref_was_explicit = explicit_table_ref is not None
    requested_table_ref = explicit_table_ref or (f"{schema_name}.{table_name}" if schema_name else table_name)
    reader_kwargs = {
        "project_id": project_id,
        "datasource_id": datasource_id,
        "table_name": table_name,
        "table_ref": requested_table_ref,
        "schema_name": schema_name,
        "limit": int(limit),
        "offset": int(offset),
        "purpose": "preview",
        "strategy": strategy,
        "preview_actor_id": current_user.id,
    }
    if page_token is not None:
        reader_kwargs["page_token"] = page_token
    if filters is not None:
        try:
            parsed_filters = json.loads(filters, parse_constant=_reject_non_json_constant)
        except ValueError as exc:
            raise BadRequestException("filters 必须是合法的 JSON 数组") from exc
        if not isinstance(parsed_filters, list) or any(not isinstance(item, dict) for item in parsed_filters):
            raise BadRequestException("filters 必须是结构化过滤条件数组")
        from services.source_row_filter import validate_filters

        validate_filters(parsed_filters)
        reader_kwargs["filters"] = parsed_filters
    if columns:
        reader_kwargs["columns"] = columns
    if order_by is not None:
        try:
            ordering = json.loads(order_by, parse_constant=_reject_non_json_constant)
        except ValueError as exc:
            raise BadRequestException("order_by 必须是合法的 JSON 数组") from exc
        if not isinstance(ordering, list) or any(not isinstance(item, dict) for item in ordering):
            raise BadRequestException("order_by 必须是结构化排序条件数组")
        reader_kwargs["order_by"] = ordering
    try:
        read_result = await SourceDataReader(db).read_table_sample(
            **reader_kwargs,
        )
    except AppException:
        raise
    except Exception:
        return await _schema_only_preview_fallback(
            db,
            datasource_id=datasource_id,
            table_name=table_name,
            table_ref=requested_table_ref,
            table_ref_was_explicit=table_ref_was_explicit,
            schema_name=schema_name,
            limit=int(limit),
            offset=int(offset),
            strategy=strategy,
            include_row_metadata=False,
        )
    response_payload = DataPreviewResponse(
        schema_name=read_result.schema_summary.get("schema_name"),
        table_name=read_result.table_name,
        table_ref=read_result.table_ref,
        columns=read_result.columns,
        rows=read_result.rows,
        total_count=read_result.total_count,
        returned_count=read_result.returned_count,
        limit=read_result.limit,
        offset=read_result.offset,
        strategy=read_result.strategy,
        sampled=read_result.sampled,
        sampling_meta=read_result.sampling_meta,
        row_metadata=read_result.row_metadata,
        issue_scope=read_result.issue_scope,
        filtered_count=read_result.filtered_count,
    ).model_dump(mode='python')
    # 预览契约里不再有行级判定字段（2026-10-14 用户要求）：无条件剥掉，
    # 免得调用方（或某个 reader 实现）又把"有问题"带回来。
    for key in ("row_metadata", "issue_scope", "filtered_count"):
        response_payload.pop(key, None)
    if read_result.pagination is not None:
        response_payload["pagination"] = read_result.pagination
    from services.json_values import exact_json_text

    # Pydantic JSON mode turns Decimal into strings; FastAPI's default encoder
    # turns it into float. Keep exact numeric tokens at this API boundary only.
    content = jsonable_encoder(
        BaseResponse.ok(data=response_payload).model_dump(mode="python"),
        custom_encoder={Decimal: lambda value: value},
    )
    return Response(content=exact_json_text(content), media_type="application/json")


@router.post('/sources/{datasource_id}/preview/lookup')
async def preview_key_lookup(
    project_id: int,
    datasource_id: int,
    proposal: dict = Body(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from services.source_key_lookup import lookup_source_keys

    await verify_project_access(project_id, current_user, db)
    allowed = {'table_name', 'table_ref', 'schema_name', 'columns', 'key_lookup'}
    table = proposal.get('table_name')
    columns = proposal.get('columns', [])
    if (set(proposal) - allowed or not isinstance(table, str) or not table.strip()
            or not isinstance(columns, list) or len(columns) > 200
            or any(not isinstance(field, str) or not field.strip() for field in columns)
            or any(proposal.get(key) is not None and not isinstance(proposal[key], str)
                   for key in ('table_ref', 'schema_name'))):
        raise BadRequestException('请提供表名、键字段和值，列选择最多 200 项。')
    reader = SourceDataReader(db)
    datasource = await reader._get_datasource(project_id, datasource_id)
    try:
        result = await lookup_source_keys(
            reader, scope={'project_id': project_id, 'datasource_id': datasource_id,
                           'table_name': table, 'table_ref': proposal.get('table_ref'),
                           'schema_name': proposal.get('schema_name')},
            datasource_type=datasource.type, lookup=proposal.get('key_lookup'),
            columns=columns, actor_id=current_user.id,
        )
    except ValueError as exc:
        raise BadRequestException(str(exc)) from exc
    from services.json_values import exact_json_text

    payload = jsonable_encoder(BaseResponse.ok(data=result).model_dump(mode='python'),
                               custom_encoder={Decimal: lambda value: value})
    return Response(content=exact_json_text(payload), media_type='application/json')


# ============ 文件导入准入确认（2026-10-14 已退役，S6）============
# 行准入不再需要用户确认：合格行照常入库、问题行由平台自动排除并在导入结果里如实报告。
# 原 GET /sources/{id}/file-import-admission、POST .../resolve、GET /file-import-admissions
# 三个端点一并删除；预检事实见数据源 config.file_import_report。
# 若日后要重开人工确认，必须先恢复「准入人工复核任务」整条链路（decisions.md 有作废记录）。


# ============ Schema 变更管理 ============

@router.get("/changes")
async def list_changes(
    project_id: int = Query(..., description="项目ID"),
    status: Optional[str] = Query(None, description="变更状态: pending, processed, ignored"),
    source_id: Optional[int] = Query(None, description="按数据源过滤"),
    include_event_evidence: bool = Query(False, description="返回 CDC 行事件依据；默认只返回数据批次摘要"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取变更列表"""
    await verify_project_access(project_id, current_user, db)

    query = select(SchemaChange).where(SchemaChange.project_id == project_id)
    if status:
        query = query.where(SchemaChange.status == status)
    if source_id is not None:
        query = query.where(SchemaChange.data_source_id == source_id)
    query = query.order_by(SchemaChange.detected_at.desc())

    result = await db.execute(query)
    changes = result.scalars().all()

    payload_changes = [await _build_schema_change_response(db, change) for change in changes]
    if changes:
        # 一次读取本批变更涉及的元数据；同名跨 schema 的表不猜测中文名。
        schemas = (await db.execute(select(TableSchema).where(
            TableSchema.data_source_id.in_({change.data_source_id for change in changes}),
            TableSchema.table_name.in_({change.table_name for change in changes if change.table_name}),
        ))).scalars().all()
        _attach_change_labels(payload_changes, schemas)
    datasource_query = select(DataSource).where(DataSource.project_id == int(project_id))
    if source_id is not None:
        datasource_query = datasource_query.where(DataSource.id == int(source_id))
    datasource_rows = list((await db.execute(datasource_query)).scalars().all())
    datasource_names = {
        int(datasource.id): str(datasource.name or "")
        for datasource in datasource_rows
    }
    batch_query = select(SourceDataChangeBatch).where(
        SourceDataChangeBatch.project_id == int(project_id),
        # 首次导入基线（没有“变更前”修订）不是数据变更：
        # 旧版本代码曾为首批全量导入生成 file_import 批次，这类批次
        # 没有 revision_before，不能在变更中心当作待确认的数据变更展示。
        not_(and_(
            SourceDataChangeBatch.origin == "file_import",
            SourceDataChangeBatch.revision_before_id.is_(None),
        )),
    ).order_by(SourceDataChangeBatch.created_at.desc()).limit(100)
    if source_id is not None:
        batch_query = batch_query.where(SourceDataChangeBatch.datasource_id == int(source_id))
    if status:
        batch_query = batch_query.where(SourceDataChangeBatch.status == str(status))
    batch_rows = list((await db.execute(batch_query)).scalars().all())
    event_rows: list[CDCEventRecord] = []
    if include_event_evidence:
        event_query = select(CDCEventRecord).where(
            CDCEventRecord.project_id == int(project_id),
        ).order_by(CDCEventRecord.detected_at.desc()).limit(100)
        if source_id is not None:
            event_query = event_query.where(CDCEventRecord.data_source_id == int(source_id))
        if status:
            event_query = event_query.where(CDCEventRecord.processing_status == str(status))
        event_rows = list((await db.execute(event_query)).scalars().all())
    payload_changes.extend(_data_change_list_payloads(
        batches=batch_rows,
        events=event_rows,
        datasource_names=datasource_names,
        include_event_evidence=include_event_evidence,
    ))
    if payload_changes:
        context = await load_change_review_context(db, project_id, has_batches=bool(batch_rows))
        sources = {row.id: row for row in datasource_rows}
        batches = {row.batch_id: row for row in batch_rows}
        revision_ids = {row.revision_before_id for row in batch_rows if row.revision_before_id}
        fingerprints = dict((await db.execute(select(SourceDataRevision.id, SourceDataRevision.content_fingerprint).where(
            SourceDataRevision.project_id == project_id, SourceDataRevision.id.in_(revision_ids),
        ))).all()) if context[0] and revision_ids else {}
        for item in payload_changes:
            if item.get('kind') == 'schema_change':
                item['review_required'] = structure_review_required(item, context[0] is not None)
            elif item.get('kind') == 'data_batch':
                batch = batches[item['batch_id']]
                source = sources.get(batch.datasource_id)
                reason, _ = describe_batch_review(batch, getattr(source, 'config', None), context,
                    fingerprint=fingerprints.get(batch.revision_before_id), datasource=source)
                item['review_reason'] = reason
                item['review_required'] = reason in {'manual_incremental', 'manual_file_publish'} and item['approval_status'] == 'pending' and item['status'] == 'committed'
            else:
                item['review_required'] = False
    payload_changes.sort(key=lambda item: str(item.get("detected_at") or item.get("created_at") or ""), reverse=True)
    return BaseResponse.ok(data={"changes": payload_changes})


def _attach_change_labels(changes: list[dict], schemas: list) -> None:
    """只补展示标签，原始表/字段标识继续用于定位、融合和同步。"""
    by_table = {}
    for schema in schemas:
        by_table.setdefault((schema.data_source_id, schema.table_name), []).append(schema)
    for change in changes:
        candidates = by_table.get((change.get("data_source_id"), change.get("table_name")), [])
        if change.get("schema_name"):
            candidates = [row for row in candidates if row.schema_name == change["schema_name"]]
        if len(candidates) != 1:
            continue
        schema = candidates[0]
        change["table_label"] = str(schema.table_comment or schema.table_name)
        column = next((col for col in (schema.columns or []) if isinstance(col, dict)
                       and (col.get("name") or col.get("column_name")) == change.get("column_name")), {})
        change["column_label"] = str(column.get("comment") or change.get("column_name") or "")


@router.get("/changes/{change_id}")
async def get_change(
    project_id: int = Query(..., description="项目ID"),
    change_id: str = "",
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取变更详情"""
    await verify_project_access(project_id, current_user, db)

    reference = str(change_id or "").strip()
    reference_kind, reference_id = normalize_change_reference(reference)
    if reference_kind == "event":
        event_id = reference_id
        event = await db.scalar(select(CDCEventRecord).where(
            CDCEventRecord.event_id == event_id,
            CDCEventRecord.project_id == project_id,
        ))
        if event is None:
            raise NotFoundException("CDCEventRecord", event_id)
        payload = {
            "id": reference,
            "kind": "data_event",
            "detail_ref": f"data_event:{event.event_id}",
            "project_id": event.project_id,
            "data_source_id": event.data_source_id,
            "change_type": f"row_{event.event_type}",
            "table_name": event.table_name,
            "event_id": event.event_id,
            "batch_id": event.batch_id,
            "status": event.processing_status or ("processed" if event.processed else "pending"),
            "impact_status": "warning",
            "before_value": event.before_data or {},
            "after_value": event.after_data or {},
            "impact_payload": {
                "before": event.before_data or {},
                "after": event.after_data or {},
                "source_position": event.source_position or {},
            },
            "detected_at": event.detected_at.isoformat() if event.detected_at else None,
        }
        return BaseResponse.ok(data={"change": payload, "impact": payload["impact_payload"], "decision": {"action": "review", "reason_code": "data_event_review"}})
    if reference_kind == "batch":
        batch_id = reference_id
        batch = await db.scalar(select(SourceDataChangeBatch).where(
            SourceDataChangeBatch.batch_id == batch_id,
            SourceDataChangeBatch.project_id == project_id,
        ))
        if batch is None:
            raise NotFoundException("SourceDataChangeBatch", batch_id)
        datasource = await db.scalar(select(DataSource).where(
            DataSource.id == batch.datasource_id,
            DataSource.project_id == project_id,
        ))
        payload = _source_data_batch_payload(
            batch,
            detail_ref=reference,
            source_name=str(datasource.name or "") if datasource else None,
        )
        reason, targets = await _batch_review(db, project_id, batch, datasource)
        payload.update(review_reason=reason, incremental_available=bool(targets),
                       review_required=reason in {'manual_incremental', 'manual_file_publish'} and payload['approval_status'] == 'pending' and batch.status == 'committed')
        decision_action = {
            "pending": "review" if payload['review_required'] else 'read_only',
            "approved": "approved",
            "rejected": "rejected",
        }.get(payload["approval_status"], "review")
        return BaseResponse.ok(data={"change": payload, "impact": payload["impact_payload"], "decision": {"action": decision_action, "reason_code": "data_batch_review"}})
    try:
        schema_change_id = int(reference_id if reference_kind == "schema_change" else reference)
    except (TypeError, ValueError):
        raise NotFoundException("SchemaChange", reference) from None
    result = await db.execute(
        select(SchemaChange).where(
            SchemaChange.id == schema_change_id,
            SchemaChange.project_id == project_id
        )
    )
    change = result.scalar_one_or_none()
    if not change:
        raise NotFoundException("SchemaChange", schema_change_id)
    return BaseResponse.ok(data=await _build_schema_change_response(db, change))


async def _batch_review(db, project_id, batch, datasource):
    context = await load_change_review_context(db, project_id)
    before = getattr(batch, 'revision_before_id', None)
    fingerprint = await db.scalar(select(SourceDataRevision.content_fingerprint).where(
        SourceDataRevision.project_id == project_id,
        SourceDataRevision.id == before,
    )) if context[0] and before else None
    return describe_batch_review(batch, getattr(datasource, 'config', None), context,
                                 fingerprint=fingerprint, datasource=datasource)


def _require_manual_batch_review(reason):
    if reason not in {'manual_incremental', 'manual_file_publish'}:
        raise ConflictException({"code": reason, "message": "此批次当前无需人工决定增量同步，请刷新变更待办。"})


@router.get("/changes/{change_id}/rows")
async def list_change_rows(
    project_id: int = Query(..., gt=0),
    change_id: str = "",
    table_name: str | None = Query(default=None),
    row_state: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    operation: str | None = None,
):
    """按表分页预览批次。优先读取确有前后值的变更事件。"""
    await verify_project_access(project_id, current_user, db)

    reference = str(change_id or "").strip()
    reference_kind, reference_id = normalize_change_reference(reference)
    if reference_kind != "batch":
        raise BadRequestException("只有数据变更批次支持行级预览")
    batch = await db.scalar(select(SourceDataChangeBatch).where(
        SourceDataChangeBatch.batch_id == reference_id,
        SourceDataChangeBatch.project_id == project_id,
    ))
    if batch is None:
        raise NotFoundException("SourceDataChangeBatch", reference_id)
    revision_id = getattr(batch, "revision_after_id", None)
    summary = dict(getattr(batch, "summary", None) or {})
    table_row_counts = dict(summary.get("table_row_counts") or {})
    if operation not in (None, 'insert', 'update', 'delete', 'write', 'unknown'):
        raise BadRequestException('未知的行变更类型')
    event_filters = [
        CDCEventRecord.project_id == project_id,
        CDCEventRecord.data_source_id == batch.datasource_id,
        CDCEventRecord.batch_id == batch.batch_id,
    ]
    event_tables = (await db.execute(
        select(CDCEventRecord.table_name, func.count()).where(*event_filters)
        .group_by(CDCEventRecord.table_name).order_by(CDCEventRecord.table_name)
    )).all()
    if event_tables:
        if table_name:
            event_filters.append(CDCEventRecord.table_name == table_name)
        if row_state == 'deleted':
            event_filters.append(CDCEventRecord.event_type == 'delete')
        elif row_state == 'active':
            event_filters.append(CDCEventRecord.event_type != 'delete')
        if operation == 'insert':
            event_filters.append(CDCEventRecord.event_type.in_(('insert', 'restore')))
        elif operation in ('update', 'delete'):
            event_filters.append(CDCEventRecord.event_type == operation)
        elif operation == 'unknown':
            event_filters.append(CDCEventRecord.event_type.not_in(('insert', 'restore', 'update', 'delete')))
        elif operation == 'write':
            event_filters.append(CDCEventRecord.id.is_(None))
        total = await db.scalar(select(func.count()).select_from(CDCEventRecord).where(*event_filters))
        events = (await db.execute(select(CDCEventRecord).where(*event_filters)
            .order_by(CDCEventRecord.id).offset((page - 1) * page_size).limit(page_size))).scalars().all()
        items = [{
            'row_key': event.event_id,
            'table_name': event.table_name,
            'row_state': 'deleted' if event.event_type == 'delete' else 'active',
            'row_data': (event.before_data if event.event_type == 'delete' else event.after_data) or {},
            **event_preview(event.event_type, event.before_data, event.after_data),
        } for event in events]
        return BaseResponse.ok(data={
            'items': items, 'columns': preview_columns(items), 'total': total,
            'page': page, 'page_size': page_size,
            'tables': [{'table_name': name, 'row_count': count} for name, count in event_tables],
            'table_row_counts': table_row_counts,
        })
    if not revision_id:
        return BaseResponse.ok(data={
            "items": [],
            "columns": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "tables": [],
            "table_row_counts": table_row_counts,
        })
    base_filters = [DatasourceRow.data_revision_id == revision_id, DatasourceRow.datasource_id == batch.datasource_id]
    table_rows = (
        await db.execute(
            select(DatasourceRow.table_name, func.count())
            .where(*base_filters)
            .group_by(DatasourceRow.table_name)
            .order_by(DatasourceRow.table_name)
        )
    ).all()
    tables = [
        {"table_name": str(name or ""), "row_count": int(count or 0)}
        for name, count in table_rows
        if str(name or "")
    ]
    filters = list(base_filters)
    if table_name:
        filters.append(DatasourceRow.table_name == table_name)
    if row_state:
        filters.append(DatasourceRow.row_state == row_state)
    if operation == 'delete':
        filters.append(DatasourceRow.row_state == 'deleted')
    elif operation in ('write', 'unknown') and operation == ('write' if batch.origin == 'sql_dataset' else 'unknown'):
        filters.append(func.coalesce(DatasourceRow.row_state, 'active') != 'deleted')
    elif operation:
        filters.append(DatasourceRow.id.is_(None))
    total = int(
        (await db.scalar(select(func.count()).select_from(DatasourceRow).where(*filters)))
        or 0
    )
    rows = (
        await db.execute(
            select(DatasourceRow)
            .where(*filters)
            .order_by(DatasourceRow.table_name, DatasourceRow.row_index)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    items = []
    derived_names = {row.table_name for row in rows if (row.table_name or "").startswith("ds_extract_")}
    policies = {}
    if derived_names:
        from services.joint_result_visibility import joint_metadata, review_policy
        schemas = (await db.scalars(select(TableSchema).where(TableSchema.data_source_id == batch.datasource_id,
                                    TableSchema.table_name.in_(derived_names)))).all()
        for schema in schemas:
            if metadata := joint_metadata(schema):
                policies[schema.table_name] = await review_policy(db, project_id, metadata)
    for row in rows:
        data = decode_persisted_row(row.row_data, getattr(row, 'source_row_ref', None))
        if policy := policies.get(row.table_name):
            data = policy.project(data)
        items.append({
            "row_key": row.row_key,
            "row_index": row.row_index,
            "table_name": row.table_name,
            "row_state": row.row_state or "active",
            "row_data": data,
            **snapshot_preview(batch.origin, row.row_state, data),
        })
    columns = preview_columns(items)
    return BaseResponse.ok(data={
        "items": items,
        "columns": columns,
        "total": total,
        "page": page,
        "page_size": page_size,
        "tables": tables,
        "table_row_counts": table_row_counts,
    })


@router.get("/changes/{change_id}/rename-candidates")
async def list_column_rename_candidates(
    change_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List only structurally compatible counterparts for an explicit rename.

    The endpoint does not infer a rename.  It merely narrows the chooser to
    add/remove proposals from the same observed Schema pair; the POST action
    validates the complete snapshots again under a database lock.
    """

    await verify_project_access(project_id, current_user, db)
    change = await db.scalar(select(SchemaChange).where(
        SchemaChange.id == int(change_id),
        SchemaChange.project_id == int(project_id),
    ))
    if change is None:
        raise NotFoundException("SchemaChange", change_id)
    change_type = str(change.change_type or "").lower()
    counterpart_type = {
        "column_added": "column_removed",
        "column_removed": "column_added",
    }.get(change_type)
    if counterpart_type is None:
        raise BadRequestException("只能从新增字段或删除字段提案确认字段重命名")
    candidates = list((await db.execute(
        select(SchemaChange)
        .where(
            SchemaChange.project_id == int(project_id),
            SchemaChange.data_source_id == change.data_source_id,
            SchemaChange.table_name == change.table_name,
            SchemaChange.change_type == counterpart_type,
            SchemaChange.snapshot_before_id == change.snapshot_before_id,
            SchemaChange.snapshot_after_id == change.snapshot_after_id,
            SchemaChange.fingerprint_before == change.fingerprint_before,
            SchemaChange.fingerprint_after == change.fingerprint_after,
            SchemaChange.id != int(change.id),
            SchemaChange.status.in_((
                "detected", "classified", "waiting_approval", "auto_approved",
                "applying", "blocked", "failed",
            )),
        )
        .order_by(SchemaChange.detected_at.desc(), SchemaChange.id.desc())
    )).scalars().all())
    return BaseResponse.ok(data={
        "change_id": int(change.id),
        "counterpart_change_type": counterpart_type,
        "candidates": [await _build_schema_change_response(db, item) for item in candidates],
    })


@router.post("/changes/{change_id}/rename-binding")
async def bind_column_rename(
    change_id: int,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    """Record a user-confirmed column rename without rewriting mappings."""

    await verify_project_access(project_id, current_user, db)
    counterpart_change_id = payload.get("counterpart_change_id")
    try:
        counterpart_change_id = int(counterpart_change_id)
    except (TypeError, ValueError):
        raise BadRequestException("请选择待绑定的新增或删除字段提案") from None
    selected_change = await db.scalar(select(SchemaChange).where(
        SchemaChange.id == int(change_id),
        SchemaChange.project_id == int(project_id),
    ))
    if selected_change is None:
        raise NotFoundException("SchemaChange", change_id)
    try:
        result = await SourceChangeProposalService(db).bind_explicit_column_rename(
            project_id=int(project_id),
            change_id=int(change_id),
            counterpart_change_id=counterpart_change_id,
            actor_id=int(current_user.id),
            confirmation_reason=str(
                payload.get("confirmation_reason") or payload.get("reason") or ""
            ).strip()[:1000],
            policy=await _source_change_policy(
                db,
                int(project_id),
                selected_change.data_source_id,
            ),
        )
    except ProposalStateError as exc:
        raise _proposal_conflict(exc) from exc
    decision = result.get("decision")
    return BaseResponse.ok(
        message="字段重命名绑定已确认，映射规则将保留并等待复核",
        data={
            "change": await _build_schema_change_response(db, result["change"]),
            "impact": result.get("impact") or {},
            "decision": {
                "action": decision.action,
                "reason_code": decision.reason_code,
                "policy_revision": decision.policy_revision,
            } if decision is not None else None,
            "superseded_change_ids": result.get("superseded_change_ids") or [],
            "created": bool(result.get("created")),
        },
    )


@router.post("/changes", status_code=status.HTTP_201_CREATED)
async def create_change(
    project_id: int = Query(..., description="项目ID"),
    change: SchemaChangeCreate = None,
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db)
):
    """创建变更提案"""
    await verify_project_access(project_id, current_user, db)

    db_change = SchemaChange(
        project_id=project_id,
        data_source_id=change.data_source_id,
        source_name=change.source_name,
        change_type=change.change_type,
        table_name=change.table_name,
        column_name=change.column_name,
        description=change.description,
        risk_level=change.risk_level,
        status="detected",
    )
    db.add(db_change)
    await db.commit()
    await db.refresh(db_change)

    return BaseResponse.created(
        message="变更提案创建成功",
        data=await _build_schema_change_response(db, db_change),
    )


@router.post("/changes/{change_id}/impact-preview")
async def preview_change_impact(
    change_id: str,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    reference_kind, reference_id = normalize_change_reference(change_id)
    if reference_kind == "batch":
        batch = await _locked_data_batch(
            db,
            project_id=int(project_id),
            batch_id=reference_id,
        )
        if batch is None:
            raise NotFoundException("SourceDataChangeBatch", reference_id)
        impact = summarize_data_batch_impact(batch.summary or {})
        batch.impact_payload = impact
        await db.commit()
        await db.refresh(batch)
        decision = {"action": "review", "reason_code": "data_batch_review"}
        datasource = await db.scalar(select(DataSource).where(
            DataSource.id == batch.datasource_id,
            DataSource.project_id == int(project_id),
        ))
        return BaseResponse.ok(data={
            "change": _source_data_batch_payload(
                batch,
                detail_ref=f"data_batch:{batch.batch_id}",
                source_name=str(datasource.name or "") if datasource else None,
            ),
            "impact": impact,
            "decision": decision,
        })
    try:
        pending_change = await db.scalar(select(SchemaChange).where(SchemaChange.id == int(reference_id if reference_kind == "schema_change" else change_id), SchemaChange.project_id == int(project_id)))
        if pending_change is None:
            raise ProposalStateError("变更提案不存在")
        status_key = str(getattr(pending_change, "status", "") or "").strip().lower()
        if status_key in NON_RECLASSIFIABLE_PROPOSAL_STATUSES:
            # 终态提案（已应用/已忽略/已替代/已自动确认/应用中）：只读返回已有影响，
            # 不重分类也不改变状态，保证「分析影响」始终有可查看的结果
            return BaseResponse.ok(data={
                "change": await _build_schema_change_response(db, pending_change),
                "impact": dict(getattr(pending_change, "impact_payload", None) or {}),
                "decision": {
                    "action": getattr(pending_change, "policy_decision", None) or "review",
                    "reason_code": "read_only_preview",
                    "policy_revision": getattr(pending_change, "policy_revision", None),
                },
            })
        result = await SourceChangeProposalService(db).preview_impact(
            project_id=project_id,
            change_id=int(reference_id if reference_kind == "schema_change" else change_id),
            policy=await _source_change_policy(db, project_id, pending_change.data_source_id),
        )
    except ProposalStateError as exc:
        raise ConflictException(str(exc)) from exc
    return BaseResponse.ok(data={
        "change": await _build_schema_change_response(db, result["change"]),
        "impact": result["impact"],
        "decision": {
            "action": result["decision"].action,
            "reason_code": result["decision"].reason_code,
            "policy_revision": result["decision"].policy_revision,
        },
    })


@router.post("/changes/{change_id}/approve")
async def approve_change(
    change_id: str,
    project_id: int = Query(..., gt=0),
    expected_snapshot_id: Optional[int] = Query(None, gt=0),
    expected_fingerprint: Optional[str] = Query(None),
    expected_policy_revision: Optional[str] = Query(None),
    expected_scope_revision: Optional[int] = Query(None, ge=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    reference = str(change_id or "").strip()
    if reference.startswith(("batch:", "data_batch:")):
        batch_ref = reference.split(":", 1)[1].strip()
        batch = await _locked_data_batch(
            db,
            project_id=int(project_id),
            batch_id=batch_ref,
        )
        if batch is None:
            raise NotFoundException("SourceDataChangeBatch", batch_ref)
        reason = str(payload.get("confirmation_reason") or payload.get("reason") or "").strip()[:2000]
        old_approval_status = normalize_batch_approval_status(getattr(batch, "approval_status", None))
        datasource = await db.scalar(select(DataSource).where(
            DataSource.id == batch.datasource_id, DataSource.project_id == project_id,
        ))
        review_reason, _ = await _batch_review(db, project_id, batch, datasource)
        if old_approval_status == 'pending':
            _require_manual_batch_review(review_reason)
            if batch.status != 'committed':
                raise ConflictException('此批次尚未准备好供确认。')
        try:
            batch.impact_payload = summarize_data_batch_impact(batch.summary or {})
            approval = approve_data_change_batch(batch, actor_id=current_user.id, reason=reason)
        except BatchApprovalError as exc:
            raise ConflictException({"code": exc.code, "message": str(exc)}) from exc
        _record_data_batch_approval_audit(
            db,
            batch=batch,
            action="approve",
            actor_id=current_user.id,
            old_approval_status=old_approval_status,
        )
        await db.commit()

        # Automatic release is opt-in.  Approval remains durable even when a
        # downstream gate is blocked; the returned block can be replayed via
        # the explicit ``/sync`` action after the user fixes configuration.
        release = None
        project_policy = await get_project_policy(db, project_id)
        sync_policy, _sync_revision = normalize_sync_execution_policy(
            project_policy.get("syncExecution") or project_policy.get("sync_execution") or {}
        )
        if (review_reason != 'manual_file_publish' and sync_policy["enabled"]
                and sync_policy["trigger"] == "on_change_approved"):
            try:
                sync_response = await create_change_sync(
                    change_id=f"data_batch:{batch.batch_id}",
                    project_id=project_id,
                    current_user=current_user,
                    db=db,
                )
                release = {"status": "created", "data": sync_response.data}
            except ConflictException as exc:
                release = {"status": "blocked", "error": exc.detail}
        await db.refresh(batch)
        batch_payload = _source_data_batch_payload(batch, detail_ref=reference, source_name=str(datasource.name or '') if datasource else None)
        review_reason, targets = await _batch_review(db, project_id, batch, datasource)
        batch_payload.update(review_reason=review_reason, incremental_available=bool(targets), review_required=False)
        return BaseResponse.ok(
            message="数据变更批次已批准",
            data={
                "change": batch_payload,
                "approval": approval,
                "release": release,
            },
        )
    pending_change = await db.scalar(
        select(SchemaChange).where(
            SchemaChange.id == int(reference),
            SchemaChange.project_id == project_id,
        )
    )
    if pending_change is None:
        raise NotFoundException("SchemaChange", reference)
    try:
        expected_fingerprint = str(
            payload.get("expected_fingerprint") or expected_fingerprint or ""
        ).strip() or None
        expected_policy_revision = str(
            payload.get("expected_policy_revision")
            or payload.get("policy_revision")
            or expected_policy_revision
            or ""
        ).strip() or None
        raw_scope_revision = payload.get("expected_scope_revision", expected_scope_revision)
        expected_scope_revision = (
            int(raw_scope_revision) if raw_scope_revision not in (None, "") else None
        )
        current_policy_revision = (
            await _source_change_policy_revision(
                db,
                project_id,
                pending_change.data_source_id,
            )
            if expected_policy_revision
            else None
        )
        current_scope_revision = (
            await _current_scope_revision(db, project_id)
            if expected_scope_revision is not None
            else None
        )
        change = await SourceChangeProposalService(db).approve(
            project_id=project_id,
            change_id=int(reference),
            actor_id=current_user.id,
            expected_snapshot_id=expected_snapshot_id,
            expected_fingerprint=expected_fingerprint,
            expected_policy_revision=expected_policy_revision,
            current_policy_revision=current_policy_revision,
            expected_scope_revision=expected_scope_revision,
            current_scope_revision=current_scope_revision,
        )
        if payload:
            change.approval_payload = {
                **dict(change.approval_payload or {}),
                "confirmation_reason": str(payload.get("confirmation_reason") or payload.get("reason") or "").strip()[:1000],
            }
            await db.commit()
    except ProposalStateError as exc:
        raise _proposal_conflict(exc) from exc
    return BaseResponse.ok(message="变更提案已确认", data=await _build_schema_change_response(db, change))


@router.post("/changes/{change_id}/apply")
async def apply_change(
    change_id: int,
    project_id: int = Query(..., gt=0),
    expected_snapshot_id: Optional[int] = Query(None, gt=0),
    expected_fingerprint: Optional[str] = Query(None),
    expected_policy_revision: Optional[str] = Query(None),
    expected_scope_revision: Optional[int] = Query(None, ge=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    pending_change = await db.scalar(
        select(SchemaChange).where(
            SchemaChange.id == int(change_id),
            SchemaChange.project_id == project_id,
        )
    )
    if pending_change is None:
        raise NotFoundException("SchemaChange", change_id)
    expected_fingerprint = str(
        payload.get("expected_fingerprint") or expected_fingerprint or ""
    ).strip() or None
    expected_policy_revision = str(
        payload.get("expected_policy_revision")
        or payload.get("policy_revision")
        or expected_policy_revision
        or ""
    ).strip() or None
    raw_scope_revision = payload.get("expected_scope_revision", expected_scope_revision)
    expected_scope_revision = (
        int(raw_scope_revision) if raw_scope_revision not in (None, "") else None
    )
    current_policy_revision = (
        await _source_change_policy_revision(
            db,
            project_id,
            pending_change.data_source_id,
        )
        if expected_policy_revision
        else None
    )
    current_scope_revision = (
        await _current_scope_revision(db, project_id)
        if expected_scope_revision is not None
        else None
    )
    try:
        change = await SourceChangeProposalService(db).apply(
            project_id=project_id,
            change_id=change_id,
            actor_id=current_user.id,
            expected_snapshot_id=expected_snapshot_id,
            expected_fingerprint=expected_fingerprint,
            expected_policy_revision=expected_policy_revision,
            current_policy_revision=current_policy_revision,
            expected_scope_revision=expected_scope_revision,
            current_scope_revision=current_scope_revision,
        )
    except ProposalStateError as exc:
        raise _proposal_conflict(exc) from exc
    release = None
    project_policy = await get_project_policy(db, project_id)
    sync_policy, _sync_revision = normalize_sync_execution_policy(
        project_policy.get("syncExecution") or project_policy.get("sync_execution") or {}
    )
    if sync_policy["enabled"] and sync_policy["trigger"] == "on_change_approved":
        try:
            sync_response = await _create_change_sync(
                change_id=f"schema_change:{change.id}",
                project_id=project_id,
                current_user=current_user,
                db=db,
                run_now=False,
            )
            release = {"status": "created", "data": sync_response.data}
        except ConflictException as exc:
            # Applying the accepted source fact is durable even when a later
            # target/version gate needs manual remediation.  The explicit
            # sync action remains replayable from the change detail.
            release = {"status": "blocked", "error": exc.detail}
    await db.refresh(change)
    return BaseResponse.ok(
        message="变更提案已应用，等待相关映射和发布重新校验",
        data={"change": await _build_schema_change_response(db, change), "release": release},
    )


async def _create_change_sync(
    change_id: str,
    project_id: int,
    current_user: User | None,
    db: AsyncSession,
    *,
    run_now: bool = False,
):
    """Create/run a version-bound incremental release for an approved change."""
    if current_user is not None:
        await verify_project_access(project_id, current_user, db)
    reference = str(change_id or "").strip()
    schema_change = None
    data_batch = None
    if reference.startswith("schema_change:"):
        reference_id = reference.removeprefix("schema_change:")
        try:
            parsed_id = int(reference_id)
        except (TypeError, ValueError):
            raise NotFoundException("SchemaChange", reference) from None
        schema_change = await db.scalar(select(SchemaChange).where(SchemaChange.id == parsed_id, SchemaChange.project_id == project_id))
    elif reference.isdigit():
        schema_change = await db.scalar(select(SchemaChange).where(SchemaChange.id == int(reference), SchemaChange.project_id == project_id))
    elif reference.startswith(("data_batch:", "batch:")):
        batch_ref = reference.split(":", 1)[1]
        data_batch = await _locked_data_batch(
            db,
            project_id=int(project_id),
            batch_id=batch_ref,
        )
    if schema_change is None and data_batch is None:
        raise NotFoundException("GovernanceChangeSet", reference)
    if schema_change is not None:
        try:
            ensure_syncable_schema_change(schema_change.status)
        except ProposalStateError as exc:
            raise ConflictException(str(exc)) from exc
    datasource_id = int(schema_change.data_source_id if schema_change is not None else data_batch.datasource_id)
    datasource = await db.scalar(select(DataSource).where(DataSource.id == datasource_id, DataSource.project_id == project_id))
    if datasource is None:
        raise NotFoundException("DataSource", datasource_id)
    project_policy = await get_project_policy(db, project_id)
    sync_policy, sync_revision = normalize_sync_execution_policy(project_policy.get("syncExecution") or project_policy.get("sync_execution") or {})
    if not sync_policy["enabled"]:
        raise ConflictException({"code": "sync_execution_disabled", "message": "当前项目未启用变更后的下游增量同步策略", "policy_revision": sync_revision})
    candidate = await db.scalar(select(OntologyReleaseCandidate).where(
        OntologyReleaseCandidate.project_id == project_id,
        OntologyReleaseCandidate.status == "published",
    ).order_by(OntologyReleaseCandidate.created_at.desc(), OntologyReleaseCandidate.id.desc()))
    if sync_policy.get("require_release_validation", True) and candidate is not None:
        quality_status = str(candidate.release_quality_status or "blocked").strip().lower()
        validation_status = str(candidate.validation_status or "unknown").strip().lower()
        if quality_status not in {"passed", "released_with_waiver"} or validation_status not in {"completed", "passed"}:
            raise ConflictException({
                "code": "release_validation_required",
                "message": "已发布本体版本尚未通过当前发布质量/验证门禁，不能生成增量同步批次",
                "release_candidate_id": int(candidate.id),
                "release_quality_status": quality_status,
                "validation_status": validation_status,
            })
    if candidate is not None:
        candidate_refs = list(getattr(candidate, "source_schema_refs", None) or [])
        if schema_change is not None:
            # DDL 结构变更（table_added/column_added/table_removed 等）没有数据行版本，
            # 其结构变更由「发布候选 + 全量同步」覆盖（新增表的数据也由全量同步写入）。
            # data-sync-service 的增量 pipeline 只处理 DML 数据行变更（要求 data_revision_id），
            # 不能用于 DDL 变更，否则会反复失败并占住待同步队列。这里统一标记为结构已同步。
            schema_change.impact_payload = {
                **dict(schema_change.impact_payload or {}),
                "release_batch_id": "structure_synced",
                "structure_synced_at": datetime.utcnow().isoformat(),
                "structure_synced_by_candidate": int(candidate.id),
            }
            await db.commit()
            return BaseResponse.accepted(
                message="结构变更已随已发布版本覆盖，无需生成增量数据同步批次",
                data={
                    "change_set": {
                        "change_refs": [reference],
                        "structure_synced": True,
                    },
                    "release_batch": {"id": "structure_synced"},
                    "policy_revision": sync_revision,
                },
            )
        elif data_batch is not None:
            # 数据变更批次的门禁应匹配「变更前基线」（revision_before），而不是
            # 变更后版本：候选绑定的是发布时的数据快照版本，它作为增量同步的基线；
            # 变更从 before→after 只影响行，本体/映射结构未变，候选快照 == before 时
            # 就足以覆盖该批次（增量读取 revision_after 的变更行）。只有候选绑定
            # 版本 < before 才代表候选落后于该变更。首次导入基线批次（before 为空）
            # 不是增量变更，回退用 after 精确匹配。
            match_revision_id = (
                data_batch.revision_before_id
                if data_batch.revision_before_id is not None
                else data_batch.revision_after_id
            )
            source_revision = await db.scalar(select(SourceDataRevision).where(
                SourceDataRevision.id == match_revision_id,
            )) if match_revision_id is not None else None
            if not candidate_source_revision_matches(
                candidate_refs,
                datasource_id=datasource_id,
                data_revision_id=match_revision_id,
                data_fingerprint=getattr(source_revision, "content_fingerprint", None),
            ):
                raise ConflictException({
                    "code": "source_data_revision_mismatch",
                    "message": "已发布本体版本未绑定本次数据变更对应的来源 Data Revision",
                    "release_candidate_id": int(candidate.id),
                    "data_revision_id": match_revision_id,
                })
    if data_batch is not None:
        try:
            ensure_data_batch_release_eligible(
                data_batch,
                sync_enabled=sync_policy["enabled"],
                published_candidate_id=candidate.id if candidate is not None else None,
            )
        except BatchReleaseGateError as exc:
            raise ConflictException({"code": exc.code, "message": str(exc)}) from exc
    elif candidate is None:
        raise ConflictException({
            "code": "published_release_candidate_required",
            "message": "缺少已发布的本体发布候选版本，无法创建增量同步批次",
        })
    change_refs = [reference]
    source_schema_snapshot_id = getattr(schema_change, "snapshot_after_id", None) if schema_change is not None else None
    source_schema_fingerprint = getattr(schema_change, "fingerprint_after", None) if schema_change is not None else None
    source_data_revision_id = getattr(data_batch, "revision_after_id", None) if data_batch is not None else None
    source_data_fingerprint = None
    if source_data_revision_id is not None:
        source_revision = await db.scalar(select(SourceDataRevision).where(SourceDataRevision.id == int(source_data_revision_id)))
        source_data_fingerprint = getattr(source_revision, "content_fingerprint", None) if source_revision is not None else None
    if schema_change is not None:
        source_tables = [str(schema_change.table_name or "").strip()] if schema_change.table_name else []
    else:
        summary = dict(data_batch.summary or {}) if data_batch is not None else {}
        source_tables = [
            str(item.get("table_name") or "").strip()
            for item in (summary.get("tables") or [])
            if isinstance(item, dict) and str(item.get("table_name") or "").strip()
        ]
        if not source_tables:
            table_counts = summary.get("table_row_counts")
            if isinstance(table_counts, dict):
                source_tables = [
                    str(name).strip()
                    for name in table_counts
                    if str(name).strip()
                ]
    change_set = build_governance_change_set(
        project_id=project_id,
        datasource_id=datasource_id,
        change_refs=change_refs,
        source_schema_snapshot_id=source_schema_snapshot_id,
        source_schema_fingerprint=source_schema_fingerprint,
        source_data_revision_id=source_data_revision_id,
        source_data_fingerprint=source_data_fingerprint,
        ontology_id=candidate.ontology_id if candidate is not None else None,
        ontology_version=candidate.version if candidate is not None else None,
        semantic_revision_id=candidate.semantic_revision_id if candidate is not None else None,
        mapping_version=str(candidate.mapping_bundle_id) if candidate is not None else None,
        mapping_bundle_id=candidate.mapping_bundle_id if candidate is not None else None,
        release_candidate_id=candidate.id if candidate is not None else None,
        release_candidate_status=candidate.status if candidate is not None else None,
        release_quality_status=candidate.release_quality_status if candidate is not None else None,
        source_policy_revision=resolve_source_change_policy(project_policy, datasource.config or {})[1],
        sync_policy_revision=sync_revision,
        target_keys=sync_policy.get("target_keys") or [],
        source_tables=source_tables,
    )
    release_scope = build_incremental_release_scope(change_set)
    release_scope["scope_config"]["release_candidate_id"] = candidate.id if candidate is not None else None
    if data_batch is not None:
        # Keep both the stable public batch key and the database identity in
        # the immutable scope so data-sync can acknowledge either reference.
        release_scope["scope_config"].update(
            {
                "source_data_batch_id": str(data_batch.batch_id),
                "source_change_batch_id": int(data_batch.id),
                "change_review_source": {
                    "datasource_id": int(data_batch.datasource_id),
                    "before": data_batch.revision_before_id,
                    "after": data_batch.revision_after_id,
                },
            }
        )
    if data_batch is not None and data_batch.release_batch_id is not None:
        # The source batch idempotency key is the durable dedupe boundary.  A
        # retried request returns the already-created release id and never
        # submits a second release to the target service.
        await db.commit()
        return BaseResponse.accepted(
            message="已存在该数据变更批次的增量同步批次",
            data={
                "change_set": change_set,
                "release_batch": {"id": int(data_batch.release_batch_id)},
                "policy_revision": sync_revision,
                "replayed": True,
            },
        )
    # 待办基准只用于展示和人工审批。派发按项目策略选择目标，由同步服务校验实际执行条件。
    targets = await data_sync_plugin_client.list_targets(project_id=project_id)
    target_rows = targets.get("items") or []
    target_keys = set(sync_policy.get("target_keys") or [])
    selected = [row for row in target_rows if not target_keys or str(row.get("target_key") or row.get("id")) in target_keys]
    target_ids = [int(row["id"]) for row in selected if row.get("id") is not None]
    if not target_ids:
        raise ConflictException("同步策略没有可用的目标系统")
    if data_batch is not None:
        summary = dict(data_batch.summary or {})
        delete_count = int(summary.get("delete") or summary.get("row_delete") or 0)
        if delete_count:
            target_capability_rows = [dict(row.get("capabilities") or {}) for row in selected]
            delete_ready = all(
                bool(capabilities.get("delete") or capabilities.get("tombstone"))
                for capabilities in target_capability_rows
            )
            if not delete_ready:
                raise ConflictException({
                    "code": "delete_execution_not_certified",
                    "message": "本次数据批次包含删除行，但所选目标未认证 delete/tombstone 执行能力",
                    "delete_count": delete_count,
                    "target_ids": target_ids,
                })
    payload = {
        "name": f"变更同步 {change_set['change_set_id']}",
        "source_type": "data_sync",
        "scope_type": release_scope["scope_type"],
        "scope_config": {
            **release_scope["scope_config"],
            "sync_execution_policy": sync_policy,
            # 同步任务页要能区分「变更后自动同步 / 定时变更 / 手动立即执行」；
            # 不能只靠 batch name 猜。
            "trigger_type": {
                "scheduled": "auto_scheduled",
                "on_change_approved": "auto_change",
                "on_ontology_change": "auto_ontology",
            }.get(str(sync_policy.get("trigger") or "").strip(), "manual_change"),
        },
        "target_ids": target_ids,
    }
    try:
        created = await data_sync_plugin_client.create_release_batch(project_id=project_id, payload=payload)
    except ValueError as exc:
        raise ConflictException({
            "code": "target_sync_policy_blocked",
            "message": "目标系统的同步策略或能力阻断了本次增量同步",
            "detail": str(exc),
        }) from exc
    if data_batch is not None:
        data_batch.release_batch_id = int(created["id"])
        data_batch.status = "release_running" if (sync_policy["trigger"] == "on_change_approved" or run_now) else "release_queued"
        data_batch.impact_payload = {
            **dict(data_batch.impact_payload or {}),
            "change_set": change_set,
            "release_batch_id": int(created["id"]),
        }
    if schema_change is not None:
        schema_change.impact_payload = {**dict(schema_change.impact_payload or {}), "change_set": change_set, "release_batch_id": int(created["id"])}
    await db.commit()
    if sync_policy["trigger"] == "on_change_approved" or run_now:
        # Commit the immutable source-batch binding before enqueueing the
        # worker. Otherwise a fast data-sync worker can acknowledge a release
        # while this transaction still has a null binding and a later commit
        # can overwrite the terminal acknowledgement.
        created = await data_sync_plugin_client.run_release_batch(project_id=project_id, batch_id=int(created["id"]))
    return BaseResponse.accepted(message="已创建版本绑定的增量同步批次", data={"change_set": change_set, "release_batch": created, "policy_revision": sync_revision})


@router.post("/changes/{change_id}/sync")
async def create_change_sync(
    change_id: str,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    return await _create_change_sync(
        change_id=change_id,
        project_id=project_id,
        current_user=current_user,
        db=db,
        run_now=False,
    )


@router.post("/changes/{change_id}/reject")
async def reject_change(
    change_id: str,
    project_id: int = Query(..., gt=0),
    payload: dict = Body(default={}),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    reference = str(change_id or "").strip()
    if reference.startswith(("batch:", "data_batch:")):
        batch_ref = reference.split(":", 1)[1].strip()
        batch = await _locked_data_batch(
            db,
            project_id=int(project_id),
            batch_id=batch_ref,
        )
        if batch is None:
            raise NotFoundException("SourceDataChangeBatch", batch_ref)
        reason = str(payload.get("reason") or payload.get("confirmation_reason") or "").strip()[:2000]
        old_approval_status = normalize_batch_approval_status(getattr(batch, "approval_status", None))
        if old_approval_status == 'pending':
            source = await db.scalar(select(DataSource).where(
                DataSource.id == batch.datasource_id, DataSource.project_id == project_id,
            ))
            review_reason, _ = await _batch_review(db, project_id, batch, source)
            _require_manual_batch_review(review_reason)
            if batch.status != 'committed':
                raise ConflictException('此批次尚未准备好供确认。')
        try:
            result = reject_data_change_batch(batch, actor_id=current_user.id, reason=reason)
        except BatchApprovalError as exc:
            raise ConflictException({"code": exc.code, "message": str(exc)}) from exc
        _record_data_batch_approval_audit(
            db,
            batch=batch,
            action="reject",
            actor_id=current_user.id,
            old_approval_status=old_approval_status,
        )
        await db.commit()
        datasource = await db.scalar(select(DataSource).where(
            DataSource.id == batch.datasource_id,
            DataSource.project_id == project_id,
        ))
        return BaseResponse.ok(
            message="数据变更批次已拒绝",
            data={
                "change": _source_data_batch_payload(
                    batch,
                    detail_ref=reference,
                    source_name=str(datasource.name or "") if datasource else None,
                ),
                "approval": result,
            },
        )
    try:
        change = await SourceChangeProposalService(db).reject(
            project_id=project_id,
            change_id=int(reference),
            actor_id=current_user.id,
            reason=str(payload.get("reason") or payload.get("confirmation_reason") or ""),
        )
    except ProposalStateError as exc:
        if str(exc) == "变更提案不存在":
            raise NotFoundException("SchemaChange", change_id) from exc
        raise _proposal_conflict(exc) from exc
    return BaseResponse.ok(message="变更提案已拒绝", data=await _build_schema_change_response(db, change))


@router.post("/changes/{change_id}/recheck")
async def recheck_change(
    change_id: int,
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    try:
        pending_change = await db.scalar(select(SchemaChange).where(SchemaChange.id == int(change_id), SchemaChange.project_id == int(project_id)))
        if pending_change is None:
            raise ProposalStateError("变更提案不存在")
        result = await SourceChangeProposalService(db).preview_impact(
            project_id=project_id,
            change_id=change_id,
            policy=await _source_change_policy(db, project_id, pending_change.data_source_id),
        )
    except ProposalStateError as exc:
        raise ConflictException(str(exc)) from exc
    return BaseResponse.ok(message="变更提案已重新分析", data={
        "change": await _build_schema_change_response(db, result["change"]),
        "impact": result["impact"],
        "decision": {
            "action": result["decision"].action,
            "reason_code": result["decision"].reason_code,
            "policy_revision": result["decision"].policy_revision,
        },
    })


async def _build_datasource_summary(db: AsyncSession, project_id: int, change) -> Optional[dict]:
    """构建变更关联的数据源摘要信息。"""
    if not change.data_source_id:
        return None
    datasource_result = await db.execute(
        select(DataSource).where(
            DataSource.id == change.data_source_id,
            DataSource.project_id == project_id,
        )
    )
    datasource = datasource_result.scalar_one_or_none()
    if not datasource:
        return None
    readiness = await _build_datasource_sync_readiness_payload(
        db,
        project_id=project_id,
        datasource=datasource,
    )
    return {
        "id": datasource.id,
        "name": datasource.name,
        "pending_changes": readiness["pending_schema_change_count"],
        "sync_readiness": readiness,
    }


@router.post("/changes/{change_id}/handle")
async def handle_change(
    project_id: int = Query(..., description="项目ID"),
    change_id: int = 0,
    action: str = Query(..., description="操作: approve, reject, ignore, reopen, sync"),
    current_user: User = Depends(require_permission("datasource.manage")),
    db: AsyncSession = Depends(get_db)
):
    """处理变更"""
    await verify_project_access(project_id, current_user, db)

    result = await db.execute(
        select(SchemaChange).where(
            SchemaChange.id == change_id,
            SchemaChange.project_id == project_id
        )
    )
    change = result.scalar_one_or_none()
    if not change:
        raise NotFoundException("SchemaChange", change_id)

    if action == "approve":
        try:
            change = await SourceChangeProposalService(db).approve(
                project_id=project_id,
                change_id=change_id,
                actor_id=current_user.id,
                current_policy_revision=await _source_change_policy_revision(
                    db, project_id, change.data_source_id
                ),
            )
        except ProposalStateError as exc:
            raise ConflictException(str(exc)) from exc
    elif action == "reject":
        try:
            change = await SourceChangeProposalService(db).reject(
                project_id=project_id,
                change_id=change_id,
                actor_id=current_user.id,
                reason="用户拒绝：提案不真实或无需处理",
            )
        except ProposalStateError as exc:
            raise ConflictException(str(exc)) from exc
    elif action == "ignore":
        try:
            change = await SourceChangeProposalService(db).ignore(
                project_id=project_id,
                change_id=change_id,
                actor_id=current_user.id,
                reason="用户确认忽略：变更真实但确认不参与后续治理",
            )
        except ProposalStateError as exc:
            raise ConflictException(str(exc)) from exc
    elif action == "reopen":
        try:
            change = await SourceChangeProposalService(db).reopen(
                project_id=project_id,
                change_id=change_id,
                actor_id=current_user.id,
                reason="用户重新打开变更，回到待处理队列",
            )
        except ProposalStateError as exc:
            raise ConflictException(str(exc)) from exc
    elif action == "sync":
        try:
            if change.status == "classified":
                change = await SourceChangeProposalService(db).approve(
                    project_id=project_id,
                    change_id=change_id,
                    actor_id=current_user.id,
                    current_policy_revision=await _source_change_policy_revision(
                        db, project_id, change.data_source_id
                    ),
                )
            change = await SourceChangeProposalService(db).apply(
                project_id=project_id,
                change_id=change_id,
                actor_id=current_user.id,
                current_policy_revision=await _source_change_policy_revision(
                    db, project_id, change.data_source_id
                ),
            )
        except ProposalStateError as exc:
            raise ConflictException(str(exc)) from exc
    else:
        raise BadRequestException("不支持的变更处理动作")

    return BaseResponse.ok(
        message="变更处理成功",
        data={
            "change": await _build_schema_change_response(db, change),
            "datasource": await _build_datasource_summary(db, project_id, change),
        },
    )


# ============ 源数据分析 ============

from pydantic import BaseModel as PydanticBaseModel
from typing import Optional, Dict, Any


class SourceAnalysisRequest(PydanticBaseModel):
    """源数据分析请求"""
    include_semantics: bool = True
    sample_rows: int = 100
    override_diagnosis: Optional[Dict[str, Any]] = None
