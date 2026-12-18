"""Shared non-streaming runtime completion for governed model calls."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping

from app.schemas.ai_runtime_events import RuntimeLLMConfig
from services.ai_runtime.litellm_config import resolve_runtime_api_key
from services.llm_service import normalize_llm_config_scene

logger = logging.getLogger(__name__)

# 现场最常见的问题是模型地址写错、额度不足、被网关拦住。这些都不该只抛异常不留痕：
# 没有日志时，管理员的排查工具在「AI 全部失败」的时刻什么也看不到。
_DETAIL_LIMIT = 300


def log_text(value: object) -> str:
    text = str(value or "").replace("\n", " ").strip()
    return text[:_DETAIL_LIMIT]


ConfigLoader = Callable[[Any, str], Awaitable[dict[str, Any] | None]]


class RuntimeCompletionError(RuntimeError):
    """A governed completion failed before a usable response was produced."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        provider: str = "",
        model: str = "",
        requested_scene: str = "",
        resolved_scene: str = "",
    ) -> None:
        self.code = str(code or "model_request_failed")
        self.provider = str(provider or "")
        self.model = str(model or "")
        self.requested_scene = str(requested_scene or "")
        self.resolved_scene = str(resolved_scene or "")
        super().__init__(str(message or "模型调用失败"))


@dataclass(frozen=True)
class RuntimeResolvedConfig:
    requested_scene: str
    resolved_scene: str
    source: dict[str, Any]
    runtime_config: RuntimeLLMConfig


@dataclass(frozen=True)
class RuntimeCompletionResult:
    content: str
    raw_response: Any
    provider: str
    model: str
    usage: dict[str, int]
    latency_ms: float
    requested_scene: str
    resolved_scene: str
    api_mode: str
    request_profile: str


def _normalize_usage(value: Any) -> dict[str, int]:
    usage = value if isinstance(value, Mapping) else {}
    prompt_tokens = usage.get("prompt_tokens", usage.get("input_tokens", 0))
    completion_tokens = usage.get("completion_tokens", usage.get("output_tokens", 0))
    total_tokens = usage.get("total_tokens", 0)
    normalized: dict[str, int] = {}
    for key, raw in (
        ("prompt_tokens", prompt_tokens),
        ("completion_tokens", completion_tokens),
        ("total_tokens", total_tokens),
    ):
        try:
            normalized[key] = max(int(raw or 0), 0)
        except (TypeError, ValueError):
            normalized[key] = 0
    if not normalized["total_tokens"]:
        normalized["total_tokens"] = (
            normalized["prompt_tokens"] + normalized["completion_tokens"]
        )
    return normalized


def _completion_error_code(error: Exception) -> str:
    text = str(error or "").strip().lower()
    status_code = getattr(error, "status_code", None)
    if status_code is None:
        status_code = getattr(getattr(error, "response", None), "status_code", None)
    try:
        normalized_status = int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        normalized_status = None

    if normalized_status in {401, 403} or any(
        marker in text
        for marker in ("unauthorized", "forbidden", "invalid api key", "incorrect api key")
    ):
        return "model_auth_failed"
    if "model_not_found" in text or normalized_status == 503:
        return "model_unavailable"
    if normalized_status in {400, 422} or any(
        marker in text
        for marker in (
            "unsupported response_format",
            "unsupported parameter",
            "invalid_request_error",
            "invalid request",
        )
    ):
        return "model_request_contract_failed"
    if any(
        marker in text
        for marker in (
            "all connection attempts failed",
            "connection refused",
            "connection reset",
            "name or service not known",
            "temporary failure in name resolution",
        )
    ):
        return "model_connection_failed"
    if isinstance(error, TimeoutError) or "timed out" in text or "timeout" in text:
        return "model_timeout"
    return "model_request_failed"


