"""Collect physical DeepAgents model calls without polluting Display Timeline."""

from __future__ import annotations

import asyncio
import logging
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun

from services.ai_runtime.observability.contracts import SpanRecord
from services.ai_runtime.observability.contracts import SpanWriteResult
from services.ai_runtime.observability.service import ObservabilityService
from services.ai_runtime.observability.span_index import upsert_span_index
from services.ai_runtime.observability.usage import (
    ModelUsageContext,
    extract_model_usage,
    record_model_usage,
)
from services.ai_runtime.run_lifecycle import (
    TERMINAL_STATUSES as AGENT_RUN_TERMINAL_STATUSES,
    claim_agent_run,
    create_agent_run,
    finish_agent_run,
    transition_agent_run_stage,
)
from services.ai_runtime.subagent_delegation import (
    SUBAGENT_METADATA_KEY,
    bind_subagent_delegation,
    reset_subagent_delegation,
)
from services.ai_runtime.trace_lifecycle import update_trace_observability
from services.ai_runtime.runtime_policy import get_runtime_policy, runtime_lease_seconds
from services.ai_runtime.quality_policy import (
    QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS,
    QUALITY_REVIEW_MAX_ITERATIONS,
)


logger = logging.getLogger(__name__)

_QUALITY_STRUCTURED_VERDICT_MARKER = "data_gov_quality_structured_verdict"
_QUALITY_STRUCTURED_VERDICT_CALL_KIND = "quality_structured_verdict"


@dataclass
class _ModelCall:
    started_at: float
    input: Any
    name: str
    metadata: dict[str, Any]
    agent_run_id: str
    agent_role: str
    call_kind: str
    first_token_at: Optional[float] = None
    visible_content: str = ""
    live_span_sequence: int = 0
    last_live_flush_at: float = 0.0


@dataclass
class _ToolCall:
    started_at: float
    input: Any
    name: str
    metadata: dict[str, Any]
    agent_run_id: str
    agent_role: str
    iteration_index: int = 0
    span_id: str = ""


@dataclass
class _QualityCall:
    started_at: float
    agent_run_id: str
    worker_id: str
    grading_run_id: str
    iteration: int = 0


def _is_transcript_model_call(call: _ModelCall) -> bool:
    return (
        call.agent_role != "primary"
        and call.call_kind != _QUALITY_STRUCTURED_VERDICT_CALL_KIND
    )


