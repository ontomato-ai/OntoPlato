"""LangChain model factory for the unified Harness runtime."""

from __future__ import annotations

import logging
from typing import Any
from copy import deepcopy
import hashlib
import os
import time

from sqlalchemy.ext.asyncio import AsyncSession

from services.ai_runtime.runtime_policy import get_runtime_policy

logger = logging.getLogger(__name__)
_LLM_CACHE: dict[tuple[Any, ...], Any] = {}
_CONFIG_CACHE: dict[tuple[str], tuple[float, dict[str, Any] | None]] = {}


def clear_langchain_llm_cache() -> None:
    """Clear process-local LangChain LLM/config caches after model settings mutate."""
    _LLM_CACHE.clear()
    _CONFIG_CACHE.clear()


async def build_langchain_llm_for_module(
    db: AsyncSession,
    module: str,
    project_id: int = 0,
    model_scene: str = "default",
    model_config_id: int | None = None,
) -> Any | None:
    """Create the chat model configured for a managed platform scene.

    Harness Agent execution uses the default scene. Metadata tasks may request
    lightweight, which falls back to default in LLMService when unconfigured.

    ``model_config_id``：**会话级模型绑定**（2026-10-08）。为 None 时按场景默认
    （该场景 `is_active` 的档案）；非 None 时用绑定的那条档案；若它已被删除、
    已停用或是 embedding 档案，则**自动回退**到场景默认，不让会话因一次误绑定
    直接不可用。
    """
    try:
        from app.config import settings
        from app.schemas.ai_runtime_events import RuntimeLLMConfig
        from services.ai_runtime.litellm_config import (
            build_chat_litellm_kwargs,
            resolve_runtime_api_key,
        )
        from services.platform_model_runtime import (
            PlatformModelError,
            build_domain_chat_config,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        if is_platform_model_mode():
            domain_id = await resolve_verified_domain_id(
                db,
                project_id=project_id or None,
            )
            config = await build_domain_chat_config(domain_id, scene=model_scene)
        else:
            config = await _get_cached_config(
                db,
                scene=model_scene,
                model_config_id=model_config_id,
            )
        if not config:
            logger.warning(
                "[LangChainLLM] 无可用 LLM 配置: scene=%s module=%s project=%s bound_config=%s",
                model_scene,
                module,
                project_id,
                model_config_id,
            )
            return None

        base_url = config.get("base_url", "")
        api_key = config.get("api_key", "")
        model_name = config.get("model_name", "")
        if not base_url or not model_name:
            logger.warning(
                "[LangChainLLM] LLM 配置不完整 (scene=%s, base_url/model_name 缺失, config_id=%s). "
                "请在「系统设置 → 大模型配置」中检查对应模型配置。",
                model_scene,
                config.get("id"),
            )
            return None

        extra_config = config.get("config") or {}
        runtime_policy = await get_runtime_policy(db)
        temperature = extra_config.get("temperature", 0.3)
        max_tokens = extra_config.get("max_tokens") or extra_config.get("max_output_tokens")
        from services.llm_service import resolve_llm_timeout_seconds

        timeout_seconds = resolve_llm_timeout_seconds(
            extra_config,
            scene=str(config.get("scene") or model_scene),
            policy=runtime_policy,
        )
        # 模型请求自动重试：模型配置可单独覆盖；未显式配置时用「AI 运行策略」
        # 的全局默认值，以应对大模型服务器偶发波动（连接失败/限流/5xx 等）。
        # 用 .get 兜底，兼容尚未包含重试字段的旧策略快照。
        configured_retries = extra_config.get("max_retries")
        if configured_retries is None or str(configured_retries).strip() == "":
            max_retries = max(0, int(runtime_policy.get("model_max_retries", 3)))
        else:
            max_retries = max(0, int(configured_retries))
        retry_backoff_base = max(0, int(runtime_policy.get("model_retry_backoff_base_seconds", 2)))
        retry_backoff_max = max(0, int(runtime_policy.get("model_retry_backoff_max_seconds", 30)))
        stream_usage = extra_config.get("stream_usage", True)
        parallel_tool_calls = _as_bool(extra_config.get("parallel_tool_calls"), default=False)
        api_mode = str(extra_config.get("api_mode") or "chat_completions").strip().lower()
        use_responses_api = api_mode == "responses"
        runtime_config = RuntimeLLMConfig.from_db_config(
            config,
            scene=str(config.get("scene") or model_scene),
            overrides={
                "temperature": temperature,
                "max_output_tokens": max_tokens,
                "timeout_seconds": timeout_seconds,
                "stream_usage": stream_usage,
                "parallel_tool_calls": parallel_tool_calls,
                "api_mode": api_mode,
            },
            policy=runtime_policy,
        )
        resolved_api_key = resolve_runtime_api_key(runtime_config)
        if not resolved_api_key:
            logger.warning(
                "[LangChainLLM] 官方模型配置缺少 API Key (scene=%s provider=%s config_id=%s).",
                model_scene,
                runtime_config.provider,
                config.get("id"),
            )
            return None

        cache_key = (
            config.get("id"),
            config.get("platform_domain_id"),
            model_name,
            base_url,
            temperature,
            max_tokens,
            timeout_seconds,
            max_retries,
            retry_backoff_base,
            retry_backoff_max,
            bool(stream_usage),
            parallel_tool_calls,
            api_mode,
            runtime_config.reasoning_effort,
            runtime_config.merge_system_messages,
            runtime_policy["model_first_token_timeout_seconds"],
            runtime_policy["model_idle_timeout_seconds"],
            runtime_policy["tool_idle_timeout_seconds"],
            hashlib.sha1(str(api_key).encode("utf-8")).hexdigest(),
            json_safe_config_hash(extra_config),
        )
        cached = _LLM_CACHE.get(cache_key)
        if cached is not None:
            return cached

        if use_responses_api:
            from services.ai_runtime.reasoning import build_reasoning_request_options
            from services.ai_runtime.reasoning_chat_openai import (
                ReasoningCompatibleChatOpenAI,
                build_observed_http_async_client,
            )

            reasoning = build_reasoning_request_options(
                model_name=model_name,
                base_url=base_url,
                configured_effort=runtime_config.reasoning_effort,
                scene=str(config.get("scene") or model_scene),
            )
            llm_kwargs: dict[str, Any] = {
                "model": model_name,
                "base_url": base_url,
                "api_key": resolved_api_key,
                "max_tokens": max_tokens,
                "stream_usage": stream_usage,
                # 首段响应与连续无输出时限只服从持久化运行策略，关闭依赖内置的
                # 120 秒分块超时，避免其提前中断统一 Harness 执行。
                "stream_chunk_timeout": None,
                "timeout": timeout_seconds,
                "max_retries": max_retries,
                "http_async_client": build_observed_http_async_client(
                    timeout_seconds=float(timeout_seconds),
                ),
                "model_wait_log_interval_seconds": float(
                    max(1, min(
                        int(settings.AI_RUNTIME_MODEL_WAIT_LOG_INTERVAL_SECONDS),
                        runtime_policy["model_first_token_timeout_seconds"],
                    ))
                ),
                "model_first_content_timeout_seconds": float(
                    runtime_policy["model_first_token_timeout_seconds"]
                ),
                "model_idle_timeout_seconds": float(
                    runtime_policy["model_idle_timeout_seconds"]
                ),
                "temperature": None if reasoning.omit_sampling_parameters else temperature,
                "use_responses_api": True,
                "reasoning_enabled": runtime_config.reasoning_enabled,
            }
            if reasoning.responses_reasoning:
                llm_kwargs["reasoning"] = reasoning.responses_reasoning
            llm = ReasoningCompatibleChatOpenAI(**llm_kwargs)
        else:
            from services.ai_runtime import observed_litellm

            llm_kwargs = build_chat_litellm_kwargs(
                runtime_config,
                max_retries=max_retries,
            )
            llm_kwargs["model_wait_log_interval_seconds"] = float(
                max(1, min(
                    int(settings.AI_RUNTIME_MODEL_WAIT_LOG_INTERVAL_SECONDS),
                    runtime_policy["model_first_token_timeout_seconds"],
                ))
            )
            llm_kwargs["model_first_content_timeout_seconds"] = float(
                runtime_policy["model_first_token_timeout_seconds"]
            )
            llm_kwargs["model_idle_timeout_seconds"] = float(
                runtime_policy["model_idle_timeout_seconds"]
            )
            llm_kwargs["reasoning_enabled"] = runtime_config.reasoning_enabled
            llm_kwargs["merge_system_messages"] = runtime_config.merge_system_messages
            llm_kwargs["retry_backoff_base_seconds"] = float(retry_backoff_base)
            llm_kwargs["retry_backoff_max_seconds"] = float(retry_backoff_max)
            llm = observed_litellm.ObservedChatLiteLLM(**llm_kwargs)
        from services.ai_runtime.context_budget import apply_context_budget_profile

        llm = apply_context_budget_profile(llm, extra_config)
        # 记账用：本轮/该客户端实际用的是哪条模型档案（Harness 的 llm span 与
        # ai_model_usage_ledger.model_config_id 由此回填，监测中心才能按模型统计）。
        # 字段必须声明在 LLM 子类上（Pydantic 模型禁止动态属性）；这里只做防御性赋值，
        # 失败也不能影响模型创建本身。
        try:
            llm.data_gov_model_config_id = (
                int(config.get("id")) if config.get("id") is not None else None
            )
        except Exception as exc:  # pragma: no cover - 防御分支
            logger.warning("[LangChainLLM] 记录 model_config_id 失败: %s", exc)
        _LLM_CACHE[cache_key] = llm
        logger.info(
            "[LangChainLLM] 已创建模型客户端: transport=%s model=%s base_url=%s module=%s config_id=%s temp=%.2f max_tokens=%s timeout=%ds max_retries=%s parallel_tool_calls=%s",
            "responses" if use_responses_api else "litellm",
            model_name,
            base_url,
            module,
            config.get("id"),
            temperature,
            max_tokens,
            timeout_seconds,
            max_retries,
            parallel_tool_calls,
        )
        return llm
    except PlatformModelError:
        raise
    except Exception as exc:
        logger.warning("[LangChainLLM] 创建失败: %s", exc)
        return None


async def _get_cached_config(
    db: AsyncSession,
    *,
    scene: str = "default",
    model_config_id: int | None = None,
) -> dict[str, Any] | None:
    """Return a decrypted managed-scene config with a short process-local TTL.

    The database remains the source of truth. The cache only removes the
    repeated per-turn config/decrypt query from the Harness hot path; API
    mutation endpoints explicitly clear it.

    ``model_config_id``（会话级绑定）非空时优先取该档案；不可用（删除 / 停用 /
    embedding）则回退场景默认，并在日志里说明——绑定失效不应该让会话直接报错。
    """
    ttl_seconds = _config_cache_ttl_seconds()
    from services.llm_service import get_llm_service, normalize_llm_config_scene

    normalized_scene = normalize_llm_config_scene(scene)
    bound_id: int | None = None
    if model_config_id not in (None, ""):
        try:
            bound_id = int(model_config_id)
        except (TypeError, ValueError):
            bound_id = None
    cache_key = (normalized_scene, bound_id)
    now = time.monotonic()
    cached = _CONFIG_CACHE.get(cache_key)
    if cached is not None:
        expires_at, config = cached
        if expires_at > now:
            return deepcopy(config) if isinstance(config, dict) else None

    llm_service = get_llm_service(db)
    config = None
    if bound_id is not None:
        bound = await llm_service.get_config_by_id(bound_id)
        if bound and _bound_config_usable(bound, scene=normalized_scene):
            config = bound
        elif bound:
            logger.warning(
                "[LangChainLLM] 会话绑定的模型档案不适用于本场景，回退场景默认: "
                "config_id=%s scene=%s bound_scene=%s",
                bound_id,
                normalized_scene,
                bound.get("scene"),
            )
    if config is None:
        config = await llm_service.get_config(scene=normalized_scene)
    _CONFIG_CACHE[cache_key] = (now + ttl_seconds, deepcopy(config) if isinstance(config, dict) else None)
    return config


def _bound_config_usable(config: dict[str, Any], *, scene: str) -> bool:
    """绑定的档案能不能服务这个场景。

    只做**能力**判定，不看 `is_active`：会话绑定一条"候选"模型正是快捷切换的
    目的（候选 ≠ 平台默认）。embedding 与对话模型互不通用。
    """
    bound_scene = str(config.get("scene") or "")
    if scene == "embedding":
        return bound_scene == "embedding"
    return bound_scene != "embedding"


def _config_cache_ttl_seconds() -> float:
    # Model settings must take effect across Web/API and AI worker processes.
    # Operators may opt into a short cache explicitly when the database latency
    # justifies it and configuration changes are coordinated out of band.
    raw = os.getenv("AI_RUNTIME_LLM_CONFIG_CACHE_TTL_SECONDS", "0")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 300.0
    return max(0.0, min(value, 3600.0))


def _as_bool(value: Any, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off"}:
            return False
    return default


def json_safe_config_hash(value: Any) -> str:
    import json

    try:
        sanitized = deepcopy(value)
        if isinstance(sanitized, dict):
            sanitized.pop("api_key", None)
            sanitized.pop("apiKey", None)
            sanitized.pop("secret", None)
        return json.dumps(sanitized, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:
        return str(type(value).__name__)
