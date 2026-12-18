"""统一模型调用网关。

文件是上层业务和系统设置中大模型配置之间的边界。业务 API 可以表达
“我要一次短文本补全/命名/分类”，但不直接关心 provider、endpoint 或模型名。
"""
from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from services.ai_runtime.runtime_completion import (
    RuntimeCompletionError,
    RuntimeCompletionService,
)
from services.ai_runtime.observability.contracts import SpanRecord
from services.ai_runtime.observability.service import get_observability_service
from services.ai_runtime.observability.span_index import upsert_span_index
from services.ai_runtime.observability.usage import (
    ModelUsageContext,
    extract_model_usage,
    record_model_usage,
)
from services.ai_runtime.trace_lifecycle import update_trace_observability


logger = logging.getLogger(__name__)


class ModelGatewayExecutionError(RuntimeError):
    """系统配置的模型返回失败结果时，向业务层暴露明确错误。"""

    def __init__(self, message: str, *, provider: str = "", model: str = "") -> None:
        self.provider = str(provider or "")
        self.model = str(model or "")
        super().__init__(str(message or "模型调用失败"))


@dataclass
class ModelGatewayResponse:
    content: str
    raw: Any = None


class ModelGateway:
    def __init__(self, db: AsyncSession | None = None) -> None:
        self._db = db

    async def invoke_text(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model_scene: str = "lightweight",
        max_tokens: int = 800,
        temperature: float = 0.2,
        metadata: dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        required_endpoint: str | None = None,
    ) -> ModelGatewayResponse:
        metadata_payload = dict(metadata or {})
        observability_context = {
            key: metadata_payload.pop(key, None)
            for key in (
                "usage_id",
                "root_trace_id",
                "agent_run_id",
                "conversation_id",
                "turn_id",
                "source_message_id",
                "span_id",
                "agent_role",
                "price_snapshot_id",
                "total_cost",
            )
        }
        business_scene = metadata_payload.pop("scene", None)
        if business_scene and "business_scene" not in metadata_payload:
            metadata_payload["business_scene"] = business_scene
        if response_format:
            metadata_payload["response_format"] = dict(response_format)
        try:
            project_id = metadata_payload.get("project_id")
            result = await RuntimeCompletionService(
                self._db,
                project_id=project_id,
            ).complete(
                scene=model_scene,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
                response_format=(dict(response_format) if response_format else None),
                **({'required_endpoint': required_endpoint} if required_endpoint else {}),
            )
        except RuntimeCompletionError as exc:
            raise ModelGatewayExecutionError(
                str(exc),
                provider=exc.provider,
                model=exc.model,
            ) from exc
        await self._record_observability(
            result=result,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model_scene=model_scene,
            business_scene=str(business_scene or ""),
            metadata=metadata_payload,
            context=observability_context,
        )
        return ModelGatewayResponse(
            content=str(getattr(result, "content", result) or "").strip(),
            raw=result,
        )

    async def _record_observability(
        self,
        *,
        result: Any,
        system_prompt: str,
        user_prompt: str,
        model_scene: str,
        business_scene: str,
        metadata: dict[str, Any],
        context: dict[str, Any],
    ) -> None:
        root_trace_id = str(context.get("root_trace_id") or "")
        agent_run_id = str(context.get("agent_run_id") or "")
        conversation_id = str(context.get("conversation_id") or "")
        turn_id = str(context.get("turn_id") or "")
        source_message_id = str(context.get("source_message_id") or turn_id)
        if self._db is None or not all((root_trace_id, agent_run_id, conversation_id, source_message_id)):
            return
        try:
            usage = extract_model_usage(result)
            provider = str(getattr(result, "provider", "") or "") or None
            model_name = str(getattr(result, "model", "") or "") or None
            duration_ms = getattr(result, "latency_ms", None)
            call_kind = business_scene or model_scene
            agent_role = str(
                context.get("agent_role")
                or metadata.get("data_gov_agent_role")
                or ("evaluation" if call_kind == "offline_evaluation" else "lightweight")
            ).strip() or "primary"
            span_record = SpanRecord(
                root_trace_id=root_trace_id,
                agent_run_id=agent_run_id,
                span_kind="llm",
                name=call_kind,
                project_id=metadata.get("project_id"),
                conversation_id=conversation_id,
                turn_id=turn_id or None,
                source_message_id=source_message_id,
                input={
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ]
                },
                output={"content": str(getattr(result, "content", result) or "")},
                provider=provider,
                model=model_name,
                token_usage=usage.model_dump(),
                duration_ms=float(duration_ms) if duration_ms is not None else None,
                attributes={
                    "span_id": context.get("span_id"),
                    "model_scene": model_scene,
                    "business_scene": business_scene,
                    "call_kind": call_kind,
                    "agent_role": agent_role,
                },
            )
            span_result = await get_observability_service().write_span(span_record)
            try:
                await upsert_span_index(
                    self._db,
                    record=span_record,
                    write_result=span_result,
                    sequence=None,
                )
            except Exception as exc:
                logger.warning(
                    "ModelGateway span index degraded trace=%s agent_run=%s reason=%s",
                    root_trace_id,
                    agent_run_id,
                    str(exc)[:300],
                )
            await record_model_usage(
                self._db,
                context=ModelUsageContext(
                    usage_id=str(context.get("usage_id") or f"usage_{uuid4().hex}"),
                    root_trace_id=root_trace_id,
                    agent_run_id=agent_run_id,
                    span_id=span_result.mlflow_span_id or context.get("span_id"),
                    project_id=metadata.get("project_id"),
                    conversation_id=conversation_id,
                    turn_id=turn_id or None,
                    source_message_id=source_message_id,
                    model_config_id=metadata.get("model_config_id"),
                    agent_role=agent_role,
                    provider=provider,
                    model_name=model_name,
                    call_kind=call_kind,
                    price_snapshot_id=context.get("price_snapshot_id"),
                    total_cost=context.get("total_cost") or 0,
                    duration_ms=float(duration_ms) if duration_ms is not None else None,
                ),
                usage=usage,
            )
            result_status = str(getattr(span_result, "status", "") or "")
            await update_trace_observability(
                self._db,
                root_trace_id=root_trace_id,
                agent_run_id=agent_run_id,
                observability_status={
                    "available": "available",
                    "disabled": "disabled",
                }.get(result_status, "degraded"),
                mlflow_trace_id=(
                    str(getattr(span_result, "mlflow_trace_id", "") or "") or None
                ),
                mlflow_span_id=(
                    str(getattr(span_result, "mlflow_span_id", "") or "") or None
                ),
                span_count_delta=1 if result_status == "available" else 0,
            )
        except Exception as exc:
            logger.warning(
                "ModelGateway observability degraded trace=%s agent_run=%s reason=%s",
                root_trace_id,
                agent_run_id,
                str(exc)[:300],
            )
