"""Independent data sync service."""
from __future__ import annotations

import asyncio
import base64
import hmac
import inspect
import hashlib
import json
import logging
import re
import time
import zipfile
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Literal, Mapping
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from uuid import uuid4

import httpx
from fastapi import FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .api.schemas import (
    AnalyticsSemanticPullPayload,
    AnalyticsSemanticSyncPayload,
    BaseResponse,
    M3RelationPreviewPayload,
    OnnSyncRunPayload,
    OnnSyncRowImpactPayload,
    PublishTargetPatchPayload,
    PublishTargetPayload,
    ReleaseBatchPayload,
    ReleasePreflightPayload,
    SmartQAExternalOntologySyncPayload,
    SmartqaDomainAvailablePayload,
    SmartqaDomainEnsurePayload,
    SmartqaDomainListPayload,
    TargetSyncExecutionPolicyPayload,
)
from .api.llm_structuring import build_llm_structuring_router
from .publication.work_estimate import estimate_mapping_work
from .config import settings
from .log_setup import bind_request_id, clear_request_id, setup_service_logging
from .sync_diagnostics import diagnostic_text, format_sync_exception
from .change_preview import build_change_preview, source_change_window_preview
from .database import IntegrityError
from .lifecycle import build_lifespan
from .snapshot_contract import current_context, freeze_context
from .onn_jobs import enqueue as enqueue_onn_job, worker as onn_execution_worker, assert_lease as assert_onn_lease
from .execution_api import build_router as build_execution_router
from .fact_snapshots import (
    build_router as build_lineage_router,
    get_lineage_refresh_state,
    normalize_snapshot_context,
    refresh_worker as lineage_refresh_worker,
    save_snapshot,
)
from .manual_exports.router import build_manual_export_router
from .manual_exports.service import manual_export_worker, recover_interrupted_manual_exports
from .mql_import.service import mql_import_worker, recover_interrupted_mql_imports
from .runtime_config import get_int, runtime_performance_sync_worker
from .pipeline.orchestrator import (
    PipelineQualityBlocked,
    enrich_class_progress,
    enrich_relationship_quality,
)
from .pipeline.housekeeping import (
    manual_export_storage_housekeeping_worker,
    pipeline_staging_housekeeping_worker,
)
from .pipeline.staging import PipelineStageRepository
from .persistence.runtime import postgres_db_conn, postgres_runtime
from .persistence.records import row_to_dict
from .publication.contracts import (
    bind_publication_plan_targets,
    publication_target_key,
    validate_publication_plan,
)
from .publication.context import (
    publication_classes,
    publication_namespace,
    publication_plan_from_runtime_context,
    publication_relationships,
    require_publication_ontology,
    waived_relationship_keys,
)
from .targets.m3.schema import extract_remote_m3_relation_names
from .publication.quality import (
    build_execution_skip_scope,
    build_execution_skips,
    data_sync_skip_receipts,
    dispatch_scope_skips,
    issue_skip_level,
    publication_preflight_warnings,
    require_resolved_plan_quality,
    require_target_ready,
    resolve_publication_plan_quality,
)
from .release_job_queue import ReleaseJobQueue
from .release_execution import (
    ReleaseJobLeaseLost,
    batch_failure_can_retry,
    failure_is_retryable,
    release_execution_scope,
    release_failure_facts,
)
from .failure_accounting import failure_accounting_from_records, project_failure_accounting
from .release_ai_summary import extract_ai_structuring_summary as summarize_release_ai
from .release_progress import build_stage_payload, extraction_progress, project_release_progress
from .release_pipeline import (
    cleanup_mql_export,
    collect_plan_object_ids,
    execute_publication_target,
    publication_target_run_id,
    target_plugin_registry,
)
from .release_quality import build_release_quality_summary
from .source_change_release_ack import (
    PermanentDeliveryError,
    build_source_change_release_ack_payload,
    notify_source_change_release_ack,
)
from .source_change_release_ack_outbox import (
    ACK_EVENT_TYPE,
    enqueue_source_change_release_ack,
)
from .sync_event_outbox import SyncEventOutboxPublisher
from .target_sync_execution_policy import (
    build_target_policy_read_model,
    normalize_target_sync_execution_policy,
    resolve_target_sync_execution_policy,
    target_policy_override,
    validate_target_sync_execution_policy,
)
from .pipeline.llm_structuring import build_llm_structuring_runner
from .targets.dm import test_dm_connection
from .targets.secrets import (
    configured_target_secret_fields,
    decrypt_runtime_secret,
    encrypt_runtime_secret,
    encrypt_target_auth_config,
    encrypted_release_target_snapshot,
    is_target_auth_secret_key,
    merge_target_auth_config,
    normalize_runtime_auth_config,
    redact_secret_values,
    runtime_release_target_snapshot,
)
from .targets.m3.preview import (
    build_m3_relation_match_mql,
    extract_relation_sample_from_mql,
    filter_class_fields as project_m3_preview_class_fields,
    filter_rows as project_m3_preview_rows,
    m3_relation_edge_matches_payload,
    m3_relation_endpoint_identity,
    m3_relation_namespace,
)
from .targets.m3.builtin_namespaces import (
    filter_m3_builtin_namespaces,
    is_m3_builtin_namespace,
)
from .targets.m3.client import M3Transport, is_m3_already_exists_error, is_m3_drop_refused_error
from .targets.m3.sink import M3SinkBatchError, M3SinkVerificationError
from .targets.m3.transport import (
    get_m3_json as _get_m3_json,
    is_m3_transport_error,
    m3_request,
    resolve_m3_target,
)
from .targets.m3.normalization import (
    extract_count as extract_m3_count,
    extract_count_values as extract_m3_count_values,
    extract_graph as extract_m3_graph,
    extract_namespace_name as extract_m3_namespace_name,
    extract_rows as extract_m3_rows,
    extract_total as extract_m3_total,
    normalize_class_item as normalize_m3_class_item,
)
from .targets.m3.schema import (
    build_create_namespace_mql,
    build_m3_class_fields,
    build_schema_ddl,
    m3_class_name,
    m3_edge_name,
    m3_existing_identifier,
    m3_field_name,
    m3_identifier,
    m3_object_rid,
    m3_relation_class_name,
    m3_type,
    relation_definition_base_edge_name,
    render_schema_mql,
    resolve_relation_edge_names,
)
from .targets.http import http_endpoint_candidates
from .targets.registry import save_target_plugin_state
from .targets.package_service import TargetPluginPackageService
from .targets.smartqa.client import (
    SMARTQA_BUSINESS_ACCESS_MODES,
    is_smartqa_frontend_proxy_path,
    list_smartqa_login_domains,
    normalize_smartqa_proxy_base,
    sync_jsonrule_to_smartqa,
    test_smartqa_target,
    fetch_jsonrule_with_token,
    get_smartqa_session,
    smartqa_runtime_auth,
)
from .targets.smartqa.domains import (
    ensure_smartqa_domain,
    list_smartqa_domains,
)
from .targets.smartqa.external_ontology import call_external_ontology_sync
from .targets.smartqa.jsonrule import build_jsonrule_from_snapshot
from .targets.sql.identifiers import safe_identifier
from .targets.sql.relational_jsonrule import build_relational_jsonrule
from .targets.smartqa.semantics import (
    compare_semantics_with_smartqa,
    configure_smartqa_semantic_target_loader,
    main_backend_request,
    publish_semantics_to_smartqa,
    pull_semantics_from_smartqa,
)
_LARGE_M3_PREVIEW_ROW_THRESHOLD = 100_000
M3_OBJECT_WRITE_CONCURRENCY = 8
M3_RELATION_WRITE_CONCURRENCY = 8
M3_RELATION_VERIFY_CONCURRENCY = 8
M3_PROGRESS_EMIT_EVERY_ROWS = 100
M3_RELATION_VERIFY_ATTEMPTS = 5
M3_RELATION_VERIFY_DELAYS = (1, 2, 3, 4)
PLUGIN_RUNTIME_CONTEXT_CONTRACT = "PluginRuntimeContextV2"


def _error_text(exc: BaseException) -> str:
    """Keep persisted sync failures actionable when an exception has no text."""

    message = str(exc).strip()
    return message or f"{type(exc).__name__}: 未提供错误详情"
ONN_SYNC_BACKGROUND_TASKS: set[asyncio.Task] = set()
RELEASE_CLAIM_FAILURES: set[int] = set()
RELEASE_SLOT_HEALTH: dict[str, str] = {}
M3_EXECUTION_AUDIT_STATEMENT_LIMIT = 5000
M3_STREAMING_ROW_THRESHOLD = 100_000
M3_STREAMING_MQL_BATCH_ROWS = 1_000
M3_STREAMING_WRITE_CONCURRENCY = 4
M3_STREAMING_VERIFY_SAMPLE_LIMIT = 20
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def assert_release_job_lease(
    *,
    job_id: int | None,
    batch_id: int,
    worker_id: str | None,
) -> None:
    """Reject stale workers before they mutate release state."""

    assert_onn_lease(db_conn)
    if job_id is None:
        with db_conn() as conn:
            queued_owner = conn.execute("select id from release_jobs where batch_id=?", (batch_id,)).fetchone()
        if queued_owner:
            raise ReleaseJobLeaseLost(f"批次已移交后台执行：batch_id={batch_id}")
        return
    owner = str(worker_id or "").strip()
    if not owner:
        raise ReleaseJobLeaseLost("发布任务缺少 worker lease owner")
    with db_conn() as conn:
        row = conn.execute(
            """
            select id
            from release_jobs
            where id=? and batch_id=? and status='running'
              and lease_owner=? and lease_until > now()
            """,
            (int(job_id), int(batch_id), owner),
        ).fetchone()
    if not row:
        raise ReleaseJobLeaseLost(
            f"发布任务 lease 已失效：job_id={int(job_id)}, batch_id={int(batch_id)}"
        )




def initialize_postgres_db() -> None:
    postgres_runtime().initialize()
    with postgres_db_conn() as conn:
        rows = conn.execute(
            """
            select project_id, id from publish_targets
            where is_active=1 and lower(target_type) in ('m3', 'onn')
            order by project_id asc, is_primary desc, id asc
            """
        ).fetchall()
        primary_target_by_project: dict[int, int] = {}
        for row in rows:
            project_id = int(row["project_id"])
            if project_id not in primary_target_by_project:
                primary_target_by_project[project_id] = int(row["id"])
        ts = now_iso()
        for project_id, target_id in primary_target_by_project.items():
            conn.execute(
                """
                update namespaces
                set target_id=?, updated_at=?
                where project_id=? and is_active=1 and target_id is null
                """,
                (target_id, ts, project_id),
            )


def default_m3_target_payload(project_id: int) -> dict[str, Any] | None:
    endpoint = str(settings.M3_DEFAULT_ENDPOINT or "").strip()
    if not endpoint:
        return None
    auth_config = {
        "company": settings.M3_DEFAULT_COMPANY or "",
        "username": settings.M3_DEFAULT_USERNAME or "",
        "password": settings.M3_DEFAULT_PASSWORD or "",
    }
    return {
        "project_id": project_id,
        "target_key": "primary_m3",
        "name": "默认 M3 / ONN 目标",
        "target_type": "m3",
        "endpoint": endpoint,
        "auth_type": "basic",
        "auth_config": auth_config,
        "config": {"company": settings.M3_DEFAULT_COMPANY or ""},
        "is_primary": True,
        "is_active": True,
    }


def ensure_project_default_m3_target(project_id: int) -> None:
    payload = default_m3_target_payload(project_id)
    if not payload:
        return
    with db_conn() as conn:
        existing = conn.execute(
            """
            select id from publish_targets
            where project_id=? and is_active=1 and lower(target_type) in ('m3', 'onn')
            limit 1
            """,
            (project_id,),
        ).fetchone()
        if existing:
            return
        ts = now_iso()
        conn.execute(
            """
            insert into publish_targets
            (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                project_id,
                payload["target_key"],
                payload["name"],
                payload["target_type"],
                payload["endpoint"],
                payload["auth_type"],
                json.dumps(encrypt_target_auth_config(payload["auth_config"]), ensure_ascii=False),
                json.dumps(payload["config"], ensure_ascii=False),
                1,
                1,
                ts,
                ts,
            ),
        )


# Preserve the existing synchronous database contract while PostgreSQL owns persistence.
db_conn = postgres_db_conn
init_db = initialize_postgres_db


_BUILTIN_TARGET_SYNC_CAPABILITIES: dict[str, dict[str, Any]] = {
    "m3": {
        "incremental": True,
        "upsert": True,
        "delete": True,
        "tombstone": False,
        "ddl": "review",
        "idempotency": True,
        "checkpoint": True,
        "transactions": False,
        "max_parallelism": settings.M3_WRITE_MAX_CONCURRENCY,
        "max_batch_size": settings.M3_WRITE_MAX_BATCH_ROWS,
    },
    "smart_qa": {
        "incremental": True,
        "upsert": True,
        "delete": False,
        "tombstone": False,
        "ddl": "none",
        "idempotency": True,
        "checkpoint": True,
        "transactions": False,
        "max_parallelism": 1,
        "max_batch_size": 50_000,
    },
    "mql": {
        "incremental": False,
        "upsert": False,
        "delete": False,
        "tombstone": False,
        "ddl": "none",
        "idempotency": True,
        "checkpoint": True,
        "transactions": False,
        "max_parallelism": 1,
        "max_batch_size": 50_000,
    },
}


def target_sync_execution_capabilities(target_type: str) -> dict[str, Any]:
    """Return the capability source used to validate one target policy."""

    normalized = str(target_type or "").strip().lower()
    if normalized == "onn":
        normalized = "m3"
    if normalized == "smartqa":
        normalized = "smart_qa"
    plugin = target_plugin_registry.get(normalized)
    if plugin is not None:
        return dict(target_plugin_registry.capabilities(normalized) or {})
    return dict(_BUILTIN_TARGET_SYNC_CAPABILITIES.get(normalized) or {})


# 目标类型历史别名：早期版本用 `dameng` 指达梦，插件注册表里只注册 `dm`
# （平台侧同口径映射见 backend/services/source_capabilities.py）。
_TARGET_TYPE_ALIASES = {"dameng": "dm"}


def normalize_target_type_alias(target_type: str) -> str:
    normalized = str(target_type or "").strip().lower()
    return _TARGET_TYPE_ALIASES.get(normalized, normalized)


def is_database_target_type(target_type: str) -> bool:
    """Use target-plugin metadata as the database-target fact source."""
    normalized = normalize_target_type_alias(target_type)
    return target_plugin_registry.is_database_target(normalized)


def is_native_target_project(project_id: int) -> bool:
    """The approved Gewu project may only use the OntoPlato native instance boundary."""
    configured = int(getattr(settings, "GEWU_NATIVE_PROJECT_ID", 0) or 0)
    return configured > 0 and int(project_id) == configured


def target_sync_execution_policy_read_model(target: Mapping[str, Any]) -> dict[str, Any]:
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    return build_target_policy_read_model(
        config,
        target_sync_execution_capabilities(str(target.get("target_type") or "")),
    )


def normalize_target_sync_execution_policy_config(
    target_type: str,
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    """Canonicalize the persisted override and reject unsupported settings."""

    normalized_config = dict(config or {})
    override = target_policy_override(normalized_config)
    if override is None:
        return normalized_config
    try:
        result = validate_target_sync_execution_policy(
            override,
            target_sync_execution_capabilities(target_type),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_target_sync_execution_policy",
                "message": str(exc),
            },
        ) from exc
    if not result["allowed"]:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "target_policy_capability_blocked",
                "message": "目标系统不支持当前同步策略",
                "missing_capabilities": result["missing_capabilities"],
                "policy": result["policy"],
            },
        )
    normalized_config["sync_execution_policy"] = result["policy"]
    return normalized_config


def release_target_snapshot_with_sync_execution_policy(
    target: Mapping[str, Any],
    project_policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Pin the effective target policy alongside one immutable target snapshot."""

    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    snapshot = {
        "id": target.get("id"),
        "name": target.get("name") or target.get("target_name") or target.get("display_name") or "主服务目标",
        "target_type": target.get("target_type") or target.get("type") or "m3",
        "target_key": target.get("target_key"),
        "endpoint": target.get("endpoint"),
        "auth_type": target.get("auth_type"),
        "auth_config": target.get("auth_config") or {},
        "config": dict(config),
    }
    if snapshot["target_type"] == "platform":
        from .targets.plugins.platform.sink import target_identity
        target_identity(target)
        snapshot.update(project_id=target["project_id"], is_active=True, is_primary=False)
    if project_policy is None:
        return encrypted_release_target_snapshot(snapshot)

    target_policy = target_policy_override(config) or dict(project_policy)
    try:
        resolved = resolve_target_sync_execution_policy(project_policy, target_policy)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_target_sync_execution_policy",
                "message": str(exc),
                "target_id": target.get("id"),
            },
        ) from exc
    if not resolved["allowed"]:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "target_policy_not_restrictive",
                "message": "目标级同步策略不能放宽项目级策略",
                "target_id": target.get("id"),
                "target_key": target.get("target_key"),
                "violations": resolved["violations"],
                "effective_policy": resolved["policy"],
            },
        )
    effective = validate_target_sync_execution_policy(
        resolved["policy"],
        target_sync_execution_capabilities(str(snapshot["target_type"] or "")),
    )
    if not effective["allowed"]:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "target_policy_capability_blocked",
                "message": "目标系统不支持当前同步策略",
                "target_id": target.get("id"),
                "target_key": target.get("target_key"),
                "missing_capabilities": effective["missing_capabilities"],
                "policy": effective["policy"],
            },
        )
    snapshot_config = dict(snapshot["config"])
    snapshot_config["sync_execution_policy"] = effective["policy"]
    snapshot["config"] = snapshot_config
    snapshot["sync_execution_policy"] = {
        "contract": effective["contract"],
        "configured": target_policy_override(config) is not None,
        "allowed": True,
        "capabilities": target_sync_execution_capabilities(str(snapshot["target_type"] or "")),
        "policy": effective["policy"],
        "policy_revision": effective["policy_revision"],
        "project_policy_revision": resolved["project_policy_revision"],
        "target_policy_revision": resolved["target_policy_revision"],
    }
    return encrypted_release_target_snapshot(snapshot)


def target_sync_execution_skip_reason(
    target: Mapping[str, Any],
    project_policy: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Return why a target must not enter this automatic release batch."""

    if project_policy is None:
        return None
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    try:
        target_policy, _revision = normalize_target_sync_execution_policy(
            target_policy_override(config) or project_policy
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_target_sync_execution_policy",
                "message": str(exc),
                "target_id": target.get("id"),
            },
        ) from exc
    detail = {
        "target_id": target.get("id"),
        "target_key": target.get("target_key"),
        "target_trigger": target_policy["trigger"],
        "project_trigger": project_policy["trigger"],
    }
    if not project_policy["enabled"]:
        return {**detail, "reason_code": "project_sync_disabled"}
    if not target_policy["enabled"]:
        return {**detail, "reason_code": "target_sync_disabled"}
    project_trigger = project_policy["trigger"]
    if project_trigger in {"on_change_approved", "scheduled"} and target_policy["trigger"] != project_trigger:
        return {**detail, "reason_code": "target_trigger_not_eligible"}
    return None


def release_batch_retry_policy(targets: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Fold pinned target policies into one conservative queue retry policy."""

    policies: list[dict[str, Any]] = []
    for target in targets:
        config = target.get("config") if isinstance(target.get("config"), dict) else {}
        raw = target_policy_override(config)
        if raw is None:
            continue
        policy, _revision = normalize_target_sync_execution_policy(raw)
        if policy["enabled"]:
            policies.append(policy)
    if not policies:
        return {
            "max_attempts": 3,
            "backoff_seconds": 10,
            "partial_failure": "pause_and_review",
        }
    return {
        "max_attempts": min(int(item["retry"]["max_attempts"]) for item in policies),
        "backoff_seconds": max(int(item["retry"]["backoff_seconds"]) for item in policies),
        "partial_failure": (
            "pause_and_review"
            if any(item["partial_failure"] == "pause_and_review" for item in policies)
            else "retry"
        ),
    }


def public_target_dict(row: Any) -> Dict[str, Any]:
    data = row_to_dict(row)
    from .targets.destination import digest, physical_location
    location = physical_location(runtime_release_target_snapshot(data))
    if location:
        data["destination_fingerprint"] = digest(location)
    data["configured_secret_fields"] = configured_target_secret_fields(data)
    data["auth_config"] = redact_secret_values(
        data.get("auth_config") if isinstance(data.get("auth_config"), dict) else {}
    )
    data["config"] = redact_secret_values(
        data.get("config") if isinstance(data.get("config"), dict) else {}
    )
    data["sync_execution_policy"] = target_sync_execution_policy_read_model(data)
    return data


def public_release_batch_dict(row: Any) -> Dict[str, Any]:
    data = row_to_dict(row)
    data["batch_progress_percent"] = data.get("progress_percent")
    target_summary = data.get("target_summary") if isinstance(data.get("target_summary"), list) else []
    data["target_summary"] = [
        public_target_dict(item)
        for item in target_summary
        if isinstance(item, dict)
    ]
    # 2026-10-24：记录来源（同步数据列表要能区分 API 数据源 / 一键同步 / 定时 / 其他）。
    scope_config = data.get("scope_config")
    if isinstance(scope_config, str):
        try:
            scope_config = json.loads(scope_config)
        except Exception:
            scope_config = {}
    scope_config = scope_config if isinstance(scope_config, dict) else {}
    if isinstance(scope_config.get("api_source_sync"), dict):
        channel = "api_source"
    elif str(scope_config.get("run_mode") or "").strip().lower() == "one_click":
        channel = "one_click"
    elif str(data.get("source_type") or "").strip().lower() == "jsonrule_sync":
        channel = "jsonrule"
    elif str(scope_config.get("trigger") or "").strip().lower() in {"schedule", "scheduled"}:
        channel = "scheduled"
    else:
        channel = "manual"
    data["sync_channel"] = channel
    from .release_source_summary import release_source_tables
    data["source_tables"] = release_source_tables(scope_config)
    return redact_secret_values(data)


def public_release_task_dict(row: Any) -> Dict[str, Any]:
    return redact_secret_values(row_to_dict(row))


def compact_release_execution_summary(value: Any) -> Any:
    """Keep display counts while dropping duplicated large execution records.

    ``runtime_summary.records`` and ``results.summary.records`` contain the same
    statement/relation-quality inventory. A full 5M-row sync can make the detail
    response tens of MB, which is unnecessary for the detail page and causes
    browser/API timeouts after completion.
    """
    if not isinstance(value, dict):
        return value
    summary = dict(value)
    records = summary.get("records")
    if isinstance(records, dict):
        records = {**records, **failure_accounting_from_records(records)}
        if progress := extraction_progress(records.get("llm_structuring")):
            summary.setdefault("ai_structuring", progress)
        summary["record_counts"] = {
            key: records.get(key)
            for key in (
                "objects_written",
                "relations_written",
                "failure_count",
                "failed_row_count",
                "schema_operation_error_count",
                "skipped_row_count",
            )
            if records.get(key) is not None
        }
        summary.pop("records", None)
        for key in ("partial_commit", "write_outcome", "counts_scope", "write_accounting_complete", "failure"):
            if key in records:
                summary[key] = records[key]
    return summary


def runtime_target_dict(row: Any) -> Dict[str, Any]:
    data = row_to_dict(row)
    data["auth_config"] = normalize_runtime_auth_config(data.get("auth_config") or {})
    data["config"] = normalize_runtime_auth_config(data.get("config") or {})
    data["sync_execution_policy"] = target_sync_execution_policy_read_model(data)
    return data


def make_default_rule(project_id: int, target: str, scenario: str) -> Dict[str, Any]:
    return {
        "rule_id": f"{target}_{scenario}_sync",
        "contract": "sync.rule.v1",
        "target": target,
        "scenario": scenario,
        "input_requirements": {
            "ontology_snapshot": scenario in {"ontology", "full"},
            "mapping_snapshot": scenario in {"data", "full"},
            "datasource_refs": scenario in {"data", "full"},
            "namespace": True,
        },
        "validation": {"require_namespace": True, "require_primary_key": True, "require_identity_rule": True},
        "project_id": project_id,
        "artifact_plan": [
            {"key": "rule_contract", "type": "json", "filename": f"{target}-{scenario}-rule.json"},
            {"key": "sync_payload", "type": "json", "filename": f"{target}-{scenario}-payload.json"},
        ],
        "stages": [
            {"key": "prepare", "label": "准备同步规则"},
            {"key": "build_payload", "label": "构建同步内容"},
            {"key": "write_artifacts", "label": "写入同步产物"},
            {"key": "write_objects", "label": "写入对象数据"},
            {"key": "write_relations", "label": "写入关系数据"},
            {"key": "verify_complete", "label": "校验并完成"},
        ],
    }


def append_log(conn: Any, batch_id: int, level: str, message: str, payload: Dict[str, Any] | None = None) -> None:
    conn.execute(
        "insert into release_logs (batch_id,level,message,payload,created_at) values (?,?,?,?,?)",
        (batch_id, level, message, json.dumps(payload or {}, ensure_ascii=False), now_iso()),
    )


def public_release_log(row):
    data = redact_secret_values(row_to_dict(row))
    message = data.get("message") or ""
    # Older persisted accounting events used a null confirmed count. Project the
    # old wording on read, including the lightweight feed without a payload.
    if message.startswith("目标 ") and "，目标已同步 未知，写入失败 " in message:
        reason = "历史记录未保存该类的目标写入回执"
        data["message"] = message.replace("，目标已同步 未知，写入失败 ", "，目标已同步 0，写入失败 ", 1) + "。" + reason
        payload = _decode_json_object(data.get("payload"))
        if payload.get("event") == "target_class_accounting" and payload.get("synced") is None:
            data["payload"] = {**payload, "synced": 0, "reason": reason}
    return data


def append_target_accounting(conn, batch_id, target, result, *, error_message=None):
    run_id = result.get("run_id")
    scope = {"run_id": run_id, "target_id": target.get("id")}
    prefix = f"目标 {target.get('id')} / 运行 {run_id}"

    def count(value):
        return "未知" if value is None else str(value)

    tables_by_class = {}
    for row in result.get("scan_reports") or []:
        for key in row.get("classes") or []:
            tables_by_class.setdefault(key, set()).add(str(row.get("table") or row["scan_id"]))
        append_log(conn, batch_id, "INFO",
                   f"{prefix} / 源表 {row['table']} / 扫描 {row['scan_id']}："
                   f"预估 {count(row['planned'])} 行，实际处理 {count(row['processed'])} 行。"
                   + ("对象去向：" + "、".join(row["classes"]) if row.get("classes")
                      else "本次扫描未登记直接输出对象"),
                   {"event": "source_table_accounting", **scope, **row})
    receipts = result.get("record_receipts") or {}
    if error_message or result.get("write_outcome") == "commit_unknown":
        reason = diagnostic_text(error_message or "目标未返回提交确认").strip().split("\n", 1)[0]
        if result.get("write_outcome") == "commit_unknown":
            reason += "（提交结果待核对）"
        objects = int(result.get("objects_written") or 0)
        relations = int(result.get("relations_written") or 0)
        append_log(conn, batch_id, "ERROR", f"{prefix}：已确认写入 {objects} 个对象、{relations} 个关系。{reason}",
                   {"event": "target_write_error", **scope, "objects_written": objects,
                    "relations_written": relations, "reason": reason, "write_outcome": result.get("write_outcome")})
    failure_reasons = {}
    for sample in [*(result.get("failures") or []), *(result.get("skipped_row_samples") or [])]:
        if not isinstance(sample, dict) or sample.get("code") != "target_write_error":
            continue
        detail = _decode_json_object(sample.get("details"))
        kind = detail.get("record_kind")
        key = detail.get("class_name" if kind == "object" else "relationship_key")
        if key and sample.get("message") and kind in {"object", "relation"}:
            failure_reasons.setdefault((kind + "s", key), diagnostic_text(sample["message"], limit=800))
    conflicts = (result.get("quality_filter") or {}).get("excluded_by_entity") or {}
    for kind, rows in receipts.items():
        unit = "对象" if kind == "objects" else "关系"
        for row in rows:
            tables = sorted(tables_by_class.get(row["key"], ())) if kind == "objects" else []
            origin = f" / 源表 {', '.join(tables)}" if tables else ""
            synced = int(row.get("synced") or 0)
            level = "INFO"
            notes = []
            if row.get("failed"):
                level = "WARN"
                notes.append(failure_reasons.get((kind, row["key"]), "目标跳过了写入，详见该运行的问题清单"))
            if kind == "objects" and conflicts.get(row["key"]):
                notes.append(f"身份冲突跳过 {conflicts[row['key']]} 个对象")
            if row.get("receipt_note"):
                notes.append(row["receipt_note"])
            if not notes and not synced:
                if error_message:
                    notes.append("运行中断，详见该目标的执行错误")
                elif row.get("total") == 0:
                    notes.append("没有待写数据")
                else:
                    level = "WARN"
                    notes.append("未收到该类的目标写入回执")
            if len(tables) > 1:
                notes.append("多来源共同写入该对象，已同步数为对象合计")
            reason = "；".join(notes)
            if reason:
                row["receipt_note"] = reason  # Persist the same explanation in the final per-class snapshot.
            append_log(conn, batch_id, level,
                       f"{prefix}{origin} / {unit} {row['label']} ({row['key']})："
                       f"待写总数 {count(row['total'])}，已处理 {count(row['processed'])}，"
                       f"目标已同步 {synced}，写入失败 {count(row['failed'])}" + (f"。{reason}" if reason else ""),
                       {"event": "target_class_accounting", **scope, "kind": kind, "source_tables": tables,
                        **row, "synced": synced, "reason": reason})
    if not run_id or not (result.get("quality_filter") or {}).get("excluded_object_count"):
        return
    # Window counts cover every identity; only the diagnostic examples are bounded.
    groups = conn.execute("""
        select * from (select table_name, class_name, object_id, conflict_fields, first_row_index,
            last_row_index, count(*) over (partition by table_name,class_name) as conflicts,
            row_number() over (partition by table_name,class_name order by object_id) as rank
            from pipeline_conflict_details where run_id=?) d where rank<=3
            order by table_name,class_name,rank
    """, (run_id,)).fetchall()
    grouped = {}
    for row in groups:
        grouped.setdefault((row["table_name"], row["class_name"]), []).append(dict(row))
    for (table, entity), examples in grouped.items():
        text = "、".join(f"{r['object_id']}（冲突字段 {', '.join(r['conflict_fields'])}，"
                        f"源行索引 {r['first_row_index']} 至 {r['last_row_index']}）" for r in examples)
        append_log(conn, batch_id, "WARN", f"{prefix} / 源表 {table} / 对象 {entity}："
                   f"身份冲突跳过 {examples[0]['conflicts']} 个对象，示例 {text}",
                   {"event": "table_identity_conflicts", **scope, "table": table, "class_name": entity,
                    "count": examples[0]["conflicts"], "examples": examples})


def append_quality_filter_log(
    conn: Any,
    *,
    batch_id: int,
    target_type: str,
    quality_filter: Dict[str, Any] | None,
) -> None:
    """Persist exactly which identities were skipped by the conflict policy.

    A completion summary alone is insufficient for field diagnosis: operators
    need the entity, stable object ID, source table, conflicting fields and
    source row range from the durable batch log.
    """

    summary = quality_filter if isinstance(quality_filter, dict) else {}
    object_count = int(summary.get("excluded_object_count") or 0)
    relation_count = int(summary.get("excluded_relation_count") or 0)
    if object_count <= 0 and relation_count <= 0:
        return
    details = list(summary.get("excluded_objects") or [])
    examples = []
    for item in details[:5]:
        if not isinstance(item, dict):
            continue
        object_id = str(item.get("object_id") or "").strip()
        conflict_fields = ",".join(str(value) for value in item.get("conflict_fields") or [])
        examples.append(
            f"{object_id}（{conflict_fields}）" if conflict_fields else object_id
        )
    example_text = f"；示例：{'、'.join(examples)}" if examples else ""
    append_log(
        conn,
        batch_id,
        "WARN",
        (
            f"身份冲突跳过：{object_count} 个对象、{relation_count} 条关联关系未写入目标"
            f"{example_text}；批次详情 → 查看冲突对象（日志样例 {len(details)}/{object_count}）"
        ),
        {
            "event": "identity_conflict_skipped",
            "target_type": target_type,
            "excluded_object_count": object_count,
            "excluded_relation_count": relation_count,
            "excluded_by_entity": summary.get("excluded_by_entity") or {},
            "excluded_objects": list(summary.get("excluded_objects") or []),
            "excluded_objects_truncated": bool(summary.get("excluded_objects_truncated")),
            "message": summary.get("message"),
        },
    )


def create_artifact(
    conn: Any,
    *,
    batch_id: int,
    artifact_type: str,
    artifact_key: str,
    content: Dict[str, Any] | str,
    metadata: Dict[str, Any] | None = None,
) -> int:
    cursor = conn.execute(
        """
        insert into release_artifacts
        (batch_id,artifact_type,artifact_key,artifact_version,content,artifact_metadata,created_at)
        values (?,?,?,?,?,?,?)
        """,
        (
            batch_id,
            artifact_type,
            artifact_key,
            "v1",
            content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2),
            json.dumps(metadata or {}, ensure_ascii=False),
            now_iso(),
        ),
    )
    return int(cursor.lastrowid)


def release_artifact_ref(row: Any | dict[str, Any]) -> dict[str, Any]:
    artifact = row_to_dict(row)
    metadata = redact_secret_values(artifact.get("artifact_metadata") or {})
    content = artifact.get("content")
    if isinstance(content, (dict, list)):
        content_size = len(json.dumps(content, ensure_ascii=False))
    elif content is None:
        content_size = 0
    else:
        content_size = len(str(content))
    artifact.pop("content", None)
    artifact["artifact_metadata"] = metadata
    artifact["filename"] = metadata.get("filename") or artifact.get("artifact_key") or f"artifact-{artifact.get('id')}.json"
    artifact["content_size"] = content_size
    if artifact.get("id") is None:
        artifact["virtual"] = True
        if content is not None:
            artifact["inline_content"] = content
    return artifact


def load_publication_plan(
    batch_id: int,
    fallback: dict[str, Any] | None = None,
    *,
    require_published_candidate: bool = False,
    deep_copy: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Read a pinned batch plan.

    The artifact was fully validated when pinned; the hot execution path
    re-validates without a full-document deepcopy (``deep_copy=False``).
    ``require_published_candidate`` additionally enforces the frozen release
    candidate binding.  With ``strict=True`` validation errors propagate
    instead of degrading into the fallback value.
    """
    with db_conn() as conn:
        row = conn.execute(
            """
            select content from release_artifacts
            where batch_id=? and artifact_type='publication_plan_snapshot'
            order by id desc
            limit 1
            """,
            (batch_id,),
        ).fetchone()
    if not row:
        return dict(fallback or {})
    content = row["content"]
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except json.JSONDecodeError:
            return dict(fallback or {})
    if not isinstance(content, dict):
        return dict(fallback or {})
    try:
        return validate_publication_plan(
            content,
            require_published_candidate=require_published_candidate,
            deep_copy=deep_copy,
        )
    except (TypeError, ValueError):
        if strict:
            raise
        return dict(fallback or {})


def _decode_json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return dict(decoded) if isinstance(decoded, dict) else {}
    return {}


def _publication_plan_from_input(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "publication_plan_missing",
                "stage": "release_preflight",
                "message": "主服务未返回可执行的 publication_plan。",
                "retryable": True,
            },
        )
    try:
        if value.get("contract") == PLUGIN_RUNTIME_CONTEXT_CONTRACT:
            return publication_plan_from_runtime_context(value)
        return validate_publication_plan(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "publication_plan_invalid",
                "stage": "release_preflight",
                "message": str(exc),
                "retryable": True,
            },
        ) from exc


def pin_publication_plan(
    batch_id: int,
    value: dict[str, Any],
    *,
    replace_existing: bool = False,
) -> dict[str, Any]:
    plan = _publication_plan_from_input(value)
    with db_conn() as conn:
        batch = conn.execute(
            "select id from release_batches where id=? for update",
            (batch_id,),
        ).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        existing = conn.execute(
            """
            select id,content from release_artifacts
            where batch_id=? and artifact_type='publication_plan_snapshot'
            order by id desc limit 1
            """,
            (batch_id,),
        ).fetchone()
        if existing:
            content = existing["content"]
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except json.JSONDecodeError:
                    content = {}
            existing_plan = validate_publication_plan(content)
            if existing_plan.get("plan_checksum") != plan.get("plan_checksum"):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "code": "publication_plan_already_pinned",
                        "stage": "release_preflight",
                        "message": "同步批次已固定其他 publication plan，不能被工作稿或重试覆盖。",
                        "pinned_plan_checksum": existing_plan.get("plan_checksum"),
                        "requested_plan_checksum": plan.get("plan_checksum"),
                        "retryable": False,
                    },
                )
            return existing_plan
        create_artifact(
            conn,
            batch_id=batch_id,
            artifact_type="publication_plan_snapshot",
            artifact_key=str(plan.get("plan_id") or f"publication-plan-{batch_id}"),
            content=plan,
            metadata={
                "plan_id": plan.get("plan_id"),
                "plan_checksum": plan.get("plan_checksum"),
                "contract": plan.get("contract"),
            },
        )
        conn.execute(
            "update release_batches set plan_id=?, plan_checksum=?, updated_at=? where id=?",
            (plan.get("plan_id"), plan.get("plan_checksum"), now_iso(), batch_id),
        )
    return plan


def require_batch_targets_ready(
    plan: dict[str, Any],
    targets: list[dict[str, Any]],
) -> None:
    if not isinstance(targets, list) or not targets:
        raise HTTPException(status_code=409, detail="同步批次没有可执行目标")
    for target in targets:
        require_target_ready(plan, publication_target_key(target))


def _isolated_space_name(target, generation, current_space):
    from app.targets.destination import digest, physical_location
    if current_space == generation:
        return "dg_rebuild_" + digest([generation, physical_location(target, current_space)])[:18]
    return generation


def _rebuild_action(error, target, plan):
    return {"code": "postgresql_rebuild_target_required" if target["target_type"] == "postgresql" else "isolated_target_required",
            "target_id": target["id"], "target_type": target["target_type"],
            "schema": _isolated_space_name(target, error.generation, error.current_space),
            "current_space": error.current_space, "conflicting_names": error.collisions,
            "release_candidate_id": (plan.get("ontology") or {}).get("release_candidate_id") or
                                    (plan.get("version_binding") or {}).get("release_candidate_id"),
            "required_action": "prepare_rebuild_target", "message": str(error), "retryable": False}


def scoped_plan_quality(plan, scope, *, materializes_data=True, identity_conflict_policy="block"):
    waived = _waived_governance_issues_from_plan(plan)
    handling = {str(item.get("code")): "skip" for item in waived if issue_skip_level(str(item.get("code")))}
    handling.update(scope.get("issue_handling") or {})
    result = resolve_publication_plan_quality(plan, sync_scope=scope, issue_handling=handling,
        materializes_data=materializes_data, identity_conflict_policy=identity_conflict_policy)
    if materializes_data:
        waived_skips, _ = build_execution_skips(waived, handling)
        skips = [*(result.get("execution_skips") or []), *dispatch_scope_skips(plan, waived_skips, scope),
                 *_waived_token_execution_skips(plan, scope)]
        result["execution_skips"] = skips
        result["skip_scope"] = build_execution_skip_scope(skips)
    return result


async def preflight_destination(project_id, plan, target, scope, skip_scope, *, namespace=None):
    from app.identity_rebuild import assess_destination, FullScopeRequired, IsolatedTargetRequired, TargetInspectionUnavailable

    try:
        return await assess_destination(db_conn, project_id, plan, target, scope, namespace=namespace,
                                        skips=skip_scope, check_required_fields=True)
    except IsolatedTargetRequired as exc:
        raise HTTPException(409, detail=_rebuild_action(exc, target, plan)) from exc
    except TargetInspectionUnavailable as exc:
        raise HTTPException(503, detail={"code": "target_catalog_unavailable", "target_id": target.get("id"),
            "required_action": "check_target_connection", "message": str(exc), "retryable": True}) from exc
    except FullScopeRequired as exc:
        raise HTTPException(409, detail={"code": exc.code, "target_id": target.get("id"),
            "required_action": exc.action, "message": str(exc), "retryable": False,
            **({"missing_structure": exc.missing_structure} if exc.missing_structure else {}),
            **({"fields": exc.fields} if hasattr(exc, "fields") else {})}) from exc


async def verify_batch_destinations(project_id, plan, targets, scope=None):
    require_batch_targets_ready(plan, targets)
    scope = scope or {}
    resolution = scoped_plan_quality(plan, scope, materializes_data=scope.get("write_data") is not False,
                                     identity_conflict_policy=scope.get("identity_conflict_policy") or "block")
    require_resolved_plan_quality(resolution, "release_batch_preflight")
    for frozen in targets:
        target = runtime_release_target_snapshot(frozen)
        try:
            await preflight_destination(project_id, plan, target, scope, resolution["skip_scope"])
        except ValueError as exc:
            raise HTTPException(409, detail={"code": "target_initialization_required",
                "target_id": target.get("id"), "message": str(exc), "retryable": False}) from exc


def merge_sink_relation_readback(
    verification: dict[str, Any],
    sink_result: Any,
) -> dict[str, Any]:
    """把 sink 的真实关系回读明细并入 verification（成功路径也要落）。

    此前成功路径的 verification 只保留 ``{"verified": true, "mode":
    "publication_pipeline"}`` 初值：`verified=true` 只表示发布管道跑完，**不代表
    关系回读校验跑过并通过**——一条都没采样时同样是 true，形成审计盲点。
    这里额外落 ``relation_readback``：``checked=0`` 表示没采样到关系类型，
    此时 `verified` 是空真，不能当作「已核验」。
    """

    if isinstance(sink_result, dict) and "verification_scope" in sink_result:
        verification.update({
            "verified": bool(sink_result.get("verified")),
            "write_completed": bool(sink_result.get("write_completed")),
            "verification_scope": sink_result["verification_scope"],
        })
    rebuild_readback = sink_result.get('identity_rebuild_readback') if isinstance(sink_result, dict) else None
    if isinstance(rebuild_readback, dict):
        verification['identity_rebuild_readback'] = rebuild_readback
    relation_verification = (
        sink_result.get("relation_verification")
        if isinstance(sink_result, dict)
        else None
    )
    if not isinstance(relation_verification, dict) or not relation_verification:
        return verification
    try:
        checked = int(relation_verification.get("checked") or 0)
        matched = int(relation_verification.get("matched") or 0)
        unmatched = int(relation_verification.get("unmatched") or 0)
    except (TypeError, ValueError):
        checked = matched = unmatched = 0
    verification["relation_verification"] = dict(relation_verification)
    verification["relation_readback"] = {
        "verified": bool(relation_verification.get("verified")),
        "mode": str(relation_verification.get("mode") or ""),
        "checked": checked,
        "matched": matched,
        "unmatched": unmatched,
        "sampled": checked > 0,
    }
    return verification


def write_concurrency_info() -> dict[str, Any]:
    """返回当前生效的写入并发配置，供前端展示。"""
    return {
        "max_concurrency": get_int("m3_write_max_concurrency"),
        "max_inflight_rows": get_int("m3_write_max_inflight_rows"),
        "batch_rows": max(1, int(getattr(settings, "M3_WRITE_BATCH_ROWS", 100) or 100)),
        "config_path": "系统设置 → 性能调度",
    }


def committed_write_counts(batch_id: int) -> dict[str, int]:
    """读目标写入检查点，算出这个批次实际已提交的对象/关系数。

    取消与失败批次不写 release_results，`summarize_write_records` 会得到 0；
    边读边写下目标可能已经写进去几万行，页面却显示「没有写入」——这是静默的
    半截状态。以 pipeline_sink_checkpoints 为准兜底。
    """
    with db_conn() as conn:
        rows = conn.execute(
            """select c.record_kind,c.succeeded_rows,c.failed_rows
               from pipeline_sink_checkpoints c join pipeline_runs r on r.run_id=c.run_id
               where r.release_batch_id=?""", (int(batch_id),)
        ).fetchall()
    objects = relations = failed = 0
    for row in rows:
        if ":" in row["record_kind"]:
            continue  # scoped receipts are included in the aggregate
        succeeded = int(row["succeeded_rows"] or 0)
        if row["record_kind"] in {"object", "objects_delta", "closed_object"}:
            objects += succeeded
        elif row["record_kind"] in {"relation", "closed_relation"}:
            relations += succeeded
        failed += int(row["failed_rows"] or 0)
    if not (objects or relations):
        return {}
    return {
        "object_write_total": objects,
        "relation_write_total": relations,
        "total_written": objects + relations,
        "failed_row_count": failed,
        "partial_commit": True,
        "write_outcome": "partially_committed",
        "counts_scope": "confirmed",
    }


def needs_new_source_plan(task: dict) -> bool:
    runtime = _decode_json_object(task.get("runtime_summary"))
    records = runtime.get("records") or runtime.get("record_counts") or {}
    failure = records.get("failure") or runtime.get("failure") or {}
    return (task.get("status") == "failed" and failure.get("exception_type") == "PipelineQualityBlocked"
            and failure.get("retryable") is False)


def summarize_write_records(tasks: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, Any]:
    task_records_list: list[dict[str, Any]] = []
    for task in tasks:
        runtime = _decode_json_object(task.get("runtime_summary"))
        records = runtime.get("records")
        if not isinstance(records, dict):
            records = runtime.get("record_counts")
        if isinstance(records, dict):
            task_records_list.append({**{key: runtime[key] for key in ("partial_commit", "write_outcome", "counts_scope", "write_accounting_complete", "failure") if key in runtime}, **records})
    result_records_list: list[dict[str, Any]] = []
    for result in results:
        summary = _decode_json_object(result.get("summary"))
        records = summary.get("records")
        if not isinstance(records, dict):
            records = summary.get("record_counts")
        if isinstance(records, dict):
            result_records_list.append({**{key: summary[key] for key in ("partial_commit", "write_outcome", "counts_scope", "write_accounting_complete", "failure") if key in summary}, **records})
    records_list = task_records_list or result_records_list

    def statement_rows(kind: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        by_key: dict[str, dict[str, Any]] = {}
        for records in records_list:
            for statement in records.get("statements") or []:
                if not isinstance(statement, dict) or statement.get("kind") != kind:
                    continue
                name = str(statement.get("name") or "-")
                key_parts = [kind, name]
                if kind == "relation":
                    key_parts.extend(
                        [
                            str(statement.get("source_type") or ""),
                            str(statement.get("target_type") or ""),
                        ]
                    )
                key = ":".join(key_parts)
                row_count = int(statement.get("rows") or 0)
                row = by_key.setdefault(
                    key,
                    {
                        "class_name": name,
                        "relation_name": name,
                        "table_id": statement.get("source")
                        or statement.get("table")
                        or statement.get("dataset_key")
                        or "-",
                        "dataset_key": statement.get("dataset_key") or name,
                        "source_type": statement.get("source_type"),
                        "target_type": statement.get("target_type"),
                        "success_records": 0,
                        "failed_records": 0,
                    },
                )
                row["success_records"] += row_count
        rows.extend(by_key.values())
        return rows

    object_rows = statement_rows("object_data")
    relation_rows = statement_rows("relation")
    object_total = sum(int(records.get("objects_written") or 0) for records in records_list)
    relation_total = sum(int(records.get("relations_written") or 0) for records in records_list)
    total_written = sum(int(records.get("written") or 0) for records in records_list)
    if not any("objects_written" in records for records in records_list):
        object_total = sum(int(row.get("success_records") or 0) for row in object_rows)
    if not object_total and total_written and not relation_total:
        object_total = total_written
    if not any("relations_written" in records for records in records_list):
        relation_total = sum(int(row.get("success_records") or 0) for row in relation_rows)
    outcomes = [str(records.get("write_outcome") or (records.get("failure") or {}).get("write_outcome") or "") for records in records_list]
    unknown = "commit_unknown" in outcomes or any(records.get("counts_scope") == "acknowledged_lower_bound" for records in records_list)
    partial = any(records.get("partial_commit") or (records.get("failure") or {}).get("partial_commit") for records in records_list)
    accounting = [failure_accounting_from_records(records) for records in records_list]
    absences = [r["absent_objects"] for r in records_list if isinstance(r.get("absent_objects"), dict)]
    accounting_summary = {key: sum(item[key] for item in accounting) for key in ("failed_row_count", "schema_operation_error_count", "source_issue_rows", "target_failed_rows")
                          if accounting and all(key in item for item in accounting)}
    return {
        "object_write_rows": object_rows,
        "relation_write_rows": relation_rows,
        "object_write_total": object_total,
        "relation_write_total": relation_total,
        "total_written": total_written or object_total + relation_total,
        "partial_commit": bool(partial),
        "write_outcome": "commit_unknown" if unknown else "partially_committed" if partial else next((value for value in outcomes if value), ""),
        "counts_scope": "acknowledged_lower_bound" if unknown else "confirmed",
        **accounting_summary,
        **({"absent_objects": absences[0]} if len(absences) == 1 else {}),
        "needs_new_source_plan": any(needs_new_source_plan(task) for task in tasks),
    }


def release_write_progress(batch, tasks, results, *, historical_details=False):
    summary = summarize_write_records(tasks, results)
    if (historical_details and batch.get("status") == "failed" and summary.get("failed_row_count")
            and "source_issue_rows" not in summary and len(tasks) == 1):
        with db_conn() as conn:
            legacy = conn.execute("""select count(distinct (f.scan_id,f.row_index)) as affected,
                    count(*) as events from pipeline_failures f join pipeline_runs r using (run_id)
                    where r.project_id=? and r.release_batch_id=? and f.row_index>=0
                      and f.code not in ('target_schema_error','target_write_error')""", (batch["project_id"], batch["id"])).fetchone()
        if legacy and legacy["events"]:
            summary["source_issue_rows"] = legacy["affected"]
    interrupted = batch.get("status") in {"cancelled", "paused", "failed"}
    if not interrupted and (summary["object_write_total"] or summary["relation_write_total"]):
        return summary
    receipts = committed_write_counts(int(batch["id"]))
    if not receipts:
        return summary
    # Completed targets can already have result records while an interrupted
    # target only has durable batch receipts. Both are totals for this release.
    for key in ("object_write_total", "relation_write_total", "failed_row_count"):
        summary[key] = max(int(summary.get(key) or 0), receipts[key])
    summary["total_written"] = max(summary["total_written"], summary["object_write_total"] + summary["relation_write_total"])
    summary["partial_commit"] = True
    if summary.get("write_outcome") != "commit_unknown":
        summary["write_outcome"] = "partially_committed"
    return summary


def aggregate_release_class_progress(
    *,
    batch_id: int,
    batch_status: str,
    write_summary: dict[str, Any],
    task_id: int | None = None,
) -> list[dict[str, Any]]:
    """Expose durable aggregate progress when per-class rows predate the pipeline.

    Older batches persisted only their final write counts in ``release_results``.
    Those counts are sufficient to show what was actually written, but they do
    not identify individual ontology classes.  Return explicit aggregate rows
    instead of inventing class names so the detail page remains truthful.
    """
    status = str(batch_status or "queued").strip().lower()
    status_value = status if status in {"queued", "running", "completed", "failed", "cancelled"} else "queued"
    rows: list[dict[str, Any]] = []
    for class_type, total_key, name, label in (
        ("object", "object_write_total", "__summary_objects__", "对象数据（汇总）"),
        ("relation", "relation_write_total", "__summary_relations__", "关系数据（汇总）"),
    ):
        total = max(0, int(write_summary.get(total_key) or 0))
        if total <= 0:
            continue
        rows.append(
            {
                "id": f"summary-{batch_id}-{class_type}",
                "release_batch_id": batch_id,
                "release_task_id": task_id,
                "class_name": name,
                "class_label": label,
                "class_type": class_type,
                "total_rows": total,
                "processed_rows": total,
                "failed_rows": 0,
                "status": status_value,
                "error_message": None,
                "aggregate": True,
                "progress_source": "release_result_summary",
            }
        )
    return rows


def build_sync_execution_summary_artifact(
    *,
    batch_id: int,
    batch_status: str,
    target_summary: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    results: list[dict[str, Any]],
    write_summary: dict[str, Any],
) -> dict[str, Any] | None:
    """Build a user-visible summary for M3 batches without a stored artifact.

    This is a read-model repair for batches created before execution summaries
    were persisted.  It is deliberately virtual and carries the source result
    counts inline; new executions continue to use the durable artifact path.
    """
    has_m3_target = any(
        str(item.get("target_type") or "").strip().lower() in {"m3", "onn"}
        for item in target_summary
        if isinstance(item, dict)
    )
    m3_task = next(
        (
            item for item in tasks
            if str(item.get("task_type") or "").strip().lower() in {"m3_sync", "onn_sync"}
        ),
        None,
    )
    m3_result = next(
        (
            item for item in results
            if str((item.get("verification_summary") or {}).get("target_type") or "").strip().lower() == "m3"
        ),
        None,
    )
    if not has_m3_target and m3_task is None and m3_result is None:
        return None
    task_id = int((m3_task or {}).get("id") or (m3_result or {}).get("task_id") or 0) or None
    runtime_summary = _decode_json_object((m3_task or {}).get("runtime_summary"))
    runtime_records = runtime_summary.get("records") if isinstance(runtime_summary.get("records"), dict) else {}
    result_summary = _decode_json_object((m3_result or {}).get("summary"))
    result_records = result_summary.get("records") if isinstance(result_summary.get("records"), dict) else {}
    execution_records = result_records or runtime_records
    verification = _decode_json_object((m3_result or {}).get("verification_summary"))
    status = str(batch_status or (m3_task or {}).get("status") or "queued").strip().lower()
    if status not in {"queued", "running", "completed", "failed", "cancelled"}:
        status = "queued"
    error_message = (m3_task or {}).get("error_message") or execution_records.get("error")
    target = next(
        (
            item for item in target_summary
            if isinstance(item, dict)
            and str(item.get("target_type") or "").strip().lower() in {"m3", "onn"}
        ),
        {},
    )
    progress = int((m3_task or {}).get("progress_percent") or 0)
    content = {
        "batch_id": batch_id,
        "task_id": task_id,
        "target_type": "m3",
        "target_key": target.get("target_key") or target.get("id"),
        "status": status,
        "progress_percent": max(0, min(100, progress if status != "completed" else 100)),
        "objects_written": int(execution_records.get("objects_written") or write_summary.get("object_write_total") or 0),
        "relations_written": int(execution_records.get("relations_written") or write_summary.get("relation_write_total") or 0),
        "failure_count": int(execution_records.get("failure_count") or 0),
        "quality_filter": execution_records.get("quality_filter") or {},
        "relationship_quality": execution_records.get("relationship_quality") or [],
        "relationship_quality_issue_count": len(execution_records.get("relationship_quality") or []),
        "relationship_quality_skipped_row_count": int(
            execution_records.get("relationship_quality_skipped_row_count") or 0
        ),
        "verification": verification,
        "error": error_message,
        "source": "release_result_summary" if m3_result else "release_task_state",
        "interrupted_reason": runtime_summary.get("interrupted_reason"),
    }
    filename = f"sync-execution-summary-{task_id or batch_id}.json"
    return {
        "batch_id": batch_id,
        "artifact_type": "sync_execution_summary",
        "artifact_key": filename,
        "artifact_version": "v1",
        "content": content,
        "artifact_metadata": {
            "filename": filename,
            "content_type": "application/json",
            "user_visible": True,
            "virtual": True,
            "status": status,
        },
        "created_at": (m3_result or m3_task or {}).get("created_at"),
    }
















def sanitize_identifier(value: Any, fallback: str = "item") -> str:
    raw = str(value or "").strip()
    raw = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]+", "_", raw)
    raw = raw.strip("_").lower()
    if not raw:
        raw = fallback
    if raw[0].isdigit():
        raw = f"t_{raw}"
    return raw[:64]










































































def require_nonempty_publication_plan(
    publication_plan: dict[str, Any],
    *,
    stage: str,
    require_published_candidate: bool = False,
) -> dict[str, Any]:
    try:
        plan = validate_publication_plan(
            publication_plan,
            require_published_candidate=require_published_candidate,
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "invalid_publication_plan",
                "stage": stage,
                "message": str(exc),
                "retryable": True,
            },
        ) from exc
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    classes = ontology.get("classes") or []
    if not isinstance(classes, list) or not classes:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "empty_publication_plan_ontology",
                "stage": stage,
                "message": "publication_plan 中没有可发布的本体类，已拒绝空结构执行。",
                "publish_namespace": ontology.get("publish_namespace"),
                "retryable": False,
            },
        )
    return plan


def ensure_publication_plan_namespace_consistency(
    publication_plan: dict[str, Any],
    requested_namespace: Any,
    *,
    stage: str,
) -> None:
    requested = m3_identifier(requested_namespace, fallback="default") if requested_namespace else ""
    ontology = publication_plan.get("ontology") if isinstance(publication_plan.get("ontology"), dict) else {}
    actual = m3_identifier(
        ontology.get("publish_namespace") or ontology.get("namespace"),
        fallback="default",
    )
    if requested and actual and requested != actual:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "publication_plan_namespace_mismatch",
                "stage": stage,
                "message": f"运行时 publication_plan 命名空间 {actual} 与请求范围 {requested} 不一致。",
                "requested_namespace": requested,
                "publication_namespace": actual,
                "retryable": True,
            },
        )






def _validate_publication_plan_scope(
    project_id: int,
    batch: dict[str, Any],
    publication_plan: dict[str, Any],
) -> dict[str, Any]:
    plan = validate_publication_plan(
        publication_plan,
        require_published_candidate=True,
    )
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    classes = ontology.get("classes") if isinstance(ontology.get("classes"), list) else []
    if not classes:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "empty_ontology_snapshot",
                "stage": "release_preflight",
                "message": "publication_plan 没有可发布的本体类。",
                "retryable": False,
            },
        )
    scope_config = batch.get("scope_config") if isinstance(batch.get("scope_config"), dict) else {}
    requested_limit = (scope_config.get('api_source_sync') or {}).get('row_limit')
    frozen_limit = ((plan.get('release_scope') or {}).get('api_source_sync') or {}).get('row_limit')
    if requested_limit != frozen_limit:
        raise HTTPException(409, 'API 限量范围与冻结执行计划不一致，请重新派发')
    requested = str(batch.get("namespace_name") or scope_config.get("namespace") or "").strip()
    if not requested and batch.get("namespace_id"):
        namespace_row = get_namespace_row(project_id, int(batch["namespace_id"]))
        requested = str((namespace_row or {}).get("name") or "").strip()
    actual = str(ontology.get("publish_namespace") or "").strip()
    if requested and m3_identifier(requested, fallback="default") != m3_identifier(actual, fallback="default"):
        raise HTTPException(
            status_code=409,
            detail={
                "code": "publish_namespace_mismatch",
                "stage": "release_preflight",
                "message": f"同步命名空间上下文不一致：批次目标为 {requested}，publication_plan 为 {actual or '<empty>'}。",
                "requested_namespace": requested,
                "publish_namespace": actual,
                "retryable": False,
            },
        )
    return plan


def infer_project_namespace_name(project_id: int, explicit: str | None = None, namespace_id: int | None = None) -> str | None:
    if explicit:
        value = m3_identifier(explicit, fallback="default")
        return value if value and value != "default" else None
    ns_row = get_namespace_row(project_id, namespace_id)
    if ns_row and ns_row.get("name"):
        value = m3_identifier(ns_row.get("name"), fallback="default")
        return value if value and value != "default" else None
    try:
        plan = publication_plan_from_runtime_context(get_plugin_context_payload(project_id) or {})
        value = m3_identifier(publication_namespace(plan), fallback="default")
        if value and value != "default":
            return value
    except (TypeError, ValueError):
        pass
    target = get_project_m3_target(project_id)
    if target:
        config = target.get("config") if isinstance(target.get("config"), dict) else {}
        for key in ("namespace", "namespace_name", "m3_namespace"):
            value = m3_identifier(config.get(key), fallback="default")
            if value and value != "default":
                return value
    return None












































def _safe_int(value: Any, *, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default












_LLM_STRUCTURING_INPUT_REF_KEYS = {"datasource_id", "table", "field"}
_LLM_STRUCTURING_OUTPUT_CONTRACT_KEYS = {"target_class", "fields"}
_LLM_STRUCTURING_OUTPUT_FIELD_KEYS = {
    "attribute",
    "label",
    "type",
    "required",
    "evidence_required",
    "enum_values",
    "extraction_instruction",
    "evidence_criteria",
    "value_scope",
}
_LLM_STRUCTURING_STEP_KEYS = {
    "type",
    "node_key",
    "title",
    "description",
    "params",
    "input_refs",
    "output_contract",
    "runtime_contract",
    "extraction_policy",
    "automation_policy",
    "validation_policy",
    "retry_policy",
    "rate_limit_policy",
    "cost_policy",
    "mapping_definition_id",
    "rule_version_id",
    "source_hash",
}
_LLM_STRUCTURING_REQUIRED_STEP_KEYS = {
    "type",
    "node_key",
    "params",
    "input_refs",
    "output_contract",
    "runtime_contract",
    "extraction_policy",
    "automation_policy",
    "validation_policy",
    "retry_policy",
    "rate_limit_policy",
    "cost_policy",
}
_LLM_STRUCTURING_RUNTIME_INTERNAL_STEP_KEYS = {"_target_field_map"}
_LLM_STRUCTURING_RUNTIME_CONTRACT = {
    "engine": "model_gateway",
    "execution_scope": "per_row",
    "input_mode": "text_fields",
    "output_format": "json_object",
}
_LLM_STRUCTURING_POLICY_KEYS = {
    "extraction_policy": {
        "instruction", "json_schema_required", "temperature", "max_input_chars", "max_output_tokens",
    },
    "automation_policy": {
        "mode", "manual_review", "on_parse_error",
        "on_required_missing", "on_enum_out_of_range",
    },
    "validation_policy": {"sample_required"},
    "retry_policy": {"max_attempts", "backoff_seconds", "retry_on"},
    "rate_limit_policy": {"scope", "max_concurrency"},
    "cost_policy": {
        "currency", "prompt_cost_per_1k_tokens", "completion_cost_per_1k_tokens", "cost_per_1k_tokens",
    },
}






















_LLM_STRUCTURING_DEFAULT_MAX_OUTPUT_TOKENS = 1200
_LLM_STRUCTURING_GROUP_MAX_OUTPUT_TOKENS = 4000
_LLM_STRUCTURING_DEFAULT_MAX_ATTEMPTS = 2
_LLM_STRUCTURING_OUTPUT_TOKEN_OVERHEAD = 256
_LLM_STRUCTURING_FIELD_OUTPUT_TOKEN_ESTIMATE = 160
_LLM_STRUCTURING_RETRY_TYPES = frozenset({
    "model_error",
    "timeout",
    "invalid_json",
    "validation_error",
})
_LLM_STRUCTURING_DEFAULT_RETRY_ON = _LLM_STRUCTURING_RETRY_TYPES










































































































def validate_publish_target_endpoint(
    target_type: str,
    endpoint: str,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = dict(config or {})
    normalized_type = str(target_type or "").lower()
    if normalized_type in {"m3", "onn"} and not http_endpoint_candidates(endpoint):
        if str(endpoint or "").strip():
            raise HTTPException(
                status_code=400,
                detail="M3/ONN 服务地址格式不正确，请填写 http(s)://host:port 或 host:port",
            )
        raise HTTPException(status_code=400, detail="M3/ONN 服务地址不能为空")
    if normalized_type in {"smart_qa", "smartqa"}:
        if not http_endpoint_candidates(endpoint):
            raise HTTPException(status_code=400, detail="问数系统地址格式不正确")
        access_mode = str((config or {}).get("business_access_mode") or "auto").strip().lower()
        if access_mode not in SMARTQA_BUSINESS_ACCESS_MODES:
            raise HTTPException(status_code=400, detail="问数业务访问方式无效")
        backend_url = str((config or {}).get("backend_url") or "").strip()
        if access_mode == "direct" and not backend_url:
            raise HTTPException(status_code=400, detail="问数后端地址不能为空")
        if backend_url and (not http_endpoint_candidates(backend_url) or is_smartqa_frontend_proxy_path(backend_url)):
            raise HTTPException(
                status_code=400,
                detail="问数后端地址格式不正确，请填写业务后端的 http(s)://host:port 地址",
            )
        proxy_base = str((config or {}).get("business_proxy_base") or "").strip()
        if proxy_base:
            try:
                normalize_smartqa_proxy_base(proxy_base)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
    plugin = target_plugin_registry.get(normalize_target_type_alias(normalized_type))
    if plugin is None and normalized_type in {"mysql", "postgresql", "dm", "dameng"}:
        # 内建数据库目标必须已注册（原先是硬编码集合判定，这里保留显式兜底错误）。
        raise HTTPException(status_code=400, detail=f"未注册目标插件：{normalized_type}")
    if plugin is not None:
        config.setdefault(
            "category",
            plugin.manifest.get("target_category") or plugin.manifest.get("category") or "other",
        )
        if not target_plugin_registry.publishable(plugin.target_type):
            raise HTTPException(
                status_code=409,
                detail=target_plugin_registry.unavailable_reason(plugin.target_type),
            )
        if plugin.is_database and not str(endpoint or "").strip() and not str(config.get("host") or "").strip():
            raise HTTPException(status_code=400, detail=f"{plugin.manifest.get('target_label') or normalized_type} 服务地址不能为空")
        for key, field in dict(plugin.manifest.get("config_schema") or {}).items():
            if not isinstance(field, dict) or not field.get("required"):
                continue
            if field.get("secret") or key in {"username", "user", "password"}:
                continue
            if key == "host" and str(endpoint or "").strip():
                continue
            if config.get(key) in (None, ""):
                raise HTTPException(
                    status_code=400,
                    detail=f"{plugin.manifest.get('target_label') or normalized_type} 缺少必填配置：{field.get('label') or key}",
                )
        # 所有非必填配置也做格式校验，避免用户保存后才在同步阶段才报错。
        for key, field in dict(plugin.manifest.get("config_schema") or {}).items():
            if not isinstance(field, dict):
                continue
            value = config.get(key)
            if value in (None, ""):
                continue
            label = field.get("label") or key
            max_length = field.get("maxLength")
            if max_length is not None and len(str(value)) > int(max_length):
                raise HTTPException(
                    status_code=400,
                    detail=f"{label}最多 {int(max_length)} 个字符",
                )
            pattern = str(field.get("pattern") or "").strip()
            if pattern:
                try:
                    matched = re.fullmatch(pattern, str(value)) is not None
                except re.error:
                    matched = True
                if not matched:
                    raise HTTPException(
                        status_code=400,
                        detail=f"{label}格式不正确：{field.get('help') or '请按页面说明填写'}",
                    )
    if plugin is None and normalized_type not in {"m3", "onn", "smart_qa", "smartqa", "mql"}:
        raise HTTPException(status_code=400, detail=f"未注册目标插件：{normalized_type or '<empty>'}")
    if normalized_type == "dm" and config.get("table_prefix") not in (None, ""):
        from app.targets.plugins.dm.sink import normalize_dm_table_prefix

        try:
            config["table_prefix"] = normalize_dm_table_prefix(config.get("table_prefix"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "index_maintenance" in config:
        from app.targets.sql.index_policy import validate_index_maintenance_policy

        problems = validate_index_maintenance_policy(config.get("index_maintenance"))
        if problems:
            raise HTTPException(status_code=400, detail="；".join(problems[:5]))
    return normalize_target_sync_execution_policy_config(normalized_type, config)


def _assert_target_policy_restrictive(
    project_policy: dict[str, Any],
    config: dict[str, Any],
) -> None:
    """Reject a target override that relaxes the project-level sync policy.

    The UI saves the target policy through the generic target create/update
    flow, so the narrowing proof must be enforced here too, not only in the
    dedicated policy endpoint. The release-time check remains the final gate.
    """
    target_policy = (config or {}).get("sync_execution_policy")
    if not isinstance(target_policy, dict) or not target_policy:
        return
    resolved = resolve_target_sync_execution_policy(project_policy, target_policy)
    if resolved["allowed"]:
        return
    raise HTTPException(
        status_code=422,
        detail={
            "code": "target_policy_not_restrictive",
            "message": "目标级同步策略不能放宽项目级策略",
            "violations": resolved["violations"],
            "effective_policy": resolved["policy"],
        },
    )


def mysql_connection_params(endpoint: str, auth_config: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    parsed = urlparse(endpoint if "://" in endpoint else f"mysql://{endpoint}")
    merged = {**dict(config or {}), **dict(auth_config or {})}
    database = merged.get("database") or parsed.path.strip("/")
    params = {
        "host": parsed.hostname or merged.get("host") or "127.0.0.1",
        "port": int(parsed.port or merged.get("port") or 3306),
        "user": merged.get("username") or merged.get("user") or parsed.username or "",
        "password": merged.get("password") or merged.get("pwd") or parsed.password or "",
        "database": database or None,
        "charset": "utf8mb4",
        "autocommit": True,
    }
    if merged.get("unix_socket"):
        params["unix_socket"] = str(merged.get("unix_socket"))
        params.pop("host", None)
        params.pop("port", None)
    return params


def mysql_connect(endpoint: str, auth_config: dict[str, Any], config: dict[str, Any], *, include_db: bool = True):
    import pymysql

    params = mysql_connection_params(endpoint, auth_config, config)
    if not include_db:
        params.pop("database", None)
    return pymysql.connect(**params)












def reconciled_batch_status(
    *,
    task_count: int,
    failed_count: int,
    cancelled_count: int,
    active_task_count: int,
) -> str | None:
    """「批次仍在途、但其任务已全部终态」时应当收敛到的批次状态；无法判定则返回 None。

    真机缺陷（2026-09-20）：项目 33/34 两个批次自 2026-09-02 起停在 `running`（任务早已
    `failed`、job 早已 `completed`）；`retry → 再失败` 也会留下 `running` 的批次。
    `recover_interrupted_running_releases()` 只处理"job 仍 running"的批次，覆盖不到这类。
    """

    if task_count <= 0 or active_task_count > 0:
        # 没有任务（可能还没派发）或还有在途任务：不动。
        return None
    if failed_count > 0:
        return "failed"
    if cancelled_count == task_count:
        return "cancelled"
    return "completed"


def reconcile_stale_running_releases(
    *, min_idle_seconds: int = 60, conn_factory: Any = None
) -> int:
    """把"批次仍在途、但已无在途 job 且任务全部终态"的批次收敛到终态，返回修复条数。

    年龄保护：只处理 `updated_at` 早于 `min_idle_seconds` 的批次，避免与刚启动的运行竞争。

    `conn_factory` 仅用于测试注入（默认 `db_conn`），便于在不连库的情况下锁住扫描 SQL 的形状。
    """

    ts = now_iso()
    reconciled = 0
    with (conn_factory or db_conn)() as conn:
        rows = conn.execute(
            """
            select b.id,
                   count(t.id) as task_count,
                   count(*) filter (where t.status = 'failed') as failed_count,
                   count(*) filter (where t.status = 'cancelled') as cancelled_count,
                   count(*) filter (where t.status in ('pending','queued','running')) as active_task_count
            from release_batches b
            left join release_tasks t on t.batch_id = b.id
            where b.status in ('pending','queued','running')
              -- release_batches.updated_at 是 text（now_iso() 写入的 UTC ISO8601），
              -- 必须显式转型，否则 PG 报 text <= timestamptz 运算符不存在。
              and b.updated_at::timestamptz <= now() - make_interval(secs => ?)
              and not exists (
                    select 1 from release_jobs j
                    where j.batch_id = b.id and j.status in ('queued','running')
              )
            group by b.id
            """,
            (max(0, int(min_idle_seconds)),),
        ).fetchall()
        for row in rows:
            task_count = int(row["task_count"] or 0)
            failed_count = int(row["failed_count"] or 0)
            cancelled_count = int(row["cancelled_count"] or 0)
            active_task_count = int(row["active_task_count"] or 0)
            target_status = reconciled_batch_status(
                task_count=task_count,
                failed_count=failed_count,
                cancelled_count=cancelled_count,
                active_task_count=active_task_count,
            )
            if target_status is None:
                continue
            message = (
                "批次状态对账：无在途执行 job 且任务已全部终态，已按任务结果收敛批次状态。"
            )
            updated = conn.execute(
                """
                update release_batches
                set status=?, progress_percent=100,
                    error_message=coalesce(error_message, ?),
                    completed_at=coalesce(completed_at, ?),
                    updated_at=?
                where id=? and status in ('pending','queued','running')
                """,
                (target_status, message if target_status != "completed" else None, ts, ts, int(row["id"])),
            )
            if updated.rowcount > 0:
                reconciled += 1
                append_log(
                    conn,
                    int(row["id"]),
                    "WARN",
                    "批次状态已对账收敛",
                    {
                        "reconciled_status": target_status,
                        "task_count": task_count,
                        "failed_count": failed_count,
                        "cancelled_count": cancelled_count,
                    },
                )
    return reconciled


def recover_interrupted_running_releases() -> None:
    ts = now_iso()
    interrupted_message = "数据同步服务重启，当前执行尝试已中断，后台任务将从检查点继续。"
    with db_conn() as conn:
        def mark_summary_artifacts(batch_id: int) -> None:
            rows = conn.execute(
                """
                select id,content,artifact_metadata
                from release_artifacts
                where batch_id=? and artifact_type='sync_execution_summary'
                """,
                (batch_id,),
            ).fetchall()
            for artifact in rows:
                content = _decode_json_object(artifact.get("content"))
                metadata = _decode_json_object(artifact.get("artifact_metadata"))
                content["status"] = "cancelled"
                content["error"] = content.get("error") or interrupted_message
                metadata["status"] = "cancelled"
                conn.execute(
                    """
                    update release_artifacts
                    set content=?, artifact_metadata=?
                    where id=? and artifact_type='sync_execution_summary'
                    """,
                    (
                        json.dumps(content, ensure_ascii=False, indent=2, default=str),
                        json.dumps(metadata, ensure_ascii=False),
                        artifact["id"],
                    ),
                )

        running_batch_rows = conn.execute(
            "select distinct batch_id from release_jobs where status='running' and (lease_until is null or lease_until<=now())"
        ).fetchall()
        for running_batch in running_batch_rows:
            mark_summary_artifacts(int(running_batch["batch_id"]))
        conn.execute(
            """
            update class_progress
            set status='cancelled',
                error_message=coalesce(error_message, ?),
                updated_at=?
            where status='running'
              and release_task_id in (
                select tasks.id
                from release_tasks tasks
                join release_jobs jobs on jobs.batch_id=tasks.batch_id
                where jobs.status='running' and (jobs.lease_until is null or jobs.lease_until<=now())
              )
            """,
            (interrupted_message, ts),
        )
        conn.execute(
            """
            update release_tasks
            set status='cancelled',
                runtime_summary=jsonb_set(
                    jsonb_set(
                        coalesce(nullif(runtime_summary, ''), '{}')::jsonb,
                        '{stage}', to_jsonb('runtime_interrupted'::text), true
                    ),
                    '{interrupted_reason}', to_jsonb('data_sync_service_restarted'::text), true
                )::text,
                error_message=coalesce(error_message, ?),
                completed_at=coalesce(completed_at, ?),
                updated_at=?
            where status='running'
              and batch_id in (select batch_id from release_jobs where status='running' and (lease_until is null or lease_until<=now()))
            """,
            (interrupted_message, ts, ts),
        )
        conn.execute(
            """
            update release_jobs
            set status='queued',
                attempt_count=greatest(attempt_count - 1, 0),
                lease_owner=null, lease_until=null, available_at=?, updated_at=?
            where status='running' and (lease_until is null or lease_until<=now())
            """,
            (ts, ts),
        )
        rows = conn.execute(
            """
            select id from release_batches
            where status='running'
              and not exists (select 1 from release_jobs where release_jobs.batch_id=release_batches.id)
              and not exists (
                select 1 from onn_sync_run_steps s join onn_execution_jobs j on j.run_id=s.run_id
                where coalesce(nullif(s.summary,'')::jsonb->>'batch_id','0')=release_batches.id::text
                  and j.status='running' and j.lease_until>now())
            """
        ).fetchall()
        for row in rows:
            batch_id = int(row["id"])
            mark_summary_artifacts(batch_id)
            conn.execute(
                """
                update release_tasks
                set status='cancelled',
                    runtime_summary=jsonb_set(
                        jsonb_set(
                            coalesce(nullif(runtime_summary, ''), '{}')::jsonb,
                            '{stage}', to_jsonb('runtime_interrupted'::text), true
                        ),
                        '{interrupted_reason}', to_jsonb('data_sync_service_restarted'::text), true
                    )::text,
                    error_message=coalesce(error_message, '数据同步服务重启，后台任务已中断，可重新执行批次。'),
                    completed_at=coalesce(completed_at, ?),
                    updated_at=?
                where batch_id=? and status='running'
                """,
                (ts, ts, batch_id),
            )
            conn.execute(
                """
                update release_batches
                set status='cancelled',
                    error_message=coalesce(error_message, '数据同步服务重启，后台任务已中断，可重新执行批次。'),
                    completed_at=coalesce(completed_at, ?),
                    updated_at=?
                where id=? and status='running'
                """,
                (ts, ts, batch_id),
            )
            append_log(
                conn,
                batch_id,
                "WARN",
                "检测到服务重启后的孤儿运行批次，已标记为中断",
                {"reason": "data_sync_service_restarted"},
            )


def recover_interrupted_onn_sync_runs() -> None:
    ts = now_iso()
    interrupted_message = "数据同步插件服务重启，ONN 一键同步后台任务已中断，请重新发起同步。"
    with db_conn() as conn:
        run_rows = conn.execute(
            "select id from onn_sync_runs where status in ('pending', 'running') "
            "and not exists(select 1 from onn_execution_jobs j where j.run_id=onn_sync_runs.id)"
        ).fetchall()
        for run_row in run_rows:
            run_id = int(run_row["id"])
            step_rows = conn.execute(
                "select id, status, summary from onn_sync_run_steps where run_id=? order by step_index asc",
                (run_id,),
            ).fetchall()
            related_batch_ids: set[int] = set()
            for step_row in step_rows:
                try:
                    summary = json.loads(step_row["summary"] or "{}")
                except json.JSONDecodeError:
                    summary = {}
                batch_id = _safe_int(summary.get("batch_id"), default=0) if isinstance(summary, dict) else 0
                if batch_id:
                    related_batch_ids.add(batch_id)
                step_status = str(step_row["status"] or "")
                if step_status in {"pending", "running"}:
                    next_status = "failed" if step_status == "running" else "skipped"
                    conn.execute(
                        """
                        update onn_sync_run_steps
                        set status=?, progress_percent=?,
                            summary=jsonb_set(
                                coalesce(nullif(summary, ''), '{}')::jsonb,
                                '{message}', to_jsonb(?::text), true
                            )::text,
                            error_message=coalesce(error_message, ?),
                            completed_at=coalesce(completed_at, ?),
                            updated_at=?
                        where id=?
                        """,
                        (
                            next_status,
                            100 if next_status == "failed" else 0,
                            interrupted_message,
                            interrupted_message if next_status == "failed" else None,
                            ts,
                            ts,
                            int(step_row["id"]),
                        ),
                    )
            for batch_id in related_batch_ids:
                conn.execute(
                    """
                    update release_batches
                    set status='cancelled',
                        error_message=coalesce(error_message, ?),
                        completed_at=coalesce(completed_at, ?),
                        updated_at=?
                    where id=? and status in ('draft', 'pending', 'running')
                    """,
                    (interrupted_message, ts, ts, batch_id),
                )
                conn.execute(
                    """
                    update release_tasks
                    set status='cancelled',
                        error_message=coalesce(error_message, ?),
                        completed_at=coalesce(completed_at, ?),
                        updated_at=?
                    where batch_id=? and status in ('pending', 'running')
                    """,
                    (interrupted_message, ts, ts, batch_id),
                )
            conn.execute(
                """
                update onn_sync_runs
                set status='failed', progress_percent=100,
                    error_message=coalesce(error_message, ?),
                    completed_at=coalesce(completed_at, ?),
                    updated_at=?
                where id=? and status in ('pending', 'running')
                """,
                (interrupted_message, ts, ts, run_id),
            )






def _driver_plugin_root_candidates(raw: str) -> list[Path]:
    path = Path(raw)
    if path.is_absolute():
        return [path]
    current = Path(__file__).resolve()
    parents = [current.parent, *current.parents]
    candidates: list[Path] = []
    for parent in parents:
        candidates.append((parent / path).resolve())
    app_root = Path("/app")
    candidates.append((app_root / path).resolve())
    for prefix in ("data-sync-service/backend/", "backend/"):
        if raw.startswith(prefix):
            candidates.append((app_root / raw[len(prefix):]).resolve())
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def discover_driver_plugins() -> list[dict[str, Any]]:
    roots = []
    for raw in settings.PLUGIN_DRIVER_ROOTS.split(","):
        raw = raw.strip()
        if not raw:
            continue
        roots.extend(_driver_plugin_root_candidates(raw))
    plugins: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.exists():
            continue
        for manifest_path in root.rglob("plugin.json"):
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            name = payload.get("name")
            if not name or name in seen:
                continue
            if "connector" not in str(payload.get("plugin_type", "")) and "data_access.connector" not in payload.get("extension_points", []):
                continue
            seen.add(name)
            plugins.append({**payload, "path": str(manifest_path.parent)})
    try:
        import dmPython  # type: ignore
        dm_installed = True
        dm_version = getattr(dmPython, "__version__", None)
    except Exception as exc:
        dm_installed = False
        dm_version = str(exc)
    for item in plugins:
        if "dm" in str(item.get("name", "")).lower() or "达梦" in str(item.get("display_name", "")):
            item["driver_status"] = {"package": "dmPython", "installed": dm_installed, "version": dm_version}
    return plugins


setup_service_logging()

# 发布链路的生命周期日志单独命名，排查时按 logger 就能筛出一整条链路。
release_logger = logging.getLogger("data-sync.release")

app = FastAPI(
    title=settings.DATA_SYNC_SERVICE_NAME,
    version="service",
    lifespan=build_lifespan(
        initialize=lambda: init_db(),
        recoveries=(
            lambda: recover_interrupted_running_releases(),
            # 启动时顺带对账"无在途 job 但批次仍在途"的历史批次（真机：停在 running 18 天）。
            lambda: reconcile_stale_running_releases(),
            lambda: recover_interrupted_onn_sync_runs(),
            lambda: recover_interrupted_manual_exports(),
            lambda: recover_interrupted_mql_imports(),
            # 暂存清理不再阻塞启动：几百万对象时该查询可能跑数分钟，放在 lifespan 里会让
            # 整个 data-sync 健康检查超时、同步接口 502。周期 housekeeping worker 会继续清。
        ),
        worker_factories=lambda: (
            lineage_refresh_worker,
            reference_recheck_worker,
            onn_execution_worker,
            release_job_worker,
            index_maintenance_worker,
            manual_export_worker,
            mql_import_worker,
            pipeline_staging_housekeeping_worker,
            manual_export_storage_housekeeping_worker,
            source_change_release_ack_worker,
            runtime_performance_sync_worker,
            *(
                (sync_event_outbox_worker,)
                if str(settings.REDIS_URL or "").strip()
                else ()
            ),
        ),
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[item.strip() for item in settings.BACKEND_CORS_ORIGINS.split(",") if item.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware('http')
async def protect_standalone_requests(request: Request, call_next):
    # 融合部署只经工作台代理访问，鉴权由平台负责；不再保留独立入口的令牌校验。
    return await call_next(request)


@app.middleware('http')
async def bind_diagnostic_request_id(request: Request, call_next):
    """给每个请求一个可跨服务关联的标识。

    主后端转发时带 x-request-id 就沿用，这样同一次操作在两侧日志里是同一个号。
    定义在 protect_standalone_requests 之后 = 注册顺序更靠外 = 先于鉴权执行，
    被拒绝的请求同样能带上标识。
    """
    incoming = (request.headers.get('x-request-id') or '').strip()
    request_id = incoming if 0 < len(incoming) <= 128 else f"req_{uuid4().hex}"
    bind_request_id(request_id)
    try:
        response = await call_next(request)
    finally:
        clear_request_id()
    response.headers['X-Request-ID'] = request_id
    return response


@app.get('/runtime-mode')
async def runtime_mode_info():
    return {'context_mode':'host'}


@app.get('/api/v1/auth/permission-snapshot')
async def standalone_permission_snapshot():
    raise HTTPException(404,'权限由主服务提供')
    return BaseResponse(data={'current_user':{'is_superuser':True},'system_permissions':['system.setting.manage']})
app.include_router(build_execution_router(db_conn, lambda p, t: get_target_detail(p, t), lambda: target_plugin_registry))
from .reference_rechecks import build_router as build_reference_router, worker as reference_recheck_worker
app.include_router(build_reference_router(db_conn))
@app.get("/health")
async def health() -> Any:
    failed = [task.get_name() for task in getattr(app.state, "execution_tasks", [])
              if task.done()]
    failed.extend(name for name, state in getattr(app.state, "execution_worker_health", {}).items() if state == "restarting")
    failed.extend(name for name, state in RELEASE_SLOT_HEALTH.items() if state == "restarting")
    if RELEASE_CLAIM_FAILURES:
        failed.append("release_queue_claim")
    if failed:
        raise HTTPException(503, detail={"status": "degraded", "failed_workers": failed})
    return {"status": "ok", "service": settings.DATA_SYNC_SERVICE_NAME}


@app.get("/api/v1/health", response_model=BaseResponse)
async def api_health() -> Any:
    return BaseResponse(data=await health())


def manifest() -> Dict[str, Any]:
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    return {
        "name": "remote.data_sync_service",
        "runtime": "remote_service",
        "display_name": "数治同步",
        "description": "提供数据同步规则和任务执行能力。",
        "target_plugins": target_plugin_public_items(),
        "ui": False,
        "extension_points": [ "sync.rule_provider", "sync.executor"],
        "remote": {
            "base_url": base,
            "manifest_url": f"{base}/api/v1/plugin/manifest",
            "health_url": f"{base}/api/v1/health",
            "api_base_url": f"{base}/api/v1",
        },
        "integration": {
            "contract": "PluginIntegrationContractV1",
            "ui_proxy": {"enabled": False},
            "api_proxy": {
                "claims": [
                    {
                        "host_prefix": "/api/v1/application",
                        "remote_prefix": "/application",
                        "methods": ["*"],
                        "context_sync": "pull",
                    },
                    {
                        "host_prefix": "/api/v1/namespaces",
                        "remote_prefix": "/namespaces",
                        "methods": ["*"],
                        "context_sync": "pull",
                    },
                    {
                        "host_prefix": "/api/v1/projects/{project_id}/namespaces",
                        "remote_prefix": "/projects/{project_id}/namespaces",
                        "methods": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                        "context_sync": "pull",
                    },
                    {
                        "host_prefix": "/api/v1/projects/{project_id}/m3",
                        "remote_prefix": "/projects/{project_id}/m3",
                        "methods": ["GET", "POST"],
                        "context_sync": "pull",
                    },
                    {
                        "host_prefix": "/api/v1/analytics-semantics/smartqa/diff",
                        "remote_prefix": "/analytics-semantics/smartqa/diff",
                        "methods": ["POST"],
                        "context_sync": "pull",
                    },
                    {
                        "host_prefix": "/api/v1/analytics-semantics/publish-to-smartqa",
                        "remote_prefix": "/analytics-semantics/publish-to-smartqa",
                        "methods": ["POST"],
                        "context_sync": "pull",
                    },
                    {
                        "host_prefix": "/api/v1/analytics-semantics/sync-from-smartqa",
                        "remote_prefix": "/analytics-semantics/sync-from-smartqa",
                        "methods": ["POST"],
                        "context_sync": "pull",
                    },
                ],
            },
            "context": {
                "contract": "PluginRuntimeContextV2",
                "mode": "pull",
                "resources": ["publication_plan"],
            },
            "ai": {
                "module": "data_sync",
            },
        },
        "frontend_entries": [],
        "capabilities": {"rule_provider": True, "executor": True, "preview": True, "batch_query": True},
        "permissions": ["data_sync.view", "data_sync.manage", "data_sync.execute"],
    }


@app.get("/api/v1/plugin/manifest")
async def plugin_manifest():
    return BaseResponse(data=manifest())


@app.get("/api/v1/sync/rules")
async def get_sync_rules(project_id: int, target: str = "m3", scenario: str = "ontology"):
    rule_id = f"{target}_{scenario}_sync"
    with db_conn() as conn:
        row = conn.execute(
            "select * from sync_rules where rule_id=? and is_active=1",
            (rule_id,),
        ).fetchone()
    if row:
        payload = row_to_dict(row).get("rule_payload") or {}
        payload["project_id"] = project_id
        return BaseResponse(data=payload)
    return BaseResponse(data=make_default_rule(project_id, target, scenario))


def get_plugin_context_payload(project_id: int) -> Dict[str, Any] | None:
    frozen = current_context(project_id)
    if frozen is not None:
        return frozen
    with db_conn() as conn:
        row = conn.execute("select * from plugin_contexts where project_id=?", (project_id,)).fetchone()
    if not row:
        return None
    return row_to_dict(row).get("context_payload") or {}


def local_active_targets(project_id: int) -> list[dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            "select * from publish_targets where project_id=? and is_active=1 order by is_primary desc, id asc",
            (project_id,),
        ).fetchall()
    return [runtime_target_dict(row) for row in rows]


def validate_plugin_context_payload(payload: Dict[str, Any]) -> None:
    publication_plan_from_runtime_context(payload)
    if payload.get("project_id"):
        freeze_context(int(payload["project_id"]), payload)


def publication_plan_overview(plan: dict[str, Any] | None) -> dict[str, Any]:
    """Project the metadata-only plan into the workbench summary shape.

    This projection deliberately contains scan metadata and counts only.  It
    never materializes source rows or recreates the removed publish-input
    envelope.
    """
    if not isinstance(plan, dict):
        return {
            "datasource_count": 0,
            "table_count": 0,
            "object_dataset_count": 0,
            "relation_dataset_count": 0,
            "object_record_count": 0,
            "relation_record_count": 0,
            "sources": [],
        }
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    mapping = plan.get("mapping") if isinstance(plan.get("mapping"), dict) else {}
    scans = [item for item in plan.get("sources") or [] if isinstance(item, dict)]
    grouped: dict[int, dict[str, Any]] = {}
    for scan in scans:
        try:
            datasource_id = int(scan.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if datasource_id <= 0:
            continue
        source = grouped.setdefault(
            datasource_id,
            {
                "datasource_id": datasource_id,
                "datasource_name": scan.get("datasource_name") or f"数据源 {datasource_id}",
                "datasource_type": scan.get("datasource_type") or "unknown",
                "source_table_count": 0,
                "source_row_count": 0,
                "table_names": [],
            },
        )
        table_name = str(scan.get("table_name") or "").strip()
        if table_name and table_name not in source["table_names"]:
            source["table_names"].append(table_name)
            source["source_table_count"] += 1
        source["source_row_count"] += int(scan.get("row_count") or 0)
    return {
        "datasource_count": len(grouped),
        "table_count": len(scans),
        "object_dataset_count": int(mapping.get("object_dataset_count") or 0),
        "relation_dataset_count": int(mapping.get("relation_dataset_count") or 0),
        "object_record_count": int(mapping.get("object_record_count") or 0),
        "relation_record_count": int(mapping.get("relation_record_count") or 0),
        "sources": list(grouped.values()),
        "ontology": {
            "class_count": int(ontology.get("class_count") or len(ontology.get("classes") or [])),
            "relationship_count": int(ontology.get("relationship_count") or len(ontology.get("relationships") or [])),
            "publish_namespace": ontology.get("publish_namespace") or ontology.get("namespace"),
        },
        "mapping": {
            "contract": mapping.get("contract"),
            "rule_count": int(mapping.get("rule_count") or 0),
            "ready_rule_count": int(mapping.get("ready_rule_count") or 0),
        },
    }


def save_plugin_context_payload(project_id: int, payload: Dict[str, Any], source: str = "data-gov-main") -> Dict[str, Any]:
    ts = now_iso()
    freeze_context(project_id, payload)
    validate_plugin_context_payload(payload)
    context_payload = {
        "resources": {
            "publication_plan": deepcopy(payload["resources"]["publication_plan"]),
            **({"semantic_snapshot": deepcopy(payload["resources"]["semantic_snapshot"])}
               if isinstance(payload["resources"].get("semantic_snapshot"), dict) else {}),
        },
        "project_id": project_id,
        "contract": PLUGIN_RUNTIME_CONTEXT_CONTRACT,
        "source": source,
        "received_at": ts,
    }
    with db_conn() as conn:
        # 快照只用于血缘比对：写入前剔除易变时间戳，否则每次轮询都生成新 checksum。
        save_snapshot(conn, project_id, normalize_snapshot_context(context_payload))
        conn.execute(
            """
            insert into plugin_contexts (project_id,source,context_payload,created_at,updated_at)
            values (?,?,?,?,?)
            on conflict(project_id) do update set
              source=excluded.source,
              context_payload=excluded.context_payload,
              updated_at=excluded.updated_at
            """,
            (project_id, source, json.dumps(context_payload, ensure_ascii=False), ts, ts),
        )
        row = conn.execute("select * from plugin_contexts where project_id=?", (project_id,)).fetchone()
    return row_to_dict(row)


def runtime_context_url_with_scope(
    context_url: str,
    scope_type: Any = None,
    scope_config: Any = None,
    runtime_mode: str | None = None,
) -> str:
    if not context_url:
        return context_url
    parsed = urlparse(context_url)
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if runtime_mode:
        query["runtime_mode"] = str(runtime_mode)
    if scope_type:
        query["scope_type"] = str(scope_type)
    if isinstance(scope_config, dict) and scope_config:
        context_scope = runtime_context_scope_config(scope_config)
        if context_scope:
            query["scope_config_json"] = json.dumps(context_scope, ensure_ascii=False, separators=(",", ":"))
    return urlunparse(parsed._replace(query=urlencode(query)))


def runtime_context_scope_config(scope_config: dict[str, Any]) -> dict[str, Any]:
    """Project local batch settings to the host publication scope."""
    if not isinstance(scope_config, dict):
        return {}
    projected: dict[str, Any] = {}
    if isinstance(scope_config.get("selected_classes"), list):
        projected["selected_classes"] = [str(value) for value in scope_config["selected_classes"] if str(value).strip()]
    if isinstance(scope_config.get("include_related_classes"), bool):
        projected["include_related_classes"] = scope_config["include_related_classes"]
    namespace = str(scope_config.get("namespace") or "").strip()
    if namespace:
        projected["namespace"] = namespace
    # D3：执行模式（含 lineage 执行）必须要求主服务按已发布候选构建计划；
    # 这个开关必须随 URL 透传，否则未发布工作稿仍能生成可执行计划。
    if scope_config.get("require_published_candidate"):
        projected["require_published_candidate"] = True

    # Scheduled API-source releases call data-sync directly.  The runtime
    # context URL is therefore the only place where the host can carry the
    # immutable binding/window/checkpoint scope into the publication-plan
    # callback.  Project this narrow, non-secret contract explicitly instead
    # of forwarding the whole batch config (which may contain credentials or
    # unrelated execution settings).
    dispatch_key = str(scope_config.get("api_source_dispatch_key") or "").strip()
    api_sync = scope_config.get("api_source_sync")
    if dispatch_key and isinstance(api_sync, dict):
        sync: dict[str, Any] = {}
        for key in (
            "policy_id",
            "resource_binding_id",
            "resource_binding_ids",
            "resource_id",
            "resource_ids",
            "resources",
            "checkpoint_version",
            "read_mode",
            "row_limit",
        ):
            value = api_sync.get(key)
            if value not in (None, ""):
                sync[key] = value
        window = api_sync.get("window")
        if isinstance(window, dict):
            projected_window: dict[str, Any] = {}
            for key in (
                "lower_bound",
                "upper_bound",
                "committed_cursor",
            ):
                value = window.get(key)
                if value not in (None, ""):
                    projected_window[key] = value
            if projected_window:
                sync["window"] = projected_window
        if sync:
            projected["api_source_dispatch_key"] = dispatch_key
            projected["api_source_sync"] = sync
    # 本体版本选择：显式传回发布候选 id 与用户确认标记，主服务按所选版本生成冻结计划。
    release_candidate_id = scope_config.get("release_candidate_id")
    if release_candidate_id not in (None, ""):
        try:
            projected["release_candidate_id"] = int(release_candidate_id)
        except (TypeError, ValueError):
            projected["release_candidate_id"] = release_candidate_id
    if scope_config.get("release_content_hash"):
        projected["release_content_hash"] = str(scope_config["release_content_hash"]).strip()
    if scope_config.get("user_selected_release_candidate"):
        projected["user_selected_release_candidate"] = True
    # 增量同步的不可变绑定：变更集标识、来源版本与受影响表范围。主服务生成
    # incremental publication plan 时依赖这些字段来绑定 data_revision 与 source_tables，
    # 并写入 release_scope.change_set_id；不投影会导致增量计划缺 change_set_id 被拒绝。
    for key in ("change_set_id", "change_set_checksum"):
        value = scope_config.get(key)
        if value not in (None, ""):
            projected[key] = str(value).strip()
    for key in ('target_source_window', 'source_revisions', 'change_review_source', 'full_refresh_datasource_ids'):
        if scope_config.get(key):
            projected[key] = scope_config[key]
    source_revision = scope_config.get("source_revision")
    if isinstance(source_revision, dict) and source_revision:
        projected["source_revision"] = dict(source_revision)
    source_tables = scope_config.get("source_tables")
    if isinstance(source_tables, list):
        projected["source_tables"] = [
            str(value).strip() for value in source_tables if str(value).strip()
        ]
    change_refs = scope_config.get("change_refs")
    if isinstance(change_refs, list):
        projected["change_refs"] = [
            str(value).strip() for value in change_refs if str(value).strip()
        ]
    return projected


def normalize_main_backend_api_base(value: str | None) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw
    path = parsed.path.rstrip("/")
    if path.endswith("/api/v1"):
        normalized_path = path
    elif path.endswith("/api"):
        normalized_path = f"{path}/v1"
    else:
        normalized_path = f"{path}/api/v1" if path else "/api/v1"
    return urlunparse(parsed._replace(path=normalized_path, params="", query="", fragment="")).rstrip("/")


def infer_main_backend_api_base(context_url: str | None = None) -> str:
    raw = str(context_url or "").strip()
    if raw:
        parsed = urlparse(raw)
        if parsed.scheme and parsed.netloc:
            path = parsed.path or ""
            marker = "/api/"
            if marker in path:
                prefix = path.split(marker, 1)[0]
                return urlunparse(parsed._replace(path=f"{prefix}/api/v1", params="", query="", fragment="")).rstrip("/")
            return urlunparse(parsed._replace(path="/api/v1", params="", query="", fragment="")).rstrip("/")
    return normalize_main_backend_api_base(settings.MAIN_BACKEND_API_BASE) or normalize_main_backend_api_base(settings.HOST_PLATFORM_API_BASE)


def normalize_runtime_context_error_detail(
    *,
    status_code: int,
    body: Any = None,
    fallback_message: str = "",
) -> dict[str, Any]:
    payload = body if isinstance(body, dict) else {}
    raw_detail = payload.get("detail") or payload.get("message") or payload.get("error_message")
    if isinstance(raw_detail, dict):
        detail = deepcopy(raw_detail)
        message = str(detail.get("message") or detail.get("detail") or fallback_message or status_code).strip()
    else:
        detail = {}
        message = str(raw_detail or fallback_message or status_code).strip()
    detail.setdefault("code", "runtime_context_upstream_error")
    detail.setdefault("stage", "runtime_context_fetch")
    detail["message"] = message
    detail.setdefault("retryable", int(status_code) >= 500)
    detail["upstream_status"] = int(status_code)
    return detail


def runtime_context_requested_namespace(scope_config: Any) -> str | None:
    if not isinstance(scope_config, dict):
        return None
    value = str(scope_config.get("namespace") or "").strip()
    return m3_identifier(value, fallback="default") if value else None






def runtime_context_publish_namespace(cached: Any) -> str | None:
    try:
        plan = publication_plan_from_runtime_context(cached)
    except (TypeError, ValueError):
        return None
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    value = str(ontology.get("publish_namespace") or "").strip()
    return m3_identifier(value, fallback="default") if value else None


def cached_runtime_context_validation_detail(cached: Any) -> dict[str, Any] | None:
    if not isinstance(cached, dict):
        return None
    try:
        validate_plugin_context_payload(cached)
    except (RuntimeError, ValueError) as exc:
        return {
            "code": "invalid_runtime_context_contract",
            "stage": "runtime_context_validation",
            "message": f"本地运行时上下文缓存不符合当前发布协议：{exc}",
            "cached_contract": cached.get("contract"),
            "cache_usable": False,
            "retryable": True,
            "upstream_status": 502,
        }
    return None


def runtime_context_failure_fallback(
    project_id: int,
    detail: dict[str, Any],
    *,
    scope_config: Any = None,
) -> dict[str, Any]:
    requested_namespace = runtime_context_requested_namespace(scope_config)
    normalized_detail = deepcopy(detail)
    if requested_namespace:
        normalized_detail.setdefault("requested_namespace", requested_namespace)
    normalized_detail["cache_usable"] = False
    return {
        "_runtime_context_error": normalized_detail,
        "_runtime_context_stale": False,
    }


def runtime_context_http_status(upstream_status: int) -> int:
    return upstream_status if upstream_status in {400, 401, 403, 404, 409, 422} else 502


async def hydrate_runtime_context(
    request: Request,
    project_id: int,
    *,
    scope_type: Any = None,
    scope_config: Any = None,
    runtime_mode: str | None = None,
    strict: bool = False,
) -> Dict[str, Any] | None:
    context_url = request.headers.get("x-plugin-runtime-context-url")
    if not context_url and runtime_mode in {"execution", "semantic_plan"}:
        main_backend_api_base = infer_main_backend_api_base()
        if main_backend_api_base:
            context_url = (
                f"{main_backend_api_base}/plugins/runtime-context/"
                f"remote.data_sync_service/projects/{int(project_id)}"
            )
    if not context_url:
        cached = get_plugin_context_payload(project_id)
        cache_validation_error = cached_runtime_context_validation_detail(cached)
        if cache_validation_error:
            if strict:
                raise HTTPException(status_code=502, detail=cache_validation_error)
            return runtime_context_failure_fallback(
                project_id,
                cache_validation_error,
                scope_config=scope_config,
            )
        requested_namespace = runtime_context_requested_namespace(scope_config)
        cached_namespace = runtime_context_publish_namespace(cached)
        namespace_mismatch = bool(cached and requested_namespace and cached_namespace != requested_namespace)
        if namespace_mismatch:
            detail = {
                "code": "runtime_context_scope_cache_miss",
                "stage": "runtime_context_fetch",
                "message": (
                    "当前请求所需的主服务执行上下文与本地缓存范围不一致，已拒绝复用。"
                ),
                "requested_namespace": requested_namespace,
                "cached_publish_namespace": cached_namespace,
                "cache_usable": False,
                "retryable": True,
                "upstream_status": 502,
            }
            if strict:
                raise HTTPException(status_code=502, detail=detail)
            return runtime_context_failure_fallback(
                project_id,
                detail,
                scope_config=scope_config,
            )
        if strict and not cached:
            raise HTTPException(
                status_code=502,
                detail={
                    "code": "runtime_context_unavailable",
                    "stage": "runtime_context_fetch",
                    "message": "缺少主服务运行时上下文，无法执行发布预检。",
                    "retryable": True,
                },
            )
        return cached
    return await hydrate_runtime_context_url(
        project_id,
        context_url,
        auth_header=request.headers.get("authorization"),
        scope_type=scope_type,
        scope_config=scope_config,
        runtime_mode=runtime_mode,
        timeout_seconds=(
            float(settings.RUNTIME_CONTEXT_EXECUTION_TIMEOUT_SECONDS)
            if runtime_mode in {"execution", "semantic_plan"}
            else 30.0
        ),
        strict=strict,
    )


async def hydrate_runtime_context_url(
    project_id: int,
    context_url: str,
    *,
    auth_header: str | None = None,
    scope_type: Any = None,
    scope_config: Any = None,
    runtime_mode: str | None = None,
    timeout_seconds: float = 300.0,
    strict: bool = False,
) -> Dict[str, Any] | None:
    frozen = current_context(project_id)
    if frozen is not None:
        return frozen
    if False:
        pass
        namespace = runtime_context_requested_namespace(scope_config)
        if error or (namespace and runtime_context_publish_namespace(cached) != namespace):
            raise HTTPException(409, error or '导入快照与所选命名空间不一致')
        return cached
    if runtime_mode == "execution" and settings.DATA_SYNC_LINEAGE_EXECUTION and not (scope_config or {}).get("release_candidate_id"):
        runtime_mode = "lineage"
        # 2026-11-04 D3：lineage 执行不能绕过「已发布版本」。把 flag 带给主服务，
        # 由发布计划构建强制要求最新已发布候选（否则未发布工作稿也能发起同步）。
        scope_config = {**(scope_config or {}), "require_published_candidate": True}
    body_scope = runtime_context_scope_config(scope_config or {}) if (scope_config or {}).get('target_source_window') else None
    context_url = runtime_context_url_with_scope(
        context_url,
        scope_type=scope_type,
        scope_config=None if body_scope else scope_config,
        runtime_mode=runtime_mode,
    )
    headers = {}
    service_token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if service_token:
        headers["x-data-sync-token"] = service_token
    if auth_header:
        headers["authorization"] = auth_header
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, follow_redirects=False) as client:
            response = (await client.post(context_url, json=body_scope, headers=headers) if body_scope else
                        await client.get(context_url, headers=headers))
            response.raise_for_status()
            payload = response.json()
    except httpx.HTTPStatusError as exc:
        try:
            body = exc.response.json()
        except ValueError:
            body = None
        detail = normalize_runtime_context_error_detail(
            status_code=exc.response.status_code,
            body=body,
            fallback_message=exc.response.text[:300],
        )
        if strict:
            raise HTTPException(
                status_code=runtime_context_http_status(exc.response.status_code),
                detail=detail,
            ) from exc
        return runtime_context_failure_fallback(project_id, detail, scope_config=scope_config)
    except (httpx.HTTPError, ValueError) as exc:
        detail = normalize_runtime_context_error_detail(
            status_code=502,
            fallback_message=f"主服务运行时上下文获取失败: {exc}",
        )
        detail["retryable"] = True
        if strict:
            raise HTTPException(status_code=502, detail=detail) from exc
        return runtime_context_failure_fallback(project_id, detail, scope_config=scope_config)
    data = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(data, dict):
        detail = normalize_runtime_context_error_detail(
            status_code=502,
            fallback_message="主服务运行时上下文响应格式无效",
        )
        detail["code"] = "invalid_runtime_context_response"
        if strict:
            raise HTTPException(status_code=502, detail=detail)
        return runtime_context_failure_fallback(project_id, detail, scope_config=scope_config)
    try:
        saved = save_plugin_context_payload(project_id, data)
    except (RuntimeError, ValueError) as exc:
        detail = {
            "code": "invalid_runtime_context_contract",
            "stage": "runtime_context_validation",
            "message": f"主服务运行时上下文不符合当前发布协议：{exc}",
            "retryable": False,
            "upstream_status": 502,
        }
        if strict:
            raise HTTPException(status_code=502, detail=detail) from exc
        return runtime_context_failure_fallback(
            project_id,
            detail,
            scope_config=scope_config,
        )
    saved_payload = saved.get("context_payload") if isinstance(saved, dict) else None
    return saved_payload if isinstance(saved_payload, dict) else data


@app.get("/api/v1/plugin/context/{project_id}")
async def get_plugin_context(project_id: int):
    payload = get_plugin_context_payload(project_id)
    return BaseResponse(data=payload)


@app.api_route("/api/v1/plugin/context/{project_id}", methods=["POST", "PUT"])
async def upsert_plugin_context(project_id: int, payload: Dict[str, Any], request: Request):
    """Persist host-prepared project context without making standalone mode depend on the host."""
    source = str(payload.get("source") or request.headers.get("x-datagov-host") or "data-gov-main")
    try:
        row = save_plugin_context_payload(project_id, payload, source)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "invalid_runtime_context_contract",
                "stage": "runtime_context_validation",
                "message": f"主服务运行时上下文不符合当前发布协议：{exc}",
                "retryable": False,
            },
        ) from exc
    return BaseResponse(message="主服务上下文已同步", data=row)


@app.put("/api/v1/sync/rules/{rule_id}")
async def upsert_sync_rule(rule_id: str, payload: Dict[str, Any]):
    ts = now_iso()
    target = payload.get("target") or rule_id.split("_", 1)[0] or "m3"
    scenario = payload.get("scenario") or "full"
    rule_payload = {**payload, "rule_id": rule_id, "target": target, "scenario": scenario}
    with db_conn() as conn:
        conn.execute(
            """
            insert into sync_rules (rule_id,target,scenario,rule_payload,is_active,created_at,updated_at)
            values (?,?,?,?,1,?,?)
            on conflict(rule_id) do update set
              target=excluded.target,
              scenario=excluded.scenario,
              rule_payload=excluded.rule_payload,
              is_active=1,
              updated_at=excluded.updated_at
            """,
            (rule_id, target, scenario, json.dumps(rule_payload, ensure_ascii=False), ts, ts),
        )
        row = conn.execute("select * from sync_rules where rule_id=?", (rule_id,)).fetchone()
    return BaseResponse(message="同步规则已保存", data=row_to_dict(row))


@app.get("/api/v1/application/overview")
async def overview(project_id: int, request: Request, namespace_id: int | None = None):
    namespace = get_namespace_row(project_id, namespace_id) if namespace_id is not None else None
    if namespace_id is not None and not namespace:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    scope_config = (
        {"namespace": str(namespace.get("name") or "").strip()}
        if namespace and str(namespace.get("name") or "").strip()
        else {}
    )
    plugin_context = await hydrate_runtime_context(
        request,
        project_id,
        scope_type="full" if namespace else None,
        scope_config=scope_config,
    )
    runtime_context_error = (
        plugin_context.get("_runtime_context_error")
        if isinstance(plugin_context, dict) and isinstance(plugin_context.get("_runtime_context_error"), dict)
        else None
    )
    batch_sql = "select * from release_batches where project_id=?"
    batch_params: list[Any] = [project_id]
    if namespace_id is not None:
        batch_sql += " and namespace_id=?"
        batch_params.append(namespace_id)
    batch_sql += " order by id desc"
    with db_conn() as conn:
        batches = conn.execute(batch_sql, batch_params).fetchall()
        targets = conn.execute("select * from publish_targets where project_id=? and is_active=1", (project_id,)).fetchall()
        batch_ids = [row["id"] for row in batches]
        if batch_ids:
            placeholders = ",".join(["?"] * len(batch_ids))
            tasks = conn.execute(f"select * from release_tasks where batch_id in ({placeholders})", batch_ids).fetchall()
            results = conn.execute(f"select * from release_results where batch_id in ({placeholders})", batch_ids).fetchall()
        else:
            tasks = []
            results = []
        lineage_refresh_state = get_lineage_refresh_state(conn, project_id)
    publication_plan = None
    if not runtime_context_error:
        try:
            publication_plan = publication_plan_from_runtime_context(plugin_context or {})
        except (TypeError, ValueError):
            publication_plan = None
    plan_summary = publication_plan_overview(publication_plan)
    # 对象选择范围（供批量发布与多目标同步的范围选择器使用），
    # 与 ONN 一键同步预检使用同一份发布计划。
    overview_data_scope: dict[str, Any] = {"available": False, "classes": []}
    if publication_plan:
        try:
            overview_data_scope = build_onn_data_scope(publication_plan, None, None)
        except (TypeError, ValueError, HTTPException):
            overview_data_scope = {"available": False, "classes": []}
    datasource_sync_overview = plan_summary
    write_summary = summarize_write_records([row_to_dict(row) for row in tasks], [row_to_dict(row) for row in results])
    running_count = len([row for row in tasks if row["status"] in {"pending", "queued", "running"}])
    return BaseResponse(
        data={
            "release_batches": [public_release_batch_dict(row) for row in batches[:10]],
            "targets": [public_target_dict(row) for row in targets],
            "datasource_sync_overview": datasource_sync_overview,
            "data_scope": overview_data_scope,
            "sync_support": {
                "release_batch_count": len(batches),
                "running_count": running_count,
                "total_records_pushed": int(write_summary.get("total_written") or 0),
                "object_write_total": int(write_summary.get("object_write_total") or 0),
                "relation_write_total": int(write_summary.get("relation_write_total") or 0),
            },
            "plugin_context": {
                "available": bool(plugin_context) and runtime_context_error is None,
                "stale": bool((plugin_context or {}).get("_runtime_context_stale")),
                "error": runtime_context_error,
                "updated_at": (plugin_context or {}).get("received_at"),
                "contract": (plugin_context or {}).get("contract"),
                "scope_type": (plugin_context or {}).get("scope_type"),
                "lineage_refresh": lineage_refresh_state,
                "ontology_class_count": ((plan_summary.get("ontology") or {}).get("class_count")),
                "mapping_rule_count": ((plan_summary.get("mapping") or {}).get("rule_count")),
            },
            "stats": {
                "total_batches": len(batches),
                "running_batches": len([row for row in batches if row["status"] == "running"]),
                "completed_batches": len([row for row in batches if row["status"] == "completed"]),
            },
        }
    )


@app.get("/api/v1/application/targets")
async def list_targets(project_id: int, target_type: str | None = None, is_active: bool | None = None,
                       include_namespace: bool = False, namespace_id: int | None = None):
    normalized_target_type = str(target_type or "").strip().lower()
    if normalized_target_type in {"m3", "onn"}:
        ensure_project_default_m3_target(project_id)
    sql = "select * from publish_targets where project_id=?"
    params: list[Any] = [project_id]
    if target_type:
        if normalized_target_type in {"m3", "onn"}:
            sql += " and lower(target_type) in ('m3', 'onn')"
        else:
            sql += " and lower(target_type)=?"
            params.append(normalized_target_type)
    if is_active is not None:
        sql += " and is_active=?"
        params.append(1 if is_active else 0)
    else:
        sql += " and is_active=1"
    sql += " order by is_primary desc, id asc"
    with db_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    items = []
    for row in rows:
        item = public_target_dict(row)
        target_type = str(item.get("target_type") or "").lower()
        item["supports_data_sync"] = target_type in {"m3", "onn"} or is_database_target_type(target_type)
        if target_type == "platform":
            item["native_binding"] = "unverified"
            if project_id == settings.GEWU_NATIVE_PROJECT_ID and item.get("last_test_status") == "success":
                try:
                    await target_plugin_registry.connection_test(item)
                except Exception:
                    item["native_binding"] = "mismatch"
                else:
                    item["native_binding"] = "verified"
                    item["supports_data_sync"] = True
        if is_native_target_project(project_id) and target_type != "platform":
            continue
        items.append(item)
    data = {"items": items, "total": len(items)}
    if include_namespace:
        row = get_namespace_row(project_id, namespace_id)
        if namespace_id is not None and not row:
            raise HTTPException(409, "策略选择的命名空间已不可用，请重新选择")
        data["selected_namespace"] = {k: row[k] for k in ("id", "name", "target_id")} if row else {}
    return BaseResponse(data=data)


@app.get("/api/v1/application/targets/platform-datasource")
async def get_platform_datasource_targets(project_id: int, target_type: str = ""):
    from .platform_target_source import public_platform_datasources
    try:
        return BaseResponse(data=public_platform_datasources(project_id, target_type))
    except Exception as exc:
        raise HTTPException(503, "无法读取平台目标，请检查平台连接") from exc


@app.post("/api/v1/application/targets")
async def create_target(project_id: int, payload: PublishTargetPayload):
    if is_native_target_project(project_id) and payload.target_type.strip().lower() != "platform":
        raise HTTPException(409, "已启用 OntoPlato 原生实例，禁止创建直连数据库同步目标")
    if payload.target_type.strip().lower() == "platform" and (
        not settings.GEWU_NATIVE_PROJECT_ID or project_id != settings.GEWU_NATIVE_PROJECT_ID
        or payload.target_type != "platform" or payload.is_primary
        or payload.endpoint or payload.auth_config or payload.config or payload.project_policy
    ):
        raise HTTPException(403, "原生目标仅支持已授权项目，不接收连接地址或凭据")
    endpoint = payload.endpoint
    config_payload = dict(payload.config or {})
    auth_config_payload = dict(payload.auth_config or {})
    if config_payload.get("use_platform_datasource"):
        from .platform_target_source import apply_platform_datasource
        try:
            endpoint, config_payload, auth_config_payload = apply_platform_datasource(
                project_id, payload.target_type, endpoint, config_payload, auth_config_payload)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    config = validate_publish_target_endpoint(payload.target_type, endpoint, config_payload)
    if isinstance(payload.project_policy, dict):
        _assert_target_policy_restrictive(payload.project_policy, config)
    created_at = now_iso()
    with db_conn() as conn:
        if payload.is_primary:
            conn.execute("update publish_targets set is_primary=0 where project_id=?", (project_id,))
        try:
            cursor = conn.execute(
                """
                insert into publish_targets
                (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    project_id,
                    payload.target_key,
                    payload.name,
                    payload.target_type,
                    endpoint,
                    payload.auth_type,
                    json.dumps(encrypt_target_auth_config(auth_config_payload), ensure_ascii=False),
                    json.dumps(encrypt_target_auth_config(config), ensure_ascii=False),
                    1 if payload.is_primary else 0,
                    1 if payload.is_active else 0,
                    created_at,
                    created_at,
                ),
            )
        except IntegrityError as exc:
            raise HTTPException(status_code=400, detail="目标 key 已存在") from exc
        row = conn.execute("select * from publish_targets where id=?", (cursor.lastrowid,)).fetchone()
    return BaseResponse(code=201, message="发布目标已创建", data=public_target_dict(row))



_platform_target_ensure_locks: Dict[int, asyncio.Lock] = {}


@app.post("/api/v1/application/targets/platform-auto")
async def ensure_platform_datasource_target(project_id: int, candidate_key: str):
    """Bind only the confirmed platform destination; never infer it from a list position."""
    if is_native_target_project(project_id):
        raise HTTPException(409, "已启用 OntoPlato 原生实例，平台直连数据库目标不再可用")
    lock = _platform_target_ensure_locks.setdefault(int(project_id), asyncio.Lock())
    async with lock:
        from .platform_target_source import platform_candidate_key, platform_datasource_candidates
        try:
            candidates = platform_datasource_candidates(project_id)
        except Exception as exc:
            raise HTTPException(503, "无法读取平台目标，请检查平台连接") from exc
        chosen = next((c for c in candidates if platform_candidate_key(project_id, c) == candidate_key), None)
        if not chosen:
            raise HTTPException(409, "平台目标已变化，请刷新后重新选择")
        try:
            target_id, created = await _bind_platform_target(project_id, chosen, candidate_key)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(503, "平台目标保存失败，请刷新后核对") from exc
        try:
            await run_target_connection_test(project_id, target_id)
        except Exception as exc:
            raise HTTPException(409, "目标已保存，但连接测试失败。请检查平台配置后重试") from exc
        return BaseResponse(data={"id": target_id, "candidate_key": candidate_key,
                                  "auto_created": created, "last_test_status": "success"})


async def _bind_platform_target(project_id: int, chosen: dict, candidate_key: str) -> tuple[int, bool]:
    with db_conn() as conn:
        rows = conn.execute("select * from publish_targets where project_id=?", (project_id,)).fetchall()
    items = [public_target_dict(row) for row in rows]
    binding = {"use_platform_datasource": True, "platform_source_id": chosen["source_id"],
               "expected_candidate_key": candidate_key}
    for item in items:
        cfg = item.get("config") or {}
        if not (item.get("is_active") and cfg.get("use_platform_datasource")
                and cfg.get("platform_source_id") == chosen["source_id"]
                and item.get("target_type") == chosen["target_type"]):
            continue
        # Do not alter manually configured targets or copy redacted config over stored secrets.
        target_id = int(item["id"])
        update_target_record(project_id, target_id, PublishTargetPatchPayload(config=binding), partial=True)
        return target_id, False
    used_keys = {str(item.get("target_key") or "") for item in items}
    raw_key = f"platform_{chosen['target_type']}_{chosen['database']}"
    base_key = re.sub(r"[^A-Za-z0-9_-]", "_", raw_key)[:80] or f"platform_{chosen['target_type']}"
    key = base_key
    suffix = 2
    while key in used_keys:
        key = f"{base_key}_{suffix}"
        suffix += 1
    payload = PublishTargetPayload(
        target_key=key,
        name=chosen.get("label") or f"平台数据源 · {chosen['database']}",
        target_type=chosen["target_type"],
        endpoint=f"{chosen['host']}:{chosen['port']}",
        auth_type="basic",
        auth_config={},
        config={
            **binding,
            "category": "database",
            "index_maintenance": {"enabled": True, "prune": False, "allowOfflineDrop": False,
                                  "lockTimeoutSeconds": 5, "statementTimeoutSeconds": 1800},
        },
        is_primary=not any(bool(item.get("is_primary")) for item in items),
        is_active=True,
    )
    try:
        created = await create_target(project_id, payload)
    except HTTPException:
        # Another worker may have acquired the same key. Never adopt an unrelated destination.
        with db_conn() as conn:
            row = conn.execute("select * from publish_targets where project_id=? and target_key=?",
                               (project_id, key)).fetchone()
        if row:
            other = public_target_dict(row)
            cfg = other.get("config") or {}
            if (other.get("is_active") and cfg.get("use_platform_datasource")
                    and cfg.get("platform_source_id") == chosen["source_id"]
                    and cfg.get("platform_candidate_key") == candidate_key
                    and other.get("target_type") == chosen["target_type"]
                    and all(str(cfg.get(k)) == str(chosen[k]) for k in ("host", "port", "database", "schema"))):
                return int(other["id"]), False
        raise
    return int(created.data["id"]), True


def _payload_dict(payload: BaseModel, *, exclude_unset: bool = False) -> Dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump(exclude_unset=exclude_unset)
    return payload.dict(exclude_unset=exclude_unset)


def update_target_record(project_id: int, target_id: int, payload: PublishTargetPayload | PublishTargetPatchPayload, *, partial: bool = False) -> Dict[str, Any]:
    updated_at = now_iso()
    data = _payload_dict(payload, exclude_unset=partial)
    with db_conn() as conn:
        existing_row = conn.execute("select * from publish_targets where project_id=? and id=?", (project_id, target_id)).fetchone()
    if not existing_row:
        raise HTTPException(status_code=404, detail="发布目标不存在")
    with db_conn() as conn:
        existing_row = conn.execute("select * from publish_targets where project_id=? and id=?", (project_id, target_id)).fetchone()
        if not existing_row:
            raise HTTPException(status_code=404, detail="发布目标不存在")
        existing = row_to_dict(existing_row)
        if is_native_target_project(project_id) and str(existing.get("target_type") or "").strip().lower() != "platform":
            raise HTTPException(409, "已启用 OntoPlato 原生实例，旧直连数据库目标已停用")
        if "platform" in {str(existing.get("target_type")).strip().lower(), str(data.get("target_type")).strip().lower()}:
            if not partial or set(data) != {"is_active"}:
                raise HTTPException(409, "原生目标不允许修改绑定或转换类型")
        existing_auth_config = existing.get("auth_config") or {}
        config = existing.get("config") or {}
        if partial:
            if isinstance(data.get("config"), dict):
                config = {**config, **data["config"]}
        else:
            config = data.get("config") or {}
        auth_config = merge_target_auth_config(
            existing_auth_config,
            data.get("auth_config") if isinstance(data.get("auth_config"), dict) else None,
            partial=partial,
        )
        is_primary = data.get("is_primary", existing.get("is_primary", False))
        target_type = data.get("target_type", existing.get("target_type"))
        endpoint = data.get("endpoint", existing.get("endpoint"))
        if isinstance(config, dict) and config.get("use_platform_datasource"):
            from .platform_target_source import apply_platform_datasource
            try:
                endpoint, config, auth_config = apply_platform_datasource(
                    project_id, str(target_type or ""), str(endpoint or ""), config, auth_config)
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            auth_config = encrypt_target_auth_config(auth_config)
            data["endpoint"], data["config"], data["auth_config"] = endpoint, config, auth_config
        config = validate_publish_target_endpoint(str(target_type or ""), str(endpoint or ""), config)
        project_policy = getattr(payload, "project_policy", None)
        incoming_config = data.get("config") if isinstance(data.get("config"), dict) else {}
        policy_supplied = isinstance(incoming_config.get("sync_execution_policy"), dict) or not partial
        if isinstance(project_policy, dict) and policy_supplied:
            _assert_target_policy_restrictive(project_policy, config)
        target_key = data.get("target_key", existing.get("target_key"))
        conflict = conn.execute(
            "select * from publish_targets where project_id=? and target_key=? and id<>?",
            (project_id, target_key, target_id),
        ).fetchone()
        if conflict:
            if conflict["is_active"]:
                raise HTTPException(status_code=400, detail="目标 key 已存在")
            conn.execute(
                "update publish_targets set target_key=?, updated_at=? where project_id=? and id=?",
                (f"{conflict['target_key']}__archived_{conflict['id']}", updated_at, project_id, conflict["id"]),
            )
        if is_primary:
            conn.execute("update publish_targets set is_primary=0 where project_id=? and id<>?", (project_id, target_id))
        try:
            conn.execute(
                """
                update publish_targets
                set target_key=?,
                    name=?,
                    target_type=?,
                    endpoint=?,
                    auth_type=?,
                    auth_config=?,
                    config=?,
                    is_primary=?,
                    is_active=?,
                    updated_at=?
                where project_id=? and id=?
                """,
                (
                    target_key,
                    data.get("name", existing.get("name")),
                    target_type,
                    endpoint,
                    data.get("auth_type", existing.get("auth_type")),
                    json.dumps(auth_config, ensure_ascii=False),
                    json.dumps(encrypt_target_auth_config(config), ensure_ascii=False),
                    1 if is_primary else 0,
                    1 if data.get("is_active", existing.get("is_active", True)) else 0,
                    updated_at,
                    project_id,
                    target_id,
                ),
            )
        except IntegrityError as exc:
            raise HTTPException(status_code=400, detail="目标 key 已存在") from exc
        row = conn.execute("select * from publish_targets where project_id=? and id=?", (project_id, target_id)).fetchone()
    return public_target_dict(row)


@app.put("/api/v1/application/targets/{target_id}")
async def update_target(project_id: int, target_id: int, payload: PublishTargetPayload):
    return BaseResponse(message="发布目标已更新", data=update_target_record(project_id, target_id, payload))


@app.patch("/api/v1/application/targets/{target_id}")
async def patch_target(project_id: int, target_id: int, payload: PublishTargetPatchPayload):
    return BaseResponse(message="发布目标已更新", data=update_target_record(project_id, target_id, payload, partial=True))


async def index_maintenance_worker():
    from .target_index_queue import TargetIndexQueue
    from .target_index_worker import target_index_worker

    from .targets.preflight_profiles import worker as profile_worker
    await asyncio.gather(target_index_worker(
        TargetIndexQueue(db_conn), get_target_detail, target_plugin_registry.build_sink,
        concurrency=getattr(settings, "INDEX_MAINTENANCE_CONCURRENCY", 2),
        poll_seconds=getattr(settings, "INDEX_MAINTENANCE_POLL_SECONDS", 5.0),
    ), profile_worker(db_conn, get_target_detail))


@app.get("/api/v1/application/targets/{target_id}/index-maintenance")
async def get_target_index_maintenance(project_id: int, target_id: int):
    from .target_index_queue import TargetIndexQueue

    target = await asyncio.to_thread(get_target_detail, project_id, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="发布目标不存在")
    status = await asyncio.to_thread(TargetIndexQueue(db_conn).get_status, project_id, str(target_id))
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    policy = config.get("index_maintenance")
    # 配置关闭与"还没同步过"是两种状态，前端要能分开显示。
    data = {
        **(status or {"status": "not_scheduled"}),
        "enabled": policy is not False and not (isinstance(policy, dict) and policy.get("enabled") is False),
        "prune": isinstance(policy, dict) and policy.get("prune") is True,
    }
    return BaseResponse(data=data)


@app.post("/api/v1/application/targets/{target_id}/index-maintenance/retry")
async def retry_target_index_maintenance(project_id: int, target_id: int):
    from .target_index_queue import TargetIndexQueue

    if not await asyncio.to_thread(get_target_detail, project_id, target_id):
        raise HTTPException(status_code=404, detail="发布目标不存在")
    retried = await asyncio.to_thread(TargetIndexQueue(db_conn).retry_failed, project_id, str(target_id))
    if not retried:
        raise HTTPException(status_code=409, detail="当前没有可重试的索引维护任务")
    return BaseResponse(data={"status": "pending"})


def _require_index_target(target: dict, target_id: int) -> None:
    if str(target.get("target_type") or "") not in {"postgresql", "mysql", "dm"}:
        raise HTTPException(status_code=400, detail=f"目标 #{target_id} 不是数据库目标，没有索引维护")


@app.post("/api/v1/application/targets/{target_id}/index-maintenance/bootstrap")
async def bootstrap_target_index_maintenance(project_id: int, target_id: int):
    """存量库补索引：从目标库目录生成计划，不用等下一次同步。"""
    from .target_index_planning import bootstrap_target_indexes, describe_target_failure
    from .target_index_queue import TargetIndexQueue
    from .targets.sql.index_ddl import IndexDDLUnsupported

    target = await asyncio.to_thread(get_target_detail, project_id, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="发布目标不存在")
    _require_index_target(target, target_id)
    try:
        result = await bootstrap_target_indexes(
            TargetIndexQueue(db_conn), target, target_plugin_registry.build_sink(target), project_id=project_id,
        )
    except IndexDDLUnsupported as exc:
        raise HTTPException(status_code=400, detail={
            "code": "unsupported_target", "message": str(exc), "action": None, "hint": "",
        }) from exc
    except Exception as exc:  # noqa: BLE001 - 目录读取失败要给出可读原因，不能漏 500 栈
        raise HTTPException(status_code=409, detail=describe_target_failure(exc)) from exc
    if not result.get("queued"):
        reason = str(result.get("reason") or "not_queued")
        detail = {
            "disabled": {
                "code": "disabled", "message": "索引维护已关闭", "action": "edit",
                "hint": "到「编辑目标 → 索引维护」打开开关。",
            },
            "no_platform_tables": {
                "code": "no_tables", "message": "这个 schema 里没有本平台创建的表", "action": "publish",
                "hint": "先用「数据发布」写一次数据，或检查 schema 是否填对。",
            },
            "superseded_by_newer_run": {
                "code": "superseded", "message": "已有更新的同步结果", "action": None,
                "hint": "等它完成后再试。",
            },
        }.get(reason, {"code": reason, "message": "未能生成补索引任务", "action": None, "hint": ""})
        raise HTTPException(status_code=409, detail=detail)
    return BaseResponse(data=result, message="补索引任务已入队")


@app.get("/api/v1/application/targets/{target_id}/index-maintenance/recommendations")
async def get_target_index_recommendations(project_id: int, target_id: int):
    """索引体检：缺主键、缺外键方向索引、未使用的平台索引。"""
    from .target_index_planning import describe_target_failure, recommend_target_indexes

    target = await asyncio.to_thread(get_target_detail, project_id, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="发布目标不存在")
    _require_index_target(target, target_id)
    try:
        data = await recommend_target_indexes(target_plugin_registry.build_sink(target))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=409, detail=describe_target_failure(exc)) from exc
    return BaseResponse(data=data)


@app.get("/api/v1/application/targets/{target_id}/sync-execution-policy")
async def get_target_sync_execution_policy(project_id: int, target_id: int):
    target = get_target_detail(project_id, target_id)
    if target is None:
        raise HTTPException(status_code=404, detail="发布目标不存在")
    return BaseResponse(data={
        "target_id": target_id,
        **target_sync_execution_policy_read_model(target),
    })


@app.put("/api/v1/application/targets/{target_id}/sync-execution-policy")
async def save_target_sync_execution_policy(
    project_id: int,
    target_id: int,
    payload: TargetSyncExecutionPolicyPayload,
):
    """Store one target override with optional project-policy narrowing proof."""

    updated_at = now_iso()
    with db_conn() as conn:
        row = conn.execute(
            "select * from publish_targets where project_id=? and id=? for update",
            (project_id, target_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="发布目标不存在")
        target = row_to_dict(row)
        current = target_sync_execution_policy_read_model(target)
        expected = str(payload.expected_policy_revision or "").strip()
        if expected and expected != str(current["policy_revision"]):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "target_policy_revision_stale",
                    "message": "目标同步策略已被其他请求更新，请刷新后重试",
                    "current_policy_revision": current["policy_revision"],
                },
            )
        try:
            validated = validate_target_sync_execution_policy(
                payload.policy,
                target_sync_execution_capabilities(str(target.get("target_type") or "")),
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "invalid_target_sync_execution_policy",
                    "message": str(exc),
                },
            ) from exc
        if not validated["allowed"]:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "target_policy_capability_blocked",
                    "message": "目标系统不支持当前同步策略",
                    "missing_capabilities": validated["missing_capabilities"],
                    "policy": validated["policy"],
                },
            )
        resolved: dict[str, Any] | None = None
        if isinstance(payload.project_policy, dict):
            try:
                resolved = resolve_target_sync_execution_policy(
                    payload.project_policy,
                    validated["policy"],
                )
            except ValueError as exc:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "invalid_project_sync_execution_policy",
                        "message": str(exc),
                    },
                ) from exc
            if not resolved["allowed"]:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "target_policy_not_restrictive",
                        "message": "目标级同步策略不能放宽项目级策略",
                        "violations": resolved["violations"],
                        "effective_policy": resolved["policy"],
                    },
                )
        config = target.get("config") if isinstance(target.get("config"), dict) else {}
        config = dict(config)
        config["sync_execution_policy"] = validated["policy"]
        conn.execute(
            """
            update publish_targets set config=?, updated_at=?
            where project_id=? and id=?
            """,
            (
                json.dumps(encrypt_target_auth_config(config), ensure_ascii=False),
                updated_at,
                project_id,
                target_id,
            ),
        )
        saved_row = conn.execute(
            "select * from publish_targets where project_id=? and id=?",
            (project_id, target_id),
        ).fetchone()
    saved = target_sync_execution_policy_read_model(runtime_target_dict(saved_row))
    data: dict[str, Any] = {"target_id": target_id, **saved}
    if resolved is not None:
        data["effective_policy"] = resolved["policy"]
        data["effective_policy_revision"] = resolved["policy_revision"]
    return BaseResponse(message="目标同步策略已保存", data=data)


@app.get("/api/v1/application/driver-plugins")
async def list_driver_plugins():
    plugins = discover_driver_plugins()
    return BaseResponse(data={"items": plugins, "total": len(plugins)})


def _require_data_sync_internal_token(value: str) -> None:
    if not settings.DATA_SYNC_INTERNAL_TOKEN or not hmac.compare_digest(
        value,
        settings.DATA_SYNC_INTERNAL_TOKEN,
    ):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")


@app.get("/api/v1/application/target-plugins")
async def list_target_plugins():
    plugins, store_error = target_plugin_public_items_with_status()
    data: dict[str, Any] = {"items": plugins, "total": len(plugins)}
    if store_error:
        data["plugin_store_error"] = store_error
    return BaseResponse(data=data)


def target_plugin_public_items() -> list[dict[str, Any]]:
    """目标插件公开列表（只返回列表；外部包目录异常时降级为内置目标，不抛错）。"""
    return target_plugin_public_items_with_status()[0]


def target_plugin_public_items_with_status() -> tuple[list[dict[str, Any]], str]:
    """目标插件公开列表 + 外部插件包目录错误。

    用户 2026-10-21：外部目标插件目录（TARGET_PLUGIN_EXTERNAL_ROOT）不可写/不可读时，
    `TargetPluginPackageService` 构造函数会抛异常。以前整个 target-plugins 接口 500，
    前端拿不到任何插件 → 添加目标系统弹框里的 MySQL / PostgreSQL / 达梦 全部被误标成
    「驱动未安装」。现在降级为：**内置目标照常返回**，错误随响应字段下发，前端据此显示
    “目标插件服务暂不可用”而不是“驱动未安装”。
    """
    plugins = target_plugin_registry.list_public()
    store_error = ""
    groups: dict[str, dict[str, Any]] = {}
    try:
        groups = {
            item["target_type"]: item
            for item in TargetPluginPackageService(
                settings.TARGET_PLUGIN_EXTERNAL_ROOT
            ).list_package_groups()
        }
    except Exception as exc:  # noqa: BLE001 - 外部包目录异常不能拖垮内置目标列表
        store_error = f"{type(exc).__name__}: {exc}"
        logging.getLogger("data_sync_service").warning(
            "target plugin package store unavailable: %s", store_error
        )
    for plugin in plugins:
        group = groups.get(str(plugin.get("target_type") or "").lower())
        if group:
            plugin.update(
                {
                    "source": "external",
                    "active_version": group.get("active_version"),
                    "package_versions": group.get("versions") or [],
                }
            )
    return plugins, store_error


@app.get("/api/v1/application/target-plugins/template")
async def download_target_plugin_template(
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    if not settings.DATA_SYNC_INTERNAL_TOKEN or not hmac.compare_digest(
        x_data_sync_token,
        settings.DATA_SYNC_INTERNAL_TOKEN,
    ):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")
    try:
        content = TargetPluginPackageService(
            settings.TARGET_PLUGIN_EXTERNAL_ROOT
        ).build_public_template_archive()
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return BaseResponse(
        data={
            "filename": "datagov-target-sink-template.zip",
            "content_type": "application/zip",
            "content_base64": base64.b64encode(content).decode("ascii"),
        }
    )


@app.post("/api/v1/application/target-plugins/upload")
async def upload_target_plugin(
    file: UploadFile = File(...),
    target_type: str | None = Form(default=None),
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    if not settings.DATA_SYNC_INTERNAL_TOKEN or not hmac.compare_digest(
        x_data_sync_token,
        settings.DATA_SYNC_INTERNAL_TOKEN,
    ):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")
    if file.size is not None and file.size > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="目标插件包超过 50 MiB")
    content = await file.read()
    try:
        installed = TargetPluginPackageService(
            settings.TARGET_PLUGIN_EXTERNAL_ROOT
        ).install_package(
            file.filename or "target-plugin.zip",
            content,
            expected_target_type=target_type,
        )
        target_plugin_registry.reload()
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse(
        message="目标插件已安装并加载",
        data={"plugin": installed, "items": target_plugin_public_items()},
    )


@app.post("/api/v1/application/target-plugins/{target_type}/versions/{version}/activate")
async def activate_target_plugin_version(
    target_type: str,
    version: str,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    _require_data_sync_internal_token(x_data_sync_token)
    try:
        TargetPluginPackageService(settings.TARGET_PLUGIN_EXTERNAL_ROOT).activate_version(
            target_type, version
        )
        target_plugin_registry.reload()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse(
        message=f"目标插件已切换到版本 {version}",
        data={"items": target_plugin_public_items()},
    )


@app.get("/api/v1/application/target-plugins/{target_type}/versions/{version}/download")
async def download_target_plugin_version(
    target_type: str,
    version: str,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    _require_data_sync_internal_token(x_data_sync_token)
    try:
        package = TargetPluginPackageService(
            settings.TARGET_PLUGIN_EXTERNAL_ROOT
        ).download_version(target_type, version)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return BaseResponse(
        data={
            "filename": package["filename"],
            "content_type": package["content_type"],
            "content_base64": base64.b64encode(package["content"]).decode("ascii"),
        }
    )


@app.delete("/api/v1/application/target-plugins/{target_type}/versions/{version}")
async def delete_target_plugin_version(
    target_type: str,
    version: str,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    _require_data_sync_internal_token(x_data_sync_token)
    try:
        TargetPluginPackageService(settings.TARGET_PLUGIN_EXTERNAL_ROOT).delete_version(
            target_type, version
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse(
        message=f"目标插件版本 {version} 已删除",
        data={"items": target_plugin_public_items()},
    )


@app.delete("/api/v1/application/target-plugins/{target_type}/package")
async def delete_external_target_plugin(
    target_type: str,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
):
    _require_data_sync_internal_token(x_data_sync_token)
    try:
        TargetPluginPackageService(settings.TARGET_PLUGIN_EXTERNAL_ROOT).delete_plugin(target_type)
        target_plugin_registry.reload()
        save_target_plugin_state(
            settings.TARGET_PLUGIN_STATE_PATH,
            target_plugin_registry.state_payload(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse(
        message="外部目标插件及全部版本已删除",
        data={"items": target_plugin_public_items()},
    )


@app.post("/api/v1/application/target-plugins/{target_type}/enable")
async def enable_target_plugin(target_type: str):
    target_plugin_registry.set_enabled(target_type, True)
    save_target_plugin_state(settings.TARGET_PLUGIN_STATE_PATH, target_plugin_registry.state_payload())
    return BaseResponse(message="目标插件已启用", data={"items": target_plugin_public_items()})


@app.post("/api/v1/application/target-plugins/{target_type}/disable")
async def disable_target_plugin(target_type: str):
    target_plugin_registry.set_enabled(target_type, False)
    save_target_plugin_state(settings.TARGET_PLUGIN_STATE_PATH, target_plugin_registry.state_payload())
    return BaseResponse(message="目标插件已停用", data={"items": target_plugin_public_items()})


async def probe_target_connection(
    target_type: str,
    endpoint: str,
    auth_config: dict[str, Any] | None,
    config: dict[str, Any] | None,
) -> dict[str, Any]:
    """只做连接/协议探测，**不落库**（「测试连接」按当前表单值测试时用）。

    失败抛 RuntimeError；成功返回耗时与解析结果。
    """

    started = datetime.now()
    normalized_type = str(target_type or "").lower()
    probe_target = {
        "target_type": normalized_type,
        "endpoint": endpoint or "",
        "auth_config": dict(auth_config or {}),
        "config": dict(config or {}),
    }
    smartqa_resolution: dict[str, str] | None = None
    resolved_endpoint: str | None = None
    if normalized_type == "m3":
        ok, message, _auth, resolved_endpoint = await resolve_m3_target(
            probe_target["endpoint"], probe_target["auth_config"], probe_target["config"]
        )
        if not ok or not resolved_endpoint:
            raise RuntimeError(message)
    elif target_plugin_registry.get(normalize_target_type_alias(normalized_type)) is not None:
        # 达梦/MySQL/PostgreSQL 同口径：走注册的目标插件连接测试（插件内部会切会话 schema）。
        # 判定改用插件注册表（feature/v3-2-0 泛化），不再硬编码品牌集合。
        result = target_plugin_registry.connection_test(probe_target)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, dict) or str(result.get("status") or "").lower() not in {"success", "ok", "connected"}:
            raise RuntimeError(str((result or {}).get("message") or "目标插件连接测试未通过"))
    elif normalized_type in {"smart_qa", "smartqa"}:
        ok, message, smartqa_resolution = await test_smartqa_target(
            probe_target["endpoint"], probe_target["auth_config"], probe_target["config"]
        )
        if not ok or not smartqa_resolution:
            raise RuntimeError(message)
    else:
        raise RuntimeError(f"不支持的目标类型: {normalized_type or 'unknown'}")
    return {
        "latency_ms": int((datetime.now() - started).total_seconds() * 1000),
        "resolved_endpoint": resolved_endpoint,
        "smartqa_resolution": smartqa_resolution,
    }


def _persist_target_test_success(
    target_id: int,
    *,
    target_type: str,
    saved_target: dict[str, Any],
    probe: dict[str, Any],
) -> None:
    """把连接测试成功与解析结果固化到 publish_targets（一键同步资格评估要用）。"""

    normalized_type = str(target_type or "").lower()
    resolved_endpoint = probe.get("resolved_endpoint")
    smartqa_resolution = probe.get("smartqa_resolution")
    with db_conn() as conn:
        if normalized_type == "m3" and resolved_endpoint and resolved_endpoint != saved_target.get("endpoint"):
            conn.execute(
                "update publish_targets set endpoint=?, last_test_status='success', updated_at=? where id=?",
                (resolved_endpoint, now_iso(), target_id),
            )
        elif normalized_type in {"smart_qa", "smartqa"} and smartqa_resolution:
            target_config = dict(saved_target.get("config") or {})
            resolved_mode = str(smartqa_resolution.get("access_mode") or "").strip()
            resolved_base_url = str(smartqa_resolution.get("base_url") or "").strip()
            target_config["resolved_business_access_mode"] = resolved_mode
            if resolved_mode == "frontend_proxy":
                target_config["business_proxy_base"] = normalize_smartqa_proxy_base(
                    smartqa_resolution.get("proxy_base")
                )
            elif resolved_mode == "direct":
                target_config["backend_url"] = resolved_base_url
                target_config.pop("business_proxy_base", None)
            conn.execute(
                "update publish_targets set config=?, last_test_status='success', updated_at=? where id=?",
                (
                    json.dumps(encrypt_target_auth_config(target_config), ensure_ascii=False),
                    now_iso(),
                    target_id,
                ),
            )
        else:
            conn.execute(
                "update publish_targets set last_test_status='success', updated_at=? where id=?",
                (now_iso(), target_id),
            )


async def run_target_connection_test(
    project_id: int,
    target_id: int,
) -> dict[str, Any]:
    """执行**已保存目标**的连接/协议测试并持久化 ``publish_targets.last_test_status``。

    一键同步预检与「测试连接」按钮共用此函数：预检在构建 publication plan 之前
    调用，把「目标连接成功」的证据固化到 last_test_status，让主服务逐目标资格
    评估（target_eligibility）能判定为 ready，避免数据同步步骤才被
    ``release_target_not_ready``（eligibility=not_evaluated）兜底阻断。
    目标不存在抛出 404 HTTPException；测试失败抛出 RuntimeError。
    """
    target = get_target_detail(project_id, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="发布目标不存在")
    target_type = str(target.get("target_type") or "").lower()
    try:
        if target_type == "platform":
            start = datetime.now()
            probe = await target_plugin_registry.connection_test(target)
            probe["latency_ms"] = int((datetime.now() - start).total_seconds() * 1000)
        else:
            probe = await probe_target_connection(
                target_type,
                target.get("endpoint") or "",
                target.get("auth_config") or {},
                target.get("config") or {},
            )
    except HTTPException:
        raise
    except Exception:
        with db_conn() as conn:
            conn.execute(
                "update publish_targets set last_test_status='failed', updated_at=? where id=?",
                (now_iso(), target_id),
            )
        raise
    _persist_target_test_success(
        target_id, target_type=target_type, saved_target=target, probe=probe
    )
    response_data: dict[str, Any] = {
        "target_id": target_id,
        "status": "success",
        "latency_ms": probe["latency_ms"],
        "persisted": True,
    }
    if probe.get("smartqa_resolution"):
        response_data["business_access"] = probe["smartqa_resolution"]
    if target_type == "platform":
        response_data.update(verification_scope=probe["verification_scope"], write_verified=False)
    return response_data


def merge_runtime_auth_config(
    saved_runtime: dict[str, Any] | None,
    provided: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    """表单凭据与**已保存**凭据合并（运行态明文空间），返回（合并结果, 走了回落落的密钥名）。

    口令这类密钥前端**拿不到**（后端只回 ``configured_secret_fields``）：用户第二次进来
    只改地址、不动密码时，表单里的 password 是空的。这里与保存路径
    （``merge_target_auth_config(partial=False)``）保持同一口径——密钥留空即沿用已保存值——
    否则「测试连接」会拿空密码去连，用户看到的是莫名其妙的认证失败，而保存后又是好的。
    """
    merged = dict(provided or {})
    inherited: list[str] = []
    for key, value in dict(saved_runtime or {}).items():
        if not is_target_auth_secret_key(key) or value in (None, ""):
            continue
        if merged.get(key) in (None, ""):
            merged[key] = value
            inherited.append(str(key))
    return merged, inherited


def _normalized_target_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "endpoint": str(payload.get("endpoint") or "").strip().rstrip("/"),
        "auth_config": normalize_runtime_auth_config(payload.get("auth_config") or {}),
        "config": normalize_runtime_auth_config(payload.get("config") or {}),
    }


def _payload_matches_saved_target(payload: dict[str, Any], saved: dict[str, Any]) -> bool:
    """表单值与已保存目标是否等价（等价才算「这次测试的就是已保存配置」）。"""

    normalized = _normalized_target_payload(payload)
    saved_endpoint = str(saved.get("endpoint") or "").strip().rstrip("/")
    if normalized["endpoint"] != saved_endpoint:
        return False
    saved_auth = normalize_runtime_auth_config(saved.get("auth_config") or {})
    for key in ("username", "user", "password", "company", "tk", "token"):
        provided = str(normalized["auth_config"].get(key) or "")
        current = str(saved_auth.get(key) or "")
        # 密码留空表示「沿用已保存密码」，视为等价
        if key == "password" and not provided:
            continue
        if provided != current:
            return False
    return True


async def test_target_payload(
    project_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """按**当前填写的内容**测试连接（不需要先保存）。

    - 传了 ``target_id`` 且内容与已保存目标等价 → 成功时照常固化 last_test_status；
    - 内容与已保存目标不一致（用户改了还没保存）→ **只测试、不落库**，返回
      ``persisted=false`` 与提示，避免把旧配置标成"已通过"。
    - **凭据回落**：口令类密钥前端拿不到，表单留空即「沿用已保存密码」（与保存路径同一口径），
      否则「改了地址没改密码」的编辑场景会拿空密码去连。新增（无 target_id）没有可回落的对象，
      表单没填就是没填。

    返回里的 ``credential_sources`` 说明每个密钥来自表单还是沿用已保存值，便于界面提示与排障。
    """

    target_type = str(payload.get("target_type") or "").lower()
    if not target_type:
        raise HTTPException(status_code=400, detail="缺少目标类型 target_type")
    endpoint = str(payload.get("endpoint") or "").strip()
    if not endpoint and not is_database_target_type(target_type):
        raise HTTPException(status_code=400, detail="目标地址不能为空")
    target_id = payload.get("target_id")
    saved_target: dict[str, Any] | None = None
    if target_id:
        saved_target = get_target_detail(project_id, int(target_id))
        if not saved_target:
            raise HTTPException(status_code=404, detail="发布目标不存在")
    probe_config = dict(payload.get("config") or {})
    provided_auth = normalize_runtime_auth_config(payload.get("auth_config") or {})
    platform_credentials_resolved = False
    if probe_config.get("use_platform_datasource"):
        from .platform_target_source import apply_platform_datasource
        try:
            endpoint, probe_config, provided_auth = apply_platform_datasource(
                project_id, target_type, endpoint, probe_config, provided_auth)
            platform_credentials_resolved = True
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    probe_auth, inherited_secrets = merge_runtime_auth_config(
        (saved_target or {}).get("auth_config") or {},
        provided_auth,
    )
    probe = await probe_target_connection(
        target_type,
        endpoint,
        probe_auth,
        probe_config,
    )
    matches_saved = bool(
        saved_target and _payload_matches_saved_target(payload, saved_target)
    )
    if matches_saved:
        _persist_target_test_success(
            int(target_id),
            target_type=target_type,
            saved_target=saved_target,
            probe=probe,
        )
    secret_keys = sorted({
        str(key)
        for source in (provided_auth, (saved_target or {}).get("auth_config") or {})
        for key in dict(source or {})
        if is_target_auth_secret_key(key)
    })
    credential_sources = {
        key: ("form" if str(provided_auth.get(key) or "") else "saved")
        for key in secret_keys
    }
    if inherited_secrets:
        credentials_note = (
            "密码等密钥未在表单中重新填写，本次测试沿用了已保存的密钥"
            if matches_saved
            else "密码等密钥未在表单中重新填写，本次测试沿用了已保存的密钥（保存时会同样沿用）"
        )
    else:
        credentials_note = ""
    response_data: dict[str, Any] = {
        "target_id": int(target_id) if target_id else None,
        "status": "success",
        "latency_ms": probe["latency_ms"],
        "persisted": matches_saved,
        "inherited_secrets": inherited_secrets,
        "credential_sources": credential_sources,
        "credentials_note": credentials_note,
        "note": (
            "已按当前填写的内容测试通过，并更新了该目标的连接状态"
            if matches_saved
            else "已按当前填写的内容测试通过；这份配置还没保存，保存后会自动记为已测试"
        ),
    }
    if probe.get("smartqa_resolution"):
        response_data["business_access"] = probe["smartqa_resolution"]
    return response_data


async def ensure_target_connection_verified(project_id: int, target_id: int) -> None:
    """确保发布目标已通过连接测试（一键同步预检前置）。"""
    target = get_target_detail(project_id, target_id)
    if target and str(target.get("last_test_status") or "").strip().lower() == "success":
        return
    try:
        await run_target_connection_test(project_id, target_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "onn_target_connection_failed",
                "stage": "onn_sync_preflight",
                "message": f"目标系统连接测试未通过，无法继续同步：{exc}",
                "retryable": True,
            },
        ) from exc


def _postgresql_structure_snapshot(target: Dict[str, Any], table_names: list[str] | None = None) -> Dict[str, Any]:
    """只读读取目标库的结构快照（PostgreSQL）。"""

    import psycopg
    from .targets.plugins.postgresql.driver import postgresql_connection_params

    config = target.get("config") or {}
    schema = str(config.get("schema") or "public")
    with psycopg.connect(
        **postgresql_connection_params(target), connect_timeout=5,
    ) as conn:
        tables = [r[0] for r in conn.execute(
            "select table_name from information_schema.tables where table_schema=%s", (schema,)
        ).fetchall()]
        columns: Dict[str, Dict[str, Any]] = {}
        for table, column, data_type, length, nullable, default in conn.execute(
            """
            select table_name, column_name, data_type, character_maximum_length,
                   is_nullable, column_default
            from information_schema.columns where table_schema=%s
            """,
            (schema,),
        ).fetchall():
            columns.setdefault(table, {})[column] = {
                "data_type": data_type, "length": length,
                "nullable": nullable == "YES", "default": default,
            }
        primary_keys: Dict[str, list] = {}
        for table, cols in conn.execute(
            """
            select c.relname, array_agg(a.attname order by array_position(i.indkey, a.attnum))
            from pg_index i
            join pg_class c on c.oid = i.indrelid
            join pg_namespace n on n.oid = c.relnamespace
            join pg_attribute a on a.attrelid = c.oid and a.attnum = any(i.indkey)
            where n.nspname=%s and i.indisprimary group by c.relname
            """,
            (schema,),
        ).fetchall():
            primary_keys[table] = list(cols)
        foreign_keys = [
            {"name": name, "table": table, "column": column, "ref_table": ref}
            for table, name, column, ref in conn.execute(
                """
                select cl.relname, con.conname, att.attname, rc.relname
                from pg_constraint con
                join pg_class cl on cl.oid = con.conrelid
                join pg_namespace n on n.oid = cl.relnamespace
                join pg_class rc on rc.oid = con.confrelid
                join pg_attribute att on att.attrelid = con.conrelid and att.attnum = con.conkey[1]
                where n.nspname=%s and con.contype='f'
                """,
                (schema,),
            ).fetchall()
        ]
    return {
        "tables": tables,
        "columns": columns,
        "primary_keys": primary_keys,
        "foreign_keys": foreign_keys,
    }


def _mysql_structure_snapshot(target: Dict[str, Any], table_names: list[str] | None = None) -> Dict[str, Any]:
    """只读读取 MySQL 目标的结构快照。"""

    import pymysql
    from .targets.plugins.mysql.driver import mysql_connection_params as target_params

    params = target_params(target)
    schema = params.get("database") or ""
    conn = pymysql.connect(
        **params, connect_timeout=5,
        cursorclass=pymysql.cursors.DictCursor,
    )
    def rows_of(sql: str, params: tuple) -> list[dict[str, Any]]:
        # MySQL 的 information_schema 列名是大写，DictCursor 会原样返回，
        # 统一转小写再取值，避免 KeyError。
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return [{str(key).lower(): value for key, value in row.items()} for row in cursor.fetchall()]

    try:
        with conn.cursor() as cursor:
            tables = [row["name"] for row in rows_of(
                "select table_name as name from information_schema.tables where table_schema=%s", (schema,))]
            columns: Dict[str, Dict[str, Any]] = {}
            for row in rows_of(
                """
                select table_name, column_name, data_type, character_maximum_length,
                       is_nullable, column_default, column_type
                from information_schema.columns where table_schema=%s
                """, (schema,)):
                columns.setdefault(row["table_name"], {})[row["column_name"]] = {
                    "data_type": row["data_type"],
                    "length": row["character_maximum_length"],
                    "nullable": str(row["is_nullable"]).upper() == "YES",
                    "default": row["column_default"],
                    "column_type": row["column_type"],
                }
            primary_keys: Dict[str, list] = {}
            for row in rows_of(
                """
                select table_name, column_name from information_schema.key_column_usage
                where table_schema=%s and constraint_name='PRIMARY' order by ordinal_position
                """, (schema,)):
                primary_keys.setdefault(row["table_name"], []).append(row["column_name"])
            foreign_keys = [
                {"name": row["constraint_name"], "table": row["table_name"],
                 "column": row["column_name"], "ref_table": row["referenced_table_name"]}
                for row in rows_of(
                    """
                    select table_name, constraint_name, column_name, referenced_table_name
                    from information_schema.key_column_usage
                    where table_schema=%s and referenced_table_name is not null
                    """, (schema,))
            ]
    finally:
        conn.close()
    return {
        "tables": tables,
        "columns": columns,
        "primary_keys": primary_keys,
        "foreign_keys": foreign_keys,
    }


@app.get("/api/v1/application/targets/{target_id}/structure-preflight")
async def target_structure_preflight(project_id: int, target_id: int, request: Request, refresh: bool = False):
    return await _target_structure_report(project_id, target_id, request=request, refresh=refresh)


async def _target_structure_report(
    project_id: int, target_id: int, *, request: Request | None = None,
    plan: dict[str, Any] | None = None, refresh: bool = False,
):
    """只读预检：这个目标能不能直接同步，需不需要升级，哪些要人工确认。

    概览页与发布入口共用；结果缓存 10 分钟，refresh=1 强制重算。
    """

    from .targets import preflight_profiles as profiles
    target = await asyncio.to_thread(get_target_detail, int(project_id), int(target_id))
    if not target:
        raise HTTPException(status_code=404, detail="同步目标不存在")
    target_type = str(target.get("target_type") or "").strip().lower()
    if target_type not in {"postgresql", "mysql"}:
        return BaseResponse(data={
            "target_id": int(target_id), "status": "unsupported",
            "hint": "该类型目标暂未开放结构预检（当前支持 PostgreSQL / MySQL）",
            "auto": [], "review": [], "info": [],
            "counts": {"auto": 0, "review": 0, "info": 0}, "checked_at": now_iso(),
        })

    if plan is None:
        assert request is not None
        try:
            context = await hydrate_runtime_context(
                request, project_id, scope_type="full", runtime_mode="semantic_plan", strict=True,
            )
            plan = publication_plan_from_runtime_context(context or {}, require_published_candidate=True)
        except (HTTPException, TypeError, ValueError) as exc:
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            hint = detail.get("message") if isinstance(detail, dict) else detail
            return BaseResponse(data={
                "target_id": int(target_id), "status": "unknown", "code": "plan_unavailable",
                "hint": hint or "暂时无法获取当前已发布版本的计划", "auto": [], "review": [], "info": [],
                "counts": {"auto": 0, "review": 0, "info": 0}, "checked_at": now_iso(),
            })
    scope_key = profiles.report_key(target, plan['plan_checksum'])
    if not refresh:
        try:
            cached = await asyncio.to_thread(profiles.read_report, db_conn, project_id, target_id, scope_key)
        except Exception:
            logging.getLogger(__name__).warning("target_preflight_cache_unavailable project=%s target=%s", project_id, target_id, exc_info=True)
            cached = None
        if cached:
            return await _with_target_profile(project_id, target_id, target, cached, cached=True)

    from app.targets.sql.model import compile_sql_target_model
    from app.targets.structure_preflight import analyze_structure

    try:
        model = compile_sql_target_model(plan, target_type=target.get("target_type"))
    except Exception as exc:
        from app.targets.structure_preflight import classify_plan_error
        classified = classify_plan_error(exc)
        finding = {
            "level": "review", "code": classified["code"], "table": "*", "column": "",
            "detail": str(exc), "action": classified["action"],
        }
        finding.update({key: classified[key] for key in (
            "table", "column", "detail", "entity", "attribute", "physical_name", "conflicting_name",
        ) if key in classified})
        report = {
            "target_id": int(target_id),
            "status": "manual_review",
            "code": classified["code"],
            "hint": classified["hint"],
            "detail": classified.get("detail", str(exc)),
            "auto": [], "review": [finding],
            "info": [], "counts": {"auto": 0, "review": 1, "info": 0},
            "checked_at": now_iso(),
        }
        return BaseResponse(data=report)

    try:
        snapshot = await asyncio.to_thread(
            _mysql_structure_snapshot if target_type == "mysql" else _postgresql_structure_snapshot,
            target, list(model.tables),
        )
    except Exception as exc:
        return BaseResponse(data={
            "target_id": int(target_id), "status": "unreachable",
            "hint": "连接目标失败，暂时无法检测结构",
            "detail": str(exc), "auto": [], "review": [], "info": [],
            "counts": {"auto": 0, "review": 0, "info": 0}, "checked_at": now_iso(),
        })

    tables = {
        table.name: {
            column.name: {"type": column.data_type, "nullable": column.nullable}
            for column in table.columns.values()
        }
        for table in model.tables.values()
    }
    primary_keys = {table.name: list(table.primary_key or ()) for table in model.tables.values()}
    report = analyze_structure(
        tables=tables,
        attribute_columns={},
        primary_keys=primary_keys,
        snapshot=snapshot,
        row_count=snapshot.get("row_count"),
    )
    existing = set(snapshot.get('tables') or [])
    profile_tables = {name: 'object_id' in snapshot['columns'][name] for name in tables
                      if name in existing and name in snapshot.get('columns', {})}
    report.update(target_id=int(target_id), checked_at=now_iso(), profile_tables=list(profile_tables),
                  planned_rows=sum(int(item.get('row_count') or 0) for item in plan.get('sources') or []))
    try:
        await asyncio.to_thread(profiles.save_report, db_conn, project_id, target_id, scope_key,
                                profiles.target_key(target), report, profile_tables)
    except Exception:
        logging.getLogger(__name__).warning("target_preflight_cache_write_failed project=%s target=%s", project_id, target_id, exc_info=True)
    return await _with_target_profile(project_id, target_id, target, report, cached=False)


async def _with_target_profile(project_id, target_id, target, report, *, cached):
    from .targets import preflight_profiles as profiles
    from .targets.structure_preflight import analyze_data_drift
    try:
        profile = await asyncio.to_thread(profiles.read_profile, db_conn, project_id, target_id,
                                          profiles.target_key(target), report.get('profile_tables') or [])
    except Exception:
        logging.getLogger(__name__).warning("target_data_profile_unavailable project=%s target=%s", project_id, target_id, exc_info=True)
        return BaseResponse(data={**report, 'data_profile': {'status': 'unavailable'}, 'cached': cached})
    drift = analyze_data_drift(row_counts=profile['row_counts'], id_prefixes=profile['id_prefixes'],
                              planned_rows=report.get('planned_rows') if profile['status']=='completed' else None)
    info = list(report['info']) + drift
    if profile['table_count']:
        if profile['status'] == 'completed':
            detail = f"目标已统计 {sum(profile['row_counts'].values())} 行，共 {profile['completed_tables']} 张表"
        else:
            detail = f"目标数据画像完成 {profile['completed_tables']}/{profile['table_count']} 张表"
            if profile['failed_tables']:
                detail += '，待重试：' + '、'.join(item['table'] for item in profile['failed_tables'])
        info.append({'level':'info','code':'target_data_profile','table':'*','column':'','detail':detail,'action':''})
    return BaseResponse(data={**report, 'data_profile':profile, 'cached':cached,'data_drift':drift,
                              'info':info, 'counts':{**report['counts'],'info':len(info)}})


def _migrate_mysql_target(
    *, project_id: int, target_id: int, target: Dict[str, Any], report: Dict[str, Any], confirm: bool,
) -> Dict[str, Any]:
    """MySQL 的结构迁移：删旧版本外键、放开 NOT NULL；先 SHOW CREATE TABLE 备份。"""

    import pymysql
    from .targets.plugins.mysql.driver import mysql_connection_params as target_params

    params = target_params(target)
    schema = params.get("database") or ""
    auto = report.get("auto") or []
    conn = pymysql.connect(
        **params, connect_timeout=5, cursorclass=pymysql.cursors.DictCursor,
    )
    try:
        with conn.cursor() as cursor:
            plan = []
            for item in auto:
                if item["code"] == "legacy_relation_fk":
                    plan.append({
                        "action": "drop_foreign_key", "table": item["table"],
                        "constraint": item.get("constraint") or "",
                        "sql": f"ALTER TABLE `{schema}`.`{item['table']}` DROP FOREIGN KEY `{item.get('constraint') or ''}`",
                    })
                elif item["code"] in ("extra_not_null_column", "nullable_tighten"):
                    cursor.execute(
                        """select column_type from information_schema.columns
                           where table_schema=%s and table_name=%s and column_name=%s""",
                        (schema, item["table"], item["column"]))
                    row = cursor.fetchone()
                    row = {str(key).lower(): value for key, value in (row or {}).items()}
                    column_type = str(row.get("column_type") or "")
                    plan.append({
                        "action": "drop_not_null", "table": item["table"], "column": item["column"],
                        "column_type": column_type,
                        "sql": f"ALTER TABLE `{schema}`.`{item['table']}` MODIFY COLUMN `{item['column']}` {column_type} NULL",
                    })
                else:
                    plan.append({"action": "deferred_to_sync", "table": item["table"],
                                 "column": item.get("column") or "", "code": item["code"]})
            executable = [step for step in plan if step["action"] in ("drop_foreign_key", "drop_not_null")]
            if not confirm:
                return {"dry_run": True, "plan": plan, "executable": len(executable)}
            backup: Dict[str, str] = {}
            for table in {step["table"] for step in executable}:
                cursor.execute(f"SHOW CREATE TABLE `{schema}`.`{table}`")
                row = cursor.fetchone()
                backup[table] = str(list(row.values())[-1]) if row else ""
            empty = [table for table, ddl in backup.items() if not str(ddl).strip()]
            if empty:
                raise HTTPException(status_code=409, detail={
                    "code": "migration_backup_incomplete",
                    "message": "读不到表的建表语句，已中止：不会在没有备份的情况下改结构",
                    "tables": empty,
                })
    finally:
        conn.close()

    # MySQL 的 DDL 不是事务性的：先写「进行中」记录，崩了也能看到改了哪些。
    log_id = _insert_target_migration_log(
        int(project_id), int(target_id), target, schema, executable, backup, status="pending")
    try:
        conn2 = pymysql.connect(
            **params, connect_timeout=5,
        )
        try:
            with conn2.cursor() as cursor2:
                for step in executable:
                    cursor2.execute(step["sql"])
            conn2.commit()
        finally:
            conn2.close()
    except Exception as exc:
        _finish_target_migration_log(log_id, status="failed", error=str(exc))
        raise
    _finish_target_migration_log(log_id, status="applied")
    return {"dry_run": False, "applied": executable, "deferred": [s for s in plan if s["action"] == "deferred_to_sync"],
            "backup": backup, "log_id": log_id}


def _target_has_active_sync(project_id: int, target_id: int) -> bool:
    """目标上还有同步批次在跑时不允许改结构，避免边写边删约束。"""

    with db_conn() as conn:
        row = conn.execute(
            """
            select count(*) as n
            from release_tasks t join release_batches b on b.id = t.batch_id
            where b.project_id=? and t.target_id=? and b.status in ('running','pending','queued')
            """,
            (int(project_id), int(target_id)),
        ).fetchone()
    return bool(row and int(row["n"] or 0))


def _ensure_target_migration_table() -> None:
    with db_conn() as conn:
        conn.execute(
            """
            create table if not exists target_structure_migrations (
                id serial primary key,
                project_id bigint not null,
                target_id bigint not null,
                target_key text not null,
                schema_name text not null,
                applied jsonb not null,
                backup jsonb not null,
                status text not null default 'applied',
                error_message text,
                created_at text not null)
            """
        )


def _insert_target_migration_log(
    project_id: int, target_id: int, target: Dict[str, Any], schema: str,
    applied: list, backup: Dict[str, Any], *, status: str,
) -> int:
    _ensure_target_migration_table()
    with db_conn() as conn:
        cursor = conn.execute(
            """
            insert into target_structure_migrations
                (project_id,target_id,target_key,schema_name,applied,backup,status,error_message,created_at)
            values (?,?,?,?,?,?,?,?,?)
            """,
            (int(project_id), int(target_id), str(target.get("target_key") or ""), schema,
             json.dumps(applied, ensure_ascii=False), json.dumps(backup, ensure_ascii=False),
             status, None, now_iso()),
        )
        return int(cursor.lastrowid)


def _finish_target_migration_log(log_id: int, *, status: str, error: str | None = None) -> None:
    with db_conn() as conn:
        conn.execute(
            "update target_structure_migrations set status=?, error_message=? where id=?",
            (status, error, int(log_id)),
        )


@app.post("/api/v1/application/targets/{target_id}/structure-migrate")
async def migrate_target_structure(project_id: int, target_id: int, request: Request, payload: Dict[str, Any] | None = None):
    """执行结构预检里的 auto 项：只删旧外键、放开 NOT NULL，不动任何数据行。

    默认 dry-run（返回将执行的语句与备份内容），传 {"confirm": true} 才落库。
    review 项存在时直接 409：迁移器不做破坏性变更。
    """

    from psycopg import sql

    body = payload or {}
    confirm = bool(body.get("confirm"))
    target = get_target_detail(int(project_id), int(target_id))
    if not target:
        raise HTTPException(status_code=404, detail="同步目标不存在")
    target_type = str(target.get("target_type") or "").strip().lower()
    if target_type not in {"postgresql", "mysql"}:
        raise HTTPException(status_code=400, detail="当前只支持 PostgreSQL / MySQL 目标的结构迁移")
    if _target_has_active_sync(int(project_id), int(target_id)):
        raise HTTPException(status_code=409, detail={
            "code": "target_busy",
            "message": "该目标还有同步任务在执行，等它结束后再迁移结构",
        })

    preflight = await _target_structure_report(project_id, target_id, request=request, refresh=True)
    report_data = preflight.data or {}
    if report_data.get("status") in {"unknown", "unreachable"} or report_data.get("code") in {"plan_outdated", "plan_compile_failed"}:
        raise HTTPException(status_code=409, detail={
            "code": report_data.get("code") or "target_structure_not_ready",
            "message": report_data.get("hint") or "暂时无法确认目标结构",
        })
    report = preflight.data if hasattr(preflight, "data") else {}
    if report.get("review"):
        raise HTTPException(status_code=409, detail={
            "code": "target_structure_needs_review",
            "message": "存在需要人工确认的结构变更，迁移器只处理可自动项",
            "review": report["review"],
        })
    auto = report.get("auto") or []
    if not auto:
        return BaseResponse(message="目标结构无需迁移", data={"applied": [], "dry_run": True})
    if target_type == "mysql":
        result = await __import__("asyncio").to_thread(
            _migrate_mysql_target, project_id=int(project_id), target_id=int(target_id),
            target=target, report=report, confirm=confirm,
        )
        from .targets.preflight_profiles import invalidate
        await asyncio.to_thread(invalidate, db_conn, project_id, target_id)
        return BaseResponse(message="目标结构已迁移" if confirm else "迁移预演", data=result)

    config = target.get("config") or {}
    auth = target.get("auth_config") or {}
    schema = str(config.get("schema") or "public")

    import psycopg

    from .targets.plugins.postgresql.driver import postgresql_connection_params

    def connect():
        return psycopg.connect(**postgresql_connection_params(target), connect_timeout=5)

    plan = []
    for item in auto:
        if item["code"] == "legacy_relation_fk":
            plan.append({
                "action": "drop_constraint", "table": item["table"],
                "constraint": item.get("constraint") or "",
                "sql": f'ALTER TABLE "{schema}"."{item["table"]}" DROP CONSTRAINT "{item.get("constraint") or ""}"',
            })
        elif item["code"] in ("extra_not_null_column", "nullable_tighten"):
            plan.append({
                "action": "drop_not_null", "table": item["table"], "column": item["column"],
                "sql": f'ALTER TABLE "{schema}"."{item["table"]}" ALTER COLUMN "{item["column"]}" DROP NOT NULL',
            })
        else:
            # missing_table / missing_column / type_widen 由同步执行时自动收敛，不在这里做 DDL。
            plan.append({"action": "deferred_to_sync", "table": item["table"],
                         "column": item.get("column") or "", "code": item["code"]})

    executable = [step for step in plan if step["action"] in ("drop_constraint", "drop_not_null")]
    if not confirm:
        return BaseResponse(data={"dry_run": True, "plan": plan, "executable": len(executable),
                                  "backup": "确认后会先把约束定义存入 data_sync.target_structure_migrations"})

    backup: Dict[str, str] = {}
    with connect() as conn:
        for step in executable:
            if step["action"] == "drop_constraint":
                row = conn.execute(
                    """
                    select pg_get_constraintdef(pc.oid)
                    from pg_constraint pc
                    join pg_class c on c.oid = pc.conrelid
                    join pg_namespace n on n.oid = c.relnamespace
                    where n.nspname=%s and c.relname=%s and pc.conname=%s
                    """,
                    (schema, step["table"], step["constraint"]),
                ).fetchone()
                if row:
                    backup[f'{step["table"]}.{step["constraint"]}'] = str(row[0])
    missing = [f'{step["table"]}.{step["constraint"]}' for step in executable
               if step["action"] == "drop_constraint" and f'{step["table"]}.{step["constraint"]}' not in backup]
    if missing:
        raise HTTPException(status_code=409, detail={
            "code": "migration_backup_incomplete",
            "message": "有外键在预检后消失或读不到定义，已中止：不会在没有备份的情况下删约束",
            "constraints": missing,
        })

    log_id = _insert_target_migration_log(int(project_id), int(target_id), target, schema,
                                          executable, backup, status="pending")
    try:
        with connect() as conn:
            for step in executable:
                if step["action"] == "drop_constraint":
                    conn.execute(sql.SQL("alter table {}.{} drop constraint {}").format(
                        sql.Identifier(schema), sql.Identifier(step["table"]), sql.Identifier(step["constraint"])))
                else:
                    conn.execute(sql.SQL("alter table {}.{} alter column {} drop not null").format(
                        sql.Identifier(schema), sql.Identifier(step["table"]), sql.Identifier(step["column"])))
            conn.commit()
    except Exception as exc:
        _finish_target_migration_log(log_id, status="failed", error=str(exc))
        raise
    _finish_target_migration_log(log_id, status="applied")

    from .targets.preflight_profiles import invalidate
    await asyncio.to_thread(invalidate, db_conn, project_id, target_id)
    return BaseResponse(message="目标结构已迁移", data={
        "dry_run": False, "applied": executable, "deferred": [s for s in plan if s["action"] == "deferred_to_sync"],
        "backup": backup,
    })


@app.get("/api/v1/application/targets/{target_id}/structure-migrations")
async def list_target_structure_migrations(project_id: int, target_id: int, limit: int = 5):
    """迁移记录（含备份语句），给页面上的「迁移记录」看回滚用。"""

    _ensure_target_migration_table()
    with db_conn() as conn:
        rows = conn.execute(
            """
            select id,status,schema_name,applied,backup,error_message,created_at
            from target_structure_migrations
            where project_id=? and target_id=?
            order by id desc limit ?
            """,
            (int(project_id), int(target_id), max(1, min(int(limit or 5), 20))),
        ).fetchall()
    items = []
    for row in rows:
        def _load(value):
            if isinstance(value, str):
                try:
                    return json.loads(value)
                except json.JSONDecodeError:
                    return value
            return value
        items.append({
            "id": int(row["id"]), "status": str(row["status"] or ""),
            "schema": str(row["schema_name"] or ""),
            "applied": _load(row["applied"]), "backup": _load(row["backup"]),
            "error": row["error_message"], "created_at": str(row["created_at"] or ""),
        })
    return BaseResponse(data={"items": items})


@app.post("/api/v1/application/targets/{target_id}/test")
async def test_target(project_id: int, target_id: int, payload: Dict[str, Any] | None = None):
    """测试**已保存**目标（列表行、一键同步历史入口用它）。"""

    try:
        data = await run_target_connection_test(project_id, target_id)
        return BaseResponse(message="发布目标连接测试成功", data=data)
    except HTTPException:
        raise
    except Exception as exc:
        return BaseResponse(code=400, success=False, message=f"发布目标连接测试失败: {exc}", data={"target_id": target_id, "status": "failed"})


@app.post("/api/v1/application/targets/test")
async def test_target_by_payload(project_id: int, payload: Dict[str, Any]):
    """按**当前填写的内容**测试连接（不需要先保存）。

    用户改了表单还没保存时，「测试连接」必须测他眼前这份配置，而不是库里那份旧的。
    """

    try:
        data = await test_target_payload(project_id, dict(payload or {}))
        return BaseResponse(message=data.get("note") or "连接测试通过", data=data)
    except HTTPException:
        raise
    except Exception as exc:
        return BaseResponse(
            code=400,
            success=False,
            message=f"发布目标连接测试失败: {exc}",
            data={
                "target_id": payload.get("target_id") if isinstance(payload, dict) else None,
                "status": "failed",
            },
        )


@app.delete("/api/v1/application/targets/{target_id}")
async def delete_target(project_id: int, target_id: int, force: bool = False):
    """删除发布目标。

    保护历史：该目标已被同步记录引用（release_tasks / release_results）时默认**拒绝**
    并建议「停用」；确要删除需显式 ``force=true``。删除主目标后会把同项目最早的活动目标提为主目标。
    """

    with db_conn() as conn:
        row = conn.execute(
            "select * from publish_targets where project_id=? and id=?",
            (project_id, target_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="发布目标不存在")
        target = row_to_dict(row)
        used_tasks = conn.execute(
            "select count(*) as total from release_tasks where target_id=?", (target_id,)
        ).fetchone()
        used_results = conn.execute(
            "select count(*) as total from release_results where target_id=?", (target_id,)
        ).fetchone()
        usage_count = int((used_tasks or {})["total"] or 0) + int((used_results or {})["total"] or 0)
        if usage_count and not force:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "target_in_use",
                    "message": (
                        f"该目标已有 {usage_count} 条同步记录，删除会让历史记录找不到目标；"
                        "建议改为「停用」。确要删除请显式确认。"
                    ),
                    "usage_count": usage_count,
                    "target_id": target_id,
                },
            )
        was_primary = bool(target.get("is_primary"))
        conn.execute(
            "delete from publish_targets where project_id=? and id=?", (project_id, target_id)
        )
        promoted: int | None = None
        if was_primary:
            next_row = conn.execute(
                "select id from publish_targets where project_id=? and is_active=1 order by id asc limit 1",
                (project_id,),
            ).fetchone()
            if next_row is not None:
                promoted = int(next_row["id"])
                conn.execute(
                    "update publish_targets set is_primary=1, updated_at=? where id=?",
                    (now_iso(), promoted),
                )
    message = "发布目标已删除"
    if promoted is not None:
        message += f"；已把目标 #{promoted} 提为主目标"
    return BaseResponse(
        message=message,
        data={"deleted_target_id": target_id, "promoted_target_id": promoted},
    )


@app.get("/api/v1/application/releases")
async def list_releases(
    project_id: int,
    status: str | None = None,
    namespace_id: int | None = None,
    page: int = 1,
    page_size: int = 20,
):
    sql = "select * from release_batches where project_id=?"
    params: list[Any] = [project_id]
    if status:
        sql += " and status=?"
        params.append(status)
    if namespace_id is not None:
        sql += " and namespace_id=?"
        params.append(namespace_id)
    sql += " order by id desc"
    with db_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    start = max(page - 1, 0) * page_size
    items = [public_release_batch_dict(row) for row in rows[start:start + page_size]]
    batch_ids = [int(item["id"]) for item in items if item.get("id") is not None]
    if batch_ids:
        placeholders = ",".join(["?"] * len(batch_ids))
        with db_conn() as conn:
            task_rows = conn.execute(
                f"select * from release_tasks where batch_id in ({placeholders}) order by id asc",
                batch_ids,
            ).fetchall()
            result_rows = conn.execute(
                f"select * from release_results where batch_id in ({placeholders}) order by id asc",
                batch_ids,
            ).fetchall()
            artifact_rows = conn.execute(
                f"select * from release_artifacts where batch_id in ({placeholders}) and artifact_type='sync_payload' order by id asc",
                batch_ids,
            ).fetchall()
            source_plan_rows = conn.execute(
                f"select batch_id,content from release_artifacts where batch_id in ({placeholders}) and artifact_type='publication_plan_snapshot' order by id asc",
                batch_ids,
            ).fetchall()
        from .release_source_summary import release_source_tables
        plans_by_batch = {}
        for source_plan_row in source_plan_rows:
            try:
                plans_by_batch[int(source_plan_row["batch_id"])] = json.loads(source_plan_row["content"])
            except (TypeError, ValueError):
                continue
        for batch_item in items:
            batch_item["source_tables"] = release_source_tables(batch_item.get("scope_config"), plans_by_batch.get(int(batch_item["id"])))
        from .release_source_summary import enrich_historical_source_labels
        with db_conn() as label_conn:
            enrich_historical_source_labels(label_conn, items, project_id)
        tasks_by_batch: dict[int, list[dict[str, Any]]] = {}
        results_by_batch: dict[int, list[dict[str, Any]]] = {}
        artifacts_by_batch: dict[int, list[dict[str, Any]]] = {}
        for task in task_rows:
            item = row_to_dict(task)
            tasks_by_batch.setdefault(int(item["batch_id"]), []).append(item)
        for result in result_rows:
            item = row_to_dict(result)
            results_by_batch.setdefault(int(item["batch_id"]), []).append(item)
        for artifact in artifact_rows:
            item = row_to_dict(artifact)
            artifacts_by_batch.setdefault(int(item["batch_id"]), []).append(item)
        for item in items:
            batch_id = int(item["id"])
            tasks = tasks_by_batch.get(batch_id, [])
            artifacts = artifacts_by_batch.get(batch_id, [])
            item.update(summarize_write_records(tasks, results_by_batch.get(batch_id, [])))
            ai_summary = summarize_release_ai(item, tasks, artifacts)
            if ai_summary:
                item["ai_structuring_summary"] = ai_summary
    return BaseResponse(data={"items": items, "total": len(rows), "page": page, "page_size": page_size})


ONN_ACTIVE_STATUSES = ("pending", "running")
ONN_ATTENTION_STATUSES = ("failed", "partially_completed")


def summarize_onn_sync_runs(
    project_id: int,
    limit: int = 6,
    *,
    run_mode: str = "one_click",
) -> dict[str, Any]:
    """ONN 一键同步的**轻量摘要**（左栏「同步任务」胶囊的第二数据源）。

    背景（2026-10-21 用户报障）：一键同步的「本体结构/ontomap/术语/知识」步骤只写
    `onn_sync_runs`，**不创建 ReleaseBatch**（只有「对象/关系数据」步骤才建批次）；
    胶囊此前只读 release_batches，于是结构阶段"正在同步"时左栏完全没有提示。

    **口径必须与插件的「一键同步历史」一致**（用户 2026-10-21 反馈左栏与历史对不上）：
    只取 `run_mode='one_click'`，单步/子项同步（`single_step`）不进胶囊——
    它们不是"一键同步记录"，否则会出现历史里没有、左栏却有的条目。

    这里只投影胶囊需要的字段（不 join 任务/结果），步骤态只取**当前步骤**；
    进行中优先、其次最新。
    """

    window = max(int(limit), 1)
    with db_conn() as conn:
        rows = conn.execute(
            "select id, run_code, run_mode, status, progress_percent, namespace_id, target_id, "
            "created_at, started_at, completed_at, updated_at, error_message "
            "from onn_sync_runs where project_id=? and run_mode=? order by "
            "case when status in (?, ?) then 0 else 1 end, id desc limit ?",
            (project_id, run_mode, *ONN_ACTIVE_STATUSES, window),
        ).fetchall()
        run_ids = [int(row["id"]) for row in rows if row["id"] is not None]
        steps_by_run: dict[int, list[dict[str, Any]]] = {}
        if run_ids:
            placeholders = ",".join("?" for _ in run_ids)
            step_rows = conn.execute(
                "select run_id, step_key, label, status, progress_percent "
                f"from onn_sync_run_steps where run_id in ({placeholders}) "
                "order by run_id asc, step_index asc, id asc",
                run_ids,
            ).fetchall()
            for step_row in step_rows:
                step = row_to_dict(step_row)
                steps_by_run.setdefault(int(step["run_id"]), []).append(step)
    items: list[dict[str, Any]] = []
    for row in rows:
        data = row_to_dict(row)
        steps = steps_by_run.get(int(data["id"]), [])
        # 当前步骤优先取「正在执行」，其次「失败的那一步」（否则一个失败 run 会显示成
        # 最后一个被跳过的步骤，用户看不出卡在哪）；都没有再退回最后一个非 pending 步骤。
        current = next((step for step in steps if str(step.get("status")) == "running"), None)
        if current is None:
            current = next((step for step in steps if str(step.get("status")) == "failed"), None)
        if current is None and steps:
            current = next(
                (
                    step
                    for step in reversed(steps)
                    if str(step.get("status")) in {"completed", "partially_completed", "skipped"}
                ),
                steps[-1],
            )
        current = current or {}
        items.append({
            "kind": "onn",
            "id": data.get("id"),
            "run_code": data.get("run_code"),
            "run_mode": data.get("run_mode"),
            "status": data.get("status"),
            "progress_percent": int(data.get("progress_percent") or 0),
            "current_step": current.get("label") or current.get("step_key") or "",
            "current_step_status": current.get("status") or "",
            "current_step_progress": int(current.get("progress_percent") or 0),
            "namespace_id": data.get("namespace_id"),
            "target_id": data.get("target_id"),
            "created_at": data.get("created_at"),
            "started_at": data.get("started_at"),
            "completed_at": data.get("completed_at"),
            "updated_at": data.get("updated_at"),
            "error_message": str(data.get("error_message") or "")[:300],
        })
    active_count = sum(
        1 for item in items if str(item["status"]) in ONN_ACTIVE_STATUSES
    )
    failed_count = sum(
        1 for item in items if str(item["status"]) in ONN_ATTENTION_STATUSES
    )
    return {
        "onn_items": items,
        "onn_active_count": active_count,
        "onn_failed_count": failed_count,
        "onn_total": len(items),
    }


@app.get("/api/v1/application/releases/active-summary")
async def summarize_release_batches(project_id: int, limit: int = 6, include_source_tables: bool = True):
    """数据同步任务的**轻量摘要**：状态计数 + 最近若干批次 + ONN 一键同步。

    为什么单独开一个口子（2026-10-11）：主系统左栏「数据同步」行右侧要挂一个
    「同步任务」胶囊并轮询（15s 一次）。走 `/releases` 全量接口每次都要额外 join
    release_tasks / release_results / release_artifacts 再做写入记录汇总，
    批次按「进行中优先、其次最新」分页，只对当前页的活动批次批量补阶段和暂存计数。
    列表轮询省略来源清单，避免反复读取冻结的发布计划。

    2026-10-21 用户反馈"左栏与一键同步历史对不上"，两处口径修正：
    1. 补充 ONN 一键同步（`summarize_onn_sync_runs`，仅 `run_mode='one_click'`）；
    2. **排除 ONN 一键同步内部的数据批次**（「对象/关系数据」步骤会建一个名为
       「一键数据同步」的 ReleaseBatch）：它已经在 ONN 行里体现，再单独列一条
       就会出现"同一次同步显示两遍、进行中计数变 2"的错位。
    """

    active_statuses = ("running", "queued", "pending")
    # Suppress only an explicitly linked batch whose one_click wrapper is exposed
    # below. Time windows can hide another concurrent batch; legacy unlinked
    # batches remain visible rather than guessing their ownership.
    not_onn_internal_batch = (
        " not exists ("
        " select 1 from onn_sync_runs r join onn_sync_run_steps s on s.run_id=r.id"
        " where r.project_id=b.project_id"
        " and s.project_id=b.project_id and s.step_key='data'"
        " and r.run_mode='one_click'"
        " and coalesce(nullif(s.result_payload,'')::jsonb->>'batch_id',"
        "              nullif(s.summary,'')::jsonb->>'batch_id')=b.id::text"
        ")"
    )
    with db_conn() as conn:
        counts = conn.execute(
            "select b.status, count(*) as c from release_batches b "
            f"where b.project_id=? and{not_onn_internal_batch} group by b.status",
            (project_id,),
        ).fetchall()
        rows = conn.execute(
            "select b.* from release_batches b "
            f"where b.project_id=? and{not_onn_internal_batch} order by "
            "case when b.status in (?, ?, ?) then 0 else 1 end, b.id desc limit ?",
            (project_id, *active_statuses, max(int(limit), 1)),
        ).fetchall()
        listed_ids = [row["id"] for row in rows]
        live_stages = {}
        blocked_ids = set()
        if listed_ids:
            failed_tasks = conn.execute("""select batch_id,status,coalesce(summary#>'{records,failure}',
                summary#>'{record_counts,failure}',summary->'failure') as failure from release_tasks
                cross join lateral (select nullif(runtime_summary,'')::jsonb as summary) r
                where status='failed' and batch_id=any(?::int[])""", (listed_ids,)).fetchall()
            blocked_ids = {r["batch_id"] for r in failed_tasks if needs_new_source_plan(
                {"status": r["status"], "runtime_summary": {"failure": r["failure"]}})}
            live_rows = conn.execute(
                """select distinct on (batch_id) batch_id,
                          coalesce(stage->>'relation_substage_label', stage->>'label') as label,
                          stage->>'detail' as detail,
                          stage->'source_rows_read' as source_rows_read,
                          stage->'api_page' as api_page, stage->'api_rows_received' as api_rows_received,
                          stage->'api_source_total' as api_source_total,
                          case when status='running' then stage->'record_progress' end as records,
                          extraction as extraction_progress
                   from release_tasks
                   cross join lateral (select nullif(runtime_summary,'')::jsonb as summary) r
                   cross join lateral (select summary->'progress_stage' as stage) s
                   cross join lateral (select coalesce(stage->'extraction_progress', summary->'ai_structuring',
                                                 summary#>'{records,llm_structuring}') as extraction) e
                   where batch_id=any(?::int[])
                     and ((status='running' and stage->>'key' is not null) or extraction is not null)
                   order by batch_id, (status='running') desc, updated_at desc, id desc""", (listed_ids,),
            ).fetchall()
            live_stages = {row["batch_id"]: row for row in live_rows}
        # 同步开发执行也是同步任务的一类来源；这里只取 DAG 执行，脚本发布/试运行留在同步开发页。
        execution_rows = conn.execute(
            """select id,kind,status,error_message,created_at,updated_at
               from execution_tasks where project_id=? and kind='dag'
               order by created_at desc limit ?""",
            (project_id, max(int(limit), 1)),
        ).fetchall()

    by_status = {str(row["status"]): int(row["c"] or 0) for row in counts}
    execution_by_status: dict[str, int] = {}
    for row in execution_rows:
        key = str(row["status"] or "")
        execution_by_status[key] = execution_by_status.get(key, 0) + 1
    active_count = sum(by_status.get(status, 0) for status in active_statuses)
    summary_items = [public_release_batch_dict(row) for row in rows]
    for item in summary_items:
        if item["id"] in blocked_ids:
            item["needs_new_source_plan"] = True
        if live := live_stages.get(item["id"]):
            if item["status"] in active_statuses:
                item.update(current_stage_label=live["label"], current_stage_detail=live["detail"], source_rows_read=live["source_rows_read"])
                if live["api_page"] is not None:
                    item.update(api_page=live["api_page"], api_rows_received=live["api_rows_received"],
                                api_source_total=live["api_source_total"])
            if progress := extraction_progress(live["extraction_progress"]):
                item["extraction_progress"] = progress
            records = live["records"] or {}
            for kind in ("objects", "relations"):
                for field, prefix in (("processed", "staged"), ("synced", "written"), ("released", "released")):
                    counts = [row.get(field) for row in records.get(kind, [])]
                    if counts and all(type(n) is int and n >= 0 for n in counts):
                        item[f"{prefix}_{kind}"] = sum(counts)
    from .release_source_summary import release_source_tables, enrich_historical_source_labels
    ids = [int(item['id']) for item in summary_items]
    if ids and include_source_tables:
        with db_conn() as source_conn:
            frozen_rows = source_conn.execute("select batch_id,content from release_artifacts where batch_id=any(?::int[]) and artifact_type='publication_plan_snapshot' order by id", (ids,)).fetchall()
            plans = {}
            for frozen in frozen_rows:
                try:
                    plans[int(frozen['batch_id'])] = json.loads(frozen['content'])
                except (TypeError, ValueError):
                    continue
            for item in summary_items:
                item['source_tables'] = release_source_tables(item.get('scope_config'), plans.get(int(item['id'])))
            enrich_historical_source_labels(source_conn, summary_items, project_id)
    return BaseResponse(
        data={
            "items": summary_items,
            "active_count": active_count,
            "failed_count": by_status.get("failed", 0) + by_status.get("partially_completed", 0),
            "status_counts": by_status,
            "total": sum(by_status.values()),
            "execution_items": [
                {**dict(row), "name": "自定义流程执行", "progress_percent": 0}
                for row in execution_rows
            ],
            "execution_active_count": sum(
                execution_by_status.get(status, 0) for status in active_statuses
            ),
            "execution_failed_count": execution_by_status.get("failed", 0),
            "execution_status_counts": execution_by_status,
            "execution_total": sum(execution_by_status.values()),
            **summarize_onn_sync_runs(project_id, limit),
        }
    )


def resolve_batch_scope_namespace(
    *,
    project_id: int,
    payload_namespace_id: int | None,
    scope_config: dict[str, Any],
    namespace_resolver: Any = None,
) -> str | None:
    """批次 `scope_config` 缺命名空间时，解析出应当使用的对象身份命名空间。

    对象 id 形如 `{namespace}_Class:{key}`：命名空间一旦不一致，同一目标上同一批源行会
    生成**两套身份**（upsert 按 object_id 匹配，互不覆盖）。

    - `scope_config["namespace"]` 已给出（手动一键同步路径）：原样返回，不做任何解析；
    - 缺失（自动触发 `on_ontology_change` / 定时触发等由主服务创建的批次）：按
      **项目默认命名空间**解析（与手动路径不选命名空间时的默认值一致），
      **绝不回退本体命名空间**（真机 196：回退到 `project_196_ontology` 与手动
      `test091701libo` 并存 → 目标端 10 张业务表各翻倍、共 1706 行重复身份）。
    """

    existing = str((scope_config or {}).get("namespace") or "").strip()
    if existing:
        return existing
    resolver = namespace_resolver
    if resolver is None:
        def resolver(namespace_id: int | None) -> str | None:  # type: ignore[misc]
            resolved_id = default_namespace_id_for_project(project_id, namespace_id)
            row = get_namespace_row(project_id, resolved_id) if resolved_id else None
            name = str((row or {}).get("name") or "").strip()
            if name:
                scope_config["namespace"] = name
                if resolved_id:
                    scope_config.setdefault("namespace_id", int(resolved_id))
            return name or None

    return resolver(payload_namespace_id)


@app.post("/api/v1/application/releases")
async def create_release(
    project_id: int,
    payload: ReleaseBatchPayload,
    request: Request = None,
):
    created_at = now_iso()
    batch_code = f"SYNC-{datetime.now().strftime('%Y%m%d')}-{uuid4().hex[:8].upper()}"
    scope_config = dict(payload.scope_config or {})
    # 对象 id 前缀 `{namespace}_Class:{key}` 必须与手动一键同步**同一套命名空间**：
    # 批次没带 namespace 时（自动触发 on_ontology_change / 定时触发等由主服务创建的批次）
    # 按**项目默认命名空间**解析并注入，绝不静默回退本体命名空间。
    # 真机缺陷（2026-09-20，196 → MySQL 56）：自动批次 scope_config 无 namespace →
    # 计划 publish_namespace 回退成本体命名空间 `project_196_ontology`，与手动一键同步的
    # 目标命名空间 `test091701libo` 并存 → 目标端 10 张业务表**全部翻倍**（1706 行重复身份）。
    if not str(scope_config.get("namespace") or "").strip():
        resolved_namespace_name = resolve_batch_scope_namespace(
            project_id=project_id,
            payload_namespace_id=payload.namespace_id,
            scope_config=scope_config,
        )
        if resolved_namespace_name:
            scope_config["namespace"] = resolved_namespace_name
    runtime_scope_config = dict(payload.scope_config or {})
    if scope_config.get("namespace") and not str(runtime_scope_config.get("namespace") or "").strip():
        # 运行时上下文（主服务侧 `_resolve_publish_namespace`）也要看到同一个命名空间，
        # 否则计划里的 publish_namespace 仍会回退本体命名空间。
        runtime_scope_config["namespace"] = str(scope_config["namespace"])
    raw_project_sync_policy = scope_config.get("sync_execution_policy")
    project_sync_policy: dict[str, Any] | None = None
    if isinstance(raw_project_sync_policy, Mapping):
        try:
            project_sync_policy, _project_sync_policy_revision = normalize_target_sync_execution_policy(
                raw_project_sync_policy
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "invalid_project_sync_execution_policy",
                    "message": str(exc),
                },
            ) from exc
        scope_config["sync_execution_policy"] = project_sync_policy
    dispatch_key = str(scope_config.get("api_source_dispatch_key") or "").strip()
    if dispatch_key and not payload.target_ids:
        raise HTTPException(
            status_code=422,
            detail="scheduled API source release requires at least one explicit target",
        )
    targets = get_available_targets(project_id, payload.target_ids or None)
    if any(t.get("target_type") == "platform" for t in targets) and (
        len(targets) != 1 or not payload.target_ids or dispatch_key or project_sync_policy or
        payload.scope_type != "full" or payload.source_type != "data_sync" or scope_config.get("execution_tuning")
    ):
        raise HTTPException(409, "原生目标需要独立的手动全量批次")
    if payload.source_type == "data_sync":
        targets = [target for target in targets if is_data_release_target(target)]
        if not targets:
            # 2026-11-04：只选了问数/语义目标时，ReleaseBatch 没有可绑定的数据发布目标。
            # 以前这里继续走 bind_publication_plan_targets 抛 ValueError → FastAPI 500 非 JSON；
            # 改成明确的 422，告诉用户问数同步走语义/JSONRule 通道，不走数据同步批次。
            raise HTTPException(
                status_code=422,
                detail=(
                    "所选目标不是数据发布目标（问数系统请使用语义/JSONRule 同步，"
                    "不走数据同步 ReleaseBatch）。"
                ),
            )
    if dispatch_key:
        requested_target_ids = {int(value) for value in payload.target_ids}
        resolved_target_ids = {int(target["id"]) for target in targets if target.get("id") is not None}
        if resolved_target_ids != requested_target_ids:
            raise HTTPException(
                status_code=422,
                detail="scheduled API source release contains unavailable publication targets",
            )
    target_summary: list[dict[str, Any]] = []
    skipped_target_policies: list[dict[str, Any]] = []
    for row in targets:
        skip_reason = target_sync_execution_skip_reason(row, project_sync_policy)
        if skip_reason is not None:
            skipped_target_policies.append(skip_reason)
            continue
        snapshot = release_target_snapshot_with_sync_execution_policy(row, project_sync_policy)
        tuning = scope_config.get('execution_tuning')
        if isinstance(tuning, dict):
            # 本次任务调优写入冻结目标快照，不回写连接，也不改变删除/DDL 规则。
            from .api.schemas import SyncRuntimeTuning
            values = SyncRuntimeTuning.model_validate(tuning).model_dump()
            capabilities = target_sync_execution_capabilities(str(row['target_type']))
            if any(capabilities.get(limit) and values[field] > int(capabilities[limit])
                   for field, limit in (('batch_size', 'max_batch_size'), ('max_parallelism', 'max_parallelism'))):
                raise HTTPException(422, '本次高级设置超出目标插件支持范围，请降低批量或并发')
            config = dict(snapshot.get('config') or {})
            policy, _ = normalize_target_sync_execution_policy(config.get('sync_execution_policy'))
            policy.update({k: values[k] for k in ('batch_size', 'max_parallelism')})
            checked = validate_target_sync_execution_policy(policy, capabilities)
            if not checked['allowed']:
                raise HTTPException(422, '本次高级设置超出目标插件支持范围，请降低批量或并发')
            config['sync_execution_policy'] = checked['policy']
            snapshot['config'] = config
            snapshot['sync_execution_policy'] = {**dict(snapshot.get('sync_execution_policy') or {}),
                'policy': checked['policy'], 'policy_revision': checked['policy_revision']}
        target_summary.append(snapshot)
    expected_destinations = scope_config.get("api_destination_fingerprints")
    if expected_destinations is not None:
        actual = {str(t["id"]): public_target_dict(t).get("destination_fingerprint") for t in target_summary}
        if actual != expected_destinations:
            raise HTTPException(409, detail={"code": "api_destination_changed", "retryable": False,
                "message": "派发冻结后目标位置发生变化，请按当前目标重新派发。"})
    if project_sync_policy is not None and not target_summary:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_target_enabled_for_sync_trigger",
                "message": "当前项目策略下没有可执行的目标系统，请检查目标启用状态和触发方式",
                "project_trigger": project_sync_policy["trigger"],
                "skipped_targets": skipped_target_policies,
            },
        )
    if skipped_target_policies:
        scope_config["target_sync_policy_skipped_targets"] = skipped_target_policies
    ns_id = payload.namespace_id or scope_config.get('namespace_id')
    if not ns_id and scope_config.get('namespace') and payload.source_type == 'data_sync':
        m3_ids = [row["id"] for row in target_summary if row["target_type"] in {"m3", "onn"}]
        namespace = get_namespace_row(project_id, namespace_name=scope_config['namespace'],
                                      target_id=m3_ids[0] if len(m3_ids) == 1 else None)
        ns_id = namespace['id'] if namespace else None
    if ns_id and payload.source_type == 'data_sync' and not scope_config.get('target_source_window') and not dispatch_key:
        from .target_scope_baselines import target_read_window
        selected_ids = {row.get('id') for row in target_summary}
        with db_conn() as conn:
            window = target_read_window(conn, project_id, ns_id, [t for t in targets if t.get('id') in selected_ids],
                selected_classes=scope_config.get('selected_classes'), include_related_classes=scope_config.get('include_related_classes',True))
        scope_config['target_source_window'] = runtime_scope_config['target_source_window'] = window
    initial_publication_plan: dict[str, Any] = {}
    if request is not None and request.headers.get("x-plugin-runtime-context-url"):
        context = await hydrate_runtime_context(
            request,
            project_id,
            scope_type=payload.scope_type,
            scope_config=runtime_scope_config,
            runtime_mode="execution",
            strict=True,
        )
        initial_publication_plan = publication_plan_from_runtime_context(
            context or {},
            require_published_candidate=True,
        )
        initial_publication_plan = bind_publication_plan_targets(
            initial_publication_plan,
            target_summary,
        )
        _validate_publication_plan_scope(
            project_id,
            {
                "project_id": project_id,
                "scope_type": payload.scope_type,
                "scope_config": scope_config,
            },
            initial_publication_plan,
        )
        api_sync_scope = scope_config.get("api_source_sync")
        api_resource_ids = []
        if isinstance(api_sync_scope, dict):
            raw_resource_ids = api_sync_scope.get("resource_ids")
            if isinstance(raw_resource_ids, list):
                api_resource_ids.extend(str(item or "").strip() for item in raw_resource_ids)
            if api_sync_scope.get("resource_id"):
                api_resource_ids.append(str(api_sync_scope.get("resource_id") or "").strip())
            for item in api_sync_scope.get("resources") or []:
                if isinstance(item, dict) and item.get("resource_id"):
                    api_resource_ids.append(str(item.get("resource_id") or "").strip())
        api_resource_ids = list(dict.fromkeys(item for item in api_resource_ids if item))
        if dispatch_key and api_resource_ids and not scope_config.get("selected_classes"):
            try:
                resource_classes = api_source_resource_selected_classes(initial_publication_plan, api_resource_ids,
                    api_sync_scope.get("resource_binding_ids") or [api_sync_scope.get("resource_binding_id")])
            except ValueError as exc:
                raise HTTPException(409, detail={"code": "api_source_scope_ambiguous", "message": str(exc),
                    "required_action": "check_source_binding", "retryable": False}) from exc
            if resource_classes:
                scope_config["selected_classes"] = resource_classes
        await verify_batch_destinations(project_id, initial_publication_plan, target_summary, scope_config)
    rebuild_request_key = str(scope_config.get('identity_rebuild_request_key') or '')
    if rebuild_request_key:
        from app.identity_rebuild import complete_scope

        if (not re.fullmatch(r'[0-9a-f]{64}', rebuild_request_key)
                or not (initial_publication_plan.get('ontology') or {}).get('identity_rebuild_namespace')
                or payload.scope_type != 'full' or len(target_summary) != 1 or dispatch_key
                or not complete_scope(initial_publication_plan, scope_config)):
            raise HTTPException(422, '身份重建批次请求键需要已冻结的单目标全量计划')
        expected_destination = scope_config.get('identity_rebuild_destination_fingerprint')
        if expected_destination:
            from app.identity_rebuild import rebuild_destination

            destination = rebuild_destination(initial_publication_plan, runtime_release_target_snapshot(target_summary[0]), inspected=True)
            if not destination or destination.rsplit(':', 1)[-1] != expected_destination:
                raise HTTPException(409, detail={
                    'code': 'rebuild_scope_changed', 'message': '目标空间已变化，请重新预览同步范围。',
                })
        generation = scope_config.get("identity_initialization_generation")
        if generation:
            from app.identity_rebuild import _model_contract
            from app.targets.destination import digest
            if generation != initial_publication_plan["ontology"].get("identity_rebuild_namespace") or not expected_destination:
                raise HTTPException(409, "目标初始化请求与本次发布的身份版本不一致")
            rebuild_request_key = digest([project_id, generation, expected_destination, _model_contract(initial_publication_plan)])
            scope_config["identity_rebuild_request_key"] = rebuild_request_key
    with db_conn() as conn:
        if rebuild_request_key:
            conn.execute('select pg_advisory_xact_lock(hashtextextended(?, 0))',
                         (f'identity-rebuild:{project_id}:{rebuild_request_key}',))
            existing = conn.execute(
                "select * from release_batches where project_id=? and scope_config::jsonb->>'identity_rebuild_request_key'=? order by id limit 1",
                (project_id, rebuild_request_key),
            ).fetchone()
            if existing:
                prior = public_release_batch_dict(existing)
                old_scope = prior.get('scope_config') or {}
                same_initialization = (scope_config.get("identity_initialization_generation") and
                    scope_config["identity_initialization_generation"] == initial_publication_plan["ontology"]["identity_rebuild_namespace"] and
                    old_scope.get("identity_initialization_generation") == scope_config["identity_initialization_generation"] and
                    expected_destination and old_scope.get("identity_rebuild_destination_fingerprint") == expected_destination)
                if ((old_scope != scope_config and not same_initialization) or
                        [item.get('id') for item in prior.get('target_summary', [])] != [target_summary[0]['id']]):
                    raise HTTPException(409, '身份重建请求键已绑定其他同步范围')
                return BaseResponse(message='身份重建同步批次已存在', data=prior)
        if dispatch_key:
            conn.execute(
                "select pg_advisory_xact_lock(hashtextextended(?, ?))",
                (f"api-source-dispatch:{project_id}:{dispatch_key}", 0),
            )
            existing = conn.execute(
                """
                select * from release_batches
                where project_id=? and scope_config::jsonb->>'api_source_dispatch_key'=?
                order by id asc limit 1
                """,
                (project_id, dispatch_key),
            ).fetchone()
            if existing:
                return BaseResponse(
                    code=200,
                    message="同步批次已存在",
                    data=public_release_batch_dict(existing),
                )
        cursor = conn.execute(
            """
            insert into release_batches
            (project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,progress_percent,namespace_id,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                project_id,
                batch_code,
                payload.name or f"数据同步批次 {batch_code}",
                payload.source_type,
                payload.scope_type,
                json.dumps(scope_config, ensure_ascii=False),
                json.dumps(target_summary, ensure_ascii=False),
                "draft",
                0,
                ns_id,
                created_at,
                created_at,
            ),
        )
        row = conn.execute("select * from release_batches where id=?", (cursor.lastrowid,)).fetchone()
    if initial_publication_plan:
        pin_publication_plan(int(row["id"]), initial_publication_plan)
        with db_conn() as conn:
            row = conn.execute(
                "select * from release_batches where id=?",
                (int(row["id"]),),
            ).fetchone()
    return BaseResponse(code=201, message="同步批次已创建", data=public_release_batch_dict(row))


@app.post("/api/v1/application/releases/preflight")
async def preflight_release(project_id: int, payload: ReleasePreflightPayload, request: Request):
    """数据同步批次创建前的通用发布预检。

    与 ONN 一键同步预检共用同一条检查链路（映射规则、身份冲突、关系连接等），
    并返回相同的公开结构（blockers/warnings/data_scope/identity_conflict_filter 等）；
    数据库目标等发布批次不解析 M3 目标、不做 M3 远端结构对比。
    """
    scope_config = dict(payload.scope_config or {})
    if payload.release_candidate_id:
        # 用户选择本体版本：注入执行上下文，主服务按所选版本生成冻结计划。
        scope_config["release_candidate_id"] = int(payload.release_candidate_id)
        scope_config["user_selected_release_candidate"] = True
    steps = release_scope_to_preflight_steps(payload.scope_type, scope_config)
    if 'data' in steps and not scope_config.get('api_source_sync') and not scope_config.get('target_source_window'):
        from .target_scope_baselines import target_read_window
        namespace = get_namespace_row(project_id, payload.namespace_id or scope_config.get('namespace_id'),
                                      namespace_name=scope_config.get('namespace'))
        if namespace:
            targets = [t for t in get_available_targets(project_id, payload.target_ids) if is_data_release_target(t)]
            with db_conn() as conn:
                scope_config['target_source_window'] = target_read_window(conn, project_id, namespace['id'], targets,
                    selected_classes=scope_config.get('selected_classes'), include_related_classes=scope_config.get('include_related_classes',True))
    normalized_scope = normalize_onn_data_scope(
        scope_config.get("selected_classes"),
        scope_config.get("class_row_limits"),
    )
    preflight_payload = OnnSyncRunPayload(
        steps=steps,
        run_mode="release_preflight",
        namespace_id=payload.namespace_id,
        identity_conflict_policy=payload.identity_conflict_policy,
        selected_classes=normalized_scope["selected_classes"],
        class_row_limits=normalized_scope["class_row_limits"],
        release_candidate_id=payload.release_candidate_id,
        issue_handling=payload.issue_handling,
    )
    preflight = await prepare_onn_sync_preflight(
        project_id,
        preflight_payload,
        request,
        enforce_no_active_run=False,
        allow_unresolved_identity_conflict_choice=True,
        require_m3_target=False,
        scope_type=payload.scope_type or "full",
        scope_config=scope_config,
    )
    public_preflight = {
        key: value for key, value in preflight.items() if key not in {"publication_plan", "frozen_resources"}
    }
    return BaseResponse(message="同步预检完成", data=redact_secret_values(public_preflight))


@app.get("/api/v1/application/release-versions")
async def list_release_versions(project_id: int, request: Request):
    """本项目可选的本体发布版本清单（数据同步“选择本体版本”）。

    通过主服务内部接口读取 status ∈ {published, superseded} 的发布候选
    （即曾经正式发布过的本体版本）；未配置主服务或调用失败时返回空列表，
    前端退回“最新已发布版本”的默认行为。
    """
    main_api_base = infer_main_backend_api_base(
        request.headers.get("x-plugin-runtime-context-url")
    )
    token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if not main_api_base or not token:
        return BaseResponse(message="主服务版本清单暂不可用", data={"items": []})
    try:
        async with httpx.AsyncClient(
            timeout=30.0, verify=False, follow_redirects=False
        ) as client:
            response = await client.get(
                # infer_main_backend_api_base 已包含 /api/v1 前缀。
                f"{main_api_base}/data-access/internal/release-versions",
                params={"project_id": int(project_id)},
                headers={"X-Data-Sync-Token": token},
            )
            body = response.json()
            if response.status_code >= 400 or body.get("success") is False:
                raise ValueError(str(body.get("detail") or body.get("message") or body))
            items = body.get("data") if isinstance(body, Mapping) else body
            items = items if isinstance(items, list) else []
    except Exception:
        logging.getLogger("data_sync_service").exception(
            "failed to load release versions for project=%s", project_id
        )
        return BaseResponse(message="主服务版本清单暂不可用", data={"items": []})
    return BaseResponse(message="本体发布版本已查询", data={"items": items})


@app.get("/api/v1/application/sync-schedule-preview")
async def sync_schedule_preview(project_id: int, request: Request):
    """同步排期预览：从主服务聚合定时增量策略与项目级下游同步的下次执行时间。

    主服务内部接口已把 API 源定时策略（next_run_at）与项目级下游同步
    （trigger=scheduled 时按 interval 推算）汇总为统一清单；这里做转发，
    供数据同步首页与同步记录列表展示「大概什么时候会定时执行」。
    """
    main_api_base = infer_main_backend_api_base(
        request.headers.get("x-plugin-runtime-context-url")
    )
    token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if not main_api_base or not token:
        return BaseResponse(message="同步排期预览暂不可用", data={"items": []})
    try:
        async with httpx.AsyncClient(
            timeout=30.0, verify=False, follow_redirects=False
        ) as client:
            response = await client.get(
                f"{main_api_base}/data-access/internal/sync-schedule-preview",
                params={"project_id": int(project_id)},
                headers={"X-Data-Sync-Token": token},
            )
            body = response.json()
            if response.status_code >= 400 or body.get("success") is False:
                raise ValueError(str(body.get("detail") or body.get("message") or body))
            payload = body.get("data") if isinstance(body, Mapping) else body
            items = payload.get("items") if isinstance(payload, Mapping) else []
            items = items if isinstance(items, list) else []
    except Exception:
        logging.getLogger("data_sync_service").exception(
            "failed to load sync schedule preview for project=%s", project_id
        )
        return BaseResponse(message="同步排期预览暂不可用", data={"items": []})
    return BaseResponse(message="同步排期预览已查询", data={"items": items})


@app.get("/api/v1/application/releases/{batch_id}")
async def get_release(project_id: int, batch_id: int):
    with db_conn() as conn:
        row = conn.execute("select * from release_batches where project_id=? and id=?", (project_id, batch_id)).fetchone()
        # 日志 payload 可能包含完整发布计划（单条可达数 MB）；详情页只展示级别、
        # 消息和时间。不要为了调试字段把几十 MB 原始载荷塞进高频详情响应。
        logs = conn.execute(
            "select id,batch_id,task_id,level,message,created_at from release_logs where batch_id=? order by id desc limit 50",
            (batch_id,),
        ).fetchall()
        tasks = conn.execute("select * from release_tasks where batch_id=? order by id asc", (batch_id,)).fetchall()
        artifacts = conn.execute("select * from release_artifacts where batch_id=? order by id asc", (batch_id,)).fetchall()
        results = conn.execute("select * from release_results where batch_id=? order by id asc", (batch_id,)).fetchall()
        progresses = conn.execute("select * from class_progress where release_batch_id=? order by id asc", (batch_id,)).fetchall()
    if not row:
        raise HTTPException(status_code=404, detail="同步批次不存在")
    data = public_release_batch_dict(row)
    data["logs"] = [public_release_log(item) for item in logs]
    task_rows = [row_to_dict(item) for item in tasks]
    result_rows = [row_to_dict(item) for item in results]
    data["tasks"] = [public_release_task_dict(item) for item in task_rows]
    artifact_rows = [row_to_dict(item) for item in artifacts]
    from .release_source_summary import release_source_tables
    frozen_plan = None
    for artifact in artifact_rows:
        if artifact.get("artifact_type") == "publication_plan_snapshot":
            try:
                frozen_plan = json.loads(artifact.get("content") or "{}")
            except (TypeError, ValueError):
                continue
    data["source_tables"] = release_source_tables(data.get("scope_config"), frozen_plan)
    from .release_source_summary import enrich_historical_source_labels
    with db_conn() as label_conn:
        enrich_historical_source_labels(label_conn, [data], project_id)
    write_summary = release_write_progress(data, task_rows, result_rows, historical_details=True)
    progress_rows = [row_to_dict(item) for item in progresses]
    if not progress_rows:
        progress_rows = aggregate_release_class_progress(
            batch_id=batch_id,
            batch_status=str(data.get("status") or "queued"),
            write_summary=write_summary,
            task_id=int(task_rows[0]["id"]) if task_rows and task_rows[0].get("id") else None,
        )
    if not any(item.get("artifact_type") == "sync_execution_summary" for item in artifact_rows):
        virtual_summary = build_sync_execution_summary_artifact(
            batch_id=batch_id,
            batch_status=str(data.get("status") or "queued"),
            target_summary=data.get("target_summary") or [],
            tasks=task_rows,
            results=result_rows,
            write_summary=write_summary,
        )
        if virtual_summary is not None:
            artifact_rows.append(virtual_summary)
    data["artifacts"] = [release_artifact_ref(item) for item in artifact_rows]
    data["artifact_refs"] = data["artifacts"]
    data["results"] = [redact_secret_values(item) for item in result_rows]
    plan = load_publication_plan(batch_id)
    if plan.get("ontology") and progress_rows:
        # class_progress 只存技术键，读取时按本批次固定的 publication_plan 补上业务元数据：
        # 对象补中文名/中文注释，关系补中文谓词与两端对象中文名，前端才能讲清「哪个对象 / 哪段关系」。
        data["class_progresses"] = enrich_class_progress(progress_rows, plan)
    else:
        data["class_progresses"] = progress_rows
    quality_summary = build_release_quality_summary(data["tasks"], data["results"])
    if quality_summary:
        # 关系质量记录在历史批次里只存了技术键，读取时按本批次固定的 publication_plan
        # 补上业务元数据（中文谓词/两端对象中文名/说明），前端才能向用户讲清「哪两个对象、什么关系」。
        if plan.get("ontology") and quality_summary.get("relationship_quality"):
            quality_summary["relationship_quality"] = enrich_relationship_quality(
                quality_summary["relationship_quality"], plan
            )
        data["data_quality_bypass"] = redact_secret_values(quality_summary)
    for task in data.get("tasks") or []:
        if isinstance(task, dict):
            task["runtime_summary"] = compact_release_execution_summary(
                task.get("runtime_summary")
            )
    for result in data.get("results") or []:
        if isinstance(result, dict):
            for key in (
                "summary",
                "warning_summary",
                "error_summary",
                "verification_summary",
            ):
                if key in result:
                    result[key] = compact_release_execution_summary(result.get(key))
    data.update(write_summary)
    data["write_concurrency_info"] = write_concurrency_info()
    ai_summary = summarize_release_ai(data, data["tasks"], artifact_rows)
    if ai_summary:
        data["ai_structuring_summary"] = ai_summary
    data.update(project_release_progress(
        data, data["tasks"], data["logs"], class_progress=data.get("class_progresses"),
    ))
    return BaseResponse(data=data)


@app.get("/api/v1/application/releases/{batch_id}/progress")
async def get_release_progress(project_id: int, batch_id: int):
    # 进度查询是高频轻量接口：不能复用完整详情（完整详情还会加载产物、全部结果
    # 并做质量/AI 汇总）。同步期间每 1~2 秒调用完整详情会反过来拖慢管道。
    with db_conn() as conn:
        row = conn.execute(
            "select * from release_batches where project_id=? and id=?",
            (project_id, batch_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        logs = conn.execute(
            "select id,batch_id,task_id,level,message,created_at from release_logs where batch_id=? order by id desc limit 50",
            (batch_id,),
        ).fetchall()
        tasks = conn.execute(
            "select * from release_tasks where batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
        results = conn.execute(
            "select * from release_results where batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
        progresses = conn.execute(
            "select * from class_progress where release_batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
    batch = public_release_batch_dict(row)
    task_rows = [row_to_dict(item) for item in tasks]
    result_rows = [row_to_dict(item) for item in results]
    log_rows = [public_release_log(item) for item in logs]
    batch["tasks"] = [public_release_task_dict(item) for item in task_rows]
    write_summary = release_write_progress(batch, task_rows, result_rows, historical_details=True)
    progress_rows = [row_to_dict(item) for item in progresses]
    if not progress_rows:
        progress_rows = aggregate_release_class_progress(
            batch_id=batch_id,
            batch_status=str(batch.get("status") or "queued"),
            write_summary=write_summary,
            task_id=int(task_rows[0]["id"]) if task_rows and task_rows[0].get("id") else None,
        )
    plan = load_publication_plan(batch_id)
    if plan.get("ontology") and progress_rows:
        progress_rows = enrich_class_progress(progress_rows, plan)
    source_table_count = len([
        item for item in (plan.get("sources") or [])
        if isinstance(item, dict)
    ])
    planned_source_rows = sum(
        max(0, _safe_int(
            item.get("row_count")
            or item.get("expected_row_count")
            or item.get("total_rows"),
            default=0,
        ))
        for item in (plan.get("sources") or [])
        if isinstance(item, dict)
    )
    quality_summary = build_release_quality_summary(task_rows, result_rows)
    batch.update(write_summary)
    batch["write_concurrency_info"] = write_concurrency_info()
    batch.update(project_release_progress(batch, task_rows, log_rows, class_progress=progress_rows))
    return BaseResponse(
        data={
            "batch_id": batch_id,
            "status": batch.get("status"),
            "batch_progress_percent": batch.get("batch_progress_percent"),
            "logs": log_rows,
            "progress_percent": batch.get("progress_percent", 0),
            "current_stage_key": batch.get("current_stage_key"),
            "current_stage_label": batch.get("current_stage_label"),
            "current_stage_detail": batch.get("current_stage_detail"),
            "stage_index": batch.get("stage_index", 0),
            "stage_total": batch.get("stage_total", 0),
            "stage_progress_percent": batch.get("stage_progress_percent", 0),
            "progress_stage": batch.get("progress_stage") or {},
            "progress_stages": batch.get("progress_stages") or [],
            "recent_activity": batch.get("recent_activity") or [],
            "class_progresses": progress_rows,
            "source_table_count": source_table_count,
            "object_write_total": write_summary.get("object_write_total", 0),
            "relation_write_total": write_summary.get("relation_write_total", 0),
            "planned_source_rows": planned_source_rows,
            "data_quality_bypass": quality_summary or {},
            **{key: write_summary[key] for key in ("failed_row_count", "schema_operation_error_count", "source_issue_rows", "target_failed_rows", "absent_objects", "needs_new_source_plan") if key in write_summary},
            "write_concurrency_info": batch.get("write_concurrency_info") or {},
        }
    )


@app.get("/api/v1/application/releases/{batch_id}/tasks")
async def get_release_tasks(project_id: int, batch_id: int):
    detail = await get_release(project_id, batch_id)
    items = detail.data.get("tasks") or []
    return BaseResponse(data={"items": items, "total": len(items)})


@app.get("/api/v1/application/releases/{batch_id}/affected-classes")
async def get_release_affected_classes(project_id: int, batch_id: int):
    await get_release(project_id, batch_id)
    return BaseResponse(data={"items": [], "total": 0})


@app.get("/api/v1/application/identity-conflicts/latest")
async def latest_identity_conflicts(project_id: int, limit: int = 50, offset: int = 0):
    # A JSON-rule publication has no object pipeline. Select the latest batch with a recorded pipeline run.
    with db_conn() as conn:
        row = conn.execute("""
            select max(r.release_batch_id) as batch_id from pipeline_runs r
            join release_batches b on b.id=r.release_batch_id and b.project_id=r.project_id
            where r.project_id=?
        """, (project_id,)).fetchone()
    if not row or row["batch_id"] is None:
        return BaseResponse(data={"batch_id": None, "batch_status": None, "items": [], "groups": [], "total": 0})
    return await list_identity_conflicts(project_id, row["batch_id"], limit, offset, include_field_counts=True)


@app.get("/api/v1/application/releases/{batch_id}/identity-conflicts")
async def list_identity_conflicts(project_id: int, batch_id: int, limit: int = 50, offset: int = 0,
                                  include_field_counts: bool = False):
    size, start = max(1, min(limit, 200)), max(0, offset)
    source = " from pipeline_conflict_details d join pipeline_runs r on r.run_id=d.run_id"
    predicate = " where r.project_id=? and r.release_batch_id=?"
    scope = source + predicate
    with db_conn() as conn:
        batch = conn.execute("select status from release_batches where id=? and project_id=?", (batch_id, project_id)).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        groups = conn.execute("select d.run_id, d.class_name, d.table_name, count(*) as conflict_count" + scope
                              + " group by d.run_id,d.class_name,d.table_name order by d.run_id,d.class_name,d.table_name",
                              (project_id, batch_id)).fetchall()
        field_counts = {}
        if include_field_counts:
            fields = conn.execute("select d.run_id,d.class_name,d.table_name,f.field,count(*) as object_count" + source
                                  + " cross join lateral (select distinct field from jsonb_array_elements_text(d.conflict_fields) fields(field)) f"
                                  + predicate + " group by d.run_id,d.class_name,d.table_name,f.field order by f.field",
                                  (project_id, batch_id)).fetchall()
            for field in fields:
                key = (field["run_id"], field["class_name"], field["table_name"])
                field_counts.setdefault(key, {})[field["field"]] = field["object_count"]
        rows = conn.execute("select d.*" + scope + " order by d.run_id,d.class_name,d.object_id limit ? offset ?",
                            (project_id, batch_id, size, start)).fetchall()
    total = sum(row["conflict_count"] for row in groups)
    summaries = [dict(g) for g in groups]
    if include_field_counts:
        for group in summaries:
            group["field_counts"] = field_counts.get((group["run_id"], group["class_name"], group["table_name"]), {})
    return BaseResponse(data={"batch_id": batch_id, "batch_status": batch["status"], "groups": summaries,
                              "items": [dict(row) for row in rows], "total": total, "offset": start,
                              "next_offset": start + size if start + size < total else None})


@app.get("/api/v1/application/releases/{batch_id}/row-problems")
async def list_release_row_problems(
    project_id: int,
    batch_id: int,
    limit: int = 50,
    offset: int = 0,
    run_id: str | None = None,
):
    """「数据同步记录 → 问题清单」：本次同步**被跳过的行级问题数据**（分页）。

    行级数据问题（值转换不了/校验不过）不再让整批失败，而是跳过该行并把明细写进
    ``pipeline_failures``（按 run 持久化）。这里按批次把明细分页返回，供前端列表展示；
    `data_quality_bypass` 只带前若干条样例，问题多时看这个接口。`run_id` 用于只看
    某一次目标运行（一个批次可能对多个目标各跑一次）。
    """
    await get_release(project_id, batch_id)
    size = max(1, min(int(limit or 50), 500))
    start = max(0, int(offset or 0))
    filters = ["r.release_batch_id=?"]
    params: list[Any] = [int(batch_id)]
    if str(run_id or "").strip():
        filters.append("f.run_id=?")
        params.append(str(run_id).strip())
    where_clause = " and ".join(filters)
    with db_conn() as conn:
        total_row = conn.execute(
            "select count(*) as total from pipeline_failures f "
            "join pipeline_runs r on r.run_id=f.run_id "
            f"where {where_clause}",
            tuple(params),
        ).fetchone()
        rows = conn.execute(
            "select f.id, f.run_id, f.scan_id, f.row_index, f.code, f.message, "
            "f.mapping_definition_id, f.details, f.created_at, r.plan_id "
            "from pipeline_failures f join pipeline_runs r on r.run_id=f.run_id "
            f"where {where_clause} order by f.id limit ? offset ?",
            tuple(params) + (size, start),
        ).fetchall()
    items = [redact_secret_values(dict(row)) for row in rows]
    return BaseResponse(data={
        "batch_id": int(batch_id),
        "total": int(total_row["total"] if total_row else 0),
        "limit": size,
        "offset": start,
        "items": items,
    })


@app.get("/api/v1/application/releases/{batch_id}/artifacts")
async def list_release_artifacts(project_id: int, batch_id: int):
    detail = await get_release(project_id, batch_id)
    items = detail.data.get("artifacts") or []
    return BaseResponse(data={"items": items, "total": len(items)})


@app.get("/api/v1/application/release-tasks/{task_id}")
async def get_release_task(project_id: int, task_id: int):
    with db_conn() as conn:
        row = conn.execute(
            """
            select t.* from release_tasks t
            join release_batches b on b.id=t.batch_id
            where t.id=? and b.project_id=?
            """,
            (task_id, project_id),
        ).fetchone()
        logs = (
            conn.execute(
                """
                select * from release_logs
                where batch_id=? and (task_id=? or task_id is null)
                order by id desc limit 50
                """,
                (row["batch_id"], task_id),
            ).fetchall()
            if row
            else []
        )
    if not row:
        raise HTTPException(status_code=404, detail="同步任务不存在")
    data = public_release_task_dict(row)
    data["logs"] = [public_release_log(item) for item in logs]
    return BaseResponse(data=data)


@app.get("/api/v1/application/release-tasks/{task_id}/logs")
async def get_release_task_logs(project_id: int, task_id: int):
    with db_conn() as conn:
        row = conn.execute(
            """
            select t.batch_id from release_tasks t
            join release_batches b on b.id=t.batch_id
            where t.id=? and b.project_id=?
            """,
            (task_id, project_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步任务不存在")
        logs = conn.execute("select * from release_logs where batch_id=? order by id desc limit 500", (row["batch_id"],)).fetchall()
    items = [public_release_log(item) for item in logs]
    return BaseResponse(data={"items": items, "total": len(items)})


SOURCE_CHANGE_RELEASE_ACK_EVENT_TYPE = ACK_EVENT_TYPE


async def _notify_source_change_release_ack(
    *,
    project_id: int,
    release_batch_id: int,
    scope_type: str | None,
    scope_config: Mapping[str, Any] | None,
    status: str,
    error: str | None,
    result: Mapping[str, Any] | None,
    main_api_base: str | None = None,
) -> None:
    """Persist a source-batch callback into the durable ack outbox.

    The target release keeps its own terminal status locally; the control-plane
    acknowledgement is delivered by ``source_change_release_ack_worker`` with
    claim/lease retries, so a transient control-plane outage never leaves the
    source batch stuck in ``release_running`` after a successful target write.
    """

    if status == "needs_retry":
        return  # checkpoint提交未知不能向上游回报目标失败。
    payload = build_source_change_release_ack_payload(
        project_id=project_id,
        release_batch_id=release_batch_id,
        scope_type=scope_type,
        scope_config=scope_config,
        status=status,
        error=error,
        result=result or {},
    )
    if payload is None:
        return
    try:
        await asyncio.to_thread(
            enqueue_source_change_release_ack,
            str(settings.DATA_SYNC_DATABASE_URL or ""),
            str(settings.DATA_SYNC_DB_SCHEMA or "data_sync"),
            project_id=project_id,
            payload={
                **payload,
                "main_api_base": str(main_api_base or "").strip() or None,
            },
        )
    except Exception as exc:
        try:
            with db_conn() as conn:
                append_log(
                    conn,
                    release_batch_id,
                    "WARN",
                    "数据变更批次发布回执入队失败",
                    {"error": str(exc)[:2000], "ack_payload": payload},
                )
        except Exception:
            pass


def _release_batch_source_ack_scope(batch_id: int) -> tuple[str | None, dict[str, Any]]:
    with db_conn() as conn:
        row = conn.execute(
            "select scope_type,scope_config from release_batches where id=?",
            (batch_id,),
        ).fetchone()
    if not row:
        return None, {}
    data = row_to_dict(row)
    scope_config = data.get("scope_config") if isinstance(data.get("scope_config"), dict) else {}
    return data.get("scope_type"), dict(scope_config or {})


def merge_release_failure_progress(result: dict[str, Any], error: BaseException) -> dict[str, Any]:
    """Keep acknowledged writes when a later source, target or verification step fails."""
    pipeline = getattr(error, "pipeline_result", None)
    pipeline = pipeline if isinstance(pipeline, dict) else {}
    target = getattr(error, "target_write_progress", None)
    target = target if isinstance(target, dict) else {}
    merged = {**result, **pipeline}
    for key in ("objects_written", "relations_written"):
        merged[key] = max(int(merged.get(key) or 0), int(target.get(key) or 0))
    confirmed = int(merged.get("objects_written") or 0) + int(merged.get("relations_written") or 0)
    merged["partial_commit"] = bool(merged.get("partial_commit") or confirmed)
    if target.get("commit_unknown"):
        merged["write_outcome"] = "commit_unknown"
    merged.setdefault("write_outcome", "partially_committed" if confirmed else "not_started")
    merged["counts_scope"] = "acknowledged_lower_bound" if merged["write_outcome"] == "commit_unknown" else "confirmed"
    return merged


def release_batch_failure_can_retry(batch_id: int, policy: dict[str, Any]) -> bool:
    with db_conn() as conn:
        tasks = conn.execute(
            "select status,runtime_summary from release_tasks where batch_id=?", (batch_id,)
        ).fetchall()
    results = [{"status": task["status"], "result": (_decode_json_object(task["runtime_summary"]).get("records") or {})} for task in tasks]
    return batch_failure_can_retry(results, partial_failure=str(policy.get("partial_failure") or "pause_and_review"))


async def execute_release_batch(
    project_id: int,
    batch_id: int,
    *,
    auth_header: str | None = None,
    main_api_base: str | None = None,
    job_id: int | None = None,
    lease_owner: str | None = None,
):
    """Execute one immutable publication plan through the data-sync pipeline.

    The control service stores only plan metadata. Source rows are read by the
    data-sync source reader and every target is implemented by a target sink.
    This function owns only release lifecycle persistence; it never materializes
    source rows or calls the host mapping service.
    """
    assert_release_job_lease(
        job_id=job_id,
        batch_id=batch_id,
        worker_id=lease_owner,
    )
    try:
        # 单次校验完成「读取 + 结构 + checksum + 发布候选绑定」，
        # 免去此前 load 与 execute 两处各做一次全量 deepcopy+checksum 的开销。
        plan = load_publication_plan(
            batch_id,
            {},
            require_published_candidate=True,
            deep_copy=False,
            strict=True,
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "publication_plan_release_candidate_invalid",
                "stage": "release_execution",
                "message": str(exc),
                "retryable": False,
            },
        ) from exc
    if not plan:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "publication_plan_not_pinned",
                "stage": "release_execution",
                "message": "同步批次没有固定可执行的 publication_plan。",
                "retryable": True,
            },
        )
    with db_conn() as conn:
        row = conn.execute(
            "select * from release_batches where project_id=? and id=? for update",
            (project_id, batch_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        batch = row_to_dict(row)
        current_status = str(batch.get("status") or "").strip().lower()
        if current_status == "cancelled":
            await _notify_source_change_release_ack(
                project_id=project_id,
                release_batch_id=batch_id,
                scope_type=batch.get("scope_type"),
                scope_config=batch.get("scope_config") if isinstance(batch.get("scope_config"), dict) else {},
                status="cancelled",
                error="同步批次已取消",
                result={},
                main_api_base=main_api_base,
            )
            return BaseResponse(message="同步批次已取消", data=public_release_batch_dict(row))
        if current_status == "completed":
            raise HTTPException(status_code=409, detail="同步批次已完成，不能重复执行")
        if current_status == "running":
            active_task = conn.execute(
                """
                select id from release_tasks
                where batch_id=? and status in ('pending','queued','running')
                order by id asc limit 1
                """,
                (batch_id,),
            ).fetchone()
            if active_task and job_id is None:
                return BaseResponse(
                    message="同步批次正在执行",
                    data=public_release_batch_dict(row),
                )
        target_summary = [
            runtime_release_target_snapshot(item)
            for item in (batch.get("target_summary") or [])
            if isinstance(item, dict)
        ]
        if batch.get("source_type") == "data_sync":
            target_summary = [item for item in target_summary if is_data_release_target(item)]
        if not target_summary:
            raise HTTPException(status_code=409, detail="同步批次没有可执行目标")
        scope_config = batch.get("scope_config") if isinstance(batch.get("scope_config"), dict) else {}
        identity_conflict_policy = str(
            scope_config.get("identity_conflict_policy") or "block"
        )
        selected_classes = [
            str(item or "").strip()
            for item in (scope_config.get("selected_classes") or [])
            if str(item or "").strip()
        ]
        raw_class_row_limits = scope_config.get("class_row_limits")
        class_row_limits = {
            str(name or "").strip(): int(value)
            for name, value in (raw_class_row_limits or {}).items()
            if str(name or "").strip() and int(value) > 0
        }
        materializes_data = scope_config.get("write_data") is not False
        quality_resolution = scoped_plan_quality(plan, scope_config, materializes_data=materializes_data,
                                                 identity_conflict_policy=identity_conflict_policy)
        require_resolved_plan_quality(quality_resolution, "release_batch_execution")
        issue_skip_scope = quality_resolution["skip_scope"]
        execution_skips = quality_resolution["execution_skips"]
        if execution_skips != (scope_config.get("execution_skips") or []):
            persisted_scope = {**scope_config, "execution_skips": execution_skips}
            conn.execute(
                "update release_batches set scope_config=?, updated_at=? where id=?",
                (json.dumps(persisted_scope, ensure_ascii=False, default=str), now_iso(), batch_id),
            )
        started_at = now_iso()
        existing_tasks = conn.execute(
            "select * from release_tasks where batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
        existing_task_by_id = {int(item["id"]): item for item in existing_tasks}
        existing_task_ids: set[int] = set()
        resumed_results: list[dict[str, Any]] = []

        def decode_json_object(value: Any) -> dict[str, Any]:
            if isinstance(value, dict):
                return dict(value)
            if isinstance(value, str):
                try:
                    decoded = json.loads(value)
                except json.JSONDecodeError:
                    return {}
                return dict(decoded) if isinstance(decoded, dict) else {}
            return {}

        def task_matches_target(task: Any, target: dict[str, Any]) -> bool:
            target_id = target.get("id") or target.get("target_id")
            if target_id is not None and task.get("target_id") is not None:
                return str(task["target_id"]) == str(target_id)
            runtime_summary = decode_json_object(task.get("runtime_summary"))
            return str(runtime_summary.get("target_key") or "").strip() == str(
                target.get("target_key") or ""
            ).strip()

        def completed_task_result(task: Any) -> dict[str, Any] | None:
            if str(task.get("status") or "").strip().lower() != "completed":
                return None
            result_row = conn.execute(
                """
                select summary,success
                from release_results
                where batch_id=? and task_id=?
                order by id desc limit 1
                """,
                (batch_id, task["id"]),
            ).fetchone()
            if not result_row or int(result_row["success"] or 0) != 1:
                return None
            summary = decode_json_object(result_row["summary"])
            records = summary.get("records") if isinstance(summary.get("records"), dict) else {}
            return {
                "task_id": int(task["id"]),
                "status": "completed",
                "result": records,
            }

        conn.execute(
            """
            update release_batches
            set status='running', progress_percent=10, started_at=coalesce(started_at, ?),
                completed_at=null, error_message=null, updated_at=?
            where id=?
            """,
            (started_at, started_at, batch_id),
        )
        if not existing_tasks:
            conn.execute("delete from release_results where batch_id=?", (batch_id,))
            conn.execute("delete from release_tasks where batch_id=?", (batch_id,))
            conn.execute(
                "delete from release_artifacts where batch_id=? and artifact_type <> 'publication_plan_snapshot'",
                (batch_id,),
            )
        append_log(
            conn,
            batch_id,
            "INFO",
            "开始执行 publication plan",
            {
                "plan_id": plan.get("plan_id"),
                "plan_checksum": plan.get("plan_checksum"),
                "target_count": len(target_summary),
                "resuming": bool(existing_tasks),
            },
        )
        task_outcomes: list[tuple[int, int, dict[str, Any]]] = []
        for target_index, target in enumerate(target_summary):
            task_type = str(target.get("target_type") or "target").strip().lower() or "target"
            existing_task = next(
                (
                    task
                    for task in existing_tasks
                    if int(task["id"]) not in existing_task_ids
                    and task_matches_target(task, target)
                ),
                None,
            )
            if existing_task is not None:
                existing_task_ids.add(int(existing_task["id"]))
                previous_result = completed_task_result(existing_task)
                if previous_result is not None:
                    resumed_results.append(previous_result)
                    continue

                previous_summary = decode_json_object(existing_task.get("runtime_summary"))
                previous_artifact_ids = [
                    int(value)
                    for value in previous_summary.get("artifacts") or []
                    if str(value).isdigit()
                ]
                if previous_artifact_ids:
                    conn.execute(
                        "delete from release_artifacts where batch_id=? and id = any(?::bigint[])",
                        (batch_id, previous_artifact_ids),
                    )
                conn.execute(
                    "delete from pipeline_runs where run_id=? and status='completed' and completion_receipt is null",
                    (publication_target_run_id(batch_id, target),),
                )
                conn.execute(
                    "delete from release_results where batch_id=? and task_id=?",
                    (batch_id, existing_task["id"]),
                )
                conn.execute(
                    """
                    update release_tasks
                    set status='running', step_index=1, step_total=3,
                        progress_percent=15, runtime_summary=?, error_message=null,
                        started_at=coalesce(started_at, ?), completed_at=null, updated_at=?
                    where id=?
                    """,
                    (
                        json.dumps(
                            {
                                "stage": "staging",
                                "progress_stage": build_stage_payload(
                                    15,
                                    status="running",
                                    updated_at=started_at,
                                ),
                                "target_type": task_type,
                                "target_key": target.get("target_key"),
                            },
                            ensure_ascii=False,
                        ),
                        started_at,
                        started_at,
                        existing_task["id"],
                    ),
                )
                task_outcomes.append((target_index, int(existing_task["id"]), target))
                continue

            task_code = f"TASK-{datetime.now().strftime('%Y%m%d')}-{uuid4().hex[:8].upper()}"
            cursor = conn.execute(
                """
                insert into release_tasks
                (batch_id,target_id,task_code,task_type,status,step_index,step_total,
                 progress_percent,runtime_summary,started_at,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    batch_id,
                    target.get("id") or target.get("target_id"),
                    task_code,
                    f"{task_type}_sync",
                    "running",
                    1,
                    3,
                    15,
                    json.dumps(
                        {
                            "stage": "staging",
                            "progress_stage": build_stage_payload(
                                15,
                                status="running",
                                updated_at=started_at,
                            ),
                            "target_type": task_type,
                            "target_key": target.get("target_key"),
                        },
                        ensure_ascii=False,
                    ),
                    started_at,
                    started_at,
                    started_at,
                ),
            )
            task_outcomes.append((target_index, int(cursor.lastrowid), target))

    results: list[dict[str, Any]] = resumed_results
    for target_index, task_id, target in task_outcomes:
        assert_release_job_lease(
            job_id=job_id,
            batch_id=batch_id,
            worker_id=lease_owner,
        )
        with db_conn() as state_conn:
            state_row = state_conn.execute(
                "select status from release_batches where id=?",
                (batch_id,),
            ).fetchone()
        if state_row and str(state_row["status"] or "").strip().lower() == "cancelled":
            break
        target_type = str(target.get("target_type") or "").strip().lower()
        if target_type == "onn":
            target = {**target, "target_type": "m3"}
            target_type = "m3"
        status = "completed"
        success = 1
        error_message: str | None = None
        verification: dict[str, Any] = {
            "verified": True,
            "mode": "publication_pipeline",
            "target_type": target_type,
        }
        result: dict[str, Any] = {}
        execution_error: Exception | None = None
        artifact_ids: list[int] = []
        latest_target_progress = 15
        latest_llm_summary: dict[str, Any] | None = None
        latest_stage_key: str | None = None
        from .publication_activity import PublicationActivity
        activity = PublicationActivity(plan)
        latest_stage_snapshot: dict[str, Any] | None = None

        if target_type == "m3":
            with db_conn() as artifact_conn:
                artifact_ids.append(
                    create_artifact(
                        artifact_conn,
                        batch_id=batch_id,
                        artifact_type="sync_execution_summary",
                        artifact_key=f"sync-execution-summary-{task_id}.json",
                        content={
                            "batch_id": batch_id,
                            "task_id": task_id,
                            "target_type": target_type,
                            "target_key": target.get("target_key") or target.get("id"),
                            "status": "running",
                            "progress_percent": latest_target_progress,
                        },
                        metadata={
                            "filename": f"sync-execution-summary-{task_id}.json",
                            "content_type": "application/json",
                            "user_visible": True,
                            "task_id": task_id,
                            "target_type": target_type,
                        },
                    )
                )

        def persist_class_progress(items: list[dict[str, Any]]) -> None:
            if not items:
                return
            assert_release_job_lease(
                job_id=job_id,
                batch_id=batch_id,
                worker_id=lease_owner,
            )
            ts = now_iso()
            with db_conn() as progress_conn:
                for item in items:
                    class_name = str(item.get("class_name") or "").strip()
                    class_type = str(item.get("class_type") or "").strip().lower()
                    if not class_name or class_type not in {"object", "relation"}:
                        continue
                    total_rows = max(0, int(item.get("total_rows") or 0))
                    processed_rows = max(0, int(item.get("processed_rows") or 0))
                    failed_rows = max(0, int(item.get("failed_rows") or 0))
                    status_value = str(item.get("status") or "running").strip().lower() or "running"
                    existing = progress_conn.execute(
                        """
                        select id from class_progress
                        where release_batch_id=? and release_task_id=? and class_name=? and class_type=?
                        order by id desc limit 1
                        """,
                        (batch_id, task_id, class_name, class_type),
                    ).fetchone()
                    if existing:
                        progress_conn.execute(
                            """
                            update class_progress
                            set class_label=coalesce(?, class_label),
                                total_rows=greatest(total_rows, ?),
                                processed_rows=greatest(processed_rows, ?),
                                failed_rows=greatest(failed_rows, ?),
                                status=?,
                                error_message=coalesce(?, error_message),
                                updated_at=?
                            where id=?
                            """,
                            (
                                item.get("class_label") or class_name,
                                total_rows,
                                processed_rows,
                                failed_rows,
                                status_value,
                                item.get("error_message"),
                                ts,
                                existing["id"],
                            ),
                        )
                    else:
                        progress_conn.execute(
                            """
                            insert into class_progress
                            (release_batch_id,release_task_id,class_name,class_label,class_type,
                             total_rows,processed_rows,failed_rows,status,error_message,created_at,updated_at)
                            values (?,?,?,?,?,?,?,?,?,?,?,?)
                            """,
                            (
                                batch_id,
                                task_id,
                                class_name,
                                item.get("class_label") or class_name,
                                class_type,
                                total_rows,
                                processed_rows,
                                failed_rows,
                                status_value,
                                item.get("error_message"),
                                ts,
                                ts,
                            ),
                        )

        def persist_target_progress(progress: int | None = None) -> None:
            nonlocal latest_target_progress, latest_stage_key
            assert_release_job_lease(
                job_id=job_id,
                batch_id=batch_id,
                worker_id=lease_owner,
            )
            if progress is not None:
                latest_target_progress = max(
                    latest_target_progress,
                    max(15, min(99, int(progress))),
                )
            target_count = max(1, len(target_summary))
            batch_progress = 10 + int(
                (
                    target_index
                    + max(0.0, min(1.0, latest_target_progress / 100.0))
                )
                * 85
                / target_count
            )
            ts = now_iso()
            stage_snapshot = latest_stage_snapshot or {}
            llm_running = bool(
                latest_llm_summary
                and latest_llm_summary.get("status") == "running"
            )
            stage_payload = build_stage_payload(
                latest_target_progress,
                status="running",
                stage_key=str(stage_snapshot.get("key") or "") or None,
                detail_override=(
                    None
                    if llm_running and str(stage_snapshot.get("key") or "") == "source_prepare"
                    else str(stage_snapshot.get("detail") or "") or None
                ),
                llm_summary=latest_llm_summary,
                source_progress=stage_snapshot,
                updated_at=ts,
            )
            runtime_summary = {
                "stage": (
                    "ai_structuring"
                    if latest_llm_summary
                    and latest_llm_summary.get("status") == "running"
                    else "pipeline"
                ),
                "progress_stage": stage_payload,
                "target_type": target_type,
                **(
                    {"ai_structuring": latest_llm_summary}
                    if latest_llm_summary is not None
                    else {}
                ),
            }
            with db_conn() as progress_conn:
                for activity_message in activity.events(stage_snapshot):
                    append_log(progress_conn, batch_id, "INFO", activity_message)
                if stage_payload["key"] != latest_stage_key:
                    append_log(
                        progress_conn,
                        batch_id,
                        "INFO",
                        f"进入阶段：{stage_payload['label']}",
                        {
                            "stage": stage_payload,
                            "target_type": target_type,
                            "target_index": target_index + 1,
                        },
                    )
                    latest_stage_key = stage_payload["key"]
                progress_conn.execute(
                    """
                    update release_tasks
                    set progress_percent=greatest(progress_percent, ?),
                        runtime_summary=?, updated_at=?
                    where id=? and status='running'
                    """,
                    (
                        latest_target_progress,
                        json.dumps(runtime_summary, ensure_ascii=False, default=str),
                        ts,
                        task_id,
                    ),
                )
                progress_conn.execute(
                    """
                    update release_batches
                    set progress_percent=greatest(progress_percent, ?), updated_at=?
                    where id=? and status='running'
                    """,
                    (max(10, min(99, batch_progress)), ts, batch_id),
                )

        def persist_llm_progress(summary: dict[str, Any]) -> None:
            nonlocal latest_llm_summary
            latest_llm_summary = dict(summary or {})
            persist_target_progress()

        def persist_stage(snapshot: dict[str, Any]) -> None:
            nonlocal latest_stage_snapshot
            latest_stage_snapshot = dict(snapshot or {})
            raw_progress = latest_stage_snapshot.get("progress_percent")
            progress = None
            try:
                if raw_progress is not None:
                    progress = int(raw_progress)
            except (TypeError, ValueError):
                progress = None
            persist_target_progress(progress)

        try:
            assert_release_job_lease(
                job_id=job_id,
                batch_id=batch_id,
                worker_id=lease_owner,
            )
            with release_execution_scope(job_id=job_id, batch_id=batch_id, worker_id=lease_owner):
                from .targets.destination import physical_location
                namespace = publication_namespace(plan)
                location = physical_location(target, namespace)
                if location:
                    live = get_target_detail(project_id, target["id"])
                    if not live or not live.get("is_active") or physical_location(live, namespace) != location:
                        raise HTTPException(409, detail={"code": "frozen_target_changed", "target_id": target["id"],
                            "message": "目标位置在批次创建后已变化，请在当前目标重新发起同步。", "retryable": False})
                native_options = {}
                if target.get("target_type") == "platform":
                    if not auth_header or batch.get("scope_type") != "full" or scope_config.get("api_source_dispatch_key"):
                        raise HTTPException(403, "原生目标缺少手动执行授权")
                    native_options["native_session"] = (auth_header, lambda tid=target["id"]: get_target_detail(project_id, tid))
                result = await execute_publication_target(
                    **native_options,
                    plan=plan,
                    target=target,
                    project_id=project_id,
                    release_batch_id=batch_id,
                    control_runtime=postgres_runtime(),
                    progress_callback=persist_target_progress,
                    class_progress_callback=persist_class_progress,
                    llm_progress_callback=persist_llm_progress,
                    stage_callback=persist_stage,
                    identity_conflict_policy=identity_conflict_policy,
                    selected_classes=selected_classes,
                    class_row_limits=class_row_limits,
                    include_related_classes=scope_config.get("include_related_classes") is not False,
                    write_data=(
                        False if scope_config.get("write_data") is False else None
                    ),
                    issue_skip_scope=issue_skip_scope,
                    # 入口已校验候选和 checksum，目标管道不重复全量校验。
                    plan_prevalidated=True,
                )
            assert_release_job_lease(
                job_id=job_id,
                batch_id=batch_id,
                worker_id=lease_owner,
            )
            sink_result = result.get("sink") if isinstance(result, dict) else {}
            # 成功路径也要落真实的关系回读明细（见 merge_sink_relation_readback）。
            merge_sink_relation_readback(verification, sink_result)
            with db_conn() as state_conn:
                current_state = state_conn.execute(
                    "select status from release_batches where id=?",
                    (batch_id,),
                ).fetchone()
            target_cancelled = bool(
                current_state
                and str(current_state["status"] or "").strip().lower() == "cancelled"
            )
            for artifact in (sink_result or {}).get("artifacts") or []:
                if not isinstance(artifact, dict):
                    continue
                if target_cancelled:
                    break
                artifact_type = str(artifact.get("artifact_type") or "mql")
                artifact_key = str(
                    artifact.get("artifact_key")
                    or artifact.get("filename")
                    or artifact_type
                )
                with db_conn() as artifact_conn:
                    artifact_ids.append(
                        create_artifact(
                            artifact_conn,
                            batch_id=batch_id,
                            artifact_type=artifact_type,
                            artifact_key=artifact_key,
                            content="",
                            metadata={
                                "filename": artifact.get("filename"),
                                "storage_path": artifact.get("storage_path"),
                                "byte_size": artifact.get("byte_size"),
                                "content_type": artifact.get("content_type"),
                                "target_type": target_type,
                            },
                        )
                    )
        except PipelineQualityBlocked as exc:
            execution_error = exc
            result = {
                "run_id": publication_target_run_id(batch_id, target),
                "objects_written": 0,
                "relations_written": 0,
                "failure_count": exc.failure_count,
                "failures": exc.samples,
            }
            status = "failed"
            success = 0
            error_message = str(exc)
            verification.update({
                "verified": False,
                "quality_failure_count": exc.failure_count,
                "failure_samples": exc.samples,
            })
        except M3SinkBatchError as exc:
            execution_error = exc
            result = {
                "run_id": publication_target_run_id(batch_id, target),
                "objects_written": 0,
                "relations_written": 0,
                "failure_count": len(exc.failures),
                "failures": list(exc.failures),
            }
            status = "failed"
            success = 0
            error_message = str(exc)
            verification.update({
                "verified": False,
                "failure_count": len(exc.failures),
                "failure_samples": list(exc.failures),
                "record_kind": exc.record_kind,
            })
        except M3SinkVerificationError as exc:
            execution_error = exc
            result = {
                "run_id": publication_target_run_id(batch_id, target),
                "objects_written": exc.object_count,
                "relations_written": exc.relation_count,
                "failure_count": int(exc.verification.get("unmatched") or 0),
                "failures": list(exc.failures),
                "relation_verification": dict(exc.verification),
            }
            status = "failed"
            success = 0
            error_message = str(exc)
            verification.update({
                "verified": False,
                "relation_verification": dict(exc.verification),
                "failure_count": int(exc.verification.get("unmatched") or 0),
                "failure_samples": list(exc.failures),
            })
        except Exception as exc:
            execution_error = exc
            # A target/query/runtime exception is an execution failure, not one
            # rejected source record. Keep failure_count reserved for concrete
            # pipeline quality or sink-record failures so the release detail does
            # not project infrastructure errors as fabricated quality findings.
            result = {"objects_written": 0, "relations_written": 0, "failure_count": 0, **result}
            status = "failed"
            success = 0
            error_message = format_sync_exception(
                exc,
                context={"项目 ID": project_id, "批次 ID": batch_id, "任务 ID": task_id,
                         "目标类型": target_type, "目标 ID": target.get("id"),
                         "执行阶段": (latest_stage_snapshot or {}).get("key") or latest_stage_key},
                target=target,
            )
            verification.update({"verified": False, "error": error_message})

        if execution_error is not None:
            result = merge_release_failure_progress(result, execution_error)
            result["failure"] = release_failure_facts(
                execution_error,
                stage=str((latest_stage_snapshot or {}).get("key") or latest_stage_key or ""),
                progress=result,
            )
            if source_revision := getattr(execution_error, "source_revision", None):
                result["failure"]["source_revision"] = source_revision
            boundary = getattr(execution_error, "source_read_boundary", None)
            if boundary:
                recovery = {**boundary, "objects_acknowledged": result["objects_written"],
                            "relations_acknowledged": result["relations_written"],
                            "counts_scope": result["counts_scope"]}
                result["failure"]["source_recovery"] = recovery
                action = ("源快照已失效，请核对目标后按原对象范围重新发起同步。" if boundary["restart_required"]
                          else "请先恢复来源连接，重试时校验原快照和已保存的检查点。")
                error_message = (f"源表 {boundary['source_table']} 读取中断，分页游标 {boundary['after_row_index']}。"
                                 f"本次任务目标已确认 {result['objects_written']} 个对象、{result['relations_written']} 条关系。"
                                 + action + "\n" + (error_message or ""))
                verification["error"] = error_message
            verification["failure"] = result["failure"]

        failure_count = int(result.get("failure_count") or 0)
        skipped_row_count = int(result.get("skipped_row_count") or 0)
        if skipped_row_count and status == "completed":
            # 用户口径（2026-09-21）：行级数据问题**跳过并列出**，不把整批判失败——
            # 源数据有问题时用户往往改不了源库；这些行不写入目标端，明细在
            # 「数据同步记录 → 问题清单」（pipeline_failures 按 run 持久化）。
            verification.update({
                "skipped_row_count": skipped_row_count,
                "skipped_row_truncated": bool(result.get("skipped_row_truncated")),
                "skipped_row_samples": list(result.get("skipped_row_samples") or [])[:20],
            })
            skip_note = f"本次同步跳过 {skipped_row_count} 行无法转换/校验的问题数据（明细见问题清单）"
            result["skip_note"] = skip_note
            error_message = error_message or None
        if isinstance(result, dict):
            with db_conn() as quality_log_conn:
                append_target_accounting(quality_log_conn, batch_id, target, result, error_message=error_message)
                append_quality_filter_log(
                    quality_log_conn,
                    batch_id=batch_id,
                    target_type=str(target_type),
                    quality_filter=result.get("quality_filter"),
                )
        with db_conn() as state_conn:
            state_row = state_conn.execute(
                "select status from release_batches where id=?",
                (batch_id,),
            ).fetchone()
        cancelled = bool(
            state_row
            and str(state_row["status"] or "").strip().lower() == "cancelled"
        )
        if cancelled:
            if target_type in {"mql", "mql_file", "file"}:
                cleanup_mql_export(
                    project_id=project_id,
                    record_id=batch_id,
                    run_id=publication_target_run_id(batch_id, target),
                )
            status = "cancelled"
            success = 0
            error_message = error_message or "同步批次已取消"
            result["error"] = error_message
            verification.update({"verified": False, "cancelled": True})
        elif error_message:
            result["error"] = error_message
        if status in {"failed", "cancelled"}:
            with db_conn() as progress_conn:
                progress_conn.execute(
                    """
                    update class_progress
                    set status=?, error_message=coalesce(error_message, ?), updated_at=?
                    where release_batch_id=? and release_task_id=? and status='running'
                    """,
                    (
                        status,
                        error_message,
                        now_iso(),
                        batch_id,
                        task_id,
                    ),
                )
        if target_type == "m3" and artifact_ids:
            execution_summary = {
                "batch_id": batch_id,
                "task_id": task_id,
                "target_type": target_type,
                "target_key": target.get("target_key") or target.get("id"),
                "status": status,
                "progress_percent": latest_target_progress,
                "objects_written": int(result.get("objects_written") or 0),
                "relations_written": int(result.get("relations_written") or 0),
                "failure_count": int(result.get("failure_count") or 0),
                "quality_filter": result.get("quality_filter") or {},
                "relationship_quality": result.get("relationship_quality") or [],
                "relationship_quality_issue_count": len(result.get("relationship_quality") or []),
                "relationship_quality_skipped_row_count": int(
                    result.get("relationship_quality_skipped_row_count") or 0
                ),
                "verification": verification,
                "execution_skips": list(result.get("execution_skips") or []),
                # 与任务摘要同一份"未执行的破坏性 DDL"清单：产物也要能看到，
                # 否则下载执行摘要排障时同样查不到"这次跳过了什么"。
                "skipped_ddl": list((result.get("sink") or {}).get("destructive_ddl_plan") or []),
                # 结构收敛里**跳过未执行**的动作（M3：目标侧拒绝删除、命名空间新建故未补列）。
                # 与 skipped_ddl 同样理由必须透出：本次合并把 M3 补列的"读失败"改成上抛后，
                # 唯一还会静默跳过补列的原因就只剩"命名空间确实是新建的"，必须看得见。
                "structure_skips": list((result.get("sink") or {}).get("structure_skips") or []),
                # 身份不可精确回查、但已按原样写入的对象（2026-10-11 分级口径）：写入不阻断，
                # 但执行摘要必须能看到，否则"以后一加关系/一删就失败"事后查不出缘由。
                "unqueryable_object_identities": list(
                    (result.get("sink") or {}).get("unqueryable_object_identities") or []
                ),
                "unqueryable_object_identity_count": int(
                    (result.get("sink") or {}).get("unqueryable_object_identity_count") or 0
                ),
                "error": error_message,
            }
            with db_conn() as artifact_conn:
                artifact_conn.execute(
                    """
                    update release_artifacts
                    set content=?, artifact_metadata=?, created_at=coalesce(created_at, ?)
                    where id=? and batch_id=? and artifact_type='sync_execution_summary'
                    """,
                    (
                        json.dumps(execution_summary, ensure_ascii=False, indent=2, default=str),
                        json.dumps({
                            "filename": f"sync-execution-summary-{task_id}.json",
                            "content_type": "application/json",
                            "user_visible": True,
                            "task_id": task_id,
                            "target_type": target_type,
                            "status": status,
                        }, ensure_ascii=False),
                        now_iso(),
                        artifact_ids[0],
                        batch_id,
                    ),
                )
        task_summary = {
            "stage": (
                "complete"
                if status == "completed"
                else "cancelled"
                if status == "cancelled"
                else "failed"
            ),
            "progress_stage": build_stage_payload(
                100 if status == "completed" else latest_target_progress,
                status=status,
                stage_key=(latest_stage_snapshot or {}).get("key"),
                detail_override=(latest_stage_snapshot or {}).get("detail"),
                llm_summary=result.get("llm_structuring") or latest_llm_summary,
                source_progress={**(latest_stage_snapshot or {}), "record_progress": result["record_receipts"]}
                if result.get("record_receipts") else latest_stage_snapshot,
                updated_at=now_iso(),
            ),
            "plan_id": plan.get("plan_id"),
            "records": result,
            # 受 DDL 策略保护、本次**未执行**的破坏性结构变更（SQL sink 的
            # ``destructive_ddl_plan``：删列/删表/改列类型）。review/ddl_only 策略下它们
            # 只记入该清单不执行；此前没有任何读方，运行结果里完全看不到（真机 196
            # v0.17：改列类型被跳过、界面只显示"已完成"）。这里落进任务摘要，供
            # ``collect_release_batch_skipped_ddl`` 与前端同步结果展示。
            "skipped_ddl": list((result.get("sink") or {}).get("destructive_ddl_plan") or []),
            "artifacts": artifact_ids,
        }
        with db_conn() as conn:
            assert_release_job_lease(
                job_id=job_id,
                batch_id=batch_id,
                worker_id=lease_owner,
            )
            ts = now_iso()
            conn.execute(
                """
                update release_tasks
                set status=?, step_index=step_total, progress_percent=100,
                    runtime_summary=?, error_message=?, completed_at=?, updated_at=?
                where id=? and status in ('pending','queued','running')
                """,
                (
                    status,
                    json.dumps(task_summary, ensure_ascii=False, default=str),
                    error_message,
                    ts,
                    ts,
                    task_id,
                ),
            )
            intent = (result.get("sink") or {}).get("index_maintenance_intent")
            if success and intent:
                verification = {**verification, "index_discovery": {"run_id": result.get("run_id"), "intent": intent}}
            receipt = conn.execute(
                """
                insert into release_results
                (batch_id,task_id,target_id,success,summary,warning_summary,error_summary,
                 verification_summary,result_uri,created_at)
                select ?, id, target_id, ?, ?, '{}', ?, ?, ?, ?
                from release_tasks where id=?
                """,
                (
                    batch_id,
                    success,
                    json.dumps({"message": "发布管道执行完成" if success else "发布管道执行失败", "records": result}, ensure_ascii=False, default=str),
                    json.dumps({"message": error_message} if error_message else {}, ensure_ascii=False),
                    json.dumps(verification, ensure_ascii=False, default=str),
                    f"artifact://release/{batch_id}/{artifact_ids[0]}" if artifact_ids else None,
                    ts,
                    task_id,
                ),
            )
            if success and intent:
                from .target_index_queue import TargetIndexQueue

                TargetIndexQueue.register_result(conn, result_id=receipt.lastrowid,
                    project_id=project_id, target_id=target.get("id") or target.get("target_id"),
                    run_id=result.get("run_id"), intent=intent)
        results.append({"task_id": task_id, "status": status, "result": result})
        if cancelled:
            break

    failed = [item for item in results if item["status"] == "failed"]
    with db_conn() as state_conn:
        state_row = state_conn.execute(
            "select status from release_batches where id=?",
            (batch_id,),
        ).fetchone()
    batch_cancelled = bool(
        state_row
        and str(state_row["status"] or "").strip().lower() == "cancelled"
    )
    checkpoint_pending = False
    if not failed and not batch_cancelled:
        api_source_scope = (plan.get("release_scope") or {}).get("api_source_sync")
        # 实例只写了一部分时不推进 API 来源水位，以便修正后重新读取同一窗口。
        from .target_scope_baselines import incomplete_write
        complete_data_scope = all(not incomplete_write(item.get('result') or {}) for item in results)
        limited_api = isinstance(api_source_scope, dict) and api_source_scope.get('row_limit') is not None
        if limited_api:
            with db_conn() as checkpoint_conn:
                append_log(checkpoint_conn, batch_id, 'INFO', '限量试同步不推进正式 API 游标。',
                           {'checkpoint_status': 'held_limited_sample'})
        if isinstance(api_source_scope, dict) and not limited_api and not complete_data_scope:
            with db_conn() as checkpoint_conn:
                append_log(checkpoint_conn, batch_id, 'WARN', '部分范围缺少完整写入回执，保留原 API 游标，下次从同一窗口读取。',
                           {'checkpoint_status': 'held_incomplete_scope'})
        if isinstance(api_source_scope, dict) and not limited_api and complete_data_scope:
            try:
                from .api_source_checkpoint import commit_release_checkpoint

                checkpoint_result = await commit_release_checkpoint(
                    project_id=project_id,
                    release_batch_id=batch_id,
                    target_results=results,
                    dispatch_contract={
                        "dispatch_key": (plan.get("release_scope") or {}).get("api_source_dispatch_key"),
                        **api_source_scope,
                    },
                    plan_checksum=str(plan.get("plan_checksum") or ""),
                    connection_factory=db_conn,
                )
                checkpoint_pending = bool(checkpoint_result and checkpoint_result.get("checkpoint_status") != "confirmed")
                if checkpoint_result is not None:
                    with db_conn() as checkpoint_conn:
                        append_log(
                            checkpoint_conn,
                            batch_id,
                            "INFO",
                            "API source checkpoint 待确认" if checkpoint_pending else "API source checkpoint 已提交",
                            checkpoint_result,
                        )
            except Exception as exc:
                failed.append({
                    "status": "failed",
                    "result": {"error": f"API source checkpoint 提交失败: {exc}"},
                })
    final_status = "cancelled" if batch_cancelled else ("failed" if failed else "needs_retry" if checkpoint_pending else "completed")
    final_error = diagnostic_text("\n\n".join(
        str(item["result"].get("error") or "目标执行失败")
        for item in failed
    )) or None
    if checkpoint_pending and not failed and not batch_cancelled:
        final_error = "API source checkpoint 待确认；目标已完成，持久任务将补交相同 payload"
    if batch_cancelled:
        final_error = final_error or "同步批次已取消"
    assert_release_job_lease(
        job_id=job_id,
        batch_id=batch_id,
        worker_id=lease_owner,
    )
    with db_conn() as conn:
        ts = now_iso()
        conn.execute(
            """
            update release_batches
            set status=?, progress_percent=100, error_message=?, completed_at=?, updated_at=?
            where id=? and status <> 'cancelled'
            """,
            (final_status, final_error, None if checkpoint_pending else ts, ts, batch_id),
        )
        if checkpoint_pending:
            from .checkpoint_outbox import reconcile_batch
            reconcile_batch(conn, batch_id)
            recovered = conn.execute("select status,error_message from release_batches where id=?", (batch_id,)).fetchone()
            final_status, final_error = recovered["status"], recovered["error_message"]
        append_log(
            conn,
            batch_id,
            "ERROR" if failed else "WARN" if batch_cancelled else "INFO",
            (
                "publication plan 执行失败"
                if failed
                else "publication plan 已取消"
                if batch_cancelled
                else "publication plan 执行完成"
            ),
            {"results": results, "plan_id": plan.get("plan_id")},
        )
        updated = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    await _notify_source_change_release_ack(
        project_id=project_id,
        release_batch_id=batch_id,
        scope_type=batch.get("scope_type") or (plan.get("release_scope") or {}).get("scope_type"),
        scope_config=scope_config,
        status=final_status,
        error=final_error,
        result={"targets": results, "failed_target_count": len(failed)},
        main_api_base=main_api_base,
    )
    return BaseResponse(message="同步批次已执行", data=public_release_batch_dict(updated))


def finalize_release_batch_failure(project_id: int, batch_id: int, error: Exception | str) -> bool:
    detail = getattr(error, "detail", None)
    if isinstance(detail, (dict, list)):
        message = json.dumps(detail, ensure_ascii=False, default=str)
    else:
        message = str(detail or error or "同步批次执行失败")
    ts = now_iso()
    with db_conn() as conn:
        batch = conn.execute(
            "select id from release_batches where project_id=? and id=?",
            (project_id, batch_id),
        ).fetchone()
        if not batch:
            return False
        task_update = conn.execute(
            """
            update release_tasks
            set status='failed', progress_percent=100, error_message=?,
                completed_at=coalesce(completed_at, ?), updated_at=?
            where batch_id=? and status in ('pending','queued','running')
            """,
            (message, ts, ts, batch_id),
        )
        batch_update = conn.execute(
            """
            update release_batches
            set status='failed', progress_percent=100, error_message=?,
                completed_at=coalesce(completed_at, ?), updated_at=?
            where project_id=? and id=? and status in ('pending','queued','running')
            """,
            (message, ts, ts, project_id, batch_id),
        )
        changed = task_update.rowcount > 0 or batch_update.rowcount > 0
        if changed:
            append_log(conn, batch_id, "ERROR", "同步批次执行异常", {"error": message})
        return changed


async def execute_release_batch_guarded(
    project_id: int,
    batch_id: int,
    *,
    auth_header: str | None = None,
    main_api_base: str | None = None,
    job_id: int | None = None,
    lease_owner: str | None = None,
):
    try:
        return await execute_release_batch(
            project_id,
            batch_id,
            auth_header=auth_header,
            main_api_base=main_api_base,
            job_id=job_id,
            lease_owner=lease_owner,
        )
    except ReleaseJobLeaseLost:
        raise
    except Exception as exc:
        finalize_release_batch_failure(project_id, batch_id, exc)
        scope_type, scope_config = _release_batch_source_ack_scope(batch_id)
        await _notify_source_change_release_ack(
            project_id=project_id,
            release_batch_id=batch_id,
            scope_type=scope_type,
            scope_config=scope_config,
            status="failed",
            error=str(getattr(exc, "detail", None) or exc),
            result={},
            main_api_base=main_api_base,
        )
        raise


async def execute_release_batch_safely(
    project_id: int,
    batch_id: int,
    *,
    runtime_context_url: str | None = None,
    auth_header: str | None = None,
    job_id: int | None = None,
    lease_owner: str | None = None,
):
    try:
        if runtime_context_url and not load_publication_plan(batch_id, {}):
            with db_conn() as conn:
                row = conn.execute(
                    "select * from release_batches where project_id=? and id=?",
                    (project_id, batch_id),
                ).fetchone()
            if row:
                batch = row_to_dict(row)
                context = await hydrate_runtime_context_url(
                    project_id,
                    runtime_context_url,
                    auth_header=auth_header,
                    scope_type=batch.get("scope_type"),
                    scope_config=batch.get("scope_config") if isinstance(batch.get("scope_config"), dict) else {},
                    runtime_mode="execution",
                    timeout_seconds=300.0,
                    strict=True,
                )
                publication_plan = publication_plan_from_runtime_context(
                    context or {},
                    require_published_candidate=True,
                )
                targets = [
                    item
                    for item in (batch.get("target_summary") or [])
                    if isinstance(item, dict)
                ]
                publication_plan = bind_publication_plan_targets(
                    publication_plan,
                    targets,
                )
                _validate_publication_plan_scope(project_id, batch, publication_plan)
                pin_publication_plan(batch_id, publication_plan)
        result = await execute_release_batch_guarded(
            project_id,
            batch_id,
            auth_header=auth_header,
            main_api_base=infer_main_backend_api_base(runtime_context_url),
            job_id=job_id,
            lease_owner=lease_owner,
        )
        if isinstance(result, BaseResponse) and str((result.data or {}).get("status") or "").lower() == "failed":
            retry_policy = release_batch_retry_policy(
                [
                    item
                    for item in ((result.data or {}).get("target_summary") or [])
                    if isinstance(item, dict)
                ]
            )
            # Retry transport failures with no writes; partial/unknown commits
            # still require the explicitly pinned partial-failure policy.
            return not release_batch_failure_can_retry(batch_id, retry_policy)
        return True
    except ReleaseJobLeaseLost:
        # A different worker owns the retry now. Do not let this stale worker
        # mark the batch failed after its lease has been reclaimed.
        return False
    except Exception as exc:
        if job_id is not None:
            try:
                assert_release_job_lease(
                    job_id=job_id,
                    batch_id=batch_id,
                    worker_id=lease_owner,
                )
            except ReleaseJobLeaseLost:
                return False
        finalize_release_batch_failure(project_id, batch_id, exc)
        # Unknown/contract failures do not become retryable merely because they
        # escaped the target loop. Only transient typed errors are retried.
        facts = release_failure_facts(exc, progress=getattr(exc, "pipeline_result", None))
        return not (facts["retryable"] and not facts["partial_commit"] and facts["write_outcome"] != "commit_unknown")


def execute_release_batch_in_worker_thread(
    project_id: int,
    batch_id: int,
    *,
    runtime_context_url: str | None = None,
    auth_header: str | None = None,
    job_id: int | None = None,
    lease_owner: str | None = None,
) -> bool:
    """Run a release in its own event loop so large batches do not block the API loop."""
    started = time.perf_counter()
    release_logger.info(
        "release_execute_started project_id=%s batch_id=%s job_id=%s entry=queue",
        project_id,
        batch_id,
        job_id,
    )
    try:
        result = asyncio.run(
            execute_release_batch_safely(
                project_id,
                batch_id,
                runtime_context_url=runtime_context_url,
                auth_header=auth_header,
                job_id=job_id,
                lease_owner=lease_owner,
            )
        )
    except Exception as exc:
        release_logger.exception(
            "release_execute_crashed project_id=%s batch_id=%s job_id=%s entry=queue "
            "duration_ms=%.1f error_type=%s",
            project_id,
            batch_id,
            job_id,
            (time.perf_counter() - started) * 1000,
            type(exc).__name__,
        )
        raise
    release_logger.info(
        "release_execute_finished project_id=%s batch_id=%s job_id=%s entry=queue "
        "succeeded=%s duration_ms=%.1f",
        project_id,
        batch_id,
        job_id,
        result,
        (time.perf_counter() - started) * 1000,
    )
    return result


def execute_release_batch_guarded_in_worker_thread(
    project_id: int,
    batch_id: int,
    *,
    auth_header: str | None = None,
    main_api_base: str | None = None,
) -> Any:
    # 接口同步执行这条入口不进 job 队列，队列侧的 release_batch_* 覆盖不到它。
    started = time.perf_counter()
    release_logger.info(
        "release_execute_started project_id=%s batch_id=%s entry=api", project_id, batch_id
    )
    try:
        result = asyncio.run(
            execute_release_batch_guarded(
                project_id,
                batch_id,
                auth_header=auth_header,
                main_api_base=main_api_base,
            )
        )
    except Exception as exc:
        release_logger.exception(
            "release_execute_crashed project_id=%s batch_id=%s entry=api duration_ms=%.1f error_type=%s",
            project_id,
            batch_id,
            (time.perf_counter() - started) * 1000,
            type(exc).__name__,
        )
        raise
    release_logger.info(
        "release_execute_finished project_id=%s batch_id=%s entry=api duration_ms=%.1f",
        project_id,
        batch_id,
        (time.perf_counter() - started) * 1000,
    )
    return result


def _encrypt_release_job_auth(auth_header: str | None) -> str:
    value = str(auth_header or "").strip()
    return encrypt_runtime_secret(value) if value else ""


def _decrypt_release_job_auth(value: str | None) -> str:
    encrypted = str(value or "").strip()
    if not encrypted:
        return ""
    return decrypt_runtime_secret(encrypted)


async def release_job_lease_heartbeat(
    queue: ReleaseJobQueue,
    *,
    job_id: int,
    worker_id: str,
    lease_seconds: int,
    interval_seconds: float | None = None,
) -> None:
    interval = (
        max(0.01, float(interval_seconds))
        if interval_seconds is not None
        else max(1.0, float(lease_seconds) / 3.0)
    )
    delay = interval
    while True:
        await asyncio.sleep(delay)
        try:
            renewed = await asyncio.to_thread(
                queue.renew, job_id, worker_id, lease_seconds=lease_seconds,
            )
        except Exception:
            logging.getLogger(__name__).exception("Release lease renewal failed; retrying job=%s", job_id)
            delay = min(5.0, interval)
            continue
        if not renewed:
            return
        delay = interval


def release_completion_event(batch_id: int) -> str:
    with db_conn() as conn:
        row = conn.execute("select status from release_batches where id=?", (batch_id,)).fetchone()
    status = str(row["status"] if row else "failed")
    return "release.completed" if status == "completed" else "release.cancelled" if status == "cancelled" else "release.failed"


async def _release_job_slot_worker(slot_id: int, gate: Any) -> None:
    queue = ReleaseJobQueue(db_conn)
    worker_id = f"release-worker-{slot_id}-{uuid4().hex[:12]}"
    lease_seconds = 300
    claim_failures = 0
    while True:
        # 动态并发闸门：性能调度调整上限后，多余槽位在此等待而不是退出。
        await gate.acquire()
        try:
            from .checkpoint_outbox import process_one
            await process_one(db_conn, worker_id)
            job = await asyncio.to_thread(
                queue.claim,
                worker_id,
                lease_seconds=lease_seconds,
            )
        except asyncio.CancelledError:
            await gate.release()
            raise
        except Exception:
            await gate.release()
            claim_failures += 1
            RELEASE_CLAIM_FAILURES.add(slot_id)
            logging.getLogger(__name__).exception("Release queue claim failed; retrying slot=%s", slot_id)
            await asyncio.sleep(min(30.0, 0.5 * 2 ** min(claim_failures - 1, 6)))
            continue
        claim_failures = 0
        RELEASE_CLAIM_FAILURES.discard(slot_id)
        if not job:
            await gate.release()
            await asyncio.sleep(max(0.1, float(settings.RELEASE_WORKER_POLL_SECONDS or 0.5)))
            continue
        try:
            payload = job.get("payload") if isinstance(job.get("payload"), dict) else {}
            project_id = int(job["project_id"])
            batch_id = int(job["batch_id"])
            await asyncio.to_thread(
                queue.append_event,
                project_id=project_id,
                batch_id=batch_id,
                event_type="release.started",
                payload={"job_id": job["id"], "attempt": job.get("attempt_count")},
            )
            heartbeat_task = asyncio.create_task(
                release_job_lease_heartbeat(
                    queue,
                    job_id=int(job["id"]),
                    worker_id=worker_id,
                    lease_seconds=lease_seconds,
                )
            )
            try:
                from .checkpoint_outbox import recover_batch
                callback_only = await recover_batch(db_conn, batch_id)
                attempt_no = int(job.get("attempt_count") or 0)
                max_attempts = int(job.get("max_attempts") or 1)
                release_logger.info(
                    "release_batch_started project_id=%s batch_id=%s job_id=%s attempt=%s/%s "
                    "callback_only=%s lease=%s",
                    project_id,
                    batch_id,
                    job["id"],
                    attempt_no,
                    max_attempts,
                    callback_only,
                    lease_seconds,
                )
                started_at = time.perf_counter()
                succeeded = True if callback_only else await asyncio.to_thread(
                    execute_release_batch_in_worker_thread,
                    project_id,
                    batch_id,
                    runtime_context_url=None,
                    auth_header=_decrypt_release_job_auth(payload.get("auth_header_encrypted")),
                    job_id=int(job["id"]),
                    lease_owner=worker_id,
                )
                elapsed_ms = (time.perf_counter() - started_at) * 1000
                if succeeded:
                    completed = await asyncio.to_thread(
                        queue.complete,
                        int(job["id"]),
                        worker_id,
                    )
                    release_logger.info(
                        "release_batch_completed project_id=%s batch_id=%s job_id=%s "
                        "callback_only=%s duration_ms=%.1f marked_complete=%s",
                        project_id,
                        batch_id,
                        job["id"],
                        callback_only,
                        elapsed_ms,
                        completed,
                    )
                    if completed:
                        event_type = await asyncio.to_thread(release_completion_event, batch_id)
                        await asyncio.to_thread(
                            queue.append_event,
                            project_id=project_id,
                            batch_id=batch_id,
                            event_type=event_type,
                            payload={"job_id": job["id"]},
                        )
                else:
                    retry_delay_seconds = int(payload.get("retry_backoff_seconds") or 10)
                    failed = await asyncio.to_thread(
                        queue.fail,
                        int(job["id"]),
                        "release execution failed",
                        worker_id,
                        retry_delay_seconds=retry_delay_seconds,
                    )
                    will_retry = attempt_no < max_attempts
                    release_logger.error(
                        "release_batch_failed project_id=%s batch_id=%s job_id=%s attempt=%s/%s "
                        "duration_ms=%.1f retry_in_seconds=%s will_retry=%s reason=target_reported_failure",
                        project_id,
                        batch_id,
                        job["id"],
                        attempt_no,
                        max_attempts,
                        elapsed_ms,
                        retry_delay_seconds if will_retry else 0,
                        will_retry,
                    )
                    if failed:
                        await asyncio.to_thread(
                            queue.append_event,
                            project_id=project_id,
                            batch_id=batch_id,
                            event_type="release.failed" if int(job.get("attempt_count") or 0) >= int(job.get("max_attempts") or 1) else "release.retry_scheduled",
                            payload={"job_id": job["id"]},
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                retry_delay_seconds = int(payload.get("retry_backoff_seconds") or 10)
                retryable = failure_is_retryable(exc)
                attempt_no = int(job.get("attempt_count") or 0)
                max_attempts = int(job.get("max_attempts") or 1)
                release_logger.exception(
                    "release_batch_crashed project_id=%s batch_id=%s job_id=%s attempt=%s/%s "
                    "error_type=%s retryable=%s",
                    project_id,
                    batch_id,
                    job["id"],
                    attempt_no,
                    max_attempts,
                    type(exc).__name__,
                    retryable,
                )
                failed = await asyncio.to_thread(
                    queue.fail,
                    int(job["id"]),
                    str(exc),
                    worker_id,
                    retry_delay_seconds=retry_delay_seconds,
                    retryable=retryable,
                )
                if failed:
                    retrying = retryable and attempt_no < max_attempts
                    if not retrying:
                        await asyncio.to_thread(finalize_release_batch_failure, project_id, batch_id, exc)
                    else:
                        release_logger.warning(
                            "release_retry_scheduled project_id=%s batch_id=%s job_id=%s "
                            "attempt=%s/%s retry_in_seconds=%s",
                            project_id,
                            batch_id,
                            job["id"],
                            attempt_no,
                            max_attempts,
                            retry_delay_seconds,
                        )
                    await asyncio.to_thread(
                        queue.append_event,
                        project_id=project_id,
                        batch_id=batch_id,
                        event_type="release.retry_scheduled" if retrying else "release.failed",
                        payload={"job_id": job["id"], "error": str(exc)},
                    )
            finally:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
        finally:
            await gate.release()


async def release_job_worker() -> None:
    # 槽位池固定为物理上限（16），实际并发由动态闸门控制，
    # 管理员调整后无需重启：减小上限只是让多余槽位等待，不打断进行中任务。
    from app.runtime_config import DynamicAsyncGate, get_int
    from app.lifecycle import supervise_worker

    max_slots = 16
    gate = DynamicAsyncGate(get_int("release_worker_concurrency"))
    def slot_factory(slot_id: int):
        async def run_slot():
            try:
                await _release_job_slot_worker(slot_id, gate)
            finally:
                RELEASE_CLAIM_FAILURES.discard(slot_id)
        run_slot.__name__ = f"release_slot_{slot_id}"
        return run_slot
    slots = [asyncio.create_task(supervise_worker(slot_factory(slot_id), RELEASE_SLOT_HEALTH)) for slot_id in range(max_slots)]
    queue = ReleaseJobQueue(db_conn)
    async def refresh_limit() -> None:
        while True:
            try:
                gate.set_limit(get_int("release_worker_concurrency"))
                await asyncio.to_thread(queue.reconcile_exhausted_leases)
            except Exception:
                logging.getLogger(__name__).exception("Release queue maintenance failed; retrying")
            await asyncio.sleep(10)

    refresh_task = asyncio.create_task(refresh_limit())
    try:
        await asyncio.gather(*slots)
    finally:
        refresh_task.cancel()
        for task in slots:
            task.cancel()
        if slots:
            await asyncio.gather(*slots, return_exceptions=True)
        try:
            await refresh_task
        except asyncio.CancelledError:
            pass


async def source_change_release_ack_worker() -> None:
    """Deliver durable source-change release acks with claim/lease retries."""

    publisher = SyncEventOutboxPublisher(db_conn)

    async def deliver(event: dict[str, Any]) -> None:
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        if not payload:
            return
        main_api_base = payload.get("main_api_base") or None
        await notify_source_change_release_ack(
            payload=payload,
            main_api_base=main_api_base,
        )

    while True:
        try:
            published = await publisher.publish_once(
                deliver,
                limit=100,
                event_type=SOURCE_CHANGE_RELEASE_ACK_EVENT_TYPE,
                # 目标端 4xx（引用不匹配/状态不允许）重试不会成功 → 进死信，不再无限重排。
                is_permanent_error=lambda exc: isinstance(exc, PermanentDeliveryError),
            )
        except Exception:
            published = 0
        await asyncio.sleep(0.1 if published else 1.0)


async def sync_event_outbox_worker() -> None:
    import redis.asyncio as redis

    client = redis.from_url(settings.REDIS_URL, decode_responses=True)
    publisher = SyncEventOutboxPublisher(db_conn)

    async def send(event: dict[str, Any]) -> None:
        await client.xadd(
            "data-sync:events",
            {
                "event_id": str(event.get("id") or ""),
                "project_id": str(event.get("project_id") or ""),
                "release_batch_id": str(event.get("release_batch_id") or ""),
                "event_type": str(event.get("event_type") or ""),
                "sequence_no": str(event.get("sequence_no") or ""),
                "payload": json.dumps(event.get("payload") or {}, ensure_ascii=False),
            },
            maxlen=10000,
            approximate=True,
        )

    try:
        while True:
            published = await publisher.publish_once(
                send,
                limit=100,
                exclude_event_type=SOURCE_CHANGE_RELEASE_ACK_EVENT_TYPE,
            )
            await asyncio.sleep(0.1 if published else 1.0)
    finally:
        await client.aclose()


@app.post("/api/v1/application/releases/{batch_id}/run")
async def run_release(project_id: int, batch_id: int, request: Request, wait: bool = False):
    ts = now_iso()
    with db_conn() as conn:
        row = conn.execute("select * from release_batches where project_id=? and id=?", (project_id, batch_id)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        current = row_to_dict(row)
    runtime_context_url = request.headers.get("x-plugin-runtime-context-url")
    publication_plan = load_publication_plan(batch_id, {})
    if not publication_plan:
        context = await hydrate_runtime_context(
            request,
            project_id,
            scope_type=current.get("scope_type"),
            scope_config=current.get("scope_config") if isinstance(current.get("scope_config"), dict) else {},
            runtime_mode="execution",
            strict=True,
        )
        publication_plan = publication_plan_from_runtime_context(
            context or {},
            require_published_candidate=True,
        )
        targets = [
            item
            for item in (current.get("target_summary") or [])
            if isinstance(item, dict)
        ]
        publication_plan = bind_publication_plan_targets(
            publication_plan,
            targets,
        )
    _validate_publication_plan_scope(project_id, current, publication_plan)
    await verify_batch_destinations(
        project_id, publication_plan,
        [
            item
            for item in (current.get("target_summary") or [])
            if isinstance(item, dict)
        ],
        current.get("scope_config") or {},
    )
    pin_publication_plan(
        batch_id,
        publication_plan,
    )
    if wait:
        return await execute_release_batch_guarded(
            project_id,
            batch_id,
            auth_header=request.headers.get("authorization"),
            main_api_base=infer_main_backend_api_base(request.headers.get("x-plugin-runtime-context-url")),
        )
    with db_conn() as conn:
        row = conn.execute("select * from release_batches where project_id=? and id=?", (project_id, batch_id)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        current = row_to_dict(row)
        current_status = str(current.get("status") or "").strip().lower()
        if current_status in {"completed", "cancelled"}:
            raise HTTPException(
                status_code=409,
                detail="当前同步批次已经结束，请新建批次或对失败批次执行重试",
            )
        if current_status == "failed":
            # 真机缺陷（2026-09-20，项目 33 批次 70）：`/run` 原本把失败批次也当成"待执行"，
            # 无条件重置成 running(5%) 并清空 error_message。平台的 API 数据源派发器
            # （services/api_source_sync_dispatcher.py）会对**已终态 job** 的批次反复调 `/run`，
            # 于是批次被反复"复活"成 running 却永远没有可领取的 job —— 表现就是"批次挂在 running
            # 18 天"。失败批次的正确入口是 `/retry`（重置批次、任务与检查点后重新执行）。
            raise HTTPException(
                status_code=409,
                detail="当前同步批次已失败，请先执行重试（重置批次与任务）后再运行",
            )
        if current_status == "running":
            return BaseResponse(message="同步批次正在执行", data=public_release_batch_dict(current))
        conn.execute(
            """
            update release_batches
            set status='running', progress_percent=5, started_at=coalesce(started_at, ?), error_message=null, updated_at=?
            where id=?
            """,
            (ts, ts, batch_id),
        )
        append_log(conn, batch_id, "INFO", "同步批次已提交后台执行", {})
        updated = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    queue = ReleaseJobQueue(db_conn)
    retry_policy = release_batch_retry_policy(
        [
            item
            for item in (current.get("target_summary") or [])
            if isinstance(item, dict)
        ]
    )
    job = queue.enqueue(
        project_id=project_id,
        batch_id=batch_id,
        payload={
            "auth_header_encrypted": _encrypt_release_job_auth(request.headers.get("authorization")),
            "plan_id": publication_plan.get("plan_id"),
            "plan_checksum": publication_plan.get("plan_checksum"),
            "retry_backoff_seconds": retry_policy["backoff_seconds"],
        },
        max_attempts=retry_policy["max_attempts"],
    )
    queue.append_event(
        project_id=project_id,
        batch_id=batch_id,
        event_type="release.queued",
        payload={
            "job_id": job.get("id"),
            "max_attempts": retry_policy["max_attempts"],
            "retry_backoff_seconds": retry_policy["backoff_seconds"],
        },
    )
    response_data = public_release_batch_dict(updated)
    response_data["release_job_id"] = job.get("id")
    return BaseResponse(message="同步批次已进入持久化队列", data=response_data)


@app.post("/api/v1/application/releases/{batch_id}/retry")
async def retry_release(project_id: int, batch_id: int, payload: Dict[str, Any] | None = None):
    with db_conn() as conn:
        row = conn.execute(
            "select * from release_batches where project_id=? and id=? for update",
            (project_id, batch_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        current_status = str(row["status"] or "").strip().lower()
        if current_status in {"pending", "queued", "running"}:
            raise HTTPException(status_code=409, detail="同步批次正在执行，不能重试")
        if current_status == "completed":
            raise HTTPException(status_code=409, detail="同步批次已完成，不能重试")
        active_job = conn.execute(
            """
            select id from release_jobs
            where batch_id=? and status in ('queued','running')
            limit 1
            """,
            (batch_id,),
        ).fetchone()
        if active_job:
            raise HTTPException(status_code=409, detail="同步批次仍有后台任务执行，不能重试")
        ts = now_iso()
        conn.execute("delete from release_results where batch_id=?", (batch_id,))
        conn.execute("delete from sync_event_outbox where release_batch_id=?", (batch_id,))
        conn.execute("delete from release_jobs where batch_id=?", (batch_id,))
        conn.execute("delete from release_tasks where batch_id=?", (batch_id,))
        conn.execute(
            "delete from release_artifacts where batch_id=? and artifact_type <> 'publication_plan_snapshot'",
            (batch_id,),
        )
        conn.execute("delete from class_progress where release_batch_id=?", (batch_id,))
        # A retry is a new execution attempt.  Remove staged rows and source
        # checkpoints so the immutable publication plan is evaluated again
        # instead of silently resuming an already completed run.
        conn.execute("delete from pipeline_runs where release_batch_id=?", (batch_id,))
        scope_config = row_to_dict(row).get("scope_config") or {}
        if not isinstance(scope_config, dict):
            scope_config = {}
        scope_config = dict(scope_config)
        scope_config.pop("checkpoint_expired", None)
        conn.execute(
            """
            update release_batches
            set status='draft',
                progress_percent=0,
                scope_config=?,
                error_message=null,
                started_at=null,
                completed_at=null,
                updated_at=?
            where id=?
            """,
            (json.dumps(scope_config, ensure_ascii=False), ts, batch_id),
        )
        append_log(conn, batch_id, "INFO", "同步批次已重置，旧任务结果已清理", {"retry_mode": (payload or {}).get("retry_mode")})
        updated = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    return BaseResponse(message="同步批次已重置", data=public_release_batch_dict(updated))


@app.post("/api/v1/application/releases/{batch_id}/cancel")
async def cancel_release(project_id: int, batch_id: int, payload: Dict[str, Any] | None = None):
    ts = now_iso()
    with db_conn() as conn:
        row = conn.execute("select * from release_batches where project_id=? and id=? for update", (project_id, batch_id)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        current_status = str(row["status"] or "").strip().lower()
        if current_status not in {"draft", "pending", "queued", "running", "paused"}:
            if current_status == "cancelled":
                return BaseResponse(message="同步批次已取消", data=public_release_batch_dict(row))
            raise HTTPException(status_code=409, detail="当前同步批次不允许取消")
        conn.execute(
            "update release_batches set status='cancelled', completed_at=?, updated_at=? where id=? and status in ('draft','pending','queued','running','paused')",
            (ts, ts, batch_id),
        )
        conn.execute(
            """
            update release_tasks
            set status='cancelled',
                error_message=coalesce(error_message, '同步批次已取消'),
                completed_at=coalesce(completed_at, ?), updated_at=?
            where batch_id=? and status in ('pending','queued','running','paused')
            """,
            (ts, ts, batch_id),
        )
        conn.execute(
            "update release_jobs set status='cancelled', completed_at=?, lease_owner=null, lease_until=null, updated_at=? where batch_id=? and status in ('queued','running','paused')",
            (ts, ts, batch_id),
        )
        append_log(conn, batch_id, "INFO", "用户已取消同步，保留已提交批次和检查点", {})
        updated = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    return BaseResponse(message="同步批次已取消", data=public_release_batch_dict(updated))


@app.delete("/api/v1/application/releases/{batch_id}")
async def delete_release(project_id: int, batch_id: int):
    with db_conn() as conn:
        state = conn.execute("select status from release_batches where project_id=? and id=? for update",
                             (project_id, batch_id)).fetchone()
        if state and state["status"] in {"pending", "queued", "running"}:
            raise HTTPException(409, "请先取消正在执行的同步，再删除记录")
        if state:
            conn.execute("delete from pipeline_runs where release_batch_id=? and project_id=?", (batch_id, project_id))
            conn.execute("delete from release_batches where project_id=? and id=?", (project_id, batch_id))
    return BaseResponse(message="同步批次已删除", data={"id": batch_id})


@app.post("/api/v1/application/releases/{batch_id}/pause")
async def pause_release(project_id: int, batch_id: int):
    """暂停一个尚未执行完的发布批次，阻止其被 worker 领取执行。

    暂停保留暂存数据和检查点，恢复后从已确认的位置继续。
    """
    ts = now_iso()
    with db_conn() as conn:
        row = conn.execute(
            "select * from release_batches where project_id=? and id=? for update",
            (project_id, batch_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        current_status = str(row["status"] or "").strip().lower()
        if current_status in {"completed", "failed", "cancelled"}:
            raise HTTPException(status_code=409, detail="当前同步批次已结束，不能暂停")
        if current_status == "paused":
            return BaseResponse(message="同步批次已暂停", data=public_release_batch_dict(row))
        conn.execute(
            "update release_batches set status='paused', updated_at=? where id=?",
            (ts, batch_id),
        )
        conn.execute(
            """
            update release_jobs set status='paused', lease_owner=null, lease_until=null, updated_at=?
            where batch_id=? and status in ('queued','running')
            """,
            (ts, batch_id),
        )
        conn.execute(
            """
            update release_tasks set status='paused', updated_at=?
            where batch_id=? and status in ('pending','queued','running')
            """,
            (ts, batch_id),
        )
        append_log(conn, batch_id, "INFO", "同步批次已暂停", {})
        updated = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    return BaseResponse(message="同步批次已暂停", data=public_release_batch_dict(updated))


@app.post("/api/v1/application/releases/{batch_id}/resume")
async def resume_release(project_id: int, batch_id: int):
    """恢复一个已暂停的发布批次，让其后台任务重新进入可领取队列。"""
    ts = now_iso()
    with db_conn() as conn:
        row = conn.execute(
            "select * from release_batches where project_id=? and id=? for update",
            (project_id, batch_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="同步批次不存在")
        current_status = str(row["status"] or "").strip().lower()
        if current_status not in {"paused", "failed", "cancelled"}:
            raise HTTPException(status_code=409, detail="只有已暂停、失败或已取消的批次可以续跑")
        tasks = conn.execute("select status,runtime_summary from release_tasks where batch_id=?", (batch_id,)).fetchall()
        if any(needs_new_source_plan(dict(task)) for task in tasks):
            raise HTTPException(409, "原计划的来源质量校验未通过。请修正来源数据或关系定义，再发起新同步。")
        if _decode_json_object(row["scope_config"]).get("checkpoint_expired"):
            raise HTTPException(409, "这次同步的暂存数据已到期清理。已确认的写入记录已保留，请发起新同步。")
        job = conn.execute("select id from release_jobs where batch_id=? for update", (batch_id,)).fetchone()
        if not job:
            # Synchronously started standard releases also have a frozen plan.
            artifact = conn.execute("select id from release_artifacts where batch_id=? and artifact_type='publication_plan_snapshot' limit 1",
                                    (batch_id,)).fetchone()
            if not artifact or row["source_type"] != "data_sync":
                raise HTTPException(409, "这条记录没有可续跑的标准同步计划")
            conn.execute("""
                insert into release_jobs(project_id,batch_id,status,payload,attempt_count,max_attempts,
                    available_at,created_at,updated_at) values (?,?,'queued','{}',0,1,?,?,?)
            """, (project_id, batch_id, ts, ts, ts))
        else:
            conn.execute("""
                update release_jobs set status='queued', attempt_count=0, completed_at=null,
                    error_message=null, available_at=?, lease_owner=null, lease_until=null, updated_at=? where id=?
            """, (ts, ts, job["id"]))
        conn.execute("update release_batches set status='queued',error_message=null,completed_at=null,updated_at=? where id=?",
                     (ts, batch_id))
        conn.execute("""
            update release_tasks set status='queued',error_message=null,completed_at=null,updated_at=?
            where batch_id=? and status in ('failed','cancelled','paused')
        """, (ts, batch_id))
        append_log(conn, batch_id, "INFO", "按原计划与已确认的目标检查点续跑", {})
        updated = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    return BaseResponse(message="同步批次已恢复", data=public_release_batch_dict(updated))


def ensure_project_namespace(project_id: int, namespace: str | None, *, make_default: bool = False, target_id: int | None = None) -> dict[str, Any]:
    namespace_name = m3_identifier(namespace or infer_project_namespace_name(project_id), fallback="default")
    if not namespace_name or namespace_name == "default":
        return {}
    ts = now_iso()
    with db_conn() as conn:
        target = conn.execute(
            """
            select id from publish_targets
            where project_id=? and is_active=1 and lower(target_type) in ('m3', 'onn') and (?::bigint is null or id=?)
            order by is_primary desc, id asc
            limit 1
            """,
            (project_id, target_id, target_id),
        ).fetchone()
        if target_id and not target:
            raise HTTPException(422, "所选项目目标不是可用的 M3 命名空间目标")
        if make_default:
            conn.execute("update namespaces set is_default=0 where project_id=?", (project_id,))
        conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            on conflict(project_id,name,(coalesce(target_id,0))) do update set
              is_active=1,
              is_default=case when excluded.is_default=1 then 1 else namespaces.is_default end,
              target_id=coalesce(excluded.target_id, namespaces.target_id),
              updated_at=excluded.updated_at
            """,
            (
                project_id,
                namespace_name,
                namespace_name,
                "由同步批次或主服务插件上下文自动同步的命名空间",
                int(target["id"]) if target else None,
                1 if make_default else 0,
                1,
                json.dumps({"source": "sync_scope", "auto_created": True}, ensure_ascii=False),
                ts,
                ts,
            ),
        )
        row = conn.execute(
            "select * from namespaces where project_id=? and name=? and target_id is not distinct from ? and is_active=1",
            (project_id, namespace_name, target["id"] if target else None),
        ).fetchone()
    return row_to_dict(row) if row else {}


@app.get("/api/v1/projects/{project_id}/namespaces")
async def list_namespaces(project_id: int):
    with db_conn() as conn:
        conn.execute(
            """
            update namespaces
            set is_active=0, updated_at=?
            where project_id=?
              and lower(name)='default'
              and config::jsonb ->> 'source'='sync_scope'
              and coalesce((config::jsonb ->> 'auto_created')::boolean, false)=true
            """,
            (now_iso(), project_id),
        )
        rows = conn.execute("select * from namespaces where project_id=? and is_active=1 order by is_default desc, id asc", (project_id,)).fetchall()
    items = [row_to_dict(row) for row in rows]
    for item in items:
        config = item.get("config") if isinstance(item.get("config"), dict) else {}
        exists_on_m3 = bool(config.get("exists_on_m3") or config.get("m3_synced") or config.get("m3_import_source") == "m3_import")
        item["exists_on_m3"] = exists_on_m3
        item["m3_synced"] = bool(config.get("m3_synced") or exists_on_m3)
    return BaseResponse(data={"items": items, "total": len(items)})


async def remote_m3_namespace_names(project_id: int, target_id: Any = None) -> set[str]:
    """读取 M3 根命名空间清单（小写 name 集合）。

    **不能读不到就当空**：调用方用它判断「远端是否已有同名命名空间」，
    把读取失败降级成「远端没有」会让手填同名绕过在弱网下继续成立。这里让异常往上抛，
    调用方按 fail-closed 拒绝创建（没有配置 M3 目标的项目才返回空集合）。
    """

    target = get_target_detail(project_id, target_id) if target_id else get_project_m3_target(project_id)
    if not target:
        return set()
    ok, message, auth_header, endpoint = await resolve_m3_target(
        target.get("endpoint") or "", target.get("auth_config") or {}, target.get("config") or {}
    )
    if not ok or not auth_header or not endpoint:
        raise RuntimeError(message or "M3/ONN 目标凭据无效，无法读取命名空间清单")
    payload = await m3_get_json(target, "/mxobject/schema/class/list", {"id": "/"})
    if not any(isinstance((payload or {}).get(k), list) for k in ("message", "data")):
        raise ValueError("M3 根命名空间清单格式错误")
    return {
        str(extract_m3_namespace_name(item) or "").strip().lower()
        for item in extract_m3_rows(payload)
        if str(extract_m3_namespace_name(item) or "").strip()
    }


@app.post("/api/v1/projects/{project_id}/namespaces")
async def create_namespace(project_id: int, payload: Dict[str, Any]):
    created_at = now_iso()
    name = str(payload.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="命名空间名称不能为空")
    target_id = payload.get("target_id")
    if target_id is None:
        target = get_project_m3_target(project_id)
        target_id = target.get("id") if target else None
    # 手填同名绕过：M3 上已存在同名命名空间时不允许再登记一条本地记录（否则后续
    # 一键同步的「本体结构」步骤会把该命名空间里不属于本平台的类清空并 drop）。
    # 需要对接已有命名空间请走「从 M3 导入命名空间」（导入会记录 exists_on_m3）。
    normalized_name = name.strip().strip("/").lower()
    if is_m3_builtin_namespace(normalized_name):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "m3_builtin_namespace_create_forbidden",
                "message": (
                    f"「{name}」是 M3 自带的系统命名空间，不能作为同步命名空间使用；"
                    "请新建业务命名空间，或在弹框里「从 M3 导入」业务命名空间。"
                ),
                "namespace": name,
            },
        )
    try:
        remote_names = await remote_m3_namespace_names(project_id, target_id)
    except Exception as exc:  # noqa: BLE001 - 读不到时拒绝而不是放行（否则「同名绕过」在弱网下仍然成立）
        raise HTTPException(
            status_code=409,
            detail={
                "code": "m3_namespace_existence_unverified",
                "message": (
                    "无法读取 M3 命名空间清单（网络或凭据异常），为避免与远端已有命名空间重名，已拒绝创建；"
                    "请确认 M3 可达后重试。"
                ),
                "namespace": name,
                "error": _error_text(exc)[:300],
            },
        ) from exc
    if normalized_name and normalized_name in remote_names:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "m3_namespace_already_exists_remote",
                "message": (
                    f"M3 上已存在同名命名空间「{name}」，不能手动新建同名记录"
                    "（会影响该命名空间里已有的对象/关系）。请换一个名字，或走「从 M3 导入命名空间」登记已有命名空间。"
                ),
                "namespace": name,
            },
        )
    with db_conn() as conn:
        if payload.get("is_default"):
            conn.execute("update namespaces set is_default=0 where project_id=?", (project_id,))
        try:
            cursor = conn.execute(
                """
                insert into namespaces
                (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    project_id,
                    name,
                    payload.get("display_name") or name,
                    payload.get("description") or "",
                    target_id,
                    1 if payload.get("is_default") else 0,
                    1,
                    json.dumps(payload.get("config") or {}, ensure_ascii=False),
                    created_at,
                    created_at,
                ),
            )
        except IntegrityError as exc:
            raise HTTPException(status_code=400, detail="命名空间已存在") from exc
        row = conn.execute("select * from namespaces where id=?", (cursor.lastrowid,)).fetchone()
    namespace_id = int(row["id"])
    if payload.get("create_on_m3"):
        try:
            await sync_namespace_to_m3(namespace_id)
        except Exception as exc:
            with db_conn() as conn:
                conn.execute("delete from namespaces where id=?", (namespace_id,))
            detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            raise HTTPException(status_code=getattr(exc, "status_code", 502), detail=f"命名空间同步到 M3 失败: {detail}") from exc
        with db_conn() as conn:
            row = conn.execute("select * from namespaces where id=?", (namespace_id,)).fetchone()

    item = row_to_dict(row)
    config = item.get("config") if isinstance(item.get("config"), dict) else {}
    item["exists_on_m3"] = bool(config.get("exists_on_m3") or config.get("m3_synced"))
    item["m3_synced"] = bool(config.get("m3_synced") or item["exists_on_m3"])
    message = "命名空间已创建并同步到 M3" if item["m3_synced"] else "命名空间已创建"
    return BaseResponse(code=201, message=message, data=item)


@app.post("/api/v1/projects/{project_id}/namespaces/{namespace_id}/blue-green")
async def blue_green_namespace(project_id: int, namespace_id: int):
    """为 M3 硬边界变更（类型变更/对象重命名等）创建蓝绿命名空间。

    生成新 namespace（旧名 + _v{n} 后缀），在 M3 上创建并标记为蓝绿候选；
    旧 namespace 保留用于回滚。调用方随后用新 namespace 全量同步并
    ``set-default`` 切换。
    """
    with db_conn() as conn:
        old_row = conn.execute(
            "select * from namespaces where id=? and project_id=? and is_active=1",
            (namespace_id, project_id),
        ).fetchone()
    if not old_row:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    old_name = str(old_row["name"] or "").strip()
    if not old_name:
        raise HTTPException(status_code=400, detail="旧命名空间缺少名称")
    target_id = old_row["target_id"]

    # 生成新名：旧名_v{n}，递增 n 避免与已有 namespace 冲突
    with db_conn() as conn:
        existing_names = {
            str(r["name"] or "").strip()
            for r in conn.execute(
                "select name from namespaces where project_id=? and is_active=1",
                (project_id,),
            ).fetchall()
        }
    new_name = old_name
    seq = 2
    while new_name in existing_names:
        new_name = f"{old_name}_v{seq}"
        seq += 1

    created_at = now_iso()
    with db_conn() as conn:
        cursor = conn.execute(
            """
            insert into namespaces
            (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                project_id,
                new_name,
                new_name,
                f"蓝绿命名空间（由 {old_name} 切换）",
                target_id,
                0,  # 新 namespace 不设为默认，调用方同步后手动 set-default
                1,
                json.dumps(
                    {
                        "blue_green": True,
                        "blue_green_from_namespace_id": int(namespace_id),
                        "blue_green_from": old_name,
                    },
                    ensure_ascii=False,
                ),
                created_at,
                created_at,
            ),
        )
        new_row = conn.execute(
            "select * from namespaces where id=?", (cursor.lastrowid,)
        ).fetchone()
    new_id = int(new_row["id"])
    try:
        await sync_namespace_to_m3(new_id)
    except Exception as exc:
        with db_conn() as conn:
            conn.execute("update namespaces set is_active=0 where id=?", (new_id,))
        raise HTTPException(
            status_code=getattr(exc, "status_code", 502),
            detail=f"蓝绿命名空间同步到 M3 失败: {exc}",
        ) from exc

    return BaseResponse(
        message=f"蓝绿命名空间已创建：{new_name}",
        data={
            **row_to_dict(new_row),
            "blue_green": True,
            "switch_action": "sync_then_set_default",
        },
    )


@app.put("/api/v1/namespaces/{namespace_id}")
async def update_namespace(namespace_id: int, payload: Dict[str, Any]):
    updated_at = now_iso()
    with db_conn() as conn:
        row = conn.execute("select * from namespaces where id=?", (namespace_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="命名空间不存在")
        if payload.get("is_default"):
            conn.execute("update namespaces set is_default=0 where project_id=?", (row["project_id"],))
        conn.execute(
            """
            update namespaces
            set display_name=?, description=?, target_id=?, is_default=?, config=?, updated_at=?
            where id=?
            """,
            (
                payload.get("display_name", row["display_name"]),
                payload.get("description", row["description"]),
                payload.get("target_id", row["target_id"]),
                1 if payload.get("is_default", row["is_default"]) else 0,
                json.dumps(payload.get("config", json.loads(row["config"] or "{}")), ensure_ascii=False),
                updated_at,
                namespace_id,
            ),
        )
        updated = conn.execute("select * from namespaces where id=?", (namespace_id,)).fetchone()
    return BaseResponse(message="命名空间已更新", data=row_to_dict(updated))


@app.post("/api/v1/namespaces/{namespace_id}/set-default")
async def set_default_namespace(namespace_id: int):
    with db_conn() as conn:
        row = conn.execute("select * from namespaces where id=?", (namespace_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="命名空间不存在")
        conn.execute("update namespaces set is_default=0 where project_id=?", (row["project_id"],))
        conn.execute("update namespaces set is_default=1 where id=?", (namespace_id,))
        updated = conn.execute("select * from namespaces where id=?", (namespace_id,)).fetchone()
    return BaseResponse(message="默认命名空间已更新", data=row_to_dict(updated))


@app.get("/api/v1/projects/{project_id}/namespaces/{namespace_id}/delete-preview")
async def namespace_delete_preview(project_id: int, namespace_id: int):
    return BaseResponse(data={"namespace_id": namespace_id, "project_id": project_id, "blocked": False, "warnings": []})


@app.post("/api/v1/projects/{project_id}/namespaces/{namespace_id}/delete")
async def delete_namespace(project_id: int, namespace_id: int):
    with db_conn() as conn:
        conn.execute("update namespaces set is_active=0 where project_id=? and id=?", (project_id, namespace_id))
    return BaseResponse(message="命名空间已删除", data={"id": namespace_id})


def resolve_namespace_m3_target(project_id: int, namespace: dict[str, Any]) -> dict[str, Any]:
    target = None
    if namespace.get("target_id"):
        target = get_target_detail(project_id, int(namespace["target_id"]))
        if not target or not target.get("is_active", True) or target.get("target_type") not in {"m3", "onn"}:
            raise HTTPException(409, detail="命名空间绑定的 M3 目标已变更或停用，请重新核对绑定。")
    if not target:
        target = get_project_m3_target(project_id)
    if not target:
        raise HTTPException(status_code=400, detail="当前项目没有可用的 ONN/M3 目标")
    return target


def normalize_namespace_clear_class(namespace_name: str, item: Any) -> dict[str, Any] | None:
    normalized = normalize_m3_class_item(item)
    class_name = m3_existing_identifier(normalized.get("name"))
    if not class_name or class_name == namespace_name:
        return None
    path = str(normalized.get("path") or "").strip().rstrip("/")
    if path == f"/{namespace_name}":
        return None
    return {
        "name": class_name,
        "short_name": class_name,
        "display_name": normalized.get("display_name") or class_name,
        "row_count": 0,
    }


async def count_m3_class_rows_batch(
    endpoint: str,
    auth_header: str,
    namespace_name: str,
    class_names: list[str],
    client: httpx.AsyncClient,
) -> dict[str, int]:
    """逐类读取真实数量；M3 的多语句查询可能只返回第一条结果。"""

    statements: list[tuple[str, str]] = []
    namespace = m3_identifier(namespace_name, fallback="default")
    for class_name in class_names:
        existing_class_name = m3_existing_identifier(class_name)
        if existing_class_name:
            statements.append(
                (
                    str(class_name),
                    f"select count(*) from /{namespace}/{existing_class_name}",
                )
            )
    semaphore = asyncio.Semaphore(4)

    async def read_count(name: str, statement: str):
        async with semaphore:
            try:
                payload = await m3_request(endpoint, auth_header, statement, client=client)
                values = extract_m3_count_values(payload)
                if len(values) == 1 and int(values[0]) >= 0:
                    return name, int(values[0])
            except Exception:
                # 缺键表示未获取，不能把权限/网络/协议失败伪装为真实的 0 条。
                pass
            return name, None

    results = await asyncio.gather(*(read_count(name, statement) for name, statement in statements))
    return {name: count for name, count in results if count is not None}


async def build_namespace_clear_preview(project_id: int, namespace_id: int) -> dict[str, Any]:
    namespace = get_namespace_row(project_id, namespace_id)
    if not namespace:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    namespace_name = m3_identifier(namespace.get("name"), fallback="default")
    if not namespace_name:
        raise HTTPException(status_code=400, detail="命名空间名称无效")
    target = resolve_namespace_m3_target(project_id, namespace)
    try:
        class_payload = await m3_get_json(target, "/mxobject/schema/class/list", {"id": f"/{namespace_name}"})
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"查询 M3 命名空间内容失败: {exc}") from exc
    classes = [
        item
        for item in (normalize_namespace_clear_class(namespace_name, row) for row in extract_m3_rows(class_payload))
        if item
    ]
    remote_rows = extract_m3_rows(class_payload)
    edge_types = [{"name": name} for name in sorted(extract_remote_m3_relation_names(
        [item for item in remote_rows if item.get("relation") or item.get("edge_name") or item.get("relation_name")]
    ))]
    ok, message, auth_header, endpoint = await resolve_m3_target(
        target.get("endpoint") or "",
        target.get("auth_config") or {},
        target.get("config") or {},
    )
    if not ok or not auth_header or not endpoint:
        raise HTTPException(status_code=400, detail=message)
    async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
        counts = await count_m3_class_rows_batch(
            endpoint,
            auth_header,
            namespace_name,
            [item["short_name"] for item in classes],
            client,
        )
        for item in classes:
            item["row_count"] = counts.get(item["short_name"], 0)
    mql_preview = [
        *(f"delete from /{namespace_name}/{item['short_name']} with version" for item in classes),
        *(f"drop edge type {namespace_name}.{item['name']}" for item in edge_types),
        *(f"drop class if exists /{namespace_name}/{item['short_name']}" for item in classes),
    ]
    from .targets.destination import digest, physical_location
    preview_key = digest([project_id, target["id"], physical_location(target, namespace_name), sorted(mql_preview)])
    return {
        "namespace_id": namespace_id,
        "project_id": project_id,
        "namespace": namespace_name,
        "confirmation_text": namespace_name, "preview_key": preview_key,
        "blocked": False,
        "warnings": [],
        "class_count": len(classes),
        "edge_type_count": len(edge_types),
        "relation_type_count": len(edge_types),
        "total_data_rows": sum(int(item.get("row_count") or 0) for item in classes),
        "classes": classes,
        "edge_types": edge_types,
        "mql_preview": mql_preview,
        "_target": target,
    }


@app.get("/api/v1/projects/{project_id}/namespaces/{namespace_id}/clear-preview")
async def namespace_clear_preview(project_id: int, namespace_id: int):
    preview = await build_namespace_clear_preview(project_id, namespace_id)
    return BaseResponse(data={key: value for key, value in preview.items() if not key.startswith("_")})


@app.post("/api/v1/projects/{project_id}/namespaces/{namespace_id}/clear-data")
async def clear_namespace_data(project_id: int, namespace_id: int, payload: Dict[str, Any]):
    preview = await build_namespace_clear_preview(project_id, namespace_id)
    expected = preview["confirmation_text"]
    if str(payload.get("confirmation_text") or "").strip() != expected:
        raise HTTPException(status_code=400, detail="请输入完整命名空间名称确认")
    if payload.get("preview_key") != preview["preview_key"]:
        raise HTTPException(409, detail={"code":"namespace_clear_preview_changed",
            "message":"请重新预览当前目标与清理范围，再确认清理。"})
    target = preview["_target"]
    ok, message, auth_header, endpoint = await resolve_m3_target(
        target.get("endpoint") or "",
        target.get("auth_config") or {},
        target.get("config") or {},
    )
    if not ok or not auth_header or not endpoint:
        raise HTTPException(status_code=400, detail=message)
    executed: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=30.0, verify=False) as client:
        for statement in preview["mql_preview"]:
            try:
                await m3_request(endpoint, auth_header, statement, client=client)
                executed.append({"mql": statement, "status": "completed"})
            except Exception as exc:
                errors.append({"mql": statement, "error": str(exc)[:500]})
                break
    public_preview = {key: value for key, value in preview.items() if not key.startswith("_")}
    status = "completed" if not errors else "failed"
    create_remote_operation(
        project_id=project_id,
        operation_type="m3_namespace_clear",
        operation_name=f"清空命名空间 {preview['namespace']}",
        status=status,
        namespace_id=namespace_id,
        namespace_name=preview["namespace"],
        target_id=target.get("id") or target.get("target_id"),
        target_kind=target.get("target_type") or target.get("type") or "m3",
        target_name=target.get("name") or target.get("target_key"),
        risk_level="L3",
        preview={"content": public_preview},
        summary={"executed_count": len(executed), "failed_count": len(errors)},
        result_payload={"executed": executed, "errors": errors},
        error_message="; ".join(item["error"] for item in errors)[:1000] if errors else None,
    )
    if errors:
        raise HTTPException(status_code=502, detail=f"命名空间数据清空失败: {errors[0]['error']}")
    return BaseResponse(
        message=f"命名空间 \"{preview['namespace']}\" 数据已清空",
        data={
            **public_preview,
            "executed": executed,
            "executed_count": len(executed),
            "status": status,
        },
    )


@app.post("/api/v1/namespaces/{namespace_id}/sync-m3")
async def sync_namespace_to_m3(namespace_id: int):
    with db_conn() as conn:
        row = conn.execute("select * from namespaces where id=? and is_active=1", (namespace_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="命名空间不存在")

    namespace = row_to_dict(row)
    project_id = int(namespace["project_id"])
    target = None
    if namespace.get("target_id"):
        target = get_target_detail(project_id, int(namespace["target_id"]))
        if target and not target.get("is_active", True):
            target = None
    if not target:
        target = get_project_m3_target(project_id)
    if not target:
        raise HTTPException(status_code=400, detail="当前项目没有可用的 ONN/M3 目标")

    ok, message, auth_header, endpoint = await resolve_m3_target(
        target.get("endpoint") or "",
        target.get("auth_config") or {},
        target.get("config") or {},
    )
    if not ok or not auth_header or not endpoint:
        raise HTTPException(status_code=400, detail=message)

    mql = build_create_namespace_mql(namespace["name"])
    try:
        result = await m3_request(endpoint, auth_header, mql)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"命名空间同步到 M3 失败: {exc}") from exc

    ts = now_iso()
    config = namespace.get("config") if isinstance(namespace.get("config"), dict) else {}
    config = {
        **config,
        "m3_synced": True,
        "m3_synced_at": ts,
        "m3_target_id": target.get("id") or target.get("target_id"),
        "m3_endpoint": endpoint,
        "m3_last_mql": mql,
    }
    with db_conn() as conn:
        conn.execute(
            """
            update namespaces
            set target_id=coalesce(target_id, ?), config=?, updated_at=?
            where id=?
            """,
            (
                target.get("id") or target.get("target_id"),
                json.dumps(config, ensure_ascii=False),
                ts,
                namespace_id,
            ),
        )

    return BaseResponse(
        message=f"命名空间 \"{namespace['name']}\" 已同步到 M3",
        data={
            "namespace_id": namespace_id,
            "namespace": namespace["name"],
            "target_id": target.get("id") or target.get("target_id"),
            "endpoint": endpoint,
            "status": "completed",
            "mql": mql,
            "m3_result": result,
            "synced_at": ts,
        },
    )


def get_project_m3_target(project_id: int) -> dict[str, Any] | None:
    targets = get_project_m3_targets(project_id)
    return targets[0] if targets else None




def get_target_detail(project_id: int, target_id: int) -> dict[str, Any] | None:
    with db_conn() as conn:
        row = conn.execute("select * from publish_targets where project_id=? and id=?", (project_id, target_id)).fetchone()
    return runtime_target_dict(row) if row else None


@app.get("/api/v1/application/targets/{target_id}/export-sql")
async def export_postgresql_target_sql(
    project_id: int,
    target_id: int,
    include_data: bool = True,
    schema: str | None = None,
    data_format: str = "insert",
):
    """PostgreSQL / 达梦目标 SQL 导出（DDL + 数据，流式返回）。

    默认 PostgreSQL 使用 INSERT 兼容模式，保证 DBeaver/Navicat/pgAdmin 可直接执行；
    需要 psql -f 高速导入时显式传 data_format=copy。达梦固定多行 INSERT。
    两者都是表先建、数据后导、约束最后补，避免边导边校验外键。
    前端以 blob 下载，服务端不落临时大文件。
    """

    target = get_target_detail(int(project_id), int(target_id))
    if not target:
        raise HTTPException(status_code=404, detail="同步目标不存在")
    target_type = str(target.get("target_type") or "").strip().lower()
    if target_type not in {"postgresql", "dm"}:
        raise HTTPException(status_code=400, detail="只有 PostgreSQL/达梦目标支持导出 SQL")
    if target_type == "postgresql":
        from .targets.plugins.postgresql.export_sql import iter_postgresql_sql_dump
        try:
            publication_plan = publication_plan_from_runtime_context(
                get_plugin_context_payload(int(project_id)) or {}
            )
        except (TypeError, ValueError):
            publication_plan = {}
        generator = iter_postgresql_sql_dump(
            target,
            schema=schema,
            include_data=bool(include_data),
            data_format=data_format,
            publication_plan=publication_plan,
        )
        filename_prefix = "postgresql"
    else:
        from .targets.plugins.dm.export_sql import iter_dm_sql_dump
        generator = iter_dm_sql_dump(
            target,
            schema=schema,
            include_data=bool(include_data),
        )
        filename_prefix = "dm"

    filename = f"{filename_prefix}-{target.get('target_key') or target_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}.sql"

    try:
        # 先取第一段，连接/权限错误在响应头发出前暴露；后续继续流式。
        first_chunk = next(generator)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=409, detail=f"连接 {filename_prefix} 目标失败：{exc}") from exc

    def stream():
        yield first_chunk
        try:
            yield from generator
        except Exception as exc:  # noqa: BLE001 - 已开始下载，只能以注释报错
            yield f"\n-- 导出中断：{exc}\n"

    return StreamingResponse(
        stream(),
        media_type="application/sql; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def get_available_targets(project_id: int, target_ids: list[int] | None = None) -> list[dict[str, Any]]:
    if target_ids:
        items = []
        for target_id in target_ids:
            detail = get_target_detail(project_id, int(target_id))
            if detail:
                items.append(detail)
        if is_native_target_project(project_id) and any(
                str(item.get("target_type") or "").strip().lower() != "platform" for item in items):
            raise HTTPException(409, "已启用 OntoPlato 原生实例，不能再选择直连数据库同步目标")
        return items

    targets = local_active_targets(project_id)
    if is_native_target_project(project_id):
        return [t for t in targets if str(t.get("target_type") or "").strip().lower() == "platform"]
    return [t for t in targets if t.get("target_type") != "platform"]


def is_data_release_target(target: dict[str, Any]) -> bool:
    target_type = str(target.get("target_type") or target.get("type") or "").strip().lower()
    target_key = str(target.get("target_key") or "").strip().lower()
    if target_type in {"smart_qa", "smartqa"} or target_key in {"wen-shu", "wenshu", "smart_qa", "smartqa"}:
        return False
    return True


def is_smartqa_target(target: dict[str, Any]) -> bool:
    target_type = str(target.get("target_type") or target.get("type") or "").strip().lower()
    target_key = str(target.get("target_key") or "").strip().lower()
    return target_type in {"smart_qa", "smartqa"} or target_key in {"wen-shu", "wenshu", "smart_qa", "smartqa", "primary_smart_qa"}


def get_project_m3_targets(project_id: int) -> list[dict[str, Any]]:
    ensure_project_default_m3_target(project_id)
    candidates: list[dict[str, Any]] = []
    with db_conn() as conn:
        rows = conn.execute(
            """
            select * from publish_targets
            where project_id=? and is_active=1 and lower(target_type) in ('m3', 'onn')
            order by is_primary desc, id asc
            """,
            (project_id,),
        ).fetchall()
    for row in rows:
        candidates.append(runtime_target_dict(row))
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for target in candidates:
        key = str(target.get("id") or target.get("target_key") or target.get("endpoint") or "")
        endpoint = str(target.get("endpoint") or "").strip()
        if not endpoint:
            continue
        dedupe_key = key or endpoint
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        unique.append(target)
    return unique


def create_remote_operation(
    *,
    project_id: int,
    operation_type: str,
    operation_name: str,
    status: str,
    namespace_id: int | None = None,
    namespace_name: str | None = None,
    target_id: int | None = None,
    target_kind: str | None = None,
    target_name: str | None = None,
    risk_level: str = "L1",
    preview: dict[str, Any] | None = None,
    summary: dict[str, Any] | None = None,
    result_payload: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    ts = now_iso()
    preview = preview or {}
    with db_conn() as conn:
        cursor = conn.execute(
            """
            insert into remote_operations
            (operation_code,project_id,namespace_id,namespace_name,target_id,operation_type,operation_name,
             target_kind,target_name,risk_level,status,preview_content_type,preview_filename,preview_text,
             preview_payload,summary,result_payload,error_message,created_at,started_at,completed_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                f"op_{uuid4().hex[:12]}",
                project_id,
                namespace_id,
                namespace_name,
                target_id,
                operation_type,
                operation_name,
                target_kind,
                target_name,
                risk_level,
                status,
                preview.get("content_type"),
                preview.get("filename"),
                preview.get("text_content"),
                json.dumps(preview.get("content") or {}, ensure_ascii=False),
                json.dumps(summary or {}, ensure_ascii=False),
                json.dumps(result_payload or {}, ensure_ascii=False),
                error_message,
                ts,
                ts,
                ts if status in {"completed", "failed", "blocked", "cancelled"} else None,
            ),
        )
        row = conn.execute("select * from remote_operations where id=?", (cursor.lastrowid,)).fetchone()
    return row_to_dict(row)


async def m3_get_json_resilient(
    target: dict[str, Any],
    path: str,
    params: dict[str, Any] | None = None,
    *,
    attempts: int = 3,
    retry_delay: float = 1.5,
) -> dict[str, Any]:
    """读取 M3 JSON；**只对传输层失败**做有限重试。

    2026-10-21 真机：M3 测试环境会偶发连接重置/读取超时，结构回读校验因此把整步判失败
    （run 197）。这类抖动重试即可；权限/命名空间不存在等业务错误立刻上抛，不拖成长等待。
    """

    last_error: BaseException | None = None
    for attempt in range(1, max(1, int(attempts)) + 1):
        try:
            return await m3_get_json(target, path, params)
        except Exception as exc:  # noqa: BLE001 - 由 is_m3_transport_error 精确分流
            last_error = exc
            if attempt >= attempts or not is_m3_transport_error(exc):
                raise
            await asyncio.sleep(max(0.0, float(retry_delay)) * attempt)
    raise last_error or RuntimeError("M3 读取失败")


async def fetch_remote_schema(
    project_id: int,
    namespace: str,
    *,
    target_id: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # Read the same physical namespace used by M3 schema/data statements.
    namespace = m3_identifier(namespace, fallback="default")
    target = (
        get_target_detail(project_id, target_id)
        if target_id
        else get_project_m3_target(project_id)
    )
    if not target:
        return [], []
    try:
        classes_payload = await m3_get_json_resilient(
            target,
            "/mxobject/schema/class/list",
            {"id": f"/{namespace}"},
        )
        remote_rows = extract_m3_rows(classes_payload)
    except Exception as exc:
        # A genuinely new namespace is valid. Confirm absence at the root;
        # failed reads of an existing namespace must not masquerade as empty.
        missing = re.search(
            rf"class\s+/{re.escape(namespace)}\s+not\s+exists\b",
            str(exc),
            re.IGNORECASE,
        )
        if missing:
            try:
                root = await m3_get_json_resilient(target, "/mxobject/schema/class/list", {"id": "/"})
                if not isinstance(root.get("message"), list):
                    raise ValueError("M3 根命名空间清单格式错误，无法确认命名空间不存在")
                namespaces = {
                    extract_m3_namespace_name(item).lower()
                    for item in extract_m3_rows(root)
                }
                if namespace not in namespaces:
                    return [], []
            except Exception as root_exc:
                exc = root_exc
        raise HTTPException(
            status_code=502,
            detail={
                "code": "m3_schema_read_failed",
                "namespace": namespace,
                "message": f"读取目标 M3 命名空间 {namespace} 的结构失败，无法确认同步变更：{_error_text(exc)[:500]}",
            },
        ) from exc
    classes = [normalize_m3_class_item(item) for item in remote_rows]
    relationships = [
        {"name": name}
        for name in sorted(extract_remote_m3_relation_names(remote_rows))
    ]
    return [item for item in classes if item.get("name")], relationships




async def validate_remote_relation_types_after_structure_sync(
    endpoint: str,
    auth_header: str,
    namespace: str,
    expected_relation_names: list[str],
    *,
    target: dict[str, Any] | None = None,
) -> dict[str, Any]:
    namespace = m3_identifier(namespace, fallback="default")
    expected: list[str] = []
    for raw_name in expected_relation_names:
        edge = m3_relation_class_name(raw_name)
        if edge and edge not in expected:
            expected.append(edge)
    samples = [
        {
            "relation": edge,
            "matched": not bool(target),
            "source": "publication_plan.edge_name",
        }
        for edge in expected
    ]
    remote_names: set[str] = set()
    query_error: str | None = None
    if target:
        try:
            remote_payload = await m3_get_json_resilient(
                target, "/mxobject/schema/class/list", {"id": f"/{namespace}"}
            )
            remote_rows = extract_m3_rows(remote_payload)
            remote_names = extract_remote_m3_relation_names(remote_rows)
            for sample in samples:
                sample["matched"] = sample["relation"] in remote_names
                sample["source"] = "schema/class/list.relation"
        except Exception as exc:
            query_error = str(exc)[:300]
            for sample in samples:
                sample["schema_query_error"] = query_error
    matched = len([sample for sample in samples if sample.get("matched")])
    missing = [sample["relation"] for sample in samples if not sample.get("matched")]
    unexpected = sorted(remote_names - set(expected)) if target else []
    return {
        "verified": query_error is None and matched == len(expected) and not unexpected,
        "mode": "m3_schema_relation_type",
        "checked": len(expected),
        "matched": matched,
        "missing": missing,
        "unexpected": unexpected,
        "samples": samples,
        **({"error": query_error} if query_error else {}),
    }


def known_remote_relation_preview_items(project_id: int, namespace: str, target_id: int) -> list[dict[str, Any]]:
    from app.targets.destination import physical_location, digest
    target = get_target_detail(project_id, target_id)
    if not target:
        return []
    fingerprint = digest(physical_location(target, namespace))
    relations: dict[str, dict[str, Any]] = {}
    with db_conn() as conn:
        rows = conn.execute(
            """
            select t.id as task_id, t.runtime_summary, b.namespace_id, b.namespace_name, b.scope_config, b.target_summary
            from release_tasks t
            join release_batches b on b.id=t.batch_id
            where b.project_id=? and t.target_id=? and b.status='completed' and t.status='completed'
              and (b.namespace_name=? or b.scope_config::jsonb ->> 'namespace'=?)
            order by coalesce(b.completed_at, b.updated_at, b.created_at) desc, t.id desc
            limit 20
            """,
            (project_id, target_id, namespace, namespace),
        ).fetchall()
        op_rows = conn.execute(
            """
            select preview_payload, summary
            from remote_operations
            where project_id=? and target_id=? and namespace_name=? and operation_type='m3_structure_publish' and status='completed'
            order by id desc
            limit 20
            """,
            (project_id, target_id, namespace),
        ).fetchall()
    for row in rows:
        if not _batch_matches_target(row_to_dict(row), target, None):
            continue
        try:
            summary = json.loads(row["runtime_summary"] or "{}")
        except Exception:
            continue
        records = summary.get("records") or summary
        verification_samples = {}
        relation_verification = records.get("relation_verification") if isinstance(records, dict) else None
        if isinstance(relation_verification, dict):
            for sample in relation_verification.get("samples") or []:
                if not isinstance(sample, dict):
                    continue
                relation = m3_relation_class_name(sample.get("relation") or sample.get("name"))
                if relation:
                    verification_samples.setdefault(relation, sample)
        task_relations: dict[str, dict[str, Any]] = {}
        for item in records.get("statements") or [] if isinstance(records, dict) else []:
            if not isinstance(item, dict) or item.get("kind") != "relation" or not item.get("name"):
                continue
            name = m3_relation_class_name(item.get("name"))
            if not name:
                continue
            sample = verification_samples.get(name) or {}
            relation = task_relations.setdefault(
                name,
                {
                    "name": name,
                    "display_name": item.get("label") or item.get("name") or name,
                    "source_type": item.get("source_type") or "",
                    "target_type": item.get("target_type") or "",
                    "row_count": 0,
                    "source": "release_history",
                },
            )
            relation["row_count"] = int(relation.get("row_count") or 0) + int(item.get("rows") or 0)
            if sample:
                relation["sample_source_id"] = sample.get("source") or relation.get("sample_source_id")
                relation["sample_target_id"] = sample.get("target") or relation.get("sample_target_id")
                relation["sample_matched"] = sample.get("matched")
            elif not relation.get("sample_source_id"):
                mql_sample = extract_relation_sample_from_mql(str(item.get("mql") or ""), name)
                if mql_sample:
                    relation["sample_source_id"] = mql_sample.get("source")
                    relation["sample_target_id"] = mql_sample.get("target")
                    relation["sample_matched"] = None
        for name, relation in task_relations.items():
            relations.setdefault(name, relation)
    for row in op_rows:
        try:
            if json.loads(row["summary"] or "{}").get("destination_fingerprint") != fingerprint:
                continue
            payload = json.loads(row["preview_payload"] or "{}")
        except Exception:
            continue
        for statement in payload.get("relationships") or []:
            match = re.search(r"create\s+edge\s+type\s+[\w-]+\.([\w-]+)", str(statement), flags=re.IGNORECASE)
            if not match:
                continue
            name = m3_relation_class_name(match.group(1))
            relations.setdefault(
                name,
                {
                    "name": name,
                    "display_name": name,
                    "source_type": "",
                    "target_type": "",
                    "row_count": 0,
                    "source": "operation_history",
                },
            )
    return sorted(relations.values(), key=lambda item: (str(item.get("name") or "")))


def compare_m3_class_fields(
    local_class: dict[str, Any],
    remote_class: dict[str, Any],
    reserved_field_names: set[str] | None = None,
) -> dict[str, list[dict[str, str]]]:
    if not remote_class.get("fields_available"):
        return {"added_fields": [], "type_mismatches": [], "removed_fields": []}
    remote_fields = {
        m3_field_name(item.get("name")): item
        for item in (remote_class.get("fields") or [])
        if isinstance(item, dict) and item.get("name")
    }
    added_fields: list[dict[str, str]] = []
    type_mismatches: list[dict[str, str]] = []
    local_field_names: set[str] = set()
    for name, field_type, comment in build_m3_class_fields(local_class, reserved_field_names):
        local_field_names.add(name)
        remote_field = remote_fields.get(name)
        if remote_field is None:
            added_fields.append({"name": name, "type": field_type, "comment": comment})
            continue
        remote_type = m3_type(
            remote_field.get("type")
            or remote_field.get("ftype")
            or remote_field.get("field_type")
            or remote_field.get("data_type")
        )
        # M3 schema 回读对 varchar/text 统一返回 string，m3_type 归一为 varchar，
        # 无法与本地 text 区分；两者同为字符串类型，按兼容处理，避免长文本属性误报阻断。
        # 非字符串类型差异（如 int vs varchar）仍会进入 type_mismatches 正常阻断。
        if remote_type != field_type and {remote_type, field_type} != {"varchar", "text"}:
            type_mismatches.append({"name": name, "local_type": field_type, "remote_type": remote_type})
    # 目标端有、当前本体没有的字段 = 需删除字段（排除 M3 系统列与稳定 ID）。
    # name 是 M3 内置字段（值等于对象 RID），必须排除，否则被误判为需删除字段。
    _m3_system_columns = {"_group", "_owner", "_tokens", "class", "day", "name", "tags", "vtime", "id"}
    removed_fields = [
        {
            "name": name,
            "type": m3_type(
                remote_field.get("type")
                or remote_field.get("ftype")
                or remote_field.get("field_type")
                or remote_field.get("data_type")
            ),
        }
        for name, remote_field in sorted(remote_fields.items())
        if name not in local_field_names and name not in _m3_system_columns
    ]
    return {
        "added_fields": added_fields,
        "type_mismatches": type_mismatches,
        "removed_fields": removed_fields,
    }


def flatten_m3_schema_type_mismatches(
    diff: dict[str, Any],
) -> list[dict[str, str]]:
    mismatches: list[dict[str, str]] = []
    classes = diff.get("classes") if isinstance(diff.get("classes"), dict) else {}
    for item in classes.get("type_mismatches") or []:
        if not isinstance(item, dict):
            continue
        local = item.get("local") if isinstance(item.get("local"), dict) else {}
        class_name = str(
            local.get("class_name")
            or local.get("name")
            or m3_class_name(local.get("class_name") or local.get("name"))
        ).strip()
        class_alias = str(
            local.get("alias")
            or local.get("name_zh")
            or local.get("display_name")
            or local.get("name")
            or class_name
        ).strip()
        for field in item.get("fields") or []:
            if not isinstance(field, dict):
                continue
            mismatches.append({
                "class_name": class_name,
                "class_alias": class_alias,
                "field_name": str(field.get("name") or "").strip(),
                "local_type": str(field.get("local_type") or "").strip(),
                "remote_type": str(field.get("remote_type") or "").strip(),
            })
    return mismatches


def raise_m3_schema_type_mismatches(
    *,
    namespace: str,
    mismatches: list[dict[str, str]],
    stage: str,
) -> None:
    """M3 硬边界：目标命名空间已有同名字段、类型与当前本体不一致 ⇒ 预检阻断。

    **这是目标侧问题，不是本体/映射的内容缺陷**（用户 2026-10-10 口径）：修复动作是
    「为当前模型新建命名空间（蓝绿保留回滚）→ 全量同步 → 切换默认命名空间」，
    而不是回本体里把属性类型改成目标已有的那种（那只是抹平差异、丢掉原本要的语义）。
    所以响应里显式标 `target_side=True` / `responsibility="target"`，让主服务把它路由到
    数据同步面（一键同步弹框讲清原因 + 命名空间管理里新建），而不是写成本体治理待办的阻断项。
    """

    if not mismatches:
        return
    raise HTTPException(
        status_code=409,
        detail={
            "code": "m3_schema_type_mismatch",
            "stage": stage,
            # 目标侧标记：主服务的质量治理链按它把这条从"本体/映射问题"里排除。
            "target_side": True,
            "responsibility": "target",
            "message": (
                f"目标命名空间 {namespace} 已有 {len(mismatches)} 个字段类型与当前本体不一致，"
                "M3 不支持原地修改字段类型，继续写入会在数据阶段失败。"
            ),
            "namespace": namespace,
            "mismatches": mismatches,
            # 逐字段阻断项：预检面板按同一卡片样式展示原因与建议处理。
            "blockers": [
                {
                    "code": "m3_schema_type_mismatch",
                    "severity": "error",
                    "target_side": True,
                    "responsibility": "target",
                    "sync_handling": "target_capability",
                    "target_type": "attribute",
                    "target_object": str(item.get("class_name") or "").strip(),
                    "target_field": str(item.get("field_name") or "").strip(),
                    "reason": (
                        f"目标命名空间中对象「{item.get('class_alias') or item.get('class_name')}」"
                        f"的属性 {item.get('field_name')} 类型为 {item.get('remote_type')}，"
                        f"与当前本体的 {item.get('local_type')} 不一致。"
                        "M3 不支持原地修改字段类型（只能删列重建，会丢该列数据），"
                        "因此不能靠再同步一次覆盖。"
                    ),
                    "recommendation": (
                        "为当前模型新建命名空间（蓝绿：旧命名空间保留用于回滚），"
                        "在新命名空间里全量同步一次，再把它设为默认命名空间。"
                        "不要为了绕开它把本体属性类型改成目标已有的类型——那会丢掉原本需要的语义。"
                    ),
                    "resolution_options": [
                        {
                            "action": "create_blue_green_namespace",
                            "label": "新建命名空间（蓝绿）后全量同步",
                            "namespace": namespace,
                        }
                    ],
                }
                for item in mismatches
                if isinstance(item, dict)
            ],
            "next_required_actions": [
                f"在「命名空间管理」里为当前模型新建命名空间（蓝绿，旧命名空间 {namespace} 保留回滚）；"
                "在新命名空间完成一次全量同步后，把它设为默认命名空间。",
                "（不建议）把本体属性类型改成目标端已有的类型再同步——那只是抹平差异，会丢掉原本要的类型语义。",
            ],
            "retryable": True,
        },
    )


async def build_ontology_diff(
    project_id: int,
    namespace_id: int | None = None,
    publication_plan: dict[str, Any] | None = None,
    *,
    target_id: int | None = None,
    include_remote_counts: bool = False,
) -> dict[str, Any]:
    del namespace_id
    plan = validate_publication_plan(publication_plan or {})
    require_publication_ontology(plan)
    classes = publication_classes(plan)
    relationships = publication_relationships(plan)
    namespace = m3_identifier(publication_namespace(plan), fallback="default")
    source_rows = sum(
        int(item.get("row_count") or 0)
        for item in plan.get("sources") or []
        if isinstance(item, dict)
    )
    data_summary = {
        "object_row_count": source_rows,
        "relation_row_count": 0,
        "object_row_counts": {},
        "relation_row_counts": {},
    }
    object_row_counts = data_summary["object_row_counts"]
    relation_row_counts = data_summary["relation_row_counts"]
    remote_classes, remote_relations = await fetch_remote_schema(
        project_id,
        namespace,
        target_id=target_id,
    )
    remote_counts = {}
    target = (get_target_detail(project_id, target_id) if target_id else get_project_m3_target(project_id)) if include_remote_counts else None
    if target and remote_classes:
        try:
            ok, _message, auth_header, endpoint = await resolve_m3_target(
                target.get("endpoint") or "", target.get("auth_config") or {}, target.get("config") or {},
            )
            if ok and auth_header and endpoint:
                async with httpx.AsyncClient(timeout=15.0, verify=False) as client:
                    remote_counts = await count_m3_class_rows_batch(
                        endpoint, auth_header, namespace,
                        [m3_class_name(item.get("name")) for item in remote_classes], client,
                    )
        except Exception:
            pass  # 结构差异仍可读，未获取的数量单独以 null 返回。
    for item in remote_classes:
        item["rows"] = remote_counts.get(m3_class_name(item.get("name")))
    local_class_map = {}
    for item in classes:
        if not isinstance(item, dict):
            continue
        class_name = m3_class_name(item)
        enriched = dict(item)
        row_count = remote_counts.get(class_name)
        enriched["rows"] = row_count
        enriched["rowCount"] = row_count
        enriched["record_count"] = row_count
        enriched["data_row_count"] = row_count
        local_class_map[class_name] = enriched
    remote_class_map = {m3_class_name(item.get("name") or item.get("class_name")): item for item in remote_classes}
    relationship_items = [item for item in relationships if isinstance(item, dict)]
    resolved_relation_names = resolve_relation_edge_names(relationship_items)
    reserved_field_names = set(resolved_relation_names)
    local_relation_map = {}
    for item, edge_name in zip(relationship_items, resolved_relation_names):
        row_count = relation_row_counts.get(edge_name, 0)
        enriched = {
            **item,
            "name": edge_name,
            "m3_edge_name": edge_name,
            "base_edge_name": relation_definition_base_edge_name(item),
            "rows": row_count,
            "rowCount": row_count,
            "record_count": row_count,
            "data_row_count": row_count,
        }
        local_relation_map[edge_name] = enriched
    remote_relation_map = {
        m3_relation_class_name(item.get("name") or item.get("edge_name") or item.get("relation_name") or item.get("relationship_name")): item
        for item in remote_relations
        if isinstance(item, dict)
    }
    added_classes = [local_class_map[key] for key in sorted(set(local_class_map) - set(remote_class_map))]
    removed_classes = [remote_class_map[key] for key in sorted(set(remote_class_map) - set(local_class_map))]
    modified_classes: list[dict[str, Any]] = []
    type_mismatch_classes: list[dict[str, Any]] = []
    unchanged_classes: list[dict[str, Any]] = []
    for key in sorted(set(local_class_map) & set(remote_class_map)):
        local_class = local_class_map[key]
        remote_class = remote_class_map[key]
        field_diff = compare_m3_class_fields(local_class, remote_class, reserved_field_names)
        if field_diff["type_mismatches"]:
            type_mismatch_classes.append(
                {"local": local_class, "remote": remote_class, "fields": field_diff["type_mismatches"]}
            )
        if field_diff["added_fields"] or field_diff.get("removed_fields"):
            modified_classes.append({"local": local_class, "remote": remote_class, **field_diff})
        else:
            unchanged_classes.append(local_class)
    added_relations = [local_relation_map[key] for key in sorted(set(local_relation_map) - set(remote_relation_map))]
    removed_relations = [remote_relation_map[key] for key in sorted(set(remote_relation_map) - set(local_relation_map))]
    unchanged_relations = [local_relation_map[key] for key in sorted(set(local_relation_map) & set(remote_relation_map))]
    return {
        "project_id": project_id,
        "ontology_id": plan.get("ontology_id"),
        "semantic_revision_id": plan.get("semantic_revision_id"),
        "mapping_bundle_id": plan.get("mapping_bundle_id"),
        "publication_plan_id": plan.get("plan_id"),
        "publication_plan_checksum": plan.get("plan_checksum"),
        "namespace": namespace,
        "classes": {
            "added": added_classes,
            "removed": removed_classes,
            "modified": modified_classes,
            "unchanged": unchanged_classes,
            "type_mismatches": type_mismatch_classes,
        },
        "relations": {"added": added_relations, "removed": removed_relations, "modified": [], "unchanged": unchanged_relations},
        "local_summary": {
            "class_count": len(local_class_map),
            "relationship_count": len(relationships),
            "relationship_type_count": len(local_relation_map),
            "business_relationship_count": len(relationships),
            "object_row_count": data_summary["object_row_count"],
            "relation_row_count": data_summary["relation_row_count"],
            "data_row_count": data_summary["object_row_count"] + data_summary["relation_row_count"],
            "object_row_counts": object_row_counts,
            "relation_row_counts": relation_row_counts,
        },
        "remote_summary": {
            "namespace": namespace,
            "class_count": len(remote_class_map),
            "relation_type_count": len(remote_relation_map),
            "namespace_empty": not remote_class_map and not remote_relation_map,
        },
        "data_summary": data_summary,
        "attribute_renames": (
            plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
        ).get("attribute_renames", {}),
    }


async def build_ontology_preview(
    project_id: int,
    namespace_id: int | None = None,
    publication_plan: dict[str, Any] | None = None,
    *,
    target_id: int | None = None,
) -> dict[str, Any]:
    diff = await build_ontology_diff(
        project_id,
        namespace_id,
        publication_plan,
        target_id=target_id,
    )
    namespace = diff["namespace"]
    classes = list(diff["classes"]["added"])
    relationships = list(diff["relations"]["added"]) + [item["local"] for item in diff["relations"]["modified"] if item.get("local")]
    removed_relationships = list(diff["relations"]["removed"])
    ddl_payload = build_schema_ddl(
        namespace,
        classes,
        relationships,
        diff["classes"]["modified"],
        removed_relationships,
        diff["classes"]["removed"],
        attribute_renames=(
            diff.get("attribute_renames") if isinstance(diff.get("attribute_renames"), dict) else {}
        ),
        new_class_names={
            m3_class_name(item)
            for item in diff["classes"]["added"]
            if isinstance(item, dict)
        },
    )
    class_statements = [*(ddl_payload["class_ddls"] or []), *(ddl_payload["class_alter_ddls"] or [])]
    added_field_count = sum(len(item.get("added_fields") or []) for item in diff["classes"]["modified"])
    removed_field_count = sum(len(item.get("removed_fields") or []) for item in diff["classes"]["modified"])
    type_mismatch_count = sum(len(item.get("fields") or []) for item in diff["classes"]["type_mismatches"])
    return {
        "release_type": "structure",
        "title": "本体结构发布预览",
        "namespace": namespace,
        "filename": f"m3-structure-{namespace}.mql",
        "content_type": "text/plain; charset=utf-8",
        "summary": {
            "class_count": len(diff["classes"]["added"]) + len(diff["classes"]["modified"]),
            "relationship_count": len(relationships),
            "added_class_count": len(diff["classes"]["added"]),
            "removed_class_count": len(diff["classes"]["removed"]),
            "modified_class_count": len(diff["classes"]["modified"]),
            "added_field_count": added_field_count,
            "removed_field_count": removed_field_count,
            "type_mismatch_count": type_mismatch_count,
            "added_relationship_count": len(diff["relations"]["added"]),
            "modified_relationship_count": len(diff["relations"]["modified"]),
            "removed_relationship_count": len(removed_relationships),
            "business_relationship_count": diff["local_summary"]["business_relationship_count"],
            "local_relationship_type_count": diff["local_summary"]["relationship_type_count"],
            "unchanged_relationship_type_count": len(diff["relations"]["unchanged"]),
            "remote_relationship_type_count": diff["remote_summary"]["relation_type_count"],
            "object_row_count": diff["local_summary"].get("object_row_count", 0),
            "relation_row_count": diff["local_summary"].get("relation_row_count", 0),
            "data_row_count": diff["local_summary"].get("data_row_count", 0),
        },
        "type_mismatches": flatten_m3_schema_type_mismatches(diff),
        "content": {
            "namespace": ddl_payload["namespace_ddl"],
            "removed_relationships": ddl_payload["edge_drop_ddls"],
            "removed_classes": ddl_payload["class_drop_ddls"],
            "renamed_fields": ddl_payload.get("class_rename_field_ddls", []),
            "removed_fields": ddl_payload["class_drop_field_ddls"],
            "added_fields": ddl_payload["class_alter_ddls"],
            "class_creates": ddl_payload["class_ddls"],
            "classes": class_statements,
            "relationships": ddl_payload["edge_ddls"],
            "relationship_types": [
                item["name"]
                for item in [
                    *diff["relations"]["added"],
                    *diff["relations"]["unchanged"],
                ]
                if item.get("name")
            ],
        },
        "text_content": render_schema_mql(ddl_payload),
    }


def split_structure_statement_plan(
    content: Mapping[str, Any],
    namespace_statement: str,
) -> dict[str, list[tuple[str, str]]]:
    """把结构发布预览的 content 拆成**可分批执行**的阶段。

    顺序与预览 MQL 完全一致：命名空间 → 删关系 → 删类 →（并发）建类 → 字段变更 → 建关系类型；
    字段变更/关系类型必须晚于建类，所以只把「建类」单独成批做有界并发。
    抽成纯函数是为了让分批/进度上报/重试逻辑可单测。
    """

    class_creates = content.get("class_creates")
    if class_creates is None:
        # Keep compatibility with previews persisted before the explicit
        # class_creates/added_fields split was introduced.
        class_creates = content.get("classes", [])
    return {
        "pre": [
            ("命名空间", namespace_statement),
            *[("删除关系类型", str(item)) for item in content.get("removed_relationships") or []],
            *[("删除类", str(item)) for item in content.get("removed_classes") or []],
        ],
        "classes": [("创建类", str(item)) for item in class_creates or []],
        "fields": [
            *[("字段改名", str(item)) for item in content.get("renamed_fields") or []],
            *[("删除字段", str(item)) for item in content.get("removed_fields") or []],
            *[("新增字段", str(item)) for item in content.get("added_fields") or []],
        ],
        "relationships": [
            ("创建关系类型", str(item)) for item in content.get("relationships") or []
        ],
    }


def build_structure_statement_plan(
    content: Mapping[str, Any],
    namespace_statement: str,
) -> list[tuple[str, str]]:
    """按预览顺序展开成一维 ``(分类标签, MQL 语句)`` 列表（单测/审计用）。"""

    phases = split_structure_statement_plan(content, namespace_statement)
    return [
        *phases["pre"],
        *phases["classes"],
        *phases["fields"],
        *phases["relationships"],
    ]


async def execute_ontology_structure_sync(
    project_id: int,
    namespace_id: int | None = None,
    target_id: int | None = None,
    publication_plan: dict[str, Any] | None = None,
    *,
    step_id: int | None = None,
    run_id: int | None = None,
) -> dict[str, Any]:
    target = None
    if target_id:
        target = get_target_detail(project_id, target_id)
        if target and not target.get("is_active", True):
            target = None
    else:
        target = get_project_m3_target(project_id)
    if not target:
        raise HTTPException(status_code=400, detail="当前项目没有可用的 ONN/M3 目标")
    # 结构发布会对「目标命名空间里不属于本平台的类」做「先清空数据、再 drop class」，
    # 一旦目标是 M3 自带的系统命名空间（matrix / memory / my_namespace_sys(_log) 等），
    # 就会把 M3 自身的元数据/权限/日志类删掉且不可恢复——必须在动手前直接拒绝。
    resolved_namespace_name = ""
    namespace_row = get_namespace_row(project_id, namespace_id) if namespace_id else None
    if namespace_row and namespace_row.get("target_id") not in (None, target.get("id")):
        raise HTTPException(409, "命名空间与所选 M3 目标不一致，请重新选择")
    if namespace_row:
        resolved_namespace_name = str(namespace_row.get("name") or "")
    elif isinstance(publication_plan, dict):
        resolved_namespace_name = str(publication_namespace(publication_plan) or "")
    from app.targets.destination import digest, physical_location
    from app.reference_rechecks import wait_for_target
    from app.onn_jobs import assert_lease
    async with wait_for_target(db_conn, project_id, target["id"],
            physical_key=digest(physical_location(target, resolved_namespace_name)),
            check_active=lambda: assert_lease(db_conn)):
        if publication_plan:
            from app.identity_rebuild import assess_destination
            await assess_destination(db_conn, project_id, publication_plan, target, {"write_data": False},
                                     namespace=resolved_namespace_name, reserve_batch=run_id or 0)
        return await _execute_locked_ontology_structure(project_id, namespace_id, target, publication_plan,
            step_id=step_id, run_id=run_id, resolved_namespace_name=resolved_namespace_name)


async def _execute_locked_ontology_structure(project_id, namespace_id, target, publication_plan, *,
        step_id, run_id, resolved_namespace_name):
    target_id = target["id"]
    if is_m3_builtin_namespace(resolved_namespace_name):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "m3_builtin_namespace_structure_sync_forbidden",
                "message": (
                    f"「{resolved_namespace_name}」是 M3 自带的系统命名空间，平台不允许对它做结构发布"
                    "（会清空并删除 M3 自身的类）。请改选/新建业务命名空间后再同步。"
                ),
                "namespace": resolved_namespace_name,
            },
        )
    preview = await build_ontology_preview(
        project_id,
        namespace_id,
        publication_plan,
        target_id=int(target.get("id") or target_id or 0) or None,
    )
    if is_m3_builtin_namespace(preview.get("namespace")):
        # 兜底：计划里的发布命名空间与 namespace_id 不一致时，以真正要写的目标为准再拦一次。
        raise HTTPException(
            status_code=400,
            detail={
                "code": "m3_builtin_namespace_structure_sync_forbidden",
                "message": (
                    f"「{preview.get('namespace')}」是 M3 自带的系统命名空间，平台不允许对它做结构发布"
                    "（会清空并删除 M3 自身的类）。请改选/新建业务命名空间后再同步。"
                ),
                "namespace": str(preview.get("namespace") or ""),
            },
        )
    raise_m3_schema_type_mismatches(
        namespace=str(preview["namespace"]),
        mismatches=list(preview.get("type_mismatches") or []),
        stage="m3_structure_publish",
    )
    ok, message, auth_header, endpoint = await resolve_m3_target(target.get("endpoint") or "", target.get("auth_config") or {}, target.get("config") or {})
    if not ok or not auth_header or not endpoint:
        raise HTTPException(status_code=400, detail=message)
    summary = dict(preview.get("summary") or {})
    errors: list[str] = []
    # 目标侧拒绝删除（类有数据、类仍被目标侧引用登记指向）属于目标既有状态，
    # 不是平台错误：记为结构跳过并继续收敛其余结构，避免一个类删不掉让整跑失败。
    structure_skips: list[dict[str, Any]] = []
    content = preview["content"]
    phases = split_structure_statement_plan(content, content["namespace"])
    total_statements = sum(len(items) for items in phases.values())
    # 用户 2026-10-21 拍板：建类不能全部一起（远端 M3 压力/连接数），按批并发——
    # 一次 5 个，可用环境变量 M3_STRUCTURE_CLASS_CONCURRENCY 调整（1~20）。
    class_concurrency = max(
        1,
        min(int(getattr(settings, "M3_STRUCTURE_CLASS_CONCURRENCY", 5) or 5), 20),
    )
    retry_stats: dict[str, int] = {"retries": 0}
    last_reported_percent = -1
    completed_statements = 0

    def report_structure_progress(label: str) -> None:
        """把逐条语句的进度回写到 ONN 步骤（10%→95%），避免界面长时间停在 2%。"""

        nonlocal last_reported_percent
        if not step_id:
            return
        percent = (
            10 + int(85 * completed_statements / total_statements)
            if total_statements
            else 95
        )
        percent = max(10, min(percent, 95))
        if percent == last_reported_percent:
            return
        last_reported_percent = percent
        update_onn_sync_step(
            step_id,
            status="running",
            progress_percent=percent,
            summary={
                "message": (
                    f"正在发布本体结构（{completed_statements}/{total_statements}）：{label}"
                )
            },
        )
        if run_id:
            refresh_onn_sync_run_status(run_id)

    async def run_structure_statement(label: str, statement: str) -> None:
        nonlocal completed_statements
        try:
            await m3_request(
                endpoint,
                auth_header,
                statement,
                client=m3_client,
                attempts=3,
                retry_stats=retry_stats,
            )
        except Exception as exc:
            if is_m3_already_exists_error(exc):
                pass
            elif statement.lstrip().lower().startswith("drop ") and is_m3_drop_refused_error(exc):
                normalized = statement.strip().rstrip(";")
                parts = normalized.split()
                structure_skips.append({
                    "statement": normalized,
                    "target": parts[-1] if parts else "",
                    "reason": _error_text(exc)[:400],
                    "stage": label,
                })
            else:
                errors.append(f"{label}: {_error_text(exc)}")
        finally:
            completed_statements += 1
            report_structure_progress(label)

    # 复用同一个 HTTP 客户端（keep-alive）：结构发布动辄上百条语句，每条都新建 TLS
    # 连接既慢（真机实测约 1 秒/条）又容易被远端重置；连接/超时类错误做有限重试。
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10.0, read=60.0, write=60.0, pool=10.0),
        verify=False,
    ) as m3_client:
        for label, statement in phases["pre"]:
            await run_structure_statement(label, statement)
        # 建类是最耗时的一段（真机 ~5 秒/类）：按批并发，批内共享同一个 keep-alive 连接池。
        class_items = phases["classes"]
        for start in range(0, len(class_items), class_concurrency):
            chunk = class_items[start:start + class_concurrency]
            await asyncio.gather(
                *(run_structure_statement(label, statement) for label, statement in chunk)
            )
        for label, statement in [*phases["fields"], *phases["relationships"]]:
            await run_structure_statement(label, statement)
    summary["m3_structure_class_concurrency"] = class_concurrency
    if retry_stats.get("retries"):
        summary["m3_retry_count"] = int(retry_stats["retries"])
    if structure_skips:
        summary["structure_skips"] = structure_skips
        summary["structure_skip_count"] = len(structure_skips)
    status = "completed" if not errors else "failed"
    if status == "completed":
        summary["remote_relation_validation"] = await validate_remote_relation_types_after_structure_sync(
            endpoint,
            auth_header,
            preview["namespace"],
            preview["content"]["relationship_types"],
            target=target,
        )
        verification = summary["remote_relation_validation"]
        if not verification.get("verified"):
            details = []
            if verification.get("missing"):
                details.append("缺少关系类型 " + "、".join(verification["missing"]))
            if verification.get("unexpected"):
                details.append("残留关系类型 " + "、".join(verification["unexpected"]))
            if verification.get("error"):
                details.append(verification["error"])
            errors.append("M3 结构回读校验失败：" + ("；".join(details) or "未通过目标结构验证"))
            status = "failed"
    else:
        summary["remote_relation_validation"] = {
            "verified": False,
            "mode": "m3_schema_relation_type",
            "checked": len(preview["content"]["relationship_types"]),
            "matched": 0,
            "missing": [],
            "error": "; ".join(errors)[:500],
        }
    from app.targets.destination import physical_location, digest
    summary["destination_fingerprint"] = digest(physical_location(target, preview["namespace"]))
    op = create_remote_operation(
        project_id=project_id,
        namespace_name=preview["namespace"],
        target_id=target.get("id"),
        operation_type="m3_structure_publish",
        operation_name="发布 M3 结构",
        target_kind="namespace",
        target_name=preview["namespace"],
        status=status,
        preview=preview,
        summary=summary,
        result_payload={
            "errors": errors,
            "structure_skips": structure_skips,
            "statement_count": total_statements,
            "m3_retry_count": int(retry_stats.get("retries") or 0),
        },
        error_message="; ".join(errors)[:1000] if errors else None,
    )
    return {
        "operation_id": op["id"],
        "operation_code": op["operation_code"],
        "operation_type": op["operation_type"],
        "status": status,
        "namespace": preview["namespace"],
        "summary": summary,
        "error_message": op.get("error_message"),
    }


def get_namespace_row(
    project_id: int,
    namespace_id: int | None = None,
    namespace_name: str | None = None,
    target_id: int | None = None,
) -> dict[str, Any] | None:
    with db_conn() as conn:
        if namespace_id:
            row = conn.execute(
                "select * from namespaces where project_id=? and id=? and is_active=1",
                (project_id, namespace_id),
            ).fetchone()
        elif namespace_name:
            query = "select * from namespaces where project_id=? and name=? and is_active=1"
            args = [project_id, m3_identifier(namespace_name, fallback="default")]
            if target_id:
                query += " and target_id=?"
                args.append(target_id)
            rows = conn.execute(query + " order by id limit 2", tuple(args)).fetchall()
            if len(rows) > 1:
                raise HTTPException(409, detail={"code": "namespace_target_ambiguous",
                    "message": "多个目标存在同名空间，请选择目标系统及命名空间。"})
            row = rows[0] if rows else None
        else:
            row = conn.execute(
                "select * from namespaces where project_id=? and is_active=1 order by is_default desc, id asc limit 1",
                (project_id,),
            ).fetchone()
    return row_to_dict(row) if row else None


def resolve_preview_namespace(
    project_id: int,
    *,
    namespace_id: int | None = None,
    namespace_name: str | None = None,
    target: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    namespace = get_namespace_row(project_id, namespace_id, namespace_name=namespace_name, target_id=(target or {}).get("id"))
    if namespace:
        return namespace
    fallback_name = str(namespace_name or "").strip()
    if not fallback_name and isinstance(target, dict):
        config = target.get("config") if isinstance(target.get("config"), dict) else {}
        fallback_name = str(config.get("namespace") or "").strip()
    if fallback_name:
        safe_name = sanitize_identifier(fallback_name, fallback="default")
        return {
            "id": namespace_id,
            "project_id": project_id,
            "name": safe_name,
            "display_name": fallback_name,
            "target_id": target.get("id") if isinstance(target, dict) else None,
            "is_virtual": True,
        }
    return None


def get_project_namespace_names(project_id: int) -> set[str]:
    with db_conn() as conn:
        rows = conn.execute(
            "select name from namespaces where project_id=? and is_active=1",
            (project_id,),
        ).fetchall()
    return {str(row["name"]) for row in rows if row["name"]}


def get_project_smartqa_target(project_id: int, target_id: int | None = None) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    with db_conn() as conn:
        rows = conn.execute(
            """
            select * from publish_targets
            where project_id=? and is_active=1
              and (lower(target_type) in ('smart_qa', 'smartqa') or lower(target_key) in ('wen-shu', 'wenshu', 'smart_qa', 'smartqa', 'primary_smart_qa'))
            order by is_primary desc, id asc
            """,
            (project_id,),
        ).fetchall()
    for row in rows:
        candidates.append(runtime_target_dict(row))

    seen: set[str] = set()
    for target in candidates:
        if target_id and int(target.get("id") or 0) != int(target_id):
            continue
        endpoint = str(target.get("endpoint") or "").strip()
        if not endpoint:
            continue
        dedupe_key = str(target.get("id") or target.get("target_key") or endpoint)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        return target

    if target_id:
        raise HTTPException(status_code=400, detail="ontomap 只能发布到问数系统目标")
    else:
        if target_id:
            raise HTTPException(status_code=400, detail="ontomap 只能发布到问数系统目标")
        raise HTTPException(status_code=400, detail="当前项目没有可用的问数系统发布目标")


def explicit_smartqa_target_domain_id(target: dict[str, Any]) -> str:
    """目标（项目 × 目标）里**显式选定**的业务域 ID。

    一个用户在不同项目/不同目标上可能用不同的问数域，所以「这次同步落到哪个域」的权威
    来源是**目标自己**（`config.domain_id` / `auth_config.domain_id`）；用户级注册表
    （主服务 `external_smartqa_domains`）只回答「该用户在某套问数系统上登记过哪些域」。
    """

    for container in ("config", "auth_config"):
        value = target.get(container)
        if isinstance(value, dict) and value.get("domain_id") not in (None, ""):
            return str(value.get("domain_id")).strip()
    return ""


def smartqa_target_has_own_credentials(target: dict[str, Any]) -> bool:
    auth = target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}
    return bool(
        str(auth.get("tk") or auth.get("token") or auth.get("cookie_tk") or "").strip()
        or (
            str(auth.get("username") or auth.get("user") or "").strip()
            and str(auth.get("password") or auth.get("pwd") or "").strip()
        )
    )


async def resolve_smartqa_target_for_sync(
    project_id: int,
    target_id: int | None = None,
    *,
    auth_header: str | None = None,
    runtime_context_url: str | None = None,
) -> dict[str, Any]:
    """Overlay the user-scoped SmartQA domain identity for a sync run.

    The project target remains the source of the endpoint and fallback
    credentials. When the host has an enabled auto-domain configuration, the
    host resolves a domain administrator for the initiating project user and
    the plugin uses that identity only for this execution. User-owned target
    records are never rewritten.

    例外（2026-10-16）：目标**显式选定了业务域且自带凭据**时不动它——项目/目标级选择
    优先级最高（同一用户的不同项目可以用不同的域），默认目标系统的域管理员身份只用于
    「平台自动补齐/自动建域」的那类目标。
    """

    target = get_project_smartqa_target(project_id, target_id)
    if explicit_smartqa_target_domain_id(target) and smartqa_target_has_own_credentials(target):
        return target
    base_url = infer_main_backend_api_base(runtime_context_url)
    token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    authorization = str(auth_header or "").strip()
    if not base_url or not token or not authorization:
        return target

    try:
        async with httpx.AsyncClient(timeout=60.0, verify=False, follow_redirects=False) as client:
            response = await client.post(
                f"{base_url.rstrip('/')}/integrations/smartqa/sync-context",
                params={
                    "project_id": int(project_id),
                    # 域绑定按「本地用户 × 每套问数系统」存：把本次同步的目标地址带过去，
                    # 主服务才会解析出**这套系统上**的域管理员身份与域 ID。
                    "endpoint": str(target.get("endpoint") or "").strip(),
                },
                headers={
                    "Authorization": authorization,
                    "X-Data-Sync-Token": token,
                },
            )
        try:
            body = response.json()
        except Exception as exc:  # pragma: no cover - upstream protocol failure
            raise ValueError(f"主服务返回非 JSON SmartQA 同步上下文: HTTP {response.status_code}") from exc
        if response.status_code >= 400 or body.get("success") is False:
            raise ValueError(str(body.get("message") or body.get("detail") or body))
        context = body.get("data") if isinstance(body, dict) else None
        if not isinstance(context, dict):
            raise ValueError("主服务未返回 SmartQA 同步上下文")
    except Exception as exc:
        raise ValueError(f"无法解析 SmartQA 域同步身份：{exc}") from exc

    if str(context.get("mode") or "").strip().lower() != "domain_admin":
        return target

    username = str(context.get("username") or "").strip()
    password = str(context.get("password") or "")
    domain_id = str(context.get("domain_id") or "").strip()
    endpoint = str(context.get("endpoint") or target.get("endpoint") or "").strip()
    if not username or not password or not domain_id or not endpoint:
        raise ValueError("主服务返回的 SmartQA 域管理员上下文不完整")

    resolved = dict(target)
    resolved["endpoint"] = endpoint
    resolved["auth_config"] = {
        **(target.get("auth_config") if isinstance(target.get("auth_config"), dict) else {}),
        "username": username,
        "user": username,
        "password": password,
        "domain_id": domain_id,
    }
    resolved["config"] = {
        **(target.get("config") if isinstance(target.get("config"), dict) else {}),
        "domain_id": domain_id,
        "domain_name": str(context.get("domain_name") or "").strip(),
        "business_access_mode": str(context.get("business_access_mode") or "auto"),
        "business_proxy_base": str(context.get("business_proxy_base") or "").strip(),
        "resolved_business_access_mode": str(
            context.get("resolved_business_access_mode")
            or (target.get("config") or {}).get("resolved_business_access_mode")
            or ""
        ).strip(),
    }
    return resolved


# SmartQA semantic protocol lives in the plugin; the host supplies target lookup.
configure_smartqa_semantic_target_loader(get_project_smartqa_target)


def resolve_jsonrule_namespace(project_id: int, namespace_id: int | None, ontology_snapshot: dict[str, Any]) -> str:
    namespace_row = get_namespace_row(project_id, namespace_id) if namespace_id is not None else None
    namespace = (
        (namespace_row or {}).get("name")
        or ontology_snapshot.get("publish_namespace")
        or ontology_snapshot.get("namespace")
        or ontology_snapshot.get("namespace_name")
        or ontology_snapshot.get("dataset_namespace")
    )
    if not namespace and namespace_id is not None:
        namespace = (get_namespace_row(project_id) or {}).get("name")
    if not namespace:
        namespace = "default"
    return str(namespace or "default").strip() or "default"


def validate_jsonrule_structure_plan(value: dict[str, Any], project_id: int) -> dict[str, Any]:
    """校验冻结计划身份与项目边界，不运行数据发布/映射/关系物化门禁。"""
    if not isinstance(value, dict):
        raise ValueError("发布计划必须是对象")
    from app.publication.contracts import CONTRACT, _canonical_bytes, _publication_plan_identity

    if value.get("contract") != CONTRACT:
        raise ValueError(f"不支持的发布计划合同：{value.get('contract') or '<empty>'}")
    if int(value.get("project_id") or 0) != int(project_id):
        raise ValueError("发布计划 project_id 与请求项目不一致")
    if not isinstance(value.get("ontology"), dict):
        raise ValueError("发布计划 ontology 必须是对象")
    checksum = hashlib.sha256(_canonical_bytes(_publication_plan_identity(value))).hexdigest()
    if value.get("plan_checksum") != checksum or value.get("plan_id") != f"dsp-{checksum[:32]}":
        raise ValueError("发布计划 checksum 或 plan_id 不匹配")
    return value


def build_smartqa_jsonrule_preview(
    project_id: int,
    namespace_id: int | None = None,
    target_id: int | None = None,
    require_target: bool = False,
    publication_plan: dict[str, Any] | None = None,
    ontology_snapshot: dict[str, Any] | None = None,
    jsonrule_format: str = "standard",
) -> dict[str, Any]:
    """生成 ontomap 预览。

    ontomap 只依赖本体模型，与数据无关：优先使用已发布候选的
    publication_plan（保留版本绑定），没有正式发布版本时允许直接基于
    当前本体模型快照（``ontology_snapshot``）生成、下载与推送。
    """
    if ontology_snapshot is not None:
        namespace = resolve_jsonrule_namespace(project_id, namespace_id, ontology_snapshot)
        classes = [
            item for item in (ontology_snapshot.get("classes") or [])
            if isinstance(item, dict)
        ]
        if not classes:
            raise ValueError("当前本体模型没有可发布的本体对象")
        warnings: list[str] = [
            "尚未发布正式版本：ontomap 基于当前本体模型生成，数据同步不受影响。"
        ]
        target: dict[str, Any] | None = None
        try:
            target = get_project_smartqa_target(project_id, target_id)
        except HTTPException:
            if require_target or target_id:
                raise
            warnings.append("当前项目没有可用的问数系统发布目标，仅生成 ontomap 预览。")
        jsonrule, summary = (
            build_relational_jsonrule(ontology_snapshot)
            if jsonrule_format == "passthrough"
            else build_jsonrule_from_snapshot(ontology_snapshot, namespace)
        )
        return {
            "project_id": project_id,
            "ontology_id": ontology_snapshot.get("ontology_id"),
            "semantic_revision_id": ontology_snapshot.get("semantic_revision_id"),
            "mapping_bundle_id": ontology_snapshot.get("mapping_bundle_id"),
            "publication_plan_id": None,
            "publication_plan_checksum": None,
            "draft_based": True,
            "jsonrule_format": jsonrule_format,
            "namespace": namespace,
            "target": (
                {
                    "id": target.get("id"),
                    "name": target.get("name"),
                    "target_type": target.get("target_type"),
                    "endpoint": target.get("endpoint"),
                }
                if target
                else None
            ),
            "summary": summary,
            "jsonrule": jsonrule,
            "filename": "ontomap.json",
            "content_type": "application/json;charset=utf-8",
            "text_content": json.dumps(jsonrule, ensure_ascii=False, indent=2),
            "warnings": warnings,
        }

    plan = validate_jsonrule_structure_plan(publication_plan or {}, project_id)
    ontology_snapshot = require_publication_ontology(plan)
    namespace = resolve_jsonrule_namespace(project_id, namespace_id, ontology_snapshot)
    warnings: list[str] = []
    target: dict[str, Any] | None = None
    try:
        target = get_project_smartqa_target(project_id, target_id)
    except HTTPException:
        if require_target or target_id:
            raise
        warnings.append("当前项目没有可用的问数系统发布目标，仅生成 ontomap 预览。")
    # 计划可用时把"已被用户在治理待办忽略过的关系"一并传入：不阻断、不进入投影（2026-09-21 ③）
    jsonrule, summary = (
        build_relational_jsonrule(_relational_ontology_from_inputs(plan, None))
        if jsonrule_format == "passthrough"
        else build_jsonrule_from_snapshot(
            ontology_snapshot,
            namespace,
            waived_relationship_keys=waived_relationship_keys(plan),
        )
    )
    return {
        "project_id": project_id,
        "ontology_id": ontology_snapshot.get("ontology_id"),
        "semantic_revision_id": ontology_snapshot.get("semantic_revision_id"),
        "mapping_bundle_id": ontology_snapshot.get("mapping_bundle_id"),
        "publication_plan_id": plan.get("plan_id"),
        "publication_plan_checksum": plan.get("plan_checksum"),
        "jsonrule_format": jsonrule_format,
        "namespace": namespace,
        "target": (
            {
                "id": target.get("id"),
                "name": target.get("name"),
                "target_type": target.get("target_type"),
                "endpoint": target.get("endpoint"),
            }
            if target
            else None
        ),
        "summary": summary,
        "jsonrule": jsonrule,
        "filename": "ontomap.json",
        "content_type": "application/json;charset=utf-8",
        "text_content": json.dumps(jsonrule, ensure_ascii=False, indent=2),
        "warnings": warnings,
    }


async def resolve_smartqa_jsonrule_preview(
    project_id: int,
    namespace_id: int | None = None,
    target_id: int | None = None,
    require_target: bool = False,
    publication_plan: dict[str, Any] | None = None,
    ontology_snapshot: dict[str, Any] | None = None,
    jsonrule_format: str = "standard",
) -> dict[str, Any]:
    """生成问数 ontomap 预览。

    透传模式已下线（2026-10-10）：源库产物（``source_kind=passthrough``）拉取链路删除，
    只保留「由本体生成」这一条来源；``jsonrule_format=passthrough`` 仍然有效，
    表示数据库直连（物理表名）口径，由 ``build_relational_jsonrule`` 产出。
    """
    jsonrule_format = str(jsonrule_format or "standard").strip().lower()
    if jsonrule_format not in {"standard", "passthrough"}:
        raise HTTPException(status_code=422, detail="ontomap 格式仅支持 standard 或 passthrough")
    try:
        preview = build_smartqa_jsonrule_preview(
            project_id,
            namespace_id,
            target_id,
            require_target=require_target,
            publication_plan=publication_plan,
            ontology_snapshot=ontology_snapshot,
            jsonrule_format=jsonrule_format,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    preview["source_kind"] = "ontology"
    preview["source_artifact"] = None
    return preview





ONN_SYNC_STEP_DEFINITIONS: list[dict[str, str]] = [
    {"key": "namespace", "label": "命名空间", "description": "准备并同步 ONN / M3 命名空间"},
    {"key": "ontology", "label": "本体结构", "description": "同步本体对象、属性和关系结构"},
    {"key": "data", "label": "对象/关系数据", "description": "同步对象数据和关系数据"},
    {"key": "jsonrule", "label": "ontomap", "description": "同步问数系统 ontomap"},
    {"key": "term", "label": "业务术语", "description": "同步问数系统业务术语"},
    {"key": "knowledge", "label": "业务知识", "description": "同步问数系统业务知识"},
]
ONN_SYNC_STEP_BY_KEY = {item["key"]: item for item in ONN_SYNC_STEP_DEFINITIONS}
ONN_SYNC_DEFAULT_STEPS = ["ontology", "data", "jsonrule", "term", "knowledge"]


def clamp_int(value: Any, minimum: int = 0, maximum: int = 100) -> int:
    try:
        number = int(value)
    except Exception:
        number = minimum
    return max(minimum, min(maximum, number))


def release_scope_to_preflight_steps(
    scope_type: str | None,
    scope_config: dict[str, Any] | None = None,
) -> list[str]:
    """把数据同步批次的作用域映射为通用预检步骤。

    数据批次与 ONN 一键同步的 ontology/data 步骤共用同一检查链路；
    仅结构与 ontomap 批次分别映射到对应的独立步骤。
    """
    config = scope_config if isinstance(scope_config, dict) else {}
    batch_kind = str(config.get("batch_kind") or "").strip().lower()
    scope = str(scope_type or "full").strip().lower()
    structure_kinds = {"structure_release", "ontology_sync"}
    structure_scopes = {"schema_only", "structure"}
    jsonrule_kinds = {"jsonrule_release", "jsonrule_sync"}
    jsonrule_scopes = {"jsonrule_only", "jsonrule"}
    if batch_kind in structure_kinds or scope in structure_scopes:
        return ["ontology"]
    if batch_kind in jsonrule_kinds or scope in jsonrule_scopes:
        return ["jsonrule"]
    # 其余数据发布形态（全量/重同步/对象/关系）都走对象与关系数据检查。
    return ["ontology", "data"]


def normalize_onn_sync_steps(steps: list[str] | None) -> list[str]:
    requested = [str(item or "").strip().lower() for item in (steps or [])]
    if not requested:
        requested = ONN_SYNC_DEFAULT_STEPS
    for step in requested:
        if step not in ONN_SYNC_STEP_BY_KEY:
            raise HTTPException(status_code=400, detail=f"未知 ONN 同步步骤：{step}")
    requested_set = set(requested)
    return [definition["key"] for definition in ONN_SYNC_STEP_DEFINITIONS if definition["key"] in requested_set]


def normalize_onn_data_scope(
    selected_classes: list[str] | None,
    class_row_limits: dict[str, int] | None,
) -> dict[str, Any]:
    """校验并规范化数据步骤的对象选择与行数上限。

    返回 ``{"selected_classes": [...], "class_row_limits": {...}}``；
    ``selected_classes`` 为空列表表示同步全部对象。
    """
    normalized_classes: list[str] = []
    seen_classes: set[str] = set()
    for raw_name in selected_classes or []:
        name = str(raw_name or "").strip()
        if not name:
            continue
        if name in seen_classes:
            continue
        seen_classes.add(name)
        normalized_classes.append(name)

    normalized_limits: dict[str, int] = {}
    for raw_name, raw_limit in (class_row_limits or {}).items():
        name = str(raw_name or "").strip()
        if not name:
            continue
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"对象 {name} 的同步行数上限不是有效整数：{raw_limit}")
        if limit < 0:
            raise HTTPException(status_code=400, detail=f"对象 {name} 的同步行数上限不能为负数")
        if limit == 0:
            continue
        normalized_limits[name] = limit
    return {
        "selected_classes": normalized_classes,
        "class_row_limits": normalized_limits,
    }


def onn_plan_class_table_name(class_item: Mapping[str, Any]) -> str:
    from app.pipeline.mapping_ir import _class_identity_rule

    return str(_class_identity_rule(class_item).get("primary_source_table") or "").strip()


def api_source_resource_selected_classes(
    publication_plan: Mapping[str, Any],
    resource_ids: str | list[str] | tuple[str, ...] | None,
    binding_ids=(),
) -> list[str]:
    from app.pipeline.orchestrator import api_resource_classes

    resources = resource_ids if isinstance(resource_ids, (list, tuple)) else [resource_ids]
    return api_resource_classes(publication_plan, resources, binding_ids)



def build_onn_data_scope(
    publication_plan: dict[str, Any],
    selected_classes: list[str] | None,
    class_row_limits: dict[str, int] | None,
    include_related_classes: bool = True,
    issue_skip_scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """从发布计划整理数据步骤的对象选择范围，供预检响应和前端选择器使用。

    所选对象涉及的关系会自动跟随；关系的另一端对象会被自动带入本次同步
    （否则目标端无法写入关系数据），其行数上限跟随所选对象的上限。
    """
    scope = normalize_onn_data_scope(selected_classes, class_row_limits)
    plan = publication_plan if isinstance(publication_plan, dict) else {}
    classes = publication_classes(plan)
    from app.publication.context import is_materializable_relationship, waived_relationship_keys

    waived = waived_relationship_keys(plan)
    skip_scope = _merge_execution_skip_scope(issue_skip_scope, data_sync_skip_receipts(plan, sync_scope={**scope, "include_related_classes": include_related_classes}))
    skipped_classes = set(skip_scope['classes'])
    skipped_relations = set(skip_scope['relationships'])
    relationships = [
        relation for relation in publication_relationships(plan)
        if is_materializable_relationship(relation, waived_relationship_keys=waived)
        and str(relation.get('relationship_key') or '') not in skipped_relations
        and not any(str(relation.get(side) or '') in skipped_classes for side in ('from_class', 'to_class'))
    ]
    from app.pipeline.orchestrator import (_resolve_plan_class_tables, class_source_scans, require_unique_class_sources,
                                            resolve_pipeline_scope)
    # Older preview snapshots omitted scan IDs. Give those rows local handles for this read only.
    scans = [dict(scan, scan_id=scan.get("scan_id") or f"preview-{index}")
             for index, scan in enumerate(plan.get("sources") or []) if isinstance(scan, dict)]
    preview_plan = {**plan, "sources": scans}
    by_id = {str(scan["scan_id"]): scan for scan in scans}
    primary, _ = class_source_scans(_resolve_plan_class_tables(preview_plan, plan.get("ontology") or {}),
                                    require_unique=False)
    class_scans = {name: by_id[next(iter(ids))] for name, ids in primary.items() if len(ids) == 1}
    known_class_names = {str(item.get("class_name") or "").strip() for item in classes}
    # 2026-10-23（用户拍板）：**纯语义对象不参与数据同步**。
    # 判据只看对象自己声明的可物化来源（identity_rule.primary_source_table）；
    # 没有来源表的对象作为语义对象处理：不要求来源扫描、不参与选择、也不进「写入 0 行」闸。
    # 注意：有 primary_source_table 但计划里缺扫描，仍按真实缺口报错（执行层迭代不到它）。
    syncable_class_names = {
        str(item.get("class_name") or "").strip()
        for item in classes
        if onn_plan_class_table_name(item)
    }

    # 2026-10-23（用户拍板）：**API 类型数据源对象不参与一键同步（ReleaseBatch）**。
    # API 源同步走 `api_source_sync` 独立通道（不可变 dispatch：dispatch_key/checkpoint/window，
    # 绑定发布计划 checksum），通用发布计划没有这份契约，执行到来源读取器必然失败。
    # 所以默认「自动排除 + 提示去数据源的同步策略发起」，不报「治理待办阻断」；
    # 仅当本次范围**全部**是 API 对象（排除后什么都不剩）时才给准确阻断。
    release_scope = (
        plan.get("release_scope") if isinstance(plan.get("release_scope"), dict) else {}
    )
    api_dispatch_scope = bool(
        str(release_scope.get("api_source_dispatch_key") or "").strip()
        and isinstance(release_scope.get("api_source_sync"), dict)
    )
    api_class_names = {name for name, scan in class_scans.items() if scan.get("storage") == "api_source"}
    release_batch_syncable_names = syncable_class_names.intersection(class_scans) - skipped_classes
    if api_dispatch_scope and not scope["selected_classes"]:
        bound_scope = resolve_pipeline_scope(preview_plan, scope, skip_scope, validate_sources=False)
        if bound_scope["enabled_classes"] is not None:
            release_batch_syncable_names.intersection_update(bound_scope["enabled_classes"])
    if not api_dispatch_scope:
        release_batch_syncable_names -= api_class_names

    unknown = sorted(set(scope["selected_classes"]) - known_class_names)
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "unknown_selected_classes",
                "stage": "onn_sync_preflight",
                "message": "选择同步的本体对象不存在于当前发布计划：" + "、".join(unknown),
                "unknown_classes": unknown,
                "retryable": True,
            },
        )

    requested_names = (
        list(scope["selected_classes"])
        if scope["selected_classes"]
        else [str(item.get("class_name") or "").strip() for item in classes]
    )
    require_unique_class_sources((name for name, ids in primary.items() if len(ids) > 1), requested_names)
    effective_selected_classes = [
        name for name in requested_names if name in release_batch_syncable_names
    ]
    excluded_api_classes = [
        name
        for name in requested_names
        if name in api_class_names and name not in release_batch_syncable_names
    ]
    selected_set = set(effective_selected_classes) if scope["selected_classes"] else None

    # 关系自动跟随：任一端点为用户所选对象的关系保留；
    # 另一端对象自动带入（只带入一层，不继续扩散）。
    auto_carried: dict[str, set[str]] = {}
    if selected_set and include_related_classes:
        execution = resolve_pipeline_scope(preview_plan, {**scope, "selected_classes": effective_selected_classes,
                                            "include_related_classes": True}, skip_scope, validate_sources=False)
        eligible = execution.get("enabled_relationship_keys") or set()
        for relationship in relationships:
            if (relationship.get("relationship_key") or relationship.get("edge_name")) not in eligible:
                continue
            from_class = str(relationship.get("from_class") or "").strip()
            to_class = str(relationship.get("to_class") or "").strip()
            if from_class in selected_set and to_class in release_batch_syncable_names - selected_set:
                auto_carried.setdefault(to_class, set()).add(from_class)
            if to_class in selected_set and from_class in release_batch_syncable_names - selected_set:
                auto_carried.setdefault(from_class, set()).add(to_class)

    class_rows: list[dict[str, Any]] = []
    missing_scan_classes: list[str] = []
    for item in classes:
        class_name = str(item.get("class_name") or "").strip()
        table_name = onn_plan_class_table_name(item)
        scan = class_scans.get(class_name)
        # 纯语义对象（没有 primary_source_table）不存在「来源扫描」这个概念，不算缺口。
        syncable = bool(table_name)
        scan_missing = scan is None and syncable
        if scan_missing:
            missing_scan_classes.append(class_name)
        touching = [
            relationship
            for relationship in relationships
            if str(relationship.get("from_class") or "").strip() == class_name
            or str(relationship.get("to_class") or "").strip() == class_name
        ]
        carriers = auto_carried.get(class_name)
        class_rows.append({
            "class_name": class_name,
            "class_alias": str(
                item.get("class_alias") or item.get("label") or item.get("name_zh") or class_name
            ).strip() or class_name,
            "table_name": table_name,
            "row_count": scan.get("row_count") if scan else None,
            "storage": scan.get("storage") if scan else None,
            "source_scan_missing": scan_missing,
            # 纯语义对象（无来源表）/ API 源对象都不参与一键同步：
            # 前者没有可物化来源，后者必须走 api_source_sync 独立派发通道。
            "syncable": syncable,
            "api_dispatch": class_name in api_class_names,
            "release_batch_syncable": class_name in release_batch_syncable_names,
            "relation_count": len(touching),
            "relations": [
                {
                    "relationship_key": str(relationship.get("relationship_key") or "").strip(),
                    "edge_name": str(relationship.get("edge_name") or "").strip(),
                    "edge_alias": str(relationship.get("edge_alias") or relationship.get("edge_name") or "").strip(),
                    "from_class": str(relationship.get("from_class") or "").strip(),
                    "to_class": str(relationship.get("to_class") or "").strip(),
                }
                for relationship in touching
            ],
            "auto_included": bool(carriers),
            "carried_by": sorted(carriers) if carriers else [],
        })

    return {
        "available": True,
        "class_count": len(class_rows),
        "classes": class_rows,
        "selected_classes": scope["selected_classes"],
        "class_row_limits": scope["class_row_limits"],
        "auto_included_classes": sorted(auto_carried),
        # 全量语义下的可见性：收窄发布里"类多于来源"是正常的（增量只带变更表），
        # 但必须让人看得见，而不是事后从"写入 0 行"去猜。
        "source_scan_missing_classes": sorted(missing_scan_classes),
        # 纯语义对象（无来源表）：不参与数据同步，也不参与上面的缺扫描判定。
        "semantic_only_classes": sorted(known_class_names - syncable_class_names),
        "effective_selected_classes": effective_selected_classes,
        "excluded_api_classes": sorted(excluded_api_classes),
        "api_dispatch_scope": api_dispatch_scope,
    }


def onn_sync_steps_require_publication_plan(steps: Iterable[str]) -> bool:
    return bool(set(steps).intersection({"ontology", "data", "jsonrule"}))


def onn_sync_plan_runtime_mode(steps: Iterable[str]) -> str:
    # 语义/结构同步仍绑定已发布版本，但不请求业务数据读取窗口。
    # 预检与实际执行共用同一选择，避免运行时重新触发数据读取检查。
    return "execution" if "data" in set(steps) else "semantic_plan"


def semantic_step_asset_type(step_key: str) -> str:
    if step_key == "term":
        return "term"
    if step_key == "knowledge":
        return "rule"
    raise HTTPException(status_code=400, detail=f"未知问数语义同步步骤：{step_key}")


def default_namespace_id_for_project(project_id: int, explicit_namespace_id: int | None = None) -> int | None:
    if explicit_namespace_id:
        return explicit_namespace_id
    namespace = get_namespace_row(project_id)
    if namespace and namespace.get("id"):
        return int(namespace["id"])
    inferred = infer_project_namespace_name(project_id)
    if inferred:
        created = ensure_project_namespace(project_id, inferred, make_default=True)
        if created.get("id"):
            return int(created["id"])
    return None


def ensure_project_scoped_namespace(project_id: int) -> dict[str, Any]:
    """数据库目标运行的作用域命名空间：项目里没有命名空间时按项目兜底建一个。

    数据库目标（MySQL/PostgreSQL）不往 M3 命名空间写内容，但 ``onn_sync_runs.namespace_id``
    需要一个稳定的运行作用域（并发锁、最近一次同步、批次查询都按它）。2026-09-23 真机：
    只有 PostgreSQL 目标的项目没有任何命名空间、也推断不出名字，一键同步连预检都起不来
    （``未找到可同步的命名空间``）。这里兜底建 ``project_{id}``，按 ``sync_scope/auto_created``
    记账，与批次自动同步创建命名空间的口径一致。
    """
    existing = get_namespace_row(project_id)
    if existing and str(existing.get("name") or "").strip():
        return existing
    return ensure_project_namespace(project_id, f"project_{int(project_id)}", make_default=True)


def resolve_onn_sync_namespace(
    project_id: int,
    requested_namespace_id: int | None,
    steps: list[str],
) -> tuple[int | None, dict[str, Any]]:
    """解析一次 ONN 同步运行的作用域命名空间。

    ONN/M3 目标必须落在真实命名空间里（没有就报错提示去建）；数据库目标
    （MySQL/PostgreSQL，步骤里没有 namespace/ontology）不往 M3 命名空间写内容，
    项目还没有命名空间时按项目兜底解析，不要求用户先建一个 M3 命名空间。
    """
    resolved_namespace_id = default_namespace_id_for_project(project_id, requested_namespace_id)
    namespace = get_namespace_row(project_id, resolved_namespace_id) if resolved_namespace_id else None
    if not namespace or not str(namespace.get("name") or "").strip():
        if not set(steps).intersection({"namespace", "ontology"}):
            namespace = ensure_project_scoped_namespace(project_id) or {}
            resolved_namespace_id = _safe_int(namespace.get("id"), default=0) or None
    if not namespace or not str(namespace.get("name") or "").strip():
        raise HTTPException(status_code=400, detail="未找到可同步的命名空间，请先创建命名空间")
    return resolved_namespace_id, namespace


def _waived_token_execution_skips(plan: dict[str, Any] | None, sync_scope=None) -> list[dict[str, Any]]:
    """把计划里"被忽略的实体/关系作用域"翻成管线的跳过条目（2026-09-21 ⑮）。

    `waived_blocker_tokens` 里的 `entity:<对象key>` / `relationship:<关系key>` 表示用户已在
    治理待办里忽略该作用域的问题。这类对象往往**无法物化**（典型：缺身份规则），所以正确语义是
    **跳过它并留痕**，其余数据照常写入 —— 而不是让整条运行失败（真机 run 170/171 failed：
    `对象 customer 缺少确定性身份规则`）。
    """

    skips: list[dict[str, Any]] = []
    for token in (plan or {}).get("waived_blocker_tokens") or []:
        text = str(token or "").strip()
        prefix, _, value = text.partition(":")
        value = value.strip()
        if not value:
            continue
        if prefix == "entity":
            skips.append({
                "code": "governance_waived_entity_scope",
                "level": "class",
                "class_name": value,
                "reason": "该对象的问题已在治理待办里被忽略：本次跳过该对象，其余数据照常同步。",
            })
        elif prefix == "relationship":
            skips.append({
                "code": "governance_waived_relationship_scope",
                "level": "relationship",
                "relationship_key": value,
                "reason": "该关系的问题已在治理待办里被忽略：本次跳过该关系，其余数据照常同步。",
            })
    return dispatch_scope_skips(plan or {}, skips, sync_scope)


def _merge_execution_skip_scope(
    current: dict[str, Any] | None,
    skips: list[dict[str, Any]],
) -> dict[str, Any]:
    """把跳过条目并进已有跳过范围（类 / 关系 / 类内属性各自取并集）。"""

    base = current if isinstance(current, dict) else {}
    merged = build_execution_skip_scope(skips)
    attributes: dict[str, list[str]] = {}
    for source in (base.get("class_attributes") or {}, merged.get("class_attributes") or {}):
        for class_name, fields in source.items():
            attributes[str(class_name)] = sorted(
                set(attributes.get(str(class_name)) or []) | {str(item) for item in fields or []}
            )
    return {
        "classes": sorted(set(base.get("classes") or []) | set(merged.get("classes") or [])),
        "relationships": sorted(
            set(base.get("relationships") or []) | set(merged.get("relationships") or [])
        ),
        "class_attributes": attributes,
    }


def _waived_governance_issues_from_plan(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """计划里被治理待办忽略（waived）的问题清单。

    平台在装配计划时会把"用户已在治理待办里忽略"的阻断项降级为 warning，并打上
    `waived_by_governance_ignore`（见 `plugin_runtime_context._drop_waived_quality_blockers`）。
    消费侧据此把这些问题按"跳过并留痕"处理，而不是让整条运行失败（2026-09-21 ⑮）。
    """

    if not isinstance(plan, dict):
        return []
    policy = plan.get("quality_policy") if isinstance(plan.get("quality_policy"), dict) else {}
    completion = (
        policy.get("ontology_completion")
        if isinstance(policy.get("ontology_completion"), dict)
        else {}
    )
    items = [
        *list(policy.get("warnings") or []),
        *list(completion.get("warnings") or []),
        *list(policy.get("blocking_issues") or []),
        *list(completion.get("blocking_issues") or []),
    ]
    waived: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        if not isinstance(item, dict) or not item.get("waived_by_governance_ignore"):
            continue
        code = str(item.get("code") or "").strip()
        key = (code, str(item.get("target") or ""))
        if code and key not in seen:
            seen.add(key)
            waived.append(item)
    return waived


def resolve_onn_sync_target_id(
    project_id: int,
    namespace_id: int | None,
    explicit_target_id: int | None = None,
) -> int | None:
    if explicit_target_id:
        target_id = int(explicit_target_id)
        target = get_target_detail(project_id, target_id)
        target_type = str((target or {}).get("target_type") or "").strip().lower()
        endpoint = str((target or {}).get("endpoint") or "").strip()
        if target_type == "platform" and target and target.get("is_active") and project_id == settings.GEWU_NATIVE_PROJECT_ID:
            return target_id
        if (
            not target
            or target.get("is_active") is False
            or (target_type not in {"m3", "onn"} and not is_database_target_type(target_type))
            or not endpoint
        ):
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "invalid_onn_target",
                    "stage": "onn_sync_preflight",
                    "message": "所选目标不是当前项目可用的同步目标（ONN/M3 或已启用的数据同步目标插件，如 MySQL、PostgreSQL、达梦），请先检查目标配置。",
                    "target_id": target_id,
                    "retryable": False,
                },
            )
        if namespace_id and target_type in {"m3", "onn"}:
            selected_space = get_namespace_row(project_id, namespace_id)
            if selected_space and selected_space.get("target_id") not in (None, target_id):
                raise HTTPException(409, detail={"code":"namespace_target_mismatch", "target_id":target_id,
                    "message":"命名空间已绑定到另一 M3 服务，请选择所选目标上的空间。"})
        return target_id

    namespace = get_namespace_row(project_id, namespace_id) if namespace_id else None
    namespace_target_id = _safe_int((namespace or {}).get("target_id"), default=0)
    if namespace_target_id:
        target = get_target_detail(project_id, namespace_target_id)
        target_type = str((target or {}).get("target_type") or "").lower()
        if target and target.get("is_active") is not False and target_type in {"m3", "onn"}:
            return namespace_target_id

    candidates = get_project_m3_targets(project_id)
    preferred = next(
        (
            target
            for target in candidates
            if str(target.get("target_key") or "").lower() == "onn"
        ),
        None,
    ) or next((target for target in candidates if target.get("is_primary")), None)
    resolved = preferred or (candidates[0] if candidates else None)
    target_id = _safe_int((resolved or {}).get("id"), default=0)
    return target_id or None


def resolve_onn_smartqa_target_id(project_id: int, run_target_id: int | None = None) -> int:
    if run_target_id:
        run_target = get_target_detail(project_id, int(run_target_id))
        if run_target and is_smartqa_target(run_target):
            return int(run_target_id)
    smartqa_target = get_project_smartqa_target(project_id)
    smartqa_target_id = _safe_int(smartqa_target.get("id"), default=0)
    if not smartqa_target_id:
        raise HTTPException(status_code=400, detail="当前项目没有可用的问数系统发布目标")
    return smartqa_target_id


def assert_structure_steps_target_compatible(
    project_id: int,
    resolved_target_id: int | None,
    step_set: set[str],
) -> None:
    """本体结构/命名空间步骤只属于 ONN/M3 目标。

    数据库目标（MySQL/PostgreSQL）的一键同步只允许数据与问数类步骤；
    结构本身由目标建表策略承载。
    """
    if not resolved_target_id or not step_set.intersection({"namespace", "ontology"}):
        return
    try:
        target = get_target_detail(project_id, int(resolved_target_id))
    except Exception:
        # 目标明细暂时读不到（如目标刚被删除或存储异常）时不在此处拦截，
        # 后续目标解析/执行阶段会给出权威错误。
        return
    if not target:
        # 目标行缺失时无法判定类型，交由后续目标解析/执行阶段报错。
        return
    target_type = str((target or {}).get("target_type") or "").strip().lower()
    if target_type in {"m3", "onn"}:
        return
    raise HTTPException(
        status_code=400,
        detail={
            "code": "structure_steps_require_m3_target",
            "stage": "onn_sync_preflight",
            "message": "本体结构与命名空间步骤仅支持 ONN/M3 目标；数据库目标请只选择数据与问数类步骤。",
            "retryable": False,
        },
    )


def list_onn_sync_run_steps(run_id: int) -> list[dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            "select * from onn_sync_run_steps where run_id=? order by step_index asc",
            (run_id,),
        ).fetchall()
    return [
        {
            key: value
            for key, value in row_to_dict(row).items()
            if key != "storage_path"
        }
        for row in rows
    ]


def list_latest_onn_sync_steps(project_id: int, namespace_id: int | None = None) -> list[dict[str, Any]]:
    sql = """
        select steps.*
        from onn_sync_run_steps steps
        join onn_sync_runs runs on runs.id=steps.run_id
        where steps.project_id=?
    """
    params: list[Any] = [project_id]
    if namespace_id is not None:
        sql += " and runs.namespace_id=?"
        params.append(namespace_id)
    sql += " order by coalesce(steps.updated_at, steps.created_at) desc, steps.id desc"
    with db_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    latest_by_step: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = row_to_dict(row)
        step_key = str(item.get("step_key") or "")
        if step_key and step_key not in latest_by_step:
            latest_by_step[step_key] = item
    step_order = {step_key: index for index, step_key in enumerate(ONN_SYNC_STEP_BY_KEY)}
    return sorted(
        latest_by_step.values(),
        key=lambda item: (step_order.get(str(item.get("step_key") or ""), len(step_order)), int(item.get("id") or 0)),
    )


def onn_sync_run_public(row: Any | dict[str, Any], steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    data = row_to_dict(row)
    raw_selected_steps = data.get("selected_steps")
    if isinstance(raw_selected_steps, str):
        try:
            raw_selected_steps = json.loads(raw_selected_steps)
        except json.JSONDecodeError:
            raw_selected_steps = []
    data["selected_steps"] = [str(step) for step in raw_selected_steps] if isinstance(raw_selected_steps, list) else []
    data["steps"] = steps if steps is not None else list_onn_sync_run_steps(int(data["id"]))
    data["steps"] = [{**step, "result_payload": project_failure_accounting(_decode_json_object(step.get("result_payload")))} for step in data["steps"]]
    # 取消/失败的步骤不写 release_results；边读边写可能已经把对象提交到目标，
    # 步骤摘要却是 0。以 sink 检查点补一次，否则页面显示「没写入」而目标有半截数据。
    for step in data["steps"]:
        payload = step.get("result_payload")
        if not isinstance(payload, dict):
            continue
        if str(step.get("status") or "").strip().lower() not in {"cancelled", "failed", "partially_completed"}:
            continue
        batch_id = payload.get("batch_id")
        if not batch_id:
            continue
        if int(payload.get("object_written") or 0) or int(payload.get("relation_written") or 0):
            continue
        counts = committed_write_counts(int(batch_id))
        if not counts:
            continue
        payload["object_written"] = counts["object_write_total"]
        payload["relation_written"] = counts["relation_write_total"]
        payload["written"] = counts["total_written"]
        records = payload.get("records")
        if not isinstance(records, dict):
            records = {}
            payload["records"] = records
        records["objects_written"] = counts["object_write_total"]
        records["relations_written"] = counts["relation_write_total"]
        payload["partial_commit"] = True
        payload["write_outcome"] = "partially_committed"
    # 结构跳过（目标侧拒绝删除类/边）记录在步骤的 result_payload 里，运行级响应必须
    # 一并透出：否则运行显示「已完成」，用户看不到有结构删除被跳过。
    data["structure_skips"] = collect_onn_sync_structure_skips(data["steps"])
    # 受 DDL 策略保护、本次未执行的破坏性结构变更（SQL 目标的 destructive_ddl_plan）
    # 同样必须透出：review 下改列类型/删列/删表都不执行，用户必须看得到差异仍在。
    data["skipped_ddl"] = collect_onn_sync_skipped_ddl(data["steps"])
    data["skipped_ddl_count"] = len(data["skipped_ddl"])
    return redact_secret_values(data)


def collect_onn_sync_structure_skips(steps: Any) -> list[dict[str, Any]]:
    """汇总各步骤 ``result_payload.structure_skips`` 到运行级，附上来源步骤。"""
    collected: list[dict[str, Any]] = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict):
            continue
        payload = step.get("result_payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = None
        if not isinstance(payload, dict):
            continue
        # 结构同步的跳过项落在 result_payload.summary 下（execute_ontology_structure_sync
        # 的返回体），也兼容直接放在 result_payload 顶层的写法。
        skips = payload.get("structure_skips")
        if not isinstance(skips, list):
            summary = payload.get("summary")
            skips = summary.get("structure_skips") if isinstance(summary, dict) else None
        if not isinstance(skips, list):
            continue
        step_key = str(step.get("step_key") or "")
        for item in skips:
            if isinstance(item, dict):
                collected.append({**item, "step_key": step_key})
    return collected


def collect_onn_sync_skipped_ddl(steps: Any) -> list[dict[str, Any]]:
    """汇总各步骤里"受 DDL 策略保护、本次未执行"的结构变更到运行级。

    - SQL 目标：结构收敛发生在数据批次内（sink ``_reconcile_schema``），``review`` /
      ``ddl_only`` 策略下破坏性 DDL（删列/删表/**改列类型**）只记入
      ``destructive_ddl_plan`` 不执行；
    - M3 目标：同类信息是目标端拒绝删除的 ``structure_skips``（另行汇总）。

    与 ``collect_onn_sync_structure_skips`` 同款：否则运行显示「已完成」，而目标结构
    其实没收敛，用户事后无处可查（真机 196 v0.17）。
    """

    collected: list[dict[str, Any]] = []
    for step in steps if isinstance(steps, list) else []:
        if not isinstance(step, dict):
            continue
        payload = step.get("result_payload")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except json.JSONDecodeError:
                payload = None
        if not isinstance(payload, dict):
            continue
        items = payload.get("skipped_ddl")
        if not isinstance(items, list):
            summary = payload.get("summary")
            items = summary.get("skipped_ddl") if isinstance(summary, dict) else None
        if not isinstance(items, list):
            # 兜底：步骤载荷是批次详情时，从各任务 runtime_summary 里取。
            items = _skipped_ddl_from_batch_payload(payload)
        step_key = str(step.get("step_key") or "")
        for item in items:
            if isinstance(item, dict):
                collected.append({**item, "step_key": step_key})
    return collected


def _skipped_ddl_from_batch_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """从批次详情载荷的 tasks[].runtime_summary.skipped_ddl 汇总（带任务/目标归属）。"""

    collected: list[dict[str, Any]] = []
    for task in payload.get("tasks") or []:
        if not isinstance(task, dict):
            continue
        summary = _decode_json_object(task.get("runtime_summary"))
        items = summary.get("skipped_ddl") if isinstance(summary, dict) else None
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                collected.append({
                    **item,
                    "task_id": task.get("id"),
                    "target_id": task.get("target_id"),
                })
    return collected


def collect_release_batch_skipped_ddl(batch_id: int) -> list[dict[str, Any]]:
    """读取批次内各任务 runtime_summary 的 ``skipped_ddl``（未执行的破坏性结构变更）。"""

    with db_conn() as conn:
        rows = conn.execute(
            "select id, target_id, runtime_summary from release_tasks where batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
    collected: list[dict[str, Any]] = []
    for row in rows:
        summary = _decode_json_object(row["runtime_summary"])
        items = summary.get("skipped_ddl") if isinstance(summary, dict) else None
        if not isinstance(items, list):
            continue
        for item in items:
            if isinstance(item, dict):
                collected.append({
                    **item,
                    "task_id": row["id"],
                    "target_id": row["target_id"],
                })
    return collected


def unwrap_base_response(value: Any) -> Any:
    return value.data if isinstance(value, BaseResponse) else value


def get_onn_sync_run(project_id: int, run_id: int) -> dict[str, Any]:
    with db_conn() as conn:
        row = conn.execute(
            "select * from onn_sync_runs where project_id=? and id=?",
            (project_id, run_id),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="ONN 同步记录不存在")
    return onn_sync_run_public(row)


def active_onn_sync_run_row(conn: Any, project_id: int, namespace_id: int) -> Any:
    return conn.execute(
        """
        select * from onn_sync_runs
        where project_id=? and namespace_id=? and status in ('pending', 'running')
        order by id desc limit 1
        """,
        (project_id, namespace_id),
    ).fetchone()


def raise_active_onn_sync_run_conflict(row: Any) -> None:
    run = row_to_dict(row)
    raise HTTPException(
        status_code=409,
        detail={
            "code": "onn_sync_run_already_active",
            "stage": "onn_sync_preflight",
            "message": f"当前命名空间已有一键同步正在执行（{run.get('run_code') or run.get('id')}），请继续查看该运行进度。",
            "run_id": run.get("id"),
            "run_code": run.get("run_code"),
            "namespace_id": run.get("namespace_id"),
            "retryable": True,
        },
    )


async def build_sql_target_change_preview(
    target: dict[str, Any] | None,
    publication_plan: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    """只读计算数据库目标（MySQL/PostgreSQL…）的结构收敛预览与现有行数。

    返回 ``(convergence, target_row_counts, unavailable_reason)``；任何一步失败都
    降级成「该层不可得 + 原因」，绝不因为预览失败而阻断同步。
    """
    from app.targets.sql.model import SQLNameConflict
    from app.targets.structure_preflight import classify_plan_error

    if not target:
        return None, {}, "未解析到数据库目标"
    target_type = str(target.get("target_type") or "").strip().lower()
    try:
        sink = target_plugin_registry.build_sink(target)
    except Exception as exc:  # noqa: BLE001
        return None, {}, f"无法加载 {target_type or '数据库'} 目标插件：{exc}"
    try:
        await sink.connect_for_preview(publication_plan)
    except SQLNameConflict as exc:
        return None, {}, classify_plan_error(exc)["hint"]
    except Exception as exc:  # noqa: BLE001
        return None, {}, f"无法连接目标数据库读取结构：{exc}"
    try:
        convergence = await sink.preview_schema_convergence()
    except Exception as exc:  # noqa: BLE001
        return None, {}, f"读取目标结构失败：{exc}"
    try:
        row_counts = await sink.count_existing_objects()
    except Exception:  # noqa: BLE001
        row_counts = {}
    finally:
        try:
            await sink.close_connection()
        except Exception:  # noqa: BLE001
            pass
    return convergence, row_counts, ""


def latest_staged_pipeline_run(project_id: int) -> dict[str, Any] | None:
    """最近一次仍有暂存对象行的 pipeline run（行级影响对比的源侧事实）。"""
    with db_conn() as conn:
        row = conn.execute(
            """
            select run.run_id, run.created_at
            from pipeline_runs run
            where run.project_id=?
              and exists (
                  select 1 from pipeline_objects item where item.run_id=run.run_id
              )
            order by run.created_at desc
            limit 1
            """,
            (project_id,),
        ).fetchone()
    return row_to_dict(row) if row else None


def staged_class_names(run_id: str) -> list[str]:
    """某次运行暂存行里出现过的对象类名（只取类名，不拉行）。"""
    with db_conn() as conn:
        rows = conn.execute(
            "select distinct class_name from pipeline_objects where run_id=? order by class_name",
            (run_id,),
        ).fetchall()
    return [
        str(item[0]).strip()
        for item in rows
        if item and str(item[0] or "").strip()
    ]


def staged_object_ids_for_class(run_id: str, class_name: str, *, limit: int) -> tuple[set[str], bool]:
    """回读某类已暂存的对象 id（不重读源数据）。返回 (id 集合, 是否被上限截断)。"""
    with db_conn() as conn:
        rows = conn.execute(
            """
            select object_id from pipeline_objects
            where run_id=? and class_name=?
            order by object_id
            limit ?
            """,
            (run_id, class_name, int(limit) + 1),
        ).fetchall()
    truncated = len(rows) > int(limit)
    ids = {str(item[0]) for item in rows[: int(limit)] if item and item[0] is not None}
    return ids, truncated


async def m3_synced_object_ids(
    project_id: int,
    target_id: int | None,
    class_name: str,
    *,
    limit: int,
    namespace: str | None = None,
    transport: Any = None,
) -> set[str]:
    """M3 目标侧已有对象 id：**直查远端命名空间**。

    平台不再维护本地镜像表：``m3_object_sync_state`` 的写入方在 2026-07-31 重构中被移除
    （能力本身没消失，已改为「远端回读 + 幂等 upsert + sink 检查点」，见
    ``targets/m3/sink.py::_reconcile_class_fields``）。旧读者继续读那张死表，会对 M3 目标
    恒报「全部新增、更新 0」。这里改为与结构漂移同一口径——直接读远端。

    效率：**调用方应传入共享 ``transport``**（一次连接跑完全部对象类）。每个类一次 MQL 查询，
    且只取 ``limit`` 条 id；它只在用户点「计算影响明细」时按需触发。
    """
    if not target_id:
        return set()
    resolved_namespace = str(namespace or "").strip() or infer_project_namespace_name(project_id)
    if not resolved_namespace:
        return set()
    statement = (
        f"select id from /{m3_identifier(resolved_namespace, fallback='default')}"
        f"/{m3_identifier(class_name, fallback='object')} limit {max(1, int(limit))}"
    )
    owns_transport = transport is None
    if owns_transport:
        target = get_target_detail(project_id, int(target_id))
        if not target:
            return set()
        transport = await M3Transport.connect(target)
    try:
        payload = await transport.execute(statement)
    finally:
        if owns_transport:
            await transport.close()
    # 原样返回 M3 的 RID；两侧统一由 m3_object_rid 归一（见 normalize_m3_object_ids）。
    return _extract_m3_object_ids(payload)


def normalize_m3_object_ids(
    values: set[str] | list[str],
    *,
    namespace: str,
    class_name: str,
) -> set[str]:
    """把对象 id 归一为 M3 物理 RID 口径（规范构造函数，不要自己拼前缀/转大小写）。

    源侧 id 可能来自历史 ``id_expression`` 误用 ``name_en`` 的 PascalCase 形态
    （``{ns}_InspectionBatch:E00001``），而 M3 实际存的是技术键 nickname
    （``{ns}_inspection_batch:E00001``）。两者只差前缀形态，必须走
    ``schema.m3_object_rid``（内部用 ``_snake_case_prefix``）归一：
    **简单 lower() 对多词类名无效**（``inspectionbatch`` ≠ ``inspection_batch``）。
    """
    normalized: set[str] = set()
    for raw in values or []:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            normalized.add(m3_object_rid(namespace, class_name, text))
        except Exception:  # noqa: BLE001
            # 归一失败时保留原值：宁可少匹配也不要因为一条脏 id 丢掉整类结果。
            normalized.add(text)
    return normalized


def _extract_m3_object_ids(payload: Any) -> set[str]:
    """从 MQL 查询结果里取出对象 id 集合（容忍 message/data/result 三种包裹与 id/object_id 两种字段名）。"""
    rows: Any = payload
    if isinstance(payload, Mapping):
        for key in ("message", "data", "result"):
            value = payload.get(key)
            if isinstance(value, list):
                rows = value
                break
    if not isinstance(rows, list):
        return set()
    ids: set[str] = set()
    for row in rows:
        if isinstance(row, Mapping):
            value = row.get("id") or row.get("object_id") or row.get("ID")
            if value in (None, ""):
                values = [item for item in row.values() if item not in (None, "")]
                value = values[0] if len(values) == 1 else None
        else:
            value = row
        text = str(value or "").strip()
        if text:
            ids.add(text)
    return ids


def diff_object_ids(source_ids: set[str], target_ids: set[str]) -> dict[str, int]:
    """源 ↔ 目标 id 集合差异：源有目标无=新增；两边都有=更新；目标有源无=潜在删除。"""
    inserted = len(source_ids - target_ids)
    updated = len(source_ids & target_ids)
    deleted = len(target_ids - source_ids)
    return {"insert_rows": inserted, "update_rows": updated, "delete_rows": deleted}


def row_impact_diff(
    source_ids: set[str],
    target_ids: set[str],
    *,
    incremental: bool,
) -> dict[str, Any]:
    """行级影响差异；增量范围下删除数**不可**由目标差集推导。

    增量同步只处理变更集覆盖到的行：目标有、变更集里没有的行只是「本轮没被覆盖」，
    不是删除。删除数只能取变更集里真实捕获到的 delete 事件，因此增量下返回
    ``delete_rows=None``（前端显示「未知」，绝不显示 0），明细也不生成 delete 项。
    """
    diff = diff_object_ids(source_ids, target_ids)
    if incremental:
        return {**diff, "delete_rows": None}
    return diff


async def build_onn_row_impact_preview(
    project_id: int,
    target: dict[str, Any] | None,
    *,
    class_name: str | None = None,
    offset: int = 0,
    page_size: int = 50,
    limit: int = 200000,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """按需计算行级影响（新增/更新/删除）+ 指定类的分页明细。

    源侧事实两条路（优先第一条，拿到即用）：
    1. 平台保留的最近一次同步暂存行（本地表，最快、不重读源数据）；
    2. 给定了 ``plan`` 时，用**收集型 no-op sink 只读跑一遍管线**（复用整条 IR，
       与真实写入同源；不写目标、跑完删临时 run）。

    性能口径：逐个对象类处理（内存上界＝单个最大类的 id 集合）；明细只在 ``class_name``
    指定的类内分页；SQL 目标复用同一连接；每类带 ``limit`` 并回报 ``truncated``。
    """
    run = latest_staged_pipeline_run(project_id)
    run_created_at: Any = None
    collect_meta: dict[str, Any] = {}
    if run:
        run_id = str(run.get("run_id") or "")
        run_created_at = run.get("created_at")
        all_classes = staged_class_names(run_id)
    else:
        run_id = ""
        all_classes = []
    if not all_classes and plan:
        # 回退：只读跑一遍管线收集对象 id（不写任何目标）
        collected_run = "readonly-preview"
        try:
            collected = await collect_plan_object_ids(
                plan=plan,
                project_id=project_id,
                control_runtime=postgres_runtime(),
                class_names={class_name} if class_name else None,
                object_limit=limit,
            )
        except Exception as exc:  # noqa: BLE001
            return {"available": False, "reason": f"只读试算失败：{exc}"}
        source_ids_by_class = {
            str(name): set(ids) for name, ids in (collected.get("object_ids") or {}).items()
        }
        collect_meta = {
            "source": "readonly_pipeline",
            "collected_object_count": collected.get("object_count"),
            "truncated": bool(collected.get("truncated")),
        }
        run_id = collected_run
        all_classes = sorted(source_ids_by_class)
    else:
        source_ids_by_class = {}
    if not all_classes:
        return {
            "available": False,
            "reason": "没有可用的源侧事实：既没有平台保留的暂存行，也没有可用于只读试算的发布计划。",
        }

    target_kind = str((target or {}).get("target_type") or "").strip().lower()
    target_config = target.get("config") if isinstance((target or {}).get("config"), dict) else {}
    execution_policy = (
        target_config.get("sync_execution_policy")
        if isinstance(target_config.get("sync_execution_policy"), dict)
        else {}
    )
    delete_mode = str(execution_policy.get("delete_mode") or "block").strip().lower()

    is_sql_target = is_database_target_type(target_kind)
    sink = None
    target_reason = ""
    if is_sql_target:
        try:
            sink = target_plugin_registry.build_sink(target)
            await sink.connect_only()
        except Exception as exc:  # noqa: BLE001
            sink = None
            target_reason = f"无法连接目标数据库读取现有行：{exc}"
    elif target_kind not in {"m3", "onn"}:
        target_reason = f"目标类型 {target_kind or '未知'} 暂不支持行级影响计算"

    classes: list[dict[str, Any]] = []
    totals = {"insert": 0, "update": 0, "delete": 0}
    truncated_any = False
    detail_rows: list[dict[str, Any]] = []
    detail_total = 0
    detail_class = (class_name or "").strip()
    # 增量范围下「目标有、变更集里没有」的行不是删除，只是本轮没被变更集覆盖：
    # 删除数只能取变更集里真实捕获到的 delete 事件，绝不能由目标差集推导。
    release_scope = (
        plan.get("release_scope")
        if isinstance((plan or {}).get("release_scope"), dict)
        else {}
    )
    scope_type = str(release_scope.get("scope_type") or "full").strip().lower()
    change_window = source_change_window_preview(release_scope.get("source_change_window"))
    incremental = scope_type == "incremental"
    totals["delete_known"] = not incremental
    # M3 目标侧改走远端回读：整个计算共用一个连接（见 m3_synced_object_ids 的效率说明）。
    m3_transport: Any = None
    m3_transport_failed = False
    m3_namespace = ""
    if isinstance(plan, dict):
        m3_ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
        m3_namespace = str(
            m3_ontology.get("publish_namespace") or m3_ontology.get("namespace") or ""
        ).strip()

    try:
        for name in all_classes:
            if source_ids_by_class:
                source_ids = source_ids_by_class.get(name) or set()
                source_truncated = bool(collect_meta.get("truncated"))
            else:
                source_ids, source_truncated = staged_object_ids_for_class(run_id, name, limit=limit)
            if sink is not None:
                try:
                    target_ids = await sink.fetch_object_ids(safe_identifier(name), limit=limit)
                except Exception as exc:  # noqa: BLE001
                    target_ids = set()
                    # 不静默吞：把真实原因带出来（曾被 NameError 掩盖成「读取失败」）。
                    target_reason = target_reason or f"读取目标表 {name} 现有行失败：{exc}"
            elif target_kind in {"m3", "onn"}:
                # 一次连接跑完全部对象类：每个类各自建连会让一次明细计算产生
                # 「类数 × (连接检查 + 查询 + 关闭)」的往返，20 个类就是 60+ 次 HTTP。
                try:
                    if m3_transport is None and not m3_transport_failed:
                        try:
                            m3_transport = await M3Transport.connect(target or {})
                        except Exception as exc:  # noqa: BLE001
                            m3_transport_failed = True
                            target_reason = target_reason or f"无法连接 M3 目标读取现有对象：{exc}"
                    if m3_transport is not None:
                        target_ids = await m3_synced_object_ids(
                            project_id,
                            (target or {}).get("id"),
                            name,
                            limit=limit,
                            namespace=m3_namespace,
                            transport=m3_transport,
                        )
                    else:
                        target_ids = set()
                except Exception as exc:  # noqa: BLE001
                    target_ids = set()
                    target_reason = target_reason or f"读取 M3 目标 {name} 现有对象失败：{exc}"
            else:
                target_ids = set()
            # 两侧 id 必须走 M3 规范 RID 归一后再比较：源侧可能是历史 PascalCase 前缀
            # （{ns}_InspectionBatch:E00001），M3 存的是技术键 nickname（{ns}_inspection_batch:E00001）。
            # 不归一 → 同一行同时算成"新增"和"删除"；自己 lower() → 多词类名照样对不上。
            compare_source, compare_target = source_ids, target_ids
            if target_kind in {"m3", "onn"}:
                compare_source = normalize_m3_object_ids(
                    source_ids, namespace=m3_namespace, class_name=name
                )
                compare_target = normalize_m3_object_ids(
                    target_ids, namespace=m3_namespace, class_name=name
                )
            diff = row_impact_diff(compare_source, compare_target, incremental=incremental)
            delete_rows: int | None = diff["delete_rows"]
            truncated_any = truncated_any or source_truncated
            totals["insert"] += diff["insert_rows"]
            totals["update"] += diff["update_rows"]
            if delete_rows is not None:
                totals["delete"] += delete_rows
            classes.append({
                "class_name": name,
                "source_rows": len(source_ids),
                "target_rows": len(target_ids),
                "delete_rows": delete_rows,
                "truncated": source_truncated,
                **diff,
            })
            if detail_class and name == detail_class:
                # 只对指定类生成明细，且在同一个类内分页，内存只留这一页。
                kinds = [
                    ("insert", compare_source - compare_target),
                    ("update", compare_source & compare_target),
                ]
                if delete_rows is not None:
                    kinds.append(("delete", compare_target - compare_source))
                ordered: list[tuple[str, str]] = []
                for kind, ids in kinds:
                    for object_id in sorted(ids):
                        ordered.append((kind, object_id))
                detail_total = len(ordered)
                start = max(0, int(offset))
                page = ordered[start:start + max(1, int(page_size))]
                detail_rows = [
                    {"class_name": name, "object_id": object_id, "kind": kind}
                    for kind, object_id in page
                ]
                del ordered
            del source_ids, target_ids
    finally:
        if sink is not None:
            try:
                await sink.close_connection()
            except Exception:  # noqa: BLE001
                pass
        if m3_transport is not None:
            try:
                await m3_transport.close()
            except Exception:  # noqa: BLE001
                pass

    return {
        "available": True,
        "source_run_id": run_id,
        "source_run_created_at": run_created_at,
        **collect_meta,
        "delete_mode": delete_mode,
        "scope_type": scope_type,
        "incremental": incremental,
        # 源侧变更窗口（水位、变更集每表增删改、删除边界）与同步策略同一口径。
        "source_change": change_window,
        "class_count": len(classes),
        "truncated": truncated_any,
        "target_unavailable_reason": target_reason,
        "totals": totals,
        "classes": classes,
        "detail_class": detail_class or None,
        "detail_total": detail_total if detail_class else None,
        "offset": max(0, int(offset)),
        "page_size": max(1, int(page_size)),
        "details": detail_rows,
        "notes": [
            "源侧 = 平台保留的最近一次同步暂存行（与实际写入目标的行同源，不重读源数据）。"
            if not incremental
            else "源侧 = 只读试算整条管线收集到的变更集内行（与实际写入目标的行同源，不写目标、不重读源）。",
            "目标侧 = 目标库当前对象行（SQL 目标直查目标表；M3 取平台已同步状态表）。",
            (
                "「删除」是目标有、本次源没有的行；删除策略为 "
                + ("block（不删除）" if delete_mode == "block" else delete_mode)
                + " 时不会真正删除。"
                if not incremental
                else "增量范围下「目标有、变更集没有」的行**不是删除**，只是本轮没被变更集覆盖，"
                "删除数只能取变更集里真实捕获到的 delete 事件（见上方变更集口径），因此这里不给出删除数。"
            ),
            *(["达到单类行数上限，该类结果被截断，数字仅供下限参考。"] if truncated_any else []),
            *([target_reason] if target_reason else []),
            "明细只在指定对象类内分页返回（不把全部类的明细放进一次响应）。",
        ],
    }


def structure_change_impact(plan: dict[str, Any] | None) -> dict[str, Any]:
    """从发布计划的本体变更推导"数据侧还需不需要写"。

    结构变更分两类，数据侧影响完全不同：
    - **只增不减**（新增对象/新增属性/类型变更/新增关系）：涉及的对象类必须重写，
      否则目标端新列永远是 NULL、新关系没有边；
    - **只减不增**（删除对象/属性/关系）：被删的东西由结构收敛清理，
      其余对象的结构与数据都没变 → **数据侧不需要写任何行**。

    返回 ``readable`` 用来区分"读了确实没有需要写的数据"与"读不到变更信息"
    （后者必须退回按用户选择全量写，绝不能因为读不到就当成不需要写）。
    """
    ontology = (plan or {}).get("ontology") if isinstance((plan or {}).get("ontology"), dict) else {}
    changes = ontology.get("structure_changes")
    if not isinstance(changes, dict):
        return {"readable": False, "has_changes": False, "requires_data_write": True, "reason": ""}

    def bucket(name: str) -> list[Any]:
        value = changes.get(name)
        return [item for item in value] if isinstance(value, list) else []

    additive = (
        bucket("object_added")
        + bucket("attribute_added")
        + bucket("attribute_type_changed")
        + bucket("relationship_added")
        + bucket("relationship_renamed")
        + bucket("object_renamed")
    )
    reductive = bucket("object_removed") + bucket("attribute_removed") + bucket("relationship_removed")
    has_changes = bool(additive or reductive)
    if not has_changes:
        # 结构没变不代表数据没变（映射规则可能改过），不能据此跳过数据。
        return {
            "readable": True,
            "has_changes": False,
            "requires_data_write": True,
            "affected_classes": set(),
            "reason": "本次没有结构性本体变更，无法据此收窄数据范围。",
        }

    # 受影响类 = 必须重写的类：新增对象、新增/改类型属性，以及新关系的两端
    # （新关系要有边/关联行，端点对象必须在本次范围内）。删除与重命名不影响数据
    # （删除由结构收敛清理；重命名保留数据，RENAME 即可）。
    affected: set[str] = set()
    for name in ("object_added", "attribute_added", "attribute_type_changed", "object_renamed"):
        for item in bucket(name):
            if isinstance(item, dict):
                key = str(item.get("entity_key") or item.get("class_name") or "").strip()
                if key:
                    affected.add(key)
    for name in ("relationship_added", "relationship_renamed"):
        for item in bucket(name):
            if not isinstance(item, dict):
                continue
            for key in ("from_class", "to_class", "source_class", "target_class"):
                value = str(item.get(key) or "").strip()
                if value:
                    affected.add(value)

    requires = bool(additive)
    return {
        "readable": True,
        "has_changes": True,
        "requires_data_write": requires,
        "affected_classes": affected if requires else set(),
        "reason": (
            ""
            if requires
            else "本次结构变更全部是删除：被删的对象/属性/关系由结构收敛清理，"
            "其余对象的结构与数据都没有变化，因此数据步骤不需要写入任何行。"
        ),
    }


_DATA_CARRYING_SCOPES = frozenset({
    "full", "incremental", "full_incremental", "republish",
    "object_data", "relation_data", "data",
})


def batch_can_cover_namespace(batch_created_at: Any, namespace_created_at: Any) -> bool:
    """该发布批次是否**可能**写入过该命名空间（比对创建时间先后）。

    发布批次按 target 记账，不带命名空间信息；而命名空间可以被蓝绿流程换成新的。
    一个创建时间**早于**命名空间的批次不可能写过它。任一时间缺失时返回 ``False``：
    宁可判定"没有此前同步"（退回全量写），也不凭猜测收窄范围把数据漏掉。
    ``created_at`` 由同一生成器产出（同格式同偏移），可直接按字符串比较。
    """
    batch = str(batch_created_at or "").strip()
    namespace = str(namespace_created_at or "").strip()
    if not batch or not namespace:
        return False
    return batch >= namespace


def onn_target_has_prior_sync(
    project_id: int,
    target_id: int | None,
    *,
    namespace_id: int | None = None,
) -> bool:
    """Only a completed data delivery to the selected physical location establishes a baseline."""
    target = get_target_detail(project_id, target_id) if target_id else None
    if not target:
        return False
    with db_conn() as conn:
        rows = conn.execute("""select namespace_id,namespace_name,scope_config,target_summary from release_batches
            where project_id=? and status='completed' and scope_type=any(?)
            and (?::bigint is null or namespace_id=?) order by id desc""",
            (project_id, list(_DATA_CARRYING_SCOPES), namespace_id, namespace_id)).fetchall()
    return any(_batch_matches_target(row_to_dict(row), target, namespace_id) for row in rows)


def _batch_matches_target(record, target, namespace_id):
    from app.targets.destination import frozen_location_matches
    if namespace_id is not None and record.get("namespace_id") != namespace_id:
        return False
    scope = record.get("scope_config") or {}
    if scope.get("write_data") is False:
        return False
    name = record.get("namespace_name") or scope.get("namespace")
    if target.get("target_type") in {"onn", "m3"} and not (name or namespace_id):
        return False
    return frozen_location_matches(record.get("target_summary"), target, name)


def onn_target_synced_version(
    project_id: int,
    target_id: int | None,
    *,
    target_kind: str = "",
    plan_id: str | None = None,
    release_candidate_id: int | None = None,
    namespace_id: int | None = None,
) -> bool:
    """目标端是否已经**同步过本次这个版本**（同一个发布计划/候选）。

    用途：阻断"纯删除型结构变更 → 数据侧不用写"的收窄。收窄的前提是"目标端已经处于上一版状态，
    本次只是删东西"，而**重复同步同一个版本**时这个前提不成立——相对目标端并没有新的结构变更，
    继续按结构变更收窄就永远不重写对象数据（真机缺口 2026-09-20 项目 226：同一版本反复同步一直是
    `skip_data`，目标端真发生数据漂移也点不动）。

    判据（任一命中即"已同步过本次版本"）：
    1. **ONN 运行**：completed 且同目标，`summary.publication_plan_id` 等于本次计划 id，并且
       该次运行真的执行过结构步骤（M3/ONN 看 `ontology`，数据库目标看 `data`）——真机 226 的
       第二次同步就是"纯删除 → data 步被剔除"，只有运行记录能证明这个版本已经交代过；
    2. **发布批次**：终态批次（completed/failed/cancelled，失败/取消也算交代过，重试写数据是安全方向）
       的目标清单含本次目标，且 `plan_id`（或 `scope_config.release_candidate_id`）与本次一致。

    读不到证据返回 False（保守：保持原有收窄行为，不放宽）。
    """

    if not target_id:
        return False
    current_target = get_target_detail(project_id, target_id)
    if not current_target:
        return False
    wanted = int(target_id)
    wanted_plan = str(plan_id or "").strip()
    wanted_candidate = str(release_candidate_id).strip() if release_candidate_id else ""
    if not wanted_plan and not wanted_candidate:
        return False
    kind = str(target_kind or "").strip().lower()
    structure_step = "data" if is_database_target_type(kind) else "ontology"
    try:
        with db_conn() as conn:
            run_rows = conn.execute(
                """
                select id, target_id, namespace_id, status, selected_steps, summary
                from onn_sync_runs
                where project_id=? and status='completed'
                order by id desc
                limit 20
                """,
                (int(project_id),),
            ).fetchall()
            batch_rows = conn.execute(
                """
                select id, status, plan_id, scope_config, target_summary, namespace_id, namespace_name, created_at
                from release_batches
                where project_id=? and status in ('completed','failed','cancelled')
                order by id desc
                limit 50
                """,
                (int(project_id),),
            ).fetchall()
            namespace_created_at: str | None = None
            if namespace_id:
                namespace_row = conn.execute(
                    "select created_at from namespaces where id=? and project_id=?",
                    (int(namespace_id), int(project_id)),
                ).fetchone()
                namespace_created_at = (
                    str(row_to_dict(namespace_row).get("created_at") or "")
                    if namespace_row
                    else ""
                )
    except Exception:  # noqa: BLE001
        return False

    if wanted_plan:
        for row in run_rows:
            record = row_to_dict(row)
            if _safe_int(record.get("target_id"), default=0) != wanted:
                continue
            if namespace_id is not None and _safe_int(record.get("namespace_id"), default=0) not in (0, int(namespace_id)):
                continue
            summary = record.get("summary")
            if isinstance(summary, str):
                try:
                    summary = json.loads(summary)
                except (TypeError, ValueError):
                    summary = {}
            if not isinstance(summary, dict) or summary.get("destination_fingerprint") != public_target_dict(current_target).get("destination_fingerprint"):
                continue
            if str(summary.get("publication_plan_id") or "").strip() != wanted_plan:
                continue
            steps = record.get("selected_steps")
            if isinstance(steps, str):
                try:
                    steps = json.loads(steps)
                except (TypeError, ValueError):
                    steps = []
            if not isinstance(steps, list) or structure_step not in [str(item) for item in steps]:
                continue
            return True

    for row in batch_rows:
        record = row_to_dict(row)
        if not _batch_matches_target(record, current_target, namespace_id):
            continue
        summary = record.get("target_summary")
        if isinstance(summary, str):
            try:
                summary = json.loads(summary)
            except (TypeError, ValueError):
                summary = []
        if not isinstance(summary, list):
            continue
        if not any(
            isinstance(item, dict) and _safe_int(item.get("id")) == wanted for item in summary
        ):
            continue
        matched = False
        if wanted_plan and str(record.get("plan_id") or "").strip() == wanted_plan:
            matched = True
        if not matched and wanted_candidate:
            scope_config = record.get("scope_config")
            if isinstance(scope_config, str):
                try:
                    scope_config = json.loads(scope_config)
                except (TypeError, ValueError):
                    scope_config = {}
            if isinstance(scope_config, dict):
                matched = str(scope_config.get("release_candidate_id") or "").strip() == wanted_candidate
        if not matched:
            continue
        return True
    return False


def _target_has_pending_structure_removal(
    *,
    target_kind: str,
    m3_diff: dict[str, Any] | None,
    sql_convergence: dict[str, Any] | None,
) -> bool | None:
    """目标端是否**还留着本次要删的结构**（即"纯删除型收窄"的前提是否成立）。

    - ``True``：目标端确实有待删除的类/属性/关系 → 收窄（不写数据）成立；
    - ``False``：目标端结构已与本次本体一致（要删的都没了）→ 收窄前提不成立，
      重复同步必须照常写数据，否则目标端数据漂移永远修不回来（真机 2026-09-20 项目 226）；
    - ``None``：读不到目标结构 → 维持原有判定，不额外放宽。
    """

    kind = str(target_kind or "").strip().lower()
    if kind in {"m3", "onn"}:
        if not isinstance(m3_diff, dict) or not m3_diff:
            return None
        classes = m3_diff.get("classes") if isinstance(m3_diff.get("classes"), dict) else {}
        relations = m3_diff.get("relations") if isinstance(m3_diff.get("relations"), dict) else {}
        if classes.get("removed") or relations.get("removed"):
            return True
        for entry in (classes.get("modified") or []):
            if isinstance(entry, dict) and entry.get("removed_fields"):
                return True
        return False
    if is_database_target_type(kind):
        if not isinstance(sql_convergence, dict) or not sql_convergence:
            return None
        if sql_convergence.get("drop_tables") or sql_convergence.get("drop_columns"):
            return True
        return False
    return None


def resolve_data_scope_narrowing(
    *,
    project_id: int,
    target_kind: str,
    target_id: int | None,
    plan: dict[str, Any] | None,
    selected_classes: list[str] | None = None,
    available_classes: list[str] | None = None,
    incremental_scope: bool = False,
    namespace_id: int | None = None,
    plan_id: str | None = None,
    release_candidate_id: int | None = None,
    target_has_pending_structure_removal: bool | None = None,
) -> dict[str, Any]:
    """决定本次数据步骤能收窄到什么程度。

    两种收窄，都只对 ONN/M3 目标生效（数据库目标的结构收敛是**在数据批次里**发生的，
    sink 的 ``_ensure_schema``/``_reconcile_schema``，跳过或收窄数据等于跳过结构收敛）：

    - ``skip_data``：结构变更全部是删除 → 数据侧一行都不用写，整步剔除；
    - ``effective_classes``：有新增/改类型时，只写**受影响的类**（新增属性的那个类），
      其余类结构与数据都没变，不必重写。

    两者都必须有"目标端此前已同步过"的证据：目标为空时收窄会把用户要的数据整体漏掉。
    ``effective_classes`` 为 ``None`` 表示不收窄（沿用用户选择）。
    """
    decision = {
        "skip_data": False,
        "effective_classes": None,
        "applied": False,
        "reason": "",
        "affected_classes": [],
        "structure_only": False,
    }
    if incremental_scope:
        # 增量变更集**已经定义了写入范围**：此时任何结构收窄都会把它挡掉——真实缺陷：
        # 已批准的变更行（如某表 1 行更新）会被"结构全是删除 → 不写数据"静默跳过。
        # 结构收敛仍照常发生（M3 在 ontology 步骤、数据库目标在数据批次内部）。
        decision["reason"] = "本次按增量变更集写入，不做基于结构变更的范围收窄。"
        return decision
    target = str(target_kind or "").strip().lower()
    if target not in {"m3", "onn"} and not is_database_target_type(target):
        return decision
    # 目标端已同步过本次这个版本 → 相对目标端没有新的结构变更，收窄会把"重复同步修漂移"也挡掉：
    # 此时按所选对象正常写入（宁可多写不可漏写）。
    if onn_target_synced_version(
        project_id,
        target_id,
        target_kind=target,
        plan_id=plan_id,
        release_candidate_id=release_candidate_id,
        namespace_id=namespace_id,
    ):
        decision["reason"] = (
            "目标端已同步过本次这个版本：相对目标端没有新的结构变更，不按结构变更收窄数据范围；"
            "本次按所选对象正常写入，以便修复目标端可能的数据漂移。"
        )
        return decision
    impact = structure_change_impact(plan)
    if not impact["readable"] or not impact["has_changes"]:
        return decision
    if not onn_target_has_prior_sync(project_id, target_id, namespace_id=namespace_id):
        decision["reason"] = (
            "目标端（或当前命名空间）没有此前的同步记录，无法确认未受影响的类已写入，"
            "仍需按所选对象全量写入。"
        )
        return decision

    if not impact["requires_data_write"]:
        if target_has_pending_structure_removal is False:
            # 本次要删的结构在目标端已经不存在了（目标端结构与本次本体一致）→ "纯删除可以跳过数据"
            # 的前提不成立：这次多半是**重复同步同一个版本**，必须照常写数据才能修复目标端漂移。
            decision["reason"] = (
                "目标端结构已经与本次本体一致（本次要删的对象/属性/关系在目标端已不存在）："
                "不再按结构变更收窄数据范围，本次按所选对象正常写入。"
            )
            return decision
        if target in {"m3", "onn"}:
            # M3：结构收敛在独立的 ontology 步骤里，数据步骤可以整步剔除。
            decision.update({"skip_data": True, "applied": True, "reason": impact["reason"]})
            return decision
        # 数据库目标：结构收敛**发生在数据批次内部**（sink.open → _ensure_schema/
        # _reconcile_schema），剔除数据步骤等于跳过结构收敛。因此保留数据步骤，
        # 但让它一行都不写（write_data=False），只跑结构收敛。
        decision.update({
            "structure_only": True,
            "applied": True,
            "reason": impact["reason"],
            "reason_code": "structure_only",
        })
        return decision

    all_classes = [str(name).strip() for name in (available_classes or []) if str(name).strip()]
    affected = set(impact["affected_classes"])
    user_set = set(str(name).strip() for name in (selected_classes or []) if str(name).strip())
    # 空选择 = 全部（与 SyncClassScopeSelector / normalize_onn_data_scope 同语义）。
    in_scope = all_classes if not user_set else [name for name in all_classes if name in user_set]
    effective = [name for name in in_scope if name in affected]
    if not effective:
        # 受影响的类不在用户选择范围内：按用户选择照常执行，不做收窄（宁可多写不可漏写）。
        return decision
    if len(effective) >= len(in_scope):
        return decision
    decision.update({
        "effective_classes": effective,
        "applied": True,
        "affected_classes": [name for name in all_classes if name in affected],
        "reason": (
            f"本次只有 {len(effective)} 个对象类受结构变更影响（{'、'.join(effective)}），"
            "其余对象的结构与数据都没有变化，因此只写这些类。"
        ),
    })
    return decision


def build_onn_api_source_dispatch_blockers(
    publication_plan: dict[str, Any],
    *,
    selected_classes: list[str] | None = None,
) -> list[dict[str, Any]]:
    """API 类型数据源不能混进通用 ReleaseBatch/一键同步（设计边界，2026-10-21 真机）。

    API 源同步走 `api_source_sync` 独立通道：平台生成不可变 dispatch（dispatch_key/
    checkpoint/window）后由 data-sync 批次消费；通用发布计划不带 dispatch 契约，
    执行到来源读取器才报 `missing its immutable dispatch contract`。
    这里在预检阶段就给出可执行阻断，避免用户点了同步后只看到一句话失败。
    """

    release_scope = (
        publication_plan.get("release_scope")
        if isinstance(publication_plan.get("release_scope"), dict)
        else {}
    )
    if (
        str(release_scope.get("api_source_dispatch_key") or "").strip()
        and isinstance(release_scope.get("api_source_sync"), dict)
    ):
        return []
    api_tables = sorted({
        str(scan.get("table_name") or scan.get("scan_id") or "").strip()
        for scan in (publication_plan.get("sources") or [])
        if isinstance(scan, dict) and str(scan.get("storage") or "").strip().lower() == "api_source"
        and str(scan.get("table_name") or scan.get("scan_id") or "").strip()
    })
    if not api_tables:
        return []
    # 只把**本次范围实际选中的** API 对象算进来：混合项目里用户取消 API 对象、
    # 只同步 Excel/DB 对象时不能误阻断（真机项目 599：Excel-only 必须能跑）。
    scope_config = (
        release_scope.get("scope_config")
        if isinstance(release_scope.get("scope_config"), dict)
        else {}
    )
    selected = {
        str(item or "").strip().lower()
        for item in (
            (selected_classes if selected_classes is not None else None)
            or release_scope.get("selected_classes")
            or scope_config.get("selected_classes")
            or []
        )
        if str(item or "").strip()
    }
    ontology = publication_plan.get("ontology") if isinstance(publication_plan.get("ontology"), dict) else {}
    api_classes: set[str] = set()
    for item in ontology.get("classes") or []:
        if not isinstance(item, dict):
            continue
        class_name = str(item.get("class_name") or item.get("entity_key") or "").strip()
        identity = item.get("identity_rule") if isinstance(item.get("identity_rule"), dict) else {}
        primary_table = str(identity.get("primary_source_table") or "").strip()
        table_refs = {
            str(ref.get("table_name") or "").strip()
            for ref in (item.get("source_refs") or [])
            if isinstance(ref, dict)
        }
        if primary_table in api_tables or table_refs & set(api_tables):
            api_classes.add(class_name.lower())
    if selected and not (selected & api_classes):
        return []
    if not selected:
        # 自动排除 API/纯语义对象后什么都不剩：这时才需要阻断，且要说清「换选对象」或
        # 「去数据源的同步策略发起 API 同步」，不是去治理待办。
        return [{
            "code": "api_source_requires_dispatch_channel",
            "stage": "onn_sync_preflight",
            "severity": "blocker",
            "symbol": "api_source_dispatch_required",
            "message": (
                "本次范围排除 API 数据源对象（走独立派发通道）与纯语义对象后，没有可同步的数据对象。"
                "请至少选择一个 Excel/数据库对象，或到对应数据源的「同步策略」发起 API 同步。"
            ),
            "retryable": False,
            "skippable": False,
        }]
    shown_tables = api_tables
    shown = "、".join(shown_tables[:5]) + ("等" if len(shown_tables) > 5 else "")
    return [{
        "code": "api_source_requires_dispatch_channel",
        "stage": "onn_sync_preflight",
        "severity": "blocker",
        "symbol": "api_source_dispatch_required",
        "message": (
            f"本次同步范围包含 API 类型数据源（{shown}）。API 源同步走独立不可变派发通道，"
            "不能混在 ReleaseBatch/一键同步里执行；请到数据源的「同步策略」发起 API 同步，"
            "或暂时从本次范围中取消这些 API 对象后重试。"
        ),
        "retryable": False,
        "skippable": False,
    }]


def enrich_preflight_blocker_detail(detail: Any) -> dict[str, Any]:
    """Expose actionable recovery steps for blockers returned by the host service.

    The host publication-plan builder already returns a precise ``reason`` and
    ``next_action`` for every blocker.  Historically the 409 was forwarded as-is,
    leaving ``next_required_actions`` empty and forcing the UI to show only a
    generic "sync precondition" label.
    """
    payload = dict(detail) if isinstance(detail, dict) else {"message": str(detail or "")}
    actions = [
        str(item).strip()
        for item in (payload.get("next_required_actions") or [])
        if str(item or "").strip()
    ]
    for blocker in payload.get("blockers") or []:
        if not isinstance(blocker, dict):
            continue
        action = str(
            blocker.get("next_action")
            or blocker.get("recommendation")
            or (blocker.get("details") or {}).get("recommended_action")
            or ""
        ).strip()
        if action and action not in actions:
            actions.append(action)
    if actions:
        payload["next_required_actions"] = actions
    return payload


async def prepare_onn_sync_preflight(
    project_id: int,
    payload: OnnSyncRunPayload,
    request: Request,
    *,
    enforce_no_active_run: bool = True,
    read_only_estimate: bool = False,
    allow_unresolved_identity_conflict_choice: bool = False,
    require_m3_target: bool | None = None,
    scope_type: str | None = None,
    scope_config: dict[str, Any] | None = None,
    enforce_native_approval: bool = True,
) -> dict[str, Any]:
    steps = normalize_onn_sync_steps(payload.steps)
    if payload.run_mode == "one_click":
        # 完整同步的三类语义步骤固定存在，独立于是否安装 DAG 插件。
        steps = normalize_onn_sync_steps(list(set(steps) | {"jsonrule", "term", "knowledge"}))
    resolved_namespace_id, namespace = resolve_onn_sync_namespace(
        project_id,
        payload.namespace_id,
        steps,
    )
    if enforce_no_active_run:
        with db_conn() as conn:
            active_run = active_onn_sync_run_row(conn, project_id, int(resolved_namespace_id))
        if active_run:
            raise_active_onn_sync_run_conflict(active_run)

    selected_step_set = set(steps)
    # 通用发布预检（数据库目标等）不解析 M3/SmartQA 目标：目标由批次自身配置决定。
    skip_target_resolution = require_m3_target is False
    requires_m3_target = (
        False
        if skip_target_resolution
        else bool(selected_step_set.intersection({"namespace", "ontology", "data"}))
    )
    requires_smartqa_target = (
        False
        if skip_target_resolution
        else bool(selected_step_set.intersection({"jsonrule", "term", "knowledge"}))
    )
    resolved_target_id: int | None = None
    if not skip_target_resolution:
        if requires_m3_target:
            resolved_target_id = resolve_onn_sync_target_id(
                project_id,
                resolved_namespace_id,
                payload.target_id,
            )
        if requires_m3_target and not resolved_target_id:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "missing_onn_target",
                    "stage": "onn_sync_preflight",
                    "message": "当前项目没有可用的同步目标，请先完成目标配置。",
                    "retryable": False,
                },
            )
        if resolved_target_id:
            if project_id == settings.GEWU_NATIVE_PROJECT_ID and (
                get_target_detail(project_id, resolved_target_id) or {}
            ).get("target_type") == "platform" and (selected_step_set != {"data"} or not payload.release_candidate_id):
                raise HTTPException(409, "原生同步只能单选实例数据及已发布的候选版本")
            assert_structure_steps_target_compatible(
                project_id,
                int(resolved_target_id),
                selected_step_set,
            )
            # 目标尚未通过连接测试时，先执行连接测试并固化 last_test_status，
            # 保证随后构建的 publication plan 能按 ready 评估该目标资格，
            # 避免数据同步步骤才被 release_target_not_ready（not_evaluated）兜底阻断。
            if requires_m3_target:
                if read_only_estimate:
                    target = get_target_detail(project_id, int(resolved_target_id)) or {}
                    if str(target.get("last_test_status") or "").lower() != "success":
                        raise HTTPException(status_code=409, detail={"code": "target_connection_unverified",
                            "message": "请在数据同步中测试所选目标的连接，成功后可读取正式工作量。"})
                else:
                    await ensure_target_connection_verified(project_id, int(resolved_target_id))
        if requires_smartqa_target:
            smartqa_target_id = resolve_onn_smartqa_target_id(project_id, payload.target_id)
            if not requires_m3_target:
                resolved_target_id = smartqa_target_id

    # 「本次变更」预览的状态：目标类型决定结构收敛用哪套口径。
    preflight_target = (
        get_target_detail(project_id, int(resolved_target_id))
        if resolved_target_id
        else None
    )
    preflight_target_kind = str((preflight_target or {}).get("target_type") or "").strip().lower()
    m3_ontology_diff: dict[str, Any] | None = None

    publication_plan: dict[str, Any] = {}
    plugin_context: dict[str, Any] = {}
    requires_publication_plan = onn_sync_steps_require_publication_plan(steps)
    if requires_publication_plan:
        # 通用预检可传入与发布批次一致的 scope 参数；缺省沿用 ONN 一键同步约定。
        resolved_scope_type = scope_type if scope_type is not None else "full"
        scope_config = {
            "include_related_classes": payload.include_related_classes,
            **(scope_config if isinstance(scope_config, dict) else {}),
            "namespace": str(namespace["name"]).strip(),
        }
        # 用户选择本体版本：显式传入发布候选 id，主服务据此生成冻结版本计划。
        if payload.release_candidate_id:
            scope_config["release_candidate_id"] = int(payload.release_candidate_id)
            # 显式选择版本即视为用户确认按所选版本同步（允许 superseded 历史版本）。
            scope_config["user_selected_release_candidate"] = True
        try:
            plugin_context = await hydrate_runtime_context(
                request,
                project_id,
                scope_type=resolved_scope_type,
                scope_config=scope_config,
                runtime_mode="execution" if preflight_target_kind == "platform" else onn_sync_plan_runtime_mode(steps),
                strict=True,
            )
        except HTTPException as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail=enrich_preflight_blocker_detail(exc.detail),
            ) from exc
        try:
            publication_plan = require_nonempty_publication_plan(
                publication_plan_from_runtime_context(plugin_context or {}),
                stage="onn_sync_preflight",
                require_published_candidate=True,
            )
            if preflight_target_kind == "platform":
                if (resolved_scope_type != "full" or publication_plan.get("release_candidate_id") != payload.release_candidate_id
                        or publication_plan.get("release_candidate_status") != "published"
                        or publication_plan.get("release_quality_status") != "passed"
                        or publication_plan.get("lineage_binding") or payload.execution_tuning):
                    raise HTTPException(409, "原生目标仅支持通过校验的正式版本与全量手动执行")
                publication_plan = bind_publication_plan_targets(publication_plan, [preflight_target])
                require_target_ready(publication_plan, publication_target_key(preflight_target))
                if enforce_native_approval:
                    from .targets.base import PipelineRunContext
                    from .targets.plugins.platform.sink import NativeSink, NativeWriteError
                    try:
                        checker = NativeSink(preflight_target, native_session=(request.headers.get("authorization"),
                                             lambda: get_target_detail(project_id, resolved_target_id)))
                        await checker.preflight(PipelineRunContext("preflight", project_id, None,
                            publication_plan["plan_id"], publication_plan["plan_checksum"], publication_plan))
                    except NativeWriteError as exc:
                        raise HTTPException(409, detail={"code": "native_scope_not_approved", "message": str(exc),
                            "retryable": False, "plan_checksum": publication_plan["plan_checksum"]}) from exc
            # ontomap 使用已发布本体生成语义配置，重建校验只适用于结构或数据写入目标。
            if preflight_target and selected_step_set.intersection({"namespace", "ontology", "data"}):
                destination_scope = {"selected_classes": payload.selected_classes, "class_row_limits": payload.class_row_limits,
                                     "include_related_classes": payload.include_related_classes,
                                     "write_data": "data" in selected_step_set, "issue_handling": payload.issue_handling}
                skips = scoped_plan_quality(publication_plan, destination_scope,
                                            materializes_data=destination_scope["write_data"])["skip_scope"]
                key, _ = await preflight_destination(project_id, publication_plan, preflight_target,
                                                     destination_scope, skips, namespace=namespace.get("name"))
                if key and selected_step_set.intersection({"term", "knowledge", "jsonrule"}):
                    raise ValueError("全量重建请先同步对象和关系；外部知识和规则引用需单独切换。")
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "invalid_publication_plan",
                    "stage": "onn_sync_preflight",
                    "message": str(exc),
                    "retryable": True,
                },
            ) from exc
        ensure_publication_plan_namespace_consistency(
            publication_plan,
            namespace.get("name"),
            stage="onn_sync_preflight",
        )
        require_nonempty_publication_plan(
            publication_plan,
            stage="onn_sync_preflight",
        )
        # 治理待办里**已忽略**的问题（平台标 `waived_by_governance_ignore`）：按"跳过并留痕"
        # 处理，写回 payload 让预检、运行记录、执行器三处同口径拿到。真机缺陷（2026-09-21 ⑮）：
        # 忽略"对象缺身份规则"后预检放过，但数据步骤直接硬失败 → 整条运行挂掉、什么都没同步到。
        _waived_handling = {
            str(item.get("code") or "").strip(): "skip"
            for item in _waived_governance_issues_from_plan(publication_plan)
            if issue_skip_level(str(item.get("code") or "").strip())
        }
        if _waived_handling:
            payload.issue_handling = {
                **_waived_handling,
                **dict(payload.issue_handling or {}),
            }
        requested_scope = {"selected_classes": payload.selected_classes, "include_related_classes": payload.include_related_classes,
                           "issue_handling": payload.issue_handling}
        quality_resolution = scoped_plan_quality(publication_plan, requested_scope,
            materializes_data="data" in selected_step_set, identity_conflict_policy=payload.identity_conflict_policy)
        if quality_resolution["hard_blocking_issues"]:
            require_resolved_plan_quality(quality_resolution, "onn_sync_preflight")
        if (
            quality_resolution["requires_identity_conflict_choice"]
            and not allow_unresolved_identity_conflict_choice
        ):
            require_resolved_plan_quality(quality_resolution, "onn_sync_preflight")
        # 通用发布预检（数据库目标）跳过 M3 远端结构对比与旧关系清理提示。
        # 数据库目标的结构差异由 build_sql_target_change_preview 负责；这里再调
        # build_ontology_diff 会把 SQL 目标当成 M3 去读 /mxobject/schema，直接 502
        # （2026-10-19 回归：PostgreSQL 目标预检 m3_schema_read_failed）。
        if (
            not skip_target_resolution
            and preflight_target_kind in {"m3", "onn"}
            and selected_step_set.intersection({"ontology", "data"})
        ):
            ontology_diff = await build_ontology_diff(
                project_id,
                resolved_namespace_id,
                publication_plan,
                target_id=resolved_target_id,
            )
            # 只有 M3 目标的 ontology_diff 才是「目标端真实结构差异」；
            # 数据库目标的远端读法完全不同（由 SQL convergence preview 负责），
            # 这里算出来的会退化成「全部新增」，不能拿去当变更预览。
            if preflight_target_kind in {"m3", "onn"}:
                m3_ontology_diff = ontology_diff
            obsolete_relationship_names = sorted({
                name
                for item in ontology_diff.get("relations", {}).get("removed", [])
                if isinstance(item, dict)
                for name in [m3_relation_class_name(
                    item.get("name")
                    or item.get("edge_name")
                    or item.get("relation_name")
                )]
                if name
            })
            if obsolete_relationship_names:
                quality_resolution["warnings"] = [
                    *list(quality_resolution.get("warnings") or []),
                    {
                        "code": "remote_obsolete_relationships",
                        "severity": "warning",
                        "message": (
                            f"目标命名空间中有 {len(obsolete_relationship_names)} 个已不在当前本体的旧关系类型；"
                            "本次结构同步会移除它们，避免旧模型继续残留。"
                        ),
                        "target_type": "relationship",
                        "details": {
                            "relationship_names": obsolete_relationship_names,
                            "context_lines": [
                                "将移除：" + "、".join(obsolete_relationship_names),
                            ],
                            "recommended_action": "无需手动处理；结构同步会先清理这些旧关系类型，再发布当前本体。",
                        },
                    },
                ]
            raise_m3_schema_type_mismatches(
                namespace=str(namespace["name"]).strip(),
                mismatches=flatten_m3_schema_type_mismatches(ontology_diff),
                stage="onn_sync_preflight",
            )
    else:
        quality_resolution = {
            "ready": True,
            "identity_conflict_policy": payload.identity_conflict_policy,
            "requires_identity_conflict_choice": False,
            "identity_conflict_filter": {},
            "blocking_issues": [],
            "warnings": [],
            "next_required_actions": [],
            "execution_skips": [],
            "skip_scope": {},
        }

    # 结构变更全部是删除且目标端此前已同步过 → 数据步骤没有要写的内容，整步剔除
    # （被删的对象/属性/关系由结构收敛清理）。判定必须发生在 steps 返回之前，
    # 否则预检展示的步骤与建 run 时固化的步骤会不一致。
    # 「本次变更」预览所需的**目标结构**只读比对（M3 远端结构 / SQL 目标库结构）。
    # 必须在数据范围收窄判定之前算出来：收窄的前提是"目标端还留着本次要删的结构"，
    # 而这个前提只能靠这次比对回答（真机 2026-09-20 项目 226：重复同步同一版本时该前提已不成立，
    # 继续按纯删除收窄就永远不写数据）。任一层读不到都降级成"不可得 + 原因"，不阻断预检。
    sql_convergence: dict[str, Any] | None = None
    target_row_counts: dict[str, int] = {}
    target_preview_reason = ""
    if not publication_plan:
        target_preview_reason = "本次预检没有可用的发布计划，无法比对目标结构"
    elif is_database_target_type(preflight_target_kind):
        sql_convergence, target_row_counts, target_preview_reason = (
            await build_sql_target_change_preview(preflight_target, publication_plan)
        )
    elif preflight_target_kind in {"m3", "onn"}:
        if m3_ontology_diff is None:
            try:
                m3_ontology_diff = await build_ontology_diff(
                    project_id,
                    resolved_namespace_id,
                    publication_plan,
                    target_id=resolved_target_id,
                )
            except Exception as exc:  # noqa: BLE001
                target_preview_reason = f"读取目标 M3 结构失败：{exc}"
    else:
        target_preview_reason = "未解析到可用于结构比对的同步目标"

    data_scope_decision = resolve_data_scope_narrowing(
        project_id=project_id,
        target_kind=preflight_target_kind,
        target_id=resolved_target_id,
        namespace_id=resolved_namespace_id,
        plan=publication_plan,
        selected_classes=payload.selected_classes,
        incremental_scope=str(scope_type or "").strip().lower() == "incremental",
        # 「目标端是否已同步过这个版本」的判据：计划 id（随批次 pin）优先，候选 id 兜底。
        plan_id=str(publication_plan.get("plan_id") or ""),
        release_candidate_id=(
            _safe_int(publication_plan.get("release_candidate_id"), default=0)
            or _safe_int(
                (publication_plan.get("ontology") or {}).get("release_candidate_id")
                if isinstance(publication_plan.get("ontology"), dict)
                else None,
                default=0,
            )
            or None
        ),
        # 纯删除型收窄的前提：目标端确实还留着本次要删的结构。远端结构对比读不到时传 None（维持原判）。
        target_has_pending_structure_removal=_target_has_pending_structure_removal(
            target_kind=preflight_target_kind,
            m3_diff=m3_ontology_diff,
            sql_convergence=sql_convergence,
        ),
        available_classes=[
            str(item.get("class_name") or item.get("entity_key") or "").strip()
            for item in (
                (publication_plan.get("ontology") or {}).get("classes") or []
            )
            if isinstance(item, dict)
        ],
    )
    if ("data" in selected_step_set and scope_type == "full"
            and (publication_plan.get("ontology") or {}).get("identity_rebuild_namespace")):
        # A structural diff must not narrow a requested full rebuild to just the changed class.
        data_scope_decision.update(skip_data=False, structure_only=False, applied=False,
                                   effective_classes=payload.selected_classes, affected_classes=[],
                                   reason="按已接受的身份规则全量重建", reason_code="identity_full_rebuild")
    if data_scope_decision.get("skip_data") and "data" in steps:
        steps = [step for step in steps if step != "data"]
        selected_step_set = set(steps)

    data_scope: dict[str, Any] = {"available": False, "classes": []}
    if "data" in selected_step_set and requires_publication_plan:
        data_scope = build_onn_data_scope(
            publication_plan,
            data_scope_decision.get("effective_classes")
            if data_scope_decision.get("effective_classes") is not None
            else payload.selected_classes,
            payload.class_row_limits,
            include_related_classes=(scope_config or {}).get("include_related_classes") is not False,
            issue_skip_scope=quality_resolution.get('skip_scope'),
        )
    merged_warnings = publication_preflight_warnings(
        publication_plan,
        quality_resolution,
        data_scope=data_scope if "data" in selected_step_set else None,
        include_related_classes=(scope_config or {}).get("include_related_classes") is not False,
    )
    if 'data' in selected_step_set and not data_scope.get('effective_selected_classes'):
        merged_warnings.append({
            'code': 'no_executable_data_scope', 'severity': 'info',
            'message': '当前版本及所选范围没有可写入的对象实例。关系定义与语义内容可按需单独发布。',
        })
    excluded_api_classes = list(data_scope.get("excluded_api_classes") or [])
    if excluded_api_classes and not data_scope.get("api_dispatch_scope"):
        shown_api = "、".join(excluded_api_classes[:5])
        if len(excluded_api_classes) > 5:
            shown_api += "等"
        merged_warnings.append({
            "code": "api_source_dispatch_excluded",
            "severity": "warning",
            "message": (
                f"{len(excluded_api_classes)} 个 API 数据源对象（{shown_api}）走独立派发通道，"
                "本次不参与一键同步；如需同步请到对应数据源的「同步策略」发起。"
            ),
        })
    ontology_block = (
        publication_plan.get("ontology")
        if isinstance(publication_plan.get("ontology"), dict)
        else {}
    )

    # 「本次变更」预览：本体变更（计划内）+ 目标结构收敛（只读 diff）+ 数据行影响。
    # 目标结构比对已在数据范围收窄判定之前完成（见上方 build_sql_target_change_preview /
    # build_ontology_diff），这里直接复用，不重复读远端。
    preflight_target_config = (
        preflight_target.get("config")
        if isinstance((preflight_target or {}).get("config"), dict)
        else {}
    )
    preflight_execution_policy = (
        preflight_target_config.get("sync_execution_policy")
        if isinstance(preflight_target_config.get("sync_execution_policy"), dict)
        else {}
    )
    change_preview = build_change_preview(
        publication_plan=publication_plan,
        data_scope=data_scope,
        target_kind=preflight_target_kind,
        m3_diff=m3_ontology_diff,
        sql_convergence=sql_convergence,
        target_row_counts=target_row_counts,
        target_reason=target_preview_reason,
        delete_mode=str(preflight_execution_policy.get("delete_mode") or "block").strip().lower(),
        # 目标 DDL 策略决定「删表/删列/改类型」到底会不会执行；不传进预览就会出现
        # "页面列了动作、实际不执行"的误导（review 是默认值）。
        ddl_mode=str(preflight_execution_policy.get("ddl_mode") or "review").strip().lower(),
        scope_type=str(
            (publication_plan.get("release_scope") or {}).get("scope_type") or "full"
        ).strip().lower(),
        data_scope_decision=data_scope_decision,
        target_is_database=is_database_target_type(preflight_target_kind),
    )

    # 自动排除 API 源对象后，只有「排除后什么都不剩」才需要准确阻断；
    # 其余情况给 warning（不引导治理待办），本次只同步剩余对象。
    effective_for_dispatch = list(data_scope.get("effective_selected_classes") or [])
    api_source_blockers = build_onn_api_source_dispatch_blockers(
        publication_plan,
        selected_classes=[
            *effective_for_dispatch,
            *list(data_scope.get("auto_included_classes") or []),
        ],
    ) if "data" in selected_step_set else []
    return {
        "steps": steps,
        "namespace_id": resolved_namespace_id,
        "namespace_name": namespace.get("name"),
        "target_id": resolved_target_id,
        # 本次预检依据的发布计划 id：与运行/批次记录里的 publication_plan_id 对齐，
        # 便于核对"目标端是否已同步过这个版本"（收窄判定用同一把尺子）。
        "publication_plan_id": publication_plan.get("plan_id"),
        # 数据步骤是否因"结构变更全是删除"而整体跳过（含原因，供界面如实说明）。
        "data_scope_decision": data_scope_decision,
        # 用户可选本体版本：本次预检实际使用的发布候选与版本号。
        "release_candidate_id": publication_plan.get("release_candidate_id")
        or ontology_block.get("release_candidate_id"),
        "ontology_version": publication_plan.get("ontology_version")
        or ontology_block.get("version")
        or ontology_block.get("ontology_version"),
        "release_candidate_status": publication_plan.get("release_candidate_status")
        or ontology_block.get("release_candidate_status"),
        "publish_namespace": (
            ontology_block.get("publish_namespace")
            if isinstance(publication_plan.get("ontology"), dict)
            else None
        ),
        "data_scope": data_scope,
        "mapping_work_estimate": estimate_mapping_work(
            publication_plan, data_scope, quality_resolution.get("skip_scope") or {},
            incremental=str(scope_type or "").lower() == "incremental",
            include_related=(scope_config or {}).get("include_related_classes") is not False,
        ) if "data" in selected_step_set else None,
        "quality_ready": bool(quality_resolution["ready"]),
        "requires_identity_conflict_choice": quality_resolution[
            "requires_identity_conflict_choice"
        ],
        "identity_conflict_policy": quality_resolution["identity_conflict_policy"],
        "identity_conflict_filter": quality_resolution["identity_conflict_filter"],
        # 公开阻断项附带「是否可跳过」标记，前端据此给出逐项跳过选择。
        "blockers": api_source_blockers + [
            {
                **item,
                "skippable": bool(issue_skip_level(item.get("code"))),
                "skip_level": issue_skip_level(item.get("code")),
            }
            for item in quality_resolution["blocking_issues"]
            if isinstance(item, dict)
        ],
        "warnings": merged_warnings,
        "next_required_actions": quality_resolution["next_required_actions"],
        # 用户选择跳过的问题项与折叠后的管线跳过范围（兼容精简桩实现）。
        "execution_skips": list(quality_resolution.get("execution_skips") or []),
        "skip_scope": quality_resolution.get("skip_scope") or {},
        # 本次变更预览（本体变更 / 目标结构收敛 / 数据行影响）。
        "change_preview": change_preview,
        "publication_plan": publication_plan,
        "frozen_resources": deepcopy((plugin_context or {}).get("resources") or {}),
    }


def update_onn_sync_step(
    step_id: int,
    *,
    status: str,
    progress_percent: int,
    summary: dict[str, Any] | None = None,
    result_payload: dict[str, Any] | None = None,
    error_message: str | None = None,
) -> None:
    assert_onn_lease(db_conn)
    ts = now_iso()
    completed_at = ts if status in {"completed", "partially_completed", "failed", "skipped"} else None
    with db_conn() as conn:
        conn.execute(
            """
            update onn_sync_run_steps
            set status=?, progress_percent=?, summary=?, result_payload=?, error_message=?,
                started_at=coalesce(started_at, ?), completed_at=coalesce(?, completed_at), updated_at=?
            where id=?
            """,
            (
                status,
                clamp_int(progress_percent),
                json.dumps(summary or {}, ensure_ascii=False),
                json.dumps(result_payload or {}, ensure_ascii=False),
                error_message,
                ts,
                completed_at,
                ts,
                step_id,
            ),
        )


def skip_following_onn_sync_steps_after_failure(
    *,
    run_id: int,
    failed_step_index: int,
    message: str,
) -> None:
    ts = now_iso()
    with db_conn() as conn:
        conn.execute(
            """
            update onn_sync_run_steps
            set status='skipped',
                progress_percent=0,
                summary=jsonb_set(
                    coalesce(nullif(summary, ''), '{}')::jsonb,
                    '{message}', to_jsonb(?::text), true
                )::text,
                error_message=coalesce(error_message, ?),
                completed_at=coalesce(completed_at, ?),
                updated_at=?
            where run_id=?
              and step_index>?
              and status='pending'
            """,
            (
                message,
                message,
                ts,
                ts,
                int(run_id),
                int(failed_step_index),
            ),
        )


def release_batch_progress_summary_for_onn(batch_id: int) -> dict[str, Any] | None:
    with db_conn() as conn:
        batch_row = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
        if not batch_row:
            return None
        task_rows = conn.execute("select * from release_tasks where batch_id=? order by id asc", (batch_id,)).fetchall()
        class_progress_rows = conn.execute(
            "select * from class_progress where release_batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
    batch = row_to_dict(batch_row)
    tasks = [row_to_dict(row) for row in task_rows]
    class_progresses = [row_to_dict(row) for row in class_progress_rows]
    class_progress_by_task: dict[int, list[dict[str, Any]]] = {}
    for item in class_progresses:
        task_id = _safe_int(item.get("release_task_id"), default=0)
        if task_id:
            class_progress_by_task.setdefault(task_id, []).append(item)

    task_progress_values: list[int] = []
    for task in tasks:
        task_progress_value = clamp_int(task.get("progress_percent"))
        progress_items = class_progress_by_task.get(_safe_int(task.get("id"), default=0), [])
        class_total = sum(max(0, _safe_int(item.get("total_rows"))) for item in progress_items)
        class_processed = sum(
            min(
                max(0, _safe_int(item.get("processed_rows"))),
                max(0, _safe_int(item.get("total_rows"))),
            )
            for item in progress_items
        )
        if class_total and str(task.get("status") or "").strip().lower() == "running":
            pipeline_write_progress = 75 + round(23 * class_processed / class_total)
            task_progress_value = max(task_progress_value, pipeline_write_progress)
        task_progress_values.append(task_progress_value)
    task_progress = round(sum(task_progress_values) / len(task_progress_values)) if task_progress_values else 0
    progress = clamp_int(batch.get("progress_percent") or task_progress)
    batch_status = str(batch.get("status") or "pending")
    if batch_status in {"completed", "failed"}:
        progress = 100
    elif batch_status == "running":
        progress = max(progress, 10 + int(task_progress * 0.85))

    records: dict[str, Any] = {}
    target_records: list[dict[str, Any]] = []
    ai_structuring: dict[str, Any] = {}
    quality_failure_count = 0
    quality_failures: list[dict[str, Any]] = []
    first_error = str(batch.get("error_message") or "").strip()
    for task in tasks:
        raw_runtime_summary = task.get("runtime_summary") or {}
        if isinstance(raw_runtime_summary, dict):
            runtime_summary = raw_runtime_summary
        else:
            try:
                runtime_summary = json.loads(str(raw_runtime_summary or "{}"))
            except Exception:
                runtime_summary = {}
        task_records = runtime_summary.get("records") if isinstance(runtime_summary, dict) else None
        if isinstance(task_records, dict):
            target_records.append(task_records)
            records = {**records, **task_records}
            quality_failure_count += _safe_int(
                task_records.get("failure_count")
                or task_records.get("failed_records")
                or task_records.get("failed")
            )
            quality_failures.extend(
                dict(item)
                for item in (task_records.get("failures") or [])
                if isinstance(item, dict)
            )
        task_ai_structuring = runtime_summary.get("ai_structuring") if isinstance(runtime_summary, dict) else None
        if isinstance(task_ai_structuring, dict):
            numeric_keys = {
                "rule_count",
                "step_count",
                "field_count",
                "inference_group_count",
                "total_rows",
                "processed_rows",
                "success_rows",
                "failed_rows",
                "max_concurrency",
                "chunk_size",
                "chunk_count",
            }
            text_keys = {"status", "execution_status"}
            merged_ai = dict(ai_structuring)
            for key in numeric_keys:
                if key in task_ai_structuring:
                    if key in {"total_rows", "processed_rows", "success_rows", "failed_rows"}:
                        merged_ai[key] = _safe_int(merged_ai.get(key)) + _safe_int(task_ai_structuring.get(key))
                    else:
                        merged_ai[key] = max(_safe_int(merged_ai.get(key)), _safe_int(task_ai_structuring.get(key)))
            for key in text_keys:
                value = str(task_ai_structuring.get(key) or "").strip()
                if value:
                    merged_ai[key] = value
            if isinstance(task_ai_structuring.get("model_audit"), list):
                merged_ai["model_audit"] = task_ai_structuring.get("model_audit")
            if "cache_hit_rate" in task_ai_structuring:
                merged_ai["cache_hit_rate"] = task_ai_structuring.get("cache_hit_rate")
            ai_structuring = merged_ai
        if not first_error and task.get("error_message"):
            first_error = str(task.get("error_message") or "")

    total = int(records.get("total") or 0)
    written = int(records.get("written") or 0)
    object_count_known = any("objects_written" in item or "object_written" in item for item in target_records)
    relation_count_known = any("relations_written" in item or "relation_written" in item for item in target_records)
    object_written = sum(int(item.get("objects_written", item.get("object_written")) or 0) for item in target_records)
    relation_written = sum(int(item.get("relations_written", item.get("relation_written")) or 0) for item in target_records)
    failed = int(records.get("failed") or 0)
    class_total = sum(max(0, _safe_int(item.get("total_rows"))) for item in class_progresses)
    class_processed = sum(
        min(
            max(0, _safe_int(item.get("processed_rows")) - _safe_int(item.get("failed_rows"))),
            max(0, _safe_int(item.get("total_rows"))),
        )
        for item in class_progresses
    )
    class_failed = sum(max(0, _safe_int(item.get("failed_rows"))) for item in class_progresses)
    if class_total and not total:
        total = class_total
    if object_count_known or relation_count_known:
        written = object_written + relation_written
    failed = max(failed, class_failed)
    ai_total = _safe_int(ai_structuring.get("total_rows")) if ai_structuring else 0
    ai_processed = _safe_int(ai_structuring.get("processed_rows")) if ai_structuring else 0
    if ai_total and not total:
        total = ai_total
    message = "对象/关系数据同步完成" if batch_status == "completed" else ("对象/关系数据同步失败" if batch_status == "failed" else "对象/关系数据同步中")
    if batch_status == "running" and class_total:
        message = f"正在写入对象/关系数据 {min(class_processed, class_total)}/{class_total}"
    if ai_structuring and batch_status == "running":
        if ai_total:
            message = f"AI结构化处理中 {min(ai_processed, ai_total)}/{ai_total}，随后写入对象/关系数据"
        else:
            message = "AI结构化处理中，随后写入对象/关系数据"
    summary = {
        "batch_id": int(batch.get("id") or batch_id),
        "batch_code": batch.get("batch_code"),
        "batch_status": batch_status,
        "status": "completed" if batch_status == "completed" else ("failed" if batch_status == "failed" else ("cancelled" if batch_status == "cancelled" else "running")),
        "progress_percent": progress,
        "task_progress_percent": task_progress,
        "task_count": len(tasks),
        "total": total,
        "written": written,
        "object_written": object_written if object_count_known else None,
        "relation_written": relation_written if relation_count_known else None,
        "failed": failed,
        "failed_records": max(failed, quality_failure_count),
        "failures": quality_failures[:200],
        "message": message,
        "error_message": first_error or None,
    }
    filters = [item.get("quality_filter") or {} for item in target_records]
    summary["quality_filter"] = {key: sum(int(report.get(key) or 0) for report in filters)
                                 for key in ("excluded_object_count", "excluded_relation_count")}
    outcomes = [str(item.get("write_outcome") or (item.get("failure") or {}).get("write_outcome") or "") for item in target_records]
    partial = any(item.get("partial_commit") or (item.get("failure") or {}).get("partial_commit") for item in target_records)
    partial = bool(partial or (batch_status in {"failed", "cancelled"} and object_written + relation_written > 0))
    outcome = "commit_unknown" if "commit_unknown" in outcomes else "partially_committed" if partial else next((value for value in outcomes if value), "")
    summary.update({
        "record_counts": {"objects_written": summary["object_written"], "relations_written": summary["relation_written"], "failure_count": max(failed, quality_failure_count)},
        "partial_commit": partial,
        "write_outcome": outcome or ("not_started" if batch_status in {"failed", "cancelled"} else batch_status),
        "counts_scope": "acknowledged_lower_bound" if outcome == "commit_unknown" else "confirmed",
    })
    if records.get("failure"):
        summary["failure"] = records["failure"]
    known_accounting = [failure_accounting_from_records(item) for item in target_records]
    for key in ("failed_row_count", "schema_operation_error_count", "source_issue_rows", "target_failed_rows"):
        if known_accounting and all(key in item for item in known_accounting):
            summary[key] = sum(item[key] for item in known_accounting)
            summary["record_counts"][key] = summary[key]
    if any("write_accounting_complete" in item for item in target_records):
        summary["write_accounting_complete"] = all(item.get("write_accounting_complete", True) for item in target_records)
    if ai_structuring:
        summary["ai_structuring"] = ai_structuring
        summary["processed_rows"] = ai_processed
        summary["success_count"] = _safe_int(ai_structuring.get("success_rows"))
        summary["failed"] = max(failed, _safe_int(ai_structuring.get("failed_rows")))
    return summary


def release_batch_progress_payload_for_onn(batch_id: int) -> dict[str, Any]:
    """构造 ONN 数据步骤的进度明细载荷（对象表/关系/阶段/运行日志）。

    真机项目 56（2026-11-06）：运行详情已到 71%，但「对象表 / 关系 / 阶段 / 日志」
    全部是 0——因为进度同步只回写 step.summary，前端却只从 result_payload 读取
    class_progresses/progress_stages/recent_activity。这里把批次进度整理成前端契约，
    由进度同步写入 step.result_payload，运行中和结束后都能看到明细。
    """
    with db_conn() as conn:
        batch_row = conn.execute(
            "select * from release_batches where id=?",
            (batch_id,),
        ).fetchone()
        if not batch_row:
            return {}
        task_rows = conn.execute(
            "select * from release_tasks where batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
        log_rows = conn.execute(
            "select id,batch_id,task_id,level,message,created_at "
            "from release_logs where batch_id=? order by id desc limit 20",
            (batch_id,),
        ).fetchall()
        progress_rows = conn.execute(
            "select * from class_progress where release_batch_id=? order by id asc",
            (batch_id,),
        ).fetchall()
    batch = public_release_batch_dict(batch_row)
    task_dicts = [row_to_dict(row) for row in task_rows]
    log_dicts = [public_release_log(row) for row in log_rows]
    projected = project_release_progress(batch, task_dicts, log_dicts)
    progress = [row_to_dict(row) for row in progress_rows]
    plan = load_publication_plan(batch_id)
    if plan.get("ontology") and progress:
        progress = enrich_class_progress(progress, plan)

    return {
        "batch_id": int(batch.get("id") or batch_id),
        "batch_status": batch.get("status"),
        "progress_percent": clamp_int(projected.get("progress_percent", batch.get("progress_percent"))),
        "class_progresses": progress,
        "progress_stage": projected.get("progress_stage") or {},
        "progress_stages": projected.get("progress_stages") or [],
        "recent_activity": projected.get("recent_activity") or [],
    }


def sync_onn_data_step_progress_from_release_batch(step_id: int, run_id: int, batch_id: int) -> None:
    summary = release_batch_progress_summary_for_onn(batch_id)
    if not summary:
        return
    progress_payload = release_batch_progress_payload_for_onn(batch_id)
    ts = now_iso()
    with db_conn() as conn:
        conn.execute(
            """
            update onn_sync_run_steps
            set status=?, progress_percent=?, summary=?, result_payload=?,
                error_message=?, updated_at=?
            where id=?
            """,
            (
                summary["status"],
                clamp_int(summary["progress_percent"]),
                json.dumps(summary, ensure_ascii=False),
                json.dumps(progress_payload, ensure_ascii=False),
                summary.get("error_message"),
                ts,
                step_id,
            ),
        )
    refresh_onn_sync_run_status(run_id)


async def execute_release_batch_with_onn_progress(
    project_id: int,
    batch_id: int,
    *,
    step_id: int | None = None,
    run_id: int | None = None,
    auth_header: str | None = None,
    main_api_base: str | None = None,
) -> Any:
    if not step_id or not run_id:
        return await execute_release_batch_guarded(
            project_id,
            batch_id,
            auth_header=auth_header,
            main_api_base=main_api_base,
        )
    task = asyncio.create_task(
        asyncio.to_thread(
            execute_release_batch_guarded_in_worker_thread,
            project_id,
            batch_id,
            auth_header=auth_header,
            main_api_base=main_api_base,
        )
    )
    try:
        while not task.done():
            sync_onn_data_step_progress_from_release_batch(step_id, run_id, batch_id)
            await asyncio.sleep(0.5)
        result = await task
        sync_onn_data_step_progress_from_release_batch(step_id, run_id, batch_id)
        return result
    finally:
        if not task.done():
            task.cancel()




def refresh_onn_sync_run_status(run_id: int) -> dict[str, Any]:
    # 取消保护：用户已取消本次运行，后台任务的进度刷新不得把 cancelled 覆盖回 running。
    with db_conn() as conn:
        current_row = conn.execute("select * from onn_sync_runs where id=?", (run_id,)).fetchone()
    if current_row and str(current_row["status"] or "").strip().lower() == "cancelled":
        return onn_sync_run_public(current_row, list_onn_sync_run_steps(run_id))
    steps = list_onn_sync_run_steps(run_id)
    first_error = ""
    for step in steps:
        candidate_error = str(step.get("error_message") or "").strip()
        if candidate_error:
            first_error = candidate_error
            break
    if steps:
        progress = round(sum(clamp_int(step.get("progress_percent")) for step in steps) / len(steps))
        statuses = {str(step.get("status") or "") for step in steps}
        terminal_statuses = {"completed", "partially_completed", "skipped"}
        if "failed" in statuses:
            status = "failed"
        elif statuses <= {"completed", "skipped"}:
            status = "completed"
            progress = 100
        elif "running" in statuses:
            status = "running"
        elif statuses <= terminal_statuses and "partially_completed" in statuses:
            status = "partially_completed"
            progress = 100
        else:
            status = "pending"
    else:
        progress = 0
        status = "pending"
    ts = now_iso()
    completed_at = ts if status in {"completed", "partially_completed", "failed"} else None
    with db_conn() as conn:
        conn.execute(
            """
            update onn_sync_runs
            set status=?, progress_percent=?, error_message=?,
                completed_at=coalesce(?, completed_at), updated_at=?
            where id=?
            """,
            (status, progress, first_error or None, completed_at, ts, run_id),
        )
        row = conn.execute("select * from onn_sync_runs where id=?", (run_id,)).fetchone()
    return onn_sync_run_public(row, steps) if row else {}


async def execute_onn_sync_step(
    project_id: int,
    step_key: str,
    payload: OnnSyncRunPayload,
    *,
    step_id: int | None = None,
    run_id: int | None = None,
    publication_plan: dict[str, Any] | None = None,
    release_scope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    namespace_id = default_namespace_id_for_project(project_id, payload.namespace_id)
    if step_key == "namespace":
        if not namespace_id:
            raise HTTPException(status_code=400, detail="未找到可同步的命名空间，请先创建命名空间")
        response = await sync_namespace_to_m3(namespace_id)
        return response.data if isinstance(response, BaseResponse) else response
    if step_key == "ontology":
        return await execute_ontology_structure_sync(
            project_id,
            namespace_id,
            payload.target_id,
            publication_plan=publication_plan,
            # 结构发布逐条执行可能十几分钟：把步骤/运行 id 传下去才能回写进度。
            step_id=step_id,
            run_id=run_id,
        )
    if step_key == "data":
        namespace = get_namespace_row(project_id, namespace_id) if namespace_id else None
        # 类级收窄结果随 run 固化：恢复执行时也必须只写同一批类，否则会出现
        # 「预检说只写 1 个类、执行写了全部」。
        scoped_classes = (release_scope or {}).get("selected_classes")
        data_scope = normalize_onn_data_scope(
            scoped_classes if isinstance(scoped_classes, list) else payload.selected_classes,
            payload.class_row_limits,
        )
        batch_payload = ReleaseBatchPayload(
            name="一键数据同步",
            source_type="data_sync",
            # 数据范围取自建 run 时固化的决定：有可用变更集时只写变更集覆盖到的行，
            # 否则按全量写入所选对象（未变更的行也会按主键幂等 upsert 一遍）。
            scope_type=str((release_scope or {}).get("scope_type") or "full"),
            scope_config={
                **dict((release_scope or {}).get("scope_config") or {}),
                # 结构收敛专用批次：一行都不写（管线里 write_data=False → 空 enabled_classes）。
                **(
                    {"write_data": False}
                    if (release_scope or {}).get("write_data") is False
                    else {}
                ),
                "namespace": namespace.get("name") if namespace else infer_project_namespace_name(project_id),
                "identity_conflict_policy": payload.identity_conflict_policy,
                "selected_classes": data_scope["selected_classes"],
                "include_related_classes": payload.include_related_classes,
                "class_row_limits": data_scope["class_row_limits"],
                # 用户逐问题处理决定：运行期按同一决定跳过受影响对象/关系/属性。
                "issue_handling": dict(payload.issue_handling or {}),
                # 用户选择本体版本：随批次作用域保存，保证运行期重水合计划与预检一致。
                **(
                    {
                        "release_candidate_id": int(payload.release_candidate_id),
                        "user_selected_release_candidate": True,
                    }
                    if payload.release_candidate_id
                    else {}
                ),
            },
            target_ids=[payload.target_id] if payload.target_id else [],
            namespace_id=namespace_id,
        )
        # 重启后复用原步骤绑定的批次及检查点，避免重新创建全量批次。
        batch = None
        if step_id:
            with db_conn() as conn:
                previous = conn.execute("select summary from onn_sync_run_steps where id=? and project_id=?",
                                        (step_id, project_id)).fetchone()
            summary = _decode_json_object(previous["summary"]) if previous else {}
            previous_id = int(summary.get("batch_id") or 0)
            if previous_id:
                batch = {"id": previous_id}
        if batch is None:
            created = await create_release(project_id, batch_payload)
            batch = unwrap_base_response(created)
            pin_publication_plan(int(batch["id"]), publication_plan or {})
        result = await execute_release_batch_with_onn_progress(
            project_id,
            int(batch["id"]),
            step_id=step_id,
            run_id=run_id,
            auth_header=payload.auth_header,
            main_api_base=infer_main_backend_api_base(payload.runtime_context_url),
        )
        result_payload = unwrap_base_response(result)
        skipped_ddl = collect_release_batch_skipped_ddl(int(batch["id"]))
        if str((result_payload or {}).get("status") or "") == "completed":
            detail = await get_release(project_id, int(batch["id"]))
            detail = unwrap_base_response(detail)
            if isinstance(detail, dict):
                # 步骤载荷即批次详情：把"未执行的破坏性 DDL"抬到顶层，
                # 运行级汇总（collect_onn_sync_skipped_ddl）据此透出。
                detail["skipped_ddl"] = skipped_ddl
            return detail
        return {
            **(result_payload or {}),
            **(release_batch_progress_summary_for_onn(int(batch["id"])) or {}),
            "batch_id": int(batch["id"]),
            "skipped_ddl": skipped_ddl,
        }
    if step_key == "jsonrule":
        smartqa_target_id = resolve_onn_smartqa_target_id(project_id, payload.target_id)
        target = await resolve_smartqa_target_for_sync(
            project_id,
            smartqa_target_id,
            auth_header=payload.auth_header,
            runtime_context_url=payload.runtime_context_url,
        )
        # ontomap 口径按目标类型二选一，必须整份一致：
        # - 数据库目标（MySQL/PostgreSQL…）：物理表口径，与「直连 ontomap」页
        #   手动推送共用 build_relational_jsonrule_preview_from_plan，否则同一问数
        #   命名空间会被两种口径互相覆盖；
        # - ONN/M3：M3 专属的图谱口径（build_smartqa_jsonrule_preview）。
        jsonrule_format = resolve_onn_jsonrule_format(
            project_id,
            payload.target_id,
            payload.jsonrule_format,
        )
        if jsonrule_format == "passthrough":
            preview = build_relational_jsonrule_preview_from_plan(
                project_id,
                namespace_id,
                publication_plan,
            )
        else:
            preview = build_smartqa_jsonrule_preview(
                project_id,
                namespace_id,
                smartqa_target_id,
                require_target=True,
                publication_plan=publication_plan,
            )
        smartqa_sync_result = await sync_jsonrule_to_smartqa(target, preview["jsonrule"])
        smartqa_response = smartqa_sync_result["schema_response"]
        readback_report = smartqa_sync_result.get("readback_report")
        data_permission_report = smartqa_sync_result["data_permission_report"]
        version_binding = {
            key: publication_plan.get(key)
            for key in ("plan_id", "plan_checksum", "ontology_id", "semantic_revision_id", "mapping_bundle_id")
            if publication_plan.get(key) is not None
        }
        batch = record_jsonrule_sync_result(
            project_id=project_id,
            namespace=preview["namespace"],
            target=target,
            jsonrule=preview["jsonrule"],
            summary=preview["summary"],
            smartqa_response=smartqa_response,
            data_permission_report=data_permission_report,
            readback_report=readback_report,
            version_binding=version_binding,
            jsonrule_format=preview.get("jsonrule_format", "standard"),
        )
        return {
            "status": "partially_completed" if int((data_permission_report.get("counts") or {}).get("fail") or 0) else "completed",
            "namespace": preview["namespace"],
            "summary": preview["summary"],
            "batch_id": batch.get("id"),
            "smartqa_response": smartqa_response,
            "readback_report": readback_report,
            "data_permission_report": data_permission_report,
        }
    if step_key in {"term", "knowledge"}:
        smartqa_target_id = resolve_onn_smartqa_target_id(project_id, payload.target_id)
        target = await resolve_smartqa_target_for_sync(
            project_id,
            smartqa_target_id,
            auth_header=payload.auth_header,
            runtime_context_url=payload.runtime_context_url,
        )
        return await publish_semantics_to_smartqa(
            project_id=project_id,
            asset_type=semantic_step_asset_type(step_key),
            asset_ids=[],
            target_id=smartqa_target_id,
            auth_header=str(payload.auth_header or ""),
            context_url=payload.runtime_context_url,
            target_override=target,
            local_assets=((get_plugin_context_payload(project_id) or {}).get("resources") or {})
                .get("semantic_snapshot", {}).get("assets"),
        )
    raise HTTPException(status_code=400, detail=f"未知 ONN 同步步骤：{step_key}")


def onn_sync_run_is_cancelled(run_id: int) -> bool:
    """读取一键同步运行的取消状态，供步骤循环在执行前判断是否停止。"""
    with db_conn() as conn:
        row = conn.execute(
            "select status from onn_sync_runs where id=?",
            (run_id,),
        ).fetchone()
    return bool(row and str(row["status"] or "").strip().lower() == "cancelled")


async def execute_onn_sync_run(project_id: int, run_id: int, payload: OnnSyncRunPayload) -> dict[str, Any]:
    ts = now_iso()
    with db_conn() as conn:
        conn.execute(
            "update onn_sync_runs set status='running', started_at=coalesce(started_at, ?), updated_at=? where id=?",
            (ts, ts, run_id),
        )
        step_rows = conn.execute(
            "select * from onn_sync_run_steps where run_id=? order by step_index asc",
            (run_id,),
        ).fetchall()
        run_row = conn.execute(
            "select summary from onn_sync_runs where project_id=? and id=?",
            (project_id, run_id),
        ).fetchone()
    run_summary = row_to_dict(run_row).get("summary") if run_row else {}
    expected_plan_id = str((run_summary or {}).get("publication_plan_id") or "").strip()
    expected_plan_checksum = str((run_summary or {}).get("publication_plan_checksum") or "").strip()
    selected_step_keys = [str(row_to_dict(row).get("step_key") or "") for row in step_rows]
    # 数据范围取自建 run 时固化的决定：增量与全量装配出的计划 checksum 不同，
    # 执行阶段必须复用同一 scope，否则下面的校验和比对会直接 409。
    run_release_scope = await load_onn_sync_run_release_scope(project_id, int(run_id))
    publication_plan: dict[str, Any] = {}
    if onn_sync_steps_require_publication_plan(selected_step_keys):
        namespace = get_namespace_row(project_id, payload.namespace_id)
        scope_config = {
            **dict(run_release_scope.get("scope_config") or {}),
            "namespace": str((namespace or {}).get("name") or "").strip(),
        }
        if payload.release_candidate_id:
            # 与预检保持一致：用户显式选择的本体版本随执行上下文回传主服务。
            scope_config["release_candidate_id"] = int(payload.release_candidate_id)
            scope_config["user_selected_release_candidate"] = True
        if payload.runtime_context_url:
            context = await hydrate_runtime_context_url(
                project_id,
                payload.runtime_context_url,
                auth_header=payload.auth_header,
                scope_type=str(run_release_scope.get("scope_type") or "full"),
                scope_config=scope_config,
                runtime_mode=onn_sync_plan_runtime_mode(selected_step_keys),
                strict=True,
            )
        else:
            context = get_plugin_context_payload(project_id)
        try:
            publication_plan = require_nonempty_publication_plan(
                publication_plan_from_runtime_context(context or {}),
                stage="onn_run_execution",
                require_published_candidate=True,
            )
        except (TypeError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "onn_run_publication_plan_unavailable",
                    "stage": "onn_run_execution",
                    "message": f"一键同步运行缺少有效 publication_plan：{exc}",
                    "retryable": True,
                },
            ) from exc
        if expected_plan_id and publication_plan.get("plan_id") != expected_plan_id:
            raise HTTPException(status_code=409, detail="运行时 publication_plan 已发生变化，请重新发起同步")
        if expected_plan_checksum and publication_plan.get("plan_checksum") != expected_plan_checksum:
            raise HTTPException(status_code=409, detail="运行时 publication_plan 校验和不一致，请重新发起同步")
    for row in step_rows:
        step = row_to_dict(row)
        # 重启恢复只继续未提交步骤，不重复推送已经完成的语义与数据。
        if step.get("status") in {"completed", "skipped"}:
            continue
        # 取消检测：用户已取消本次一键同步，停止执行后续步骤。
        if onn_sync_run_is_cancelled(run_id):
            break
        try:
            update_onn_sync_step(step["id"], status="running", progress_percent=10,
                summary={**_decode_json_object(step.get("summary")), "message": "正在执行"})
            refresh_onn_sync_run_status(run_id)
            result = await execute_onn_sync_step(
                project_id,
                step["step_key"],
                payload,
                step_id=int(step["id"]),
                run_id=run_id,
                publication_plan=publication_plan,
                release_scope=run_release_scope,
            )
            result_status = str((result or {}).get("status") or "completed").lower()
            if result_status not in {
                "completed",
                "success",
                "succeeded",
                "partially_completed",
                "completed_with_failures",
                "skipped",
            }:
                message = (result or {}).get("error_message") or "步骤执行未完成"
                update_onn_sync_step(
                    step["id"],
                    status="failed",
                    progress_percent=100,
                    summary={"message": message},
                    result_payload=result if isinstance(result, dict) else {"result": result},
                    error_message=str(message),
                )
                skip_following_onn_sync_steps_after_failure(
                    run_id=run_id,
                    failed_step_index=int(step.get("step_index") or 0),
                    message="前序步骤失败，后续步骤未执行。",
                )
                refresh_onn_sync_run_status(run_id)
                break
            step_status = (
                "skipped"
                if result_status == "skipped"
                else (
                    "partially_completed"
                    if result_status in {"partially_completed", "completed_with_failures"}
                    else "completed"
                )
            )
            result_summary = (result or {}).get("summary") if isinstance(result, dict) else None
            if isinstance(result_summary, dict):
                result_message = (
                    result_summary.get("message")
                    or result_summary.get("description")
                    or result_summary.get("summary")
                )
            else:
                result_message = str(result_summary or "").strip()
            update_onn_sync_step(
                step["id"],
                status=step_status,
                progress_percent=100,
                summary={
                    "message": result_message
                    or (
                        "部分完成"
                        if step_status == "partially_completed"
                        else ("已跳过" if step_status == "skipped" else "已完成")
                    )
                },
                result_payload=result if isinstance(result, dict) else {"result": result},
            )
            refresh_onn_sync_run_status(run_id)
        except Exception as exc:
            message = diagnostic_text(exc.detail) if isinstance(exc, HTTPException) else format_sync_exception(
                exc, context={"项目 ID": project_id, "运行 ID": run_id, "步骤": step.get("step_key")},
            )
            update_onn_sync_step(
                step["id"],
                status="failed",
                progress_percent=100,
                summary={"message": message},
                result_payload={},
                error_message=str(message),
            )
            skip_following_onn_sync_steps_after_failure(
                run_id=run_id,
                failed_step_index=int(step.get("step_index") or 0),
                message="前序步骤失败，后续步骤未执行。",
            )
            refresh_onn_sync_run_status(run_id)
            break
    return refresh_onn_sync_run_status(run_id)


async def run_onn_sync_background(project_id: int, run_id: int, payload: OnnSyncRunPayload) -> None:
    try:
        await execute_onn_sync_run(project_id, run_id, payload)
    except Exception as exc:
        assert_onn_lease(db_conn)
        ts = now_iso()
        with db_conn() as conn:
            conn.execute(
                """
                update onn_sync_runs
                set status='failed', progress_percent=100, error_message=?, completed_at=coalesce(completed_at, ?), updated_at=?
                where id=?
                """,
                (format_sync_exception(exc, context={"项目 ID": project_id, "运行 ID": run_id}), ts, ts, run_id),
            )


def schedule_onn_sync_run(project_id: int, run_id: int, payload: OnnSyncRunPayload,
                          *, connection=None, context: dict | None = None) -> None:
    # 兼容现有调用方，但不再依赖 API 进程的内存任务。
    context = context or get_plugin_context_payload(project_id)
    if not context:
        raise HTTPException(status_code=409, detail="缺少可冻结的血缘上下文")
    raw = payload.model_dump()
    auth = raw.pop("auth_header", None)
    raw["auth_header_encrypted"] = encrypt_runtime_secret(auth) if auth else None
    bundle = freeze_context(project_id, context)
    if connection is not None:
        enqueue_onn_job(connection, project_id, run_id, raw, bundle)
    else:
        with db_conn() as conn:
            enqueue_onn_job(conn, project_id, run_id, raw, bundle)


async def resolve_onn_sync_release_scope(
    project_id: int,
    request: Request,
    payload: OnnSyncRunPayload | None = None,
) -> dict[str, Any]:
    """向主服务解析本次一键同步的数据范围：有可用变更集则增量，否则全量。

    判定权在主服务（只有它知道哪个已批准的变更批次绑定在当前已发布版本上）。
    这里**只读**，解析失败一律退回全量并说明原因——绝不让范围解析失败把同步挡死，
    最坏情况等于改造前的行为。
    """
    fallback = {
        "available": False,
        "scope_type": "full",
        "scope_config": {},
        "reason": "未能从主服务解析增量范围，本次按全量执行。",
        "reason_code": "resolver_unavailable",
    }
    if payload and set(normalize_onn_sync_steps(payload.steps)) <= {"jsonrule", "term", "knowledge"}:
        return {**fallback, "reason": "本次仅发布问数语义。", "reason_code": "semantic_publication"}
    main_api_base = infer_main_backend_api_base(request.headers.get("x-plugin-runtime-context-url"))
    token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if payload and settings.DATA_SYNC_LINEAGE_EXECUTION:
        from .target_scope_baselines import target_read_window
        namespace_id = default_namespace_id_for_project(project_id, payload.namespace_id)
        namespace = get_namespace_row(project_id, namespace_id) if namespace_id else None
        target_id = resolve_onn_sync_target_id(project_id, namespace_id, payload.target_id) if namespace else None
        if not target_id:
            return {**fallback, "reason": "请选择同步命名空间和目标；首次同步按全量执行。"}
        target = get_target_detail(project_id, target_id)
        if not target:
            return fallback
        with db_conn() as conn:
            window = target_read_window(conn, project_id, namespace_id, [target], selected_classes=payload.selected_classes,
                                        include_related_classes=payload.include_related_classes)
        fallback["scope_config"] = {"target_source_window": window}
        if payload.sync_mode == "full":
            return {**fallback, "reason": "用户选择全量同步", "reason_code": "user_selected_full"}
        if any((payload.class_row_limits or {}).values()):
            return {**fallback, "reason": "按所选行数读取，限量范围不推进完整同步基线。"}
        if not window["scans"]:
            return {**fallback, "reason": "此目标还没有可用的已确认范围，本次按全量同步。", "reason_code": "no_certified_scope"}
        if not main_api_base or not token:
            return fallback
        try:
            async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
                response = await client.post(main_api_base + "/data-access/internal/syncable-data-batches/lineage",
                    json={"project_id": project_id, "namespace": namespace["name"], "target_source_window": window,
                          "release_candidate_id": payload.release_candidate_id},
                    headers={"X-Data-Sync-Token": token})
                response.raise_for_status()
                decision = response.json()["data"]
                decision["scope_config"] = {**decision["scope_config"], "target_source_window": window}
                return decision
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            logging.getLogger(__name__).exception("血缘增量范围解析失败 project=%s", project_id)
            return fallback
    if payload and payload.sync_mode == 'full':
        return {**fallback, 'reason': '用户选择全量同步', 'reason_code': 'user_selected_full'}
    if not main_api_base or not token:
        return fallback
    try:
        async with httpx.AsyncClient(
            timeout=30.0, verify=False, follow_redirects=False
        ) as client:
            response = await client.get(
                f"{main_api_base}/data-access/internal/syncable-data-batches",
                params={"project_id": int(project_id)},
                headers={"X-Data-Sync-Token": token},
            )
            body = response.json()
            if response.status_code >= 400 or body.get("success") is False:
                raise ValueError(str(body.get("detail") or body.get("message") or body))
            payload = body.get("data") if isinstance(body, Mapping) else body
    except Exception:
        logging.getLogger("data_sync_service").exception(
            "failed to resolve onn sync release scope for project=%s", project_id
        )
        return fallback
    if not isinstance(payload, Mapping):
        return fallback
    resolved = dict(payload)
    resolved.setdefault("scope_type", "full")
    resolved.setdefault("scope_config", {})
    return resolved


async def load_onn_sync_run_release_scope(
    project_id: int,
    run_id: int,
) -> dict[str, Any]:
    """读回建 run 时固化的数据范围：执行阶段必须与预检同 scope，否则计划校验和会对不上。"""
    with db_conn() as conn:
        row = conn.execute(
            "select summary from onn_sync_runs where project_id=? and id=?",
            (int(project_id), int(run_id)),
        ).fetchone()
    summary = row_to_dict(row).get("summary") if row else {}
    scope = (summary or {}).get("release_scope") if isinstance(summary, Mapping) else None
    if isinstance(scope, Mapping):
        return dict(scope)
    return {"scope_type": "full", "scope_config": {}, "reason_code": "run_scope_missing"}


def _existing_rebuild_target(project_id, source, generation):
    from app.targets.destination import physical_location
    proposed = {**source, "config": {**source["config"], "schema": generation}}
    with db_conn() as conn:
        rows = conn.execute("select * from publish_targets where project_id=? and target_type='postgresql' and is_active=1 order by id", (project_id,)).fetchall()
    for row in rows:
        target = runtime_target_dict(row)
        if (physical_location(target) == physical_location(proposed)
                and target.get("sync_execution_policy") == source.get("sync_execution_policy")):
            return target["id"]
    return None


def _initialization_scope(project_id, target, candidate_id, namespace_id):
    scope = {"release_candidate_id": candidate_id}
    if namespace_id is not None:
        row = get_namespace_row(project_id, namespace_id)
        if not row or (target["target_type"] in {"m3", "onn"} and row.get("target_id") != target["id"]):
            raise HTTPException(409, "命名空间未绑定到所选目标")
        scope["namespace"] = row["name"]
    else:
        row = get_namespace_row(project_id)
        if row:
            scope["namespace"] = row["name"]
    return scope


def _prepared_destination(project_id, source, space):
    """Resolve the registered rebuild destination without creating a target or schema."""
    from app.targets.destination import physical_location
    kind = source["target_type"]
    if kind in {"m3", "onn"}:
        row = get_namespace_row(project_id, namespace_name=space, target_id=source["id"])
        return (source["id"], row["id"]) if row else None
    if kind == "postgresql":
        registered = _existing_rebuild_target(project_id, source, space)
        return (registered, None) if registered else None
    field = "database" if kind == "mysql" else "schema"
    with db_conn() as conn:
        row = conn.execute("select * from publish_targets where project_id=? and target_key=? and is_active=1",
                           (project_id, f"{space}_{source['id']}")).fetchone()
    if not row:
        return None
    proposed = {**source, "config": {**source["config"], field: space},
                "auth_config": {**source["auth_config"], field: space}}
    effective = runtime_target_dict(row)
    return (effective["id"], None) if physical_location(proposed) == physical_location(effective) else None


@app.get('/api/v1/application/targets/{target_id}/rebuild-scope')
async def get_rebuild_target_scope(project_id: int, target_id: int, release_candidate_id: int, request: Request,
                                   namespace_id: int | None = None, resolve_initialized: bool = False):
    from app.targets.destination import physical_location

    target = get_target_detail(project_id, target_id)
    if not target or not target.get('is_active') or not is_data_release_target(target):
        raise HTTPException(422, detail={'code': 'rebuild_target_required', 'message': '请选择已启用的数据同步目标。'})
    scope = _initialization_scope(project_id, target, release_candidate_id, namespace_id)
    context = await hydrate_runtime_context(
        request, project_id, scope_type='full', scope_config=scope, runtime_mode='execution', strict=True,
    )
    plan = publication_plan_from_runtime_context(context or {}, require_published_candidate=True)
    from app.identity_rebuild import assess_destination, IsolatedTargetRequired, TargetInspectionUnavailable
    try:
        destination, admission = await assess_destination(db_conn, project_id, plan, target, {})
    except IsolatedTargetRequired as exc:
        if resolve_initialized:
            prepared = _prepared_destination(project_id, target, _isolated_space_name(target, exc.generation, exc.current_space))
            if prepared and prepared != (target_id, namespace_id):
                new_target_id, new_namespace_id = prepared
                verified = await get_rebuild_target_scope(project_id, new_target_id, release_candidate_id, request,
                                                          new_namespace_id or namespace_id)
                if verified.data["initialization_state"] == "initialized":
                    return BaseResponse(data={**verified.data, "source_target_id": target_id,
                                              "namespace_id": new_namespace_id or namespace_id})
        raise HTTPException(409, detail=_rebuild_action(exc, target, plan)) from exc
    except TargetInspectionUnavailable as exc:
        raise HTTPException(503, detail={"code":"target_catalog_unavailable","message":str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(409, detail={'code': 'rebuild_target_required', 'message': str(exc)}) from exc
    if not destination:
        raise HTTPException(409, detail={'code': 'rebuild_scope_missing', 'message': '发布版本没有隔离重建范围。'})
    require_batch_targets_ready(plan, [target])
    return BaseResponse(data={
        'target_id': target_id,
        'namespace': (physical_location(target, publication_namespace(plan)) or [None])[-2 if target["target_type"] in {"dm", "dameng"} else -1],
        'identity_generation': plan['ontology']['identity_rebuild_namespace'],
        'publish_namespace': publication_namespace(plan),
        'model_contract': (admission or {}).get('model_contract'),
        'initialization_state': (admission or {}).get("state"),
        'destination_fingerprint': destination.rsplit(':', 1)[-1],
    })


@app.post("/api/v1/application/targets/{target_id}/prepare-rebuild")
async def prepare_rebuild_target(project_id: int, target_id: int, release_candidate_id: int, request: Request,
                                 namespace_id: int | None = None):
    source = get_target_detail(project_id, target_id)
    if not source or not source.get('is_active'):
        raise HTTPException(422, detail={'code': 'rebuild_target_required', 'message': '请选择已启用的来源目标。'})
    kind = source["target_type"]
    if kind == "postgresql":
        result = await prepare_postgres_rebuild_target(project_id, target_id, release_candidate_id, request)
        return BaseResponse(data={**result.data, "namespace": result.data["schema"]})
    if kind not in {"mysql", "dm", "dameng", "onn", "m3"}:
        raise HTTPException(422, detail="目标不支持数据重建")
    scope = _initialization_scope(project_id, source, release_candidate_id, namespace_id)
    context = await hydrate_runtime_context(request, project_id, scope_type="full",
        scope_config=scope, runtime_mode="execution", strict=True)
    plan = publication_plan_from_runtime_context(context or {}, require_published_candidate=True)
    generation = (plan.get("ontology") or {}).get("identity_rebuild_namespace")
    if not generation or not re.fullmatch(r"dg_rebuild_[a-f0-9]{18}", generation):
        raise HTTPException(409, detail="此发布版本没有已批准的身份重建")
    from app.identity_rebuild import assess_destination, IsolatedTargetRequired
    try:
        await assess_destination(db_conn, project_id, plan, source, {})
    except IsolatedTargetRequired as exc:
        generation = _isolated_space_name(source, generation, exc.current_space)
    else:
        return BaseResponse(data={"target_id": target_id, "already_ready": True})

    if kind in {"m3", "onn"}:
        namespace = ensure_project_namespace(project_id, generation, target_id=target_id)
        return BaseResponse(data={"target_id": target_id, "namespace": generation, "namespace_id": namespace["id"]})

    from app.targets.destination import physical_location
    field = "database" if kind == "mysql" else "schema"
    config = {**source["config"], field: generation}
    auth = dict(source["auth_config"])
    if field in auth:
        auth[field] = generation
    proposed = {**source, "config": config, "auth_config": auth}
    if kind == "mysql":
        # The driver normally connects directly to the named database. Create the approved
        # empty database through the selected server before opening that connection.
        from app.targets.plugins.mysql.driver import mysql_connection_params
        def prepare_database():
            import pymysql
            from contextlib import closing
            with closing(pymysql.connect(**mysql_connection_params(source, include_database=False))) as conn, conn.cursor() as cur:
                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{generation}`")
        await asyncio.to_thread(prepare_database)
    await assess_destination(db_conn, project_id, plan, proposed, {})
    key = f"{generation}_{target_id}"
    with db_conn() as conn:
        old = conn.execute("select * from publish_targets where project_id=? and target_key=?", (project_id, key)).fetchone()
    if not old:
        try:
            result = await create_target(project_id, PublishTargetPayload(target_key=key,
                name=f"{source['name']} · 全量重建 {generation[-6:]}", target_type=kind, endpoint=source["endpoint"],
                auth_type=source["auth_type"], auth_config=auth, config=config, is_primary=False))
            new_id = result.data["id"]
        except HTTPException:
            with db_conn() as conn:
                old = conn.execute("select * from publish_targets where project_id=? and target_key=?", (project_id, key)).fetchone()
            if not old:
                raise
    if old:
        current = runtime_target_dict(old)
        if not current.get("is_active") or physical_location(current) != physical_location(proposed):
            raise HTTPException(409, detail="独立目标配置已经变化，请重新选择目标")
        new_id = current["id"]
    await ensure_target_connection_verified(project_id, new_id)
    return BaseResponse(data={"target_id": new_id, "namespace": generation})


async def prepare_postgres_rebuild_target(project_id: int, target_id: int, release_candidate_id: int, request: Request):
    # Recompute the frozen plan. The client cannot supply a schema or connection.
    source = get_target_detail(project_id, target_id)
    if not source or not source.get("is_active") or source.get("target_type") != "postgresql":
        raise HTTPException(status_code=400, detail="请选择有效的 PostgreSQL 来源目标。")
    try:
        await prepare_onn_sync_preflight(project_id, OnnSyncRunPayload(
            release_candidate_id=release_candidate_id, steps=["data"], run_mode="selected", target_id=target_id,
        ), request, scope_type="full")
    except HTTPException as exc:
        detail = exc.detail
        if (exc.status_code != 409 or not isinstance(detail, dict)
                or detail.get("code") != "postgresql_rebuild_target_required"
                or detail.get("release_candidate_id") != release_candidate_id or detail.get("target_id") != target_id):
            raise
        generation = detail["schema"]
    else:
        raise HTTPException(status_code=409, detail="此版本和目标已满足预检，请重新检查。")

    target = _existing_rebuild_target(project_id, source, generation)
    if target is None:
        try:
            result = await create_target(project_id, PublishTargetPayload(
                target_key=f"{generation}_{target_id}", name=f"{source['name']} · 全量重建 {generation[-6:]}",
                target_type="postgresql", endpoint=source["endpoint"], auth_type=source["auth_type"],
                auth_config=source["auth_config"], config={**source["config"], "schema": generation},
                is_primary=False,
            ))
            target = result.data["id"]
        except HTTPException:
            # Concurrent clicks can race the unique project/target key.
            target = _existing_rebuild_target(project_id, source, generation)
            if target is None:
                raise
    await ensure_target_connection_verified(project_id, target)
    return BaseResponse(data={"target_id": target, "schema": generation})


@app.post("/api/v1/application/onn-sync-runs/preflight")
async def preflight_onn_sync_run(project_id: int, payload: OnnSyncRunPayload, request: Request, read_only_estimate: bool = False):
    started_at = time.perf_counter()
    release_scope = await resolve_onn_sync_release_scope(project_id, request, payload)
    if payload.execution_tuning:
        release_scope['scope_config'] = {**dict(release_scope.get('scope_config') or {}),
            'execution_tuning': payload.execution_tuning.model_dump()}
    preflight = await prepare_onn_sync_preflight(
        project_id,
        payload,
        request,
        read_only_estimate=read_only_estimate,
        allow_unresolved_identity_conflict_choice=True,
        scope_type=str(release_scope.get("scope_type") or "full"),
        scope_config=dict(release_scope.get("scope_config") or {}),
        # The first wizard pass only discovers the syncable objects (selected_classes=[]).
        # Execution approval is enforced on the later concrete selection and on run creation.
        enforce_native_approval=bool(payload.selected_classes),
    )
    preflight["release_scope_decision"] = {
        "scope_type": str(release_scope.get("scope_type") or "full"),
        "available": bool(release_scope.get("available")),
        "reason": str(release_scope.get("reason") or ""),
        "reason_code": str(release_scope.get("reason_code") or ""),
        "batch_id": release_scope.get("batch_id"),
        "change_set_id": release_scope.get("change_set_id"),
        "source_tables": list(release_scope.get("source_tables") or []),
        # 批次分布：界面据此区分「有变更没批准」与「压根没有变更」。
        "batch_stats": dict(release_scope.get("batch_stats") or {}),
    }
    elapsed = time.perf_counter() - started_at
    # 性能可观测（2026-10-24 用户报"预检转圈好几分钟"）：没有耗时就只能猜。
    # 这里按一次请求打一行；>=10s 标 SLOW，便于从日志直接定位是计划装配/质量/预览哪一段。
    log = logging.getLogger(__name__)
    if elapsed >= 10:
        log.warning(
            "onn-sync preflight SLOW project=%s target=%s steps=%s selected=%s took=%.1fs",
            project_id, payload.target_id, payload.steps, len(payload.selected_classes or []), elapsed,
        )
    else:
        log.info(
            "onn-sync preflight project=%s target=%s steps=%s selected=%s took=%.1fs",
            project_id, payload.target_id, payload.steps, len(payload.selected_classes or []), elapsed,
        )
    public_preflight = {key: value for key, value in preflight.items() if key not in {"publication_plan", "frozen_resources"}}
    public_preflight["preflight_elapsed_ms"] = int(elapsed * 1000)
    return BaseResponse(message="ONN 同步预检完成", data=redact_secret_values(public_preflight))


@app.post("/api/v1/application/onn-sync-runs/row-impact")
async def onn_sync_row_impact(
    project_id: int,
    payload: OnnSyncRowImpactPayload,
    request: Request,
    namespace_id: int | None = None,
):
    """按需计算「本次会新增/更新/删除哪些行」——分页返回。

    源侧优先用平台保留的暂存行；没有时用发布计划做一次**只读管线试算**（不写目标）。
    """
    if not payload.target_id:
        raise HTTPException(status_code=400, detail="请先选择同步目标")
    target = get_target_detail(project_id, int(payload.target_id))
    if not target:
        raise HTTPException(status_code=404, detail="同步目标不存在")
    plan: dict[str, Any] | None = None
    if not latest_staged_pipeline_run(project_id):
        resolved_namespace_id = default_namespace_id_for_project(
            project_id,
            namespace_id or payload.namespace_id,
        )
        namespace = get_namespace_row(project_id, resolved_namespace_id)
        if namespace and str(namespace.get("name") or "").strip():
            try:
                # 与预检/执行同一数据范围：增量时行级影响也只按变更集算。
                row_impact_scope = await resolve_onn_sync_release_scope(project_id, request,
                    OnnSyncRunPayload(target_id=payload.target_id, namespace_id=namespace_id or payload.namespace_id))
                plugin_context = await hydrate_runtime_context(
                    request,
                    project_id,
                    scope_type=str(row_impact_scope.get("scope_type") or "full"),
                    scope_config={
                        **dict(row_impact_scope.get("scope_config") or {}),
                        "namespace": str(namespace["name"]).strip(),
                    },
                    runtime_mode="execution",
                    strict=True,
                )
                plan = require_nonempty_publication_plan(
                    publication_plan_from_runtime_context(plugin_context or {}),
                    stage="onn_row_impact",
                    require_published_candidate=True,
                )
            except Exception:  # noqa: BLE001
                plan = None
    data = await build_onn_row_impact_preview(
        project_id,
        target,
        class_name=payload.class_name,
        offset=int(payload.offset or 0),
        page_size=int(payload.page_size or 50),
        plan=plan,
    )
    return BaseResponse(message="行级影响已计算", data=data)


async def guard_target_structure(project_id: int, target_id: Any, plan: dict[str, Any]) -> None:
    """同步前的最后一道结构闸门：目标不就绪就直接 409，不再让 sink 抛原始异常。

    已支持的目标必须获得明确的结构结论。画像失败不影响结构结论。
    """
    if not target_id:
        return
    try:
        response = await _target_structure_report(int(project_id), int(target_id), plan=plan)
    except HTTPException:
        raise
    except Exception as exc:
        logging.getLogger(__name__).exception("target_structure_guard_failed project=%s target=%s", project_id, target_id)
        raise HTTPException(503, detail={"code": "target_preflight_unavailable", "message": "目标结构检测暂不可用，请重新检测后同步。"}) from exc
    report = getattr(response, "data", None) or {}
    status = str(report.get("status") or "")
    if status in {"ready", "unsupported"}:
        return
    raise HTTPException(status_code=409, detail={
        "code": "target_structure_not_ready",
        "status": status,
        "target_id": int(target_id),
        "message": report.get("hint") or "目标结构未就绪，需要先升级",
        "auto_count": (report.get("counts") or {}).get("auto", 0),
        "review_count": (report.get("counts") or {}).get("review", 0),
        "report": report,
    })


@app.post("/api/v1/application/onn-sync-runs")
async def create_onn_sync_run(project_id: int, payload: OnnSyncRunPayload, request: Request):
    release_scope = await resolve_onn_sync_release_scope(project_id, request, payload)
    if payload.execution_tuning:
        release_scope['scope_config'] = {**dict(release_scope.get('scope_config') or {}),
            'execution_tuning': payload.execution_tuning.model_dump()}
    preflight = await prepare_onn_sync_preflight(
        project_id,
        payload,
        request,
        scope_type=str(release_scope.get("scope_type") or "full"),
        scope_config=dict(release_scope.get("scope_config") or {}),
    )
    steps = list(preflight["steps"])
    if ('data' in steps
            and not (preflight.get('data_scope_decision') or {}).get('structure_only')
            and not (preflight.get('data_scope') or {}).get('effective_selected_classes')):
        steps.remove('data')
        if not steps:
            return BaseResponse(data={
                'status': 'skipped', 'code': 'no_executable_data_scope',
                'message': '当前版本及所选范围没有可写入的对象实例。',
                'execution_skips': list(preflight.get('execution_skips') or []),
            })
    # 增量范围没有数据行版本可用于结构收敛：结构步骤随范围一起收窄，
    # 否则增量批次会因为「增量 publication plan 缺少 change_set_id / 结构步骤不兼容」失败。
    if str(release_scope.get("scope_type") or "full") == "incremental":
        steps = [step for step in steps if step not in {"namespace", "ontology"}]
        if not steps:
            return BaseResponse(data={
                'status': 'skipped', 'code': 'no_executable_data_scope',
                'message': '当前增量范围没有可执行的发布步骤。',
            })
    resolved_namespace_id = int(preflight["namespace_id"])
    resolved_target_id = preflight.get("target_id")
    publication_plan = preflight["publication_plan"]
    if "data" in steps:
        await guard_target_structure(project_id, resolved_target_id, publication_plan)
    runtime_payload = payload.model_copy(
        update={
            "namespace_id": resolved_namespace_id,
            "target_id": resolved_target_id,
            "auth_header": request.headers.get("authorization"),
            "runtime_context_url": request.headers.get("x-plugin-runtime-context-url"),
        }
    )
    ts = now_iso()
    run_code = f"ONN-SYNC-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:6]}"
    # 与预检同一口径：API 源对象/纯语义对象已被排除，执行阶段不能再用原始选择，
    # 否则会把它们重新带回范围（读不到 = 0 行或直接失败）。
    effective_selected = list(
        (preflight.get("data_scope") or {}).get("effective_selected_classes") or []
    )
    run_data_scope = normalize_onn_data_scope(
        effective_selected if effective_selected else payload.selected_classes,
        payload.class_row_limits,
    )
    frozen_resources = dict(preflight.get("frozen_resources") or {})
    if settings.DATA_SYNC_LINEAGE_EXECUTION and "semantic_snapshot" not in frozen_resources:
        # 只重试术语/知识时也冻结其全部内容，不要求已有本体发布或对象数据计划。
        cached = get_plugin_context_payload(project_id) or {}
        cached_resources = cached.get("resources") or {}
        if cached.get("source") == "offline-import" and "semantic_snapshot" in cached_resources:
            frozen_resources["semantic_snapshot"] = deepcopy(cached_resources["semantic_snapshot"])
        else:
            headers = {"X-Data-Sync-Token": settings.DATA_SYNC_INTERNAL_TOKEN,
                       "Authorization": request.headers.get("authorization", "")}
            async with httpx.AsyncClient(timeout=60, follow_redirects=False) as client:
                response = await client.get(infer_main_backend_api_base() +
                    f"/plugins/runtime-context/remote.data_sync_service/projects/{project_id}",
                    params={"runtime_mode": "semantics"}, headers=headers)
            if response.status_code != 200:
                raise HTTPException(409, "无法取得业务术语/知识冻结快照，请检查主服务连接或导入离线快照")
            frozen_resources["semantic_snapshot"] = response.json()["data"]["resources"]["semantic_snapshot"]
    frozen_target = get_target_detail(project_id, resolved_target_id) if resolved_target_id else None
    target_location_fingerprint = public_target_dict(frozen_target).get("destination_fingerprint") if frozen_target else None
    with db_conn() as conn:
        conn.execute(
            "select pg_advisory_xact_lock(?, ?)",
            (int(project_id), int(resolved_namespace_id)),
        )
        active_run = active_onn_sync_run_row(conn, project_id, int(resolved_namespace_id))
        if active_run:
            raise_active_onn_sync_run_conflict(active_run)
        cursor = conn.execute(
            """
            insert into onn_sync_runs
            (project_id,run_code,run_mode,status,progress_percent,selected_steps,namespace_id,target_id,summary,created_at,started_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                project_id,
                run_code,
                payload.run_mode or "selected",
                "pending",
                0,
                json.dumps(steps, ensure_ascii=False),
                resolved_namespace_id,
                resolved_target_id,
                json.dumps(
                    {
                        "step_count": len(steps),
                        "destination_fingerprint": target_location_fingerprint,
                        "publication_plan_id": publication_plan.get("plan_id"),
                        "publication_plan_checksum": publication_plan.get("plan_checksum"),
                        "data_scope": run_data_scope,
                        # 本次数据范围（全量 / 增量变更集 / 受结构变更影响的类）：
                        # 执行阶段必须按同一 scope 重新装配计划与批次，否则预检与执行不一致。
                        "release_scope": {
                            "scope_type": str(release_scope.get("scope_type") or "full"),
                            "scope_config": {
                                **dict(release_scope.get("scope_config") or {}),
                                "include_related_classes": payload.include_related_classes,
                            },
                            "reason": str(release_scope.get("reason") or ""),
                            "reason_code": str(release_scope.get("reason_code") or ""),
                            "batch_id": release_scope.get("batch_id"),
                            "change_set_id": release_scope.get("change_set_id"),
                            "source_tables": list(release_scope.get("source_tables") or []),
                            # 类级收窄结果：None 表示按用户选择。
                            **((
                                {
                                    "selected_classes": list(
                                        (preflight.get("data_scope_decision") or {}).get(
                                            "effective_classes"
                                        )
                                    )
                                }
                            ) if (preflight.get("data_scope_decision") or {}).get(
                                "effective_classes"
                            ) is not None else {}),
                            # 数据库目标的纯删除型结构变更：保留数据步骤只为跑结构收敛，
                            # 一行都不写（管线按 write_data=False 得到一个类都不启用的作用域）。
                            **((
                                {"write_data": False}
                            ) if (preflight.get("data_scope_decision") or {}).get(
                                "structure_only"
                            ) else {}),
                        },
                        # 用户逐问题处理决定与本次实际跳过的内容（进度页展示清单）。
                        "issue_handling": dict(payload.issue_handling or {}),
                        "execution_skips": list(preflight.get("execution_skips") or []),
                        "warnings": list(preflight.get("warnings") or []),
                    },
                    ensure_ascii=False,
                ),
                ts,
                ts,
                ts,
            ),
        )
        run_id = int(cursor.lastrowid)
        for index, step_key in enumerate(steps, start=1):
            definition = ONN_SYNC_STEP_BY_KEY[step_key]
            conn.execute(
                """
                insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,summary,result_payload,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id,
                    project_id,
                    step_key,
                    definition["label"],
                    "pending",
                    0,
                    index,
                    json.dumps({"description": definition["description"]}, ensure_ascii=False),
                    json.dumps({}, ensure_ascii=False),
                    ts,
                    ts,
                ),
            )
        # 与运行记录同事务入队；固定本次预检的计划，不能读取另一个请求覆盖后的缓存。
        context = {"project_id": project_id, "contract": PLUGIN_RUNTIME_CONTEXT_CONTRACT,
                   "resources": {**frozen_resources,
                                 "publication_plan": publication_plan}}
        schedule_onn_sync_run(project_id, run_id, runtime_payload, connection=conn, context=context)
    return BaseResponse(message="ONN 同步已开始", data=get_onn_sync_run(project_id, run_id))


@app.get("/api/v1/application/onn-sync-runs")
async def list_onn_sync_runs(
    project_id: int,
    namespace_id: int | None = None,
    target_id: int | None = None,
    run_mode: str | None = None,
    page: int = 1,
    page_size: int = 20,
):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    where_sql = "project_id=?"
    where_params: list[Any] = [project_id]
    if namespace_id is not None:
        where_sql += " and namespace_id=?"
        where_params.append(namespace_id)
    if target_id is not None:
        where_sql += " and target_id=?"
        where_params.append(int(target_id))
    if run_mode:
        where_sql += " and run_mode=?"
        where_params.append(run_mode)
    offset = (page - 1) * page_size
    with db_conn() as conn:
        total_row = conn.execute(
            f"select count(*) as total from onn_sync_runs where {where_sql}",
            where_params,
        ).fetchone()
        rows = conn.execute(
            f"""
            select *
            from onn_sync_runs
            where {where_sql}
            order by created_at desc, id desc
            limit ? offset ?
            """,
            [*where_params, page_size, offset],
        ).fetchall()
        run_ids = [int(row["id"]) for row in rows if row["id"] is not None]
        steps_by_run: dict[int, list[dict[str, Any]]] = {}
        if run_ids:
            placeholders = ",".join("?" for _ in run_ids)
            step_rows = conn.execute(
                f"""
                select *
                from onn_sync_run_steps
                where project_id=? and run_id in ({placeholders})
                order by run_id asc, step_index asc, id asc
                """,
                [project_id, *run_ids],
            ).fetchall()
            for step_row in step_rows:
                step = row_to_dict(step_row)
                steps_by_run.setdefault(int(step["run_id"]), []).append(step)
    items = [
        onn_sync_run_public(row, steps_by_run.get(int(row["id"]), []))
        for row in rows
    ]
    total = int(total_row["total"] or 0) if total_row else 0
    return BaseResponse(data={"items": items, "total": total, "page": page, "page_size": page_size})


@app.get("/api/v1/application/onn-sync-runs/latest")
async def read_latest_onn_sync_run(project_id: int, namespace_id: int | None = None):
    sql = "select * from onn_sync_runs where project_id=?"
    params: list[Any] = [project_id]
    if namespace_id is not None:
        sql += " and namespace_id=?"
        params.append(namespace_id)
    sql += " order by created_at desc, id desc limit 1"
    with db_conn() as conn:
        row = conn.execute(sql, params).fetchone()
    data = onn_sync_run_public(row) if row else None
    if data is not None:
        data["latest_steps"] = list_latest_onn_sync_steps(project_id, namespace_id)
    return BaseResponse(data=data)


@app.get("/api/v1/application/onn-sync-runs/{run_id}")
async def read_onn_sync_run(project_id: int, run_id: int):
    return BaseResponse(data=get_onn_sync_run(project_id, run_id))


@app.get("/api/v1/application/onn-sync-runs/{run_id}/progress")
async def read_onn_sync_run_progress(project_id: int, run_id: int):
    return BaseResponse(data=get_onn_sync_run(project_id, run_id))


class RetrySyncStepsPayload(BaseModel):
    steps: list[str]


@app.post("/api/v1/application/onn-sync-runs/{run_id}/retry-steps")
async def retry_sync_steps(project_id: int, run_id: int, payload: RetrySyncStepsPayload):
    selected = normalize_onn_sync_steps(payload.steps)
    if not payload.steps:
        raise HTTPException(422, "请选择失败或未执行的步骤")
    with db_conn() as conn:
        run = conn.execute("select * from onn_sync_runs where project_id=? and id=? for update", (project_id, run_id)).fetchone()
        if not run or run["status"] not in {"failed", "partially_completed", "cancelled"}:
            raise HTTPException(409, "只能重试已结束的失败或部分完成运行")
        active = active_onn_sync_run_row(conn, project_id, int(run["namespace_id"] or 0))
        if active:
            raise_active_onn_sync_run_conflict(active)
        job = conn.execute("select * from onn_execution_jobs where project_id=? and run_id=? for update", (project_id, run_id)).fetchone()
        if not job:
            raise HTTPException(409, "旧版本记录没有冻结执行快照，请基于现有血缘重新创建同步")
        rows = conn.execute("select step_key,status from onn_sync_run_steps where run_id=?", (run_id,)).fetchall()
        statuses = {r["step_key"]: r["status"] for r in rows}
        if any(key not in statuses or statuses[key] == "completed" for key in selected):
            raise HTTPException(409, "不能在步骤重试中重跑已完成步骤；请新建运行")
    from .onn_jobs import clone_frozen_run
    new_id = clone_frozen_run(db_conn, project_id, run_id, step_keys=selected, run_mode="retry")
    return BaseResponse(message="已按原快照创建步骤重试，原运行及已完成步骤保留", data=get_onn_sync_run(project_id, new_id))


@app.post("/api/v1/application/onn-sync-runs/{run_id}/cancel")
async def cancel_onn_sync_run(project_id: int, run_id: int):
    """取消一个正在执行或待执行的一键同步运行。

    标记 run 和所有未完成步骤为 cancelled，并取消步骤底层关联的
    发布批次（release batch），让管道 worker 检测后停止执行。
    """
    ts = now_iso()
    with db_conn() as conn:
        row = conn.execute(
            "select * from onn_sync_runs where project_id=? and id=? for update",
            (project_id, run_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="ONN 同步记录不存在")
        current_status = str(row["status"] or "").strip().lower()
        if current_status in {"completed", "partially_completed", "failed", "cancelled"}:
            if current_status == "cancelled":
                return BaseResponse(
                    message="ONN 一键同步已取消",
                    data=get_onn_sync_run(project_id, run_id),
                )
            raise HTTPException(status_code=409, detail="当前同步已结束，不能取消")

        conn.execute(
            "update onn_sync_runs set status='cancelled', completed_at=?, updated_at=? where id=?",
            (ts, ts, run_id),
        )

        conn.execute("""update onn_execution_jobs set status='cancelled',lease_owner=null,lease_until=null
                        where project_id=? and run_id=? and status in ('queued','running')""", (project_id, run_id))
        step_rows = conn.execute(
            "select * from onn_sync_run_steps where run_id=? order by step_index asc",
            (run_id,),
        ).fetchall()

        release_batch_ids: set[int] = set()
        for step_row in step_rows:
            sid = int(row_to_dict(step_row)["id"])
            if step_row["status"] not in {"pending", "queued", "running", "paused"}:
                continue
            batch_id = int((_decode_json_object(step_row["result_payload"]).get("batch_id")
                         or _decode_json_object(step_row["summary"]).get("batch_id") or 0))
            if batch_id:
                release_batch_ids.add(batch_id)
            conn.execute(
                "update onn_sync_run_steps set status='cancelled', updated_at=? where id=?",
                (ts, sid),
            )

        for batch_id in release_batch_ids:
            cancelled = conn.execute(
                "update release_batches set status='cancelled', completed_at=?, updated_at=? "
                "where project_id=? and id=? and status in ('draft','pending','queued','running','paused') returning id",
                (ts, ts, project_id, batch_id),
            ).fetchone()
            if not cancelled:
                continue
            conn.execute(
                "update release_tasks set status='cancelled', "
                "completed_at=coalesce(completed_at, ?), updated_at=? "
                "where batch_id=? and status in ('pending','queued','running','paused')",
                (ts, ts, batch_id),
            )
            conn.execute(
                "update release_jobs set status='cancelled', completed_at=?, lease_owner=null, "
                "lease_until=null, updated_at=? where batch_id=? and status in ('queued','running','paused')",
                (ts, ts, batch_id),
            )

    return BaseResponse(
        message="ONN 一键同步已取消",
        data=get_onn_sync_run(project_id, run_id),
    )


def record_jsonrule_sync_result(
    *,
    project_id: int,
    namespace: str,
    target: dict[str, Any],
    jsonrule: dict[str, Any],
    summary: dict[str, Any],
    smartqa_response: dict[str, Any],
    data_permission_report: dict[str, Any],
    readback_report: dict[str, Any] | None = None,
    version_binding: dict[str, Any] | None = None,
    jsonrule_format: str = "standard",
) -> dict[str, Any]:
    ts = now_iso()
    permission_counts = dict(data_permission_report.get("counts") or {})
    permission_failed = int(permission_counts.get("fail") or 0) > 0
    release_status = "partially_completed" if permission_failed else "completed"
    batch_code = f"JSONRULE-{datetime.now().strftime('%Y%m%d')}-{uuid4().hex[:8].upper()}"
    target_summary = [
        {
            "id": target.get("id"),
            "name": target.get("name"),
            "target_type": target.get("target_type"),
        }
    ]
    with db_conn() as conn:
        cursor = conn.execute(
            """
            insert into release_batches
            (project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,progress_percent,namespace_name,started_at,completed_at,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                project_id,
                batch_code,
                "ontomap 同步",
                "jsonrule_sync",
                "jsonrule_only",
                json.dumps(
                    {
                        "namespace": namespace,
                        "target_id": target.get("id"),
                        "jsonrule_format": jsonrule_format,
                        "version_binding": version_binding or {},
                    },
                    ensure_ascii=False,
                ),
                json.dumps(target_summary, ensure_ascii=False),
                release_status,
                100,
                namespace,
                ts,
                ts,
                ts,
                ts,
            ),
        )
        batch_id = int(cursor.lastrowid)
        artifact_id = create_artifact(
            conn,
            batch_id=batch_id,
            artifact_type="jsonrule",
            artifact_key="ontomap.json",
            content=jsonrule,
            metadata={
                "namespace": namespace,
                "summary": summary,
                "target_id": target.get("id"),
                "jsonrule_format": jsonrule_format,
                "version_binding": version_binding or {},
            },
        )
        permission_artifact_id = create_artifact(
            conn,
            batch_id=batch_id,
            artifact_type="data_permission_report",
            artifact_key="data_permission_report.json",
            content=data_permission_report,
            metadata={
                "filename": "data_permission_report.json",
                "content_type": "application/json",
                "user_visible": True,
                "post_id": data_permission_report.get("post_id"),
            },
        )
        task_cursor = conn.execute(
            """
            insert into release_tasks
            (batch_id,target_id,task_code,task_type,status,step_index,step_total,progress_percent,runtime_summary,started_at,completed_at,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                batch_id,
                target.get("id"),
                f"TASK-{datetime.now().strftime('%Y%m%d')}-{uuid4().hex[:8].upper()}",
                "smartqa_jsonrule_sync",
                release_status,
                2,
                2,
                100,
                json.dumps(
                    {
                        "namespace": namespace,
                        "summary": summary,
                        "jsonrule_format": jsonrule_format,
                        "version_binding": version_binding or {},
                        "artifact_id": artifact_id,
                        "data_permission_artifact_id": permission_artifact_id,
                        "data_permission_report": data_permission_report,
                        "readback_report": readback_report or {},
                        "remote_status": smartqa_response.get("status") or smartqa_response.get("success"),
                    },
                    ensure_ascii=False,
                ),
                ts,
                ts,
                ts,
                ts,
            ),
        )
        task_id = int(task_cursor.lastrowid)
        conn.execute(
            """
            insert into release_results
            (batch_id,task_id,target_id,success,summary,warning_summary,error_summary,verification_summary,result_uri,created_at)
            values (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                batch_id,
                task_id,
                target.get("id"),
                0 if permission_failed else 1,
                json.dumps({"message": "ontomap 已同步并完成数据权限授权", **summary, "data_permission_counts": permission_counts}, ensure_ascii=False),
                json.dumps({"data_permission_failures": permission_counts.get("fail", 0)} if permission_failed else {}, ensure_ascii=False),
                json.dumps({"data_permission_report": data_permission_report.get("items", [])} if permission_failed else {}, ensure_ascii=False),
                json.dumps({"verified": not permission_failed, "mode": "smartqa_set_schema_get_schema_and_data_permission", "response": smartqa_response, "readback_report": readback_report or {}, "data_permission_report": data_permission_report}, ensure_ascii=False),
                f"artifact://release/{batch_id}/{artifact_id}",
                ts,
            ),
        )
        append_log(
            conn,
            batch_id,
            "INFO",
            "ontomap 已同步并完成管理员数据权限授权" if not permission_failed else "ontomap 已同步，部分管理员数据权限授权失败",
            {"namespace": namespace, "target_id": target.get("id"), "summary": summary, "data_permission_counts": permission_counts},
        )
        row = conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone()
    return row_to_dict(row)


async def m3_get_json(target: dict[str, Any], path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    # Pass the main-module resolver explicitly so API tests and callers can
    # replace the connection probe without reaching into the target adapter.
    return await _get_m3_json(
        target,
        path,
        params,
        resolver=resolve_m3_target,
    )


def build_m3_namespace_config(target_id: Any = None, target_name: Any = None) -> dict[str, Any]:
    return {
        "exists_on_m3": True,
        "m3_synced": True,
        "m3_imported_at": now_iso(),
        "m3_import_source": "m3_import",
        "m3_target_id": target_id,
        "m3_target_name": target_name,
    }


@app.api_route("/api/v1/projects/{project_id}/namespaces/import-from-m3", methods=["GET", "POST"])
async def import_namespaces_from_m3(project_id: int, request: Request):
    await hydrate_runtime_context(request, project_id)
    targets = get_project_m3_targets(project_id)
    candidates: list[dict[str, Any]] = []
    filtered_system_namespaces: list[str] = []
    errors: list[str] = []
    if targets:
        successes = 0
        with db_conn() as conn:
            existing = {(r["target_id"], r["name"]) for r in conn.execute(
                "select target_id,name from namespaces where project_id=? and is_active=1", (project_id,)).fetchall()}
        for target in targets:
            try:
                if not http_endpoint_candidates(str(target.get("endpoint") or "")):
                    raise RuntimeError("M3/ONN 服务地址格式不正确，请填写 http(s)://host:port 或 host:port")
                payload = await m3_get_json(target, "/mxobject/schema/class/list", {"id": "/"})
                if not any(isinstance(payload.get(k), list) for k in ("message", "data")):
                    raise ValueError("目标返回的命名空间清单无效")
                rows = extract_m3_rows(payload)
                seen = set()
                for item in rows:
                    name = extract_m3_namespace_name(item)
                    if not name or name in seen:
                        continue
                    # M3 自带的系统命名空间（matrix / memory / my_namespace_sys(_log) 等）
                    # 不允许导入：它们是 M3 自身元数据/记忆/日志，导入后用户能看到并
                    # 对系统数据建模同步，容易出事故。服务端剔除，前端只做防御性过滤。
                    if is_m3_builtin_namespace(name):
                        filtered_system_namespaces = sorted({
                            *filtered_system_namespaces,
                            *filter_m3_builtin_namespaces([name]),
                        })
                        continue
                    seen.add(name)
                    alias = item.get("alias") if isinstance(item, dict) else None
                    candidates.append({
                        "name": name,
                        "display_name": alias or name,
                        "alias": alias,
                        "target_id": target.get("id"),
                        "target_name": target.get("name") or target.get("target_key"),
                        "already_imported": (target["id"], name) in existing,
                    })
                successes += 1
            except Exception as exc:
                target_name = target.get("name") or target.get("target_key") or target.get("id") or "M3/ONN"
                errors.append(f"{target_name}: {_error_text(exc)}")
        if successes:
            return BaseResponse(data={"items": candidates, "candidates": candidates, "total": len(candidates),
                "project_id": project_id, "filtered_system_namespaces": filtered_system_namespaces,
                "filtered_count": len(filtered_system_namespaces), "errors": errors})
        return BaseResponse(
            code=400,
            success=False,
            message=f"从 M3/ONN 拉取命名空间失败: {'; '.join(errors)}",
            data={
                "items": [],
                "candidates": [],
                "total": 0,
                "project_id": project_id,
                "filtered_system_namespaces": filtered_system_namespaces,
                "filtered_count": len(filtered_system_namespaces),
            },
        )
    return BaseResponse(data={
        "items": candidates,
        "candidates": candidates,
        "total": len(candidates),
        "project_id": project_id,
        "filtered_system_namespaces": filtered_system_namespaces,
        "filtered_count": len(filtered_system_namespaces),
    })


@app.post("/api/v1/projects/{project_id}/namespaces/batch-import")
async def batch_import_namespaces(project_id: int, payload: Dict[str, Any]):
    imported = []
    skipped_system_namespaces: list[str] = []
    remote_names = {}
    for item in payload.get("items") or payload.get("namespaces") or payload.get("names") or []:
        name = item.get("name") if isinstance(item, dict) else str(item)
        if not name:
            continue
        # 防御：即使调用方绕过候选列表直接提交，也不允许导入 M3 系统命名空间。
        if is_m3_builtin_namespace(name):
            skipped_system_namespaces.extend(filter_m3_builtin_namespaces([name]))
            continue
        display_name = item.get("display_name", name) if isinstance(item, dict) else name
        target_id = item.get("target_id") if isinstance(item, dict) else None
        target = get_target_detail(project_id, int(target_id)) if target_id else get_project_m3_target(project_id)
        if not target or not target.get("is_active") or target.get("target_type") not in {"m3","onn"}:
            raise HTTPException(422, "请选择当前项目已启用的 M3 目标")
        target_id = target["id"]
        if target_id not in remote_names:
            remote_names[target_id] = await remote_m3_namespace_names(project_id, target_id)
        if name.lower() not in remote_names[target_id]:
            raise HTTPException(409, "目标中未找到该命名空间，请重新读取清单")
        config = build_m3_namespace_config(target_id, target.get("name"))
        ts = now_iso()
        with db_conn() as conn:
            row = conn.execute("""insert into namespaces
                (project_id,name,display_name,description,target_id,is_default,is_active,config,created_at,updated_at)
                values (?,?,?,?,?,0,1,?,?,?) on conflict(project_id,name,(coalesce(target_id,0)))
                do update set is_active=1,display_name=excluded.display_name,config=(namespaces.config::jsonb || excluded.config::jsonb)::text,
                updated_at=excluded.updated_at returning *""",
                (project_id,name,(item.get("display_name") or name) if isinstance(item,dict) else name,
                 "",target_id,json.dumps(config),ts,ts)).fetchone()
            imported.append(row_to_dict(row))
    message = "命名空间已批量导入"
    if skipped_system_namespaces:
        message = (
            "命名空间已批量导入"
            f"（已跳过 M3 系统命名空间：{'、'.join(sorted(set(skipped_system_namespaces)))}）"
        )
    return BaseResponse(
        message=message,
        data={
            "items": imported,
            "total": len(imported),
            "skipped_system_namespaces": sorted(set(skipped_system_namespaces)),
        },
    )


@app.get("/api/v1/projects/{project_id}/m3/preview/classes")
async def m3_preview_classes(project_id: int, namespace_id: int | None = None, namespace: str | None = None):
    bound = get_namespace_row(project_id, namespace_id, namespace_name=namespace)
    target = resolve_namespace_m3_target(project_id, bound) if bound else get_project_m3_target(project_id)
    if not target:
        return BaseResponse(data={"classes": [], "relations": [], "total": 0, "message": "当前项目尚未配置 ONN 目标"})
    namespace = resolve_preview_namespace(project_id, namespace_id=namespace_id, namespace_name=namespace, target=target)
    if not namespace:
        return BaseResponse(data={"classes": [], "relations": [], "total": 0, "message": "当前项目尚未配置命名空间"})
    ns_name = m3_identifier(namespace.get("name"), fallback="default")
    try:
        payload = await m3_get_json(target, "/mxobject/schema/class/list", {"id": f"/{ns_name}"})
        rows = extract_m3_rows(payload)
        classes = [
            filter_m3_class_preview_fields(project_id, normalize_m3_class_item(item), ns_name)
            for item in rows
        ]
        classes = [item for item in classes if item.get("name")]
        return BaseResponse(data={"classes": classes, "relations": [], "total": len(classes), "namespace": ns_name})
    except Exception as exc:
        return BaseResponse(data={"classes": [], "relations": [], "total": 0, "namespace": ns_name, "error": str(exc)})


@app.get("/api/v1/projects/{project_id}/m3/preview/relation-types")
async def m3_preview_relation_types(project_id: int, namespace_id: int | None = None, namespace: str | None = None):
    bound = get_namespace_row(project_id, namespace_id, namespace_name=namespace)
    target = resolve_namespace_m3_target(project_id, bound) if bound else get_project_m3_target(project_id)
    namespace_row = resolve_preview_namespace(project_id, namespace_id=namespace_id, namespace_name=namespace, target=target)
    if not namespace_row:
        return BaseResponse(data={"relations": [], "total": 0, "message": "当前项目尚未配置命名空间"})
    ns_name = namespace_row.get("name") or "default"
    relations = known_remote_relation_preview_items(project_id, ns_name, target["id"]) if target else []
    return BaseResponse(data={"relations": relations, "total": len(relations), "namespace": ns_name})


def cached_publication_plan_for_namespace(project_id: int, namespace: str) -> dict[str, Any]:
    try:
        plan = publication_plan_from_runtime_context(get_plugin_context_payload(project_id) or {})
        actual = m3_identifier(publication_namespace(plan), fallback="default")
    except (TypeError, ValueError):
        return {}
    requested = (
        m3_identifier(namespace, fallback="default")
        if str(namespace or "").strip()
        else ""
    )
    return plan if requested and requested == actual else {}


def filter_m3_class_preview_fields(project_id: int, item: dict[str, Any], namespace: str) -> dict[str, Any]:
    return project_m3_preview_class_fields(
        cached_publication_plan_for_namespace(project_id, namespace),
        item,
    )


def filter_m3_preview_rows(
    project_id: int,
    class_name: str,
    rows: list[dict[str, Any]],
    namespace: str,
) -> dict[str, Any]:
    return project_m3_preview_rows(
        cached_publication_plan_for_namespace(project_id, namespace),
        class_name,
        rows,
    )


@app.get("/api/v1/projects/{project_id}/m3/preview/data")
async def m3_preview_data(
    project_id: int,
    namespace_id: int | None = None,
    namespace: str | None = None,
    class_name: str = "",
    limit: int = 20,
    offset: int = 0,
):
    target = get_project_m3_target(project_id)
    if not target:
        return BaseResponse(data={"columns": [], "rows": [], "total": 0, "message": "当前项目尚未配置 ONN 目标"})
    namespace = resolve_preview_namespace(project_id, namespace_id=namespace_id, namespace_name=namespace, target=target)
    if not namespace or not class_name:
        return BaseResponse(data={"columns": [], "rows": [], "total": 0})
    ns_name = namespace.get("name") or "default"
    safe_limit = max(1, min(int(limit or 20), 200))
    safe_offset = max(0, int(offset or 0))
    page_clause = f"{safe_offset},{safe_limit}" if safe_offset > 0 else str(safe_limit)
    count_mql = f"select count(*) from /{m3_identifier(ns_name, fallback='default')}/{m3_class_name(class_name)}"
    mql = f"select * from /{m3_identifier(ns_name, fallback='default')}/{m3_class_name(class_name)} limit {page_clause}"
    try:
        ok, message, auth_header, endpoint = await resolve_m3_target(target.get("endpoint") or "", target.get("auth_config") or {}, target.get("config") or {})
        if not ok or not auth_header or not endpoint:
            raise RuntimeError(message)
        count_payload = await m3_request(endpoint, auth_header, count_mql)
        total_count = extract_m3_count(count_payload)
        payload = await m3_request(endpoint, auth_header, mql)
        rows = extract_m3_rows(payload)
        normalized_rows = [row for row in rows if isinstance(row, dict)]
        preview = filter_m3_preview_rows(project_id, class_name, normalized_rows, ns_name)
        return BaseResponse(data={
            **preview,
            "total": total_count if total_count is not None else extract_m3_total(payload, normalized_rows),
        })
    except Exception as exc:
        return BaseResponse(data={"columns": [], "rows": [], "total": 0, "error": str(exc)})


@app.post("/api/v1/projects/{project_id}/m3/preview/relations")
async def m3_preview_relations(
    project_id: int,
    payload: M3RelationPreviewPayload,
    namespace_id: int | None = None,
    namespace: str | None = None,
):
    target = get_project_m3_target(project_id)
    if not target:
        return BaseResponse(data={"nodes": [], "edges": [], "edge_count": 0, "node_count": 0, "message": "当前项目尚未配置 ONN 目标"})
    selected_namespace = resolve_preview_namespace(
        project_id,
        namespace_id=namespace_id,
        namespace_name=namespace or payload.namespace,
        target=target,
    )
    if not selected_namespace:
        raise HTTPException(status_code=400, detail="关系数据查询必须指定 M3 命名空间")
    query_payload = payload.model_copy(
        update={"namespace": m3_relation_namespace(selected_namespace.get("name"))}
    )
    try:
        mql = build_m3_relation_match_mql(query_payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        ok, message, auth_header, endpoint = await resolve_m3_target(target.get("endpoint") or "", target.get("auth_config") or {}, target.get("config") or {})
        if not ok or not auth_header or not endpoint:
            raise RuntimeError(message)
        result = await m3_request(endpoint, auth_header, mql)
        graph = extract_m3_graph(result)
        edges = [
            edge
            for edge in graph["edges"]
            if isinstance(edge, dict) and m3_relation_edge_matches_payload(edge, query_payload)
        ]
        query_mode = "short_rid_nickname"
        endpoint_ids = {
            endpoint_id
            for edge in edges
            for endpoint_id in (
                m3_relation_endpoint_identity(edge.get("source"), query_payload.namespace),
                m3_relation_endpoint_identity(edge.get("target"), query_payload.namespace),
            )
            if endpoint_id
        }
        nodes = [
            node
            for node in graph["nodes"]
            if isinstance(node, dict)
            and m3_relation_endpoint_identity(node.get("id") or node.get("_id"), query_payload.namespace) in endpoint_ids
        ]
        return BaseResponse(
            data={
                "mql": mql,
                "query_mode": query_mode,
                "nodes": nodes,
                "edges": edges,
                "node_count": len(nodes),
                "edge_count": len(edges),
                "raw_graph": graph["raw"],
            }
        )
    except Exception as exc:
        return BaseResponse(data={"mql": mql, "nodes": [], "edges": [], "node_count": 0, "edge_count": 0, "error": str(exc)})


@app.api_route("/api/v1/application/ontology-sync/diff", methods=["GET", "POST"])
async def ontology_sync_diff(project_id: int, request: Request, namespace_id: int | None = None):
    namespace = get_namespace_row(project_id, namespace_id)
    if namespace_id is not None and not namespace:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    namespace_name = str((namespace or {}).get("name") or "").strip()
    context = await hydrate_runtime_context(
        request,
        project_id,
        scope_type="full" if namespace_name else None,
        scope_config={"namespace": namespace_name} if namespace_name else {},
        strict=True,
    )
    publication_plan = publication_plan_from_runtime_context(context or {})
    ensure_publication_plan_namespace_consistency(
        publication_plan,
        namespace_name,
        stage="ontology_structure_preview",
    )
    return BaseResponse(
        message="本体结构差异已查询",
        data=await build_ontology_diff(project_id, namespace_id, publication_plan, include_remote_counts=True),
    )


@app.api_route("/api/v1/application/ontology-sync/preview", methods=["GET", "POST"])
async def ontology_sync_preview(project_id: int, request: Request, namespace_id: int | None = None):
    namespace = get_namespace_row(project_id, namespace_id)
    if namespace_id is not None and not namespace:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    namespace_name = str((namespace or {}).get("name") or "").strip()
    context = await hydrate_runtime_context(
        request,
        project_id,
        scope_type="full" if namespace_name else None,
        scope_config={"namespace": namespace_name} if namespace_name else {},
        strict=True,
    )
    publication_plan = publication_plan_from_runtime_context(context or {})
    ensure_publication_plan_namespace_consistency(
        publication_plan,
        namespace_name,
        stage="ontology_structure_preview",
    )
    return BaseResponse(
        message="本体结构发布预览已生成",
        data=await build_ontology_preview(project_id, namespace_id, publication_plan),
    )


async def fetch_current_ontology_snapshot(
    project_id: int,
    *,
    auth_header: str | None = None,
    context_url: str | None = None,
) -> dict[str, Any]:
    """从主后端读取当前本体模型，供 ontomap 草稿生成使用。

    ontomap 只依赖本体模型，不依赖数据与发布版本；无正式发布候选时
    用当前工作副本（最新模型）生成快照。
    """
    if not auth_header:
        raise HTTPException(status_code=401, detail="缺少主系统授权信息，无法读取当前本体模型")
    listing = await main_backend_request(
        method="GET",
        path="/ontology/",
        auth_header=auth_header,
        context_url=context_url,
        params={"project_id": int(project_id)},
    )
    items = listing if isinstance(listing, list) else (listing or {}).get("items", []) if isinstance(listing, dict) else []
    items = [item for item in items if isinstance(item, dict)]
    if not items:
        raise HTTPException(status_code=400, detail="当前项目还没有本体模型，请先完成本体建模")
    current = items[0]
    ontology_id = int(current.get("id") or 0)
    if ontology_id <= 0:
        raise HTTPException(status_code=400, detail="当前本体模型缺少有效标识")
    detail = await main_backend_request(
        method="GET",
        path=f"/ontology/{ontology_id}",
        auth_header=auth_header,
        context_url=context_url,
        params={"project_id": int(project_id)},
    )
    model_json = detail.get("model_json") if isinstance(detail, dict) else {}
    model_json = model_json if isinstance(model_json, dict) else {}
    return {
        "ontology_id": ontology_id,
        "semantic_revision_id": None,
        "mapping_bundle_id": None,
        "publish_namespace": str(
            current.get("namespace")
            or model_json.get("namespace")
            or ""
        ).strip()
        or None,
        "classes": [
            item for item in (model_json.get("classes") or [])
            if isinstance(item, dict)
        ],
        "relationships": [
            item for item in (model_json.get("relationships") or model_json.get("relations") or [])
            if isinstance(item, dict)
        ],
    }


async def resolve_jsonrule_ontology_inputs(
    project_id: int,
    request: Request,
    namespace_id: int | None,
    *,
    require_published: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """返回 (publication_plan, current_ontology_snapshot)，按调用语义选输入。

    页面预览与手动推送（require_published=False）读取同一当前本体快照；
    显式请求冻结输入（require_published=True）优先读取已发布计划，无可用计划时回退当前快照。
    实际推送仍由调用方要求有效目标。
    """
    if not require_published:
        if namespace_id is not None:
            namespace = get_namespace_row(project_id, namespace_id)
            if not namespace:
                raise HTTPException(status_code=404, detail="命名空间不存在")
        snapshot = await fetch_current_ontology_snapshot(
            project_id,
            auth_header=request.headers.get("authorization"),
            context_url=request.headers.get("x-plugin-runtime-context-url"),
        )
        return None, snapshot
    namespace = get_namespace_row(project_id, namespace_id)
    if namespace_id is not None and not namespace:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    namespace_name = str((namespace or {}).get("name") or "").strip()
    try:
        context = await hydrate_runtime_context(
            request,
            project_id,
            scope_type="full" if namespace_name else None,
            scope_config={"namespace": namespace_name} if namespace_name else {},
            # ontomap 只消费本体结构，推送也不需要业务数据的 API 读取窗口。
            runtime_mode="semantic_plan" if require_published else None,
            strict=True,
        )
        plan = publication_plan_from_runtime_context(
            context or {},
            require_published_candidate=require_published,
        )
        require_publication_ontology(plan)
        return plan, None
    except Exception:
        # 没有可用发布计划（尚未发布候选、预检失败等）时回退到当前本体模型。
        pass
    snapshot = await fetch_current_ontology_snapshot(
        project_id,
        auth_header=request.headers.get("authorization"),
        context_url=request.headers.get("x-plugin-runtime-context-url"),
    )
    return None, snapshot


def _relational_ontology_from_inputs(
    publication_plan: dict[str, Any] | None,
    ontology_snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    """从 (plan, snapshot) 提取结构，不套用关系数据发布过滤。"""
    if publication_plan is not None:
        ontology = publication_plan.get("ontology") if isinstance(publication_plan.get("ontology"), dict) else {}
        return dict(ontology)
    if ontology_snapshot is not None:
        return dict(ontology_snapshot)
    return {}


# 数据库目标类型：这些目标的 ontomap 是「物理表口径」（直连该库问数），
# 与 ONN/M3 的图谱口径是两套东西，各自推送到问数系统时必须整份一致。
def onn_sync_target_is_sql_database(project_id: int, target_id: int | None) -> bool:
    """目标是否为数据库目标（决定 ontomap 用物理表口径还是 M3 图谱口径）。"""
    if not target_id:
        return False
    target = get_target_detail(project_id, int(target_id))
    if not target:
        return False
    return is_database_target_type(str(target.get("target_type") or ""))


def resolve_onn_jsonrule_format(
    project_id: int,
    target_id: int | None,
    requested: str | None = None,
) -> str:
    """Resolve ontomap format without conflating the SmartQA target and data target.

    The semantic wizard selects the SmartQA target, but the format is decided by
    the data backend SmartQA will query.  Explicit caller input wins.  A database
    data target always means physical-table ontomap; an M3 target means graph
    paths.  For a SmartQA target (or a legacy caller that omits the target), a
    project with a database data target is physical by default because pushing
    ``/namespace/class`` paths to a PostgreSQL-backed question-answer system
    produces a schema the remote data plane cannot query.
    """
    normalized = str(requested or "").strip().lower()
    if normalized in {"standard", "passthrough"}:
        return normalized
    target = get_target_detail(project_id, int(target_id)) if target_id else None
    target_type = str((target or {}).get("target_type") or "").strip().lower()
    if is_database_target_type(target_type):
        return "passthrough"
    if target_type in {"m3", "onn"}:
        return "standard"
    if any(
        is_database_target_type(str(item.get("target_type") or ""))
        for item in local_active_targets(project_id)
    ):
        return "passthrough"
    return "standard"


def build_relational_jsonrule_preview_from_plan(
    project_id: int,
    namespace_id: int | None,
    publication_plan: dict[str, Any] | None,
    ontology_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构建数据库直连 ontomap 预览（物理表名/字段名）。

    「直连 ontomap」页与数据库目标一键同步的 ``jsonrule`` 步骤共用此函数，
    保证两者产出**同一份** ontomap：否则同一问数命名空间会被两种口径互相覆盖。
    """
    ontology_dict = _relational_ontology_from_inputs(publication_plan, ontology_snapshot)
    classes = [item for item in (ontology_dict.get("classes") or []) if isinstance(item, dict)]
    if not classes:
        raise HTTPException(status_code=400, detail="当前本体模型没有可发布的本体对象")
    try:
        jsonrule, summary = build_relational_jsonrule(ontology_dict)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "jsonrule_format": "passthrough",
        "namespace": resolve_jsonrule_namespace(project_id, namespace_id, ontology_dict),
        "summary": summary,
        "jsonrule": jsonrule,
        "ontology_id": ontology_dict.get("ontology_id"),
        "semantic_revision_id": ontology_dict.get("semantic_revision_id"),
        "mapping_bundle_id": ontology_dict.get("mapping_bundle_id"),
        "publication_plan_id": (publication_plan or {}).get("plan_id") if publication_plan else None,
        "publication_plan_checksum": (publication_plan or {}).get("plan_checksum") if publication_plan else None,
    }


@app.api_route("/api/v1/application/ontology-sync/relational-jsonrule/preview", methods=["GET", "POST"])
async def relational_jsonrule_preview(
    project_id: int,
    request: Request,
    namespace_id: int | None = None,
):
    """生成数据库直连 ontomap 预览（物理表名/字段名，不推送问数系统）。

    用于 PostgreSQL/MySQL 等数据库目标：数据同步把本体对象物化为物理表后，
    用户下载这份 ontomap 手动推送到问数系统，让问数系统直连该库问数。
    只依赖本体模型，与数据无关，可在数据同步前独立生成。
    """
    publication_plan, ontology_snapshot = await resolve_jsonrule_ontology_inputs(
        project_id,
        request,
        namespace_id,
        require_published=False,
    )
    preview = build_relational_jsonrule_preview_from_plan(
        project_id,
        namespace_id,
        publication_plan,
        ontology_snapshot,
    )
    draft_based = ontology_snapshot is not None
    warnings: list[str] = (
        ["尚未发布正式版本：直连 ontomap 基于当前本体模型生成，数据同步不受影响。"]
        if draft_based
        else []
    )
    return BaseResponse(data={
        "project_id": project_id,
        "ontology_id": preview["ontology_id"],
        "semantic_revision_id": preview["semantic_revision_id"],
        "mapping_bundle_id": preview["mapping_bundle_id"],
        "publication_plan_id": preview["publication_plan_id"],
        "publication_plan_checksum": preview["publication_plan_checksum"],
        "draft_based": draft_based,
        "summary": preview["summary"],
        "jsonrule": preview["jsonrule"],
        "filename": "ontomap-relational.json",
        "content_type": "application/json;charset=utf-8",
        "text_content": json.dumps(preview["jsonrule"], ensure_ascii=False, indent=2),
        "warnings": warnings,
    })


@app.api_route("/api/v1/application/ontology-sync/relational-jsonrule/run", methods=["POST"])
async def relational_jsonrule_run(
    project_id: int,
    request: Request,
    namespace_id: int | None = None,
    target_id: int | None = None,
):
    """把数据库直连 ontomap 推送到问数系统（用户手动触发）。

    与 ONN 的 ontomap 推送共用同一套问数链路：数据库目标物化出的物理表
    结构（物理表名/字段名）格式与 ONN 的 ontomap 不同，但同样通过问数系统
    setSchema 推送，让问数系统直连该库问数。问数系统目标解析为项目级主问数目标
    （``get_project_smartqa_target``），因此 MySQL/PostgreSQL 目标只需在目标配置里
    绑定问数系统地址即可推送。
    """
    publication_plan, ontology_snapshot = await resolve_jsonrule_ontology_inputs(
        project_id,
        request,
        namespace_id,
        require_published=False,
    )
    preview = build_relational_jsonrule_preview_from_plan(
        project_id,
        namespace_id,
        publication_plan,
        ontology_snapshot,
    )
    jsonrule = preview["jsonrule"]
    namespace = preview["namespace"]
    summary = preview["summary"]
    target = await resolve_smartqa_target_for_sync(
        project_id,
        target_id,
        auth_header=request.headers.get("authorization"),
        runtime_context_url=request.headers.get("x-plugin-runtime-context-url"),
    )
    try:
        smartqa_sync_result = await sync_jsonrule_to_smartqa(target, jsonrule)
        smartqa_response = smartqa_sync_result["schema_response"]
        readback_report = smartqa_sync_result.get("readback_report")
        data_permission_report = smartqa_sync_result["data_permission_report"]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"直连 ontomap 推送问数系统失败: {exc}") from exc
    batch = record_jsonrule_sync_result(
        project_id=project_id,
        namespace=namespace,
        target=target,
        jsonrule=jsonrule,
        summary=summary,
        smartqa_response=smartqa_response,
        data_permission_report=data_permission_report,
        readback_report=readback_report,
        jsonrule_format="passthrough",
        version_binding={
            key: value
            for key, value in {
                "publication_plan_id": preview["publication_plan_id"],
                "publication_plan_checksum": preview["publication_plan_checksum"],
                "ontology_id": preview["ontology_id"],
                "semantic_revision_id": preview["semantic_revision_id"],
                "mapping_bundle_id": preview["mapping_bundle_id"],
            }.items()
            if value is not None
        },
    )
    return BaseResponse(
        message="直连 ontomap 已推送到问数系统",
        data={
            "project_id": project_id,
            "namespace": namespace,
            "target": target,
            "summary": summary,
            "status": data_permission_report.get("status") or "completed",
            "batch_id": batch.get("id"),
            "batch_code": batch.get("batch_code"),
            "completed_at": batch.get("completed_at"),
            "smartqa_response": smartqa_response,
            "readback_report": readback_report,
            "data_permission_report": data_permission_report,
        },
    )


@app.api_route("/api/v1/application/ontology-sync/jsonrule/preview", methods=["GET", "POST"])
async def jsonrule_preview(
    project_id: int,
    request: Request,
    namespace_id: int | None = None,
    target_id: int | None = None,
    jsonrule_format: Literal["standard", "passthrough"] | None = None,
):
    jsonrule_format = resolve_onn_jsonrule_format(project_id, target_id, jsonrule_format)
    publication_plan, ontology_snapshot = await resolve_jsonrule_ontology_inputs(
        project_id,
        request,
        namespace_id,
        require_published=False,
    )
    preview = await resolve_smartqa_jsonrule_preview(
        project_id=project_id,
        namespace_id=namespace_id,
        target_id=target_id,
        publication_plan=publication_plan,
        ontology_snapshot=ontology_snapshot,
        jsonrule_format=jsonrule_format,
    )
    return BaseResponse(data=preview)


@app.api_route("/api/v1/application/ontology-sync/jsonrule/run", methods=["POST"])
async def jsonrule_run(
    project_id: int,
    request: Request,
    namespace_id: int | None = None,
    target_id: int | None = None,
    jsonrule_format: Literal["standard", "passthrough"] | None = None,
):
    jsonrule_format = resolve_onn_jsonrule_format(project_id, target_id, jsonrule_format)
    publication_plan, ontology_snapshot = await resolve_jsonrule_ontology_inputs(
        project_id,
        request,
        namespace_id,
        require_published=False,
    )
    preview = await resolve_smartqa_jsonrule_preview(
        project_id=project_id,
        namespace_id=namespace_id,
        target_id=target_id,
        require_target=True,
        publication_plan=publication_plan,
        ontology_snapshot=ontology_snapshot,
        jsonrule_format=jsonrule_format,
    )
    target = await resolve_smartqa_target_for_sync(
        project_id,
        target_id,
        auth_header=request.headers.get("authorization"),
        runtime_context_url=request.headers.get("x-plugin-runtime-context-url"),
    )
    try:
        smartqa_sync_result = await sync_jsonrule_to_smartqa(target, preview["jsonrule"])
        smartqa_response = smartqa_sync_result["schema_response"]
        remote_jsonrule = smartqa_sync_result.get("remote_jsonrule") or {}
        readback_report = smartqa_sync_result.get("readback_report")
        data_permission_report = smartqa_sync_result["data_permission_report"]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"ontomap 同步失败: {exc}") from exc
    batch = record_jsonrule_sync_result(
        project_id=project_id,
        namespace=preview["namespace"],
        target=target,
        jsonrule=preview["jsonrule"],
        summary=preview["summary"],
        smartqa_response=smartqa_response,
        data_permission_report=data_permission_report,
        readback_report=readback_report,
        jsonrule_format=jsonrule_format,
        version_binding={
            key: preview.get(key)
            for key in ("publication_plan_id", "publication_plan_checksum", "ontology_id", "semantic_revision_id", "mapping_bundle_id")
            if preview.get(key) is not None
        },
    )
    return BaseResponse(
        message="ontomap 已同步并完成数据权限授权" if not data_permission_report.get("counts", {}).get("fail") else "ontomap 已同步，部分数据权限授权失败",
        data={
            "project_id": project_id,
            "namespace": preview["namespace"],
            "target": preview["target"],
            "summary": preview["summary"],
            "jsonrule_format": jsonrule_format,
            "status": data_permission_report.get("status") or "completed",
            "batch_id": batch.get("id"),
            "batch_code": batch.get("batch_code"),
            "completed_at": batch.get("completed_at"),
            "smartqa_response": smartqa_response,
            "remote_jsonrule": remote_jsonrule,
            "remote_jsonrule_checksum": __import__("hashlib").sha256(json.dumps(remote_jsonrule, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest() if remote_jsonrule else None,
            "readback_report": readback_report,
            "data_permission_report": data_permission_report,
        },
    )


def smartqa_semantic_gateway_error(exc: Exception) -> HTTPException:
    message = re.sub(
        r"(?i)([?&](?:tk|token|password|pwd|secret)=)[^&\s]+",
        r"\1***",
        str(exc),
    )
    return HTTPException(
        status_code=502,
        detail={
            "code": "smartqa_business_backend_unavailable",
            "stage": "smartqa_semantic_sync",
            "message": f"问数系统业务后端调用失败：{message}",
            "retryable": True,
        },
    )


@app.post("/api/v1/application/smartqa/domains/list")
async def smartqa_domains_list(payload: SmartqaDomainListPayload):
    """列出问数系统业务域（协议归 data-sync；平台只消费结果）。"""

    try:
        rows = await list_smartqa_domains(
            endpoint=payload.endpoint,
            auth_config=payload.auth_config,
            config=payload.config,
        )
    except (httpx.HTTPError, ValueError) as exc:
        raise smartqa_semantic_gateway_error(exc) from exc
    return BaseResponse(data={"items": rows, "total": len(rows)})


@app.post("/api/v1/application/smartqa/domains/available")
async def smartqa_domains_available(
    payload: SmartqaDomainAvailablePayload,
    project_id: int | None = None,
):
    """列出该账号在这套问数系统上可选的业务域（只读，不返回 tk）。

    数据同步目标配置里「业务域」选择器用它取候选域；选定后写入目标 ``config.domain_id``，
    登录时作为 ``domainId`` 提交（问数 4.0 不带域拿不到 tk）。

    ``project_id`` + ``payload.target_id`` 用于**沿用已保存密码**（与「测试连接」同口径）。
    """

    # 凭据口径与「测试连接」（test_target_payload）**完全一致**：表单里的口令类密钥留空时，
    # 若带了已保存目标（target_id + project_id）就沿用它的密码；新增目标没有可回落对象，必须填。
    saved_target: dict[str, Any] | None = None
    if payload.target_id and project_id:
        saved_target = get_target_detail(int(project_id), int(payload.target_id))
    provided_auth = normalize_runtime_auth_config(payload.auth_config or {})
    probe_auth, inherited_secrets = merge_runtime_auth_config(
        (saved_target or {}).get("auth_config") or {},
        provided_auth,
    )
    auth = smartqa_runtime_auth(payload.config, probe_auth)
    username = str(auth.get("username") or auth.get("user") or "").strip()
    password = str(auth.get("password") or auth.get("pwd") or "").strip()
    if not username or not password:
        raise HTTPException(
            status_code=400,
            detail=(
                "读取可选业务域需要登录账户与密码："
                "编辑已保存目标时密码可留空（沿用已保存值），新增目标必须填写"
            ),
        )
    client_kwargs: dict[str, Any] = {
        "timeout": 30.0,
        "verify": False,
        "follow_redirects": False,
    }
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            result = await list_smartqa_login_domains(payload.endpoint, auth, client)
    except (httpx.HTTPError, ValueError) as exc:
        raise smartqa_semantic_gateway_error(exc) from exc
    items = list(result.get("items") or [])
    return BaseResponse(
        message=f"该账号可选业务域 {len(items)} 个",
        data={
            **result,
            "total": len(items),
            "target_id": int(payload.target_id) if payload.target_id else None,
            "inherited_secrets": inherited_secrets,
            "credentials_note": (
                "登录密码未在表单中重新填写，本次查询沿用了已保存的密码"
                if inherited_secrets
                else ""
            ),
        },
    )


@app.post("/api/v1/application/smartqa/domains/ensure")
async def smartqa_domains_ensure(payload: SmartqaDomainEnsurePayload):
    """确保业务域存在：先 list 判重（同名复用），不存在才 create。

    问数对同名域**不做去重**（真机实测会多出一个同名域），所以判重必须在这里做。
    """

    try:
        result = await ensure_smartqa_domain(
            endpoint=payload.endpoint,
            auth_config=payload.auth_config,
            config=payload.config,
            domain_name=payload.domain_name,
            admin_login_code=payload.admin_login_code,
            domain_desc=payload.domain_desc,
        )
    except (httpx.HTTPError, ValueError) as exc:
        raise smartqa_semantic_gateway_error(exc) from exc
    message = "已复用同名业务域" if result.get("reused") else "已创建业务域"
    return BaseResponse(message=message, data=result)


@app.get("/api/v1/application/smartqa/domain-status")
async def smartqa_domain_status(request: Request):
    """Proxy the host-owned current-user domain status to the plugin UI."""

    data = await main_backend_request(
        method="GET",
        path="/integrations/smartqa/domains/me",
        auth_header=request.headers.get("authorization") or "",
        context_url=request.headers.get("x-plugin-runtime-context-url"),
    )
    return BaseResponse(data=data if isinstance(data, dict) else {})


@app.post("/api/v1/analytics-semantics/smartqa/diff")
async def analytics_semantics_smartqa_diff(payload: AnalyticsSemanticSyncPayload, request: Request):
    try:
        target_override = await resolve_smartqa_target_for_sync(
            payload.project_id,
            payload.target_id,
            auth_header=request.headers.get("authorization"),
            runtime_context_url=request.headers.get("x-plugin-runtime-context-url"),
        )
        result = await compare_semantics_with_smartqa(
            project_id=payload.project_id,
            asset_type=payload.asset_type,
            target_id=payload.target_id,
            auth_header=request.headers.get("authorization") or "",
            context_url=request.headers.get("x-plugin-runtime-context-url"),
            local_assets=payload.assets if payload.assets else None,
            target_override=target_override,
        )
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise smartqa_semantic_gateway_error(exc) from exc
    return BaseResponse(message=result.get("summary") or "问数语义差异已查询", data=result)


@app.post("/api/v1/analytics-semantics/publish-to-smartqa")
async def analytics_semantics_publish_to_smartqa(payload: AnalyticsSemanticSyncPayload, request: Request):
    try:
        target_override = await resolve_smartqa_target_for_sync(
            payload.project_id,
            payload.target_id,
            auth_header=request.headers.get("authorization"),
            runtime_context_url=request.headers.get("x-plugin-runtime-context-url"),
        )
        result = await publish_semantics_to_smartqa(
            project_id=payload.project_id,
            asset_type=payload.asset_type,
            asset_ids=payload.asset_ids,
            target_id=payload.target_id,
            auth_header=request.headers.get("authorization") or "",
            context_url=request.headers.get("x-plugin-runtime-context-url"),
            dry_run=payload.dry_run,
            delete_remote=payload.delete_remote,
            external_id=payload.external_id,
            local_assets=payload.assets if payload.assets else None,
            target_override=target_override,
        )
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise smartqa_semantic_gateway_error(exc) from exc
    return BaseResponse(message=result.get("summary") or "已同步到问数系统", data=result)


@app.post("/api/v1/analytics-semantics/sync-from-smartqa")
async def analytics_semantics_sync_from_smartqa(payload: AnalyticsSemanticPullPayload, request: Request):
    try:
        result = await pull_semantics_from_smartqa(
            project_id=payload.project_id,
            asset_type=payload.asset_type,
            target_id=payload.target_id,
            auth_header=request.headers.get("authorization") or "",
            context_url=request.headers.get("x-plugin-runtime-context-url"),
            local_assets=payload.assets if payload.assets else None,
        )
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise smartqa_semantic_gateway_error(exc) from exc
    return BaseResponse(message=result.get("summary") or "已从问数系统更新", data=result)


@app.get("/api/v1/application/ontology-sync/operations")
async def list_ontology_operations(project_id: int):
    with db_conn() as conn:
        rows = conn.execute(
            "select * from remote_operations where project_id=? order by id desc",
            (project_id,),
        ).fetchall()
    items = [row_to_dict(row) for row in rows]
    return BaseResponse(data={"items": items, "total": len(items)})


@app.get("/api/v1/application/ontology-sync/operations/{operation_id}")
async def get_ontology_operation(project_id: int, operation_id: int):
    with db_conn() as conn:
        row = conn.execute(
            "select * from remote_operations where project_id=? and id=?",
            (project_id, operation_id),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="操作记录不存在")
    return BaseResponse(data=row_to_dict(row))


@app.get("/api/v1/application/ontology-sync/operations/{operation_id}/preview-file")
async def get_ontology_operation_preview_file(project_id: int, operation_id: int):
    record = (await get_ontology_operation(project_id, operation_id)).data
    return Response(
        content=record.get("preview_text") or "",
        media_type=record.get("preview_content_type") or "text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{record.get("preview_filename") or "operation-preview.mql"}"'},
    )


@app.get("/api/v1/application/releases/publish-diff")
async def publish_diff(
    project_id: int,
    request: Request,
    scope_type: str = "full",
    namespace_id: int | None = None,
):
    namespace = get_namespace_row(project_id, namespace_id)
    if namespace_id is not None and not namespace:
        raise HTTPException(status_code=404, detail="命名空间不存在")
    namespace_name = str((namespace or {}).get("name") or "").strip()
    context = await hydrate_runtime_context(
        request,
        project_id,
        scope_type=scope_type,
        scope_config={"namespace": namespace_name} if namespace_name else {},
        strict=True,
    )
    publication_plan = publication_plan_from_runtime_context(context or {})
    ensure_publication_plan_namespace_consistency(
        publication_plan,
        namespace_name,
        stage="release_diff_preview",
    )
    diff = await build_ontology_diff(
        project_id,
        namespace_id,
        publication_plan,
    )
    return BaseResponse(
        data={
            "has_previous": not bool(diff["remote_summary"].get("namespace_empty")),
            "added_classes": diff["classes"]["added"],
            "removed_classes": diff["classes"]["removed"],
            "added_relationships": diff["relations"]["added"],
            "removed_relationships": diff["relations"]["removed"],
            "current_class_count": diff["local_summary"]["class_count"],
            "current_relationship_count": diff["local_summary"]["relationship_count"],
            "previous_class_count": diff["remote_summary"]["class_count"],
            "previous_relationship_count": diff["remote_summary"]["relation_type_count"],
            "scope_type": scope_type,
        }
    )


async def _fetch_external_jsonrule(
    *,
    project_id: int,
    namespace: str,
    target_id: int | None,
    request: Request,
) -> tuple[dict[str, Any], dict[str, Any]]:
    target = await resolve_smartqa_target_for_sync(
        project_id,
        target_id,
        auth_header=request.headers.get("authorization"),
        runtime_context_url=request.headers.get("x-plugin-runtime-context-url"),
    )
    endpoint = str(target.get("endpoint") or "").strip()
    if not endpoint:
        raise HTTPException(status_code=400, detail="问数系统目标缺少 endpoint")
    runtime_auth = smartqa_runtime_auth(target.get("config"), target.get("auth_config"))
    async with httpx.AsyncClient(timeout=120.0, verify=False, follow_redirects=False) as client:
        session = await get_smartqa_session(endpoint, runtime_auth, client)
        runtime_auth["_smartqa_login_user"] = session.get("user") or {}
        remote_jsonrule = await fetch_jsonrule_with_token(endpoint, runtime_auth, client, session["tk"])
    return remote_jsonrule, target


@app.post("/api/v1/application/ontology-sync/jsonrule/external/inspect")
async def jsonrule_external_inspect(
    project_id: int,
    ontology_id: int,
    request: Request,
    namespace: str,
    target_id: int | None = None,
):
    remote_jsonrule, target = await _fetch_external_jsonrule(
        project_id=project_id,
        namespace=namespace,
        target_id=target_id,
        request=request,
    )
    context_url = request.headers.get("x-plugin-runtime-context-url")
    result = await call_external_ontology_sync(
        operation="inspect",
        project_id=project_id,
        ontology_id=ontology_id,
        provider="wenshu",
        namespace=namespace,
        remote_snapshot={**remote_jsonrule, "namespace": namespace},
        target_id=target.get("id"),
        context_url=context_url,
    )
    return BaseResponse(message="问数本体更新已检查", data=result)


@app.post("/api/v1/application/ontology-sync/jsonrule/external/apply")
async def jsonrule_external_apply(
    project_id: int,
    ontology_id: int,
    request: Request,
    namespace: str,
    target_id: int | None = None,
    selected_identities: str = "",
):
    remote_jsonrule, target = await _fetch_external_jsonrule(
        project_id=project_id,
        namespace=namespace,
        target_id=target_id,
        request=request,
    )
    identities = [item.strip() for item in selected_identities.split(",") if item.strip()]
    context_url = request.headers.get("x-plugin-runtime-context-url")
    result = await call_external_ontology_sync(
        operation="apply",
        project_id=project_id,
        ontology_id=ontology_id,
        provider="wenshu",
        namespace=namespace,
        remote_snapshot={**remote_jsonrule, "namespace": namespace},
        target_id=target.get("id"),
        selected_identities=identities,
        context_url=context_url,
    )
    return BaseResponse(message="问数本体更新已应用", data=result)


app.include_router(
    build_manual_export_router(
        hydrate_runtime_context=hydrate_runtime_context,
        get_namespace=get_namespace_row,
        normalize_identifier=m3_identifier,
    )
)
from .mql_import.router import router as mql_import_router
app.include_router(mql_import_router)
app.include_router(
    build_llm_structuring_router(
        connection_factory=lambda: postgres_runtime().connection(),
        runner_factory=build_llm_structuring_runner,
        service_token=settings.DATA_SYNC_INTERNAL_TOKEN,
    )
)
app.include_router(build_lineage_router(db_conn, save_plugin_context_payload))
from .script_sources import build_router as build_script_source_router
app.include_router(build_script_source_router(db_conn))
from .static_ui import mount_ui
mount_ui(app)

