"""LLM 配置管理 API - 统一使用系统设置中的 OpenAI-compatible 配置"""
import time

from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select

from app.database import get_db
from app.models import LLMConfig
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ForbiddenException, NotFoundException
from app.models import User
from app.log_config import get_logger
from app.schemas_base import BaseResponse

from services.llm_service import (
    AVAILABLE_SCENES,
    get_llm_service,
)
from services.ai_runtime.llm_factory import clear_langchain_llm_cache
from services.ai_runtime.runtime_policy import (
    RuntimePolicyValidationError,
    get_runtime_policy_metadata,
    save_runtime_policy,
)
from utils.llm.manager import llm_manager
from services.platform_model_runtime import is_platform_model_mode

logger = get_logger(__name__)

router = APIRouter(prefix="/llm-configs", tags=["LLM 配置"])


def _reject_in_platform_model_mode() -> None:
    if is_platform_model_mode():
        raise ForbiddenException(
            "融合部署模式下模型由平台按域统一管理，请在平台「系统设置 → 模型配置」中维护"
        )


def _managed_scene_ids() -> list[str]:
    return [s.id for s in AVAILABLE_SCENES]


def _validate_managed_scene(scene: str) -> str:
    scene_id = (scene or "").strip()
    valid_scenes = _managed_scene_ids()
    if scene_id not in valid_scenes:
        raise BadRequestException(f"无效的场景: {scene_id}，可选值: {valid_scenes}")
    return scene_id


def _mask_api_key(api_key: Optional[str]) -> Optional[str]:
    """将 API Key 脱敏后返回给前端。"""
    if not api_key:
        return None
    if len(api_key) <= 8:
        return "*" * len(api_key)
    return f"{api_key[:4]}{'*' * (len(api_key) - 8)}{api_key[-4:]}"


def _normalize_base_url(base_url: Optional[str]) -> Optional[str]:
    """规范化模型端点，去掉首尾空白，避免 Harness 和测试连接行为不一致。"""
    if base_url is None:
        return None
    normalized = base_url.strip()
    return normalized or None


def _clear_runtime_model_caches() -> None:
    """系统设置变化后同步清理运行时模型缓存。"""
    clear_langchain_llm_cache()
    try:
        llm_manager.clear_cache()
    except Exception:
        logger.warning("Failed to clear llm_manager cache", exc_info=True)


def _build_config_response(config: LLMConfig, llm_service=None, *, can_manage: bool = True) -> "LLMConfigResponse":
    """统一构造配置响应。

    `can_manage=False`（普通用户）时**不回完整端点**，只给主机名——端点属于运维面信息，
    和 `llm-providers` 的口径保持一致。
    """
    if getattr(config, "project_id", None) is not None:
        raise BadRequestException("系统设置仅支持全局大模型配置，不支持项目级配置")
    llm_service = llm_service or get_llm_service()
    decrypted_api_key = llm_service._decrypt_key(config.api_key_encrypted) if config.api_key_encrypted else None
    has_readable_api_key = bool(decrypted_api_key)
    config_payload = _normalize_runtime_config(config.config, config.model_name, scene=config.scene)
    base_url = _normalize_base_url(config.base_url)
    return LLMConfigResponse(
        id=config.id,
        name=config.name or "",
        scene=config.scene,
        base_url=base_url if can_manage else None,
        endpoint_host=_endpoint_host(base_url),
        model_name=config.model_name,
        is_active=config.is_active,
        priority=config.priority,
        provider_id=getattr(config, "provider_id", None),
        has_api_key=has_readable_api_key,
        api_key_masked=_mask_api_key(decrypted_api_key),
        created_at=config.created_at.isoformat() if config.created_at else None,
        config=config_payload,
    )


def _endpoint_host(base_url: Optional[str]) -> str:
    text = str(base_url or "").strip()
    if not text:
        return ""
    return text.split("://", 1)[-1].split("/", 1)[0]


def _normalize_token_limit(
    value: Any,
    *,
    field_name: str,
    minimum: int,
    maximum: int,
    strict: bool,
) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(float(value))
    except (OverflowError, TypeError, ValueError):
        if strict:
            raise BadRequestException(f"{field_name}必须是有效整数")
        return None
    if parsed < minimum or parsed > maximum:
        if strict:
            raise BadRequestException(
                f"{field_name}必须在 {minimum} 到 {maximum} 之间"
            )
        return max(minimum, min(parsed, maximum))
    return parsed


