"""Project-scoped execution-chain queries over platform facts and local traces."""

from __future__ import annotations

import json
import hashlib
import mimetypes
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun
from app.models.ai_runtime import (
    ConversationMessage,
    ConversationSession,
    ConversationTimelineEvent,
)
from app.models.ai_observability import AIExecutionSpanIndex, AIModelUsageLedger, AITraceIndex
from services.ai_runtime.deepagents_event_adapter import (
    BUILTIN_TOOL_DISPLAY_LABELS,
    MAX_REASONING_CHARS_PER_TURN,
)
from services.ai_runtime.conversation_usage import decode_speed, speed_summary
from services.ai_runtime.observability.mlflow_adapter import normalize_span_id
from services.ai_runtime.observability.redaction import redact_payload
from services.ai_runtime.quality_policy import (
    PLATFORM_QUALITY_CRITERIA,
    QUALITY_CRITERION_CONTRACT_ID,
    QUALITY_CRITERION_CONTRACT_LABEL,
)
from services.ai_runtime.skill_packages import SkillPackageResolver
from services.ai_runtime.workspace_paths import (
    project_workspace_root,
    resolve_workspace_root,
)
from services.tools.assets import ToolAssetResolver


_TOOL_ASSET_RESOLVER = ToolAssetResolver()


class ExecutionChainNotFound(LookupError):
    pass


@dataclass(frozen=True)
class ExecutionArtifactFile:
    path: Path
    filename: str
    media_type: str
    size_bytes: int


