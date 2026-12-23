"""LLM 管理器 - 与 Agent 系统集成"""
import asyncio
import re
from typing import AsyncIterator, Callable, Dict, List, Optional, Any
from dataclasses import dataclass, field
from datetime import datetime
from app.log_config import get_logger
from services.token_budget import get_model_capability

logger = get_logger(__name__)

_THINKING_PARAM_KEYS = {
    "enable_thinking",
    "thinking",
    "think",
    "reasoning",
    "reasoning_effort",
    "reasoning_enabled",
    "reasoning_budget",
    "reasoning_budget_tokens",
}


_RUNTIME_CHAT_PARAM_KEYS = {
    "response_format",
    "top_p",
    "stop",
}


def _runtime_chat_params(metadata: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    payload = metadata if isinstance(metadata, dict) else {}
    return {key: payload[key] for key in _RUNTIME_CHAT_PARAM_KEYS if key in payload}


@dataclass
class LLMProviderConfig:
    """LLM Provider 配置"""
    name: str
    model_name: str
    provider_type: str = "openai_compat"
    scene: str = "default"
    api_endpoint: Optional[str] = None
    api_key: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 4000
    context_window_k: int = 128
    max_input_tokens: Optional[int] = None
    timeout: int = 60
    extra_params: Dict[str, Any] = field(default_factory=dict)
    is_default: bool = False
    priority: int = 0  # 优先级，数字越小优先级越高
    is_available: bool = True
    failure_count: int = 0
    last_failure_at: Optional[datetime] = None


@dataclass
class LLMRequest:
    """LLM 请求"""
    prompt: str
    system_prompt: Optional[str] = None
    messages: Optional[List[Dict[str, str]]] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    provider_name: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResult:
    """LLM 执行结果"""
    content: str
    provider: str
    model: str
    usage: Dict[str, int]
    latency_ms: float
    success: bool
    error: Optional[str] = None
    raw_response: Optional[Dict[str, Any]] = None


def resolve_context_window_k(model_name: str, raw_config: Optional[Dict[str, Any]] = None) -> int:
    """Resolve context window in K tokens from DB config or model defaults."""
    cfg = raw_config if isinstance(raw_config, dict) else {}
    raw_value = cfg.get("context_window_k") or cfg.get("context_window")
    if raw_value:
        return max(8, min(int(raw_value), 10_000))
    capability = get_model_capability(model_name or "")
    return max(8, min(int(capability.context_window / 1000), 10_000))


def normalize_runtime_llm_limits(model_name: str, raw_config: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """Normalize runtime token limits from model capability and DB config.

    The DB stores user-facing runtime configuration. Older rows may still carry
    small legacy defaults such as 2000/4000/8000. For known high-capability
    models, use the larger of configured value and known model capability so
    every scene can fully use the selected model.
    """
    cfg = raw_config if isinstance(raw_config, dict) else {}
    capability = get_model_capability(model_name or "")
    try:
        configured_max = int(cfg.get("max_tokens") or cfg.get("max_output_tokens") or 0)
    except (TypeError, ValueError):
        configured_max = 0
    max_tokens = configured_max or capability.max_output_tokens
    context_window_k = resolve_context_window_k(model_name, cfg)
    result = {
        "max_tokens": max(256, min(max_tokens, 262144)),
        "context_window_k": max(8, min(context_window_k, 10_000)),
    }
    try:
        configured_input = int(cfg.get("max_input_tokens") or 0)
    except (TypeError, ValueError):
        configured_input = 0
    if configured_input > 0:
        result["max_input_tokens"] = max(256, min(configured_input, 10_000_000))
    return result


def _is_auth_failure(error: Any) -> bool:
    text = str(error or "").lower()
    return any(marker in text for marker in (
        "invalid_api_key",
        "incorrect api key",
        "api key provided",
        "401",
        "unauthorized",
        "permission_denied",
    ))


def _is_request_contract_failure(error: Any) -> bool:
    """Return whether an error proves this request is invalid, not unavailable."""

    status_code = getattr(error, "status_code", None)
    if status_code is None:
        response = getattr(error, "response", None)
        status_code = getattr(response, "status_code", None)
    try:
        if int(status_code) in {400, 422}:
            return True
    except (TypeError, ValueError):
        pass

    text = _format_llm_error(error).lower()
    if any(marker in text for marker in (
        "invalid_request_error",
        "invalid request",
        "bad request",
        "unsupported parameter",
        "unsupported response_format",
    )):
        return True
    return bool(
        re.search(
            r"(?:api\s+error|error\s+code|status(?:\s+code)?|http)\s*[:=]?\s*(?:400|422)\b",
            text,
        )
    )


def _format_llm_error(error: Any) -> str:
    text = str(error or "").strip()
    if text:
        return text
    name = type(error).__name__ if error is not None else "UnknownError"
    detail = repr(error)
    return f"{name}: {detail}" if detail and detail != text else name


class LLMManager:
    """LLM 管理器

    功能：
    1. 管理多个 LLM Provider
    2. 自动故障转移
    3. 请求限流
    4. 使用统计
    5. 与 Memory/Rule 系统集成
    """

    def __init__(self):
        self._providers: Dict[str, LLMProviderConfig] = {}
        self._clients: Dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._stats = {
            "total_requests": 0,
            "successful_requests": 0,
            "failed_requests": 0,
            "total_tokens": 0,
            "by_provider": {}
        }

    async def initialize(self):
        """显式重新加载 LLM provider 配置。"""
        async with self._lock:
            await self._initialize_unlocked()

    async def _ensure_initialized(self) -> None:
        """Ensure lazy callers observe one complete provider initialization."""
        if self._providers and self._clients:
            return
        async with self._lock:
            if self._providers and self._clients:
                return
            await self._initialize_unlocked()

    async def _initialize_unlocked(self) -> None:
        """Initialize provider state; caller must hold ``self._lock``."""
        from services.platform_model_runtime import is_platform_model_mode

        logger.info("Initializing LLM Manager...")

        # 每次初始化都从干净状态开始，避免旧 provider 残留
        self._providers.clear()
        self._clients.clear()

        # In fusion mode, models are resolved per verified domain through
        # agent-runtime instead of loading global datagov.llm_configs rows.
        if is_platform_model_mode():
            logger.info("LLM Manager running in platform domain-scoped model mode")
            return

        # 只加载系统设置中的数据库配置。模型配置没有环境变量兜底、项目级覆盖或厂商 profile 分叉。
        await self._load_db_providers()

        # 初始化所有客户端
        for name, config in self._providers.items():
            await self._init_client(name, config)

        logger.info(f"LLM Manager initialized with {len(self._clients)} providers")

    async def _load_db_providers(self):
        """从数据库加载用户配置的大模型（优先级最高，覆盖默认配置）。

        DB 中的 max_tokens/context_window_k 是用户在系统设置中配置的模型能力，
        运行时应尊重这些值，避免用代码里的小窗口限制大模型吞吐。
        """
        try:
            from app.database import AsyncSessionLocal
            from services.llm_service import (
                get_llm_service,
                normalize_llm_base_url,
                normalize_llm_config_scene,
                resolve_llm_timeout_seconds,
            )

            async with AsyncSessionLocal() as db:
                config_service = get_llm_service(db)
                configs = await config_service.list_config_models()

            # 按归一化后的 scene 去重，取每个场景优先级最高的配置
            seen_scenes: dict = {}
            for db_config in configs:
                if not bool(getattr(db_config, "is_active", False)):
                    continue
                normalized_scene = normalize_llm_config_scene(db_config.scene)
                if normalized_scene not in seen_scenes:
                    # 只取每个归一化 scene 的第一个（已按 priority 排序）
                    seen_scenes[normalized_scene] = db_config

            for normalized_scene, db_config in seen_scenes.items():
                api_key = None
                if db_config.api_key_encrypted:
                    api_key = config_service._decrypt_key(db_config.api_key_encrypted)

                # 连接拆表后密钥存在 llm_providers 上，配置行通常为空；
                # 首次加载必须回退 provider（否则先报 Invalid token，靠 failover 再拿一次 Key）。
                provider_base_url = None
                provider_id = getattr(db_config, "provider_id", None)
                if provider_id is not None:
                    from sqlalchemy import select
                    from app.models import LLMProvider

                    provider = (
                        await db.execute(
                            select(LLMProvider).where(LLMProvider.id == provider_id)
                        )
                    ).scalar_one_or_none()
                    if provider is not None:
                        provider_base_url = normalize_llm_base_url(provider.base_url)
                        if not api_key and provider.api_key_encrypted:
                            api_key = config_service._decrypt_key(provider.api_key_encrypted)

                # 使用归一化后的 scene 作为 provider name 前缀，
                # 避免旧 scene-specific 名称污染 provider 注册表
                provider_name = f"db_{normalized_scene}_{db_config.name or 'custom'}_{db_config.id}"

                provider_type = "openai_compat"

                # 通过 RuntimeLLMConfig 收敛 DB 参数（防止 65536 等大值干扰模型）
                db_cfg_raw = db_config.config or {}
                normalized_limits = normalize_runtime_llm_limits(db_config.model_name, db_cfg_raw)
                raw_timeout = resolve_llm_timeout_seconds(
                    db_cfg_raw,
                    scene=normalized_scene,
                )
                raw_temp = float(db_cfg_raw.get("temperature", 0.7))

                capped_max = normalized_limits["max_tokens"]
                capped_context_k = normalized_limits["context_window_k"]
                capped_input = normalized_limits.get("max_input_tokens")
                capped_timeout = max(10, min(raw_timeout, 3600))
                runtime_extra = {
                    k: v
                    for k, v in (db_cfg_raw if isinstance(db_cfg_raw, dict) else {}).items()
                    if k not in _THINKING_PARAM_KEYS
                }
                from services.ai_runtime.reasoning import normalize_reasoning_effort

                runtime_extra["reasoning_effort"] = normalize_reasoning_effort(
                    db_cfg_raw.get("reasoning_effort"),
                    scene=normalized_scene,
                )
                runtime_extra["max_tokens"] = capped_max
                runtime_extra["context_window_k"] = capped_context_k
                if capped_input is not None:
                    runtime_extra["max_input_tokens"] = capped_input

                config = LLMProviderConfig(
                    name=provider_name,
                    provider_type=provider_type,
                    model_name=db_config.model_name,
                    scene=normalized_scene,
                    api_endpoint=provider_base_url or normalize_llm_base_url(db_config.base_url),
                    api_key=api_key,
                    temperature=raw_temp,
                    max_tokens=capped_max,
                    context_window_k=capped_context_k,
                    max_input_tokens=capped_input,
                    timeout=capped_timeout,
                    extra_params=runtime_extra,
                    is_default=(db_config.priority == 0),
                    priority=db_config.priority or 0,
                )

                self._providers[provider_name] = config
                logger.info(
                    f"Loaded DB LLM provider: {provider_name} "
                    f"({db_config.model_name} @ {db_config.base_url}) "
                    f"max_tokens={capped_max} context_window_k={capped_context_k} "
                    f"max_input_tokens={capped_input} timeout={capped_timeout}"
                )

        except Exception as e:
            logger.warning(f"Failed to load DB LLM providers: {e}")

    async def _init_client(self, name: str, config: LLMProviderConfig):
        """初始化单个客户端"""
        try:
            from utils.llm.base import LLMConfig, BaseLLMClient

            # 过滤内部配置，只保留真正的模型额外参数
            safe_extra = {}
            if isinstance(config.extra_params, dict):
                for k, v in config.extra_params.items():
                    if k in {"scene", "timeout", "timeout_seconds", "provider", "vendor",
                             "model_id", "api_endpoint", "api_key", "base_url",
                             "context_window", "context_window_k", "context_window_tokens",
                             "context_tokens", "context_length_k", "max_output_tokens",
                             "max_input_tokens", "input_token_limit", "output_token_limit"}:
                        continue
                    safe_extra[k] = v

            llm_config = LLMConfig(
                provider=config.provider_type,
                model_name=config.model_name,
                api_endpoint=config.api_endpoint,
                api_key=config.api_key,
                temperature=config.temperature,
                max_tokens=config.max_tokens,
                timeout=config.timeout,
                extra_params=safe_extra,
            )

            client = BaseLLMClient.create_client(llm_config)
            await client.initialize()
            self._clients[name] = client

            logger.info(f"LLM client '{name}' initialized successfully")

        except Exception as e:
            logger.error(f"Failed to initialize LLM client '{name}': {e}")
            config.is_available = False

    async def chat(self, request: LLMRequest) -> LLMResult:
        """发送对话请求"""
        from services.platform_model_runtime import (
            PlatformModelError,
            build_platform_model_client,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        if is_platform_model_mode():
            start_time = asyncio.get_event_loop().time()
            self._stats["total_requests"] += 1
            metadata = request.metadata if isinstance(request.metadata, dict) else {}
            try:
                domain_id = await resolve_verified_domain_id(
                    project_id=metadata.get("project_id"),
                )
                client, cfg = await build_platform_model_client(
                    domain_id,
                    scene=str(metadata.get("scene") or "default"),
                )
                from utils.llm.base import Message

                messages = []
                if request.system_prompt:
                    messages.append(Message(role="system", content=request.system_prompt))
                if request.messages:
                    messages.extend([Message(**msg) for msg in request.messages])
                if request.prompt:
                    messages.append(Message(role="user", content=request.prompt))
                response = await client.chat(
                    messages=messages,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    **_runtime_chat_params(request.metadata),
                )
                latency_ms = (asyncio.get_event_loop().time() - start_time) * 1000
                self._stats["successful_requests"] += 1
                return LLMResult(
                    content=response.content,
                    provider=f"platform:{domain_id}",
                    model=response.model or cfg["model_name"],
                    usage=response.usage,
                    latency_ms=latency_ms,
                    success=True,
                    raw_response=response.raw_response,
                )
            except (PlatformModelError, Exception) as exc:
                self._stats["failed_requests"] += 1
                return LLMResult(
                    content="",
                    provider="platform",
                    model="",
                    usage={},
                    latency_ms=(asyncio.get_event_loop().time() - start_time) * 1000,
                    success=False,
                    error=_format_llm_error(exc),
                )

        # 懒初始化：如果未在启动时初始化，在此处补做
        await self._ensure_initialized()

        start_time = asyncio.get_event_loop().time()
        self._stats["total_requests"] += 1

        # 选择 Provider
        provider_name = self._select_provider(
            request.provider_name,
            scene=(request.metadata or {}).get("scene"),
        )
        if not provider_name:
            # 上游瞬时故障可能触发进程内熔断；返回“无可用模型”前重载一次，
            # 让后续请求无需重启后端即可恢复。
            try:
                async with self._lock:
                    provider_name = self._select_provider(
                        request.provider_name,
                        scene=(request.metadata or {}).get("scene"),
                    )
                    if not provider_name and self._providers:
                        await self._initialize_unlocked()
                        provider_name = self._select_provider(
                            request.provider_name,
                            scene=(request.metadata or {}).get("scene"),
                        )
            except Exception as exc:
                logger.warning("LLM provider recovery reload failed: %s", exc)
        if not provider_name:
            return LLMResult(
                content="",
                provider="none",
                model="",
                usage={},
                latency_ms=0,
                success=False,
                error="No available LLM provider"
            )

        # 获取客户端
        client = self._clients.get(provider_name)
        if not client:
            return LLMResult(
                content="",
                provider=provider_name,
                model="",
                usage={},
                latency_ms=0,
                success=False,
                error=f"LLM client '{provider_name}' not initialized"
            )

        try:
            # 准备消息
            messages = []
            if request.system_prompt:
                messages.append({"role": "system", "content": request.system_prompt})
            if request.messages:
                messages.extend(request.messages)
            if request.prompt:
                messages.append({"role": "user", "content": request.prompt})

            # 发送请求
            from utils.llm.base import Message
            llm_messages = [Message(**msg) for msg in messages]

            response = await client.chat(
                messages=llm_messages,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
                **_runtime_chat_params(request.metadata),
            )

            # 计算延迟
            latency_ms = (asyncio.get_event_loop().time() - start_time) * 1000

            # 更新统计
            self._stats["successful_requests"] += 1
            self._stats["total_tokens"] += sum(response.usage.values())
            self._update_provider_stats(provider_name, success=True)

            return LLMResult(
                content=response.content,
                provider=provider_name,
                model=response.model,
                usage=response.usage,
                latency_ms=latency_ms,
                success=True,
                raw_response=response.raw_response
            )

        except Exception as e:
            error_text = _format_llm_error(e)
            logger.error(f"LLM request failed: {error_text}")
            self._stats["failed_requests"] += 1
            self._update_provider_stats(provider_name, success=False)
            if provider_name in self._providers and _is_auth_failure(e):
                self._providers[provider_name].is_available = False
                logger.warning("Provider '%s' marked unavailable due to authentication failure", provider_name)

            # A rejected request proves a caller contract problem, rather than
            # provider unavailability. Do not circuit-break or hide it by
            # retrying another model with a different API contract.
            if not _is_request_contract_failure(e):
                fallback_result = await self._try_failover(
                    request,
                    provider_name,
                    error_text,
                )
                if fallback_result:
                    return fallback_result

            return LLMResult(
                content="",
                provider=provider_name,
                model=self._providers[provider_name].model_name,
                usage={},
                latency_ms=(asyncio.get_event_loop().time() - start_time) * 1000,
                success=False,
                error=error_text
            )

    async def stream_chat(
        self,
        request: "LLMRequest",
        *,
        on_token: Optional[Callable[[str], Any]] = None,
    ) -> "LLMResult":
        """流式调用 LLM，每个 token 通过 on_token 回调输出，最终返回完整 LLMResult。

        如果底层 client 不支持流式，直接返回失败；流式失败时暴露真实失败。
        """
        from services.platform_model_runtime import (
            PlatformModelError,
            build_platform_model_client,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        if is_platform_model_mode():
            start_time = asyncio.get_event_loop().time()
            self._stats["total_requests"] += 1
            if not on_token:
                return LLMResult(
                    content="",
                    provider="platform",
                    model="",
                    usage={},
                    latency_ms=0,
                    success=False,
                    error="Streaming token callback is required",
                )
            metadata = request.metadata if isinstance(request.metadata, dict) else {}
            content_parts: list[str] = []
            model_name = ""
            try:
                domain_id = await resolve_verified_domain_id(
                    project_id=metadata.get("project_id"),
                )
                client, cfg = await build_platform_model_client(
                    domain_id,
                    scene=str(metadata.get("scene") or "default"),
                )
                model_name = cfg["model_name"]
                from utils.llm.base import Message

                messages = []
                if request.system_prompt:
                    messages.append(Message(role="system", content=request.system_prompt))
                if request.messages:
                    messages.extend([Message(**msg) for msg in request.messages])
                if request.prompt:
                    messages.append(Message(role="user", content=request.prompt))
                async for token in client.stream_chat(
                    messages=messages,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                ):
                    if token:
                        content_parts.append(token)
                        try:
                            result = on_token(token)
                            if asyncio.iscoroutine(result):
                                await result
                        except Exception:
                            pass
                latency_ms = (asyncio.get_event_loop().time() - start_time) * 1000
                self._stats["successful_requests"] += 1
                return LLMResult(
                    content="".join(content_parts),
                    provider=f"platform:{domain_id}",
                    model=model_name,
                    usage={},
                    latency_ms=latency_ms,
                    success=True,
                    raw_response={"streaming": True},
                )
            except (PlatformModelError, Exception) as exc:
                self._stats["failed_requests"] += 1
                return LLMResult(
                    content="".join(content_parts),
                    provider="platform",
                    model=model_name,
                    usage={},
                    latency_ms=(asyncio.get_event_loop().time() - start_time) * 1000,
                    success=False,
                    error=_format_llm_error(exc),
                    raw_response={"streaming": True, "partial": True},
                )

        await self._ensure_initialized()

        start_time = asyncio.get_event_loop().time()
        self._stats["total_requests"] += 1

        provider_name = self._select_provider(
            request.provider_name,
            scene=(request.metadata or {}).get("scene"),
        )
        if not provider_name:
            return LLMResult(content="", provider="none", model="", usage={},
                             latency_ms=0, success=False, error="No available LLM provider")

        client = self._clients.get(provider_name)
        if not client:
            return LLMResult(content="", provider=provider_name, model="", usage={},
                             latency_ms=0, success=False, error=f"LLM client '{provider_name}' not initialized")

        if not hasattr(client, "stream_chat"):
            return LLMResult(content="", provider=provider_name, model="", usage={},
                             latency_ms=0, success=False, error="LLM client does not support streaming")
        if not on_token:
            return LLMResult(content="", provider=provider_name, model="", usage={},
                             latency_ms=0, success=False, error="Streaming token callback is required")

        try:
            from utils.llm.base import Message
            messages = []
            if request.system_prompt:
                messages.append(Message(role="system", content=request.system_prompt))
            if request.messages:
                messages.extend([Message(**msg) for msg in request.messages])
            if request.prompt:
                messages.append(Message(role="user", content=request.prompt))

            content_parts: list = []
            async for token in client.stream_chat(
                messages=messages,
                temperature=request.temperature,
                max_tokens=request.max_tokens,
            ):
                if token:
                    content_parts.append(token)
                    try:
                        result = on_token(token)
                        if asyncio.iscoroutine(result):
                            await result
                    except Exception:
                        pass

            content = "".join(content_parts)
            latency_ms = (asyncio.get_event_loop().time() - start_time) * 1000
            self._stats["successful_requests"] += 1
            if provider_name:
                self._update_provider_stats(provider_name, success=True)

            return LLMResult(
                content=content,
                provider=provider_name,
                model=getattr(getattr(client, "config", None), "model_name", "") or "",
                usage={},
                latency_ms=latency_ms,
                success=True,
                raw_response={"streaming": True},
            )
        except Exception as exc:
            logger.error("LLM stream request failed: %s", exc)
            self._stats["failed_requests"] += 1
            self._update_provider_stats(provider_name, success=False)
            if provider_name in self._providers and _is_auth_failure(exc):
                self._providers[provider_name].is_available = False
                logger.warning("Provider '%s' marked unavailable due to stream authentication failure", provider_name)
            if not _is_request_contract_failure(exc):
                fallback_result = await self._try_stream_failover(
                    request=request,
                    failed_provider=provider_name,
                    on_token=on_token,
                    error=exc,
                )
                if fallback_result and fallback_result.success:
                    return fallback_result
            return LLMResult(
                content="".join(content_parts) if "content_parts" in locals() else "",
                provider=provider_name,
                model=getattr(getattr(client, "config", None), "model_name", "") or "",
                usage={},
                latency_ms=(asyncio.get_event_loop().time() - start_time) * 1000,
                success=False,
                error=str(exc),
                raw_response={"streaming": True, "partial": True},
            )

    async def _try_stream_failover(
        self,
        *,
        request: "LLMRequest",
        failed_provider: str,
        on_token: Callable[[str], Any],
        error: Any = None,
    ) -> Optional["LLMResult"]:
        """Try streaming fallback providers for the same scene, then default."""
        if _is_request_contract_failure(error):
            return None
        if failed_provider in self._providers:
            config = self._providers[failed_provider]
            config.failure_count += 1
            config.last_failure_at = datetime.now()
            if config.failure_count >= 3:
                config.is_available = False

        failed_scene = self._providers.get(failed_provider).scene if failed_provider in self._providers else None
        preferred_scene = (request.metadata or {}).get("scene") or failed_scene
        from services.llm_service import normalize_llm_config_scene

        preferred_config_scene = normalize_llm_config_scene(preferred_scene)

        candidates = []
        for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
            if name == failed_provider or not config.is_available or config.scene == "embedding":
                continue
            if config.scene == preferred_config_scene:
                candidates.append((name, config))
        if preferred_config_scene == "default":
            for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
                if name == failed_provider or not config.is_available or config.scene == "embedding":
                    continue
                if config.scene == "default" and all(name != existing[0] for existing in candidates):
                    candidates.append((name, config))

        for name, config in candidates:
            client = self._clients.get(name)
            if not client or not hasattr(client, "stream_chat"):
                continue
            try:
                from utils.llm.base import Message
                messages = []
                if request.system_prompt:
                    messages.append(Message(role="system", content=request.system_prompt))
                if request.messages:
                    messages.extend([Message(**msg) for msg in request.messages])
                if request.prompt:
                    messages.append(Message(role="user", content=request.prompt))

                parts: list[str] = []
                async for token in client.stream_chat(
                    messages=messages,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                ):
                    if token:
                        parts.append(token)
                        result = on_token(token)
                        if asyncio.iscoroutine(result):
                            await result

                self._update_provider_stats(name, success=True)
                return LLMResult(
                    content="".join(parts),
                    provider=name,
                    model=getattr(getattr(client, "config", None), "model_name", "") or config.model_name,
                    usage={},
                    latency_ms=0,
                    success=True,
                    raw_response={"streaming": True, "failover": True},
                )
            except Exception as exc:
                logger.error("LLM stream failover to '%s' failed: %s", name, exc)
                self._update_provider_stats(name, success=False)
                continue

        return None

    async def embed(self, texts: List[str], provider_name: Optional[str] = None) -> List[List[float]]:
        """生成文本嵌入向量"""
        from services.platform_model_runtime import (
            embed_texts_for_domain,
            is_platform_model_mode,
            resolve_verified_domain_id,
        )

        if is_platform_model_mode():
            domain_id = await resolve_verified_domain_id()
            return await embed_texts_for_domain(domain_id, texts)

        # 懒初始化：如果未在启动时初始化，在此处补做
        await self._ensure_initialized()

        provider = self._select_embedding_provider(provider_name)
        if not provider:
            raise ValueError("No available LLM provider for embedding")

        client = self._clients.get(provider)
        if not client:
            raise ValueError(f"LLM client '{provider}' not initialized")

        try:
            max_batch_size = self._embedding_batch_limit(self._providers[provider])
            all_embeddings: List[List[float]] = []
            for i in range(0, len(texts), max_batch_size):
                all_embeddings.extend(await client.embed(texts[i:i + max_batch_size]))
            return all_embeddings
        except Exception as e:
            logger.error(f"Embedding request failed: {e}")
            raise

    @staticmethod
    def _embedding_batch_limit(config: LLMProviderConfig) -> int:
        return 32

    async def _try_failover(
        self,
        request: LLMRequest,
        failed_provider: str,
        error: Any,
    ) -> Optional[LLMResult]:
        """尝试故障转移"""
        if _is_request_contract_failure(error):
            return None
        logger.warning(f"Attempting failover from '{failed_provider}'...")

        # 标记失败的 Provider
        if failed_provider in self._providers:
            config = self._providers[failed_provider]
            config.failure_count += 1
            config.last_failure_at = datetime.now()
            if _is_auth_failure(error):
                config.is_available = False
                logger.warning(f"Provider '{failed_provider}' marked as unavailable due to authentication failure")

            # 如果失败次数过多，标记为不可用
            if config.failure_count >= 3:
                config.is_available = False
                logger.warning(f"Provider '{failed_provider}' marked as unavailable")

        # 尝试其他可用的 Provider（排除 embedding 场景）
        failed_scene = self._providers.get(failed_provider).scene if failed_provider in self._providers else None
        preferred_scene = (request.metadata or {}).get("scene") or failed_scene
        from services.llm_service import normalize_llm_config_scene

        preferred_config_scene = normalize_llm_config_scene(preferred_scene)
        failover_candidates = []
        for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
            if name == failed_provider or not config.is_available or config.scene == "embedding":
                continue
            if config.scene == preferred_config_scene:
                failover_candidates.append((name, config))
        if preferred_config_scene == "default":
            for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
                if name == failed_provider or not config.is_available or config.scene == "embedding":
                    continue
                if config.scene == "default" and all(name != existing[0] for existing in failover_candidates):
                    failover_candidates.append((name, config))

        # 仅在实际选中的配置场景内故障转移，避免轻量请求失败后跨到通用模型。
        for name, config in failover_candidates:
            logger.info(f"Trying failover to '{name}'...")
            client = self._clients.get(name)
            if not client:
                logger.warning(f"Skipping failover provider '{name}': client not initialized")
                continue
            try:
                messages = []
                if request.system_prompt:
                    messages.append({"role": "system", "content": request.system_prompt})
                if request.messages:
                    messages.extend(request.messages)
                if request.prompt:
                    messages.append({"role": "user", "content": request.prompt})

                from utils.llm.base import Message
                llm_messages = [Message(**msg) for msg in messages]
                response = await client.chat(
                    messages=llm_messages,
                    temperature=request.temperature,
                    max_tokens=request.max_tokens,
                    **_runtime_chat_params(request.metadata),
                )
                self._update_provider_stats(name, success=True)
                logger.info(f"Failover to '{name}' succeeded")
                return LLMResult(
                    content=response.content,
                    provider=name,
                    model=response.model,
                    usage=response.usage,
                    latency_ms=0,
                    success=True,
                    raw_response=response.raw_response,
                )
            except Exception as exc:
                error_text = _format_llm_error(exc)
                logger.error("LLM failover to '%s' failed: %s", name, error_text)
                self._update_provider_stats(name, success=False)
                if _is_auth_failure(exc):
                    config.is_available = False
                    logger.warning("Provider '%s' marked unavailable due to authentication failure", name)
                continue

        return None

    def _select_provider(self, preferred: Optional[str] = None, scene: Optional[str] = None) -> Optional[str]:
        """选择 Provider"""
        def _provider_ready(name: str, config: LLMProviderConfig) -> bool:
            return bool(config.is_available and name in self._clients)

        if preferred and preferred in self._providers:
            config = self._providers[preferred]
            if _provider_ready(preferred, config):
                return preferred

        from services.llm_service import normalize_llm_config_scene
        normalized_scene = normalize_llm_config_scene(scene)
        if normalized_scene and normalized_scene != "embedding":
            for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
                if _provider_ready(name, config) and config.scene == normalized_scene:
                    return name

        # 按优先级选择可用的 Provider
        for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
            if _provider_ready(name, config) and config.scene == "default":
                return name

        for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
            if _provider_ready(name, config) and config.scene != "embedding":
                return name

        return None

    def request_timeout_seconds(self, request: Optional[LLMRequest] = None) -> int:
        """Return the timeout of the provider that would serve this request."""
        metadata = request.metadata if request and isinstance(request.metadata, dict) else {}
        provider_name = self._select_provider(
            request.provider_name if request else None,
            scene=metadata.get("scene"),
        )
        if provider_name and provider_name in self._providers:
            try:
                return max(30, min(int(self._providers[provider_name].timeout), 3600))
            except (TypeError, ValueError, OverflowError):
                pass
        from services.llm_service import resolve_llm_timeout_seconds

        return resolve_llm_timeout_seconds({}, scene=metadata.get("scene") or "default")

    def _select_embedding_provider(self, preferred: Optional[str] = None) -> Optional[str]:
        """选择 Embedding Provider，优先使用 embedding 场景配置。"""
        def _provider_ready(name: str, config: LLMProviderConfig) -> bool:
            return bool(config.is_available and name in self._clients)

        normalized_preferred = (preferred or "").strip().lower()
        if normalized_preferred and normalized_preferred != "auto":
            if (
                preferred in self._providers
                and self._providers[preferred].scene == "embedding"
                and _provider_ready(preferred, self._providers[preferred])
            ):
                return preferred
            for name, config in self._providers.items():
                if (
                    config.provider_type == normalized_preferred
                    and config.scene == "embedding"
                    and _provider_ready(name, config)
                ):
                    return name

        for name, config in sorted(self._providers.items(), key=lambda x: x[1].priority):
            if _provider_ready(name, config) and config.scene == "embedding":
                return name

        return None

    def _update_provider_stats(self, provider: str, success: bool):
        """更新 Provider 统计"""
        if provider not in self._stats["by_provider"]:
            self._stats["by_provider"][provider] = {
                "requests": 0,
                "success": 0,
                "failure": 0,
                "tokens": 0
            }

        stats = self._stats["by_provider"][provider]
        stats["requests"] += 1
        if success:
            stats["success"] += 1
            config = self._providers.get(provider)
            if config:
                config.failure_count = 0
                config.last_failure_at = None
                config.is_available = True
        else:
            stats["failure"] += 1

    def add_provider(self, config: LLMProviderConfig):
        """添加新的 Provider"""
        self._providers[config.name] = config

    def remove_provider(self, name: str):
        """移除 Provider"""
        if name in self._providers:
            del self._providers[name]
        if name in self._clients:
            del self._clients[name]

    def clear_cache(self):
        """清除进程内 provider/client 缓存，下一次调用重新读取系统设置。"""
        self._providers.clear()
        self._clients.clear()

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            **self._stats,
            "providers": {
                name: {
                    "model": config.model_name,
                    "is_available": config.is_available,
                    "failure_count": config.failure_count,
                    "is_default": config.is_default,
                    "priority": config.priority
                }
                for name, config in self._providers.items()
            }
        }

    async def health_check(self) -> Dict[str, bool]:
        """健康检查"""
        health = {}
        for name, client in self._clients.items():
            try:
                # 简单的连接测试
                result = await self.chat(LLMRequest(
                    prompt="Hi",
                    max_tokens=5
                ))
                health[name] = result.success
            except Exception:
                health[name] = False

        return health


# 全局 LLM 管理器实例
llm_manager = LLMManager()