def _normalize_runtime_config(
    config: Optional[Dict[str, Any]],
    model_name: str = "",
    *,
    scene: str = "default",
    strict: bool = False,
) -> Dict[str, Any]:
    """补齐运行时配置默认值，供前端展示和后端调用共同使用。

    **超时（2026-10-08 起）**：`timeout_seconds` 是**可选覆盖**，缺省表示
    "跟随 AI 运行策略"（策略里的模型请求超时 → 场景默认 300/60/30）。
    这里只在调用方显式给值时写入，不再强制补齐（`None`/空串视为未覆盖）。
    """
    from services.token_budget import get_model_capability

    payload = dict(config or {})
    capability = get_model_capability(model_name or "")
    if scene == "embedding":
        for key in (
            "context_window_k",
            "context_window_tokens",
            "max_input_tokens",
            "max_tokens",
            "max_output_tokens",
            "temperature",
        ):
            payload.pop(key, None)
    else:
        context_window_k = _normalize_token_limit(
            payload.get("context_window_k")
            or max(8, int(capability.context_window / 1000)),
            field_name="上下文窗口(K)",
            minimum=8,
            maximum=10_000,
            strict=strict,
        )
        max_tokens = _normalize_token_limit(
            payload.get("max_tokens") or capability.max_output_tokens,
            field_name="最大输出 Token",
            minimum=256,
            maximum=262_144,
            strict=strict,
        )
        max_input_tokens = _normalize_token_limit(
            payload.get("max_input_tokens"),
            field_name="最大输入 Token",
            minimum=256,
            maximum=10_000_000,
            strict=strict,
        )
        payload["context_window_k"] = context_window_k
        payload["max_tokens"] = max_tokens
        if max_input_tokens is None:
            payload.pop("max_input_tokens", None)
        else:
            payload["max_input_tokens"] = max_input_tokens
        if (
            strict
            and context_window_k is not None
            and max_tokens is not None
            and max_tokens >= context_window_k * 1_000
        ):
            raise BadRequestException("最大输出 Token 必须小于模型总上下文窗口")
        if not payload.get("temperature") and payload.get("temperature") != 0:
            payload["temperature"] = 0.7
    raw_timeout = payload.get("timeout_seconds")
    if raw_timeout in (None, ""):
        raw_timeout = payload.get("timeout")
    payload.pop("timeout", None)
    if raw_timeout in (None, ""):
        # 未覆盖：清键，读路径按"跟随策略"回退（场景默认由策略层给）。
        payload.pop("timeout_seconds", None)
    else:
        payload["timeout_seconds"] = _normalize_token_limit(
            raw_timeout,
            field_name="模型请求超时(秒)",
            minimum=30,
            maximum=3600,
            strict=strict,
        )
    payload.setdefault("compatibility_profile", "auto")
    from services.ai_runtime.reasoning import normalize_reasoning_effort

    payload["reasoning_effort"] = normalize_reasoning_effort(
        payload.get("reasoning_effort"),
        scene=scene,
    )
    return payload


