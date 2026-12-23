"""User-safe diagnostics for the AI Workbench execution chain."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from services.ai_runtime.runtime_policy import (
    get_runtime_policy,
    get_runtime_policy_metadata,
    runtime_policy_metadata,
)


Check = Dict[str, Any]


def _check(
    key: str,
    label: str,
    status: str,
    summary: str,
    *,
    duration_ms: Optional[int] = None,
    details: Optional[Dict[str, Any]] = None,
) -> Check:
    row: Check = {
        "key": key,
        "label": label,
        "status": status,
        "summary": summary,
        "details": details or {},
    }
    if duration_ms is not None:
        row["duration_ms"] = max(int(duration_ms), 0)
    return row


def _report_status(checks: list[Check]) -> str:
    statuses = {str(item.get("status") or "") for item in checks}
    if "failed" in statuses:
        return "failed"
    if "warning" in statuses:
        return "warning"
    return "passed"


async def _default_model_config_loader(db: AsyncSession) -> Optional[Dict[str, Any]]:
    from services.platform_model_runtime import (
        PlatformModelError,
        build_domain_chat_config,
        is_platform_model_mode,
        resolve_verified_domain_id,
    )

    if is_platform_model_mode():
        try:
            domain_id = await resolve_verified_domain_id(db)
            return await build_domain_chat_config(domain_id, scene="default")
        except PlatformModelError:
            return None

    from services.llm_service import get_llm_service

    return await get_llm_service(db).get_config(scene="default")


def _default_redis_factory():
    import redis.asyncio as redis

    url = settings.CELERY_BROKER_URL or settings.REDIS_URL
    return redis.from_url(url, decode_responses=True)


async def _close_redis(client: Any) -> None:
    close = getattr(client, "aclose", None) or getattr(client, "close", None)
    if close is None:
        return
    result = close()
    if isinstance(result, Awaitable):
        await result


async def build_preflight_report(
    *,
    db: AsyncSession,
    redis_factory: Callable[[], Any] = _default_redis_factory,
    worker_ids_loader: Optional[Callable[[str], list[str]]] = None,
    worker_registrations_loader: Optional[
        Callable[[str], list[dict[str, object]]]
    ] = None,
    model_config_loader: Callable[[AsyncSession], Awaitable[Optional[Dict[str, Any]]]] = _default_model_config_loader,
    queue_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Check each deterministic boundary without invoking the model."""
    from services.tasks.celery_app import get_active_worker_registrations

    diagnostic_id = f"diag_{uuid.uuid4().hex[:16]}"
    target_queue = str(queue_name or settings.CELERY_TASK_DEFAULT_QUEUE).strip()
    checks: list[Check] = [
        _check("backend", "主后端", "passed", "诊断接口可以正常响应。")
    ]

    started = time.perf_counter()
    try:
        await db.execute(select(1))
        checks.append(_check(
            "database",
            "运行状态存储",
            "passed",
            "数据库连接正常，AI 运行状态可以读取。",
            duration_ms=round((time.perf_counter() - started) * 1000),
        ))
    except Exception as exc:
        checks.append(_check(
            "database",
            "运行状态存储",
            "failed",
            "数据库不可用，AI 会话无法可靠保存运行状态。",
            duration_ms=round((time.perf_counter() - started) * 1000),
            details={"error": safe_technical_message(exc)},
        ))

    redis_client = None
    started = time.perf_counter()
    try:
        redis_client = redis_factory()
        await redis_client.ping()
        queue_depth = int(await redis_client.llen(target_queue))
        checks.append(_check(
            "redis",
            "Redis 与任务队列",
            "passed",
            "Redis 连接正常，目标队列可以读取。",
            duration_ms=round((time.perf_counter() - started) * 1000),
            details={"queue_name": target_queue, "queue_depth": queue_depth},
        ))
    except Exception as exc:
        checks.append(_check(
            "redis",
            "Redis 与任务队列",
            "failed",
            "Redis 或目标队列不可用，AI 任务无法投递。",
            duration_ms=round((time.perf_counter() - started) * 1000),
            details={"queue_name": target_queue, "error": safe_technical_message(exc)},
        ))
    finally:
        if redis_client is not None:
            await _close_redis(redis_client)

    started = time.perf_counter()
    try:
        if worker_registrations_loader is not None:
            registrations = await asyncio.to_thread(
                worker_registrations_loader,
                target_queue,
            )
        elif worker_ids_loader is not None:
            worker_ids = await asyncio.to_thread(worker_ids_loader, target_queue)
            registrations = [
                {"worker_id": worker_id, "concurrency": 1}
                for worker_id in worker_ids
            ]
        else:
            registrations = await asyncio.to_thread(
                get_active_worker_registrations,
                target_queue,
            )
        worker_ids = [str(item.get("worker_id") or "") for item in registrations]
        execution_slots = sum(
            max(int(item.get("concurrency") or 1), 1)
            for item in registrations
        )
        if worker_ids:
            checks.append(_check(
                "worker",
                "AI Worker",
                "passed",
                f"目标队列有 {len(worker_ids)} 个可用 Worker，共 {execution_slots} 个执行槽。",
                duration_ms=round((time.perf_counter() - started) * 1000),
                details={
                    "queue_name": target_queue,
                    "worker_count": len(worker_ids),
                    "execution_slots": execution_slots,
                    "workers": worker_ids,
                    "registrations": registrations,
                },
            ))
        else:
            checks.append(_check(
                "worker",
                "AI Worker",
                "failed",
                f"目标队列 {target_queue} 没有可用 Worker，AI 任务不会被执行。",
                duration_ms=round((time.perf_counter() - started) * 1000),
                details={
                    "queue_name": target_queue,
                    "worker_count": 0,
                    "execution_slots": 0,
                    "workers": [],
                    "registrations": [],
                },
            ))
    except Exception as exc:
        checks.append(_check(
            "worker",
            "AI Worker",
            "failed",
            "无法读取 AI Worker 心跳。",
            duration_ms=round((time.perf_counter() - started) * 1000),
            details={"queue_name": target_queue, "error": safe_technical_message(exc)},
        ))

    started = time.perf_counter()
    try:
        config = await model_config_loader(db)
        model_name = str((config or {}).get("model_name") or "").strip()
        base_url = str((config or {}).get("base_url") or "").strip()
        api_key = str((config or {}).get("api_key") or "").strip()
        from app.schemas.ai_runtime_events import RuntimeLLMConfig

        runtime_config = RuntimeLLMConfig.from_db_config(config or {}, scene="default")
        api_key_required = runtime_config.provider not in {
            "openai_compat",
            "configured",
            "custom",
            "private",
        }
        if model_name and base_url and (api_key or not api_key_required):
            checks.append(_check(
                "model_config",
                "通用大模型配置",
                "passed",
                f"通用大模型 {model_name} 已配置。",
                duration_ms=round((time.perf_counter() - started) * 1000),
                details={
                    "model_name": model_name,
                    "base_url": base_url,
                    "provider": runtime_config.provider,
                    "request_profile": runtime_config.request_profile,
                },
            ))
        else:
            checks.append(_check(
                "model_config",
                "通用大模型配置",
                "failed",
                "通用大模型配置不完整，请检查模型名称、地址和密钥。",
                duration_ms=round((time.perf_counter() - started) * 1000),
                details={
                    "model_name": model_name,
                    "base_url": base_url,
                    "provider": runtime_config.provider,
                    "request_profile": runtime_config.request_profile,
                },
            ))
    except Exception as exc:
        checks.append(_check(
            "model_config",
            "通用大模型配置",
            "failed",
            "读取通用大模型配置失败。",
            duration_ms=round((time.perf_counter() - started) * 1000),
            details={"error": safe_technical_message(exc)},
        ))

    try:
        runtime_policy = await get_runtime_policy_metadata(db)
    except Exception:
        runtime_policy = runtime_policy_metadata(
            await get_runtime_policy(None),
            source="environment",
        )

    return {
        "diagnostic_id": diagnostic_id,
        "status": _report_status(checks),
        "queue_name": target_queue,
        "runtime_policy": runtime_policy,
        "checks": checks,
    }