async def list_execution_chains(
    session: AsyncSession,
    *,
    project_id: int,
    conversation_id: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    query = (
        select(AITraceIndex)
        .where(AITraceIndex.project_id == project_id)
        .order_by(AITraceIndex.created_at.desc(), AITraceIndex.id.desc())
        .limit(max(1, min(int(limit or 20), 100)))
    )
    if conversation_id:
        query = query.where(AITraceIndex.conversation_id == conversation_id)
    trace_result = await session.execute(query)
    traces = list(trace_result.scalars().all())
    user_messages = await _user_messages_for_traces(
        session,
        traces=traces,
        project_id=project_id,
    )
    # 轮次列表直接带出每轮的输出速度/首 token：弹框要画"整段会话的速度趋势"，
    # 不能等用户逐轮点开才有数据（口径仍走 conversation_usage，不在这里另算）。
    usage_by_trace: dict[str, list[AIModelUsageLedger]] = {}
    if traces:
        ledger_rows = (
            await session.execute(
                select(AIModelUsageLedger)
                .where(
                    AIModelUsageLedger.root_trace_id.in_(
                        [trace.root_trace_id for trace in traces]
                    )
                )
                .order_by(
                    AIModelUsageLedger.created_at.asc(),
                    AIModelUsageLedger.id.asc(),
                )
            )
        ).scalars().all()
        for row in ledger_rows:
            usage_by_trace.setdefault(str(row.root_trace_id or ""), []).append(row)
    items: list[dict[str, Any]] = []
    for trace in traces:
        agent_result = await session.execute(
            select(AIAgentRun)
            .where(AIAgentRun.root_trace_id == trace.root_trace_id)
            .order_by(AIAgentRun.sequence.asc(), AIAgentRun.created_at.asc())
        )
        items.append(
            {
                "trace": _trace_dto(trace),
                "user_message": user_messages.get(_trace_message_key(trace)),
                "agents": [_agent_dto(agent) for agent in agent_result.scalars().all()],
                "speed": speed_summary(usage_by_trace.get(str(trace.root_trace_id or ""), [])),
            }
        )
    return {"items": items, "total": len(items)}


async def get_execution_chain(
    session: AsyncSession,
    *,
    root_trace_id: str,
    project_id: int,
    observability: Any,
) -> dict[str, Any]:
    trace_result = await session.execute(
        select(AITraceIndex).where(
            AITraceIndex.root_trace_id == root_trace_id,
            AITraceIndex.project_id == project_id,
        )
    )
    trace = trace_result.scalar_one_or_none()
    if trace is None:
        raise ExecutionChainNotFound(root_trace_id)
    user_message = (
        await _user_messages_for_traces(
            session,
            traces=[trace],
            project_id=project_id,
        )
    ).get(_trace_message_key(trace))

    agent_result = await session.execute(
        select(AIAgentRun)
        .where(AIAgentRun.root_trace_id == root_trace_id)
        .order_by(AIAgentRun.sequence.asc(), AIAgentRun.created_at.asc())
    )
    agents = list(agent_result.scalars().all())
    usage_result = await session.execute(
        select(AIModelUsageLedger)
        .where(AIModelUsageLedger.root_trace_id == root_trace_id)
        .order_by(AIModelUsageLedger.created_at.asc())
    )
    usage_rows = list(usage_result.scalars().all())

    span_index_result = await session.execute(
        select(AIExecutionSpanIndex)
        .where(AIExecutionSpanIndex.root_trace_id == root_trace_id)
        .order_by(AIExecutionSpanIndex.sequence.asc(), AIExecutionSpanIndex.created_at.asc())
    )
    span_index_rows = list(span_index_result.scalars().all())

    if span_index_rows:
        payload_availability = await _indexed_payload_availability(
            rows=span_index_rows,
            trace=trace,
            observability=observability,
        )
        spans = [_indexed_span_dto(row) for row in span_index_rows]
        usage_dtos = [_usage_dto(row) for row in usage_rows]
        model_attribution = await _attach_model_connections(
            session,
            usage_rows=usage_rows,
            usage_dtos=usage_dtos,
        )
        return {
            "trace": _trace_dto(trace),
            "user_message": user_message,
            "agents": [_agent_dto(agent) for agent in agents],
            "tree": _build_execution_tree(
                agents=agents,
                spans=spans,
                usage_rows=usage_rows,
            ),
            "spans": spans,
            "agent_transcripts": _agent_transcripts(agents=agents, spans=spans),
            "token_summary": _token_summary(usage_rows),
            "token_usage": usage_dtos,
            # 本轮输出速度/首 token（解码口径，与对话框底部统计条同源）。
            "speed": speed_summary(usage_rows),
            # 本轮用的是哪条模型档案/连接（同名模型多地址时靠它区分）
            "model_attribution": model_attribution,
            "capabilities": {
                "full_payload": payload_availability["full_payload"],
                "artifacts": any(int(row.artifact_count or 0) > 0 for row in span_index_rows),
            },
            "observability": {
                "status": payload_availability["status"],
                "source": payload_availability["source"],
                "error": payload_availability["error"],
            },
        }

    raw_trace: dict[str, Any] = {"status": trace.observability_status, "spans": []}
    if trace.mlflow_trace_id:
        try:
            raw = await observability.read_trace(trace.mlflow_trace_id)
            if isinstance(raw, dict):
                raw_trace = raw
        except Exception as exc:  # pragma: no cover - adapter-specific failures
            raw_trace = {"status": "degraded", "spans": [], "error": str(exc)}

    token_usage = [_usage_dto(row) for row in usage_rows]
    model_attribution = await _attach_model_connections(
        session,
        usage_rows=usage_rows,
        usage_dtos=token_usage,
    )
    spans = _span_dtos(raw_trace)
    if not spans:
        timeline_events = await _timeline_events(
            session,
            conversation_id=trace.conversation_id,
            source_message_id=trace.source_message_id,
        )
        spans = _fallback_span_dtos(
            trace=trace,
            agents=agents,
            usage_rows=usage_rows,
            timeline_events=timeline_events,
        )
    return {
        "trace": _trace_dto(trace),
        "user_message": user_message,
        "agents": [_agent_dto(agent) for agent in agents],
        "tree": _build_execution_tree(
            agents=agents,
            spans=spans,
            usage_rows=usage_rows,
        ),
        "spans": spans,
            "agent_transcripts": _agent_transcripts(agents=agents, spans=spans),
        "token_summary": _token_summary(usage_rows),
        "token_usage": token_usage,
        "speed": speed_summary(usage_rows),
        "model_attribution": model_attribution,
        "capabilities": {
            "full_payload": bool(_span_dtos(raw_trace)),
            "artifacts": any(_span_artifacts(span) for span in spans),
        },
        "observability": {
            "status": trace.observability_status,
            "source": "mlflow" if _span_dtos(raw_trace) else "platform_rebuild",
            "error": str(raw_trace.get("error") or "") or None,
        },
    }


async def get_execution_span_detail(
    session: AsyncSession,
    *,
    root_trace_id: str,
    span_id: str,
    project_id: int,
    observability: Any,
) -> dict[str, Any]:
    trace = (
        await session.execute(
            select(AITraceIndex).where(
                AITraceIndex.root_trace_id == root_trace_id,
                AITraceIndex.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if trace is None:
        raise ExecutionChainNotFound(root_trace_id)

    span_index = (
        await session.execute(
            select(AIExecutionSpanIndex).where(
                AIExecutionSpanIndex.root_trace_id == root_trace_id,
                AIExecutionSpanIndex.span_id == span_id,
            )
        )
    ).scalar_one_or_none()
    usage = (
        await session.execute(
            select(AIModelUsageLedger).where(
                AIModelUsageLedger.root_trace_id == root_trace_id,
                or_(
                    AIModelUsageLedger.span_id == span_id,
                    AIModelUsageLedger.usage_id == span_id,
                ),
            )
        )
    ).scalar_one_or_none()

    raw_span: dict[str, Any] | None = None
    raw_trace: dict[str, Any] = {}
    read_error: str | None = None
    if trace.mlflow_trace_id:
        try:
            raw = await observability.read_trace(trace.mlflow_trace_id)
            raw_trace = raw if isinstance(raw, dict) else {}
            read_error = str(raw_trace.get("error") or "")[:400] or None
            raw_span = next(
                (
                    item
                    for item in _span_dtos(raw_trace)
                    if normalize_span_id(item.get("span_id")) == normalize_span_id(span_id)
                ),
                None,
            )
        except Exception as exc:  # pragma: no cover - adapter-specific failures
            read_error = str(exc)[:400]

    indexed_detail = _indexed_span_dto(span_index) if span_index is not None else None
    if raw_span is not None:
        detail = raw_span
        if indexed_detail is not None:
            detail = {
                **indexed_detail,
                **raw_span,
                "attributes": {
                    **(indexed_detail.get("attributes") or {}),
                    **(raw_span.get("attributes") or {}),
                },
            }
            if _row_has_full_payload(span_index):
                # MLflow can contain a partial export even when the collector
                # persisted the complete redacted request/response locally.
                # Keep its timing and attributes, but never let empty payload
                # fields hide the platform's complete copy.
                if span_index.input_payload is not None:
                    detail["inputs"] = indexed_detail.get("inputs")
                if span_index.output_payload is not None:
                    detail["outputs"] = indexed_detail.get("outputs")
    elif span_index is not None:
        detail = indexed_detail
    else:
        agent_result = await session.execute(
            select(AIAgentRun)
            .where(AIAgentRun.root_trace_id == root_trace_id)
            .order_by(AIAgentRun.sequence.asc(), AIAgentRun.created_at.asc())
        )
        usage_result = await session.execute(
            select(AIModelUsageLedger)
            .where(AIModelUsageLedger.root_trace_id == root_trace_id)
            .order_by(AIModelUsageLedger.created_at.asc())
        )
        agents = list(agent_result.scalars().all())
        usage_rows = list(usage_result.scalars().all())
        fallback = _fallback_span_dtos(
            trace=trace,
            agents=agents,
            usage_rows=usage_rows,
            timeline_events=await _timeline_events(
                session,
                conversation_id=trace.conversation_id,
                source_message_id=trace.source_message_id,
            ),
        )
        detail = next(
            (item for item in fallback if str(item.get("span_id") or "") == span_id),
            None,
        )
        if detail is None:
            raise ExecutionChainNotFound(f"{root_trace_id}:{span_id}")

    token_usage = _usage_dto(usage) if usage is not None else None
    if token_usage is not None:
        # 节点详情只有一条用量：同样挂上"用了哪条连接"（前端 Token 页的「模型/连接」行读它）
        await _attach_model_connections(
            session,
            usage_rows=[usage],
            usage_dtos=[token_usage],
        )
    if token_usage:
        detail = {
            **detail,
            "token_usage": token_usage,
            "attributes": {
                **(detail.get("attributes") or {}),
                **{
                    key: value
                    for key, value in token_usage.items()
                    if key.endswith("_tokens") or key in {"call_kind", "measurement_type", "ttft_ms"}
                },
            },
        }
    model_interaction = _model_interaction_dto(detail)
    full_payload = raw_span is not None or _row_has_full_payload(span_index)
    interaction_capabilities = _interaction_capabilities(
        detail,
        model_interaction=model_interaction,
        full_payload=full_payload,
    )
    return {
        "span": redact_payload(detail),
        "token_usage": token_usage,
        "model_interaction": redact_payload(model_interaction) if model_interaction else None,
        "capabilities": {
            "full_payload": full_payload,
            "artifacts": bool(_span_artifacts(detail)),
            **(
                {"interaction": interaction_capabilities}
                if interaction_capabilities is not None
                else {}
            ),
        },
        "observability": {
            "status": "available" if full_payload else "degraded",
            "source": "mlflow" if raw_span is not None else "span_index",
            "error": read_error,
        },
    }


async def get_execution_artifact_file(
    session: AsyncSession,
    *,
    root_trace_id: str,
    artifact_id: str,
    project_id: int,
) -> ExecutionArtifactFile:
    trace = (
        await session.execute(
            select(AITraceIndex).where(
                AITraceIndex.root_trace_id == root_trace_id,
                AITraceIndex.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if trace is None:
        raise ExecutionChainNotFound(root_trace_id)
    span_rows = list(
        (
            await session.execute(
                select(AIExecutionSpanIndex)
                .where(AIExecutionSpanIndex.root_trace_id == root_trace_id)
                .order_by(AIExecutionSpanIndex.sequence.asc())
            )
        ).scalars().all()
    )
    match: dict[str, Any] | None = None
    match_row: Any = None
    for row in span_rows:
        match = next(
            (
                item
                for item in _artifact_descriptors(row)
                if item["artifact_id"] == artifact_id
            ),
            None,
        )
        if match is not None:
            match_row = row
            break
    if match is None:
        raise ExecutionChainNotFound(f"{root_trace_id}:{artifact_id}")

    # 用户 2026-09-25：工作区按**会话**隔离，产物归属看这条 span 的会话；
    # 历史 trace（会话工作区之前产生的）回落到项目共享/历史工作区。
    conversation_id = str(getattr(match_row, "conversation_id", "") or "").strip()
    workspace_root = resolve_workspace_root(project_id, conversation_id or None)
    artifacts_root = (workspace_root / "artifacts").resolve()
    target = (workspace_root / Path(str(match["relative_path"]))).resolve()
    if not target.is_relative_to(artifacts_root) or not target.is_file():
        legacy_root = project_workspace_root(project_id)
        legacy_artifacts = (legacy_root / "artifacts").resolve()
        legacy_target = (legacy_root / Path(str(match["relative_path"]))).resolve()
        if legacy_target.is_relative_to(legacy_artifacts) and legacy_target.is_file():
            target = legacy_target
        else:
            raise ExecutionChainNotFound(f"{root_trace_id}:{artifact_id}")
    return ExecutionArtifactFile(
        path=target,
        filename=str(match["name"]),
        media_type=str(match["media_type"]),
        size_bytes=target.stat().st_size,
    )


async def _timeline_events(
    session: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str | None,
) -> list[ConversationTimelineEvent]:
    """Read structured, user-safe runtime events for platform span fallback."""
    result = await session.execute(
        select(ConversationTimelineEvent)
        .where(ConversationTimelineEvent.conversation_id == conversation_id)
        .order_by(ConversationTimelineEvent.sequence.asc())
        .limit(5000)
    )
    rows = list(result.scalars().all())
    if not source_message_id:
        return rows
    expected = str(source_message_id)
    matched: list[ConversationTimelineEvent] = []
    for row in rows:
        payload = row.event_data if isinstance(row.event_data, dict) else {}
        row_message_id = str(row.message_id or "")
        event_source_id = str(payload.get("source_message_id") or "")
        if row_message_id == expected or event_source_id == expected:
            matched.append(row)
    return matched


async def _user_messages_for_traces(
    session: AsyncSession,
    *,
    traces: list[AITraceIndex],
    project_id: int,
) -> dict[tuple[str, str], dict[str, Any]]:
    keys = {
        _trace_message_key(trace)
        for trace in traces
        if trace.conversation_id and trace.source_message_id
    }
    if not keys:
        return {}

    conversation_ids = {conversation_id for conversation_id, _ in keys}
    message_ids = {message_id for _, message_id in keys}
    result = await session.execute(
        select(ConversationMessage, ConversationSession.conversation_id)
        .join(
            ConversationSession,
            ConversationSession.id == ConversationMessage.conversation_pk_id,
        )
        .where(
            ConversationSession.project_id == project_id,
            ConversationSession.conversation_id.in_(conversation_ids),
            ConversationMessage.message_id.in_(message_ids),
            ConversationMessage.role == "user",
        )
    )
    messages: dict[tuple[str, str], dict[str, Any]] = {}
    for message, conversation_id in result.all():
        key = (str(conversation_id or ""), str(message.message_id or ""))
        if key not in keys:
            continue
        messages[key] = redact_payload(
            {
                "message_id": message.message_id,
                "content": message.content,
                "message_type": message.message_type,
                "created_at": _json_value(message.created_at),
            }
        )
    return messages


def _trace_message_key(trace: AITraceIndex) -> tuple[str, str]:
    return (
        str(trace.conversation_id or ""),
        str(trace.source_message_id or ""),
    )


def _trace_dto(trace: AITraceIndex) -> dict[str, Any]:
    return {
        "root_trace_id": trace.root_trace_id,
        "project_id": trace.project_id,
        "conversation_id": trace.conversation_id,
        "turn_id": trace.turn_id,
        "source_message_id": trace.source_message_id,
        "execution_id": trace.execution_id,
        "module": trace.module,
        "status": trace.status,
        "observability_status": trace.observability_status,
        "span_count": int(trace.span_count or 0),
        "started_at": _utc_json_value(trace.started_at),
        "completed_at": _utc_json_value(trace.completed_at),
    }


def _agent_dto(agent: AIAgentRun) -> dict[str, Any]:
    return {
        "agent_run_id": agent.agent_run_id,
        "parent_agent_run_id": agent.parent_agent_run_id,
        "agent_key": agent.agent_key,
        "agent_role": agent.agent_role,
        "display_name": agent.display_name,
        "turn_id": agent.turn_id,
        "iteration": int(agent.iteration or 0),
        "sequence": int(agent.sequence or 0),
        "can_receive_user_input": bool(agent.can_receive_user_input),
        "status": agent.status,
        "stage": agent.stage,
        "queued_at": _utc_json_value(agent.queued_at),
        "claimed_at": _utc_json_value(agent.claimed_at),
        "finished_at": _utc_json_value(agent.finished_at),
        "error_code": agent.error_code,
        "error_summary": agent.error_summary,
    }


def _indexed_span_dto(row: AIExecutionSpanIndex) -> dict[str, Any]:
    token_summary = row.token_summary if isinstance(row.token_summary, dict) else {}
    attributes = row.attributes if isinstance(row.attributes, dict) else {}
    artifacts = _artifact_descriptors(row)
    safe_attributes = {
        key: value
        for key, value in attributes.items()
        if key not in {"artifact_refs", "artifacts", "created_files", "files"}
    }
    has_full_payload = _row_has_full_payload(row)
    inputs = (
        row.input_payload
        if has_full_payload and row.input_payload is not None
        else row.input_preview
    )
    outputs = (
        row.output_payload
        if has_full_payload and row.output_payload is not None
        else row.output_preview
    )
    return redact_payload(
        {
            "span_id": row.span_id,
            "parent_span_id": row.parent_span_id,
            "name": row.name,
            "span_type": str(row.span_kind or "event").upper(),
            "status": row.status,
            "start_time": _utc_json_value(row.started_at or row.created_at),
            "end_time": _utc_json_value(row.ended_at or row.updated_at or row.created_at),
            "duration_ms": row.duration_ms,
            "inputs": inputs,
            "outputs": outputs,
            "artifacts": [
                {key: value for key, value in item.items() if key != "relative_path"}
                for item in artifacts
            ],
            "attributes": {
                **safe_attributes,
                **token_summary,
                "agent_run_id": row.agent_run_id,
                "agent_key": row.agent_key,
                "agent_role": row.agent_role,
                "iteration_index": int(row.iteration_index or 0),
                "sequence": int(row.sequence or 0),
                "artifact_count": int(row.artifact_count or 0),
                "has_full_payload": has_full_payload,
                "fallback_source": "platform_span_index",
            },
            "error": {"code": row.error_code} if row.error_code else None,
        }
    )


def _row_has_full_payload(row: AIExecutionSpanIndex | None) -> bool:
    return bool(row is not None and getattr(row, "payload_complete", False))


async def _indexed_payload_availability(
    *,
    rows: list[AIExecutionSpanIndex],
    trace: AITraceIndex,
    observability: Any,
) -> dict[str, Any]:
    missing_local_payload = [row for row in rows if not _row_has_full_payload(row)]
    if not missing_local_payload:
        return {
            "full_payload": True,
            "status": trace.observability_status,
            "source": "span_index",
            "error": None,
        }

    read_trace = getattr(observability, "read_trace", None)
    if not trace.mlflow_trace_id or not callable(read_trace):
        return {
            "full_payload": False,
            "status": "degraded",
            "source": "span_index",
            "error": None,
        }

    try:
        raw = await read_trace(trace.mlflow_trace_id)
        raw_trace = raw if isinstance(raw, dict) else {}
    except Exception as exc:  # pragma: no cover - adapter-specific failures
        return {
            "full_payload": False,
            "status": "degraded",
            "source": "span_index+mlflow",
            "error": str(exc)[:400],
        }

    exported_span_ids = {
        normalize_span_id(span.get("span_id"))
        for span in _span_dtos(raw_trace)
        if span.get("span_id")
    }
    full_payload = all(
        normalize_span_id(row.span_id) in exported_span_ids
        for row in missing_local_payload
    )
    return {
        "full_payload": full_payload,
        "status": trace.observability_status if full_payload else "degraded",
        "source": "span_index+mlflow",
        "error": str(raw_trace.get("error") or "")[:400] or None,
    }


def _seeded_subagent_item(
    *,
    item_id: str,
    event_kind: str,
    name: str,
    sender_role: str,
    content: str,
    sequence: int,
    created_at: Any = None,
) -> dict[str, Any]:
    """构造一条「非 span 来源」的子 Agent transcript 条目。

    子代理的派发内容与最终结论存在子 Run 的 runtime_metrics 里（它们的
    逐步 span 未必被采集到），这里统一投影成与 span 条目同构的 item，
    前端 tab 才能像主 Agent 一样渲染。
    """
    return {
        "id": item_id,
        "span_id": None,
        "event_kind": event_kind,
        "sequence": sequence,
        "iteration": 0,
        "grading_run_id": None,
        "status": "completed",
        "name": name,
        "sender_role": sender_role,
        "content": content,
        "display_content": content,
        "input": None,
        "input_summary": None,
        "output": content,
        "output_summary": content[:400],
        "error": None,
        "tool_key": None,
        "tool_display_name": None,
        "duration_ms": None,
        "result": None,
        "criteria": [],
        "display_criteria": [],
        "created_at": created_at,
        "_derived_grader_response": False,
    }


def _agent_transcripts(
    *,
    agents: list[AIAgentRun],
    spans: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Project every non-primary Agent Run into the shared conversation contract."""
    dynamic_agents = {
        str(agent.agent_run_id)
        for agent in agents
        if str(getattr(agent, "agent_role", None) or "").strip().lower()
        != "primary"
        or getattr(agent, "parent_agent_run_id", None)
    }
    transcripts: dict[str, dict[str, Any]] = {
        agent_id: {
            "agent_run_id": agent_id,
            "read_only": True,
            "agent_role": str(getattr(agent, "agent_role", None) or "specialist"),
            "agent_key": getattr(agent, "agent_key", None),
            "display_name": getattr(agent, "display_name", None),
            "parent_agent_run_id": getattr(agent, "parent_agent_run_id", None),
            "status": getattr(agent, "status", None) or "unknown",
            "stage": getattr(agent, "stage", None),
            "can_receive_user_input": bool(
                getattr(agent, "can_receive_user_input", False)
            ),
            "items": [],
        }
        for agent in agents
        if (agent_id := str(agent.agent_run_id)) in dynamic_agents
    }
    # 子代理的最终结论随 subagent_completed 落到它的 runtime_metrics。即便它的
    # 逐步 span 没被采集到，子 Agent tab 也至少能看到子代理产出的结论，而不是
    # 打开一片空白（2026-09-13）。
    # 结论要**等 span 处理完之后**再决定是否补种：子代理的模型 span 通常带出同一份
    # 报告，先种下去就与 span 条目重复（线上实测子 tab 同一份 1925 字报告出现两遍）。
    pending_conclusions: list[tuple[str, str, Any]] = []
    for agent in agents:
        transcript = transcripts.get(str(agent.agent_run_id))
        if transcript is None:
            continue
        metrics = getattr(agent, "runtime_metrics", None)
        metrics = metrics if isinstance(metrics, dict) else {}
        delegation = str(metrics.get("subagent_delegation") or "").strip()
        final_text = str(metrics.get("subagent_final_text") or "").strip()
        role = transcript.get("agent_role") or "specialist"
        # 派发给子代理的内容排在最前：tab 里要先看到「它收到了什么」，再看到结论。
        if delegation:
            transcript["items"].append(
                _seeded_subagent_item(
                    item_id=f"subagent-delegation:{agent.agent_run_id}",
                    event_kind="task_assignment",
                    name="派发给子代理的内容",
                    sender_role="primary",
                    content=delegation,
                    sequence=1,
                    created_at=getattr(agent, "created_at", None),
                )
            )
        if final_text:
            pending_conclusions.append(
                (
                    str(agent.agent_run_id),
                    final_text,
                    getattr(agent, "finished_at", None),
                )
            )
    # 写入侧兜底（2026-09-13）：子 Agent 的 span 在它自己的子 Run 行对采集器可见
    # 之前，会被回落成主 Agent（`collector._subagent_scope` 查不到就返回 None），
    # 但 span 的 `langchain_metadata.data_gov_agent_role` 仍保留 `subagent:*` 身份。
    # 读取时按角色重新归属，否则子 Agent tab 永远看不到自己的工具卡片。
    # 同一 trace 里同角色有多个子 Run 时不猜，保持原归属。
    role_scoped_agents: dict[str, str] = {}
    ambiguous_roles: set[str] = set()
    for agent_id, transcript in transcripts.items():
        transcript_role = str(transcript.get("agent_role") or "").strip().lower()
        if not transcript_role.startswith("subagent:"):
            continue
        if transcript_role in role_scoped_agents:
            ambiguous_roles.add(transcript_role)
        else:
            role_scoped_agents[transcript_role] = agent_id
    for ambiguous_role in ambiguous_roles:
        role_scoped_agents.pop(ambiguous_role, None)

    # 精确路径（2026-09-13）：每次委派的 `task` 工具 span 有自己的 LangGraph 命名空间
    # （`tools:<X>`，span_id 就是 `tool:<子 Run agent_key 后缀>`），而子代理自己的 span
    # 命名空间是 `tools:<X>|tools:<Y>`。据此可以把 span 精确归属到**具体某一次**委派：
    # 同角色并行派发、或子 Run 行在采集器看来还没出现（首个 span 抢跑）时，都能归对。
    namespace_scoped_agents: dict[str, str] = {}
    for agent_id, transcript in transcripts.items():
        agent_key = str(transcript.get("agent_key") or "")
        if not agent_key.startswith("subagent:"):
            continue
        delegated_run_id = agent_key.split(":", 1)[1]
        for span in spans:
            if str(span.get("span_id") or "") != f"tool:{delegated_run_id}":
                continue
            span_metadata = (span.get("attributes") or {}).get("langchain_metadata")
            namespace = str(
                (span_metadata or {}).get("langgraph_checkpoint_ns")
                if isinstance(span_metadata, dict)
                else ""
            ).strip()
            if namespace:
                namespace_scoped_agents[agent_id] = namespace
            break

    def _namespace_owner(span_namespace: str) -> str:
        """返回 span 所属委派的子 Run（取最长匹配的 task 命名空间）。"""

        if not span_namespace:
            return ""
        best_agent = ""
        best_length = -1
        for candidate_agent, task_namespace in namespace_scoped_agents.items():
            if span_namespace == task_namespace:
                continue
            if span_namespace.startswith(f"{task_namespace}|") and len(task_namespace) > best_length:
                best_agent = candidate_agent
                best_length = len(task_namespace)
        return best_agent

    grader_response_counts: dict[str, int] = {}
    reasoning_chars_by_agent: dict[str, int] = {}
    for position, span in enumerate(spans):
        attributes = span.get("attributes") if isinstance(span.get("attributes"), dict) else {}
        agent_id = str(attributes.get("agent_run_id") or "")
        span_metadata = attributes.get("langchain_metadata")
        span_metadata = span_metadata if isinstance(span_metadata, dict) else {}
        if agent_id not in dynamic_agents:
            precise_owner = _namespace_owner(
                str(span_metadata.get("langgraph_checkpoint_ns") or "").strip()
            )
            if precise_owner:
                agent_id = precise_owner
        if agent_id not in dynamic_agents:
            span_role = str(span_metadata.get("data_gov_agent_role") or "").strip().lower()
            agent_id = role_scoped_agents.get(span_role, "")
        if agent_id not in dynamic_agents:
            continue
        span_type = str(span.get("span_type") or "").strip().lower()
        event_kind = str(attributes.get("transcript_event_kind") or "").strip().lower()
        structured_grader_response = (
            _structured_grader_response(span)
            if str(transcripts[agent_id].get("agent_role") or "").lower() == "quality"
            else None
        )
        grader_response_iteration: int | None = None
        if structured_grader_response is not None:
            event_kind = "review_response"
            grader_response_iteration = grader_response_counts.get(agent_id, 0)
            grader_response_counts[agent_id] = grader_response_iteration + 1
        elif not event_kind:
            if span_type == "quality_agent":
                event_kind = "review_response"
            elif span_type in {"tool", "python", "bash"}:
                event_kind = "tool"
            else:
                event_kind = "assistant_message"
        if event_kind == "model_call":
            continue
        safe_input = _agent_transcript_input(event_kind, span.get("inputs"))
        safe_output = (
            structured_grader_response
            if structured_grader_response is not None
            else _transcript_safe_payload(span.get("outputs"))
        )
        if event_kind == "assistant_message" and not _transcript_visible_text(
            safe_output
        ):
            continue
        grading_run_id = str(
            attributes.get("grading_run_id")
            or (
                span.get("inputs", {}).get("grading_run_id")
                if isinstance(span.get("inputs"), dict)
                else ""
            )
            or ""
        )
        output_summary = (
            _quality_tool_output_summary(safe_output)
            if event_kind == "tool"
            else None
        )
        if event_kind == "tool" and output_summary is None:
            output_summary = _quality_tool_output_summary(attributes.get("tool_output_summary"))
        if event_kind == "tool" and output_summary is None:
            output_summary = _quality_tool_output_summary_from_truncated(safe_output)
        tool_key = str(
            attributes.get("tool_key") or span.get("tool_key") or ""
        ).strip()
        tool_display_name = None
        if event_kind == "tool":
            tool_display_name, _ = _tool_display_identity(
                tool_key=tool_key,
                raw_name=str(span.get("name") or "").strip(),
            )
            output_summary = _localized_quality_tool_summary(
                output_summary,
                tool_key=tool_key,
                tool_display_name=tool_display_name,
            )
        result = str(
            safe_output.get("result")
            if isinstance(safe_output, dict)
            else ""
        ).strip().lower()
        criteria = (
            list(structured_grader_response.get("criteria") or [])
            if structured_grader_response is not None
            else _quality_transcript_criteria(span)
        )
        content = _agent_transcript_content(
            event_kind=event_kind,
            iteration=(
                grader_response_iteration
                if grader_response_iteration is not None
                else int(attributes.get("iteration_index") or 0)
            ),
            safe_input=safe_input,
            safe_output=safe_output,
            result=result,
        )
        sequence_value = int(attributes.get("sequence") or position)
        iteration_value = (
            grader_response_iteration
            if grader_response_iteration is not None
            else int(attributes.get("iteration_index") or 0)
        )
        # 子代理的推理过程与主 Agent 归一化：同一份 provider 推理文本（DeepSeek 的
        # `additional_kwargs.reasoning_content` / OpenAI 的 reasoning summary 块），
        # 投影成 `assistant_reasoning_delta` 契约的同构 item，排在本次模型输出之前。
        # **思考关闭时不再只看"有没有推理文本"**：内网 OpenAI 兼容网关会忽略
        # `chat_template_kwargs.enable_thinking=false`，provider 照样回 reasoning_content，
        # 主 Agent 实时链路按 `reasoning_enabled` 抑制，子代理必须用同一开关，
        # 否则子 Agent tab 仍显示「已完成思考」（见 _transcript_reasoning_enabled）。
        if event_kind == "assistant_message" and _transcript_reasoning_enabled(span):
            reasoning_text, reasoning_source = _transcript_reasoning_text(span.get("outputs"))
            if reasoning_text:
                remaining = MAX_REASONING_CHARS_PER_TURN - reasoning_chars_by_agent.get(
                    agent_id, 0
                )
                if remaining > 0:
                    clipped = reasoning_text[:remaining]
                    reasoning_chars_by_agent[agent_id] = (
                        reasoning_chars_by_agent.get(agent_id, 0) + len(clipped)
                    )
                    transcripts[agent_id]["items"].append(
                        _reasoning_transcript_item(
                            span_id=str(span.get("span_id") or f"transcript:{position}"),
                            content=clipped,
                            source_kind=reasoning_source,
                            truncated=len(clipped) < len(reasoning_text),
                            sequence=sequence_value,
                            iteration=iteration_value,
                            created_at=span.get("start_time") or span.get("end_time"),
                        )
                    )
        item = {
            "id": str(span.get("span_id") or f"transcript:{position}"),
            "span_id": span.get("span_id"),
            "event_kind": event_kind,
            "sequence": sequence_value,
            "iteration": iteration_value,
            "grading_run_id": grading_run_id or None,
            "status": span.get("status") or "unknown",
            "name": span.get("name") or event_kind,
            "sender_role": (
                "primary"
                if event_kind in {"review_request", "task_assignment", "agent_request"}
                else transcripts[agent_id]["agent_role"]
            ),
            "content": content,
            "display_content": _quality_transcript_display_content(
                event_kind=event_kind,
                content=content,
                result=result,
                criteria=criteria,
            ),
            "input": safe_input,
            "input_summary": safe_input if event_kind == "tool" else None,
            "output": safe_output,
            "output_summary": output_summary,
            "error": span.get("error"),
            "tool_key": tool_key or None,
            "tool_display_name": tool_display_name,
            "duration_ms": span.get("duration_ms"),
            "result": result or None,
            "criteria": criteria,
            "display_criteria": _quality_transcript_display_criteria(criteria),
            "created_at": span.get("start_time") or span.get("end_time"),
            "_derived_grader_response": structured_grader_response is not None,
        }
        transcripts[agent_id]["items"].append(item)
    # span 处理完后再补种子代理结论：只有当 tab 里还没有任何一条 assistant_message
    # 与它逐字相同时才补（子代理的模型 span 常带出同一份报告，重复会让人以为跑了两轮）。
    for agent_id, final_text, finished_at in pending_conclusions:
        transcript = transcripts.get(agent_id)
        if transcript is None:
            continue
        if any(
            str(item.get("event_kind") or "") == "assistant_message"
            and str(item.get("content") or "").strip() == final_text
            for item in transcript["items"]
        ):
            continue
        transcript["items"].append(
            _seeded_subagent_item(
                item_id=f"subagent-final:{agent_id}",
                event_kind="assistant_message",
                name="子代理结论",
                sender_role=str(transcript.get("agent_role") or "specialist"),
                content=final_text,
                sequence=10_000,
                created_at=finished_at,
            )
        )
    for transcript in transcripts.values():
        if str(transcript.get("agent_role") or "").strip().lower() == "quality":
            transcript["items"] = _normalize_quality_transcript_iterations(
                transcript["items"]
            )
        canonical_request_iterations = {
            int(item.get("iteration") or 0)
            for item in transcript["items"]
            if item.get("event_kind")
            in {"review_request", "task_assignment", "agent_request"}
            and not str(item.get("grading_run_id") or "").startswith(
                "quality_model:"
            )
        }
        transcript["items"] = [
            item
            for item in transcript["items"]
            if not (
                item.get("event_kind") in {"review_request", "task_assignment", "agent_request"}
                and str(item.get("grading_run_id") or "").startswith(
                    "quality_model:"
                )
                and int(item.get("iteration") or 0)
                in canonical_request_iterations
            )
        ]
        transcript["items"].sort(key=_transcript_item_sort_key)
        transcript["items"] = [
            redact_payload(
                {
                    key: value
                    for key, value in item.items()
                    if key != "_derived_grader_response"
                }
            )
            for item in transcript["items"]
        ]
    return transcripts


def _structured_grader_response(span: dict[str, Any]) -> dict[str, Any] | None:
    assistant = _assistant_response(span.get("outputs"))
    for raw_call in assistant.get("tool_calls") or []:
        call = _normalize_tool_call(raw_call)
        if not isinstance(call, dict):
            continue
        if str(call.get("name") or "").strip().casefold() != "graderresponse":
            continue
        args = call.get("args")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        if not isinstance(args, dict):
            continue
        result = str(args.get("result") or "").strip().lower()
        if result not in {
            "satisfied",
            "needs_revision",
            "failed",
            "grader_error",
            "max_iterations_reached",
        }:
            continue
        criteria = args.get("criteria")
        return {
            "result": result,
            "explanation": str(args.get("explanation") or "").strip(),
            "criteria": list(criteria) if isinstance(criteria, list) else [],
        }
    return None


def _normalize_quality_transcript_iterations(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    derived_responses = sorted(
        (
            item
            for item in items
            if item.get("event_kind") == "review_response"
            and item.get("_derived_grader_response") is True
        ),
        key=lambda item: int(item.get("iteration") or 0),
    )
    if not derived_responses:
        return items

    derived_by_iteration = {
        int(item.get("iteration") or 0): item for item in derived_responses
    }
    canonical_by_iteration = {
        int(item.get("iteration") or 0): item
        for item in items
        if item.get("event_kind") == "review_response"
        and item.get("_derived_grader_response") is not True
    }
    for iteration, canonical in canonical_by_iteration.items():
        derived = derived_by_iteration.get(iteration)
        if derived is None:
            continue
        for key in (
            "content",
            "display_content",
            "result",
            "criteria",
            "display_criteria",
        ):
            if canonical.get(key) in (None, "", []):
                canonical[key] = derived.get(key)

    boundaries = [
        (
            int(item.get("iteration") or 0),
            _transcript_timestamp_value(item.get("created_at")),
        )
        for item in derived_responses
    ]
    timed_boundaries = [item for item in boundaries if item[1] is not None]
    for item in items:
        if item.get("event_kind") not in {"assistant_message", "tool"}:
            continue
        timestamp = _transcript_timestamp_value(item.get("created_at"))
        if timestamp is None or not timed_boundaries:
            continue
        item["iteration"] = next(
            (
                iteration
                for iteration, boundary in timed_boundaries
                if timestamp <= boundary
            ),
            timed_boundaries[-1][0],
        )

    visible_responses = {
        iteration: canonical_by_iteration.get(iteration, derived)
        for iteration, derived in derived_by_iteration.items()
    }
    for iteration, response in visible_responses.items():
        preceding_sequences = [
            int(item.get("sequence") or 0)
            for item in items
            if int(item.get("iteration") or 0) == iteration
            and item.get("event_kind") in {"assistant_message", "tool"}
        ]
        if preceding_sequences:
            response["sequence"] = max(
                int(response.get("sequence") or 0),
                max(preceding_sequences) + 1,
            )

    return [
        item
        for item in items
        if not (
            item.get("_derived_grader_response") is True
            and int(item.get("iteration") or 0) in canonical_by_iteration
        )
    ]


def _transcript_timestamp_value(value: Any) -> float | None:
    if isinstance(value, datetime):
        return value.timestamp()
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _quality_tool_output_summary(value: Any) -> dict[str, Any] | None:
    payload = _nested_json_mapping(value)
    if not payload:
        return None
    summary = str(payload.get("summary") or "").strip()
    if not summary:
        return None
    result: dict[str, Any] = {"summary": summary[:1000]}
    status = str(payload.get("status") or "").strip()
    if status:
        result["status"] = status[:80]
    if isinstance(payload.get("success"), bool):
        result["success"] = payload["success"]
    return {
        key: result[key]
        for key in ("status", "success", "summary")
        if key in result
    }


def _localized_quality_tool_summary(
    summary: dict[str, Any] | None,
    *,
    tool_key: str,
    tool_display_name: str | None,
) -> dict[str, Any] | None:
    if not summary:
        return summary
    text = str(summary.get("summary") or "").strip()
    if tool_key and text == f"{tool_key} 执行完成":
        return {
            **summary,
            "summary": f"{tool_display_name or tool_key}已完成",
        }
    return summary


def _nested_json_mapping(value: Any, *, depth: int = 0) -> dict[str, Any]:
    if depth > 4:
        return {}
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped[0] not in "[{":
            return {}
        try:
            return _nested_json_mapping(json.loads(stripped), depth=depth + 1)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
    if not isinstance(value, dict):
        return {}
    if str(value.get("summary") or "").strip():
        return value
    for key in ("content", "preview", "output", "result", "data"):
        nested = _nested_json_mapping(value.get(key), depth=depth + 1)
        if nested:
            return nested
    return {}


def _quality_tool_output_summary_from_truncated(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    preview = value.get("preview")
    if not isinstance(preview, str) or "summary" not in preview:
        return None
    normalized = preview
    for _ in range(3):
        normalized = normalized.replace('\\"', '"')
    match = re.search(
        r'"summary"\s*:\s*"((?:\\.|[^"\\])*)"',
        normalized,
    )
    if not match:
        return None
    try:
        summary = json.loads(f'"{match.group(1)}"')
    except (TypeError, ValueError, json.JSONDecodeError):
        summary = match.group(1)
    summary = str(summary or "").strip()
    if not summary:
        return None
    result: dict[str, Any] = {"summary": summary[:1000]}
    status_match = re.search(
        r'"status"\s*:\s*"((?:\\.|[^"\\])*)"',
        normalized,
    )
    if status_match:
        result["status"] = status_match.group(1)[:80]
    success_match = re.search(r'"success"\s*:\s*(true|false)', normalized)
    if success_match:
        result["success"] = success_match.group(1) == "true"
    return {
        key: result[key]
        for key in ("status", "success", "summary")
        if key in result
    }


def _quality_transcript_criteria(span: dict[str, Any]) -> list[Any]:
    output = span.get("outputs") if isinstance(span.get("outputs"), dict) else {}
    attributes = span.get("attributes") if isinstance(span.get("attributes"), dict) else {}
    criteria = output.get("criteria") if isinstance(output.get("criteria"), list) else None
    if criteria is None:
        criteria = attributes.get("criteria") if isinstance(attributes.get("criteria"), list) else []
    return list(criteria)


def _quality_transcript_display_content(
    *,
    event_kind: str,
    content: str,
    result: str,
    criteria: list[Any],
) -> str:
    if event_kind != "review_response" or not content or _is_primarily_chinese(content):
        return content
    passed_count = sum(
        1
        for criterion in criteria
        if isinstance(criterion, dict) and criterion.get("passed") is True
    )
    failed_count = sum(
        1
        for criterion in criteria
        if isinstance(criterion, dict) and criterion.get("passed") is False
    )
    total_count = len(criteria)
    lead = {
        "satisfied": "本轮质检已通过",
        "needs_revision": "本轮质检需要主 Agent 修订",
        "failed": "本轮质检未通过",
        "grader_error": "质检执行失败",
        "max_iterations_reached": "本轮质检需要主 Agent 修订",
    }.get(result, "本轮质检已完成")
    if total_count:
        lead = (
            f"{lead}：共 {total_count} 项标准，"
            f"{passed_count} 项通过，{failed_count} 项未通过。"
        )
    else:
        lead = f"{lead}。"
    return f"{lead}原始质检说明已保留在执行链技术详情中。"


def _quality_transcript_display_criteria(criteria: list[Any]) -> list[dict[str, Any]]:
    criterion_labels = _quality_criterion_label_index()
    display: list[dict[str, Any]] = []
    for index, criterion in enumerate(criteria, start=1):
        item = criterion if isinstance(criterion, dict) else {}
        explicit_label = str(item.get("label") or "").strip()
        raw_name = str(
            item.get("name")
            or item.get("criterion")
            or (criterion if isinstance(criterion, str) else "")
        ).strip()
        explicit_id = str(item.get("id") or item.get("key") or "").strip()
        criterion_id = explicit_id or (
            raw_name if raw_name and not _is_primarily_chinese(raw_name) else ""
        )
        statement = str(item.get("statement") or "").strip()
        raw_detail = str(
            item.get("detail")
            or item.get("gap")
            or item.get("explanation")
            or item.get("reason")
            or ""
        ).strip()
        label = next(
            (
                candidate
                for candidate in (
                    explicit_label,
                    criterion_labels.get(criterion_id, ""),
                    raw_name,
                    statement,
                )
                if _is_primarily_chinese(candidate)
            ),
            f"质检标准 {index}",
        )
        display.append(
            {
                "id": criterion_id or f"criterion-{index}",
                "label": label,
                "technical_name": None,
                "detail": raw_detail if _is_primarily_chinese(raw_detail) else "",
                "passed": item.get("passed") if isinstance(item.get("passed"), bool) else None,
            }
        )
    return display


@lru_cache(maxsize=1)
def _quality_criterion_label_index() -> dict[str, str]:
    """Load user-facing criterion labels from governed Skill facts."""

    labels = {
        str(item.get("id") or "").strip(): str(item.get("label") or "").strip()
        for item in PLATFORM_QUALITY_CRITERIA
        if str(item.get("id") or "").strip()
        and str(item.get("label") or "").strip()
    }
    labels[QUALITY_CRITERION_CONTRACT_ID] = QUALITY_CRITERION_CONTRACT_LABEL
    try:
        packages = SkillPackageResolver().list_packages()
    except (OSError, ValueError):
        return labels
    for package in packages:
        policy = package.quality_policy if isinstance(package.quality_policy, dict) else {}
        candidates = [
            *(policy.get("criteria") or []),
            *(policy.get("support_criteria") or []),
        ]
        for override in (policy.get("action_overrides") or {}).values():
            if isinstance(override, dict):
                candidates.extend(override.get("criteria") or [])
        for criterion in candidates:
            if not isinstance(criterion, dict):
                continue
            criterion_id = str(criterion.get("id") or criterion.get("name") or "").strip()
            label = str(criterion.get("label") or "").strip()
            if criterion_id and label:
                labels.setdefault(criterion_id, label)
    return labels


def _is_primarily_chinese(value: Any) -> bool:
    text = str(value or "")
    chinese_count = len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]", text))
    latin_count = len(re.findall(r"[A-Za-z]", text))
    return chinese_count >= 2 and (latin_count == 0 or chinese_count * 5 >= latin_count)


def _agent_transcript_input(event_kind: str, value: Any) -> Any:
    if event_kind == "assistant_message":
        return None
    if event_kind in {
        "review_request",
        "review_response",
        "task_assignment",
        "agent_request",
    }:
        mapping = value if isinstance(value, dict) else {}
        return {
            key: mapping[key]
            for key in (
                "grading_run_id",
                "iteration",
                "request_summary",
                "task",
                "content",
                "messages",
            )
            if key in mapping
        }
    return _transcript_safe_payload(value)


def _agent_transcript_content(
    *,
    event_kind: str,
    iteration: int,
    safe_input: Any,
    safe_output: Any,
    result: str,
) -> str:
    if event_kind in {"review_request", "task_assignment", "agent_request"}:
        summary = (
            str(
                safe_input.get("request_summary")
                or safe_input.get("task")
                or safe_input.get("content")
                or ""
            ).strip()
            if isinstance(safe_input, dict)
            else ""
        )
        if summary:
            return summary
        if event_kind == "review_request":
            return f"请审查主 Agent 第 {max(iteration, 0) + 1} 轮输出。"
        return ""
    if event_kind == "assistant_message":
        return _transcript_visible_text(safe_output)
    if event_kind == "review_response":
        visible = _transcript_visible_text(safe_output)
        if visible:
            return visible
        return {
            "satisfied": "本轮评审通过。",
            "needs_revision": "本轮评审需要主 Agent 修订。",
            "failed": "本轮评审未通过。",
            "grader_error": "质检执行失败。",
            "max_iterations_reached": "质检已达到最大复检次数。",
        }.get(result, "")
    return ""


def _transcript_item_sort_key(item: dict[str, Any]) -> tuple[int, int, int, int, str]:
    """子 Agent transcript 的稳定排序。

    - 每个迭代里「派发/评审请求」固定在最前、「评审结论/完成」固定在最后（既有契约）；
    - 其余条目按真实事件顺序（span sequence）排列，同一 span 内**推理过程排在模型输出
      之前**——与主 Agent 时间线一致，且不会把所有推理堆到整个 tab 的最前面。
    """

    kind = str(item.get("event_kind") or "")
    if kind in {"review_request", "task_assignment", "agent_request"}:
        bucket = 0
    elif kind in {"review_response", "done"}:
        bucket = 2
    else:
        bucket = 1
    return (
        int(item.get("iteration") or 0),
        bucket,
        int(item.get("sequence") or 0),
        0 if kind == "reasoning" else 1,
        str(item.get("id") or ""),
    )


def _reasoning_transcript_item(
    *,
    span_id: str,
    content: str,
    source_kind: str,
    truncated: bool,
    sequence: int,
    iteration: int,
    created_at: Any = None,
) -> dict[str, Any]:
    """把子代理的推理过程投影成与主 Agent 同构的 transcript item。

    `event_kind="reasoning"`，前端 `agentTranscript.ts` 再把它还原成
    `assistant_reasoning_delta` 运行时事件，渲染组件与主 Agent 完全一致。
    """

    return {
        "id": f"reasoning:{span_id}",
        "span_id": span_id,
        "event_kind": "reasoning",
        "sequence": sequence,
        "iteration": iteration,
        "grading_run_id": None,
        "status": "completed",
        "name": "推理过程",
        "sender_role": "specialist",
        "content": content,
        "display_content": content,
        "input": None,
        "input_summary": None,
        "output": None,
        "output_summary": None,
        "error": None,
        "tool_key": None,
        "tool_display_name": None,
        "duration_ms": None,
        "result": None,
        "criteria": [],
        "display_criteria": [],
        "source_kind": source_kind,
        "truncated": truncated,
        "created_at": created_at,
        "_derived_grader_response": False,
    }


def _transcript_reasoning_enabled(span: dict[str, Any]) -> bool:
    """这一轮模型调用到底开没开思考——与主 Agent 事件适配器同口径的判据。

    `reasoning_enabled=False`（系统设置「思考深度」= none）时，主 Agent 的实时链路
    （`deepagents_kernel` 的 `_reasoning_delta_event`）直接丢弃推理增量；子代理的
    transcript 也必须丢弃，否则会出现"主 Agent 不显示思考、子 Agent 还在显示"。
    优先读 span 如实记录的开关；没有记录（老 span / 未接采集）时按原行为放行。
    """

    inputs = span.get("inputs")
    mapping = inputs if isinstance(inputs, dict) else {}
    parameters = mapping.get("request_parameters")
    if not isinstance(parameters, dict):
        return True
    value = parameters.get("reasoning_enabled")
    if isinstance(value, bool):
        return value
    effort = str(parameters.get("reasoning_effort") or "").strip().lower()
    if effort:
        return effort not in {"none", "off", "disabled"}
    return True


def _transcript_reasoning_text(output: Any) -> tuple[str, str]:
    """从模型输出里取推理文本，规则与主 Agent 的事件适配器保持一致。

    - DeepSeek/LiteLLM：`additional_kwargs.reasoning_content`
    - OpenAI Responses：content 里 `type=reasoning` 的 summary 文本

    返回 `(文本, source_kind)`；没有推理内容时返回空串（思考深度配成 none 时即如此）。
    """

    if not isinstance(output, dict):
        return "", ""
    additional = output.get("additional_kwargs")
    if isinstance(additional, dict):
        value = additional.get("reasoning_content")
        if isinstance(value, str) and value:
            return value, "provider_reasoning_content"
    content = output.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if str(block.get("type") or "").strip().lower() != "reasoning":
                continue
            summary = block.get("summary")
            if not isinstance(summary, list):
                continue
            for item in summary:
                if not isinstance(item, dict):
                    continue
                if str(item.get("type") or "").strip().lower() != "summary_text":
                    continue
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        if parts:
            return "".join(parts), "provider_reasoning_summary"
    return "", ""


def _transcript_safe_payload(value: Any, *, key: str = "") -> Any:
    normalized_key = str(key or "").strip().lower().replace("-", "_")
    if normalized_key in {
        "system",
        "system_prompt",
        "hidden_reasoning",
        "reasoning",
        "thinking",
    }:
        return None
    if isinstance(value, dict):
        return {
            str(item_key): _transcript_safe_payload(item_value, key=str(item_key))
            for item_key, item_value in value.items()
            if str(item_key).strip().lower().replace("-", "_")
            not in {"system", "system_prompt", "hidden_reasoning", "reasoning", "thinking"}
        }
    if isinstance(value, list):
        return [
            _transcript_safe_payload(item)
            for item in value
            if not (
                isinstance(item, dict)
                and str(item.get("type") or "").strip().lower()
                in {"reasoning", "thinking", "analysis"}
            )
        ]
    if isinstance(value, str) and len(value) >= 3 and value[1:3] in {":\\", ":/"}:
        return "[PATH_REDACTED]"
    return value


def _transcript_visible_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        visible = [_transcript_visible_text(item) for item in value]
        return next((item for item in reversed(visible) if item), "")
    if not isinstance(value, dict):
        return ""
    messages = value.get("messages")
    if isinstance(messages, list):
        visible_messages = [
            _transcript_visible_text(message.get("content"))
            for message in messages
            if isinstance(message, dict)
            and str(message.get("role") or "").strip().lower()
            not in {"system", "developer"}
        ]
        message_text = next(
            (item for item in reversed(visible_messages) if item),
            "",
        )
        if message_text:
            return message_text
    for field in ("content", "text", "explanation", "summary"):
        visible = _transcript_visible_text(value.get(field))
        if visible:
            return visible
    return ""


def _build_execution_tree(
    *,
    agents: list[AIAgentRun],
    spans: list[dict[str, Any]],
    usage_rows: list[AIModelUsageLedger],
) -> list[dict[str, Any]]:
    agent_nodes: dict[str, dict[str, Any]] = {}
    agent_order: dict[str, int] = {}
    usage_by_agent: dict[str, list[AIModelUsageLedger]] = {}
    usage_by_span: dict[str, AIModelUsageLedger] = {}
    for usage in usage_rows:
        usage_by_agent.setdefault(str(usage.agent_run_id or ""), []).append(usage)
        raw_span_id = str(usage.span_id or "").strip()
        if raw_span_id:
            usage_by_span[raw_span_id] = usage
            usage_by_span[normalize_span_id(raw_span_id)] = usage
    primary_run_id = next(
        (
            str(agent.agent_run_id)
            for agent in agents
            if str(agent.agent_role or "").lower() == "primary"
        ),
        str(agents[0].agent_run_id) if agents else "",
    )
    for agent in agents:
        run_id = str(agent.agent_run_id or "")
        if not run_id:
            continue
        agent_order[run_id] = int(agent.sequence or 0)
        node = {
            "id": f"agent:{run_id}",
            "span_id": f"agent:{run_id}",
            "kind": "agent",
            "name": agent.display_name or agent.agent_role or "Agent",
            "status": agent.status or "unknown",
            "agent_run_id": run_id,
            "agent_key": agent.agent_key,
            "agent_role": agent.agent_role,
            "parent_agent_run_id": agent.parent_agent_run_id,
            "sequence": int(agent.sequence or 0),
            "iteration": int(agent.iteration or 0),
            "can_receive_user_input": bool(agent.can_receive_user_input),
            "children": [],
        }
        agent_usage = usage_by_agent.get(run_id, [])
        if agent_usage:
            node["token_summary"] = _token_summary(agent_usage)
            node["token_scope"] = "agent_direct"
        agent_nodes[run_id] = node

    roots: list[dict[str, Any]] = []
    for agent in agents:
        run_id = str(agent.agent_run_id or "")
        node = agent_nodes.get(run_id)
        if node is None:
            continue
        parent_run_id = str(agent.parent_agent_run_id or "")
        if not parent_run_id and run_id != primary_run_id:
            parent_run_id = primary_run_id
        parent = agent_nodes.get(parent_run_id)
        if parent is not None and parent is not node:
            parent["children"].append(node)
        else:
            roots.append(node)

    span_nodes: dict[str, dict[str, Any]] = {}
    span_agent_ids: dict[str, str] = {}
    for position, span in enumerate(spans):
        span_id = str(span.get("span_id") or f"span:{position}")
        attributes = span.get("attributes") if isinstance(span.get("attributes"), dict) else {}
        agent_run_id = str(attributes.get("agent_run_id") or "")
        if span_id == f"agent:{agent_run_id}" and agent_run_id in agent_nodes:
            continue
        span_agent_ids[span_id] = agent_run_id
        kind = _span_kind(span.get("span_type"))
        display_name, technical_name = _span_display_identity(
            span=span,
            kind=kind,
            agent_run_id=agent_run_id,
            agent_nodes=agent_nodes,
            usage_by_span=usage_by_span,
        )
        node = {
            "id": span_id,
            "span_id": span_id,
            "parent_span_id": span.get("parent_span_id"),
            "kind": kind,
            "name": span.get("name") or span.get("span_type") or "执行节点",
            "display_name": display_name,
            "technical_name": technical_name,
            "status": span.get("status") or "unknown",
            "duration_ms": span.get("duration_ms"),
            "start_time": span.get("start_time"),
            "end_time": span.get("end_time"),
            "agent_run_id": agent_run_id or None,
            "agent_role": attributes.get("agent_role"),
            "iteration_index": int(attributes.get("iteration_index") or 0),
            "sequence": int(attributes.get("sequence") or position),
            "has_full_payload": bool(attributes.get("has_full_payload")),
            "token_summary": {
                key: value
                for key, value in attributes.items()
                if key.endswith("_tokens")
            },
            "children": [],
        }
        span_nodes[span_id] = node

    unattached_span_roots: list[dict[str, Any]] = []
    for span_id, node in span_nodes.items():
        parent_span_id = str(node.get("parent_span_id") or "")
        parent_span = span_nodes.get(parent_span_id)
        if parent_span is not None and parent_span is not node:
            parent_span["children"].append(node)
            continue
        agent_run_id = span_agent_ids.get(span_id) or primary_run_id
        parent_agent = agent_nodes.get(agent_run_id)
        if parent_agent is not None:
            parent_agent["children"].append(node)
        else:
            unattached_span_roots.append(node)

    if not roots:
        roots = unattached_span_roots
    else:
        roots.extend(unattached_span_roots)
    _sort_tree(roots, agent_order=agent_order)
    return roots


def _span_display_identity(
    *,
    span: dict[str, Any],
    kind: str,
    agent_run_id: str,
    agent_nodes: dict[str, dict[str, Any]],
    usage_by_span: dict[str, AIModelUsageLedger],
) -> tuple[str, str | None]:
    raw_name = str(span.get("name") or "").strip()
    attributes = span.get("attributes") if isinstance(span.get("attributes"), dict) else {}
    if kind == "llm":
        raw_span_id = str(span.get("span_id") or "").strip()
        usage = usage_by_span.get(raw_span_id)
        if usage is None and raw_span_id:
            usage = usage_by_span.get(normalize_span_id(raw_span_id))
        model_name = str(
            (getattr(usage, "model_name", None) if usage is not None else None)
            or attributes.get("model_name")
            or attributes.get("model")
            or span.get("model_name")
            or span.get("model")
            or ""
        ).strip()
        agent_name = str((agent_nodes.get(agent_run_id) or {}).get("name") or "").strip()
        agent_role = str(
            attributes.get("agent_role")
            or (getattr(usage, "agent_role", None) if usage is not None else None)
            or ""
        ).strip().lower()
        if not agent_name:
            agent_name = {
                "primary": "主 Agent",
                "quality": "质检 Agent",
                "background": "后台 Agent",
                "evaluation": "评估 Agent",
            }.get(agent_role, "Agent")
        return f"{agent_name} 模型调用", model_name or None

    if kind in {"tool", "retriever", "python", "bash"}:
        langchain_metadata = (
            attributes.get("langchain_metadata")
            if isinstance(attributes.get("langchain_metadata"), dict)
            else {}
        )
        tool_key = str(
            attributes.get("tool_key")
            or langchain_metadata.get("tool_key")
            or langchain_metadata.get("ls_tool_name")
            or span.get("tool_key")
            or raw_name
            or ""
        ).strip()
        return _tool_display_identity(tool_key=tool_key, raw_name=raw_name)

    fallback = raw_name or str(span.get("span_type") or "执行节点")
    return fallback, None


def _tool_display_identity(*, tool_key: str, raw_name: str = "") -> tuple[str, str | None]:
    asset = _TOOL_ASSET_RESOLVER.resolve(tool_key)
    asset_name = str(
        (asset.metadata.get("name") if asset is not None else "") or ""
    ).strip()
    display_name = (
        asset_name
        or BUILTIN_TOOL_DISPLAY_LABELS.get(tool_key)
        or (raw_name if _contains_chinese(raw_name) else "工具调用")
    )
    technical_name = tool_key if tool_key and tool_key != display_name else None
    return display_name, technical_name


def _contains_chinese(value: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in str(value or ""))


def _sort_tree(nodes: list[dict[str, Any]], *, agent_order: dict[str, int]) -> None:
    nodes.sort(
        key=lambda node: (
            int(node.get("sequence") or agent_order.get(str(node.get("agent_run_id") or ""), 0)),
            str(node.get("id") or ""),
        )
    )
    for node in nodes:
        children = node.get("children")
        if isinstance(children, list):
            _sort_tree(children, agent_order=agent_order)


def _span_kind(value: Any) -> str:
    normalized = str(value or "event").strip().lower()
    if normalized in {"agent", "subagent"} or normalized.endswith("_agent"):
        return "quality" if normalized == "quality_agent" else "agent"
    if normalized in {"llm", "chat_model"}:
        return "llm"
    if normalized in {"python", "bash", "tool", "retriever", "evaluation", "event"}:
        return normalized
    return "event"


def _model_interaction_dto(span: dict[str, Any]) -> dict[str, Any] | None:
    if _span_kind(span.get("span_type")) != "llm":
        return None
    inputs = span.get("inputs")
    input_mapping = dict(inputs) if isinstance(inputs, dict) else {}
    raw_messages = input_mapping.get("messages")
    if raw_messages is None and isinstance(inputs, list):
        raw_messages = inputs
    messages = _model_messages(raw_messages)
    tools = input_mapping.get("tools")
    if not isinstance(tools, list):
        invocation_params = input_mapping.get("invocation_params")
        tools = (
            invocation_params.get("tools")
            if isinstance(invocation_params, dict)
            and isinstance(invocation_params.get("tools"), list)
            else []
        )
    tool_choice = input_mapping.get("tool_choice")
    if tool_choice is None and isinstance(input_mapping.get("invocation_params"), dict):
        tool_choice = input_mapping["invocation_params"].get("tool_choice")
    role_counts = {"system": 0, "user": 0, "assistant": 0, "tool": 0, "other": 0}
    for message in messages:
        role = str(message.get("role") or "other")
        role_counts[role if role in role_counts else "other"] += 1
    try:
        context_chars = len(json.dumps(messages, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        context_chars = 0
    return {
        "messages": messages,
        "message_count": len(messages),
        "message_counts": role_counts,
        "context_chars": context_chars,
        "tools": tools,
        "tool_count": len(tools),
        "tool_choice": tool_choice,
        "request_parameters": input_mapping.get("request_parameters") or {},
        "context_budget": input_mapping.get("context_budget") or {},
        "assistant": _assistant_response(span.get("outputs")),
    }


def _interaction_capabilities(
    span: dict[str, Any],
    *,
    model_interaction: dict[str, Any] | None,
    full_payload: bool,
) -> dict[str, str] | None:
    if _span_kind(span.get("span_type")) != "llm":
        return None
    if full_payload:
        return {"context": "full", "tools": "full", "assistant": "full"}
    if model_interaction is None:
        return {"context": "unavailable", "tools": "unavailable", "assistant": "unavailable"}
    return {"context": "preview", "tools": "preview", "assistant": "preview"}


def _model_messages(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    messages = value
    if len(messages) == 1 and isinstance(messages[0], list):
        messages = messages[0]
    result: list[dict[str, Any]] = []
    role_aliases = {
        "human": "user",
        "humanmessage": "user",
        "ai": "assistant",
        "aimessage": "assistant",
        "systemmessage": "system",
        "toolmessage": "tool",
    }
    for position, item in enumerate(messages):
        if isinstance(item, dict):
            message = dict(item)
        else:
            message = {"content": item}
        raw_role = str(message.get("role") or message.get("type") or "").strip().lower()
        role = role_aliases.get(raw_role, raw_role or "other")
        message["role"] = role
        message.setdefault("sequence", position)
        result.append(message)
    return result


def _assistant_response(value: Any) -> dict[str, Any]:
    payload = _unwrap_assistant_payload(value)
    if not isinstance(payload, dict):
        return {"content": payload if payload is not None else "", "tool_calls": []}
    result = dict(payload)
    tool_calls = result.get("tool_calls")
    if not isinstance(tool_calls, list):
        additional_kwargs = result.get("additional_kwargs")
        tool_calls = (
            additional_kwargs.get("tool_calls")
            if isinstance(additional_kwargs, dict)
            and isinstance(additional_kwargs.get("tool_calls"), list)
            else []
        )
    result["tool_calls"] = [_normalize_tool_call(item) for item in tool_calls]
    response_metadata = result.get("response_metadata")
    generation_info = result.get("generation_info")
    llm_output = result.get("llm_output")
    finish_reason = result.get("finish_reason") or result.get("stop_reason")
    for metadata in (response_metadata, generation_info, llm_output):
        if finish_reason:
            break
        if isinstance(metadata, dict):
            finish_reason = metadata.get("finish_reason") or metadata.get("stop_reason")
    if finish_reason:
        result["finish_reason"] = finish_reason
    result.setdefault("content", result.get("text") or "")
    return result


def _unwrap_assistant_payload(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    if isinstance(value.get("message"), dict):
        return {
            **value["message"],
            **{key: item for key, item in value.items() if key != "message"},
        }
    generations = value.get("generations")
    if isinstance(generations, list) and generations:
        first = generations[0]
        if isinstance(first, list) and first:
            first = first[0]
        if isinstance(first, dict) and isinstance(first.get("message"), dict):
            return {
                **first["message"],
                **{key: item for key, item in first.items() if key != "message"},
                **(
                    {"llm_output": value["llm_output"]}
                    if isinstance(value.get("llm_output"), dict)
                    else {}
                ),
            }
        if isinstance(first, dict):
            return first
    return value


def _normalize_tool_call(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    result = dict(value)
    function = result.get("function")
    if isinstance(function, dict):
        result.setdefault("name", function.get("name"))
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except (TypeError, ValueError):
                pass
        result.setdefault("args", arguments)
    return result


def _span_dtos(raw_trace: dict[str, Any]) -> list[dict[str, Any]]:
    spans = raw_trace.get("spans")
    if not isinstance(spans, list):
        data = raw_trace.get("data") if isinstance(raw_trace.get("data"), dict) else {}
        spans = data.get("spans") if isinstance(data.get("spans"), list) else []
    result: list[dict[str, Any]] = []
    for raw_span in spans:
        if not isinstance(raw_span, dict):
            continue
        result.append(
            redact_payload(
                {
                    "span_id": normalize_span_id(raw_span.get("span_id")),
                    "parent_span_id": normalize_span_id(
                        raw_span.get("parent_span_id") or raw_span.get("parent_id")
                    ),
                    "name": raw_span.get("name"),
                    "span_type": raw_span.get("span_type") or raw_span.get("type"),
                    "status": raw_span.get("status"),
                    "start_time": raw_span.get("start_time") or raw_span.get("start_time_ns"),
                    "end_time": raw_span.get("end_time") or raw_span.get("end_time_ns"),
                    "duration_ms": raw_span.get("duration_ms"),
                    "inputs": raw_span.get("inputs") if "inputs" in raw_span else raw_span.get("input"),
                    "outputs": raw_span.get("outputs") if "outputs" in raw_span else raw_span.get("output"),
                    "attributes": raw_span.get("attributes") or {},
                    "error": raw_span.get("error"),
                }
            )
        )
    return result


def _fallback_span_dtos(
    *,
    trace: AITraceIndex,
    agents: list[AIAgentRun],
    usage_rows: list[AIModelUsageLedger],
    timeline_events: list[ConversationTimelineEvent],
) -> list[dict[str, Any]]:
    """Build a readable execution chain from platform facts when MLflow is empty."""
    spans: list[dict[str, Any]] = []
    agent_span_ids: dict[str, str] = {}
    reasoning_events = [
        row
        for row in timeline_events
        if str(
            (
                row.event_data.get("event_type")
                if isinstance(row.event_data, dict)
                else row.event_type
            )
            or row.event_type
            or ""
        ).lower()
        == "assistant_reasoning_completed"
    ]
    reasoning_previews = [
        _reasoning_preview(row.event_data if isinstance(row.event_data, dict) else {})
        for row in reasoning_events
    ]
    reasoning_previews = [preview for preview in reasoning_previews if preview not in (None, "", {})]

    for agent in agents:
        agent_run_id = str(agent.agent_run_id or "")
        if not agent_run_id:
            continue
        span_id = f"agent:{agent_run_id}"
        agent_span_ids[agent_run_id] = span_id
        spans.append(
            redact_payload(
                {
                    "span_id": span_id,
                    "parent_span_id": None,
                    "name": agent.display_name or agent.agent_role or "Agent",
                    "span_type": "AGENT" if agent.agent_role == "primary" else f"{str(agent.agent_role or 'agent').upper()}_AGENT",
                    "status": agent.status or "unknown",
                    "start_time": _utc_json_value(agent.queued_at or agent.claimed_at or agent.created_at),
                    "end_time": _utc_json_value(agent.finished_at or agent.updated_at),
                    "duration_ms": _duration_ms(agent.queued_at or agent.claimed_at or agent.created_at, agent.finished_at),
                    "inputs": {
                        "agent_key": agent.agent_key,
                        "agent_role": agent.agent_role,
                        "sequence": int(agent.sequence or 0),
                    },
                    "outputs": {
                        "status": agent.status,
                        "stage": agent.stage,
                        "error_code": agent.error_code,
                        "error_summary": agent.error_summary,
                    },
                    "attributes": {
                        "agent_run_id": agent_run_id,
                        "parent_agent_run_id": agent.parent_agent_run_id,
                        "can_receive_user_input": bool(agent.can_receive_user_input),
                        "fallback_source": "platform_agent_run",
                    },
                }
            )
        )

    default_agent_run_id = next(
        (str(agent.agent_run_id) for agent in agents if str(agent.agent_role or "").lower() == "primary"),
        next(iter(agent_span_ids), None),
    )
    default_parent = agent_span_ids.get(default_agent_run_id) if default_agent_run_id else next(iter(agent_span_ids.values()), None)
    for usage_index, row in enumerate(usage_rows):
        parent_span_id = agent_span_ids.get(str(row.agent_run_id or ""), default_parent)
        span_id = str(row.span_id or row.usage_id or f"usage:{row.id}")
        outputs = {
            "finish_reason": row.finish_reason,
            "error_code": row.error_code,
        }
        if usage_index < len(reasoning_previews):
            outputs["reasoning_preview"] = reasoning_previews[usage_index]
        spans.append(
            redact_payload(
                {
                    "span_id": span_id,
                    "parent_span_id": parent_span_id,
                    "name": row.model_name or "模型调用",
                    "span_type": "LLM",
                    "status": "error" if row.error_code else "completed",
                    "start_time": _utc_json_value(row.created_at),
                    "end_time": _utc_json_value(row.created_at),
                    "duration_ms": row.duration_ms,
                    "inputs": {
                        "provider": row.provider,
                        "model_name": row.model_name,
                        "call_kind": row.call_kind,
                    },
                    "outputs": outputs,
                    "attributes": {
                        "agent_run_id": row.agent_run_id,
                        "usage_id": row.usage_id,
                        "provider": row.provider,
                        "model_name": row.model_name,
                        "call_kind": row.call_kind,
                        "input_tokens": int(row.input_tokens or 0),
                        "output_tokens": int(row.output_tokens or 0),
                        "cache_read_tokens": int(row.cache_read_tokens or 0),
                        "cache_write_tokens": int(row.cache_write_tokens or 0),
                        "reasoning_tokens": int(row.reasoning_tokens or 0),
                        "reported_total_tokens": int(row.reported_total_tokens or 0),
                        "billable_total_tokens": int(row.billable_total_tokens or 0),
                        "measurement_type": row.measurement_type,
                        "ttft_ms": row.ttft_ms,
                        "fallback_source": "platform_token_ledger",
                    },
                }
            )
        )

    pending_tools: dict[str, tuple[ConversationTimelineEvent, dict[str, Any]]] = {}
    for row in timeline_events:
        event = row.event_data if isinstance(row.event_data, dict) else {}
        event_type = str(event.get("event_type") or row.event_type or "").lower()
        tool_call_id = str(event.get("tool_call_id") or "")
        if event_type == "tool_call_started" and tool_call_id:
            pending_tools[tool_call_id] = (row, event)
            continue
        if event_type in {"tool_call_finished", "tool_call_failed"} and tool_call_id:
            start_row, start_event = pending_tools.pop(tool_call_id, (None, {}))
            spans.append(
                _timeline_tool_span(
                    row,
                    event,
                    start_row=start_row,
                    start_event=start_event,
                    parent_span_id=default_parent,
                    agent_run_id=default_agent_run_id,
                )
            )
            continue
        if event_type == "assistant_reasoning_completed":
            continue
        if event_type in {"context_snapshot_created", "state_patch", "done"}:
            names = {
                "context_snapshot_created": "上下文快照",
                "state_patch": "运行状态更新",
                "done": "执行完成",
            }
            spans.append(
                _timeline_event_span(
                    row,
                    event,
                    name=names[event_type],
                    span_type="EVENT",
                    parent_span_id=default_parent,
                    agent_run_id=default_agent_run_id,
                )
            )

    if not usage_rows:
        for row, preview in zip(reasoning_events, reasoning_previews):
            event = row.event_data if isinstance(row.event_data, dict) else {}
            spans.append(
                _timeline_event_span(
                    row,
                    {**event, "content": preview},
                    name="推理记录",
                    span_type="EVENT",
                    parent_span_id=default_parent,
                    agent_run_id=default_agent_run_id,
                )
            )
    elif len(reasoning_previews) > len(usage_rows):
        llm_spans = [span for span in spans if span.get("span_type") == "LLM"]
        if llm_spans:
            outputs = llm_spans[-1].get("outputs")
            if not isinstance(outputs, dict):
                outputs = {}
                llm_spans[-1]["outputs"] = outputs
            existing = outputs.get("reasoning_preview")
            remaining = reasoning_previews[len(usage_rows) :]
            outputs["reasoning_preview"] = "\n\n".join(
                str(item) for item in ([existing] if existing else []) + remaining
            )

    for start_row, start_event in pending_tools.values():
        spans.append(
            _timeline_tool_span(
                start_row,
                {**start_event, "event_type": "tool_call_failed", "status": "failed", "success": False},
                start_row=None,
                start_event=start_event,
                parent_span_id=default_parent,
                agent_run_id=default_agent_run_id,
            )
        )

    return spans


def _timeline_tool_span(
    row: ConversationTimelineEvent,
    event: dict[str, Any],
    *,
    start_row: ConversationTimelineEvent | None,
    start_event: dict[str, Any],
    parent_span_id: str | None,
    agent_run_id: str | None,
) -> dict[str, Any]:
    event_type = str(event.get("event_type") or row.event_type or "tool_call_finished").lower()
    status = "error" if event_type == "tool_call_failed" or event.get("success") is False else str(event.get("status") or "completed")
    output = event.get("data")
    if output is None:
        output = event.get("result")
    if output is None:
        output = {"summary": event.get("summary"), "display": event.get("display")}
    return redact_payload(
        {
            "span_id": str(event.get("tool_call_id") or row.id),
            "parent_span_id": parent_span_id,
            "name": event.get("tool_name") or event.get("tool_key") or "工具调用",
            "span_type": "TOOL",
            "status": status,
            "start_time": _json_value(start_row.created_at if start_row else row.created_at),
            "end_time": _json_value(row.created_at),
            "duration_ms": _duration_ms(start_row.created_at if start_row else row.created_at, row.created_at),
            "inputs": _compact_value(start_event.get("args") or event.get("args") or {}),
            "outputs": _compact_value(output),
            "attributes": {
                "tool_call_id": event.get("tool_call_id"),
                "tool_key": event.get("tool_key") or event.get("tool_name"),
                "agent_run_id": agent_run_id,
                "sequence": row.sequence,
                "fallback_source": "conversation_timeline",
            },
            "error": _compact_value(event.get("error")) if event.get("error") else None,
        }
    )


def _timeline_event_span(
    row: ConversationTimelineEvent,
    event: dict[str, Any],
    *,
    name: str,
    span_type: str,
    parent_span_id: str | None,
    agent_run_id: str | None,
) -> dict[str, Any]:
    return redact_payload(
        {
            "span_id": f"timeline:{row.sequence}",
            "parent_span_id": parent_span_id,
            "name": name,
            "span_type": span_type,
            "status": event.get("status") or "completed",
            "start_time": _json_value(row.created_at),
            "end_time": _json_value(row.created_at),
            "inputs": _compact_value(event.get("patch") or event.get("args") or {}),
            "outputs": _compact_value(
                {
                    key: value
                    for key, value in event.items()
                    if key not in {"conversation_id", "source_message_id", "message_id", "parent_message_id"}
                }
            ),
            "attributes": {
                "event_type": event.get("event_type") or row.event_type,
                "agent_run_id": agent_run_id,
                "sequence": row.sequence,
                "fallback_source": "conversation_timeline",
            },
        }
    )


def _compact_value(value: Any, *, max_chars: int = 8000) -> Any:
    safe = redact_payload(value)
    if isinstance(safe, (str, int, float, bool)) or safe is None:
        return safe
    try:
        serialized = json.dumps(safe, ensure_ascii=False, default=str)
    except Exception:
        return str(safe)
    if len(serialized) <= max_chars:
        return safe
    return {"truncated": True, "preview": serialized[:max_chars]}


def _reasoning_preview(event: dict[str, Any]) -> Any:
    value = event.get("content") or event.get("reasoning") or event.get("summary")
    if value is None and isinstance(event.get("data"), dict):
        nested = event["data"]
        value = nested.get("content") or nested.get("reasoning") or nested.get("summary")
    return _compact_value(value, max_chars=4000)


def _span_artifacts(span: dict[str, Any]) -> list[Any]:
    direct = span.get("artifacts")
    if isinstance(direct, list):
        return direct
    attributes = span.get("attributes") if isinstance(span.get("attributes"), dict) else {}
    for key in ("artifact_refs", "artifacts", "created_files", "files"):
        value = attributes.get(key)
        if isinstance(value, list):
            return value
    outputs = span.get("outputs") if isinstance(span.get("outputs"), dict) else {}
    for key in ("artifact_refs", "artifacts", "created_files", "files"):
        value = outputs.get(key)
        if isinstance(value, list):
            return value
    return []


def _artifact_descriptors(row: AIExecutionSpanIndex) -> list[dict[str, Any]]:
    span = {
        "attributes": row.attributes if isinstance(row.attributes, dict) else {},
        "outputs": row.output_preview if isinstance(row.output_preview, dict) else {},
    }
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for reference in _span_artifacts(span):
        normalized = _normalize_artifact_reference(reference)
        if normalized is None:
            continue
        relative_path, name, media_type = normalized
        key = f"{row.root_trace_id}:{row.span_id}:{relative_path}"
        artifact_id = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        if artifact_id in seen:
            continue
        seen.add(artifact_id)
        result.append(
            {
                "artifact_id": artifact_id,
                "span_id": row.span_id,
                # 会话归属（用户 2026-09-25）：工作区按会话隔离，产物文件按这条 span 的会话去找；
                # 执行链 UI 用它标注/解释产物属于哪个会话（同一 trace 通常同一会话）。
                "conversation_id": str(getattr(row, "conversation_id", "") or ""),
                "name": name,
                "media_type": media_type,
                "relative_path": relative_path,
            }
        )
    return result


def _normalize_artifact_reference(reference: Any) -> tuple[str, str, str] | None:
    mapping = reference if isinstance(reference, dict) else {}
    raw_path = (
        mapping.get("path")
        or mapping.get("file_path")
        or mapping.get("workspace_path")
        or (reference if isinstance(reference, str) else None)
    )
    normalized = str(raw_path or "").strip().replace("\\", "/")
    marker = "/artifacts/"
    if marker in normalized:
        normalized = "artifacts/" + normalized.split(marker, 1)[1]
    elif normalized.startswith("/artifacts/"):
        normalized = normalized[1:]
    if not normalized.startswith("artifacts/"):
        return None
    path = PurePosixPath(normalized)
    if not path.parts or path.parts[0] != "artifacts" or ".." in path.parts:
        return None
    relative_path = path.as_posix()
    requested_name = str(mapping.get("name") or mapping.get("filename") or path.name)
    name = Path(requested_name).name.replace("\r", "").replace("\n", "") or path.name
    media_type = str(mapping.get("mime_type") or mapping.get("media_type") or "").strip()
    if not media_type:
        media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return relative_path, name, media_type


def _duration_ms(start: Any, end: Any) -> float | None:
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None
    return max(0.0, (end - start).total_seconds() * 1000)


def _endpoint_host(base_url: Any) -> str:
    """端点主机名（只给主机名，不给完整 URL / 任何凭据）。"""
    text = str(base_url or "").strip()
    if not text:
        return ""
    return text.split("://", 1)[-1].split("/", 1)[0]


async def _model_connection_map(
    session: AsyncSession,
    config_ids: set,
) -> dict:
    """`model_config_id` → 档案/连接展示信息（用于区分"同名模型、不同地址"）。"""
    from app.models import LLMConfig, LLMProvider

    ids = {int(value) for value in config_ids if value}
    if not ids:
        return {}
    configs = {
        config.id: config
        for config in (
            await session.execute(select(LLMConfig).where(LLMConfig.id.in_(ids)))
        ).scalars().all()
    }
    provider_ids = {
        int(config.provider_id)
        for config in configs.values()
        if getattr(config, "provider_id", None) is not None
    }
    providers = {}
    if provider_ids:
        providers = {
            provider.id: provider
            for provider in (
                await session.execute(
                    select(LLMProvider).where(LLMProvider.id.in_(provider_ids))
                )
            ).scalars().all()
        }
    result: dict = {}
    for config_id, config in configs.items():
        provider = providers.get(getattr(config, "provider_id", None))
        endpoint = getattr(provider, "base_url", None) or getattr(config, "base_url", None)
        result[config_id] = {
            "model_config_id": int(config.id),
            "model_label": str(config.name or config.model_name or ""),
            "model_name": str(config.model_name or ""),
            "connection_id": getattr(config, "provider_id", None),
            "connection_name": str(getattr(provider, "name", "") or ""),
            "endpoint_host": _endpoint_host(endpoint),
        }
    return result


async def _attach_model_connections(
    session: AsyncSession,
    *,
    usage_rows: list,
    usage_dtos: list,
) -> dict | None:
    """给每条用量明细补"用了哪条连接"，并返回本轮的模型归因（调用次数最多的那条档案）。"""
    connection_map = await _model_connection_map(
        session,
        {getattr(row, "model_config_id", None) for row in usage_rows},
    )
    for dto, row in zip(usage_dtos, usage_rows):
        dto["model_connection"] = connection_map.get(getattr(row, "model_config_id", None))
    counts: dict = {}
    for row in usage_rows:
        config_id = getattr(row, "model_config_id", None)
        if config_id:
            counts[int(config_id)] = counts.get(int(config_id), 0) + 1
    if not counts:
        return None
    dominant = max(counts.items(), key=lambda item: item[1])[0]
    attribution = dict(connection_map.get(dominant) or {})
    if not attribution:
        return None
    attribution["call_count"] = counts[dominant]
    return attribution


def _token_summary(rows: list[AIModelUsageLedger]) -> dict[str, int]:
    fields = (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_write_tokens",
        "reasoning_tokens",
        "reported_total_tokens",
        "billable_total_tokens",
    )
    return {
        "call_count": len(rows),
        **{
            field: sum(int(getattr(row, field, 0) or 0) for row in rows)
            for field in fields
        },
    }


def _usage_dto(row: AIModelUsageLedger) -> dict[str, Any]:
    return {
        "usage_id": row.usage_id,
        "agent_run_id": row.agent_run_id,
        "span_id": row.span_id,
        "provider": row.provider,
        "model_name": row.model_name,
        "call_kind": row.call_kind,
        "provider_request_id": row.provider_request_id,
        "input_tokens": int(row.input_tokens or 0),
        "output_tokens": int(row.output_tokens or 0),
        "cache_read_tokens": int(row.cache_read_tokens or 0),
        "cache_write_tokens": int(row.cache_write_tokens or 0),
        "reasoning_tokens": int(row.reasoning_tokens or 0),
        "reported_total_tokens": int(row.reported_total_tokens or 0),
        "billable_total_tokens": int(row.billable_total_tokens or 0),
        "measurement_type": row.measurement_type,
        "duration_ms": row.duration_ms,
        "ttft_ms": row.ttft_ms,
        # 单次调用的输出速度（解码口径，与底部统计条/监测中心同源）：
        # 输出 token ÷（耗时 − 首 token 等待）；缺计时样本时为 None。
        "output_tokens_per_second": decode_speed([row]),
        "finish_reason": row.finish_reason,
        "error_code": row.error_code,
        "created_at": _utc_json_value(row.created_at),
    }


def _json_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _utc_json_value(value: Any) -> Any:
    """Serialize observability timestamps with their actual UTC semantics."""
    if not isinstance(value, datetime):
        return _json_value(value)
    normalized = (
        value.replace(tzinfo=UTC)
        if value.tzinfo is None
        else value.astimezone(UTC)
    )
    return normalized.isoformat().replace("+00:00", "Z")