async def _test_chat_model_connection(
    *,
    base_url: str,
    model_name: str,
    api_key: Optional[str],
    scene: str,
    runtime_config: Dict[str, Any],
) -> Dict[str, str]:
    """使用与 Harness 相同的 LiteLLM 投影测试聊天模型连接。"""
    from app.schemas.ai_runtime_events import RuntimeLLMConfig
    from services.ai_runtime import observed_litellm
    from services.ai_runtime.litellm_config import build_chat_litellm_kwargs

    config = RuntimeLLMConfig.from_db_config(
        {
            "base_url": base_url,
            "model_name": model_name,
            "api_key": api_key,
            "config": runtime_config,
        },
        scene=scene,
        overrides={
            # 用户 2026-09-30：测试要看到**真实回复**、且要能**较准地测速度** → 放宽到 512（原 10 只够吐一个 OK）。
            "max_output_tokens": 512,
            "timeout_seconds": 60,
            "stream_usage": True,
        },
    )
    kwargs = build_chat_litellm_kwargs(config, max_retries=0)
    # 用户 2026-09-30：改**流式**才能量到首 token 时间（TTFT）。流式不可用时下面会降级回非流式。
    kwargs["streaming"] = True
    kwargs.pop("stream_options", None)

    # 用户 2026-09-30：测试话术**放长、且让用户看得见** —— 一句话的回复只有 30 来个 token，
    # 固定开销（建连 + 首 token 等待）占比过大，测出来的"速度"抖动可达 ±25%（真机实测 28.7~45.3 tok/s）。
    test_prompt = "请用 3～5 句话介绍你自己，并说明你能帮用户做什么。"
    client = observed_litellm.ObservedChatLiteLLM(**kwargs)

    # 预热一次（不计时）：排除 DNS/建连/TLS 这些一次性的固定开销，让后面的数字更接近真实推理表现。
    try:
        await client.ainvoke([("user", "hi")])
    except Exception as warmup_error:  # noqa: BLE001 —— 预热失败不影响正式测试
        logger.info("测试连接预热失败（忽略）：%s", warmup_error)

    started = time.perf_counter()
    first_token_ms: Optional[int] = None
    pieces: list[str] = []
    metadata: Dict[str, Any] = {}
    usage: Dict[str, Any] = {}
    streamed = False
    try:
        async for chunk in client.astream([("user", test_prompt)]):
            if first_token_ms is None:
                first_token_ms = int((time.perf_counter() - started) * 1000)
            text = getattr(chunk, "content", "")
            if text:
                pieces.append(str(text))
            chunk_meta = getattr(chunk, "response_metadata", None)
            if isinstance(chunk_meta, dict) and chunk_meta:
                metadata.update(chunk_meta)
            chunk_usage = getattr(chunk, "usage_metadata", None)
            if isinstance(chunk_usage, dict) and chunk_usage:
                usage.update(chunk_usage)
        streamed = bool(pieces)
    except Exception as stream_error:  # noqa: BLE001 —— 流式不被支持时降级（国产化网关常见）
        logger.info("流式测试不可用，降级为非流式：%s", stream_error)
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    if streamed:
        content = "".join(pieces)
        response_model = metadata.get("model_name") or metadata.get("model") or model_name
    else:
        # 降级路径：非流式（量不到 TTFT，只能给整体吞吐）
        started = time.perf_counter()
        response = await client.ainvoke([("user", test_prompt)])
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        metadata = getattr(response, "response_metadata", None) or {}
        response_model = metadata.get("model_name") or metadata.get("model") or model_name
        content = getattr(response, "content", "")
        usage = getattr(response, "usage_metadata", None) or {}
        if not isinstance(usage, dict):
            usage = {}

    # 用量字段在不同 LangChain/LiteLLM 版本位置不同 —— 依次从
    # usage_metadata（新版标准）/ response_metadata.token_usage / usage / response.usage 取。
    if not usage:
        usage = metadata.get("token_usage") or metadata.get("usage") or {}
    if not isinstance(usage, dict):
        usage = {}
    prompt_tokens = usage.get("prompt_tokens") or usage.get("input_tokens")
    completion_tokens = usage.get("completion_tokens") or usage.get("output_tokens")
    completion_tokens_int = int(completion_tokens) if isinstance(completion_tokens, (int, float)) else None

    # 用户 2026-09-30：**两个速度分开算**，别再混成一个含糊的"速度"：
    #   整体吞吐 = 输出 tokens ÷ 总耗时（含建连与首 token 等待）
    #   生成速度 = (输出 tokens − 1) ÷ (总耗时 − 首 token 等待) —— 这才是模型"吐字"的真实速率
    overall_tps = None
    generation_tps = None
    if completion_tokens_int and elapsed_ms > 0:
        overall_tps = round(completion_tokens_int / (elapsed_ms / 1000), 1)
        if first_token_ms is not None and elapsed_ms > first_token_ms:
            generation_tps = round(
                max(completion_tokens_int - 1, 1) / ((elapsed_ms - first_token_ms) / 1000), 1
            )
    return {
        "model": str(response_model),
        "content": str(content),
        "prompt": test_prompt,
        "elapsed_ms": elapsed_ms,
        "first_token_ms": first_token_ms,
        "prompt_tokens": int(prompt_tokens) if isinstance(prompt_tokens, (int, float)) else None,
        "completion_tokens": completion_tokens_int,
        "tokens_per_second": overall_tps,
        "overall_tokens_per_second": overall_tps,
        "generation_tokens_per_second": generation_tps,
        "streamed": streamed,
    }