def _chunk_text(chunk: Any) -> str:
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(item.get("text") or "")
            for item in content
            if isinstance(item, dict) and str(item.get("type") or "") in {"text", "output_text"}
        )
    return ""


async def stream_model_probe(
    *,
    llm: Any,
    model_name: str,
    provider: str = "",
    request_profile: str = "standard",
    transport: str = "",
    clock: Callable[[], float] = time.perf_counter,
) -> Dict[str, Any]:
    """Execute one harmless streamed model request and measure user-visible latency."""
    from langchain_core.messages import HumanMessage

    started = clock()
    first_chunk_at: Optional[float] = None
    first_text_at: Optional[float] = None
    parts: list[str] = []
    usage: Dict[str, int] = {}
    termination_reason = "completed"
    resolved_transport = transport or (
        "litellm" if "litellm" in type(llm).__name__.lower() else "responses"
    )
    try:
        async for chunk in llm.astream([
            HumanMessage(content="这是一次链路诊断。请只回复：诊断通过")
        ]):
            if first_chunk_at is None:
                first_chunk_at = clock()
            text = _chunk_text(chunk)
            if text:
                if first_text_at is None:
                    first_text_at = clock()
                parts.append(text)
            raw_usage = getattr(chunk, "usage_metadata", None)
            if isinstance(raw_usage, dict):
                for key in ("input_tokens", "output_tokens", "total_tokens"):
                    if raw_usage.get(key) is not None:
                        usage[key] = int(raw_usage[key])
            response_metadata = getattr(chunk, "response_metadata", None)
            if isinstance(response_metadata, dict):
                termination_reason = str(
                    response_metadata.get("finish_reason")
                    or response_metadata.get("stop_reason")
                    or termination_reason
                )
        finished = clock()
    except Exception as exc:
        finished = clock()
        return {
            "status": "failed",
            "error_code": "model_probe_failed",
            "summary": "模型接口调用失败，请查看技术详情。",
            "technical_message": safe_technical_message(exc),
            "model_name": model_name,
            "provider": provider,
            "request_profile": request_profile,
            "transport": resolved_transport,
            "termination_reason": "failed",
            "metrics": {"total_ms": round((finished - started) * 1000)},
        }

    response = "".join(parts).strip()
    if not response:
        return {
            "status": "failed",
            "error_code": "model_empty_response",
            "summary": "模型请求已结束，但没有返回可显示文本。",
            "technical_message": "The stream completed without text content.",
            "model_name": model_name,
            "provider": provider,
            "request_profile": request_profile,
            "transport": resolved_transport,
            "termination_reason": "empty_response",
            "metrics": {"total_ms": round((finished - started) * 1000)},
        }

    generation_seconds = max(finished - (first_text_at or started), 0.001)
    output_tokens = int(usage.get("output_tokens") or 0)
    metrics: Dict[str, Any] = {
        "first_chunk_ms": round(((first_chunk_at or finished) - started) * 1000),
        "first_text_ms": round(((first_text_at or finished) - started) * 1000),
        "total_ms": round((finished - started) * 1000),
        "output_characters": len(response),
        "characters_per_second": round(len(response) / generation_seconds, 2),
        **usage,
    }
    if output_tokens:
        metrics["output_tokens_per_second"] = round(output_tokens / generation_seconds, 2)
    return {
        "status": "passed",
        "summary": "模型流式响应正常。",
        "model_name": model_name,
        "provider": provider,
        "request_profile": request_profile,
        "transport": resolved_transport,
        "termination_reason": termination_reason,
        "response_preview": response[:120],
        "metrics": metrics,
    }


