"""Resource binding and scheduled API source policy endpoints."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, PositiveInt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, NotFoundException
from app.models import AuditLog, OntologyReleaseCandidate, User
from app.models.api_source_sync import (
    ApiSourceCheckpoint,
    ApiSourceResourceBinding,
    ApiSourceSyncDispatch,
    ApiSourceSyncPolicy,
)
from app.schemas_base import BaseResponse
from services.api_source_control_service import ApiSourceControlService
from services.api_source_sync_service import (
    CheckpointVersionConflict,
    bind_dispatch_plan_checksum,
    checkpoint_commit_is_idempotent,
    SourceCheckpointState,
    select_dispatch_candidate_cursor,
)
from app.config import settings

from .helpers import verify_project_access


router = APIRouter(prefix="/api-sources")
internal_router = APIRouter(prefix="/internal/api-sources")


async def _settle_terminal_dispatches(
    db: AsyncSession,
    *,
    project_id: int,
    dispatches: list[ApiSourceSyncDispatch],
) -> None:
    """把已终态发布批次对应的遗留派发状态收口。

    调度 worker 可能在后端重启/批次失败后没来得及回写 dispatch，策略删除入口
    不能只凭 ``status=running`` 就永久阻断。这里回读批次终态；只有确认批次已
    completed/failed/cancelled 才释放活动态，读不到批次仍按活动同步保守处理。
    """
    from services.data_sync_plugin_client import data_sync_plugin_client

    changed = False
    current = datetime.now(UTC).replace(tzinfo=None)
    for dispatch in dispatches:
        if str(dispatch.status or "").lower() not in {"pending", "queued", "running"}:
            continue
        if dispatch.release_batch_id is None:
            # 派发在创建批次前就失败时不会有 release_batch_id；错误信息与租约
            # 都表明本轮已经结束，应同样收口，否则策略会被永久视为“同步中”。
            lease_until = dispatch.lease_until
            if dispatch.error_message and (lease_until is None or lease_until <= current):
                dispatch.status = "failed"
                dispatch.lease_until = None
                changed = True
            continue
        try:
            batch = await data_sync_plugin_client.get_release_batch(
                project_id=int(project_id),
                batch_id=int(dispatch.release_batch_id),
            )
        except Exception:
            continue
        batch_status = str((batch or {}).get("status") or "").strip().lower()
        if batch_status not in {"completed", "failed", "cancelled"}:
            continue
        dispatch.status = batch_status
        dispatch.lease_until = None
        if batch_status != "completed":
            dispatch.error_message = str(
                (batch or {}).get("error_message") or f"release batch {dispatch.release_batch_id} {batch_status}"
            )[:2000]
        changed = True
    if changed:
        await db.flush()


class ResourceBindingCreate(BaseModel):
    project_id: int
    datasource_id: int
    remote_resource_id: str = Field(min_length=1)
    resource_name: str | None = None


class ResourceBindingCapabilityCertification(BaseModel):
    project_id: int


class SyncPolicyCreate(BaseModel):
    project_id: int
    resource_binding_id: int | None = None
    resource_binding_ids: list[int] = Field(default_factory=list)
    name: str = Field(min_length=1, max_length=200)
    cron_expression: str = "0 * * * *"
    timezone: str = "Asia/Shanghai"
    target_ids: list[PositiveInt] = Field(min_length=1)
    namespace_id: int | None = None
    mapping_release_candidate_id: int | None = None
    enabled: bool = False
    full_mirror: bool = False


class SyncPolicyUpdate(BaseModel):
    project_id: int
    resource_binding_id: int | None = None
    resource_binding_ids: list[int] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    cron_expression: str | None = None
    timezone: str | None = None
    target_ids: list[PositiveInt] | None = Field(default=None, min_length=1)
    namespace_id: int | None = None
    mapping_release_candidate_id: int | None = None
    enabled: bool | None = None
    full_mirror: bool | None = None


class DispatchReleaseRecoveryRequest(BaseModel):
    project_id: int
    release_candidate_id: PositiveInt


class CheckpointCommitRequest(BaseModel):
    project_id: int
    release_batch_id: int
    dispatch_key: str = Field(min_length=1)
    policy_id: int
    resource_binding_id: int
    checkpoint_version: int = Field(ge=0)
    plan_checksum: str = Field(min_length=64, max_length=64)
    source_checkpoints: list[dict] = Field(default_factory=list)


def _validate_checkpoint_dispatch_contract(
    *,
    payload: CheckpointCommitRequest,
    dispatch: ApiSourceSyncDispatch,
    policy: ApiSourceSyncPolicy,
) -> None:
    release_payload = dispatch.release_payload if isinstance(dispatch.release_payload, dict) else {}
    scope = (
        release_payload.get("scope_config")
        if isinstance(release_payload.get("scope_config"), dict)
        else {}
    )
    sync = scope.get("api_source_sync") if isinstance(scope.get("api_source_sync"), dict) else {}
    expected_dispatch_key = str(scope.get("api_source_dispatch_key") or "").strip()
    expected_version = int((dispatch.window or {}).get("checkpoint_version") or 0)
    expected_bindings = {
        int(value)
        for value in (
            (dispatch.window or {}).get("resource_binding_ids")
            or [(dispatch.window or {}).get("resource_binding_id")]
        )
        if value is not None
    }
    policy_binding_ids = {
        int(value)
        for value in (policy.resource_binding_ids or [policy.resource_binding_id])
        if value is not None
    }
    sync_binding_ids = {
        int(value)
        for value in (
            sync.get("resource_binding_ids")
            or [sync.get("resource_binding_id")]
        )
        if value is not None
    }
    try:
        bind_dispatch_plan_checksum(
            release_payload,
            supplied_checksum=payload.plan_checksum,
            allow_initial_bind=False,
        )
        checksum_matches = True
    except CheckpointVersionConflict:
        checksum_matches = False
    checks = {
        "plan checksum": checksum_matches,
        "dispatch key": expected_dispatch_key and expected_dispatch_key == payload.dispatch_key,
        "policy": int(policy.id) == int(payload.policy_id) == int(sync.get("policy_id") or 0),
        "resource binding": (
            int(payload.resource_binding_id) in policy_binding_ids
            and int(payload.resource_binding_id) in sync_binding_ids
            and int(payload.resource_binding_id) in expected_bindings
        ),
        "checkpoint version": (
            int(payload.checkpoint_version)
            == int(sync.get("checkpoint_version") or 0)
            == expected_version
        ),
    }
    failed = next((name for name, valid in checks.items() if not valid), None)
    if failed:
        raise CheckpointVersionConflict(f"API source dispatch {failed} 不一致")


def _binding_payload(
    row: ApiSourceResourceBinding,
    *,
    datasource_name: str | None = None,
    table_label: str | None = None,
) -> dict:
    return {
        "id": row.id, "project_id": row.project_id, "datasource_id": row.datasource_id,
        "connector_key": row.connector_key, "connector_version": row.connector_version,
        "provider_key": getattr(row, "provider_key", None),
        "provider_version": getattr(row, "provider_version", None),
        "remote_resource_id": row.remote_resource_id, "resource_name": row.resource_name,
        # 可读名（2026-10-24）：`resource_name` 历史上存的是数据源名（明道全是「会议」），
        # 下拉里什么都看不出来。这里补 数据源名 + 表的业务名（table_schemas.table_comment）。
        "datasource_name": datasource_name,
        "table_label": table_label,
        "schema_snapshot": row.schema_snapshot, "schema_fingerprint": row.schema_fingerprint,
        "capability_report": row.capability_report, "status": row.status,
    }


def _dispatch_payload(row: ApiSourceSyncDispatch | None) -> dict | None:
    if row is None:
        return None
    release_payload = row.release_payload if isinstance(row.release_payload, dict) else {}
    scope_config = release_payload.get("scope_config") if isinstance(release_payload.get("scope_config"), dict) else {}
    api_sync = scope_config.get("api_source_sync") if isinstance(scope_config.get("api_source_sync"), dict) else {}
    return {
        "id": row.id,
        "status": row.status,
        "scheduled_for": _api_utc_timestamp(row.scheduled_for),
        "release_batch_id": row.release_batch_id,
        **({'row_limit': api_sync['row_limit']} if api_sync.get('row_limit') else {}),
        "target_ids": list(release_payload.get("target_ids") or []),
        "target_issue": (row.window or {}).get("target_issue"),
        "initialization": (row.window or {}).get("initialization"),
        "error_message": row.error_message,
        "attempt_count": row.attempt_count,
        "trigger_type": str(
            scope_config.get("trigger_type")
            or api_sync.get("trigger_type")
            or ""
        ).strip(),
        "resource_binding_ids": list(
            api_sync.get("resource_binding_ids")
            or ([api_sync.get("resource_binding_id")] if api_sync.get("resource_binding_id") else [])
        ),
        "resource_binding_count": len(
            api_sync.get("resource_binding_ids")
            or ([api_sync.get("resource_binding_id")] if api_sync.get("resource_binding_id") else [])
        ),
        "resources": list(api_sync.get("resources") or []),
        "resource_ids": list(api_sync.get("resource_ids") or ([api_sync.get("resource_id")] if api_sync.get("resource_id") else [])),
        "selected_classes": list(scope_config.get("selected_classes") or []),
        "release_candidate_id": scope_config.get("release_candidate_id"),
        "release_content_hash": scope_config.get("release_content_hash"),
        "created_at": _api_utc_timestamp(row.created_at),
        "updated_at": _api_utc_timestamp(row.updated_at),
    }


def _api_utc_timestamp(value):
    if value is None:
        return None
    from datetime import UTC
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace('+00:00', 'Z')


def _policy_payload(
    row: ApiSourceSyncPolicy,
    checkpoint: ApiSourceCheckpoint | None = None,
    latest_dispatch: ApiSourceSyncDispatch | None = None,
) -> dict:
    binding_ids = [
        int(value)
        for value in (getattr(row, "resource_binding_ids", None) or [row.resource_binding_id])
        if value is not None
    ]
    return {
        "id": row.id,
        "project_id": row.project_id,
        "resource_binding_id": row.resource_binding_id,
        "resource_binding_ids": binding_ids,
        "resource_binding_count": len(binding_ids),
        "created_at": _api_utc_timestamp(getattr(row, 'created_at', None)),
        "updated_at": _api_utc_timestamp(getattr(row, 'updated_at', None)),
        "name": row.name, "status": row.status, "cron_expression": row.cron_expression,
        "timezone": row.timezone, "next_run_at": _api_utc_timestamp(row.next_run_at), "read_mode": row.read_mode,
        "full_mirror": row.full_mirror, "target_ids": row.target_ids, "namespace_id": row.namespace_id,
        "mapping_release_candidate_id": row.mapping_release_candidate_id,
        "blocked_reason": row.blocked_reason,
        "checkpoint": ({
            "committed_version": checkpoint.committed_version,
            "committed_cursor": checkpoint.committed_cursor,
            "committed_batch_id": checkpoint.committed_batch_id,
            "candidate_cursor": checkpoint.candidate_cursor,
            "candidate_batch_id": checkpoint.candidate_batch_id,
        } if checkpoint else None),
        # 派发可见性（2026-10-24）：最近一次 dispatch 的状态/批次/错误，界面据此直接给出
        # 「立即同步一次 / 查看同步记录」，不用去查库或猜。
        "latest_dispatch": _dispatch_payload(latest_dispatch),
    }


@router.post("/bindings", response_model=BaseResponse)
async def create_binding(
    payload: ResourceBindingCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    try:
        row = await ApiSourceControlService(db).create_binding(
            project_id=payload.project_id,
            datasource_id=payload.datasource_id,
            remote_resource_id=payload.remote_resource_id,
            resource_name=payload.resource_name,
        )
        await db.commit()
    except (LookupError, ValueError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.created(data=_binding_payload(row))


@router.get("/bindings", response_model=BaseResponse)
async def list_bindings(
    project_id: int,
    datasource_id: int | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    query = select(ApiSourceResourceBinding).where(ApiSourceResourceBinding.project_id == project_id)
    if datasource_id is not None:
        query = query.where(ApiSourceResourceBinding.datasource_id == datasource_id)
    rows = (await db.execute(query.order_by(ApiSourceResourceBinding.id))).scalars().all()
    # 补可读名：数据源名 + 表业务名（schema_snapshot 里的 comment 是接口路径，不可用）。
    from app.models import DataSource, TableSchema

    datasource_ids = {int(row.datasource_id) for row in rows}
    datasource_names: dict[int, str] = {}
    table_labels: dict[tuple[int, str], str] = {}
    if datasource_ids:
        for ds_id, ds_name in (await db.execute(
            select(DataSource.id, DataSource.name).where(DataSource.id.in_(datasource_ids))
        )).all():
            datasource_names[int(ds_id)] = str(ds_name or "")
        for schema_row in (await db.execute(
            select(TableSchema).where(TableSchema.data_source_id.in_(datasource_ids))
        )).scalars().all():
            label = str(schema_row.table_comment or "").strip()
            if not label or label.startswith("/") or "{{" in label:
                label = str(schema_row.table_name or "").strip()
            if label:
                table_labels[(int(schema_row.data_source_id), str(schema_row.table_ref or schema_row.table_name or ""))] = label
    return BaseResponse.ok(data={"items": [
        _binding_payload(
            row,
            datasource_name=datasource_names.get(int(row.datasource_id)),
            table_label=table_labels.get((int(row.datasource_id), str(row.remote_resource_id or ""))),
        )
        for row in rows
    ]})


@router.post("/bindings/{binding_id}/certify", response_model=BaseResponse)
async def certify_binding_capabilities(
    binding_id: int,
    payload: ResourceBindingCapabilityCertification,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    try:
        row = await ApiSourceControlService(db).certify_binding(
            project_id=payload.project_id,
            binding_id=binding_id,
        )
        await db.commit()
    except (LookupError, ValueError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    return BaseResponse.ok(data=_binding_payload(row))


@router.post("/policies", response_model=BaseResponse)
async def create_policy(
    payload: SyncPolicyCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    binding_ids = [
        int(value)
        for value in (
            payload.resource_binding_ids
            or ([payload.resource_binding_id] if payload.resource_binding_id else [])
        )
    ]
    binding_ids = list(dict.fromkeys(value for value in binding_ids if value > 0))
    if not binding_ids:
        raise BadRequestException("请至少选择一张 API 表")
    try:
        row = await ApiSourceControlService(db).create_policy(
            project_id=payload.project_id, binding_ids=binding_ids,
            name=payload.name, cron_expression=payload.cron_expression, timezone=payload.timezone,
            target_ids=payload.target_ids, namespace_id=payload.namespace_id,
            mapping_release_candidate_id=payload.mapping_release_candidate_id,
            created_by=current_user.id, enabled=payload.enabled, full_mirror=payload.full_mirror,
        )
        await db.commit()
    except (LookupError, ValueError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    checkpoint = await db.scalar(select(ApiSourceCheckpoint).where(ApiSourceCheckpoint.policy_id == row.id))
    return BaseResponse.created(data=_policy_payload(row, checkpoint))


@router.get("/policies", response_model=BaseResponse)
async def list_policies(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    policies = (await db.execute(
        select(ApiSourceSyncPolicy).where(ApiSourceSyncPolicy.project_id == project_id).order_by(ApiSourceSyncPolicy.id)
    )).scalars().all()
    checkpoints = (await db.execute(
        select(ApiSourceCheckpoint).where(ApiSourceCheckpoint.project_id == project_id)
    )).scalars().all()
    by_policy = {item.policy_id: item for item in checkpoints}
    latest_by_policy: dict[int, ApiSourceSyncDispatch] = {}
    if policies:
        dispatch_rows = (await db.execute(
            select(ApiSourceSyncDispatch)
            .where(
                ApiSourceSyncDispatch.project_id == project_id,
                ApiSourceSyncDispatch.policy_id.in_([row.id for row in policies]),
            )
            .order_by(ApiSourceSyncDispatch.scheduled_for.desc(), ApiSourceSyncDispatch.id.desc())
        )).scalars().all()
        for item in dispatch_rows:
            latest_by_policy.setdefault(int(item.policy_id), item)
    return BaseResponse.ok(data={
        "items": [
            _policy_payload(row, by_policy.get(row.id), latest_by_policy.get(int(row.id)))
            for row in policies
        ]
    })


@router.patch("/policies/{policy_id}", response_model=BaseResponse)
async def update_policy(
    policy_id: int,
    payload: SyncPolicyUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    values = payload.model_dump(exclude_unset=True, exclude={"project_id"})
    try:
        row = await ApiSourceControlService(db).update_policy(
            project_id=payload.project_id,
            policy_id=policy_id,
            values=values,
        )
        await db.commit()
    except (LookupError, ValueError) as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    checkpoint = await db.scalar(select(ApiSourceCheckpoint).where(
        ApiSourceCheckpoint.policy_id == row.id,
    ))
    return BaseResponse.ok(data=_policy_payload(row, checkpoint))


@router.get("/dispatches", response_model=BaseResponse)
async def list_api_sync_dispatches(
    project_id: int,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """API 数据源同步记录（与「一键同步记录」分开：这是独立派发通道的派发历史）。"""
    await verify_project_access(project_id, current_user, db)
    bounded = max(1, min(int(limit or 50), 200))
    rows = (await db.execute(
        select(ApiSourceSyncDispatch, ApiSourceSyncPolicy.name)
        .join(ApiSourceSyncPolicy, ApiSourceSyncPolicy.id == ApiSourceSyncDispatch.policy_id)
        .where(ApiSourceSyncDispatch.project_id == project_id)
        .order_by(ApiSourceSyncDispatch.scheduled_for.desc(), ApiSourceSyncDispatch.id.desc())
        .limit(bounded)
    )).all()
    items = [
        {
            **_dispatch_payload(dispatch),
            "policy_id": dispatch.policy_id,
            "policy_name": policy_name,
            "target_ids": list((dispatch.release_payload or {}).get("target_ids") or []),
        }
        for dispatch, policy_name in rows
    ]
    return BaseResponse.ok(data={"items": items})


class RunApiSourcePolicyRequest(BaseModel):
    row_limit: int | None = Field(default=None, ge=1, le=10_000, strict=True)


@router.post("/policies/{policy_id}/run-now", response_model=BaseResponse)
async def run_policy_now(
    policy_id: int,
    project_id: int,
    payload: RunApiSourcePolicyRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """立即同步一次（不改 Cron，不影响后续调度）。

    复用定时调度同一套不可变派发契约：没有 checkpoint 时窗口下界为空（全量），
    创建 ReleaseBatch 后立刻执行；派发与批次状态可在策略列表的 `latest_dispatch` 看到。
    """
    await verify_project_access(project_id, current_user, db)
    from services.api_source_sync_dispatcher import ApiSourceSyncDispatcher

    try:
        result = await ApiSourceSyncDispatcher(db).dispatch_now(
            project_id=project_id,
            policy_id=policy_id,
            **({'row_limit': payload.row_limit} if payload and payload.row_limit is not None else {}),
        )
        await db.commit()
    except LookupError as exc:
        await db.rollback()
        raise NotFoundException("ApiSourceSyncPolicy", policy_id) from exc
    except ValueError as exc:
        await db.rollback()
        raise BadRequestException(str(exc)) from exc
    except Exception as exc:
        await db.rollback()
        raise BadRequestException(f"立即同步失败：{exc}") from exc
    return BaseResponse.ok(message="已发起 API 数据源同步", data=result)


@router.delete("/policies/{policy_id}", response_model=BaseResponse)
async def delete_policy(
    policy_id: int,
    project_id: int,
    force: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除 API 同步策略（含派发/checkpoint 记录，不影响已写入目标的数据）。"""
    await verify_project_access(project_id, current_user, db)
    policy = await db.scalar(select(ApiSourceSyncPolicy).where(
        ApiSourceSyncPolicy.id == policy_id,
        ApiSourceSyncPolicy.project_id == project_id,
    ))
    if policy is None:
        raise NotFoundException("ApiSourceSyncPolicy", policy_id)
    dispatches = list((await db.execute(
        select(ApiSourceSyncDispatch).where(ApiSourceSyncDispatch.policy_id == policy_id)
    )).scalars().all())
    await _settle_terminal_dispatches(db, project_id=project_id, dispatches=dispatches)
    active = [row for row in dispatches if str(row.status or "").lower() in {"pending", "queued", "running"}]
    if active:
        raise BadRequestException("该策略正在同步中，请等待本次同步结束（或先暂停策略）后再删除。")
    if dispatches and not force:
        raise BadRequestException(
            f"该策略已有 {len(dispatches)} 次派发/同步记录；删除会一并清理这些历史（已写入目标的数据不受影响）。"
            "如确认删除，请带 force=true 重试。"
        )
    for row in dispatches:
        await db.delete(row)
    checkpoint = await db.scalar(select(ApiSourceCheckpoint).where(
        ApiSourceCheckpoint.policy_id == policy_id,
    ))
    if checkpoint is not None:
        await db.delete(checkpoint)
    await db.delete(policy)
    await db.commit()
    return BaseResponse.ok(
        message="API 同步策略已删除",
        data={"deleted_policy_id": policy_id, "deleted_dispatches": len(dispatches)},
    )