def _build_embeddings_url(api_endpoint: str) -> str:
    """根据根地址、/v1 地址或完整 API 地址生成 embeddings 测试地址。"""
    endpoint = (api_endpoint or "").rstrip("/")
    if "/services/embeddings/" in endpoint:
        return endpoint
    if endpoint.endswith("/embeddings"):
        return endpoint
    if endpoint.endswith("/chat/completions"):
        return f"{endpoint[: -len('/chat/completions')]}/embeddings"
    if endpoint.endswith("/v1"):
        return f"{endpoint}/embeddings"
    return f"{endpoint}/v1/embeddings"


def _is_native_text_embedding_service_endpoint(api_endpoint: str) -> bool:
    """识别 input.texts 协议的原生文本向量服务端点。"""
    return "/services/embeddings/" in (api_endpoint or "")


def _build_embedding_test_payload(api_endpoint: str, model_name: str) -> Dict[str, Any]:
    """生成 embedding 测试请求体。"""
    if _is_native_text_embedding_service_endpoint(api_endpoint):
        return {"model": model_name, "input": {"texts": ["连接测试"]}}
    return {"model": model_name, "input": ["连接测试"]}


def _extract_embedding_vector(payload: Dict[str, Any]) -> List[float]:
    """提取 embedding 响应中的向量。"""
    data = payload.get("data")
    if isinstance(data, list) and data:
        embedding = data[0].get("embedding") if isinstance(data[0], dict) else None
        if isinstance(embedding, list):
            return embedding

    output = payload.get("output")
    if isinstance(output, dict):
        embeddings = output.get("embeddings")
        if isinstance(embeddings, list) and embeddings:
            embedding = embeddings[0].get("embedding") if isinstance(embeddings[0], dict) else None
            if isinstance(embedding, list):
                return embedding

    return []


def _extract_provider_error(response: Any) -> str:
    """提取上游模型服务的错误详情，避免只返回空向量。"""
    try:
        payload = response.json()
    except Exception:
        return response.text[:500]

    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return error.get("message") or error.get("code") or str(error)
        if isinstance(error, str):
            return error
        message = payload.get("message") or payload.get("msg")
        if message:
            return str(message)
        return str(payload)[:500]
    return str(payload)[:500]


# ==================== Request/Response Models ====================

class LLMConfigCreate(BaseModel):
    """创建 LLM 配置（同场景可有多条：默认 + 候选）"""
    name: str = Field(..., description="配置名称")
    scene: str = Field(
        default="default",
        description="使用场景：default（通用大模型）, lightweight（轻量模型）, embedding（向量嵌入模型）",
    )
    base_url: Optional[str] = Field(
        None,
        description="API 端点；选了 provider_id 时以连接为准，可不填",
    )
    model_name: str = Field(..., description="模型名称")
    provider_id: Optional[int] = Field(
        None,
        description="模型连接 id（端点与密钥来自连接；**新增候选模型不用重填 Key**）",
    )
    api_key: Optional[str] = Field(None, description="API Key（未选连接，或要覆盖连接密钥时填）")
    is_active: bool = Field(True, description="是否启用（历史字段；新建请用 make_default）")
    make_default: bool = Field(
        False,
        description="创建后是否设为该场景的平台默认；否则同场景已有默认时按候选创建",
    )
    priority: int = Field(0, description="优先级，数字越小优先级越高")
    config: Optional[Dict[str, Any]] = Field(None, description="其他配置（温度、最大token等；timeout_seconds 为可选覆盖）")

    model_config = {"from_attributes": True}


class LLMConfigUpdate(BaseModel):
    """更新 LLM 配置"""
    name: Optional[str] = None
    scene: Optional[str] = None
    base_url: Optional[str] = None
    model_name: Optional[str] = None
    provider_id: Optional[int] = None
    api_key: Optional[str] = None
    is_active: Optional[bool] = None
    priority: Optional[int] = None
    config: Optional[Dict[str, Any]] = None