class DeepAgentsObservabilityCollector:
    def __init__(
        self,
        *,
        db: AsyncSession | None,
        db_session_factory: Callable[[], Any] | None = None,
        observability: ObservabilityService,
        root_trace_id: str,
        agent_run_id: str,
        project_id: Optional[int],
        conversation_id: str,
        turn_id: str,
        source_message_id: str,
        model_config_id: Optional[int] = None,
        quality_max_iterations: int = QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS,
    ) -> None:
        self.db = db
        self._db_session_factory = db_session_factory
        self.observability = observability
        self.root_trace_id = root_trace_id
        self.agent_run_id = agent_run_id
        self.project_id = project_id
        self.conversation_id = conversation_id
        self.turn_id = turn_id
        self.source_message_id = source_message_id
        # 本轮实际使用的模型档案（会话绑定 → 场景默认），写进 ai_model_usage_ledger。
        self.model_config_id = model_config_id
        self.quality_max_iterations = max(
            1,
            min(
                int(quality_max_iterations or QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS),
                QUALITY_REVIEW_MAX_ITERATIONS,
            ),
        )
        self._calls: dict[str, _ModelCall] = {}
        self._tool_calls: dict[str, _ToolCall] = {}
        self._quality_calls: dict[str, _QualityCall] = {}
        self._active_quality_call: Optional[_QualityCall] = None
        self._completed_model_run_ids: set[str] = set()
        self._finishing_model_run_ids: set[str] = set()
        self._completed_tool_run_ids: set[str] = set()
        self._finishing_tool_run_ids: set[str] = set()
        self._enriched_review_request_keys: set[tuple[str, int]] = set()
        self._span_sequence = 0
        self._event_lock = asyncio.Lock()
        # agent_key / 命名空间 → 子 Run id（空串表示查过但没找到，避免每次 span 都查库）
        self._subagent_run_ids: dict[str, str] = {}
        # `task` 工具自己的 LangGraph 命名空间（`tools:<X>`）→ 该次委派的 run id
        # （= 子 Run `agent_key` 的后缀）。子代理自己的 span 命名空间形如
        # `tools:<X>|tools:<Y>`，据此可以精确归属到**具体某一次**委派——同角色并行
        # 派发时角色查不出唯一，这是唯一的确定性依据。
        self._task_namespace_runs: dict[str, str] = {}
        # 委派上下文 token：`task` 工具开始执行时把它的 run id 放进 ContextVar，
        # 让子代理的模型回调能带上 agent_key（模型 span 没有命名空间可用）。
        self._delegation_tokens: dict[str, Any] = {}

    def _enter_task_delegation(self, *, name: str, run_id: str) -> None:
        if str(name or "").strip() != "task":
            return
        self._delegation_tokens.setdefault(str(run_id), bind_subagent_delegation(run_id))

    def _leave_task_delegation(self, *, name: str, run_id: str) -> None:
        if str(name or "").strip() != "task":
            return
        token = self._delegation_tokens.pop(str(run_id), None)
        if token is not None:
            reset_subagent_delegation(token)

    def _remember_task_namespace(
        self,
        *,
        name: str,
        metadata: Mapping[str, Any],
        run_id: str,
    ) -> None:
        """记录 `task` 工具的命名空间，供子代理 span 精确归属。"""

        if str(name or "").strip() != "task":
            return
        namespace = str(metadata.get("langgraph_checkpoint_ns") or "").strip()
        if not namespace:
            return
        self._task_namespace_runs.setdefault(namespace, str(run_id))

    def _delegated_run_id_for_namespace(self, namespace: str) -> str:
        """返回该 span 命名空间所属委派的 run id（取最长匹配的 task 命名空间）。"""

        if not namespace or not self._task_namespace_runs:
            return ""
        best_namespace = ""
        best_run_id = ""
        for task_namespace, run_id in self._task_namespace_runs.items():
            if namespace == task_namespace:
                continue
            if (
                namespace.startswith(f"{task_namespace}|")
                and len(task_namespace) > len(best_namespace)
            ):
                best_namespace = task_namespace
                best_run_id = run_id
        return best_run_id

    async def _delegation_scoped_run_id(self, metadata: Mapping[str, Any]) -> str:
        """`data_gov_subagent_key`（委派上下文注入）→ 子 Run id。"""

        agent_key = str(metadata.get(SUBAGENT_METADATA_KEY) or "").strip()
        if not agent_key.startswith("subagent:"):
            return ""
        cached = self._subagent_run_ids.get(agent_key)
        if cached is None:
            cached = await self._child_run_id_by_agent_key(agent_key)
            if cached:
                self._subagent_run_ids[agent_key] = cached
        return cached

    async def _child_run_id_by_agent_key(self, agent_key: str) -> str:
        if self.db is None:
            return ""
        try:
            child = (
                await self.db.execute(
                    select(AIAgentRun).where(
                        AIAgentRun.root_trace_id == self.root_trace_id,
                        AIAgentRun.agent_key == agent_key,
                    )
                )
            ).scalars().first()
        except Exception:
            return ""
        return str(getattr(child, "agent_run_id", "") or "")

    async def _subagent_scope(
        self,
        metadata: Mapping[str, Any],
    ) -> tuple[str, str] | None:
        """把子 Agent 自己的 span 归属到它的子 Run（右侧子 Agent tab 的数据源）。

        子代理的模型/工具回调只带 `data_gov_agent_role = subagent:<name>`：模型 span
        连 `langgraph_checkpoint_ns` 都没有，工具 span 的命名空间也只有
        `tools:<LangGraph task id>` 段（实测没有 `task:` 段），而平台为子 Run 生成的
        `agent_key` 用的是 `task` 工具的 LangChain run id——两者不是同一个 id，所以
        只能按角色在 trace 内定位子 Run：

        1. 该 trace 下**同角色且仍在执行**的子 Run 唯一 → 就是它（同一角色被顺序派发
           多次时，同一时刻只有一个在跑）；
        2. 否则该 trace 下同角色子 Run 只有一个 → 用它（覆盖已结束的子代理尾部落库）；
        3. 同角色多个又都不在执行 → 不猜，回落主 Agent。

        只缓存命中结果：子 Run 行由 API 层在 `subagent_started` 时立刻提交创建，
        采集器可能先看到 span，把「暂时查不到」永久钉死会让整轮都归不回子代理。
        """
        role = str(_string(metadata.get("data_gov_agent_role")) or "").strip().lower()
        if not role.startswith("subagent:"):
            return None
        if self.db is None:
            return None
        # 精确路径 1：委派上下文注入的 agent_key（模型 span 没有命名空间，靠它归属；
        # 同角色并行派发时也只有它能分得开）。
        delegation_run_id = await self._delegation_scoped_run_id(metadata)
        if delegation_run_id:
            logger.debug(
                "subagent scope by delegation key role=%s run=%s key=%s",
                role,
                delegation_run_id,
                metadata.get(SUBAGENT_METADATA_KEY),
            )
            return delegation_run_id, role
        # 精确路径 2：子代理工具 span 的命名空间带它那次委派（`task` 工具）的命名空间前缀。
        delegated_run_id = self._delegated_run_id_for_namespace(
            str(metadata.get("langgraph_checkpoint_ns") or "").strip()
        )
        if delegated_run_id:
            agent_key = f"subagent:{delegated_run_id}"
            precise = self._subagent_run_ids.get(agent_key)
            if precise is None:
                precise = await self._child_run_id_by_agent_key(agent_key)
                if precise:
                    self._subagent_run_ids[agent_key] = precise
            if precise:
                logger.debug(
                    "subagent scope by task namespace role=%s run=%s ns=%s",
                    role,
                    precise,
                    metadata.get("langgraph_checkpoint_ns"),
                )
                return precise, role
        cached = self._subagent_run_ids.get(role)
        if cached is None:
            cached = ""
            try:
                children = (
                    await self.db.execute(
                        select(AIAgentRun)
                        .where(
                            AIAgentRun.root_trace_id == self.root_trace_id,
                            AIAgentRun.agent_role == role,
                        )
                        .order_by(AIAgentRun.created_at.desc(), AIAgentRun.id.desc())
                    )
                ).scalars().all()
            except Exception:
                children = []
            running = [
                child
                for child in children
                if str(getattr(child, "status", "") or "").strip()
                not in AGENT_RUN_TERMINAL_STATUSES
            ]
            chosen = None
            if len(running) == 1:
                chosen = running[0]
            elif not running and len(children) == 1:
                chosen = children[0]
            if chosen is not None:
                cached = str(getattr(chosen, "agent_run_id", "") or "")
                logger.debug(
                    "subagent scope by role role=%s run=%s candidates=%s running=%s",
                    role,
                    cached,
                    len(children),
                    len(running),
                )
            if cached:
                self._subagent_run_ids[role] = cached
        if not cached:
            return None
        return cached, role

    async def handle_event(self, event: dict[str, Any]) -> None:
        if not self._event_is_observable(event):
            return
        async with self._event_lock:
            if self._handle_stream_event_without_database(event):
                return
            if self._db_session_factory is None:
                await self._handle_event(event)
                return
            try:
                async with self._db_session_factory() as event_db:
                    shared_db = self.db
                    self.db = event_db
                    try:
                        await self._handle_event(event)
                        await event_db.commit()
                    except Exception:
                        await event_db.rollback()
                        raise
                    finally:
                        self.db = shared_db
            except Exception as exc:
                logger.warning(
                    "AI observability event persistence degraded trace=%s event=%s reason=%s",
                    self.root_trace_id,
                    event.get("event"),
                    str(exc)[:300],
                )

    @staticmethod
    def _event_is_observable(event: dict[str, Any]) -> bool:
        """Reject internal LangGraph lifecycle noise before opening a DB session."""

        if _rubric_stream_payload(event) is not None:
            return True
        kind = str(event.get("event") or "")
        return kind.startswith("on_chat_model_") or kind.startswith("on_tool_")

    def _handle_stream_event_without_database(self, event: dict[str, Any]) -> bool:
        if str(event.get("event") or "") != "on_chat_model_stream":
            return False
        run_id = str(event.get("run_id") or event.get("id") or "").strip()
        call = self._calls.get(run_id)
        if call is None:
            return False
        if call.first_token_at is None:
            call.first_token_at = time.perf_counter()
        visible_delta = _visible_model_content(
            (event.get("data") or {}).get("chunk")
            if isinstance(event.get("data"), dict)
            else None
        )
        call.visible_content += visible_delta
        if not _is_transcript_model_call(call) or not visible_delta:
            return True
        now = time.perf_counter()
        if call.last_live_flush_at and now - call.last_live_flush_at < 0.4:
            return True
        call.last_live_flush_at = now
        return False

    async def _handle_event(self, event: dict[str, Any]) -> None:
        kind = str(event.get("event") or "")
        quality_payload = _rubric_stream_payload(event)
        if quality_payload is not None:
            await self._handle_quality_event(quality_payload)
            return
        run_id = str(event.get("run_id") or event.get("id") or "").strip()
        if not run_id:
            return
        if run_id in self._completed_model_run_ids or run_id in self._finishing_model_run_ids:
            return
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        if kind.startswith("on_tool_"):
            if (
                run_id in self._completed_tool_run_ids
                or run_id in self._finishing_tool_run_ids
            ):
                return
            await self._handle_tool_event(
                kind,
                run_id=run_id,
                name=str(event.get("name") or "tool"),
                data=data,
                metadata=metadata,
            )
            return
        if not kind.startswith("on_chat_model_"):
            return
        if kind == "on_chat_model_start":
            if run_id in self._calls:
                return
            model_input = _model_request_input(data)
            if _is_quality_structured_verdict_input(model_input):
                metadata = {
                    **metadata,
                    _QUALITY_STRUCTURED_VERDICT_MARKER: True,
                }
            agent_run_id, agent_role, call_kind = await self._model_call_scope(
                metadata,
                run_id=run_id,
                model_input=model_input,
            )
            self._calls[run_id] = _ModelCall(
                started_at=time.perf_counter(),
                input=model_input,
                name=str(event.get("name") or "model"),
                metadata=dict(metadata),
                agent_run_id=agent_run_id,
                agent_role=agent_role,
                call_kind=call_kind,
            )
            if (
                agent_role == "quality"
                and call_kind != _QUALITY_STRUCTURED_VERDICT_CALL_KIND
            ):
                grading_run_id = _string(
                    metadata.get("data_gov_grading_run_id")
                )
                quality_call = (
                    self._quality_calls.get(grading_run_id)
                    if grading_run_id
                    else None
                )
                if quality_call is None:
                    quality_call = self._quality_call_for_agent_run(agent_run_id)
                if quality_call is not None:
                    await self._update_review_request_index(
                        call=quality_call,
                        model_input=self._calls[run_id].input,
                    )
            return
        call = self._calls.get(run_id)
        if call is None:
            model_input = _model_request_input(data)
            agent_run_id, agent_role, call_kind = await self._model_call_scope(
                metadata,
                run_id=run_id,
                model_input=model_input,
            )
            call = _ModelCall(
                started_at=time.perf_counter(),
                input=model_input,
                name=str(event.get("name") or "model"),
                metadata=dict(metadata),
                agent_run_id=agent_run_id,
                agent_role=agent_role,
                call_kind=call_kind,
            )
            self._calls[run_id] = call
        if kind == "on_chat_model_stream":
            if call.first_token_at is None:
                call.first_token_at = time.perf_counter()
            if _is_transcript_model_call(call) and call.visible_content:
                await self._write_running_model_index(run_id=run_id, call=call)
            return
        if kind == "on_chat_model_end":
            self._finishing_model_run_ids.add(run_id)
            try:
                await self._finish_call(run_id, call, output=data.get("output"), metadata=metadata)
                self._completed_model_run_ids.add(run_id)
            except Exception:
                self._finishing_model_run_ids.discard(run_id)
                raise
            self._finishing_model_run_ids.discard(run_id)
        elif kind == "on_chat_model_error":
            self._finishing_model_run_ids.add(run_id)
            try:
                await self._finish_call(
                    run_id,
                    call,
                    output=None,
                    error=data.get("error") or data,
                    metadata=metadata,
                )
                self._completed_model_run_ids.add(run_id)
            except Exception:
                self._finishing_model_run_ids.discard(run_id)
                raise
            self._finishing_model_run_ids.discard(run_id)

    async def _handle_quality_event(self, payload: dict[str, Any]) -> None:
        event_type = str(payload.get("type") or "")
        grading_run_id = str(payload.get("grading_run_id") or "").strip()
        if not grading_run_id:
            return
        try:
            iteration = max(int(payload.get("iteration") or 0), 0)
        except (TypeError, ValueError):
            iteration = 0
        if event_type == "rubric_evaluation_start":
            self._active_quality_call = await self._ensure_quality_call(grading_run_id, iteration)
            request_key = (grading_run_id, iteration)
            if request_key not in self._enriched_review_request_keys:
                request_span = await self._write_review_span(
                    call=self._active_quality_call,
                    event_kind="review_request",
                    status="ok",
                    input={
                        "grading_run_id": grading_run_id,
                        "iteration": iteration,
                        "request_summary": _quality_review_request_summary(iteration),
                    },
                    output=None,
                    attributes={
                        "grading_run_id": grading_run_id,
                        "transcript_event_kind": "review_request",
                    },
                )
                await self._update_trace_index(
                    request_span,
                    agent_run_id=self._active_quality_call.agent_run_id,
                )
            return
        if event_type != "rubric_evaluation_end":
            return
        call = await self._ensure_quality_call(grading_run_id, iteration)
        result = str(payload.get("result") or "grader_error").strip().lower()
        terminal = result in {
            "satisfied",
            "failed",
            "grader_error",
            "max_iterations_reached",
        } or (
            result == "needs_revision" and iteration + 1 >= self.quality_max_iterations
        )
        execution_failed = result == "grader_error"
        span_status = "error" if execution_failed else "ok"
        span_result = await self._write_review_span(
            call=call,
            event_kind="review_response",
            status=span_status,
            input={"grading_run_id": grading_run_id, "iteration": iteration},
            output=dict(payload),
            error=(payload.get("explanation") if span_status == "error" else None),
            attributes={
                "grading_run_id": grading_run_id,
                "quality_result": result,
                "criteria": payload.get("criteria") or [],
                "transcript_event_kind": "review_response",
            },
        )
        await self._update_trace_index(span_result, agent_run_id=call.agent_run_id)
        if terminal:
            await finish_agent_run(
                self.db,
                agent_run_id=call.agent_run_id,
                worker_id=call.worker_id,
                attempt=1,
                status="failed" if execution_failed else "succeeded",
                error_code="quality_grader_error" if execution_failed else None,
                error_summary=(
                    str(payload.get("explanation") or "质检执行失败")
                    if execution_failed
                    else None
                ),
            )
            self._quality_calls.pop(grading_run_id, None)
        else:
            call.iteration = iteration + 1
            call.started_at = time.perf_counter()
        self._active_quality_call = None

    async def _write_review_span(
        self,
        *,
        call: _QualityCall,
        event_kind: str,
        status: str,
        input: Any,
        output: Any,
        attributes: dict[str, Any],
        error: Any = None,
    ) -> Any:
        record = SpanRecord(
            root_trace_id=self.root_trace_id,
            agent_run_id=call.agent_run_id,
            span_kind="quality_agent",
            name="质检 Agent",
            project_id=self.project_id,
            conversation_id=self.conversation_id,
            turn_id=self.turn_id,
            source_message_id=self.source_message_id,
            execution_id=self.turn_id,
            iteration_index=call.iteration,
            status=status,
            input=input,
            output=output,
            error=error,
            attributes={
                **attributes,
                "agent_role": "quality",
                "span_id": attributes.get("span_id")
                or f"quality:{call.grading_run_id}:{call.iteration}:{event_kind}",
            },
            duration_ms=(
                max((time.perf_counter() - call.started_at) * 1000, 0.0)
                if status != "running"
                else None
            ),
        )
        return await self._write_span(record)

    def _quality_call_for_agent_run(self, agent_run_id: str) -> _QualityCall | None:
        return next(
            (
                call
                for call in self._quality_calls.values()
                if call.agent_run_id == agent_run_id
            ),
            None,
        )

    async def _update_review_request_index(
        self,
        *,
        call: _QualityCall,
        model_input: Any,
    ) -> None:
        request_key = (call.grading_run_id, call.iteration)
        if request_key in self._enriched_review_request_keys:
            return
        record = SpanRecord(
            root_trace_id=self.root_trace_id,
            agent_run_id=call.agent_run_id,
            span_kind="quality_agent",
            name="质检 Agent",
            project_id=self.project_id,
            conversation_id=self.conversation_id,
            turn_id=self.turn_id,
            source_message_id=self.source_message_id,
            execution_id=self.turn_id,
            iteration_index=call.iteration,
            status="ok",
            input={
                "grading_run_id": call.grading_run_id,
                "iteration": call.iteration,
                "request_summary": _quality_review_request_summary(call.iteration),
                "messages": _quality_request_messages(model_input),
            },
            attributes={
                "grading_run_id": call.grading_run_id,
                "agent_role": "quality",
                "transcript_event_kind": "review_request",
                "span_id": f"quality:{call.grading_run_id}:{call.iteration}:review_request",
            },
        )
        try:
            self._span_sequence += 1
            await upsert_span_index(
                self.db,
                record=record,
                write_result=SpanWriteResult(status="disabled"),
                sequence=self._span_sequence,
            )
            self._enriched_review_request_keys.add(request_key)
        except Exception as exc:
            logger.warning(
                "AI quality request span index degraded trace=%s reason=%s",
                self.root_trace_id,
                str(exc)[:300],
            )

    async def _ensure_quality_call(self, grading_run_id: str, iteration: int) -> _QualityCall:
        existing = self._quality_calls.get(grading_run_id)
        if existing is not None:
            existing.iteration = iteration
            return existing
        runtime_policy = await get_runtime_policy(self.db)
        quality_run = await create_agent_run(
            self.db,
            root_trace_id=self.root_trace_id,
            parent_agent_run_id=self.agent_run_id,
            conversation_id=self.conversation_id,
            source_message_id=self.source_message_id,
            project_id=self.project_id,
            agent_key="quality_agent",
            agent_role="quality",
            display_name="质检 Agent",
            execution_mode="inline",
            turn_id=self.turn_id,
            iteration=0,
            sequence=1,
            can_receive_user_input=False,
            queue_timeout_seconds=runtime_policy["queue_timeout_seconds"],
        )
        worker_id = str(
            quality_run.worker_id or f"quality:{self.agent_run_id}"
        )[:160]
        claimed = await claim_agent_run(
            self.db,
            agent_run_id=quality_run.agent_run_id,
            worker_id=worker_id,
            attempt=1,
            lease_seconds=runtime_lease_seconds(runtime_policy),
            run_timeout_seconds=runtime_policy["run_timeout_seconds"],
        )
        if claimed is not None:
            await transition_agent_run_stage(
                self.db,
                agent_run_id=quality_run.agent_run_id,
                worker_id=worker_id,
                attempt=1,
                stage="quality_review",
            )
        call = _QualityCall(
            started_at=time.perf_counter(),
            agent_run_id=quality_run.agent_run_id,
            worker_id=worker_id,
            grading_run_id=grading_run_id,
            iteration=iteration,
        )
        self._quality_calls[grading_run_id] = call
        return call

    async def _handle_tool_event(
        self,
        kind: str,
        *,
        run_id: str,
        name: str,
        data: dict[str, Any],
        metadata: dict[str, Any],
    ) -> None:
        if kind == "on_tool_start":
            if run_id in self._tool_calls:
                return
            self._remember_task_namespace(name=name, metadata=metadata, run_id=run_id)
            # 进入委派上下文：子代理的模型回调据此带上自己的 agent_key（并行也能分开）
            self._enter_task_delegation(name=name, run_id=run_id)
            agent_run_id, agent_role, iteration_index = await self._tool_call_scope(
                metadata, run_id=run_id
            )
            span_id = f"tool:{run_id}"
            self._tool_calls[run_id] = _ToolCall(
                started_at=time.perf_counter(),
                input=data.get("input"),
                name=name,
                metadata=dict(metadata),
                agent_run_id=agent_run_id,
                agent_role=agent_role,
                iteration_index=iteration_index,
                span_id=span_id,
            )
            await self._write_running_tool_index(call=self._tool_calls[run_id], run_id=run_id)
            return

        call = self._tool_calls.get(run_id)
        if call is None:
            agent_run_id, agent_role, iteration_index = await self._tool_call_scope(
                metadata, run_id=run_id
            )
            call = _ToolCall(
                started_at=time.perf_counter(),
                input=None,
                name=name,
                metadata=dict(metadata),
                agent_run_id=agent_run_id,
                agent_role=agent_role,
                iteration_index=iteration_index,
                span_id=f"tool:{run_id}",
            )
            self._tool_calls[run_id] = call
        if kind == "on_tool_end":
            self._finishing_tool_run_ids.add(run_id)
            try:
                await self._finish_tool_call(
                    run_id,
                    call,
                    output=data.get("output"),
                    metadata=metadata,
                )
                self._completed_tool_run_ids.add(run_id)
            finally:
                self._finishing_tool_run_ids.discard(run_id)
                self._leave_task_delegation(name=name, run_id=run_id)
        elif kind == "on_tool_error":
            self._finishing_tool_run_ids.add(run_id)
            try:
                await self._finish_tool_call(
                    run_id,
                    call,
                    output=None,
                    error=data.get("error") or data,
                    metadata=metadata,
                )
                self._completed_tool_run_ids.add(run_id)
            finally:
                self._finishing_tool_run_ids.discard(run_id)
                self._leave_task_delegation(name=name, run_id=run_id)

    async def _finish_tool_call(
        self,
        run_id: str,
        call: _ToolCall,
        *,
        output: Any,
        metadata: dict[str, Any],
        error: Any = None,
    ) -> None:
        duration_ms = max((time.perf_counter() - call.started_at) * 1000, 0.0)
        merged_metadata = {**call.metadata, **metadata}
        tool_key = _string(
            merged_metadata.get("tool_key")
            or merged_metadata.get("ls_tool_name")
            or call.name
        ) or "tool"
        span_kind = _tool_span_kind(tool_key, call.input)
        attributes = {
            "langchain_run_id": run_id,
            "langchain_metadata": merged_metadata,
            "agent_role": call.agent_role,
            "tool_key": tool_key,
            "transcript_event_kind": "tool",
            "span_id": call.span_id,
        }
        tool_output_summary = _tool_output_summary(output)
        if tool_output_summary is not None:
            attributes["tool_output_summary"] = tool_output_summary
        if span_kind in {"python", "bash"}:
            attributes.update(_code_execution_attributes(call.input, output))
        span_result = await self._write_span(
            SpanRecord(
                root_trace_id=self.root_trace_id,
                agent_run_id=call.agent_run_id,
                span_kind=span_kind,
                name=call.name or tool_key,
                project_id=self.project_id,
                conversation_id=self.conversation_id,
                turn_id=self.turn_id,
                source_message_id=self.source_message_id,
                execution_id=self.turn_id,
                status="error" if error is not None else "ok",
                input=call.input,
                output=output,
                error=error,
                tool_key=tool_key,
                attributes=attributes,
                iteration_index=call.iteration_index,
                duration_ms=duration_ms,
            ),
        )
        await self._update_trace_index(span_result, agent_run_id=call.agent_run_id)
        self._tool_calls.pop(run_id, None)

    async def _tool_call_scope(
        self,
        metadata: dict[str, Any],
        *,
        run_id: str,
    ) -> tuple[str, str, int]:
        dynamic_agent_run_id = _string(metadata.get("data_gov_agent_run_id"))
        dynamic_agent_role = _string(metadata.get("data_gov_agent_role"))
        if dynamic_agent_run_id and str(dynamic_agent_role or "").lower() != "primary":
            return dynamic_agent_run_id, str(dynamic_agent_role or "specialist").lower(), _metadata_iteration(metadata)
        if str(dynamic_agent_role or "").lower() == "primary":
            return self.agent_run_id, "primary", 0
        subagent_scope = await self._subagent_scope(metadata)
        if subagent_scope is not None:
            return subagent_scope[0], subagent_scope[1], 0
        if _is_quality_tool_metadata(metadata) or self._active_quality_call is not None:
            if self._active_quality_call is not None:
                call = self._active_quality_call
                return call.agent_run_id, "quality", call.iteration
            quality_call = await self._ensure_quality_call(
                str(metadata.get("data_gov_grading_run_id") or f"quality_tool:{run_id}"),
                _metadata_iteration(metadata),
            )
            return quality_call.agent_run_id, "quality", quality_call.iteration
        return self.agent_run_id, "primary", 0

    async def _write_running_tool_index(self, *, call: _ToolCall, run_id: str) -> None:
        """Persist a redacted running row without creating a duplicate trace span."""
        tool_key = _string(call.metadata.get("tool_key") or call.name) or "tool"
        record = SpanRecord(
            root_trace_id=self.root_trace_id,
            agent_run_id=call.agent_run_id,
            span_kind=_tool_span_kind(
                tool_key,
                call.input,
            ),
            name=call.name or "tool",
            project_id=self.project_id,
            conversation_id=self.conversation_id,
            turn_id=self.turn_id,
            source_message_id=self.source_message_id,
            execution_id=self.turn_id,
            iteration_index=call.iteration_index,
            status="running",
            input=call.input,
            tool_key=tool_key,
            attributes={
                "langchain_run_id": run_id,
                "agent_role": call.agent_role,
                "tool_key": tool_key,
                "transcript_event_kind": "tool",
                "span_id": call.span_id,
            },
        )
        try:
            self._span_sequence += 1
            await upsert_span_index(
                self.db,
                record=record,
                write_result=SpanWriteResult(status="disabled", mlflow_span_id=call.span_id),
                sequence=self._span_sequence,
            )
        except Exception as exc:
            logger.warning(
                "AI running tool span index degraded trace=%s reason=%s",
                self.root_trace_id,
                str(exc)[:300],
            )

    async def _finish_call(
        self,
        run_id: str,
        call: _ModelCall,
        *,
        output: Any,
        metadata: dict[str, Any],
        error: Any = None,
    ) -> None:
        completed_at = time.perf_counter()
        duration_ms = max((completed_at - call.started_at) * 1000, 0.0)
        ttft_ms = (
            max((call.first_token_at - call.started_at) * 1000, 0.0)
            if call.first_token_at is not None
            else None
        )
        merged_metadata = {**call.metadata, **metadata}
        provider = _string(merged_metadata.get("ls_provider") or merged_metadata.get("provider"))
        model_name = _string(merged_metadata.get("ls_model_name") or merged_metadata.get("model_name"))
        usage = extract_model_usage(output)
        tool_metrics = _model_tool_metrics(call.input)
        span_output = _model_output_with_visible_content(output, call.visible_content)
        dynamic_agent = _is_transcript_model_call(call)
        span_result = await self._write_span(
            SpanRecord(
                root_trace_id=self.root_trace_id,
                agent_run_id=call.agent_run_id,
                span_kind="llm",
                name=call.name,
                project_id=self.project_id,
                conversation_id=self.conversation_id,
                turn_id=self.turn_id,
                source_message_id=self.source_message_id,
                execution_id=self.turn_id,
                status="error" if error is not None else "ok",
                input=call.input,
                output=span_output,
                error=error,
                model=model_name,
                provider=provider,
                token_usage=usage.model_dump(),
                attributes={
                    "langchain_run_id": run_id,
                    "langchain_metadata": merged_metadata,
                    "agent_role": call.agent_role,
                    "call_kind": call.call_kind,
                    "transcript_event_kind": "assistant_message" if dynamic_agent else "model_call",
                    "iteration_index": call.metadata.get("data_gov_quality_iteration", 0),
                    **({"span_id": f"agent-message:{run_id}"} if dynamic_agent else {}),
                    **tool_metrics,
                },
                duration_ms=duration_ms,
            ),
            sequence=call.live_span_sequence or None,
        )
        usage_id = f"usage_{self.root_trace_id[-36:]}_{run_id}"[:120]
        await record_model_usage(
            self.db,
            context=ModelUsageContext(
                usage_id=usage_id,
                root_trace_id=self.root_trace_id,
                agent_run_id=call.agent_run_id,
                span_id=span_result.mlflow_span_id,
                project_id=self.project_id,
                conversation_id=self.conversation_id,
                turn_id=self.turn_id,
                source_message_id=self.source_message_id,
                model_config_id=self.model_config_id,
                agent_role=call.agent_role,
                provider=provider,
                model_name=model_name,
                call_kind=call.call_kind,
                duration_ms=duration_ms,
                ttft_ms=ttft_ms,
                error_code="model_request_failed" if error is not None else None,
            ),
            usage=usage,
        )
        await self._update_trace_index(span_result, agent_run_id=call.agent_run_id)
        self._calls.pop(run_id, None)
        self._completed_model_run_ids.add(run_id)

    async def _model_call_scope(
        self,
        metadata: dict[str, Any],
        *,
        run_id: str,
        model_input: Any = None,
    ) -> tuple[str, str, str]:
        structured_verdict = _is_quality_structured_verdict_input(model_input)
        dynamic_agent_run_id = _string(metadata.get("data_gov_agent_run_id"))
        dynamic_agent_role = _string(metadata.get("data_gov_agent_role"))
        if dynamic_agent_run_id and str(dynamic_agent_role or "").lower() != "primary":
            resolved_role = str(dynamic_agent_role or "specialist").lower()
            call_kind = (
                _QUALITY_STRUCTURED_VERDICT_CALL_KIND
                if structured_verdict and resolved_role == "quality"
                else "agent"
            )
            return dynamic_agent_run_id, resolved_role, call_kind
        if str(dynamic_agent_role or "").lower() == "primary":
            return self.agent_run_id, "primary", "production"
        subagent_scope = await self._subagent_scope(metadata)
        if subagent_scope is not None:
            return subagent_scope[0], subagent_scope[1], "agent"
        if _is_quality_model_metadata(metadata):
            iteration = 0
            try:
                iteration = max(int(metadata.get("data_gov_quality_iteration") or 0), 0)
            except (TypeError, ValueError):
                pass
            quality_call = await self._ensure_quality_call(
                str(metadata.get("data_gov_grading_run_id") or f"quality_model:{run_id}"),
                iteration,
            )
            return (
                quality_call.agent_run_id,
                "quality",
                _QUALITY_STRUCTURED_VERDICT_CALL_KIND
                if structured_verdict
                else "quality_review",
            )
        if self._active_quality_call is not None:
            return (
                self._active_quality_call.agent_run_id,
                "quality",
                _QUALITY_STRUCTURED_VERDICT_CALL_KIND
                if structured_verdict
                else "quality_review",
            )
        return self.agent_run_id, "primary", "production"

    async def _write_running_model_index(
        self,
        *,
        run_id: str,
        call: _ModelCall,
    ) -> None:
        if call.live_span_sequence <= 0:
            self._span_sequence += 1
            call.live_span_sequence = self._span_sequence
        metadata = dict(call.metadata or {})
        record = SpanRecord(
            root_trace_id=self.root_trace_id,
            agent_run_id=call.agent_run_id,
            span_kind="llm",
            name=call.name,
            project_id=self.project_id,
            conversation_id=self.conversation_id,
            turn_id=self.turn_id,
            source_message_id=self.source_message_id,
            execution_id=self.turn_id,
            status="running",
            output={"content": call.visible_content},
            attributes={
                "langchain_run_id": run_id,
                "langchain_metadata": metadata,
                "agent_role": call.agent_role,
                "call_kind": call.call_kind,
                "transcript_event_kind": "assistant_message",
                "iteration_index": _metadata_iteration(metadata),
                "grading_run_id": _string(
                    metadata.get("data_gov_grading_run_id")
                ),
                "span_id": f"agent-message:{run_id}",
            },
            iteration_index=_metadata_iteration(metadata),
        )
        await upsert_span_index(
            self.db,
            record=record,
            write_result=SpanWriteResult(
                status="disabled",
                mlflow_span_id=f"agent-message:{run_id}",
            ),
            sequence=call.live_span_sequence,
        )

    async def _write_span(
        self,
        record: SpanRecord,
        *,
        sequence: int | None = None,
    ) -> Any:
        span_result = await self.observability.write_span(record)
        if sequence is None:
            self._span_sequence += 1
            sequence = self._span_sequence
        else:
            self._span_sequence = max(self._span_sequence, int(sequence))
        try:
            await upsert_span_index(
                self.db,
                record=record,
                write_result=span_result,
                sequence=sequence,
            )
        except Exception as exc:
            logger.warning(
                "AI span index degraded trace=%s span_kind=%s reason=%s",
                self.root_trace_id,
                record.span_kind,
                str(exc)[:300],
            )
        return span_result

    async def _update_trace_index(self, span_result: Any, *, agent_run_id: Optional[str] = None) -> None:
        result_status = str(getattr(span_result, "status", "") or "")
        observability_status = {
            "available": "available",
            "disabled": "disabled",
        }.get(result_status, "degraded")
        mlflow_trace_id = getattr(span_result, "mlflow_trace_id", None)
        await update_trace_observability(
            self.db,
            root_trace_id=self.root_trace_id,
            agent_run_id=agent_run_id or self.agent_run_id,
            observability_status=observability_status,
            mlflow_trace_id=str(mlflow_trace_id) if mlflow_trace_id else None,
            mlflow_span_id=str(getattr(span_result, "mlflow_span_id", "") or "") or None,
            span_count_delta=1 if result_status == "available" else 0,
        )


