"""Domain-scoped platform model inference client for OntoPlato fusion mode.

In fusion deployments (``AUTHORIZATION_PROVIDER=platform``), OntoPlato's
``agent-runtime`` owns provider credentials and domain default model settings.
This module resolves the active domain strictly from verified governance
project ownership and routes chat, completion, and embedding requests to the
inference-only per-domain endpoints exposed by ``agent-runtime``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import logging
import os
from typing import Any, AsyncIterator, Iterable
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ForbiddenException

logger = logging.getLogger(__name__)

PLATFORM_MODEL_MANAGE_SETTING_KEY = "platform_can_manage_models"
_PLATFORM_IDENTITY_PROVIDER = "ontoplato"
_CURRENT_PLATFORM_DOMAIN_ID: ContextVar[str | None] = ContextVar(
    "platform_model_domain_id",
    default=None,
)
_CURRENT_PLATFORM_EMBEDDING_MODEL: ContextVar[str | None] = ContextVar(
    "platform_model_embedding_model",
    default=None,
)
_EMBEDDING_BATCH_LIMIT = 32


class PlatformModelError(RuntimeError):
    """Raised when domain-scoped platform model resolution or inference fails."""

    def __init__(self, message: str, *, code: str) -> None:
        self.code = str(code or "platform_model_error")
        super().__init__(str(message))


def is_platform_model_mode() -> bool:
    """Return True when running in OntoPlato fusion deployment mode."""
    return os.environ.get("AUTHORIZATION_PROVIDER", "").strip().lower() == "platform"


def platform_model_runtime_url() -> str:
    """Return the base URL of the platform agent-runtime service."""
    return os.environ.get("PLATFORM_MODEL_RUNTIME_URL", "").strip().rstrip("/")


def platform_model_runtime_token() -> str:
    """Return the bearer token authorized for inference-only domain endpoints."""
    return os.environ.get("PLATFORM_MODEL_RUNTIME_TOKEN", "").strip()


def get_current_platform_domain_id() -> str | None:
    """Return the verified platform domain bound to the current async context."""
    value = _CURRENT_PLATFORM_DOMAIN_ID.get()
    normalized = str(value or "").strip()
    return normalized or None


def set_current_platform_domain_id(domain_id: str | None):
    """Bind a verified platform domain to the current async context."""
    normalized = str(domain_id or "").strip() or None
    _CURRENT_PLATFORM_EMBEDDING_MODEL.set(None)
    return _CURRENT_PLATFORM_DOMAIN_ID.set(normalized)


def get_current_platform_embedding_model() -> str | None:
    """Return the active domain's embedding model name bound to the current context."""
    value = _CURRENT_PLATFORM_EMBEDDING_MODEL.get()
    normalized = str(value or "").strip()
    return normalized or None


def set_current_platform_embedding_model(model_name: str | None):
    """Bind the active domain's embedding model name to the current context."""
    normalized = str(model_name or "").strip() or None
    return _CURRENT_PLATFORM_EMBEDDING_MODEL.set(normalized)


@contextmanager
def platform_domain_scope(domain_id: str | None, *, embedding_model: str | None = None):
    """Context manager scoping platform model calls to a verified domain."""
    domain_token = _CURRENT_PLATFORM_DOMAIN_ID.set(str(domain_id or "").strip() or None)
    embed_token = _CURRENT_PLATFORM_EMBEDDING_MODEL.set(
        str(embedding_model or "").strip() or None
    )
    try:
        yield get_current_platform_domain_id()
    finally:
        _CURRENT_PLATFORM_EMBEDDING_MODEL.reset(embed_token)
        _CURRENT_PLATFORM_DOMAIN_ID.reset(domain_token)


def user_can_manage_platform_models(user: Any) -> bool:
    """Return whether the platform asserted model-config management access."""
    settings_map = getattr(user, "settings", None)
    if isinstance(settings_map, dict):
        return bool(settings_map.get(PLATFORM_MODEL_MANAGE_SETTING_KEY) is True)
    return False


def _domain_base_url(domain_id: str) -> tuple[str, str]:
    url = platform_model_runtime_url()
    token = platform_model_runtime_token()
    if not url or not token:
        raise PlatformModelError(
            "格物尚未接入本域的平台模型（运行时模型推理连接未配置）",
            code="runtime_unconfigured",
        )
    encoded_domain = quote(domain_id, safe="")
    return f"{url}/v1/model-inference/domains/{encoded_domain}", token