_LIGHTWEIGHT_STRUCTURED_PROBE_FIELDS = [
    {
        "field_id": "orders.order_id",
        "table_name": "orders",
        "table_label": "订单",
        "field_name": "order_id",
        "source_label": "order_id",
        "observed_type": "string",
        "sample_values": ["ORD-1001", "ORD-1002"],
        "existing_description": "",
    },
    {
        "field_id": "orders.status",
        "table_name": "orders",
        "table_label": "订单",
        "field_name": "status",
        "source_label": "status",
        "observed_type": "string",
        "sample_values": ["paid", "shipped"],
        "existing_description": "",
    },
]


async def structured_lightweight_model_probe(
    *,
    completion_service: Any | None = None,
) -> Dict[str, Any]:
    """Probe the real non-streaming JSON contract used by field enrichment."""

    from services.ai_runtime.runtime_completion import (
        RuntimeCompletionError,
        RuntimeCompletionService,
    )
    from services.field_semantic_enrichment import (
        FieldSemanticEnrichmentContractError,
        _json_object,
        _validate_response,
    )

    service = completion_service or RuntimeCompletionService()
    try:
        completion = await service.complete(
            scene="lightweight",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是字段语义结构化探针。仅返回 JSON 对象，根字段为 fields。"
                        "逐项保留 field_id，并为每项生成非空 display_name 和 description。"
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {"fields": _LIGHTWEIGHT_STRUCTURED_PROBE_FIELDS},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                },
            ],
            response_format={"type": "json_object"},
            max_tokens=600,
            temperature=0.0,
        )
    except RuntimeCompletionError as exc:
        return {
            "status": "failed",
            "error_code": f"lightweight_structured_{exc.code}",
            "summary": "轻量模型结构化请求失败，请查看技术详情。",
            "technical_message": safe_technical_message(exc),
            "model_name": exc.model,
            "provider": exc.provider,
            "requested_scene": "lightweight",
            "resolved_scene": exc.resolved_scene,
            "stream": False,
            "response_format": {"type": "json_object"},
            "metrics": {},
        }
    except Exception as exc:
        return {
            "status": "failed",
            "error_code": "lightweight_structured_model_request_failed",
            "summary": "轻量模型结构化请求失败，请查看技术详情。",
            "technical_message": safe_technical_message(exc),
            "requested_scene": "lightweight",
            "stream": False,
            "response_format": {"type": "json_object"},
            "metrics": {},
        }

    try:
        _validate_response(
            _json_object(completion.content),
            expected=_LIGHTWEIGHT_STRUCTURED_PROBE_FIELDS,
        )
    except FieldSemanticEnrichmentContractError as exc:
        return {
            "status": "failed",
            "error_code": "lightweight_structured_contract_failed",
            "summary": "轻量模型可连接，但结构化响应不符合字段语义契约。",
            "technical_message": safe_technical_message(exc),
            "model_name": completion.model,
            "provider": completion.provider,
            "requested_scene": completion.requested_scene,
            "resolved_scene": completion.resolved_scene,
            "api_mode": completion.api_mode,
            "request_profile": completion.request_profile,
            "transport": "litellm_completion",
            "stream": False,
            "response_format": {"type": "json_object"},
            "metrics": {"total_ms": round(completion.latency_ms)},
            "usage": dict(completion.usage or {}),
        }

    return {
        "status": "passed",
        "summary": "轻量模型非流式 JSON 结构化响应正常。",
        "model_name": completion.model,
        "provider": completion.provider,
        "requested_scene": completion.requested_scene,
        "resolved_scene": completion.resolved_scene,
        "api_mode": completion.api_mode,
        "request_profile": completion.request_profile,
        "transport": "litellm_completion",
        "stream": False,
        "response_format": {"type": "json_object"},
        "metrics": {"total_ms": round(completion.latency_ms)},
        "usage": dict(completion.usage or {}),
    }