async def _default_config_loader(
    db: Any,
    scene: str,
    project_id: int | None = None,
) -> dict[str, Any] | None:
    from services.platform_model_runtime import (
        build_domain_chat_config,
        is_platform_model_mode,
        resolve_verified_domain_id,
    )

    if is_platform_model_mode():
        domain_id = await resolve_verified_domain_id(db, project_id=project_id)
        return await build_domain_chat_config(domain_id, scene=scene)

    from services.llm_service import get_llm_service

    return await get_llm_service(db).get_config(scene=scene)


class RuntimeCompletionService:
    """Execute one stateless completion using the governed runtime config."""

    def __init__(
        self,
        db: Any = None,
        *,
        config_loader: ConfigLoader | None = None,
        project_id: int | None = None,
    ) -> None:
        self._db = db
        self._config_loader = config_loader or _default_config_loader
        self._project_id = project_id

    async def _call_loader(self, db: Any, scene: str) -> dict[str, Any] | None:
        if self._config_loader is _default_config_loader:
            return await _default_config_loader(db, scene, project_id=self._project_id)
        return await self._config_loader(db, scene)

    async def _load_config(self, scene: str) -> dict[str, Any] | None:
        if self._db is not None:
            return await self._call_loader(self._db, scene)

        from app.database import AsyncSessionLocal

        async with AsyncSessionLocal() as db:
            return await self._call_loader(db, scene)

    async def resolve_config(self, *, scene: str) -> RuntimeResolvedConfig:
        from services.platform_model_runtime import PlatformModelError

        requested_scene = normalize_llm_config_scene(scene)
        try:
            source = await self._load_config(requested_scene)
        except PlatformModelError as exc:
            raise RuntimeCompletionError(
                str(exc),
                code=exc.code,
                requested_scene=requested_scene,
            ) from exc
        resolved_scene = requested_scene
        if source is None and requested_scene == "lightweight":
            source = await self._load_config("default")
            resolved_scene = "default"
        if not isinstance(source, dict):
            logger.error(
                "model_config_missing scene=%s 未配置可用模型，AI 调用无法开始",
                requested_scene,
            )
            raise RuntimeCompletionError(
                f"未找到 {requested_scene} 场景的可用模型配置",
                code="model_config_missing",
                requested_scene=requested_scene,
            )

        persisted_scene = str(source.get("scene") or "").strip()
        if persisted_scene:
            resolved_scene = normalize_llm_config_scene(persisted_scene)

        model_name = str(source.get("model_name") or "").strip()
        base_url = str(source.get("base_url") or "").strip()
        if not model_name or not base_url:
            logger.error(
                "model_config_incomplete scene=%s has_model=%s has_base_url=%s",
                resolved_scene,
                bool(model_name),
                bool(base_url),
            )
            raise RuntimeCompletionError(
                f"{resolved_scene} 场景模型配置不完整",
                code="model_config_incomplete",
                model=model_name,
                requested_scene=requested_scene,
                resolved_scene=resolved_scene,
            )

        config_payload = dict(source)
        config_payload["scene"] = str(source.get("scene") or resolved_scene)
        runtime_config = RuntimeLLMConfig.from_db_config(
            config_payload,
            scene=resolved_scene,
        )
        return RuntimeResolvedConfig(
            requested_scene=requested_scene,
            resolved_scene=resolved_scene,
            source=source,
            runtime_config=runtime_config,
        )

    async def _complete_at_trusted_endpoint(
        self, resolved, required_endpoint, messages, response_format, max_tokens, temperature,
    ) -> RuntimeCompletionResult:
        """固定目的地，仅走无代理、无跳转的 OpenAI Chat Completions 请求。"""
        import httpx

        config = resolved.runtime_config
        if config.base_url.rstrip('/') != required_endpoint or config.api_mode != 'chat_completions':
            raise RuntimeCompletionError('通用模型地址或接口模式不符合诊断配置', code='trusted_model_mismatch')
        endpoint = required_endpoint
        if not endpoint.endswith('/chat/completions'):
            endpoint += '/chat/completions'
        api_key = resolved.source.get('api_key')
        headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
        payload = {'model': config.model, 'messages': messages, 'max_tokens': max_tokens or 1200,
                   'temperature': temperature if temperature is not None else 0.2}
        if response_format:
            payload['response_format'] = response_format
        if self._db is not None:
            await self._db.rollback()
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=120) as client:
                response = await client.post(endpoint, json=payload, headers=headers)
                response.raise_for_status()
                body = response.json()
                content = str(body['choices'][0]['message']['content'] or '').strip()
                if not content or len(content) > 50_000:
                    raise ValueError('invalid report size')
        except (httpx.HTTPError, KeyError, TypeError, IndexError, ValueError):
            raise RuntimeCompletionError('受信任模型请求失败', code='trusted_model_request_failed') from None
        return RuntimeCompletionResult(
            content=content, raw_response=None, provider=config.provider, model=config.model,
            usage=_normalize_usage(body.get('usage')), latency_ms=(time.perf_counter() - started) * 1000,
            requested_scene=resolved.requested_scene, resolved_scene=resolved.resolved_scene,
            api_mode=config.api_mode, request_profile=config.request_profile,
        )

    async def complete(
        self,
        *,
        scene: str,
        messages: list[dict[str, str]],
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        required_endpoint: str | None = None,
    ) -> RuntimeCompletionResult:
        resolved = await self.resolve_config(scene=scene)
        if required_endpoint:
            return await self._complete_at_trusted_endpoint(
                resolved, required_endpoint, messages, response_format, max_tokens, temperature,
            )
        runtime_config = resolved.runtime_config
        source_config = dict(resolved.source.get("config") or {})
        # 结构化 JSON 抽取依赖 temperature 生效。没有保存推理档位时，
        # 在下游请求配置中显式传递「关闭」，保留已配置的推理档位。
        if response_format and not str(source_config.get("reasoning_effort") or "").strip():
            source_config["reasoning_effort"] = "none"
        effective_max_tokens = max_tokens
        if effective_max_tokens is None:
            configured_max = source_config.get("max_tokens") or source_config.get("max_output_tokens")
            effective_max_tokens = int(configured_max) if configured_max else 1200
        effective_temperature = (
            temperature
            if temperature is not None
            else float(source_config.get("temperature", 0.2))
        )

        # 归一化模型请求自动重试：与 Harness Agent 主链路同口径——模型配置可覆盖，
        # 未显式配置时用「AI 运行策略」的全局重试次数，应对大模型服务器偶发波动。
        from services.ai_runtime.runtime_policy import get_runtime_policy

        runtime_policy = await get_runtime_policy(self._db)
        configured_retries = source_config.get("max_retries")
        if configured_retries is None or str(configured_retries).strip() == "":
            max_retries = max(0, int(runtime_policy.get("model_max_retries", 3)))
        else:
            max_retries = max(0, int(configured_retries))

        from utils.llm.base import LLMConfig, Message
        from utils.llm.private_deploy import GenericOpenAICompatClient

        api_key = resolved.source.get("api_key")
        if not resolve_runtime_api_key(runtime_config) and not api_key:
            logger.error(
                "model_config_incomplete scene=%s provider=%s model=%s reason=missing_api_key",
                resolved.resolved_scene,
                runtime_config.provider,
                runtime_config.model,
            )
            raise RuntimeCompletionError(
                "官方模型配置缺少 API Key",
                code="model_config_incomplete",
                provider=runtime_config.provider,
                model=runtime_config.model,
                requested_scene=resolved.requested_scene,
                resolved_scene=resolved.resolved_scene,
            )

        extra_params = dict(source_config)
        extra_params["scene"] = resolved.resolved_scene
        extra_params["api_mode"] = runtime_config.api_mode
        extra_params["compatibility_profile"] = (
            source_config.get("compatibility_profile") or runtime_config.provider
        )
        # 禁用 litellm 内置重试（num_retries=0），改由下方自定义重试循环统一退避曲线，
        # 与 Harness 主链路对齐 model_retry_backoff_base/max_seconds。
        extra_params["max_retries"] = 0
        llm_config = LLMConfig(
            provider="openai_compat",
            model_name=runtime_config.model,
            api_endpoint=runtime_config.base_url,
            api_key=api_key,
            temperature=effective_temperature,
            max_tokens=effective_max_tokens,
            timeout=runtime_config.timeout_seconds,
            extra_params=extra_params,
        )
        client = GenericOpenAICompatClient(llm_config)

        retry_backoff_base = max(
            0.0, float(runtime_policy.get("model_retry_backoff_base_seconds", 2))
        )
        retry_backoff_max = max(
            retry_backoff_base,
            float(runtime_policy.get("model_retry_backoff_max_seconds", 30)),
        )

        from services.ai_runtime.model_request_events import classify_model_request_error

        started = time.perf_counter()
        last_exc: BaseException | None = None
        for attempt in range(max_retries + 1):
            try:
                response = await client.chat(
                    messages=[Message(**message) for message in messages],
                    temperature=effective_temperature,
                    max_tokens=effective_max_tokens,
                    **({"response_format": dict(response_format)} if response_format else {}),
                )
                last_exc = None
                break
            except RuntimeCompletionError:
                raise
            except Exception as exc:
                last_exc = exc
                reason = classify_model_request_error(exc, stream_started=False)
                logger.warning(
                    "model_request_attempt_failed scene=%s provider=%s model=%s attempt=%s/%s "
                    "retryable=%s code=%s error_type=%s detail=%s",
                    resolved.resolved_scene,
                    runtime_config.provider,
                    runtime_config.model,
                    attempt,
                    max_retries,
                    reason.retryable,
                    str(getattr(reason, "code", "-") or "-"),
                    type(exc).__name__,
                    log_text(exc),
                )
                if attempt >= max_retries or not reason.retryable:
                    break
                # 指数退避：base * 2^attempt，受 max 封顶（首次重试等待 base 秒）。
                delay_seconds = (
                    min(retry_backoff_base * (2 ** attempt), retry_backoff_max)
                    if retry_backoff_base > 0
                    else 0.0
                )
                if delay_seconds > 0:
                    await asyncio.sleep(delay_seconds)

        if last_exc is not None:
            logger.error(
                "model_request_failed scene=%s provider=%s model=%s code=%s attempts=%s detail=%s",
                resolved.resolved_scene,
                runtime_config.provider,
                runtime_config.model,
                _completion_error_code(last_exc),
                max_retries + 1,
                log_text(last_exc),
            )
            raise RuntimeCompletionError(
                str(last_exc) or type(last_exc).__name__,
                code=_completion_error_code(last_exc),
                provider=runtime_config.provider,
                model=runtime_config.model,
                requested_scene=resolved.requested_scene,
                resolved_scene=resolved.resolved_scene,
            ) from last_exc

        content = str(getattr(response, "content", "") or "").strip()
        if not content:
            logger.error(
                "model_empty_response scene=%s provider=%s model=%s",
                resolved.resolved_scene,
                runtime_config.provider,
                str(getattr(response, "model", "") or runtime_config.model),
            )
            raise RuntimeCompletionError(
                "模型请求已完成，但没有返回内容",
                code="model_empty_response",
                provider=runtime_config.provider,
                model=str(getattr(response, "model", "") or runtime_config.model),
                requested_scene=resolved.requested_scene,
                resolved_scene=resolved.resolved_scene,
            )
        return RuntimeCompletionResult(
            content=content,
            raw_response=getattr(response, "raw_response", response),
            provider=runtime_config.provider,
            model=str(getattr(response, "model", "") or runtime_config.model),
            usage=_normalize_usage(getattr(response, "usage", {})),
            latency_ms=(time.perf_counter() - started) * 1000,
            requested_scene=resolved.requested_scene,
            resolved_scene=resolved.resolved_scene,
            api_mode=runtime_config.api_mode,
            request_profile=runtime_config.request_profile,
        )