class LLMConfigResponse(BaseModel):
    """LLM 配置响应"""
    id: int
    name: str
    scene: str
    # 完整端点仅对能管理模型配置的人可见；其他人拿 endpoint_host 区分"同名不同地址"
    base_url: Optional[str]
    endpoint_host: Optional[str] = None
    model_name: str
    is_active: bool
    priority: int
    provider_id: Optional[int] = None
    has_api_key: bool = False
    api_key_masked: Optional[str] = None
    created_at: Optional[str] = None
    config: Optional[Dict[str, Any]] = None

    model_config = {"from_attributes": True}


class SceneInfo(BaseModel):
    """场景信息"""
    id: str
    name: str
    description: str
    capabilities: Dict[str, bool]


class EndpointTemplate(BaseModel):
    """端点模板信息（仅作为参考）"""
    id: str
    name: str
    base_url: str
    description: str
    auth_type: str  # 'api_key' | 'bearer' | 'none'


class EndpointTemplatesResponse(BaseModel):
    """端点模板列表响应"""
    templates: List[EndpointTemplate]


class LLMConnectionTestRequest(BaseModel):
    """LLM 连接测试请求"""
    config_id: Optional[int] = Field(None, description="已保存配置 ID")
    scene: Optional[str] = Field(None, description="使用场景")
    base_url: Optional[str] = Field(None, description="API 端点")
    model_name: Optional[str] = Field(None, description="模型名称")
    api_key: Optional[str] = Field(None, description="API Key")


class RuntimePolicyUpdate(BaseModel):
    """User-visible Harness execution timeout policy."""

    model_first_token_timeout_seconds: Optional[int] = Field(None, description="首段有效响应等待")
    model_idle_timeout_seconds: Optional[int] = Field(None, description="连续无输出")
    tool_idle_timeout_seconds: Optional[int] = Field(None, description="工具无进展超时")
    queue_timeout_seconds: Optional[int] = Field(None, description="最大排队等待时间")
    run_timeout_seconds: Optional[int] = Field(None, description="整轮任务最长运行时间")
    model_request_timeout_seconds: Optional[int] = Field(
        None,
        description="单次模型请求超时（可选覆盖）；留空表示按场景默认 300/60/30",
    )
    model_max_retries: Optional[int] = Field(None, description="模型请求最大重试次数")
    model_retry_backoff_base_seconds: Optional[int] = Field(None, description="重试退避基础间隔")
    model_retry_backoff_max_seconds: Optional[int] = Field(None, description="重试退避最大间隔")


# ==================== 通用端点模板（仅作参考，用户可自定义） ====================
ENDPOINT_TEMPLATES = [
    EndpointTemplate(
        id="custom_openai_compat",
        name="OpenAI-compatible 端点",
        base_url="",
        description="使用系统设置中配置的兼容接口地址、模型名称和 API Key",
        auth_type="api_key"
    ),
]


# ==================== API Endpoints ====================

@router.get("/scenes", response_model=List[SceneInfo])
async def list_scenes():
    """获取所有可用的场景列表"""
    return [
        SceneInfo(
            id=s.id,
            name=s.name,
            description=s.description,
            capabilities=s.capabilities
        )
        for s in AVAILABLE_SCENES
    ]


@router.get("/endpoint-templates", response_model=EndpointTemplatesResponse)
async def list_endpoint_templates():
    """获取通用端点模板列表（仅作参考）"""
    return EndpointTemplatesResponse(templates=ENDPOINT_TEMPLATES)