def aggregate_model_probe_results(
    stream_result: Dict[str, Any],
    structured_result: Dict[str, Any],
) -> Dict[str, Any]:
    """Keep the legacy top-level probe shape while exposing both contracts."""

    checks = [
        {
            "key": "default_streaming_model",
            "label": "通用模型流式响应",
            **dict(stream_result or {}),
        },
        {
            "key": "lightweight_structured_model",
            "label": "轻量模型结构化响应",
            **dict(structured_result or {}),
        },
    ]
    failed = next(
        (item for item in checks if str(item.get("status") or "") == "failed"),
        None,
    )
    warning = next(
        (item for item in checks if str(item.get("status") or "") == "warning"),
        None,
    )
    selected = failed or warning or checks[0]
    status = "failed" if failed else ("warning" if warning else "passed")
    result = {
        key: value
        for key, value in selected.items()
        if key not in {"key", "label"}
    }
    result["status"] = status
    result["summary"] = (
        str(selected.get("summary") or "模型诊断失败。")
        if status != "passed"
        else "通用模型流式响应和轻量模型结构化响应均正常。"
    )
    result["checks"] = checks
    return result


async def run_configured_model_probe(*, project_id: int = 0) -> Dict[str, Any]:
    from app.database import AsyncSessionLocal
    from services.ai_runtime.llm_factory import build_langchain_llm_for_module
    from services.ai_runtime.runtime_completion import RuntimeCompletionService
    from services.llm_service import get_llm_service

    async with AsyncSessionLocal() as db:
        from services.platform_model_runtime import (
            PlatformModelError,
            build_domain_chat_config,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        runtime_policy = await get_runtime_policy(db)
        run_timeout_seconds = max(int(runtime_policy["run_timeout_seconds"]), 1)
        probe_started = time.perf_counter()
        platform_error: PlatformModelError | None = None
        if is_platform_model_mode():
            try:
                domain_id = await resolve_verified_domain_id(db, project_id=project_id or None)
                config = await build_domain_chat_config(domain_id, scene="default")
            except PlatformModelError as exc:
                config = None
                platform_error = exc
        else:
            config = await get_llm_service(db).get_config(scene="default")
        model_name = str((config or {}).get("model_name") or "").strip()
        if not config or not model_name:
            stream_result = {
                "status": "failed",
                "error_code": platform_error.code if platform_error else "model_config_missing",
                "summary": str(platform_error) if platform_error else "未找到可用的通用大模型配置。",
                "technical_message": (
                    str(platform_error)
                    if platform_error
                    else "Default model configuration is unavailable."
                ),
                "metrics": {},
            }
        else:
            llm = await build_langchain_llm_for_module(
                db,
                "ai_runtime_diagnostics",
                project_id=project_id,
                model_scene="default",
            )
            if llm is None:
                stream_result = {
                    "status": "failed",
                    "error_code": "model_client_unavailable",
                    "summary": "通用大模型客户端创建失败。",
                    "technical_message": "The configured model client could not be created.",
                    "model_name": model_name,
                    "metrics": {},
                }
            else:
                from app.schemas.ai_runtime_events import RuntimeLLMConfig

                runtime_config = RuntimeLLMConfig.from_db_config(config, scene="default")
                try:
                    stream_result = await asyncio.wait_for(
                        stream_model_probe(
                            llm=llm,
                            model_name=model_name,
                            provider=runtime_config.provider,
                            request_profile=runtime_config.request_profile,
                            transport=(
                                "responses"
                                if runtime_config.api_mode == "responses"
                                else "litellm"
                            ),
                        ),
                        timeout=run_timeout_seconds,
                    )
                except asyncio.TimeoutError:
                    stream_result = {
                        "status": "failed",
                        "error_code": "model_probe_timeout",
                        "summary": "模型诊断超过整轮运行时限。",
                        "technical_message": (
                            "The configured runtime policy deadline was exceeded "
                            f"({run_timeout_seconds} seconds)."
                        ),
                        "model_name": model_name,
                        "provider": runtime_config.provider,
                        "request_profile": runtime_config.request_profile,
                        "transport": (
                            "responses"
                            if runtime_config.api_mode == "responses"
                            else "litellm"
                        ),
                        "termination_reason": "runtime_policy_timeout",
                        "metrics": {"total_ms": run_timeout_seconds * 1000},
                    }

        remaining_seconds = max(
            run_timeout_seconds - (time.perf_counter() - probe_started),
            0.0,
        )
        if remaining_seconds <= 0:
            structured_result = {
                "status": "failed",
                "error_code": "lightweight_structured_probe_timeout",
                "summary": "轻量模型结构化探针未能在整轮诊断时限内执行。",
                "technical_message": (
                    "The structured probe was skipped because the runtime deadline "
                    "was exhausted by the streaming probe."
                ),
                "requested_scene": "lightweight",
                "stream": False,
                "response_format": {"type": "json_object"},
                "metrics": {},
            }
        else:
            try:
                structured_result = await asyncio.wait_for(
                    structured_lightweight_model_probe(
                        completion_service=RuntimeCompletionService(
                            db,
                            project_id=project_id or None,
                        ),
                    ),
                    timeout=remaining_seconds,
                )
            except asyncio.TimeoutError:
                structured_result = {
                    "status": "failed",
                    "error_code": "lightweight_structured_probe_timeout",
                    "summary": "轻量模型结构化探针超过整轮诊断时限。",
                    "technical_message": (
                        "The structured probe exceeded the remaining runtime deadline."
                    ),
                    "requested_scene": "lightweight",
                    "stream": False,
                    "response_format": {"type": "json_object"},
                    "metrics": {"total_ms": round(remaining_seconds * 1000)},
                }

        return aggregate_model_probe_results(stream_result, structured_result)


def safe_technical_message(error: Any, *, limit: int = 600) -> str:
    text = str(error or error.__class__.__name__).strip()
    text = re.sub(r"\bsk-[A-Za-z0-9._-]+", "[REDACTED_API_KEY]", text)
    text = re.sub(
        r"(?i)(authorization\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+",
        r"\1[REDACTED]",
        text,
    )
    return text[:limit]