async def _user_identity_domain(db: AsyncSession, user_id: int) -> str | None:
    from app.models import ExternalIdentity

    subject = (
        await db.execute(
            select(ExternalIdentity.external_user_id).where(
                ExternalIdentity.provider == _PLATFORM_IDENTITY_PROVIDER,
                ExternalIdentity.local_user_id == int(user_id),
            )
        )
    ).scalar_one_or_none()
    if not subject:
        return None
    domain, separator, _ = str(subject).partition(":")
    normalized = domain.strip() if separator else ""
    return normalized or None


async def resolve_project_domain_id(
    db: AsyncSession | None,
    project_id: int | None,
) -> str | None:
    """Look up the verified platform domain owning ``project_id``."""
    try:
        parsed_project_id = int(project_id) if project_id not in (None, "") else 0
    except (TypeError, ValueError):
        return None
    if parsed_project_id <= 0:
        return None

    async def _query(session: AsyncSession) -> str | None:
        from app.models import Project

        project = await session.get(Project, parsed_project_id)
        if project is None:
            return None
        config = project.config if isinstance(project.config, dict) else {}
        domain_id = str(config.get("platform_domain_id") or "").strip()
        return domain_id or None

    if db is not None:
        return await _query(db)

    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        return await _query(session)


async def resolve_user_primary_domain_id(
    db: AsyncSession,
    user: Any,
) -> str | None:
    """Resolve the verified domain for a platform user via their bound project."""
    user_id = getattr(user, "id", None)
    if user_id is None:
        return None
    identity_domain = await _user_identity_domain(db, int(user_id))
    if not identity_domain:
        return None
    from app.models import Project, ProjectMember

    owned_project_id = (
        await db.execute(
            select(Project.id)
            .join(ProjectMember, ProjectMember.project_id == Project.id)
            .where(
                ProjectMember.user_id == int(user_id),
                Project.config.op("->>")("platform_domain_id") == identity_domain,
            )
            .order_by(Project.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if owned_project_id is not None:
        return identity_domain
    return None


async def resolve_verified_domain_id(
    db: AsyncSession | None = None,
    *,
    project_id: int | None = None,
    user: Any = None,
) -> str:
    """Resolve the verified domain id for model calls, failing closed if absent."""
    context_domain = get_current_platform_domain_id()
    if project_id not in (None, "", 0, "0"):
        project_domain = await resolve_project_domain_id(db, project_id)
        if not project_domain:
            raise PlatformModelError(
                "无法确认当前项目归属的平台域，已拒绝模型请求",
                code="domain_unresolved",
            )
        if context_domain and context_domain != project_domain:
            raise ForbiddenException("Project does not belong to the current platform domain")
        if user is not None and getattr(user, "id", None) is not None:
            if db is not None:
                identity_domain = await _user_identity_domain(db, int(user.id))
            else:
                from app.database import AsyncSessionLocal

                async with AsyncSessionLocal() as session:
                    identity_domain = await _user_identity_domain(session, int(user.id))
            if not identity_domain or identity_domain != project_domain:
                raise ForbiddenException("Project does not belong to the current platform domain")
        return project_domain

    if context_domain:
        return context_domain

    if user is not None:
        if db is not None:
            user_domain = await resolve_user_primary_domain_id(db, user)
        else:
            from app.database import AsyncSessionLocal

            async with AsyncSessionLocal() as session:
                user_domain = await resolve_user_primary_domain_id(session, user)
        if user_domain:
            return user_domain

    raise PlatformModelError(
        "无法确认当前项目归属的平台域，已拒绝模型请求",
        code="domain_unresolved",
    )


async def resolve_domain_embedding_model_name(domain_id: str) -> str | None:
    """Fetch the active embedding model identifier for a domain (for cache keying)."""
    status = await fetch_domain_model_status(domain_id)
    embedding = status.get("embedding") if isinstance(status.get("embedding"), dict) else {}
    if not embedding.get("configured"):
        return None
    model = str(embedding.get("model") or "").strip()
    return model or None


async def fetch_domain_model_status(domain_id: str) -> dict[str, Any]:
    """Fetch live non-secret default chat and embedding model status for a domain."""
    normalized_domain = str(domain_id or "").strip()
    if not normalized_domain:
        return {
            "status_reason": "domain_unresolved",
            "chat": {"configured": False},
            "embedding": {"configured": False},
        }
    url = platform_model_runtime_url()
    token = platform_model_runtime_token()
    if not url or not token:
        return {
            "status_reason": "runtime_unconfigured",
            "chat": {"configured": False},
            "embedding": {"configured": False},
        }

    endpoint = f"{url}/v1/model-inference/domains/{quote(normalized_domain, safe='')}/status"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                endpoint,
                headers={"Authorization": f"Bearer {token}"},
            )
    except httpx.HTTPError as exc:
        logger.warning(
            "[PlatformModel] Status probe failed for domain=%s: %s",
            normalized_domain,
            exc,
        )
        return {
            "status_reason": "runtime_unreachable",
            "chat": {"configured": False},
            "embedding": {"configured": False},
        }

    if response.status_code != 200:
        logger.warning(
            "[PlatformModel] Status probe returned HTTP %s for domain=%s",
            response.status_code,
            normalized_domain,
        )
        return {
            "status_reason": "runtime_unreachable",
            "chat": {"configured": False},
            "embedding": {"configured": False},
        }

    payload = response.json() if response.content else {}
    chat = payload.get("chat") if isinstance(payload.get("chat"), dict) else {"configured": False}
    embedding = (
        payload.get("embedding")
        if isinstance(payload.get("embedding"), dict)
        else {"configured": False}
    )
    return {
        "status_reason": "configured" if chat.get("configured") else "not_configured",
        "chat": chat,
        "embedding": embedding,
    }


async def build_domain_chat_config(
    domain_id: str,
    *,
    scene: str = "default",
) -> dict[str, Any]:
    """Build a synthetic OpenAI-compatible runtime config backed by agent-runtime."""
    normalized_domain = str(domain_id or "").strip()
    if not normalized_domain:
        raise PlatformModelError(
            "无法确认当前项目归属的平台域，已拒绝模型请求",
            code="domain_unresolved",
        )
    domain_base, token = _domain_base_url(normalized_domain)
    status = await fetch_domain_model_status(normalized_domain)
    reason = status.get("status_reason")
    if reason == "runtime_unconfigured":
        raise PlatformModelError(
            "格物尚未接入本域的平台模型（运行时模型推理连接未配置）",
            code="runtime_unconfigured",
        )
    if reason == "runtime_unreachable":
        raise PlatformModelError(
            "无法连接平台模型运行时服务，请稍后重试",
            code="runtime_unreachable",
        )
    chat = status.get("chat") if isinstance(status.get("chat"), dict) else {}
    model_name = str(chat.get("model") or "").strip()
    if not chat.get("configured") or not model_name:
        raise PlatformModelError(
            "当前域尚未配置平台默认对话模型，请本域管理员在平台「系统设置 → 模型配置」中配置",
            code="not_configured",
        )

    extra_config: dict[str, Any] = {
        "api_mode": "chat_completions",
        "compatibility_profile": "openai_compat",
        "stream_usage": True,
        "reasoning_effort": "default",
    }
    context_window = chat.get("contextWindow")
    if isinstance(context_window, (int, float)) and context_window > 0:
        extra_config["context_window_k"] = max(8, int(context_window // 1000))
    max_output_tokens = chat.get("maxOutputTokens")
    if isinstance(max_output_tokens, (int, float)) and max_output_tokens > 0:
        extra_config["max_tokens"] = int(max_output_tokens)

    return {
        "id": None,
        "name": model_name,
        "provider": "openai_compat",
        "scene": scene or "default",
        "base_url": f"{domain_base}/v1",
        "api_key": token,
        "model_name": model_name,
        "platform_domain_id": normalized_domain,
        "config": extra_config,
    }


def _extract_error_detail(response: httpx.Response) -> tuple[str, str]:
    try:
        body = response.json()
    except Exception:
        body = {}
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("code") or ""), str(error.get("message") or "")
        return str(body.get("code") or ""), str(body.get("message") or "")
    return "", (response.text or "").strip()[:300]


async def embed_texts_for_domain(
    domain_id: str,
    texts: Iterable[str],
) -> list[list[float]]:
    """Generate embeddings through the domain's inference-only runtime endpoint."""
    items = [str(item) for item in texts]
    if not items:
        return []
    domain_base, token = _domain_base_url(domain_id)
    endpoint = f"{domain_base}/v1/embeddings"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    vectors: list[list[float]] = []
    async with httpx.AsyncClient(timeout=60.0) as client:
        for index in range(0, len(items), _EMBEDDING_BATCH_LIMIT):
            batch = items[index : index + _EMBEDDING_BATCH_LIMIT]
            try:
                response = await client.post(
                    endpoint,
                    headers=headers,
                    json={"input": batch},
                )
            except httpx.HTTPError as exc:
                raise PlatformModelError(
                    f"无法连接平台模型运行时服务进行向量化: {exc}",
                    code="runtime_unreachable",
                ) from exc

            if response.status_code == 422:
                code, message = _extract_error_detail(response)
                if code == "MODEL_NOT_CONFIGURED":
                    raise PlatformModelError(
                        "当前域尚未配置平台默认向量嵌入模型，请本域管理员在平台「系统设置 → 模型配置」中配置",
                        code="not_configured",
                    )
                raise PlatformModelError(
                    message or "平台向量嵌入请求参数无效",
                    code="upstream_error",
                )
            if response.status_code >= 400:
                _code, message = _extract_error_detail(response)
                raise PlatformModelError(
                    message or f"平台向量嵌入调用失败 (HTTP {response.status_code})",
                    code="upstream_error",
                )

            payload = response.json()
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, list) or len(data) != len(batch):
                raise PlatformModelError(
                    "平台向量嵌入返回结果不完整",
                    code="upstream_error",
                )
            ordered = sorted(
                data,
                key=lambda item: int(item.get("index", 0)) if isinstance(item, dict) else 0,
            )
            for item in ordered:
                embedding = item.get("embedding") if isinstance(item, dict) else None
                if not isinstance(embedding, list) or not embedding:
                    raise PlatformModelError(
                        "平台向量嵌入返回了空向量",
                        code="upstream_error",
                    )
                vectors.append(embedding)
    return vectors


async def build_platform_model_client(
    domain_id: str,
    *,
    scene: str = "default",
    timeout: int = 120,
):
    """Build a per-request OpenAI-compatible client pointed at agent-runtime."""
    from utils.llm.base import LLMConfig
    from utils.llm.private_deploy import GenericOpenAICompatClient

    cfg = await build_domain_chat_config(domain_id, scene=scene)
    extra = dict(cfg.get("config") or {})
    llm_config = LLMConfig(
        provider="openai_compat",
        model_name=cfg["model_name"],
        api_endpoint=cfg["base_url"],
        api_key=cfg["api_key"],
        temperature=float(extra.get("temperature", 0.7)),
        max_tokens=int(extra.get("max_tokens") or 4000),
        timeout=max(10, min(int(timeout or 120), 3600)),
        extra_params={},
    )
    client = GenericOpenAICompatClient(llm_config)
    return client, cfg


async def build_platform_model_payload(
    domain_id: str | None,
    *,
    can_manage_models: bool,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Return the model-chip payload for fusion mode backed by live runtime status."""
    status = (
        await fetch_domain_model_status(domain_id)
        if domain_id
        else {
            "status_reason": "domain_unresolved",
            "chat": {"configured": False},
            "embedding": {"configured": False},
        }
    )
    chat = status.get("chat") if isinstance(status.get("chat"), dict) else {}
    embedding = status.get("embedding") if isinstance(status.get("embedding"), dict) else {}
    reason = str(status.get("status_reason") or "not_configured")
    configured = reason == "configured" and bool(chat.get("configured"))
    model_name = str(chat.get("model") or "").strip() if configured else ""
    context_window = chat.get("contextWindow")
    context_window_k = (
        max(8, int(context_window // 1000))
        if isinstance(context_window, (int, float)) and context_window > 0
        else None
    )

    payload: dict[str, Any] = {
        "platform_managed": True,
        "status_reason": reason,
        "can_manage_platform_models": bool(can_manage_models),
        "model_config_id": None,
        "model_name": model_name,
        "model_label": model_name,
        "model_endpoint_host": "",
        "context_window_k": context_window_k,
        "embedding_configured": bool(embedding.get("configured")),
        "embedding_model_name": str(embedding.get("model") or "").strip()
        if embedding.get("configured")
        else "",
        "source": "platform_default",
        "binding_missing": False,
        "user_default_model_id": None,
        "user_default_model_label": "",
        "can_switch": False,
        "can_promote": False,
        "platform_default_model_id": None,
        "candidates": [],
        "missing": False,
    }
    if conversation_id is not None:
        payload["conversation_id"] = conversation_id
    return payload
