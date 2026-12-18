"""模型连接与凭据 API（2026-10-08 从"大模型配置"里拆出）。

口径（见 `docs/superpowers/specs/2026-10-08-大模型分层与运行策略分离设计.md`）：
- **连接** = API 端点 + 密钥（`llm_providers`），可被多条**模型档案**复用；
  以前每个候选模型都要重填一次 API Key，拆开后新增候选只要挑一条连接。
- 写入需 `system.user.manage`；读取对登录用户开放（配置页/候选池要展示）。
- 密钥只以掩码回显（`api_key_masked`），编辑时留空 = **沿用已保存值**。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user, require_permission
from app.exceptions import BadRequestException, ConflictException, ForbiddenException, NotFoundException
from app.log_config import get_logger
from app.models import LLMProvider, User
from app.schemas_base import BaseResponse
from app.services.authz.authorization_service import AuthorizationService
from services.llm_service import LLMProviderInUseError, get_llm_service
from services.platform_model_runtime import is_platform_model_mode


logger = get_logger(__name__)

router = APIRouter(prefix="/llm-providers", tags=["模型连接"])


def _reject_in_platform_model_mode() -> None:
    if is_platform_model_mode():
        raise ForbiddenException(
            "融合部署模式下模型连接由平台按域统一管理，请在平台「系统设置 → 模型配置」中维护"
        )

MANAGE_PERMISSION = "system.user.manage"


async def _can_manage_models(db: AsyncSession, user: User) -> bool:
    """当前用户是否有权管理模型配置（决定能不能看到完整端点）。

    普通用户只需要"看懂自己在用哪套地址"，因此只给主机名；完整 URL 属于运维面。
    """
    if bool(getattr(user, "is_superuser", False)):
        return True
    try:
        return await AuthorizationService(db).has_permission(
            user=user,
            permission_code=MANAGE_PERMISSION,
            scope_type="system",
            scope_id=None,
        )
    except Exception:  # 权限服务异常时按最小可见性处理，不能把端点漏出去
        return False


def _endpoint_host(base_url: Optional[str]) -> str:
    text = str(base_url or "").strip()
    if not text:
        return ""
    return text.split("://", 1)[-1].split("/", 1)[0]


def _mask_api_key(api_key: Optional[str]) -> Optional[str]:
    if not api_key:
        return None
    if len(api_key) <= 8:
        return "*" * len(api_key)
    return f"{api_key[:4]}{'*' * (len(api_key) - 8)}{api_key[-4:]}"


class LLMProviderCreate(BaseModel):
    """新建模型连接。"""
    name: str = Field(..., description="连接名称（给运维看，例如「内网网关」）")
    base_url: str = Field(..., description="API 端点")
    api_key: Optional[str] = Field(None, description="API Key（内网免鉴权可留空）")
    is_active: bool = Field(True, description="是否启用")


class LLMProviderUpdate(BaseModel):
    """更新模型连接；`api_key` 留空 = 沿用已保存值。"""
    name: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    is_active: Optional[bool] = None


def _provider_response(
    provider: LLMProvider,
    service,
    *,
    model_count: int = 0,
    can_manage: bool = True,
) -> dict:
    decrypted = service._decrypt_key(provider.api_key_encrypted) if provider.api_key_encrypted else None
    payload = {
        "id": provider.id,
        "name": provider.name,
        "is_active": bool(provider.is_active),
        "endpoint_host": _endpoint_host(provider.base_url),
        "has_api_key": bool(decrypted),
        "api_key_masked": _mask_api_key(decrypted),
        "model_count": model_count,
        "created_at": provider.created_at.isoformat() if provider.created_at else None,
        "updated_at": provider.updated_at.isoformat() if provider.updated_at else None,
    }
    # 完整端点是运维面信息：只有能管理模型配置的人才看得到（普通用户拿主机名就够区分）
    if can_manage:
        payload["base_url"] = provider.base_url
    return payload


@router.get("", response_model=BaseResponse)
async def list_providers(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    """列出全部模型连接（含"被多少条模型档案引用"，供界面展示与删除保护）。

    普通用户只拿到端点主机名（够区分"同名模型不同地址"），完整 URL 仅管理员可见。
    """
    if is_platform_model_mode():
        return BaseResponse.ok(
            message="模型连接已返回",
            data={"items": [], "total": 0, "can_manage": False},
        )
    service = get_llm_service(db)
    can_manage = await _can_manage_models(db, current_user)
    providers = await service.list_providers()
    items = [
        _provider_response(
            provider,
            service,
            model_count=await service.count_provider_configs(provider.id),
            can_manage=can_manage,
        )
        for provider in providers
    ]
    return BaseResponse.ok(
        message="模型连接已返回",
        data={"items": items, "total": len(items), "can_manage": can_manage},
    )


@router.post("", response_model=BaseResponse)
async def create_provider(
    payload: LLMProviderCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    """新建模型连接。"""
    _reject_in_platform_model_mode()
    base_url = (payload.base_url or "").strip()
    if not base_url:
        raise BadRequestException("连接缺少 API 端点")
    service = get_llm_service(db)
    try:
        provider = await service.create_provider({
            "name": payload.name,
            "base_url": base_url,
            "api_key": payload.api_key,
            "is_active": payload.is_active,
        })
    except ValueError as exc:
        # 重复连接（同端点 + 同密钥）由服务层判定并抛 ValueError → 409，让界面提示去复用已有连接
        raise ConflictException(str(exc)) from exc
    # 连接的端点/密钥是运行时模型客户端的输入：新建后清一次进程内缓存。
    _clear_runtime_model_caches()
    return BaseResponse.ok(
        message="模型连接已创建",
        data=_provider_response(provider, service, model_count=0),
    )


@router.put("/{provider_id}", response_model=BaseResponse)
async def update_provider(
    provider_id: int,
    payload: LLMProviderUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    """更新模型连接（改端点会同步所有引用它的模型档案快照）。"""
    _reject_in_platform_model_mode()
    service = get_llm_service(db)
    try:
        provider = await service.update_provider(provider_id, payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        # 改成"已有连接的同端点同密钥"同样算重复
        raise ConflictException(str(exc)) from exc
    if provider is None:
        raise NotFoundException("LLMProvider", provider_id)
    _clear_runtime_model_caches()
    return BaseResponse.ok(
        message="模型连接已更新",
        data=_provider_response(
            provider,
            service,
            model_count=await service.count_provider_configs(provider.id),
        ),
    )


@router.delete("/{provider_id}", response_model=BaseResponse)
async def delete_provider(
    provider_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_permission("system.user.manage", ("system", None))),
) -> BaseResponse:
    """删除模型连接；仍被模型档案引用时拒绝（否则那些档案会失去端点）。"""
    _reject_in_platform_model_mode()
    service = get_llm_service(db)
    try:
        deleted = await service.delete_provider(provider_id)
    except LLMProviderInUseError as exc:
        count = await service.count_provider_configs(provider_id)
        # 文案对用户可见：不能说"模型档案"（用户看不懂"档案"，2026-10-08 明确要求）。
        raise ConflictException(
            f"还有 {count} 个模型在使用这个连接，请先把它们改成别的连接，或先删除那些模型"
        ) from exc
    if not deleted:
        raise NotFoundException("LLMProvider", provider_id)
    _clear_runtime_model_caches()
    return BaseResponse.ok(message="模型连接已删除")


def _clear_runtime_model_caches() -> None:
    """连接的端点/密钥是模型客户端的构造输入：写操作后清一次进程内缓存。

    客户端缓存 key 本身含 base_url/api_key（改了就命中新 key），这里再显式清一次，
    避免把配置缓存 TTL 调大后出现"改了连接要等 TTL"的滞后。
    """
    from services.ai_runtime.llm_factory import clear_langchain_llm_cache
    from utils.llm.manager import llm_manager

    clear_langchain_llm_cache()
    try:
        llm_manager.clear_cache()
    except Exception:  # 缓存清理失败不影响写操作结果
        logger.warning("Failed to clear llm_manager cache", exc_info=True)


# ── 拉取供应商支持的模型列表（用户 2026-09-30）────────────────────────────────
# 口径：填好供应商后，尝试 `GET {endpoint}/v1/models`（OpenAI 兼容）拿到该供应商支持的**模型 ID 列表**，
# 供"大模型配置"里选模型用（类似 DeepSeek Harness 的做法）。
# 关键约定：**拉不到不算错** —— 有的供应商不开这个接口/需要额外权限，此时返回 models=[] 与原因，
# 让用户手动填模型名；上下文长度沿用前端既有的"按模型名推断 + 可手改"策略。


class ProviderModelsRequest(BaseModel):
    """拉取模型列表的入参：已保存的供应商给 provider_id（密钥用服务端存的），未保存的直接给端点+密钥。"""

    provider_id: Optional[int] = Field(None, description="已保存的供应商 id（密钥沿用已保存值）")
    api_endpoint: Optional[str] = Field(None, description="未保存时直接传 API 端点")
    api_key: Optional[str] = Field(None, description="未保存时直接传 API Key（可选）")


def _build_models_url(api_endpoint: str) -> str:
    """把用户填的端点收敛成 models 列表地址（与 private_deploy 的口径一致）。"""
    endpoint = (api_endpoint or "").strip().rstrip("/")
    if endpoint.endswith("/chat/completions"):
        endpoint = endpoint[: -len("/chat/completions")]
    if endpoint.endswith("/v1"):
        return f"{endpoint}/models"
    return f"{endpoint}/v1/models"


@router.post("/models", response_model=BaseResponse)
async def list_provider_models(
    request: ProviderModelsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """拉取某个供应商支持的模型 ID 列表；**拉不到返回空列表 + 原因，不抛错**。"""
    _reject_in_platform_model_mode()
    provider: Optional[LLMProvider] = None
    if request.provider_id is not None:
        provider = await db.get(LLMProvider, request.provider_id)
        if not provider:
            raise NotFoundException("模型连接", request.provider_id)

    endpoint = (request.api_endpoint or (provider.base_url if provider else "") or "").strip()
    if not endpoint:
        raise BadRequestException("缺少 API 端点")

    api_key = (request.api_key or "").strip()
    if not api_key and provider and getattr(provider, "api_key_encrypted", None):
        try:
            api_key = get_llm_service(db)._decrypt_key(provider.api_key_encrypted)
        except Exception:  # noqa: BLE001 —— 解密失败不该拦住"拉列表"
            logger.warning("供应商密钥解密失败，改为不带鉴权拉取模型列表 provider_id=%s", request.provider_id)

    import httpx

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = _build_models_url(endpoint)
    try:
        async with httpx.AsyncClient(timeout=20) as http_client:
            response = await http_client.get(url, headers=headers)
        if response.status_code >= 400:
            detail = (response.text or "")[:200]
            logger.info("拉取模型列表失败 status=%s url=%s", response.status_code, url)
            return BaseResponse.ok(data={"models": [], "endpoint": url, "error": f"供应商返回 {response.status_code}：{detail}"})
        payload = response.json()
    except Exception as exc:  # noqa: BLE001 —— 网络/解析异常一律降级为"拉不到"
        logger.info("拉取模型列表异常 url=%s err=%s", url, exc)
        return BaseResponse.ok(data={"models": [], "endpoint": url, "error": f"无法访问供应商接口：{exc}"})

    rows = payload.get("data") if isinstance(payload, dict) else None
    if rows is None and isinstance(payload, list):
        rows = payload
    models: list[dict] = []
    for item in rows or []:
        if isinstance(item, dict):
            model_id = str(item.get("id") or item.get("model") or "").strip()
        else:
            model_id = str(item or "").strip()
        if model_id:
            models.append({"id": model_id})
    models.sort(key=lambda row: row["id"])
    logger.info("拉取模型列表成功 url=%s count=%s", url, len(models))
    return BaseResponse.ok(data={"models": models, "endpoint": url, "error": None})


# ── 国产化 / 私有化部署的模型列表口径（用户 2026-09-30 追加）──────────────────
# 现实情况：国企客户多用**私有化部署**的国产大模型，模型列表接口不一定是 OpenAI 的 `{base}/v1/models`：
#   - 有的把网关挂在子路径下（如 `…/api/v3/v1/models`）；
#   - 有的只支持裸 `/models`，或需要显式带 `/v1`；
#   - 有的（网关类）对 embeddings 走 `/services/embeddings/` 这种自有路径。
# 因此这里**按候选顺序逐个尝试**，谁先返回 200 且能解析出模型就用谁；全失败则返回原因让用户手填。
_MODELS_URL_CANDIDATES = (
    # (口径标签, 构造函数)  —— 顺序即优先级：先按用户填的路径照搬，再补 /v1，最后试网关子路径
    ("按填写的路径 + /v1/models", lambda e: f"{e}/v1/models"),
    ("按填写的路径 + /models", lambda e: f"{e}/models"),
)


def _build_models_url_candidates(api_endpoint: str) -> list[tuple[str, str]]:
    """给出**多个候选**模型列表地址（含国产私有化部署常见口径），按优先级排序去重。"""
    raw = (api_endpoint or "").strip().rstrip("/")
    if not raw:
        return []
    # 去掉用户可能直接粘贴的完整路径尾巴
    base = raw
    for suffix in ("/chat/completions", "/completions", "/embeddings", "/models"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
            break
    base = base.rstrip("/")
    candidates: list[tuple[str, str]] = []
    if base.endswith("/v1"):
        candidates.append(("按填写的路径 + /models", f"{base}/models"))
    # 网关子路径：有些国产网关注册在 /api/v3、/api/v2 下
    for gateway in ("/api/v3", "/api/v2", "/api"):
        if base.endswith(gateway):
            candidates.append((f"网关子路径 {gateway} + /v1/models", f"{base}/v1/models"))
            candidates.append((f"网关子路径 {gateway} + /models", f"{base}/models"))
    for label, builder in _MODELS_URL_CANDIDATES:
        candidates.append((label, builder(base)))
    # 去重保序
    seen: set[str] = set()
    unique: list[tuple[str, str]] = []
    for label, url in candidates:
        if url not in seen:
            seen.add(url)
            unique.append((label, url))
    return unique


# 常见（含国产）模型的**上下文窗口**内置表，单位 K。用于拉回模型列表后顺手把上下文配好；
# 命中不了就不给值，让用户手填（用户口径：能自动就自动，不能自动可手填）。
_MODEL_CONTEXT_K_HINTS: tuple[tuple[str, int], ...] = (
    ("deepseek-v4", 128), ("deepseek-v3", 128), ("deepseek-r1", 128), ("deepseek-chat", 128), ("deepseek", 128),
    ("qwen3", 128), ("qwen2.5", 128), ("qwen2", 128), ("qwen-long", 1000), ("qwen", 128),
    ("glm-4", 128), ("glm4", 128), ("chatglm", 32), ("glm", 128),
    ("ernie-4", 128), ("ernie-3", 32), ("ernie", 32),
    ("hunyuan", 128), ("baichuan", 32), ("yi-", 32), ("minimax", 128), ("abab", 128),
    ("spark", 32), ("skywork", 32), ("internlm", 32), ("moonshot", 128), ("kimi", 128),
    ("gpt-4o", 128), ("gpt-4", 128), ("gpt-3.5", 16), ("claude", 200), ("gemini", 1000),
    ("text-embedding-v", 8), ("embedding", 8), ("bge-", 8), ("m3e", 8),
)


def _context_k_hint(model_id: str) -> int | None:
    """按模型名推断上下文窗口（K）；命中不了返回 None（前端保留手填）。"""
    name = (model_id or "").strip().lower()
    if not name:
        return None
    for token, k in _MODEL_CONTEXT_K_HINTS:
        if token in name:
            return k
    return None


@router.post("/models-v2", response_model=BaseResponse)
async def list_provider_models_v2(
    request: ProviderModelsRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """**多口径**拉取供应商模型列表（兼容国产化私有化部署）+ 顺带给出上下文窗口提示。

    与 `/models` 的区别：不再死认 OpenAI 的 `/v1/models`，而是按候选顺序尝试多种路径；
    返回 `tried`（试过哪些、各自结果）与每个模型的 `context_k` 提示，便于前端自动填上下文。
    """
    _reject_in_platform_model_mode()
    provider: Optional[LLMProvider] = None
    if request.provider_id is not None:
        provider = await db.get(LLMProvider, request.provider_id)
        if not provider:
            raise NotFoundException("模型连接", request.provider_id)

    endpoint = (request.api_endpoint or (provider.base_url if provider else "") or "").strip()
    if not endpoint:
        raise BadRequestException("缺少 API 端点")

    api_key = (request.api_key or "").strip()
    if not api_key and provider and getattr(provider, "api_key_encrypted", None):
        try:
            api_key = get_llm_service(db)._decrypt_key(provider.api_key_encrypted)
        except Exception:  # noqa: BLE001
            logger.warning("供应商密钥解密失败，改为不带鉴权拉取模型列表 provider_id=%s", request.provider_id)

    import httpx

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    candidates = _build_models_url_candidates(endpoint)
    tried: list[dict] = []
    models: list[dict] = []
    used_url: Optional[str] = None
    async with httpx.AsyncClient(timeout=20) as http_client:
        for label, url in candidates:
            try:
                response = await http_client.get(url, headers=headers)
            except Exception as exc:  # noqa: BLE001
                tried.append({"label": label, "url": url, "status": None, "error": str(exc)[:120]})
                continue
            if response.status_code >= 400:
                tried.append({"label": label, "url": url, "status": response.status_code, "error": (response.text or "")[:120]})
                continue
            try:
                payload = response.json()
            except Exception as exc:  # noqa: BLE001
                tried.append({"label": label, "url": url, "status": response.status_code, "error": f"响应不是 JSON：{exc}"})
                continue
            rows = payload.get("data") if isinstance(payload, dict) else None
            if rows is None and isinstance(payload, list):
                rows = payload
            collected: list[dict] = []
            for item in rows or []:
                model_id = ""
                if isinstance(item, dict):
                    model_id = str(item.get("id") or item.get("model") or item.get("name") or "").strip()
                else:
                    model_id = str(item or "").strip()
                if model_id:
                    collected.append({"id": model_id, "context_k": _context_k_hint(model_id)})
            tried.append({"label": label, "url": url, "status": response.status_code, "count": len(collected)})
            if collected:
                collected.sort(key=lambda row: row["id"])
                models = collected
                used_url = url
                break

    error = None if models else "所有候选口径都没能取到模型列表，请手动填写模型名（上下文可手填）"
    logger.info("多口径拉取模型列表 endpoint=%s 成功=%s 尝试=%s", endpoint, bool(models), len(tried))
    return BaseResponse.ok(data={
        "models": models,
        "endpoint": used_url or (candidates[0][1] if candidates else endpoint),
        "tried": tried,
        "error": error,
    })
