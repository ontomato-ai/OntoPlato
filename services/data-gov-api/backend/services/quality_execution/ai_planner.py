"""Bounded AI planning for quality investigations.

The planner never scores data and never writes a report.  It proposes identity
checks from a bounded schema/sample view; the existing deterministic quality
adapter validates and executes those checks before they can affect evidence.
"""

from __future__ import annotations

import asyncio
from typing import Any, Mapping

from sqlalchemy.ext.asyncio import AsyncSession

from services.ai_runtime.prompt_assets import load_builtin_prompt


RELATIONSHIP_PROMPT_KEY = "data_access.source_relationship_semantics"
PLANNER_TIMEOUT_SECONDS = 180


def _relationship_prompt_asset() -> dict[str, Any]:
    """Resolve the immutable, published relationship-analysis Prompt asset."""

    payload = load_builtin_prompt(RELATIONSHIP_PROMPT_KEY)
    system_prompt = str(payload.get("system_prompt") or "").strip()
    if not system_prompt:
        raise ValueError("关系语义分析 Prompt 资产为空")
    return {
        "prompt_key": RELATIONSHIP_PROMPT_KEY,
        "asset_ref": dict(payload.get("asset_ref") or {}),
        "content_digest": str(
            (payload.get("asset_ref") or {}).get("revision") or ""
        ),
        "system_prompt": system_prompt,
    }


def _relationship_prompt() -> str:
    """Backward-compatible helper returning only the governed system text."""

    return str(_relationship_prompt_asset()["system_prompt"])


