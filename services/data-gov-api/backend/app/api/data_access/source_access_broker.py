"""Internal broker for short-lived API source access grants."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Mapping

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import DataSource
from app.models.api_source_sync import (
    ApiSourceResourceBinding,
    ApiSourceSyncDispatch,
    ApiSourceSyncPolicy,
)
from app.schemas_base import BaseResponse
from services.api_source_control_service import (
    binding_certification_stale_reason,
    invalidate_binding_certification,
    schema_fingerprint,
)
from services.api_sources.identity import (
    API_SOURCE_TYPE,
    LEGACY_API_SOURCE_TYPES,
    normalize_api_source_identity,
)
from services.datasource_secret_service import hydrate_datasource_config
from services.api_source_sync_service import (
    CheckpointVersionConflict,
    bind_dispatch_plan_checksum,
)


router = APIRouter(prefix="/internal/source-access", tags=["内部数据源授权"])


class SourceAccessGrantRequest(BaseModel):
    project_id: int
    datasource_id: int
    resource_binding_id: int
    connector_key: str
    connector_version: str
    provider_key: str = ""
    provider_version: str = ""
    remote_resource_id: str
    release_batch_id: int
    dispatch_key: str
    checkpoint_version: int
    plan_checksum: str = Field(min_length=64, max_length=64)


def _dispatch_contract(dispatch: ApiSourceSyncDispatch) -> tuple[str, dict[str, Any]]:
    payload = dispatch.release_payload if isinstance(dispatch.release_payload, dict) else {}
    scope = payload.get("scope_config") if isinstance(payload.get("scope_config"), dict) else {}
    sync = scope.get("api_source_sync") if isinstance(scope.get("api_source_sync"), dict) else {}
    return str(scope.get("api_source_dispatch_key") or "").strip(), sync


def _manual_full_grant_allowed(
    *,
    stale_reason: str | None,
    dispatch_contract: Mapping[str, Any],
    capability_report: Mapping[str, Any] | None,
) -> bool:
    """未认证增量能力不应阻断明确的一次性全量读取。

    更新时间/稳定排序只影响增量游标。手动全量仍要求基础读取和稳定记录身份，
    因而只放行 exactly ``incremental_capability_not_certified``，Schema、凭证、
     Provider 或资源身份漂移仍必须阻断。
    """
    if stale_reason != "incremental_capability_not_certified":
        return False
    if str(dispatch_contract.get("read_mode") or "").strip().lower() != "full":
        return False
    if str(dispatch_contract.get("trigger_type") or "").strip().lower() != "api_manual":
        return False
    checks = (capability_report or {}).get("checks")
    checks = checks if isinstance(checks, Mapping) else {}
    return checks.get("resource_readable") is True and checks.get("stable_record_identity") is True


def _normalize_api_grant_identity(
    grant: Any,
    *,
    canonical_type: str,
    datasource_type: Any,
    binding_connector: str,
    request_connector: str,
    expected_provider: str,
    expected_provider_version: str,
) -> dict[str, Any]:
    """Return a generic API grant without widening the legacy trust boundary.

    Historical records used a provider key as ``connector_key``.  They are
    still readable, but only when the persisted datasource/binding identity is
    also legacy.  New generic API records must return an explicit provider and
    cannot smuggle an old connector identity through the grant response.
    """
    if canonical_type != API_SOURCE_TYPE:
        return dict(grant or {}) if isinstance(grant, dict) else {}
    if not isinstance(grant, dict):
        raise HTTPException(status_code=409, detail="连接器返回的访问授权载荷无效")

    legacy_types = set(LEGACY_API_SOURCE_TYPES)
    legacy_record = (
        str(datasource_type or "").strip().lower() in legacy_types
        or binding_connector in legacy_types
        or request_connector in legacy_types
    )
    grant_connector = str(grant.get("connector_key") or "").strip().lower()
    inferred_provider = str(LEGACY_API_SOURCE_TYPES.get(grant_connector) or "").strip().lower()

    if grant_connector == API_SOURCE_TYPE:
        if not str(grant.get("provider_key") or "").strip():
            raise HTTPException(status_code=409, detail="连接器返回的 API Provider 身份缺失")
    elif legacy_record and inferred_provider:
        if expected_provider and inferred_provider != expected_provider:
            raise HTTPException(status_code=409, detail="连接器返回的 API Provider 身份不一致")
        grant["connector_key"] = API_SOURCE_TYPE
        if not str(grant.get("provider_key") or "").strip():
            grant["provider_key"] = inferred_provider
    else:
        raise HTTPException(status_code=409, detail="连接器返回的连接器身份不一致")

    grant_provider = str(grant.get("provider_key") or "").strip().lower()
    if expected_provider and grant_provider != expected_provider:
        raise HTTPException(status_code=409, detail="连接器返回的 API Provider 身份不一致")

    grant_version = str(grant.get("provider_version") or "").strip()
    if not grant_version and legacy_record and inferred_provider:
        grant_version = str(
            grant.get("connector_version") or expected_provider_version or ""
        ).strip()
        if grant_version:
            grant["provider_version"] = grant_version
    if expected_provider_version and grant_version != expected_provider_version:
        raise HTTPException(status_code=409, detail="连接器返回的 API Provider 版本不一致")

    grant["connector_key"] = API_SOURCE_TYPE
    return grant


@router.post("/grants", response_model=BaseResponse)
async def issue_source_access_grant(
    request: SourceAccessGrantRequest,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected:
        raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
    if x_data_sync_token != expected:
        raise HTTPException(status_code=403, detail="DATA_SYNC_INTERNAL_TOKEN 不一致")
    datasource = await db.scalar(select(DataSource).where(
        DataSource.id == request.datasource_id,
        DataSource.project_id == request.project_id,
    ))
    binding = await db.scalar(select(ApiSourceResourceBinding).where(
        ApiSourceResourceBinding.id == request.resource_binding_id,
        ApiSourceResourceBinding.project_id == request.project_id,
        ApiSourceResourceBinding.datasource_id == request.datasource_id,
    ))
    if datasource is None or binding is None:
        raise HTTPException(status_code=404, detail="数据源或资源绑定不存在")
    canonical_type, canonical_config = normalize_api_source_identity(
        datasource.type,
        datasource.config or {},
    )
    request_connector = str(request.connector_key or "").strip().lower()
    binding_connector = str(binding.connector_key or "").strip().lower()
    if request_connector != canonical_type and request_connector != str(datasource.type or "").strip().lower():
        raise HTTPException(status_code=409, detail="连接器身份与数据源不一致")
    if binding_connector not in {canonical_type, str(datasource.type or "").strip().lower()}:
        raise HTTPException(status_code=409, detail="连接器身份与资源绑定不一致")
    # The expected provider identity is owned by the persisted binding and
    # datasource configuration.  Request fields are untrusted claims and are
    # checked against that identity below.
    expected_provider = str(
        getattr(binding, "provider_key", None)
        or canonical_config.get("provider_key")
        or ""
    ).strip().lower()
    supplied_provider = str(request.provider_key or "").strip().lower()
    if supplied_provider and expected_provider and supplied_provider != expected_provider:
        raise HTTPException(status_code=409, detail="API Provider 身份与资源绑定不一致")
    expected_provider_version = str(
        getattr(binding, "provider_version", None)
        or canonical_config.get("provider_version")
        or ""
    ).strip()
    supplied_provider_version = str(request.provider_version or "").strip()
    # 发布计划可能冻结于 provider 升级前；binding 才是当前运行身份。
    # provider key 必须一致，但版本由 binding 决定，不能因历史计划版本旧而阻断同步。
    _ = supplied_provider_version
    if str(binding.remote_resource_id) != request.remote_resource_id:
        raise HTTPException(status_code=409, detail="远程资源身份与绑定不一致")
    if str(binding.connector_version) != request.connector_version:
        raise HTTPException(status_code=409, detail="连接器版本与资源绑定不一致")
    if str(binding.status or "").lower() != "ready":
        raise HTTPException(status_code=409, detail="资源绑定当前状态不允许签发访问授权")
    dispatch = await db.scalar(
        select(ApiSourceSyncDispatch)
        .where(
            ApiSourceSyncDispatch.project_id == request.project_id,
            ApiSourceSyncDispatch.release_batch_id == request.release_batch_id,
            ApiSourceSyncDispatch.status.in_(("queued", "running")),
        )
        .with_for_update()
    )
    if dispatch is None:
        raise HTTPException(status_code=409, detail="release batch 没有绑定的 API source dispatch")
    if str(dispatch.status or "").lower() not in {"queued", "running"}:
        raise HTTPException(status_code=409, detail="API source dispatch 当前状态不允许签发访问授权")

    policy = await db.scalar(select(ApiSourceSyncPolicy).where(
        ApiSourceSyncPolicy.id == dispatch.policy_id,
        ApiSourceSyncPolicy.project_id == request.project_id,
    ))
    if policy is None:
        raise HTTPException(status_code=409, detail="API source dispatch 对应的同步策略不存在")
    policy_binding_ids = {
        int(value)
        for value in (policy.resource_binding_ids or [policy.resource_binding_id])
        if value is not None
    }
    if int(binding.id) not in policy_binding_ids:
        raise HTTPException(status_code=409, detail="API source dispatch 与资源绑定不一致")

    dispatch_key, sync = _dispatch_contract(dispatch)
    expected_version = int((dispatch.window or {}).get("checkpoint_version") or 0)
    expected_bindings = {
        int(value)
        for value in (
            (dispatch.window or {}).get("resource_binding_ids")
            or [(dispatch.window or {}).get("resource_binding_id")]
        )
        if value is not None
    }
    if not dispatch_key or dispatch_key != request.dispatch_key:
        raise HTTPException(status_code=409, detail="API source dispatch key 不一致")
    if int(sync.get("policy_id") or 0) != int(policy.id):
        raise HTTPException(status_code=409, detail="API source dispatch policy 不一致")
    dispatch_binding_ids = {
        int(value)
        for value in (
            sync.get("resource_binding_ids")
            or [sync.get("resource_binding_id")]
        )
        if value is not None
    }
    if int(binding.id) not in dispatch_binding_ids or int(binding.id) not in expected_bindings:
        raise HTTPException(status_code=409, detail="API source dispatch resource binding 不一致")
    if (
        int(sync.get("checkpoint_version") or 0) != int(request.checkpoint_version)
        or expected_version != int(request.checkpoint_version)
    ):
        raise HTTPException(status_code=409, detail="API source checkpoint version 不一致")
    dispatch_read_mode = str(sync.get("read_mode") or "").strip().lower()
    if dispatch_read_mode not in {"full", "incremental"}:
        raise HTTPException(status_code=409, detail="API source dispatch read mode 无效")
    sync["read_mode"] = dispatch_read_mode

    stale_reason = await binding_certification_stale_reason(
        db,
        datasource=datasource,
        binding=binding,
    )
    if stale_reason and not _manual_full_grant_allowed(
        stale_reason=stale_reason,
        dispatch_contract=sync,
        capability_report=binding.capability_report,
    ):
        # 持久化漂移，避免后续调度把旧认证当作可用；仅“未认证增量”且
        # 基础读取/记录身份成立的一次性全量不走这里。
        await invalidate_binding_certification(
            db,
            binding=binding,
            reason=stale_reason,
        )
        await db.commit()
        raise HTTPException(
            status_code=409,
            detail=f"API source capability certification is stale: {stale_reason}",
        )
    try:
        bind_dispatch_plan_checksum(
            dispatch.release_payload if isinstance(dispatch.release_payload, dict) else {},
            supplied_checksum=request.plan_checksum,
            allow_initial_bind=False,
        )
    except CheckpointVersionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    runtime = await hydrate_datasource_config(
        db,
        project_id=request.project_id,
        connector_key=canonical_type,
        config=datasource.config,
        datasource_id=datasource.id,
    )
    from services.connector_manager import connector_manager

    connector = connector_manager.get_connector(canonical_type, runtime)
    try:
        fetch_schema = getattr(connector, "fetch_schema", None)
        if callable(fetch_schema):
            current_schema = await fetch_schema(request.remote_resource_id)
            if current_schema is None:
                raise HTTPException(status_code=409, detail="远程资源已不存在")
            current_fingerprint = schema_fingerprint(current_schema.to_record())
            if current_fingerprint != str(binding.schema_fingerprint or ""):
                await invalidate_binding_certification(
                    db,
                    binding=binding,
                    reason="schema_changed",
                )
                await db.commit()
                raise HTTPException(
                    status_code=409,
                    detail="远程资源 Schema 已变化，请刷新资源绑定并重新认证",
                )
        grant_builder = getattr(connector, "build_source_access_grant", None)
        if not callable(grant_builder):
            raise HTTPException(status_code=409, detail="当前连接器尚未注册访问授权适配器")
        grant = grant_builder(
            resource_id=request.remote_resource_id,
            expires_at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
        )
    finally:
        close = getattr(connector, "close", None)
        if callable(close):
            result = close()
            if hasattr(result, "__await__"):
                await result
    grant = _normalize_api_grant_identity(
        grant,
        canonical_type=canonical_type,
        datasource_type=datasource.type,
        binding_connector=binding_connector,
        request_connector=request_connector,
        expected_provider=expected_provider,
        expected_provider_version=expected_provider_version,
    )
    return BaseResponse.ok(data=grant)
