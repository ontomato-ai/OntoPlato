"""Provider usage normalization and idempotent model-call accounting."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_observability import AIModelUsageLedger


class ModelUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    reported_total_tokens: int = 0
    billable_total_tokens: int = 0
    measurement_type: str = "unavailable"
    provider_request_id: Optional[str] = None
    finish_reason: Optional[str] = None


class ModelUsageContext(BaseModel):
    usage_id: str
    root_trace_id: str
    agent_run_id: str
    span_id: Optional[str] = None
    project_id: Optional[int] = None
    conversation_id: str
    turn_id: Optional[str] = None
    source_message_id: str
    model_config_id: Optional[int] = None
    agent_role: str = "primary"
    provider: Optional[str] = None
    model_name: Optional[str] = None
    call_kind: str = "chat"
    price_snapshot_id: Optional[str] = None
    total_cost: Decimal = Decimal("0")
    input_cost_usd: Decimal = Decimal("0")
    output_cost_usd: Decimal = Decimal("0")
    estimated_cost_usd: Decimal = Decimal("0")
    duration_ms: Optional[float] = None
    ttft_ms: Optional[float] = None
    error_code: Optional[str] = None


def extract_model_usage(response: Any) -> ModelUsage:
    payload = _as_dict(response)
    response_metadata = _as_dict(_read(response, "response_metadata"))
    usage = _as_dict(_read(response, "usage_metadata"))
    if not usage:
        usage = _as_dict(_read(response, "usage"))
    if not usage:
        usage = _as_dict(response_metadata.get("token_usage") or response_metadata.get("usage"))
    if not usage and isinstance(payload, dict):
        response_metadata = _as_dict(payload.get("response_metadata")) or response_metadata
        usage = _as_dict(
            payload.get("usage_metadata")
            or payload.get("usage")
            or response_metadata.get("token_usage")
            or response_metadata.get("usage")
        )

    input_tokens = _int(usage.get("input_tokens", usage.get("prompt_tokens")))
    output_tokens = _int(usage.get("output_tokens", usage.get("completion_tokens")))
    reported_total = _int(usage.get("total_tokens", usage.get("reported_total_tokens")))
    input_details = _as_dict(
        usage.get("input_token_details")
        or usage.get("prompt_tokens_details")
    )
    output_details = _as_dict(
        usage.get("output_token_details")
        or usage.get("completion_tokens_details")
    )
    cache_read = _int(
        input_details.get("cache_read", input_details.get("cached_tokens", usage.get("cache_read_tokens")))
    )
    cache_write = _int(input_details.get("cache_write", usage.get("cache_write_tokens")))
    reasoning = _int(
        output_details.get("reasoning", output_details.get("reasoning_tokens", usage.get("reasoning_tokens")))
    )
    billable_total = reported_total or input_tokens + output_tokens
    request_id = (
        response_metadata.get("request_id")
        or response_metadata.get("id")
        or payload.get("request_id")
        or payload.get("id")
    )
    finish_reason = (
        response_metadata.get("finish_reason")
        or response_metadata.get("stop_reason")
        or payload.get("finish_reason")
    )
    return ModelUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        cache_write_tokens=cache_write,
        reasoning_tokens=reasoning,
        reported_total_tokens=reported_total,
        billable_total_tokens=billable_total,
        measurement_type="provider_reported" if usage else "unavailable",
        provider_request_id=str(request_id) if request_id else None,
        finish_reason=str(finish_reason) if finish_reason else None,
    )


async def record_model_usage(
    session: AsyncSession,
    *,
    context: ModelUsageContext,
    usage: ModelUsage,
) -> AIModelUsageLedger:
    existing = (
        await session.execute(
            select(AIModelUsageLedger).where(AIModelUsageLedger.usage_id == context.usage_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    if usage.provider_request_id and context.provider:
        existing = (
            await session.execute(
                select(AIModelUsageLedger).where(
                    and_(
                        AIModelUsageLedger.provider == context.provider,
                        AIModelUsageLedger.provider_request_id == usage.provider_request_id,
                    )
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing

    row = AIModelUsageLedger(
        usage_id=context.usage_id,
        root_trace_id=context.root_trace_id,
        agent_run_id=context.agent_run_id,
        span_id=context.span_id,
        project_id=context.project_id,
        conversation_id=context.conversation_id,
        turn_id=context.turn_id,
        source_message_id=context.source_message_id,
        model_config_id=context.model_config_id,
        agent_role=context.agent_role or "primary",
        provider=context.provider,
        model_name=context.model_name,
        call_kind=context.call_kind,
        provider_request_id=usage.provider_request_id,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        cache_write_tokens=usage.cache_write_tokens,
        reasoning_tokens=usage.reasoning_tokens,
        reported_total_tokens=usage.reported_total_tokens,
        billable_total_tokens=usage.billable_total_tokens,
        measurement_type=usage.measurement_type,
        input_cost_usd=context.input_cost_usd,
        output_cost_usd=context.output_cost_usd,
        estimated_cost_usd=context.estimated_cost_usd,
        price_snapshot_id=context.price_snapshot_id,
        total_cost=context.total_cost,
        duration_ms=context.duration_ms,
        ttft_ms=context.ttft_ms,
        finish_reason=usage.finish_reason,
        error_code=context.error_code,
    )
    session.add(row)
    await session.flush()
    return row


def _read(value: Any, key: str) -> Any:
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if value is None:
        return {}
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        dumped = model_dump()
        return dumped if isinstance(dumped, dict) else {}
    raw = getattr(value, "__dict__", None)
    return dict(raw) if isinstance(raw, dict) else {}


def _int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0