def _string(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def _metadata_iteration(metadata: Mapping[str, Any]) -> int:
    try:
        return max(int(metadata.get("data_gov_quality_iteration") or 0), 0)
    except (TypeError, ValueError):
        return 0


def _is_quality_tool_metadata(metadata: Mapping[str, Any]) -> bool:
    role = str(
        metadata.get("data_gov_agent_role")
        or metadata.get("agent_role")
        or ""
    ).strip().lower()
    return role == "quality"


def _quality_request_messages(model_input: Any) -> list[dict[str, Any]]:
    mapping = _mapping(model_input)
    raw_messages = mapping.get("messages")
    if not isinstance(raw_messages, list):
        return []
    if raw_messages and all(isinstance(item, list) for item in raw_messages):
        raw_messages = [message for batch in raw_messages for message in batch]
    visible: list[dict[str, Any]] = []
    for raw in raw_messages:
        item = _mapping(raw)
        if not item:
            continue
        role = str(item.get("role") or item.get("type") or "").strip().lower()
        if role in {"system", "developer"}:
            continue
        content = item.get("content")
        if content in (None, ""):
            continue
        visible.append({"role": role or "user", "content": content})
    return visible[-4:]


def _tool_span_kind(tool_key: str, tool_input: Any) -> str:
    normalized = str(tool_key or "").strip().lower()
    input_mapping = _mapping(tool_input)
    language = str(input_mapping.get("language") or input_mapping.get("runtime") or "").lower()
    if normalized in {"python", "python_exec", "run_python_analysis_snippet"} or "python" in normalized or language == "python":
        return "python"
    if normalized in {"bash", "shell", "execute", "run_script"} or "bash" in normalized or language in {"bash", "shell", "sh"}:
        return "bash"
    return "tool"


def _code_execution_attributes(tool_input: Any, output: Any) -> dict[str, Any]:
    input_mapping = _mapping(tool_input)
    output_mapping = _mapping(output)
    nested_output = _mapping(output_mapping.get("data"))
    if nested_output:
        output_mapping = {**nested_output, **output_mapping}
    code = input_mapping.get("code") or input_mapping.get("script") or input_mapping.get("source")
    if code is None:
        code = input_mapping.get("command") or input_mapping.get("cmd")
    attributes: dict[str, Any] = {}
    if code is not None:
        attributes["code"] = code
    for key in ("stdout", "stderr", "exit_code", "returncode"):
        if key in output_mapping:
            attributes["exit_code" if key == "returncode" else key] = output_mapping[key]
    for key in ("artifacts", "files", "created_files", "artifact_refs"):
        if key in output_mapping:
            attributes["artifact_refs"] = output_mapping[key]
            break
    return attributes


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        if isinstance(dumped, Mapping):
            return dict(dumped)
    return {}


def _visible_model_content(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    mapping = _mapping(value)
    content = mapping.get("content") if mapping else getattr(value, "content", None)
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    visible: list[str] = []
    for block in content:
        if isinstance(block, str):
            visible.append(block)
            continue
        item = _mapping(block)
        block_type = str(item.get("type") or "").strip().lower()
        if block_type not in {"text", "output_text"}:
            continue
        text = item.get("text")
        if isinstance(text, str):
            visible.append(text)
    return "".join(visible)


def _model_output_with_visible_content(output: Any, streamed_content: str) -> Any:
    if not streamed_content or _visible_model_content(output):
        return output
    output_mapping = _mapping(output)
    if output_mapping:
        return {**output_mapping, "content": streamed_content}
    if output is None:
        return {"content": streamed_content}
    return {"content": streamed_content, "raw_output": output}


def _tool_output_summary(value: Any) -> dict[str, Any] | None:
    candidates: list[Any] = [value]
    mapping = _mapping(value)
    if mapping:
        candidates.extend([mapping.get("content"), mapping.get("data"), mapping.get("output")])
    for candidate in candidates:
        payload = _parse_json_mapping(candidate)
        if not payload:
            continue
        summary = str(payload.get("summary") or "").strip()
        if not summary:
            continue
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
    return None


def _parse_json_mapping(value: Any, *, depth: int = 0) -> dict[str, Any]:
    if depth > 3:
        return {}
    if isinstance(value, str):
        try:
            return _parse_json_mapping(json.loads(value), depth=depth + 1)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
    if not isinstance(value, Mapping):
        return {}
    payload = dict(value)
    if str(payload.get("summary") or "").strip():
        return payload
    for key in ("content", "data", "output", "result"):
        nested = _parse_json_mapping(payload.get(key), depth=depth + 1)
        if nested:
            return nested
    return {}


def _model_request_input(data: dict[str, Any]) -> Any:
    raw_input = data.get("input")
    input_mapping = _mapping(raw_input)
    if input_mapping:
        payload: dict[str, Any] = dict(input_mapping)
    elif raw_input is None:
        payload = {}
    else:
        payload = {"messages": raw_input}

    context_budget = _mapping(data.get("context_budget"))
    if context_budget:
        payload["context_budget"] = context_budget

    invocation_params = _mapping(data.get("invocation_params"))
    if not invocation_params:
        return payload or raw_input

    tools = invocation_params.get("tools")
    if tools is not None:
        payload["tools"] = tools
    if "tool_choice" in invocation_params:
        payload["tool_choice"] = invocation_params.get("tool_choice")

    request_parameter_keys = (
        "model",
        "temperature",
        "max_tokens",
        "max_completion_tokens",
        "top_p",
        "stop",
        "parallel_tool_calls",
        "response_format",
        "stream",
        "stream_options",
        "n",
        "seed",
        "reasoning_effort",
        "reasoning",
    )
    request_parameters = {
        key: invocation_params[key]
        for key in request_parameter_keys
        if key in invocation_params
    }
    reasoning_enabled = data.get("reasoning_enabled")
    if isinstance(reasoning_enabled, bool):
        # 思考关闭（reasoning_effort=none）时请求里根本没有 reasoning_effort，
        # 只有这个显式开关能让子代理 transcript 判断该不该展示推理块。
        request_parameters["reasoning_enabled"] = reasoning_enabled
    if request_parameters:
        payload["request_parameters"] = request_parameters
    return payload


def _is_quality_structured_verdict_input(value: Any) -> bool:
    payload = _mapping(value)
    messages = payload.get("messages") if payload else value
    if not isinstance(messages, (list, tuple)):
        return False

    pending = list(reversed(messages))
    while pending:
        message = pending.pop()
        if isinstance(message, (list, tuple)):
            pending.extend(reversed(message))
            continue
        message_payload = _mapping(message)
        additional = _mapping(message_payload.get("additional_kwargs"))
        if additional.get(_QUALITY_STRUCTURED_VERDICT_MARKER) is True:
            return True
    return False


def _model_tool_metrics(model_input: Any) -> dict[str, Any]:
    input_mapping = _mapping(model_input)
    tools = input_mapping.get("tools")
    if not isinstance(tools, list):
        tools = []
    schema_chars = len(
        json.dumps(tools, ensure_ascii=False, separators=(",", ":"), default=str)
    )
    names: list[str] = []
    for tool in tools:
        tool_mapping = _mapping(tool)
        function = _mapping(tool_mapping.get("function"))
        name = _string(function.get("name") or tool_mapping.get("name"))
        if name and name not in names:
            names.append(name)
    return {
        "exposed_tool_count": len(tools),
        "exposed_tool_names": names,
        "tool_schema_chars": schema_chars,
        "estimated_tool_schema_tokens": (schema_chars + 3) // 4,
    }


def _quality_review_request_summary(iteration: int) -> str:
    return (
        f"请审查主 Agent 第 {max(int(iteration), 0) + 1} 轮输出，"
        "并依据本轮冻结的质检标准和已持久化结果进行只读核验。"
    )


def _is_quality_model_metadata(metadata: dict[str, Any]) -> bool:
    if str(metadata.get("data_gov_agent_role") or "").strip().lower() == "quality":
        return True
    if str(metadata.get("lc_agent_name") or "").strip().lower() == "rubric_grader":
        return True
    checkpoint_namespace = str(
        metadata.get("langgraph_checkpoint_ns") or ""
    ).lower()
    return "rubricmiddleware" in checkpoint_namespace


def _rubric_stream_payload(event: dict[str, Any]) -> Optional[dict[str, Any]]:
    candidates = [event]
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    for key in ("chunk", "output", "input"):
        if isinstance(data.get(key), dict):
            candidates.append(data[key])
    for candidate in candidates:
        event_type = str(candidate.get("type") or candidate.get("event_type") or "")
        if event_type in {"rubric_evaluation_start", "rubric_evaluation_end"}:
            return dict(candidate)
    return None