@router.get("/runtime-policy", response_model=BaseResponse)
async def get_runtime_policy_config(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """Return the effective Harness timeout policy and its provenance."""
    del current_user
    return BaseResponse.ok(
        message="AI 运行策略已返回",
        data=await get_runtime_policy_metadata(db),
    )


@router.put("/runtime-policy", response_model=BaseResponse)
async def update_runtime_policy_config(
    data: RuntimePolicyUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    """Persist a validated Harness timeout policy and refresh model caches."""
    try:
        payload = data.model_dump(exclude_unset=True)
        saved = await save_runtime_policy(
            db,
            payload,
            updated_by=getattr(current_user, "id", None),
        )
    except RuntimePolicyValidationError as exc:
        raise BadRequestException(str(exc)) from exc
    _clear_runtime_model_caches()
    logger.info(
        "AI runtime policy updated by user=%s: %s",
        getattr(current_user, "id", None),
        saved.get("policy"),
    )
    return BaseResponse.ok(message="AI 运行策略已保存", data=saved)


@router.get("", response_model=List[LLMConfigResponse])
async def list_configs(
    scene: Optional[str] = Query(None, description="按场景过滤"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取 LLM 配置列表（普通用户只回端点主机名，不回完整 URL）。"""
    if is_platform_model_mode():
        return []
    llm_service = get_llm_service(db)
    can_manage = await _can_manage_models(db, current_user)
    configs = await llm_service.list_config_models(scene=scene)
    return [_build_config_response(c, llm_service, can_manage=can_manage) for c in configs]


@router.get("/selection-usage", response_model=BaseResponse)
async def get_selection_usage(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """各模型档案的"被选择"统计：多少会话绑定了它、多少用户把它设为个人默认。

    2026-10-08 差异化版式用：通用模型卡要如实告诉管理员"这条档案有多少人在用"，
    数据源就是**会话级绑定**与**用户偏好**两处事实，不在界面里编数字。
    只聚合计数，不含任何用户/会话身份信息。
    """
    if is_platform_model_mode():
        return BaseResponse.ok(
            message="模型选择统计已返回",
            data={
                "conversation_bindings": {},
                "user_defaults": {},
                "bound_conversation_total": 0,
                "user_default_total": 0,
            },
        )
    from app.api.ai_runtime import _USER_DEFAULT_MODEL_PREFERENCE_KEY
    from app.models.ai_runtime import ConversationSession

    conversation_bindings: Dict[str, int] = {}
    rows = await db.execute(
        select(ConversationSession.model_config_id, func.count())
        .where(ConversationSession.model_config_id.isnot(None))
        .group_by(ConversationSession.model_config_id)
    )
    for config_id, count in rows.all():
        if config_id:
            conversation_bindings[str(int(config_id))] = int(count)

    # 用户个人默认存在 `users.settings` 的 JSON 键里（见 ai_runtime._user_default_model_config_id）；
    # 这里只统计"这个键指向哪条档案"，非数字/非法值忽略。
    #
    # 为什么在 Python 里筛而不是用 JSON 操作符：`users.settings` 是通用 `JSON` 列（不是 JSONB），
    # `JSONB.Comparator.astext` 在它上面不存在（真机实测直接 500：Neither 'BinaryExpression'
    # object nor 'Comparator' object has an attribute 'astext'）；换成 `settings ->> 'k'` / `?` 又要
    # 迁就驱动（asyncpg 把 `?` 当占位符）。这里读回 JSON 再筛，最稳且用户量级完全够用。
    user_defaults: Dict[str, int] = {}
    setting_rows = await db.execute(
        select(User.settings).where(User.settings.isnot(None))
    )
    for (settings_json,) in setting_rows.all():
        if not isinstance(settings_json, dict):
            continue
        try:
            config_id = int(settings_json.get(_USER_DEFAULT_MODEL_PREFERENCE_KEY))
        except (TypeError, ValueError):
            continue
        if config_id > 0:
            user_defaults[str(config_id)] = user_defaults.get(str(config_id), 0) + 1

    return BaseResponse.ok(
        message="模型选择统计已返回",
        data={
            "conversation_bindings": conversation_bindings,
            "user_defaults": user_defaults,
            "bound_conversation_total": sum(conversation_bindings.values()),
            "user_default_total": sum(user_defaults.values()),
        },
    )


async def _can_manage_models(db: AsyncSession, user: User) -> bool:
    """当前用户是否有权管理模型配置（决定能否看到完整端点）。"""
    if bool(getattr(user, "is_superuser", False)):
        return True
    from app.services.authz.authorization_service import AuthorizationService

    try:
        return await AuthorizationService(db).has_permission(
            user=user,
            permission_code="system.user.manage",
            scope_type="system",
            scope_id=None,
        )
    except Exception:
        return False


@router.post("", response_model=LLMConfigResponse)
async def create_config(
    config: LLMConfigCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
):
    """创建 LLM 配置（同场景允许多条：该场景第一条自动成为默认，其余为候选）

    端点可来自 `provider_id`（连接）或直接给 `base_url`；两条都缺则该场景无可用端点。
    """
    _reject_in_platform_model_mode()
    llm_service = get_llm_service(db)
    scene = _validate_managed_scene(config.scene)
    base_url = _normalize_base_url(config.base_url)
    if not base_url and config.provider_id is None:
        raise BadRequestException("请选择模型连接，或填写 API 端点")
    db_config = await llm_service.create_config_model({
        "name": config.name,
        "scene": scene,
        "base_url": base_url,
        "model_name": config.model_name,
        "provider_id": config.provider_id,
        "api_key": config.api_key,
        "is_active": config.is_active,
        "make_default": config.make_default,
        "priority": config.priority,
        "config": _normalize_runtime_config(
            config.config,
            config.model_name,
            scene=scene,
            strict=True,
        ),
    })

    logger.info(
        "LLM config created: %s (%s), model: %s, active=%s",
        config.name,
        scene,
        config.model_name,
        db_config.is_active,
    )
    _clear_runtime_model_caches()

    return _build_config_response(db_config, llm_service)


@router.get("/{config_id}", response_model=LLMConfigResponse)
async def get_config(
    config_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """获取单个配置"""
    _reject_in_platform_model_mode()
    llm_service = get_llm_service(db)
    config = await llm_service.get_config_model(config_id)

    if not config:
        raise NotFoundException("LLM 配置", config_id)
    _validate_managed_scene(config.scene)

    return _build_config_response(
        config,
        llm_service,
        can_manage=await _can_manage_models(db, current_user),
    )


@router.put("/{config_id}", response_model=LLMConfigResponse)
async def update_config(
    config_id: int,
    config: LLMConfigUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
):
    """更新 LLM 配置"""
    _reject_in_platform_model_mode()
    llm_service = get_llm_service(db)
    db_config = await llm_service.get_config_model(config_id)

    if not db_config:
        raise NotFoundException("LLM 配置", config_id)

    # 更新字段
    update_data = config.model_dump(exclude_unset=True)
    if "scene" in update_data:
        update_data["scene"] = _validate_managed_scene(update_data["scene"])
    if "base_url" in update_data:
        update_data["base_url"] = _normalize_base_url(update_data["base_url"])
    if "model_name" in update_data or "config" in update_data:
        model_for_defaults = update_data.get("model_name") or db_config.model_name
        scene_for_defaults = update_data.get("scene") or db_config.scene
        update_data["config"] = _normalize_runtime_config(
            update_data.get("config") or db_config.config,
            model_for_defaults,
            scene=scene_for_defaults,
            strict=True,
        )

    db_config = await llm_service.update_config_model(config_id, update_data)

    logger.info(f"LLM config updated: {config_id}")
    _clear_runtime_model_caches()

    return _build_config_response(db_config, llm_service)


@router.delete("/{config_id}")
async def delete_config(
    config_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
):
    """删除 LLM 配置"""
    _reject_in_platform_model_mode()
    llm_service = get_llm_service(db)
    deleted = await llm_service.delete_config_model(config_id)
    if not deleted:
        raise NotFoundException("LLM 配置", config_id)

    logger.info(f"LLM config deleted: {config_id}")
    _clear_runtime_model_caches()

    return BaseResponse.ok(message="LLM 配置已删除")


@router.post("/test")
async def test_connection(
    request: LLMConnectionTestRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """测试 LLM 连接"""
    _reject_in_platform_model_mode()
    try:
        llm_service = get_llm_service(db)
        db_config: Optional[LLMConfig] = None
        resolved_config: Optional[Dict[str, Any]] = None
        if request.config_id is not None:
            db_config = await llm_service.get_config_model(request.config_id)
            if not db_config:
                raise NotFoundException("LLM 配置", request.config_id)
            # 2026-10-13 用户反馈：拉取模型列表成功、每个模型「测试连接」却全报 Invalid token。
            # 根因是测试只解**档案行自己**的 api_key_encrypted；连接拆表（2026-10-08）后新建的模型
            # 密钥存在 `llm_providers` 上、档案行是空的（项目 101305 的 c34 实测：row_key 空、
            # 连接密钥存在），于是 litellm 拿不到 token；而拉取模型列表走的是连接密钥 ⇒ 自相矛盾。
            # 现在统一走运行时口径：档案挂了连接就以连接为准（端点 + 密钥），连接没密钥才回退档案快照。
            resolved_config = await llm_service.get_config_by_id(db_config.id)

        authoritative = resolved_config or {}
        base_url = (
            request.base_url
            or authoritative.get("base_url")
            or (db_config.base_url if db_config else None)
            or ""
        ).strip()
        model_name = (request.model_name or (db_config.model_name if db_config else None) or "").strip()
        scene = _validate_managed_scene(request.scene or (db_config.scene if db_config else None) or "default")
        api_key = request.api_key or authoritative.get("api_key")
        if not api_key and db_config and db_config.api_key_encrypted:
            api_key = llm_service._decrypt_key(db_config.api_key_encrypted)

        if not base_url:
            raise BadRequestException("测试连接缺少 API 端点")
        if not model_name:
            raise BadRequestException("测试连接缺少模型名称")

        runtime_config = _normalize_runtime_config(
            db_config.config if db_config else None,
            model_name,
            scene=scene,
        )

        if scene == "embedding":
            import httpx

            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"

            embeddings_url = _build_embeddings_url(base_url)
            async with httpx.AsyncClient(timeout=30) as http_client:
                embedding_response = await http_client.post(
                    embeddings_url,
                    headers=headers,
                    json=_build_embedding_test_payload(embeddings_url, model_name)
                )

            if embedding_response.status_code >= 400:
                provider_error = _extract_provider_error(embedding_response)
                raise BadRequestException(f"Embedding API 调用失败({embedding_response.status_code}): {provider_error}")

            first_embedding = _extract_embedding_vector(embedding_response.json())
            if not first_embedding:
                raise BadRequestException("Embedding API 未返回有效向量，请检查模型名称是否为 embedding 模型")

            return BaseResponse.ok(message="连接成功", data={"success": True,
                "message": "连接成功",
                "model": model_name,
                "response": f"Embedding 向量维度：{len(first_embedding)}",
                "embedding_dimension": len(first_embedding),
                "used_saved_api_key": bool(api_key and not request.api_key)})

        response = await _test_chat_model_connection(
            base_url=base_url,
            model_name=model_name,
            api_key=api_key,
            scene=scene,
            runtime_config=runtime_config,
        )

        return BaseResponse.ok(message="连接成功", data={"success": True,
            "message": "连接成功",
            "model": response["model"],
            "response": response["content"],
            # 用户 2026-09-30：把"测试话术 / 耗时 / token / 速度"一并回给前端展示（不再是干巴巴一句"连接成功"）。
            "prompt": response.get("prompt"),
            "elapsed_ms": response.get("elapsed_ms"),
            # 用户 2026-09-30：把"首 token 延迟 / 生成速度 / 整体吞吐"分开回给前端（原来只有一个含糊的"速度"）。
            "first_token_ms": response.get("first_token_ms"),
            "generation_tokens_per_second": response.get("generation_tokens_per_second"),
            "overall_tokens_per_second": response.get("overall_tokens_per_second"),
            "streamed": response.get("streamed"),
            "prompt_tokens": response.get("prompt_tokens"),
            "completion_tokens": response.get("completion_tokens"),
            "tokens_per_second": response.get("tokens_per_second"),
            "used_saved_api_key": bool(api_key and not request.api_key)})

    except Exception as e:
        logger.error(f"LLM connection test failed: {e}")
        return BaseResponse.ok(message="操作成功", data={
            "success": False,
            "message": f"连接失败: {str(e)}"
        })


@router.post("/set-default/{config_id}")
async def set_default_config(
    config_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
):
    """把某条配置设为该场景的平台默认（同场景其它配置变为候选）"""
    _reject_in_platform_model_mode()
    llm_service = get_llm_service(db)
    config = await llm_service.set_default_config(config_id)

    if not config:
        raise NotFoundException("LLM 配置", config_id)

    logger.info(f"Set config {config_id} as default for scene {config.scene}")
    _clear_runtime_model_caches()

    return BaseResponse.ok(message="已设为默认配置")