def _identity_investigations(plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    investigations: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in plan.get("identities") or []:
        if not isinstance(raw, Mapping):
            continue
        field = raw.get("field") if isinstance(raw.get("field"), Mapping) else raw
        table_name = str(field.get("table_name") or "").strip()
        field_name = str(field.get("field_name") or "").strip()
        if not table_name or not field_name:
            continue
        key = (str(field.get("datasource_id") or ""), table_name, field_name)
        if key in seen:
            continue
        seen.add(key)
        investigations.append({
            "kind": "key_candidate",
            "table_name": table_name,
            "key_fields": [field_name],
            "business_object": str(raw.get("business_object") or "").strip(),
            "reason": str(raw.get("reason") or "AI 语义分析提出的候选身份，需由全量确定性检查验证。")[:240],
            "source": "quality_ai_planner",
        })
    # A single lightweight pass must not fan out into hundreds of full scans.
    # Larger sources remain eligible for a later, explicitly scoped run.
    return investigations[:20]


async def plan_and_validate_quality_investigations(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    quality_run_id: str,
    attempt: int = 1,
    source_revision: str = "",
    schema_revision: str = "",
    expected_prompt_asset_ref: Mapping[str, Any] | None = None,
    observability_context: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a bounded plan and deterministic validation result.

    Any model or source-read failure is represented in the plan and does not
    turn the base quality scan into a false failure.
    """

    plan_payload: dict[str, Any] = {
        "status": "not_available",
        "source": "quality_ai_planner",
        "source_revision": str(source_revision or ""),
        "schema_revision": str(schema_revision or ""),
        "attempt": max(int(attempt or 1), 1),
        "candidate_count": 0,
        "checked_count": 0,
        "validated_count": 0,
        "issue_count": 0,
        "investigations": [],
        "identities": [],
        "model_call": {"status": "not_started", "scene": "lightweight"},
    }
    context = {
        key: value
        for key, value in dict(observability_context or {}).items()
        if key in {
            "usage_id",
            "root_trace_id",
            "agent_run_id",
            "conversation_id",
            "turn_id",
            "source_message_id",
            "span_id",
            "agent_role",
        }
        and value not in (None, "")
    }
    if not context:
        context = await _ensure_planner_observability_context(
            db,
            project_id=project_id,
            quality_run_id=quality_run_id,
            attempt=attempt,
        )
    if context:
        plan_payload["observability"] = {
            "root_trace_id": context.get("root_trace_id"),
            "agent_run_id": context.get("agent_run_id"),
            "usage_id": context.get("usage_id"),
            "status": "running",
        }
    else:
        plan_payload["observability"] = {
            "status": "unavailable",
            "error": "质量候选调查无法创建受治理的 AI 观测上下文",
        }
    # 关系语义分析（LLM 批量工具）已移除：质量候选调查不再由 AI 规划器生成，
    # 身份候选由 Harness 建模阶段判断后经确定性调查验证。
    investigations: list[dict[str, Any]] = []

    if not plan_payload["investigations"]:
        plan_payload["status"] = "no_candidates"
        if context:
            plan_payload["observability"]["status"] = "completed"
            await _finish_planner_observability(db, context, status="succeeded")
        return plan_payload, {}

    try:
        from services.tools.adapters.data_quality import adapter_profile_data_quality

        validated, status, success = await asyncio.wait_for(
            adapter_profile_data_quality(
                db,
                payload={
                    "project_id": int(project_id),
                    "datasource_id": int(datasource_id),
                    "quality_run_id": str(quality_run_id),
                    "source_revision": str(source_revision or ""),
                    "schema_revision": str(schema_revision or ""),
                    "scan_scope": "full",
                    "_quality_profile_background": True,
                    # ``investigations`` already drives the targeted identity
                    # aggregation.  Leaving dimensions empty prevents a second
                    # full identifiability profile before the candidate checks.
                    "dimensions": [],
                    "investigations": plan_payload["investigations"],
                },
                session_id=str(quality_run_id),
            ),
            timeout=PLANNER_TIMEOUT_SECONDS,
        )
        if not success:
            plan_payload.update({"status": "validation_failed", "error": str(validated.get("error") or status or "候选调查验证失败")[:500]})
            if context:
                plan_payload["observability"]["status"] = "failed"
                await _finish_planner_observability(db, context, status="failed", error="candidate_validation_failed")
            return plan_payload, {}
        items = ((validated.get("profiles") or {}).get("investigations") or {}).get("items") or []
        checked_count = sum(
            str(item.get("status") or "").lower() in {"passed", "issues_found", "completed", "success"}
            for item in items
            if isinstance(item, Mapping)
        )
        passed_count = sum(
            str(item.get("status") or "").lower() in {"passed", "completed", "success"}
            for item in items
            if isinstance(item, Mapping)
        )
        issue_count = sum(
            str(item.get("status") or "").lower() == "issues_found"
            for item in items
            if isinstance(item, Mapping)
        )
        plan_payload.update({
            "status": "validated",
            "checked_count": int(checked_count),
            "validated_count": int(passed_count),
            "issue_count": int(issue_count),
            "validation_summary": {
                "scan_scope": validated.get("scan_scope"),
                "execution_mode": validated.get("execution_mode"),
                "requested_count": len(plan_payload["investigations"]),
                "checked_count": int(checked_count),
                "passed_count": int(passed_count),
                "issue_count": int(issue_count),
            },
            "model_input_scope": planned.get("model_input_scope") or {},
        })
        if context:
            plan_payload["observability"]["status"] = "completed"
            await _finish_planner_observability(db, context, status="succeeded")
        return plan_payload, dict(validated.get("profiles") or {})
    except Exception as exc:
        plan_payload.update({"status": "validation_failed", "error": str(exc)[:500]})
        if context:
            plan_payload["observability"]["status"] = "failed"
            await _finish_planner_observability(db, context, status="failed", error="candidate_validation_exception")
        return plan_payload, {}


async def _finish_planner_observability(
    db: AsyncSession,
    context: Mapping[str, Any],
    *,
    status: str,
    error: str | None = None,
) -> None:
    """Close the synthetic planner run without making it a quality gate."""

    root_trace_id = str(context.get("root_trace_id") or "").strip()
    agent_run_id = str(context.get("agent_run_id") or "").strip()
    if not root_trace_id or not agent_run_id:
        return
    try:
        from services.ai_runtime.run_lifecycle import finish_agent_run
        from services.ai_runtime.trace_lifecycle import finish_trace, update_trace_observability

        await finish_agent_run(
            db,
            agent_run_id=agent_run_id,
            status=status,
            error_code=("quality_investigation_failed" if status != "succeeded" else None),
            error_summary=(str(error or "质量候选调查失败") if status != "succeeded" else None),
        )
        await finish_trace(db, root_trace_id=root_trace_id, status=status)
        await update_trace_observability(
            db,
            root_trace_id=root_trace_id,
            agent_run_id=agent_run_id,
            observability_status="degraded" if status != "succeeded" else "available",
        )
    except Exception:
        # A missing observability table or disabled backend must never convert
        # deterministic quality facts into a failed scan.
        return


async def _ensure_planner_observability_context(
    db: AsyncSession,
    *,
    project_id: int,
    quality_run_id: str,
    attempt: int = 1,
) -> dict[str, str]:
    """Create a bounded synthetic trace for the fixed-contract planner call.

    Quality planning is outside a conversational turn, so it needs its own
    governed trace.  The savepoint keeps an observability schema mismatch from
    breaking the deterministic quality run.
    """

    attempt_token = max(int(attempt or 1), 1)
    trace_id = f"trace_quality_investigation_{str(quality_run_id)[-52:]}_a{attempt_token}"[:100]
    agent_run_id = f"run_quality_investigation_{str(quality_run_id)[-48:]}_a{attempt_token}"[:100]
    conversation_id = f"quality:{quality_run_id}:a{attempt_token}"[:100]
    source_message_id = f"quality-investigation:{quality_run_id}:a{attempt_token}"[:100]
    try:
        from app.models.ai_agent_run import AIAgentRun
        from app.models.ai_observability import AITraceIndex
        from app.time_utils import utc_now
        from sqlalchemy import select

        now = utc_now()
        async with db.begin_nested():
            trace = await db.scalar(
                select(AITraceIndex).where(AITraceIndex.root_trace_id == trace_id)
            )
            if trace is None:
                db.add(
                    AITraceIndex(
                        root_trace_id=trace_id,
                        project_id=int(project_id),
                        conversation_id=conversation_id,
                        source_message_id=source_message_id,
                        execution_id=str(quality_run_id),
                        module="data_quality_investigation",
                        status="running",
                        observability_status="pending",
                        started_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )
            agent = await db.scalar(
                select(AIAgentRun).where(AIAgentRun.agent_run_id == agent_run_id)
            )
            if agent is None:
                db.add(
                    AIAgentRun(
                        agent_run_id=agent_run_id,
                        root_trace_id=trace_id,
                        project_id=int(project_id),
                        conversation_id=conversation_id,
                        source_message_id=source_message_id,
                        agent_key="quality_investigation",
                        agent_role="lightweight",
                        display_name="质量候选调查",
                        execution_mode="background",
                        status="running",
                        stage="model_streaming",
                        queue_name="datagov-quality-profile",
                        queued_at=now,
                        claimed_at=now,
                        first_model_token_at=now,
                        last_activity_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                )
            await db.flush()
        return {
            "usage_id": f"usage_quality_investigation_{str(quality_run_id)[-60:]}"[:120],
            "root_trace_id": trace_id,
            "agent_run_id": agent_run_id,
            "conversation_id": conversation_id,
            "source_message_id": source_message_id,
            "agent_role": "lightweight",
        }
    except Exception:
        return {}


def merge_validated_quality_investigations(
    profile_payload: Mapping[str, Any],
    *,
    plan: Mapping[str, Any],
    validated_profiles: Mapping[str, Any],
) -> dict[str, Any]:
    """Merge targeted facts into the base profile without raw rows."""

    result = dict(profile_payload)
    from services.tools.adapters.data_quality import _reconcile_identifiability_profile

    profiles = {
        str(key): dict(value)
        for key, value in (profile_payload.get("profiles") or {}).items()
        if isinstance(value, Mapping)
    }
    has_authoritative_completeness = _is_authoritative_completeness(
        profiles.get("completeness")
    )
    for key, value in validated_profiles.items():
        if isinstance(value, Mapping):
            if key == "completeness" and has_authoritative_completeness:
                continue
            profiles[str(key)] = dict(value)
    if "investigations" in validated_profiles:
        profiles["investigations"] = dict(validated_profiles["investigations"])
    _reconcile_identifiability_profile(profiles)

    # Candidate-derived completeness is intentionally narrow. It can fill an
    # otherwise unassessed gap, but it never replaces a real full-scan profile.
    total_values = 0
    missing_values = 0
    if not _is_authoritative_completeness(profiles.get("completeness")):
        items = (profiles.get("investigations") or {}).get("items") or []
        for item in items:
            candidate = _passed_candidate_completeness_evidence(item)
            if candidate is None:
                continue
            row_count, field_count = candidate
            total_values += row_count * field_count
    if total_values and not _is_authoritative_completeness(profiles.get("completeness")):
        profiles["completeness"] = {
            "metric_key": "completeness",
            "score": round(100 * (1 - missing_values / total_values), 1),
            "status": "pass" if missing_values == 0 else "warn",
            "scan_scope": "full",
            "execution_mode": "targeted_key_aggregate",
            "total_fields": total_values,
            "missing_fields": missing_values,
            "basis": "仅覆盖 AI 提出并经全量确定性验证的候选身份字段；普通可选属性不计入。",
            "evidence_basis": "source_aggregate",
        }
    result["profiles"] = profiles
    result["dimension_scores"] = {
        key: value.get("score")
        for key, value in profiles.items()
        if key in {"completeness", "accuracy", "consistency", "uniqueness", "validity", "identifiability"}
        and isinstance(value, Mapping)
        and value.get("score") is not None
    }
    result["ai_investigation_plan"] = dict(plan)
    result["investigations"] = list(plan.get("investigations") or [])
    result["investigation_count"] = len(result["investigations"])
    result["checked_investigation_count"] = int(plan.get("checked_count") or 0)
    result["summary"] = (
        f"AI 提出 {len(result['investigations'])} 项候选身份调查，"
        f"其中 {int(plan.get('checked_count') or 0)} 项已检查，"
        f"{int(plan.get('validated_count') or 0)} 项通过，"
        f"{int(plan.get('issue_count') or 0)} 项发现问题。"
    )
    result["ai_investigation_plan"] = {
        **dict(plan),
        "validation_summary": dict(plan.get("validation_summary") or {}),
    }
    return result


def _passed_candidate_completeness_evidence(
    item: Any,
) -> tuple[int, int] | None:
    """Return full-scan key facts only when a candidate actually passed."""

    if not isinstance(item, Mapping):
        return None
    if str(item.get("kind") or "").strip() != "key_candidate":
        return None
    if str(item.get("status") or "").strip().casefold() != "passed":
        return None
    metrics = item.get("metrics")
    if not isinstance(metrics, Mapping):
        return None
    key_fields = [str(field).strip() for field in item.get("key_fields") or [] if str(field).strip()]
    row_count = int(metrics.get("row_count") or 0)
    if (
        not key_fields
        or row_count <= 0
        or "empty_key_row_count" not in metrics
        or "duplicate_row_count" not in metrics
    ):
        return None
    if any(
        int(metrics.get(metric_key) or 0) > 0
        for metric_key in (
            "empty_key_row_count",
            "duplicate_row_count",
            "duplicate_group_count",
        )
    ):
        return None
    return row_count, len(key_fields)


def _is_authoritative_completeness(profile: Any) -> bool:
    """Recognize a deterministic full-scan completeness fact."""

    if not isinstance(profile, Mapping):
        return False
    if profile.get("score") is None:
        return False
    if str(profile.get("status") or "").strip().casefold() in {
        "not_checked",
        "error",
        "failed",
    }:
        return False
    execution_mode = str(profile.get("execution_mode") or "").strip().casefold()
    if execution_mode == "targeted_key_aggregate":
        return False
    evidence_basis = str(profile.get("evidence_basis") or "").strip().casefold()
    if evidence_basis in {"source_constraint", "source_aggregate", "persisted_full_scan", "columnar_full_scan", "business_rule", "reference_dataset", "reconciliation"}:
        return True
    if evidence_basis in {"sample_proxy", "model_hypothesis"}:
        return False
    if str(profile.get("scan_scope") or "").strip().casefold() != "full":
        return False
    if any(token in execution_mode for token in ("spill", "aggregate", "pushdown", "columnar")):
        return True
    return "total_fields" in profile and "missing_fields" in profile


__all__ = [
    "merge_validated_quality_investigations",
    "plan_and_validate_quality_investigations",
]