class DispatchRetryRequest(BaseModel):
    project_id: int


@router.post("/dispatches/{dispatch_id}/initialize-target", response_model=BaseResponse,
             dependencies=[Depends(require_permission("data_sync.manage")), Depends(require_permission("data_sync.execute"))])
async def initialize_dispatch_target(dispatch_id: int, project_id: int,
        current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    from services.data_sync_plugin_client import data_sync_plugin_client, DataSyncPluginError
    await verify_project_access(project_id, current_user, db)
    dispatch = await db.scalar(select(ApiSourceSyncDispatch).where(ApiSourceSyncDispatch.id == dispatch_id,
        ApiSourceSyncDispatch.project_id == project_id).with_for_update())
    if not dispatch:
        raise NotFoundException("ApiSourceSyncDispatch", dispatch_id)
    window = dict(dispatch.window or {})
    issue = window.get("target_issue") or {}
    if window.get("initialization") and dispatch.status != "failed":
        return BaseResponse.ok(data=_dispatch_payload(dispatch))
    if (dispatch.status != "failed" or dispatch.release_batch_id or
            issue.get("required_action") != "prepare_rebuild_target"):
        raise HTTPException(409, "此派发没有等待初始化的目标")
    payload = dispatch.release_payload or {}
    if ((payload.get('scope_config') or {}).get('api_source_sync') or {}).get('row_limit'):
        raise HTTPException(409, detail='限量试同步不能初始化或重建目标，请选择已就绪的目标。')
    scope = payload.get("scope_config") or {}
    target_id = issue.get("target_id")
    if target_id not in (payload.get("target_ids") or []) or issue.get("release_candidate_id") != scope.get("release_candidate_id"):
        raise HTTPException(409, "目标或发布版本与原派发不一致")
    targets = await data_sync_plugin_client.list_targets(project_id=project_id)
    fingerprint = next((t.get("destination_fingerprint") for t in targets.get("items", []) if t["id"] == target_id), None)
    if not fingerprint or (scope.get("api_destination_fingerprints") or {}).get(str(target_id)) != fingerprint:
        raise HTTPException(409, "目标位置已有变化，请从策略重新派发")
    try:
        setup = await data_sync_plugin_client.start_target_initialization(project_id=project_id,
            source_target_id=target_id, candidate_id=scope["release_candidate_id"],
            namespace_id=payload.get("namespace_id"), resume_stopped=True)
    except DataSyncPluginError as exc:
        raise HTTPException(exc.status_code or 502, str(exc)) from exc
    dispatch.window = {**window, "initialization": setup}
    dispatch.status = "pending"
    dispatch.lease_until = datetime.now(UTC).replace(tzinfo=None)
    dispatch.attempt_count = 0
    dispatch.error_message = None
    db.add(AuditLog(user_id=current_user.id, action="initialize_dispatch_target",
        module="data_access", resource_type="api_source_sync_dispatch", resource_id=dispatch_id,
        new_value={"project_id": project_id, **setup}))
    await db.commit()
    return BaseResponse.ok(data=_dispatch_payload(dispatch))


@router.post("/dispatches/{dispatch_id}/retry", response_model=BaseResponse)
async def retry_dispatch(dispatch_id: int, payload: DispatchRetryRequest,
                         current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """重试固定批次时同时恢复派发授权，不改变冻结版本/窗口/游标。"""
    await verify_project_access(payload.project_id, current_user, db)
    dispatch = await db.scalar(select(ApiSourceSyncDispatch).where(
        ApiSourceSyncDispatch.id == dispatch_id,
        ApiSourceSyncDispatch.project_id == payload.project_id).with_for_update())
    if dispatch is None:
        raise NotFoundException("ApiSourceSyncDispatch", dispatch_id)
    if dispatch.status != "failed" or not dispatch.release_batch_id:
        raise BadRequestException("仅可重试已失败且有冻结批次的派发。")
    checkpoint = await db.scalar(select(ApiSourceCheckpoint).where(
        ApiSourceCheckpoint.policy_id == dispatch.policy_id).with_for_update())
    if checkpoint is None or checkpoint.committed_version != int((dispatch.window or {}).get("checkpoint_version") or 0):
        raise BadRequestException("游标已推进，不能重放旧派发；请创建新派发。")
    from services.data_sync_plugin_client import data_sync_plugin_client
    await data_sync_plugin_client._release_request("POST", f"/application/releases/{dispatch.release_batch_id}/retry",
        project_id=payload.project_id, payload={})
    dispatch.status = "queued"
    dispatch.lease_until = datetime.now(UTC).replace(tzinfo=None)
    dispatch.attempt_count = 0
    db.add(AuditLog(user_id=current_user.id, action="retry_api_source_dispatch", module="data_access",
        resource_type="api_source_sync_dispatch", resource_id=dispatch.id,
        new_value={"batch_id": dispatch.release_batch_id, "version": dispatch.release_payload.get("scope_config", {}).get("release_candidate_id") }))
    await db.commit()
    return BaseResponse.ok(message="派发与冻结批次已重置，等待重新执行", data={"dispatch_id": dispatch.id})


@router.post("/dispatches/{dispatch_id}/recover-release-version", response_model=BaseResponse)
async def recover_dispatch_release_version(
    dispatch_id: int,
    payload: DispatchReleaseRecoveryRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """显式恢复尚未创建发布批次的旧派发，并审计所绑定的正式版本。"""
    await verify_project_access(payload.project_id, current_user, db)
    dispatch = await db.scalar(select(ApiSourceSyncDispatch).where(
        ApiSourceSyncDispatch.id == dispatch_id,
        ApiSourceSyncDispatch.project_id == payload.project_id,
    ).with_for_update())
    if dispatch is None:
        raise NotFoundException("ApiSourceSyncDispatch", dispatch_id)
    if dispatch.release_batch_id is not None or str(dispatch.status or "").lower() != "failed":
        raise BadRequestException("仅可恢复已失败且尚未创建发布批次的旧派发。")
    candidate = await db.scalar(select(OntologyReleaseCandidate).where(
        OntologyReleaseCandidate.id == int(payload.release_candidate_id),
        OntologyReleaseCandidate.project_id == int(payload.project_id),
        OntologyReleaseCandidate.status.in_(("published", "superseded")),
        OntologyReleaseCandidate.published_at.is_not(None),
    ).with_for_update())
    if candidate is None:
        raise BadRequestException("所选版本不存在、未曾发布或不属于当前项目。")
    content_hash = str(candidate.release_content_hash or "").strip()
    if not content_hash:
        raise BadRequestException("所选已发布版本缺少 release_content_hash，不能恢复派发。")
    old_scope = dict((dispatch.release_payload or {}).get("scope_config") or {})
    new_scope = {**old_scope, "release_candidate_id": int(candidate.id), "release_content_hash": content_hash}
    dispatch.release_payload = {**dict(dispatch.release_payload or {}), "scope_config": new_scope}
    dispatch.status = "pending"
    dispatch.lease_until = datetime.now(UTC).replace(tzinfo=None)
    dispatch.error_message = None
    dispatch.attempt_count = 0
    db.add(AuditLog(
        user_id=current_user.id,
        action="recover_api_source_dispatch_release_version",
        module="data_access",
        resource_type="api_source_sync_dispatch",
        resource_id=int(dispatch.id),
        old_value={"scope_config": old_scope, "status": "failed"},
        new_value={
            "release_candidate_id": int(candidate.id),
            "release_content_hash": content_hash,
            "version": candidate.version,
            "status": "pending",
        },
    ))
    await db.commit()
    return BaseResponse.ok(message="旧派发已显式绑定发布版本并排队恢复", data={
        "dispatch_id": int(dispatch.id),
        "release_candidate_id": int(candidate.id),
        "release_content_hash": content_hash,
        "status": dispatch.status,
    })


@router.delete("/dispatches/{dispatch_id}", response_model=BaseResponse)
async def delete_dispatch_record(
    dispatch_id: int,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除单条已结束的 API 派发记录，不影响已写入目标的数据。"""
    await verify_project_access(project_id, current_user, db)
    dispatch = await db.scalar(select(ApiSourceSyncDispatch).where(
        ApiSourceSyncDispatch.id == dispatch_id,
        ApiSourceSyncDispatch.project_id == project_id,
    ).with_for_update())
    if dispatch is None:
        raise NotFoundException("ApiSourceSyncDispatch", dispatch_id)
    await _settle_terminal_dispatches(db, project_id=project_id, dispatches=[dispatch])
    if str(dispatch.status or "").lower() in {"pending", "queued", "running"}:
        raise BadRequestException("该派发仍在执行，请等待结束或取消后再删除记录。")
    await db.delete(dispatch)
    await db.commit()
    return BaseResponse.ok(message="API 派发记录已删除", data={"id": dispatch_id})


@internal_router.post("/checkpoints/commit", response_model=BaseResponse)
async def commit_release_checkpoint(
    payload: CheckpointCommitRequest,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected:
        raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
    if x_data_sync_token != expected:
        raise HTTPException(status_code=403, detail="DATA_SYNC_INTERNAL_TOKEN 不一致")
    dispatch = await db.scalar(
        select(ApiSourceSyncDispatch)
        .where(
            ApiSourceSyncDispatch.project_id == payload.project_id,
            ApiSourceSyncDispatch.release_batch_id == payload.release_batch_id,
            ApiSourceSyncDispatch.policy_id == payload.policy_id,
            ApiSourceSyncDispatch.status.in_(("queued", "running", "completed")),
        )
        .with_for_update()
    )
    if dispatch is None:
        raise HTTPException(status_code=409, detail="同步批次没有可提交的 API source dispatch")
    if (((dispatch.release_payload or {}).get('scope_config') or {}).get('api_source_sync') or {}).get('row_limit') is not None:
        raise HTTPException(status_code=409, detail='限量试同步不能推进正式 API 游标')
    policy = await db.scalar(select(ApiSourceSyncPolicy).where(
        ApiSourceSyncPolicy.id == dispatch.policy_id,
        ApiSourceSyncPolicy.project_id == payload.project_id,
    ))
    if policy is None:
        raise HTTPException(status_code=409, detail="API source sync policy 不存在")
    try:
        _validate_checkpoint_dispatch_contract(payload=payload, dispatch=dispatch, policy=policy)
    except CheckpointVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    expected_version = int((dispatch.window or {}).get("checkpoint_version") or 0)
    try:
        candidate = select_dispatch_candidate_cursor(
            binding_id=policy.resource_binding_id,
            binding_ids=list(policy.resource_binding_ids or []),
            source_checkpoints=payload.source_checkpoints,
        )
        checkpoint = await db.scalar(
            select(ApiSourceCheckpoint)
            .where(
                ApiSourceCheckpoint.project_id == payload.project_id,
                ApiSourceCheckpoint.policy_id == policy.id,
            )
            .with_for_update()
        )
        if checkpoint is None:
            raise LookupError("API source checkpoint 不存在")

        # A checkpoint callback is valid only after a release batch exists and
        # while that batch is active, or when replaying its completed callback.
        # In particular, a stale callback must never revive a failed dispatch.
        if dispatch.status not in {"queued", "running", "completed"}:
            raise CheckpointVersionConflict(f"同步批次当前状态不允许提交 checkpoint: {dispatch.status}")

        # A callback may be retried after the checkpoint transaction committed
        # but before the release batch/dispatch finalization transaction.  An
        # exact replay of the already committed cursor is a successful no-op.
        if checkpoint_commit_is_idempotent(
            SourceCheckpointState(
                committed_version=checkpoint.committed_version,
                committed_cursor=dict(checkpoint.committed_cursor or {}),
                committed_batch_id=checkpoint.committed_batch_id,
                candidate_cursor=checkpoint.candidate_cursor,
                candidate_batch_id=checkpoint.candidate_batch_id,
            ),
            expected_version=expected_version,
            batch_id=payload.release_batch_id,
            candidate_cursor=candidate,
        ):
            # Reconcile the dispatch as part of the idempotent replay.  This
            # repairs the exact crash window between checkpoint commit and
            # release-batch finalization.
            dispatch.status = "completed"
            dispatch.lease_until = None
            dispatch.error_message = None
            await db.commit()
            return BaseResponse.ok(data={
                "policy_id": policy.id,
                "release_batch_id": payload.release_batch_id,
                "committed_version": checkpoint.committed_version,
                "committed_cursor": checkpoint.committed_cursor,
                "idempotent_replay": True,
            })

        if dispatch.status == "completed":
            raise CheckpointVersionConflict(f"同步批次当前状态不允许提交 checkpoint: {dispatch.status}")
        checkpoint.candidate_cursor = candidate
        checkpoint.candidate_batch_id = payload.release_batch_id
        committed = await ApiSourceControlService(db).commit_checkpoint(
            project_id=payload.project_id,
            policy_id=policy.id,
            expected_version=expected_version,
            batch_id=payload.release_batch_id,
        )
        dispatch.status = "completed"
        dispatch.lease_until = None
        dispatch.error_message = None
        await db.commit()
    except Exception as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return BaseResponse.ok(data={
        "policy_id": policy.id,
        "release_batch_id": payload.release_batch_id,
        "committed_version": committed.committed_version,
        "committed_cursor": committed.committed_cursor,
    })
