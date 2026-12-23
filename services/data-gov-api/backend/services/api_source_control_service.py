"""Transactional resource binding, policy, and checkpoint control service."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, Mapping, Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, OntologyReleaseCandidate, SchemaChange, SchemaSnapshot, TableSchema
from app.models.api_source_sync import (
    ApiSourceCheckpoint,
    ApiSourceResourceBinding,
    ApiSourceSyncPolicy,
    DataSourceSecret,
)
from app.time_utils import utc_now
from services.api_sources.identity import (
    API_SOURCE_TYPE,
    is_api_source_type,
    normalize_api_source_identity,
    provider_key_for_source,
)
from services.api_source_sync_service import (
    CheckpointVersionConflict,
    SourceCheckpointState,
    calculate_next_run,
    commit_candidate_checkpoint,
)
from services.connector_manager import connector_manager
from services.datasource_secret_service import hydrate_datasource_config
from services.datasource_secrets import split_secret_config


def _capability_blocked_reason(stale_reason: Optional[str]) -> Optional[str]:
    if not stale_reason:
        return None
    if stale_reason == "incremental_capability_not_certified":
        return stale_reason
    return f"capability_certification_stale:{stale_reason}"


def _is_capability_block(reason: Any) -> bool:
    normalized = str(reason or "")
    return (
        normalized == "incremental_capability_not_certified"
        or normalized.startswith("capability_certification_stale:")
    )


def schema_fingerprint(schema: Mapping[str, Any]) -> str:
    fields = []
    for item in schema.get("columns") or schema.get("fields") or []:
        if not isinstance(item, dict):
            continue
        fields.append({
            "id": item.get("name") or item.get("field_id"),
            "type": item.get("type") or item.get("normalized_type"),
            "source_type": item.get("source_type"),
            "relation_target": (item.get("metadata") or {}).get("relation_target"),
        })
    payload = json.dumps(sorted(fields, key=lambda item: str(item["id"])), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _api_schema_columns(schema: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {
        str(item.get("name") or item.get("field_id") or "").strip(): dict(item)
        for item in (schema or {}).get("columns") or (schema or {}).get("fields") or []
        if isinstance(item, Mapping) and str(item.get("name") or item.get("field_id") or "").strip()
    }


async def _record_api_schema_observation(
    db: AsyncSession,
    *,
    binding: ApiSourceResourceBinding,
    previous_schema: Mapping[str, Any] | None,
    current_schema: Mapping[str, Any],
    previous_fingerprint: str | None,
    current_fingerprint: str,
) -> None:
    """Promote a changed API resource contract into the common change center."""
    if not previous_fingerprint or previous_fingerprint == current_fingerprint:
        return
    previous_snapshot = await db.scalar(
        select(SchemaSnapshot).where(
            SchemaSnapshot.data_source_id == int(binding.datasource_id),
            SchemaSnapshot.resource_ref == f"api:{binding.remote_resource_id}",
        ).order_by(SchemaSnapshot.id.desc())
    )
    snapshot = SchemaSnapshot(
        data_source_id=int(binding.datasource_id),
        resource_ref=f"api:{binding.remote_resource_id}",
        parent_snapshot_id=previous_snapshot.id if previous_snapshot else None,
        snapshot_type="api_observation",
        snapshot_version="v2",
        fingerprint=current_fingerprint,
        source_position={"remote_resource_id": binding.remote_resource_id},
        completeness="complete",
        status="observed",
        summary={"connector": "http_api", "resource_id": binding.remote_resource_id},
        content={"tables": [{
            "table_name": binding.remote_resource_id,
            "columns": list(_api_schema_columns(current_schema).values()),
        }]},
    )
    db.add(snapshot)
    await db.flush()
    before_columns = _api_schema_columns(previous_schema)
    after_columns = _api_schema_columns(current_schema)
    changes: list[tuple[str, str, Any, Any, str]] = []
    for name in sorted(set(after_columns) - set(before_columns)):
        changes.append(("column_added", name, None, after_columns[name], "non_breaking"))
    for name in sorted(set(before_columns) - set(after_columns)):
        changes.append(("column_removed", name, before_columns[name], None, "breaking"))
    for name in sorted(set(after_columns) & set(before_columns)):
        if json.dumps(after_columns[name], sort_keys=True, default=str) != json.dumps(before_columns[name], sort_keys=True, default=str):
            changes.append(("column_modified", name, before_columns[name], after_columns[name], "conditional"))
    for change_type, column_name, old_value, new_value, compatibility in changes:
        event_id = hashlib.sha256(json.dumps({
            "binding_id": int(binding.id),
            "fingerprint_before": previous_fingerprint,
            "fingerprint_after": current_fingerprint,
            "change_type": change_type,
            "column_name": column_name,
        }, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        exists = await db.scalar(select(SchemaChange).where(SchemaChange.idempotency_key == event_id))
        if exists is not None:
            continue
        db.add(SchemaChange(
            project_id=int(binding.project_id),
            data_source_id=int(binding.datasource_id),
            event_id=event_id,
            idempotency_key=event_id,
            source_name=str(binding.resource_name or binding.remote_resource_id),
            change_type=change_type,
            table_name=str(binding.remote_resource_id),
            column_name=column_name,
            description=f"API 资源 {binding.remote_resource_id} 的字段 {column_name} 发生结构变化",
            old_value=old_value,
            new_value=new_value,
            snapshot_before_id=previous_snapshot.id if previous_snapshot else None,
            snapshot_after_id=snapshot.id,
            fingerprint_before=previous_fingerprint,
            fingerprint_after=current_fingerprint,
            compatibility_class=compatibility,
            impact_status="pending",
            policy_decision="pending",
            status="detected",
            risk_level="high" if compatibility == "breaking" else "medium",
        ))


def datasource_config_fingerprint(
    connector_key: str,
    config: Mapping[str, Any],
) -> str:
    public_config, _secret_values = split_secret_config(connector_key, config)
    payload = json.dumps(
        public_config,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def current_connector_version(connector_key: str) -> str:
    normalized = str(connector_key or "").strip().lower()
    if is_api_source_type(normalized):
        normalized = API_SOURCE_TYPE
    meta = next(
        (
            item
            for item in connector_manager.list_connector_types()
            if str(item.get("type") or "").strip().lower() == normalized
        ),
        None,
    )
    if meta is None:
        raise ValueError(f"datasource connector is not registered: {normalized}")
    return str(meta.get("provider_version") or "1.0.0")


def current_provider_version(provider_key: str) -> str:
    normalized = str(provider_key or "").strip().lower()
    if normalized:
        return "1"
    raise ValueError("API source provider identity is required")


def _api_binding_identity(
    binding: ApiSourceResourceBinding,
    datasource: DataSource | None = None,
) -> tuple[str | None, str | None]:
    """Return provider identity without changing legacy binding objects."""
    provider_key = str(getattr(binding, "provider_key", "") or "").strip().lower()
    provider_version = str(getattr(binding, "provider_version", "") or "").strip()
    if provider_key:
        return provider_key, provider_version or None
    connector_key = str(binding.connector_key or "").strip().lower()
    if connector_key == API_SOURCE_TYPE and datasource is not None:
        _canonical_type, canonical = normalize_api_source_identity(
            datasource.type,
            datasource.config or {},
        )
        provider_key = str(canonical.get("provider_key") or "").strip().lower()
        provider_version = str(canonical.get("provider_version") or "").strip()
        return provider_key or None, provider_version or None
    # Records written by the original API implementation used the provider as
    # connector_key.  Keep their certification context stable until migration.
    if is_api_source_type(connector_key):
        return None, None
    return connector_key or None, str(binding.connector_version or "") or None


def friendly_api_source_error(exc: BaseException) -> str:
    """把接口提供方返回的原始错误翻成人话（provider 无关）。"""
    text = str(exc)
    lowered = text.lower()
    if "worksheetid" in lowered or "430022" in lowered:
        return (
            "远端接口表不存在或已被删除（接口返回：表 ID 不存在）。"
            "请回到数据源执行「测试并发现资源」，重新绑定这张表后再认证。"
        )
    if "401" in lowered or "403" in lowered or "unauthor" in lowered or "auth_required" in lowered:
        return "访问接口失败：认证未通过，请检查该 API 数据源的凭证后重试。"
    return text


def _datasource_for_binding_identity(
    datasource: DataSource,
    binding: ApiSourceResourceBinding,
) -> bool:
    canonical_type, canonical = normalize_api_source_identity(
        datasource.type,
        datasource.config or {},
    )
    binding_type = str(binding.connector_key or "").strip().lower()
    if binding_type != canonical_type and binding_type != str(datasource.type or "").strip().lower():
        return False
    expected_provider = str(getattr(binding, "provider_key", "") or "").strip().lower()
    if expected_provider and expected_provider != str(canonical.get("provider_key") or "").strip().lower():
        return False
    return True


async def datasource_credential_version(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    connector_key: str,
    config: Mapping[str, Any],
) -> str:
    values = dict(config or {})
    secret_ref = str(values.get("secret_ref") or "").strip()
    if secret_ref:
        row = await db.scalar(select(DataSourceSecret).where(
            DataSourceSecret.project_id == int(project_id),
            DataSourceSecret.datasource_id == int(datasource_id),
            DataSourceSecret.secret_ref == secret_ref,
        ))
        if row is None:
            return "missing"
        payload = f"{int(row.id)}:{row.encrypted_payload}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    _public, inline_secrets = split_secret_config(connector_key, values)
    if not inline_secrets:
        return "none"
    payload = json.dumps(
        inline_secrets,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def build_certification_context(
    db: AsyncSession,
    *,
    datasource: DataSource,
    binding: ApiSourceResourceBinding,
    connector_version: Optional[str] = None,
    schema_fingerprint_value: Optional[str] = None,
) -> dict[str, str]:
    context: dict[str, str] = {
        "connector_key": str(binding.connector_key),
        "connector_version": str(
            connector_version or current_connector_version(binding.connector_key)
        ),
        "resource_id": str(binding.remote_resource_id),
        "schema_fingerprint": str(
            schema_fingerprint_value
            if schema_fingerprint_value is not None
            else binding.schema_fingerprint or ""
        ),
        "datasource_config_fingerprint": datasource_config_fingerprint(
            binding.connector_key,
            datasource.config or {},
        ),
        "credential_version": await datasource_credential_version(
            db,
            project_id=int(binding.project_id),
            datasource_id=int(binding.datasource_id),
            connector_key=binding.connector_key,
            config=datasource.config or {},
        ),
    }
    provider_key, provider_version = _api_binding_identity(binding, datasource)
    if provider_key and str(binding.connector_key or "").strip().lower() == API_SOURCE_TYPE:
        context["provider_key"] = provider_key
        context["provider_version"] = str(
            provider_version or current_provider_version(provider_key)
        )
    return context


def capability_certification_stale_reason(
    report: Mapping[str, Any],
    *,
    connector_key: str,
    connector_version: str,
    resource_id: str,
    schema_fingerprint: str,
    datasource_config_fingerprint: str,
    credential_version: str,
    provider_key: str | None = None,
    provider_version: str | None = None,
) -> Optional[str]:
    if not bool(dict(report or {}).get("incremental_certified")):
        return "incremental_capability_not_certified"
    certified = dict(report or {}).get("certification_context")
    if not isinstance(certified, Mapping):
        return "certification_context_missing"
    checks = [
        ("connector_key", connector_key, "connector_changed"),
        ("connector_version", connector_version, "provider_version_changed"),
        ("resource_id", resource_id, "resource_changed"),
        ("schema_fingerprint", schema_fingerprint, "schema_changed"),
        (
            "datasource_config_fingerprint",
            datasource_config_fingerprint,
            "datasource_config_changed",
        ),
        ("credential_version", credential_version, "datasource_credentials_changed"),
    ]
    if provider_key:
        checks.append(("provider_key", provider_key, "provider_changed"))
    if provider_version:
        checks.append(("provider_version", provider_version, "provider_version_changed"))
    for key, current, reason in checks:
        if str(certified.get(key) or "") != str(current or ""):
            return reason
    return None


async def binding_certification_stale_reason(
    db: AsyncSession,
    *,
    datasource: DataSource,
    binding: ApiSourceResourceBinding,
) -> Optional[str]:
    context = await build_certification_context(
        db,
        datasource=datasource,
        binding=binding,
    )
    return capability_certification_stale_reason(
        binding.capability_report or {},
        **context,
    )


async def invalidate_binding_certification(
    db: AsyncSession,
    *,
    binding: ApiSourceResourceBinding,
    reason: str,
) -> None:
    report = dict(binding.capability_report or {})
    report["incremental_certified"] = False
    report["certification_stale_reason"] = str(reason)
    binding.capability_report = report
    policies = (await db.execute(select(ApiSourceSyncPolicy).where(
        ApiSourceSyncPolicy.resource_binding_id == int(binding.id),
        ApiSourceSyncPolicy.project_id == int(binding.project_id),
    ))).scalars().all()
    for policy in policies:
        if str(policy.status or "").lower() == "enabled":
            policy.status = "blocked"
            policy.blocked_reason = f"capability_certification_stale:{reason}"


async def invalidate_datasource_certifications(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    reason: str,
) -> None:
    bindings = (await db.execute(select(ApiSourceResourceBinding).where(
        ApiSourceResourceBinding.project_id == int(project_id),
        ApiSourceResourceBinding.datasource_id == int(datasource_id),
    ))).scalars().all()
    for binding in bindings:
        await invalidate_binding_certification(db, binding=binding, reason=reason)


class ApiSourceControlService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_binding(
        self,
        *,
        project_id: int,
        datasource_id: int,
        remote_resource_id: str,
        resource_name: Optional[str] = None,
        onboarding_confirmed: bool = False,
    ) -> ApiSourceResourceBinding:
        from services.api_sources.onboarding import lock_api_source_intake

        await lock_api_source_intake(self.db, project_id)
        datasource = await self.db.scalar(select(DataSource).where(
            DataSource.id == datasource_id,
            DataSource.project_id == project_id,
        ))
        if datasource is None:
            raise LookupError("datasource was not found in this project")
        canonical_type, canonical_config = normalize_api_source_identity(
            datasource.type,
            datasource.config or {},
        )
        meta = next(
            (item for item in connector_manager.list_connector_types() if item["type"] == canonical_type),
            None,
        )
        if not meta or "discover" not in set(meta.get("capabilities") or []):
            raise ValueError("datasource connector does not support resource binding")
        runtime_config = await hydrate_datasource_config(
            self.db,
            project_id=project_id,
            connector_key=canonical_type,
            config=datasource.config,
            datasource_id=datasource.id,
        )
        if canonical_type == API_SOURCE_TYPE and not onboarding_confirmed:
            from services.api_sources.onboarding import find_api_source_overlap

            snapshot = runtime_config.get("provider_definition_snapshot")
            if snapshot:
                _, _, overlaps, _ = await find_api_source_overlap(
                    self.db, project_id, snapshot, runtime_config.get("provider_config") or {}, [remote_resource_id],
                )
                own_binding = await self.db.scalar(select(ApiSourceResourceBinding.id).where(
                    ApiSourceResourceBinding.datasource_id == datasource_id,
                    ApiSourceResourceBinding.remote_resource_id == remote_resource_id,
                )) if overlaps else None
                if own_binding is None and overlaps:
                    names = "、".join(dict.fromkeys(item["datasource_name"] for item in overlaps))
                    raise ValueError(f"该资源已在「{names}」登记。请复用已有表，或通过 API 接入草稿确认独立读取范围。")
        connector = connector_manager.get_connector(canonical_type, runtime_config)
        try:
            from services.api_sources.onboarding import OnboardingResourceError

            stage = "schema"
            try:
                schema = await connector.fetch_schema(remote_resource_id)
                if schema is None:
                    raise LookupError("remote resource schema was not found")
                stage = "sample"
                sample = await connector.preview_data(remote_resource_id, limit=30)
            except (LookupError, ValueError, RuntimeError, httpx.HTTPError) as exc:
                raise OnboardingResourceError(
                    remote_resource_id, resource_name or remote_resource_id, stage, exc,
                ) from exc
        finally:
            await connector.close()
        if schema is None:
            raise LookupError("remote resource schema was not found")
        snapshot = schema.to_record()
        sample_rows = [dict(row) for row in (getattr(sample, "rows", None) or []) if isinstance(row, Mapping)]
        # 2026-10-23：任意 API 都可能把关联/外键放在嵌套结构里（明道「关联记录」=
        # ``[{sid,name}]``）。识别时按受控样本给列补一份 value_binding（可覆盖），
        # 关系写入时再固化进规则，校验/预览/同步共用同一份取值契约。
        from services.source_value_binding import attach_value_bindings

        bound_columns = attach_value_bindings(
            list(snapshot.get("columns") or snapshot.get("fields") or []),
            sample_rows,
        )
        if snapshot.get("columns") is not None or "fields" not in snapshot:
            snapshot["columns"] = bound_columns
        if snapshot.get("fields") is not None:
            snapshot["fields"] = bound_columns
        snapshot["sample_rows"] = sample_rows
        snapshot["sample_metadata"] = {
            "row_count": len(sample_rows),
            "total_count": getattr(sample, "total_count", None),
            "has_more": bool(getattr(sample, "has_more", False)),
            "scope": "controlled_sample",
            "captured_at": utc_now().isoformat(),
        }
        provider_key = (
            str(canonical_config.get("provider_key") or "").strip().lower()
            if canonical_type == API_SOURCE_TYPE
            else None
        )
        provider_version = (
            str(
                canonical_config.get("provider_version")
                or current_provider_version(provider_key)
            )
            if provider_key
            else None
        )
        existing = await self.db.scalar(select(ApiSourceResourceBinding).where(
            ApiSourceResourceBinding.datasource_id == datasource_id,
            ApiSourceResourceBinding.remote_resource_id == remote_resource_id,
        ))
        row = existing or ApiSourceResourceBinding(
            project_id=project_id,
            datasource_id=datasource_id,
            connector_key=canonical_type,
            connector_version=current_connector_version(canonical_type),
            provider_key=provider_key,
            provider_version=provider_version,
            remote_resource_id=remote_resource_id,
            resource_name=resource_name or schema.table_comment or remote_resource_id,
        )
        previous_schema = dict(existing.schema_snapshot or {}) if existing is not None else None
        previous_fingerprint = str(existing.schema_fingerprint or "").strip() if existing is not None else None
        current_fingerprint = schema_fingerprint(snapshot)
        if existing is not None:
            await _record_api_schema_observation(
                self.db,
                binding=existing,
                previous_schema=previous_schema,
                current_schema=snapshot,
                previous_fingerprint=previous_fingerprint,
                current_fingerprint=current_fingerprint,
            )
        if existing is not None:
            row.connector_key = canonical_type
            row.connector_version = current_connector_version(canonical_type)
            row.provider_key = provider_key
            row.provider_version = provider_version
        # 导入资源定义为 pending；只有目标实例真实读取结构和样本成功后才就绪。
        row.status = "ready"
        row.schema_snapshot = snapshot
        row.schema_fingerprint = current_fingerprint
        row.capability_report = {
            "capabilities": list(meta.get("capabilities") or []),
            "incremental_certified": False,
            "delete_strategy": "identity_reconciliation",
        }
        if existing is not None:
            await invalidate_binding_certification(
                self.db,
                binding=row,
                reason="binding_schema_refreshed",
            )
        if existing is None:
            self.db.add(row)
        # API resources are online sources, but their selected Schema and a
        # bounded sample are durable project evidence. This targeted upsert
        # never removes schemas belonging to other resource bindings.
        table = await self.db.scalar(select(TableSchema).where(
            TableSchema.data_source_id == int(datasource_id),
            TableSchema.table_ref == str(remote_resource_id),
        ))
        columns = list(snapshot.get("columns") or snapshot.get("fields") or [])
        from services.api_sources.modeling_evidence import binding_keys

        declared_keys = binding_keys(snapshot, columns)
        if table is None:
            table = TableSchema(
                data_source_id=int(datasource_id),
                table_name=str(remote_resource_id),
                table_ref=str(remote_resource_id),
                table_comment=str(resource_name or snapshot.get("table_comment") or remote_resource_id),
                columns=columns,
                primary_key=declared_keys,
                foreign_keys=[],
                indexes=[],
                semantic_metadata={"source": "api_binding", "sample_scope": "controlled_sample"},
                row_count=getattr(sample, "total_count", None),
            )
            self.db.add(table)
        else:
            table.table_comment = str(resource_name or snapshot.get("table_comment") or remote_resource_id)
            table.columns = columns
            table.primary_key = declared_keys
            table.row_count = getattr(sample, "total_count", None)
            table.semantic_metadata = {
                **dict(table.semantic_metadata or {}),
                "source": "api_binding",
                "sample_scope": "controlled_sample",
            }
        sample_snapshot = SchemaSnapshot(
            data_source_id=int(datasource_id),
            resource_ref=f"api:{remote_resource_id}",
            snapshot_type="api_binding",
            snapshot_version="v1",
            fingerprint=current_fingerprint,
            source_position={"remote_resource_id": str(remote_resource_id)},
            completeness="sampled",
            status="observed",
            summary={
                "connector": "http_api",
                "resource_id": str(remote_resource_id),
                "sample_scope": "controlled_sample",
                "sample_row_count": len(sample_rows),
                "sample_total_count": getattr(sample, "total_count", None),
                "sample_has_more": bool(getattr(sample, "has_more", False)),
            },
            content={"schema": snapshot, "sample_rows": sample_rows},
        )
        self.db.add(sample_snapshot)
        table_count = int(await self.db.scalar(
            select(func.count(TableSchema.id)).where(
                TableSchema.data_source_id == int(datasource_id)
            )
        ) or 0)
        datasource.status = "connected"
        datasource.config = {
            **dict(datasource.config or {}),
            "ingestion_status": "schema_recognized",
            "recognized_table_count": table_count,
            "sample_storage": "schema_snapshot",
        }
        await self.db.flush()
        return row

    async def certify_binding(
        self,
        *,
        project_id: int,
        binding_id: int,
    ) -> ApiSourceResourceBinding:
        binding = await self.db.scalar(
            select(ApiSourceResourceBinding)
            .where(
                ApiSourceResourceBinding.id == binding_id,
                ApiSourceResourceBinding.project_id == project_id,
            )
            .with_for_update()
        )
        if binding is None:
            raise LookupError("resource binding was not found in this project")
        datasource = await self.db.scalar(select(DataSource).where(
            DataSource.id == binding.datasource_id,
            DataSource.project_id == project_id,
        ))
        if datasource is not None and not _datasource_for_binding_identity(datasource, binding):
            datasource = None
        if datasource is None:
            raise LookupError("datasource for resource binding was not found in this project")
        canonical_type, _canonical_config = normalize_api_source_identity(
            datasource.type,
            datasource.config or {},
        )
        runtime_config = await hydrate_datasource_config(
            self.db,
            project_id=project_id,
            connector_key=canonical_type,
            config=datasource.config,
            datasource_id=datasource.id,
        )
        connector = connector_manager.get_connector(canonical_type, runtime_config)
        certify = getattr(connector, "certify_capabilities", None)
        if not callable(certify):
            await connector.close()
            raise ValueError("datasource connector does not support capability certification")
        try:
            try:
                current_schema = await connector.fetch_schema(binding.remote_resource_id)
            except Exception as exc:
                if isinstance(exc, LookupError):
                    raise
                raise ValueError(friendly_api_source_error(exc)) from exc
            if current_schema is None:
                raise LookupError("remote resource schema was not found")
            current_schema_fingerprint = schema_fingerprint(current_schema.to_record())
            if current_schema_fingerprint != str(binding.schema_fingerprint or ""):
                # 2026-10-24：远端接口表结构变了（用户看不懂 fingerprint/refresh 这类术语）。
                # 认证动作本身就要求读取最新结构，这里**自动刷新绑定快照**后继续认证，
                # 不再把用户挡在「先刷新再认证」的两步操作里。
                binding = await self.create_binding(
                    project_id=project_id,
                    datasource_id=int(binding.datasource_id),
                    remote_resource_id=str(binding.remote_resource_id),
                    resource_name=binding.resource_name,
                )
                await self.db.flush()
                current_schema_fingerprint = str(binding.schema_fingerprint or "")
                if current_schema_fingerprint != schema_fingerprint(current_schema.to_record()):
                    raise ValueError(
                        "远端接口表结构刚刚发生变化，本次已自动刷新但仍不一致；请稍后重试认证。"
                    )
            report = await certify(binding.remote_resource_id)
        finally:
            await connector.close()
        if not isinstance(report, Mapping):
            raise ValueError("datasource connector returned an invalid capability report")
        connector_version = current_connector_version(canonical_type)
        context = await build_certification_context(
            self.db,
            datasource=datasource,
            binding=binding,
            connector_version=connector_version,
            schema_fingerprint_value=current_schema_fingerprint,
        )
        binding.connector_key = canonical_type
        binding.connector_version = connector_version
        provider_key, provider_version = _api_binding_identity(binding, datasource)
        if canonical_type == API_SOURCE_TYPE:
            _canonical_type, canonical_config = normalize_api_source_identity(
                datasource.type,
                datasource.config or {},
            )
            binding.provider_key = str(canonical_config.get("provider_key") or provider_key or "").strip().lower() or None
            binding.provider_version = str(
                canonical_config.get("provider_version")
                or provider_version
                or current_provider_version(binding.provider_key)
            )
        previous_report = dict(binding.capability_report or {})
        previous_report.pop("certification_stale_reason", None)
        binding.capability_report = {
            **previous_report,
            **dict(report),
            "connector_key": binding.connector_key,
            "connector_version": binding.connector_version,
            "resource_id": binding.remote_resource_id,
            "schema_fingerprint": binding.schema_fingerprint,
            "datasource_config_fingerprint": context[
                "datasource_config_fingerprint"
            ],
            "credential_version": context["credential_version"],
            "certification_context": context,
            "certified_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        if bool(binding.capability_report.get("incremental_certified")):
            policies = (await self.db.execute(select(ApiSourceSyncPolicy).where(
                ApiSourceSyncPolicy.resource_binding_id == int(binding.id),
                ApiSourceSyncPolicy.project_id == int(binding.project_id),
                ApiSourceSyncPolicy.status == "blocked",
            ))).scalars().all()
            for policy in policies:
                if _is_capability_block(policy.blocked_reason) and not policy.full_mirror:
                    policy.status = "enabled"
                    policy.blocked_reason = None
                    policy.next_run_at = calculate_next_run(
                        policy.cron_expression,
                        policy.timezone,
                        utc_now(),
                    )
        await self.db.flush()
        return binding

    async def create_policy(
        self,
        *,
        project_id: int,
        binding_ids: list[int],
        name: str,
        cron_expression: str,
        timezone: str,
        target_ids: list[int],
        namespace_id: Optional[int],
        created_by: Optional[int],
        mapping_release_candidate_id: Optional[int] = None,
        enabled: bool,
        full_mirror: bool,
    ) -> ApiSourceSyncPolicy:
        normalized_target_ids = [int(value) for value in target_ids]
        if not normalized_target_ids or any(value <= 0 for value in normalized_target_ids):
            raise ValueError("API source sync policy requires at least one publication target")
        normalized_binding_ids = list(dict.fromkeys(int(value) for value in binding_ids if int(value) > 0))
        if not normalized_binding_ids:
            raise ValueError("API source sync policy requires at least one resource binding")
        bindings = (await self.db.execute(
            select(ApiSourceResourceBinding).where(
                ApiSourceResourceBinding.id.in_(normalized_binding_ids),
                ApiSourceResourceBinding.project_id == project_id,
            )
        )).scalars().all()
        if len(bindings) != len(normalized_binding_ids):
            raise LookupError("one or more resource bindings were not found in this project")
        bindings.sort(key=lambda item: normalized_binding_ids.index(int(item.id)))
        datasource_ids = {int(item.datasource_id) for item in bindings}
        datasources = (await self.db.execute(select(DataSource).where(
            DataSource.id.in_(datasource_ids), DataSource.project_id == project_id,
        ))).scalars().all()
        datasource_by_id = {int(item.id): item for item in datasources}
        if any(int(item.datasource_id) not in datasource_by_id or not _datasource_for_binding_identity(datasource_by_id[int(item.datasource_id)], item) for item in bindings):
            raise LookupError("datasource for resource binding was not found in this project")
        if mapping_release_candidate_id is not None:
            candidate = await self.db.scalar(select(OntologyReleaseCandidate).where(
                OntologyReleaseCandidate.id == int(mapping_release_candidate_id),
                OntologyReleaseCandidate.project_id == int(project_id),
                OntologyReleaseCandidate.status.in_(("published", "superseded")),
                OntologyReleaseCandidate.published_at.is_not(None),
            ))
            if candidate is None:
                raise ValueError("策略指定的本体版本不存在、未曾发布或不属于当前项目")
        binding = bindings[0]
        next_run = calculate_next_run(cron_expression, timezone, utc_now())
        stale_reasons: list[str] = []
        for item in bindings:
            stale_reason = await binding_certification_stale_reason(
                self.db,
                datasource=datasource_by_id[int(item.datasource_id)],
                binding=item,
            )
            if stale_reason:
                stale_reasons.append(f"{item.resource_name}:{stale_reason}")
        blocked_reason = None
        status = "enabled" if enabled else "paused"
        if enabled and stale_reasons:
            status = "blocked"
            blocked_reason = "; ".join(stale_reasons)
        if full_mirror:
            status = "blocked"
            blocked_reason = "blocked_delete_capability"
        row = ApiSourceSyncPolicy(
            project_id=project_id,
            resource_binding_id=binding.id,
            resource_binding_ids=normalized_binding_ids,
            name=name,
            cron_expression=cron_expression,
            timezone=timezone,
            next_run_at=next_run,
            target_ids=normalized_target_ids,
            namespace_id=namespace_id,
            mapping_release_candidate_id=mapping_release_candidate_id,
            full_mirror=full_mirror,
            status=status,
            blocked_reason=blocked_reason,
            created_by=created_by,
        )
        self.db.add(row)
        await self.db.flush()
        self.db.add(ApiSourceCheckpoint(
            project_id=project_id,
            policy_id=row.id,
            committed_version=0,
            committed_cursor={},
        ))
        await self.db.flush()
        return row

    async def update_policy(
        self,
        *,
        project_id: int,
        policy_id: int,
        values: Mapping[str, Any],
    ) -> ApiSourceSyncPolicy:
        policy = await self.db.scalar(
            select(ApiSourceSyncPolicy)
            .where(
                ApiSourceSyncPolicy.id == policy_id,
                ApiSourceSyncPolicy.project_id == project_id,
            )
            .with_for_update()
        )
        if policy is None:
            raise LookupError("API source sync policy was not found in this project")
        old_scope = (set(policy.target_ids or []), policy.namespace_id,
                     set(policy.resource_binding_ids or [policy.resource_binding_id]))
        if "resource_binding_ids" in values and values.get("resource_binding_ids") is not None:
            normalized_binding_ids = list(dict.fromkeys(
                int(value) for value in values.get("resource_binding_ids") or []
                if int(value) > 0
            ))
            if not normalized_binding_ids:
                raise ValueError("API source sync policy requires at least one resource binding")
            candidate_bindings = (await self.db.execute(
                select(ApiSourceResourceBinding).where(
                    ApiSourceResourceBinding.id.in_(normalized_binding_ids),
                    ApiSourceResourceBinding.project_id == project_id,
                )
            )).scalars().all()
            if len(candidate_bindings) != len(normalized_binding_ids):
                raise LookupError("one or more resource bindings were not found in this project")
            candidate_bindings.sort(key=lambda item: normalized_binding_ids.index(int(item.id)))
            policy.resource_binding_ids = normalized_binding_ids
            policy.resource_binding_id = int(candidate_bindings[0].id)
        binding = await self.db.scalar(select(ApiSourceResourceBinding).where(
            ApiSourceResourceBinding.id == policy.resource_binding_id,
            ApiSourceResourceBinding.project_id == project_id,
        ))
        if binding is None:
            raise LookupError("resource binding was not found in this project")
        datasource = await self.db.scalar(select(DataSource).where(
            DataSource.id == binding.datasource_id,
            DataSource.project_id == project_id,
        ))
        if datasource is not None and not _datasource_for_binding_identity(datasource, binding):
            datasource = None
        if datasource is None:
            raise LookupError("datasource for resource binding was not found in this project")

        if "name" in values:
            name = str(values["name"] or "").strip()
            if not name:
                raise ValueError("API source sync policy name is required")
            policy.name = name
        if "cron_expression" in values:
            policy.cron_expression = str(values["cron_expression"] or "").strip()
        if "timezone" in values:
            policy.timezone = str(values["timezone"] or "").strip()
        if "target_ids" in values:
            target_ids = [int(value) for value in values["target_ids"]]
            if not target_ids or any(value <= 0 for value in target_ids):
                raise ValueError("API source sync policy requires at least one publication target")
            policy.target_ids = target_ids
        if "namespace_id" in values:
            policy.namespace_id = values["namespace_id"]
        if "mapping_release_candidate_id" in values:
            value = values["mapping_release_candidate_id"]
            candidate_id = int(value) if value is not None else None
            if candidate_id is not None:
                candidate = await self.db.scalar(select(OntologyReleaseCandidate).where(
                    OntologyReleaseCandidate.id == candidate_id,
                    OntologyReleaseCandidate.project_id == int(project_id),
                    OntologyReleaseCandidate.status.in_(("published", "superseded")),
                    OntologyReleaseCandidate.published_at.is_not(None),
                ))
                if candidate is None:
                    raise ValueError("策略指定的本体版本不存在、未曾发布或不属于当前项目")
            policy.mapping_release_candidate_id = candidate_id
        if "full_mirror" in values:
            policy.full_mirror = bool(values["full_mirror"])

        enabled = (
            bool(values["enabled"])
            if "enabled" in values
            else str(policy.status or "").lower() != "paused"
        )
        calculate_next_run(
            policy.cron_expression,
            policy.timezone,
            utc_now(),
        )
        policy_bindings = (await self.db.execute(select(ApiSourceResourceBinding).where(
            ApiSourceResourceBinding.project_id == project_id,
            ApiSourceResourceBinding.id.in_(policy.resource_binding_ids or [policy.resource_binding_id]),
        ))).scalars().all()
        if {int(item.id) for item in policy_bindings} != {int(value) for value in (policy.resource_binding_ids or [policy.resource_binding_id])}:
            raise LookupError("one or more resource bindings were not found in this project")
        stale_reasons = []
        for item in policy_bindings:
            item_source = await self.db.scalar(select(DataSource).where(
                DataSource.id == item.datasource_id, DataSource.project_id == project_id,
            ))
            if item_source is None or not _datasource_for_binding_identity(item_source, item):
                raise LookupError("datasource for resource binding was not found in this project")
            reason = await binding_certification_stale_reason(self.db, datasource=item_source, binding=item)
            if reason:
                stale_reasons.append(f"{item.resource_name}:{reason}")
        stale_reason = "; ".join(stale_reasons) or None
        policy.next_run_at = calculate_next_run(
            policy.cron_expression,
            policy.timezone,
            utc_now(),
        )
        policy.status = "enabled" if enabled else "paused"
        policy.blocked_reason = None
        if enabled and stale_reason:
            policy.status = "blocked"
            policy.blocked_reason = _capability_blocked_reason(stale_reason)
        if policy.full_mirror:
            policy.status = "blocked"
            policy.blocked_reason = "blocked_delete_capability"
        new_scope = (set(policy.target_ids or []), policy.namespace_id,
                     set(policy.resource_binding_ids or [policy.resource_binding_id]))
        if old_scope != new_scope:
            checkpoint = await self.db.scalar(select(ApiSourceCheckpoint).where(
                ApiSourceCheckpoint.policy_id == policy.id, ApiSourceCheckpoint.project_id == project_id
            ).with_for_update())
            if checkpoint:
                checkpoint.committed_version += 1
                checkpoint.committed_cursor = {}
                checkpoint.committed_batch_id = checkpoint.candidate_cursor = checkpoint.candidate_batch_id = None
                checkpoint.committed_at = None
        await self.db.flush()
        return policy

    async def commit_checkpoint(
        self,
        *,
        project_id: int,
        policy_id: int,
        expected_version: int,
        batch_id: int,
    ) -> ApiSourceCheckpoint:
        checkpoint = await self.db.scalar(
            select(ApiSourceCheckpoint)
            .where(
                ApiSourceCheckpoint.project_id == project_id,
                ApiSourceCheckpoint.policy_id == policy_id,
            )
            .with_for_update()
        )
        if checkpoint is None:
            raise LookupError("checkpoint was not found in this project")
        committed = commit_candidate_checkpoint(SourceCheckpointState(
            committed_version=checkpoint.committed_version,
            committed_cursor=dict(checkpoint.committed_cursor or {}),
            committed_batch_id=checkpoint.committed_batch_id,
            candidate_cursor=dict(checkpoint.candidate_cursor or {}) if checkpoint.candidate_cursor is not None else None,
            candidate_batch_id=checkpoint.candidate_batch_id,
        ), expected_version=expected_version, batch_id=batch_id)
        checkpoint.committed_version = committed.committed_version
        checkpoint.committed_cursor = dict(committed.committed_cursor)
        checkpoint.committed_batch_id = committed.committed_batch_id
        checkpoint.candidate_cursor = None
        checkpoint.candidate_batch_id = None
        checkpoint.committed_at = utc_now()
        await self.db.flush()
        return checkpoint


__all__ = [
    "ApiSourceControlService",
    "binding_certification_stale_reason",
    "build_certification_context",
    "capability_certification_stale_reason",
    "current_connector_version",
    "datasource_config_fingerprint",
    "datasource_credential_version",
    "invalidate_binding_certification",
    "invalidate_datasource_certifications",
    "schema_fingerprint",
]
