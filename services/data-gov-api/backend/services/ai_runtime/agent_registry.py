"""专家 Agent 注册表：内置线镜像、已发布版本快照解析、CRUD/publish 辅助、API 序列化。

方案落点 `docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md` §5
（2026-11-02 反转 2026-09-25「撤回 Agent 平面」）。

三条不变量：

1. **代码是内置专家的事实源**：`BUILTIN_AGENT_PROFILES` 决定内置线装什么；DB 行只是
   镜像 + 版本快照（`builtin_key` 非空 → 只读，API 层统一 403）。
2. **运行时只认版本快照**：`resolve_conversation_agent` 返回的装配信息来自
   `ai_agent_versions.snapshot`，不读 `ai_agents` 当前行的可编辑字段；`content_hash`
   因此可作为会话头 / 审计的复现标识。
3. **能力只减不增**：本模块只负责"取声明"，收窄由 `agent_profiles.narrow_*` 完成，
   写动作仍由 `ToolGateway` 把关。
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AiAgent, AiAgentVersion
from services.ai_runtime.agent_profiles import (
    BUILTIN_AGENT_PROFILES,
    DEFAULT_AGENT_KEY,
    DEFAULT_PROFILE_KEY,
    AgentProfile,
    get_agent_profile,
    is_known_agent_key,
    list_builtin_agent_profiles,
)

#: 版本快照里参与 hash 的字段（顺序无关，取规范化 JSON）
_SNAPSHOT_FIELDS: tuple[str, ...] = (
    "agent_key",
    "slug",
    "profile_key",
    "display_name",
    "description",
    "category",
    "icon",
    "persona",
    "instructions",
    "domain_pack_key",
    "toolsets",
    "tool_keys",
    "allowed_tool_layers",
    "extra_allowed_tool_keys",
    "denied_tool_domain_prefixes",
    "denied_tool_keys",
    "denied_tool_key_patterns",
    "skill_keys",
    "allow_subagents",
    "subagent_keys",
    "model_profile",
    "max_steps",
    "temperature",
)

_MISSING = object()


class AgentError(RuntimeError):
    """Agent 平面业务错误基类（API 层转换成 400/403）。"""


class AgentNotFoundError(AgentError):
    """未知 Agent（含 DELETE/删除后残留绑定）。API → 400。"""


class AgentForbiddenError(AgentError):
    """可见范围 / 归属不允许（越权）。API → 403。"""


class AgentNotPublishedError(AgentError):
    """Agent 还没有已发布版本，不能绑定会话。API → 400。"""


class AgentNotEditableError(AgentError):
    """平台内置 Agent 只读（修改路径是"复制为我的"）。API → 403。"""


# ──────────────────────────────────────────────────────────────────────────────
# 快照与 hash（装配复现的唯一事实源）
# ──────────────────────────────────────────────────────────────────────────────


def agent_snapshot(profile: Any) -> dict[str, Any]:
    """把 profile 归一成可 hash 的装配快照（键排序、稳定序列化）。

    `skill_keys` 在快照里保持 DB 语义：`None` = 全量、`[]` = 不给、非空 = 白名单。
    `AgentProfile` 用 `skill_scope_all` 承载全量语义（原因见 `agent_profiles` 注释），
    这里负责翻译回快照/DB 口径。
    """

    skill_keys = getattr(profile, "skill_keys", None) or []
    skill_scope_all = getattr(profile, "skill_scope_all", None)
    if isinstance(skill_scope_all, bool):
        declared_skill_keys: list[str] | None = (
            None
            if skill_scope_all
            else [str(key).strip() for key in skill_keys if str(key or "").strip()]
        )
    else:
        # 历史 / 鸭子类型 profile：`skill_keys is None` 即全量
        declared_skill_keys = (
            None
            if skill_keys is None
            else [str(key).strip() for key in skill_keys if str(key or "").strip()]
        )

    tool_keys = getattr(profile, "tool_keys", None)
    allowed_layers = getattr(profile, "allowed_tool_layers", None)
    temperature = getattr(profile, "temperature", None)

    def _list(name: str) -> list[str]:
        return [str(item) for item in (getattr(profile, name, None) or [])]

    snapshot: dict[str, Any] = {
        "agent_key": str(getattr(profile, "agent_key", "") or ""),
        "slug": str(getattr(profile, "slug", "") or ""),
        "profile_key": str(getattr(profile, "profile_key", "") or DEFAULT_PROFILE_KEY),
        "display_name": str(
            getattr(profile, "display_name", "")
            or getattr(profile, "name", "")
            or ""
        ),
        "description": str(
            getattr(profile, "description", "")
            or getattr(profile, "summary", "")
            or ""
        ),
        "category": str(getattr(profile, "category", "") or ""),
        "icon": str(getattr(profile, "icon", "") or ""),
        "persona": str(getattr(profile, "persona", "") or ""),
        "instructions": str(getattr(profile, "instructions", "") or ""),
        "domain_pack_key": str(
            getattr(profile, "domain_pack_key", "")
            or getattr(profile, "domain_prompt_key", "")
            or ""
        ),
        "toolsets": _list("toolsets"),
        "tool_keys": None if tool_keys is None else [str(key) for key in tool_keys],
        "allowed_tool_layers": (
            None if allowed_layers is None else [str(layer) for layer in allowed_layers]
        ),
        "extra_allowed_tool_keys": _list("extra_allowed_tool_keys"),
        "denied_tool_domain_prefixes": _list("denied_tool_domain_prefixes"),
        "denied_tool_keys": _list("denied_tool_keys"),
        "denied_tool_key_patterns": _list("denied_tool_key_patterns"),
        "skill_keys": declared_skill_keys,
        "allow_subagents": bool(getattr(profile, "allow_subagents", False)),
        "subagent_keys": _list("subagent_keys"),
        "model_profile": str(getattr(profile, "model_profile", "") or "default"),
        "max_steps": int(getattr(profile, "max_steps", 12) or 12),
        "temperature": (
            float(temperature) if isinstance(temperature, (int, float)) else None
        ),
    }
    return snapshot


def agent_content_hash(snapshot: Mapping[str, Any]) -> str:
    """装配快照的规范化 hash（`sha256:<hex>`，与会话头 / 审计共用的复现标识）。"""

    canonical = json.dumps(
        dict(snapshot), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def profile_from_snapshot(
    snapshot: Mapping[str, Any] | None, fallback: AgentProfile
) -> AgentProfile:
    """把版本快照还原成 `AgentProfile`（运行时装配入口）。

    快照字段与 `AgentProfile` 同名字段；`skill_keys=None` 翻译成 `skill_scope_all=True`。
    还原失败（脏数据 / 字段演进）时回落代码 profile，不因为一条坏版本让整轮装配失败。
    """

    if not isinstance(snapshot, Mapping) or not snapshot:
        return fallback
    try:
        base = fallback.model_dump()
        for field in _SNAPSHOT_FIELDS:
            if field in ("skill_keys", "domain_pack_key"):
                continue
            if field in snapshot:
                base[field] = snapshot[field]
        if "domain_pack_key" in snapshot:
            base["domain_pack_key"] = str(snapshot.get("domain_pack_key") or "")
        elif "domain_prompt_key" in snapshot:
            # 历史快照字段名兼容
            base["domain_pack_key"] = str(snapshot.get("domain_prompt_key") or "")
        if "skill_keys" in snapshot:
            declared = snapshot.get("skill_keys")
            base["skill_scope_all"] = declared is None
            base["skill_keys"] = (
                [] if declared is None else [str(key) for key in (declared or [])]
            )
        model_profile = str(base.get("model_profile") or "default")
        base["model_profile"] = model_profile
        return AgentProfile(**base)
    except Exception:  # noqa: BLE001 - 快照不兼容时回落代码事实源
        return fallback


@dataclass(frozen=True)
class ResolvedAgent:
    """一次运行使用的 agent 装配结果（快照 + 版本标识）。"""

    agent_key: str
    slug: str
    profile: AgentProfile
    snapshot: dict[str, Any]
    content_hash: str
    version_no: int | None = None
    agent_row_id: int | None = None
    version_row_id: int | None = None
    source: str = "code"  # code / db

    @property
    def domain_pack_key(self) -> str:
        return str(self.snapshot.get("domain_pack_key") or "")

    @property
    def persona(self) -> str:
        return str(self.snapshot.get("persona") or "")

    @property
    def instructions(self) -> str:
        return str(self.snapshot.get("instructions") or "")


def system_role_for(resolved: ResolvedAgent) -> str:
    """审计/提示词用的系统身份：`agent:<slug>@<version_hash 前 16 位>`。"""

    slug = str(resolved.slug or resolved.agent_key.split(":")[-1] or "agent").strip()
    short = resolved.content_hash.split(":", 1)[-1][:16]
    return f"agent:{slug}@{short}"


# ──────────────────────────────────────────────────────────────────────────────
# 内置线幂等镜像
# ──────────────────────────────────────────────────────────────────────────────


async def sync_builtin_agents(db: AsyncSession) -> dict[str, dict[str, Any]]:
    """把代码里的内置专家幂等镜像进 DB（agent 行 + 一条 published 版本）。

    返回 ``{agent_key: {"agent_id", "version_id", "version_no", "content_hash",
    "version_created"}}``。内容没变则不新增版本行（否则每次启动都堆版本行）。
    """

    summary: dict[str, dict[str, Any]] = {}
    now = datetime.now()
    for profile in BUILTIN_AGENT_PROFILES.values():
        agent_key = profile.agent_key or f"builtin:{profile.slug}"
        snapshot = agent_snapshot(profile)
        content_hash = agent_content_hash(snapshot)

        agent = (
            await db.execute(select(AiAgent).where(AiAgent.agent_key == agent_key))
        ).scalar_one_or_none()
        if agent is None:
            agent = AiAgent(
                agent_key=agent_key,
                slug=profile.slug or agent_key.split(":")[-1],
                name=profile.display_name or agent_key,
                icon=profile.icon,
                summary=profile.description,
                category=profile.category,
                persona=profile.persona,
                instructions=profile.instructions,
                domain_pack_key=profile.domain_pack_key or None,
                skill_keys=(
                    None
                    if profile.skill_scope_all
                    else list(profile.skill_keys or [])
                ),
                tool_keys=(
                    None if profile.tool_keys is None else list(profile.tool_keys)
                ),
                allowed_tool_layers=(
                    None
                    if profile.allowed_tool_layers is None
                    else list(profile.allowed_tool_layers)
                ),
                extra_allowed_tool_keys=list(profile.extra_allowed_tool_keys or []),
                denied_tool_domain_prefixes=list(
                    profile.denied_tool_domain_prefixes or []
                ),
                denied_tool_keys=list(profile.denied_tool_keys or []),
                denied_tool_key_patterns=list(profile.denied_tool_key_patterns or []),
                model_profile=profile.model_profile,
                temperature=profile.temperature,
                max_steps=profile.max_steps,
                allow_subagents=profile.allow_subagents,
                subagent_keys=list(profile.subagent_keys or []),
                visibility="builtin",
                builtin_key=profile.slug or agent_key.split(":")[-1],
                status="published",
                created_at=now,
                updated_at=now,
            )
            db.add(agent)
            await db.flush()
        else:
            # 内置行只读：这里只同步"代码事实"的展示与声明字段
            agent.slug = profile.slug or agent.slug
            agent.name = profile.display_name or agent.name
            agent.summary = profile.description or agent.summary
            agent.category = profile.category or agent.category
            agent.icon = profile.icon or agent.icon
            agent.persona = profile.persona
            agent.instructions = profile.instructions
            agent.domain_pack_key = profile.domain_pack_key or None
            agent.skill_keys = (
                None if profile.skill_scope_all else list(profile.skill_keys or [])
            )
            agent.tool_keys = (
                None if profile.tool_keys is None else list(profile.tool_keys)
            )
            agent.allowed_tool_layers = (
                None
                if profile.allowed_tool_layers is None
                else list(profile.allowed_tool_layers)
            )
            agent.extra_allowed_tool_keys = list(profile.extra_allowed_tool_keys or [])
            agent.denied_tool_domain_prefixes = list(
                profile.denied_tool_domain_prefixes or []
            )
            agent.denied_tool_keys = list(profile.denied_tool_keys or [])
            agent.denied_tool_key_patterns = list(profile.denied_tool_key_patterns or [])
            agent.model_profile = profile.model_profile
            agent.temperature = profile.temperature
            agent.max_steps = profile.max_steps
            agent.allow_subagents = profile.allow_subagents
            agent.subagent_keys = list(profile.subagent_keys or [])
            agent.visibility = "builtin"
            agent.builtin_key = profile.slug or agent.builtin_key
            agent.status = "published"
            agent.updated_at = now

        latest = (
            (
                await db.execute(
                    select(AiAgentVersion)
                    .where(AiAgentVersion.agent_id == int(agent.id))
                    .order_by(AiAgentVersion.version_no.desc())
                )
            )
            .scalars()
            .first()
        )
        version_created = False
        if latest is None or str(latest.content_hash) != content_hash:
            version_no = int(latest.version_no) + 1 if latest is not None else 1
            latest = AiAgentVersion(
                agent_id=int(agent.id),
                version_no=version_no,
                snapshot=snapshot,
                content_hash=content_hash,
                change_summary="平台内置 Agent 装配（代码事实源幂等镜像）",
                prompt_revision=str(snapshot.get("prompt_revision") or ""),
                status="published",
                published_at=now,
                created_at=now,
            )
            db.add(latest)
            await db.flush()
            version_created = True
        agent.published_version_id = int(latest.id)

        summary[agent_key] = {
            "agent_id": int(agent.id),
            "version_id": int(latest.id),
            "version_no": int(latest.version_no),
            "content_hash": content_hash,
            "version_created": version_created,
        }
    await db.flush()
    return summary


# ──────────────────────────────────────────────────────────────────────────────
# 运行时解析（会话绑定 → 已发布快照）
# ──────────────────────────────────────────────────────────────────────────────


async def resolve_agent(
    db: AsyncSession,
    *,
    agent_key: Any = None,
    snapshot_override: Mapping[str, Any] | None = None,
) -> ResolvedAgent:
    """解析本次运行的 agent：优先 DB 已发布版本快照，回落代码内置 profile。

    `agent_key` 缺省/未知 → 默认线（`data_governance`），与 `resolve_agent_profile` 同口径。
    镜像表不可用时（例如尚未迁移）**不报错**，直接走代码 profile——运行时不该因为
    "镜像还没建好"而无法开聊。
    """

    normalized = str(agent_key or "").strip() or DEFAULT_AGENT_KEY
    # 内置别名（`data_governance` / `data-governance` …）统一成公开键后再查镜像
    if is_known_agent_key(normalized):
        normalized = get_agent_profile(normalized).agent_key
    fallback_profile = get_agent_profile(normalized)
    if not is_known_agent_key(normalized) and not normalized.startswith("user:"):
        # 未知键：显式回落默认线（不静默给别的专家）
        normalized = fallback_profile.agent_key or DEFAULT_AGENT_KEY
        fallback_profile = get_agent_profile(normalized)
    fallback_snapshot = agent_snapshot(fallback_profile)
    resolved = ResolvedAgent(
        agent_key=normalized,
        slug=str(fallback_snapshot.get("slug") or ""),
        profile=fallback_profile,
        snapshot=fallback_snapshot,
        content_hash=agent_content_hash(fallback_snapshot),
        source="code",
    )
    if isinstance(snapshot_override, Mapping) and snapshot_override:
        overlay = dict(snapshot_override)
        return ResolvedAgent(
            agent_key=normalized,
            slug=str(overlay.get("slug") or fallback_snapshot.get("slug") or ""),
            profile=profile_from_snapshot(overlay, fallback_profile),
            snapshot=overlay,
            content_hash=agent_content_hash(overlay),
            source="snapshot",
        )
    try:
        agent = (
            await db.execute(select(AiAgent).where(AiAgent.agent_key == normalized))
        ).scalar_one_or_none()
        if agent is None or not agent.published_version_id:
            return resolved
        version = (
            await db.execute(
                select(AiAgentVersion).where(
                    AiAgentVersion.id == int(agent.published_version_id)
                )
            )
        ).scalar_one_or_none()
        if version is None or not isinstance(version.snapshot, Mapping) or not version.snapshot:
            return resolved
        snapshot = dict(version.snapshot)
        return ResolvedAgent(
            agent_key=normalized,
            slug=str(snapshot.get("slug") or agent.slug or ""),
            # 装配声明以**版本快照**为准（可复现），代码 profile 只作字段回落
            profile=profile_from_snapshot(snapshot, fallback_profile),
            snapshot=snapshot,
            content_hash=str(version.content_hash or agent_content_hash(snapshot)),
            version_no=int(version.version_no or 0) or None,
            agent_row_id=int(agent.id),
            version_row_id=int(version.id),
            source="db",
        )
    except Exception:  # noqa: BLE001 - 镜像表不可用（未迁移/连接异常）时走代码 profile
        return resolved


async def resolve_conversation_agent(
    db: AsyncSession,
    conversation_or_entry: Any = None,
    agent_key: Any = None,
) -> ResolvedAgent | None:
    """解析会话绑定的 Agent（`context_assembly` 的集成入口）。

    返回 ``None`` = **未绑定 / 绑定已失效**，调用方按现状默认线继续（零回退）。
    优先级：显式 `agent_key` 参数 → 会话行 `agent_key` 字段。

    - 内置键：DB 有镜像则用已发布快照，否则用代码 profile（两者装配一致）；
    - 用户自建键：只认 DB 已发布版本；Agent 被删 / 未发布 → 返回 ``None``（走默认线）。
    """

    bound_key = str(agent_key or "").strip()
    if not bound_key and conversation_or_entry is not None:
        bound_key = str(getattr(conversation_or_entry, "agent_key", "") or "").strip()
    if not bound_key:
        return None
    resolved = await resolve_agent(db, agent_key=bound_key)
    if resolved.source == "db":
        return resolved
    # 代码 profile 可用 = 内置线；否则说明是"未镜像/未发布/已删除的用户 Agent"
    if is_known_agent_key(bound_key):
        return resolved
    return None


# ──────────────────────────────────────────────────────────────────────────────
# 可见性 / 可用性校验（API 与运行时共用）
# ──────────────────────────────────────────────────────────────────────────────


def agent_visible_to_user(
    row: AiAgent,
    *,
    user_id: int | None,
    project_id: int | None = None,
) -> bool:
    """Agent 行是否对该用户可见（项目成员关系由 API 层 `verify_project_access` 保证）。"""

    if not user_id:
        return False
    if row.builtin_key:
        return True
    if row.owner_user_id is not None and int(row.owner_user_id) == int(user_id):
        return True
    visibility = str(row.visibility or "private").strip().lower()
    if visibility == "builtin":
        return True
    if visibility in {"project", "team", "org"}:
        if row.project_id is None:
            return False
        if project_id is None:
            return False
        return int(row.project_id) == int(project_id)
    return False


async def get_agent_row(db: AsyncSession, agent_id: int) -> AiAgent | None:
    return (
        await db.execute(select(AiAgent).where(AiAgent.id == int(agent_id)))
    ).scalar_one_or_none()


async def get_agent_row_by_key(db: AsyncSession, agent_key: str) -> AiAgent | None:
    key = str(agent_key or "").strip()
    if not key:
        return None
    return (
        await db.execute(select(AiAgent).where(AiAgent.agent_key == key))
    ).scalar_one_or_none()


async def ensure_agent_usable(
    db: AsyncSession,
    agent_key: Any,
    *,
    user_id: int | None,
    project_id: int | None = None,
) -> AiAgent | None:
    """校验 agent 可用于绑定会话；不可用时抛明确异常（未知 400 / 无权 403 / 未发布 400）。

    注意：`project` 可见线的**项目成员关系**由调用方先校验（API 层 `verify_project_access`）；
    本函数只判断"是否同一项目 + 归属/可见范围"，不重复做成员鉴权。
    """

    raw_key = str(agent_key or "").strip()
    if not raw_key:
        raise AgentNotFoundError("agent_key 不能为空")
    if is_known_agent_key(raw_key):
        # 内置线以代码为准：镜像行可能还没建（懒镜像），这不影响可用性
        return await get_agent_row_by_key(db, get_agent_profile(raw_key).agent_key)
    try:
        row = await get_agent_row_by_key(db, raw_key)
    except Exception:  # noqa: BLE001 - 镜像表不可用（未迁移）时按"未知 Agent"报错
        raise AgentNotFoundError(f"未知的 Agent：{raw_key}") from None
    if row is None:
        raise AgentNotFoundError(f"未知的 Agent：{raw_key}")
    if not agent_visible_to_user(row, user_id=user_id, project_id=project_id):
        raise AgentForbiddenError(f"无权使用该 Agent：{raw_key}")
    if str(row.status or "").strip() not in {"published", "active"} or not row.published_version_id:
        raise AgentNotPublishedError(f"Agent 尚未发布，不能用于新会话：{raw_key}")
    return row


# ──────────────────────────────────────────────────────────────────────────────
# 用户自建 Agent：CRUD / 发布 / 版本
# ──────────────────────────────────────────────────────────────────────────────

#: 草稿行可编辑字段（PUT 允许改的集合）
DRAFT_EDITABLE_FIELDS: tuple[str, ...] = (
    "name",
    "icon",
    "summary",
    "category",
    "greeting",
    "suggested_questions",
    "persona",
    "instructions",
    "domain_pack_key",
    "skill_keys",
    "tool_keys",
    "allowed_tool_layers",
    "extra_allowed_tool_keys",
    "denied_tool_domain_prefixes",
    "denied_tool_keys",
    "denied_tool_key_patterns",
    "model_profile",
    "temperature",
    "max_steps",
    "allow_subagents",
    "subagent_keys",
    "memory_scope",
    "knowledge_scope",
    "visibility",
    "project_id",
)

#: 这些字段的 `None` 是**有效声明**（NULL = 全量 / 不设置），其余字段的 None 视为"没传"
_NULLABLE_DECLARATION_FIELDS = frozenset(
    {
        "skill_keys",
        "tool_keys",
        "allowed_tool_layers",
        "domain_pack_key",
        "temperature",
        "project_id",
    }
)

_VISIBILITY_SCOPES = {"private", "project"}


def _slugify(name: str, fallback: str) -> str:
    ascii_slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").strip().lower()).strip("-")
    if ascii_slug:
        return ascii_slug[:48]
    # 中文名没有 ascii 形态：用 agent_key 尾段兜底（保证 slug 稳定且可读）
    return str(fallback).split(":")[-1][:48] or "agent"


def _normalize_visibility(value: Any) -> str:
    visibility = str(value or "").strip().lower() or "private"
    return visibility if visibility in _VISIBILITY_SCOPES else "private"


def agent_row_snapshot(row: AiAgent) -> dict[str, Any]:
    """把 DB 行（草稿当前值）归一成与内置 profile 同形的装配快照。

    **声明语义必须原样保留**：`tool_keys is None` / `skill_keys is None` = 全量
    （内置线口径），显式列表 = 白名单。历史上曾把"全量"退化成 `[]`，导致 fork 内置
    专家后可用工具变成 0（见 `20260925_agent_scope_columns` 迁移注释）。
    """

    return {
        "agent_key": str(row.agent_key),
        "slug": str(row.slug or ""),
        "profile_key": f"custom_{row.id}",
        "display_name": str(row.name or ""),
        "description": str(row.summary or ""),
        "category": str(row.category or ""),
        "icon": str(row.icon or ""),
        "persona": str(row.persona or ""),
        "instructions": str(row.instructions or ""),
        "domain_pack_key": str(row.domain_pack_key or ""),
        "toolsets": [],
        "tool_keys": None if row.tool_keys is None else list(row.tool_keys or []),
        "allowed_tool_layers": (
            None if row.allowed_tool_layers is None else list(row.allowed_tool_layers or [])
        ),
        "extra_allowed_tool_keys": list(row.extra_allowed_tool_keys or []),
        "denied_tool_domain_prefixes": list(row.denied_tool_domain_prefixes or []),
        "denied_tool_keys": list(row.denied_tool_keys or []),
        "denied_tool_key_patterns": list(row.denied_tool_key_patterns or []),
        "skill_keys": None if row.skill_keys is None else list(row.skill_keys or []),
        "allow_subagents": bool(row.allow_subagents),
        "subagent_keys": list(row.subagent_keys or []),
        "model_profile": str(row.model_profile or "default"),
        "max_steps": int(row.max_steps or 12),
        "temperature": row.temperature,
    }


async def create_agent(
    db: AsyncSession,
    *,
    payload: Mapping[str, Any],
    owner_user_id: int,
    project_id: int | None = None,
) -> AiAgent:
    """新建草稿（`POST /ai/agents`）。用户自建 Agent 默认 `private`、无发布版本。"""

    name = str(payload.get("name") or "").strip()
    if not name:
        raise AgentError("Agent 名称不能为空")
    visibility = _normalize_visibility(payload.get("visibility"))
    scope_project = payload.get("project_id") or project_id
    if visibility == "project" and not scope_project:
        raise AgentError("可见范围为「项目」时必须指定 project_id")
    now = datetime.now()
    serial = uuid.uuid4().hex[:12]
    agent_key = f"user:{owner_user_id}:{serial}"

    def _declared_list(field: str) -> list[str] | None:
        """声明字段：缺省=用默认（NULL=全量 for tool/skill），显式 null=全量，[]=不给。"""

        if field not in payload:
            return None if field in {"tool_keys", "skill_keys", "allowed_tool_layers"} else []
        value = payload.get(field)
        if value is None:
            return None
        return [str(item) for item in value if str(item or "").strip()]

    row = AiAgent(
        agent_key=agent_key,
        slug=_slugify(name, agent_key),
        name=name,
        icon=str(payload.get("icon") or ""),
        summary=str(payload.get("summary") or ""),
        category=str(payload.get("category") or ""),
        greeting=str(payload.get("greeting") or ""),
        suggested_questions=[str(item) for item in (payload.get("suggested_questions") or [])],
        persona=str(payload.get("persona") or ""),
        instructions=str(payload.get("instructions") or ""),
        domain_pack_key=(
            str(payload.get("domain_pack_key") or "").strip() or None
        ),
        skill_keys=_declared_list("skill_keys"),
        tool_keys=_declared_list("tool_keys"),
        allowed_tool_layers=_declared_list("allowed_tool_layers"),
        extra_allowed_tool_keys=_declared_list("extra_allowed_tool_keys") or [],
        denied_tool_domain_prefixes=_declared_list("denied_tool_domain_prefixes") or [],
        denied_tool_keys=_declared_list("denied_tool_keys") or [],
        denied_tool_key_patterns=_declared_list("denied_tool_key_patterns") or [],
        model_profile=str(payload.get("model_profile") or "default"),
        temperature=payload.get("temperature"),
        max_steps=int(payload.get("max_steps") or 12),
        allow_subagents=bool(payload.get("allow_subagents", False)),
        subagent_keys=[str(item) for item in (payload.get("subagent_keys") or [])],
        memory_scope=[str(item) for item in (payload.get("memory_scope") or [])],
        knowledge_scope=[str(item) for item in (payload.get("knowledge_scope") or [])],
        visibility=visibility,
        builtin_key=None,
        owner_user_id=owner_user_id,
        project_id=int(scope_project) if scope_project else None,
        status="draft",
        created_by=owner_user_id,
        updated_by=owner_user_id,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    return row


async def update_agent_draft(
    db: AsyncSession,
    *,
    row: AiAgent,
    payload: Mapping[str, Any],
    actor_user_id: int,
) -> AiAgent:
    """只改草稿字段（内置行抛 `AgentNotEditableError`，API 层转 403）。

    `payload` 应来自 `model_dump(exclude_unset=True)`：未传的字段不覆盖；
    声明字段显式传 `null` = 改成"全量"。
    """

    if row.builtin_key:
        raise AgentNotEditableError("平台内置 Agent 只读，请先「复制为我的」再修改")
    for field, value in payload.items():
        if field not in DRAFT_EDITABLE_FIELDS:
            continue
        if value is None and field not in _NULLABLE_DECLARATION_FIELDS:
            continue
        if field == "visibility" and value is not None:
            value = _normalize_visibility(value)
        if field == "project_id" and value is not None:
            value = int(value)
        setattr(row, field, value)
    if row.visibility not in _VISIBILITY_SCOPES:
        row.visibility = "private"
    if row.visibility == "project" and not row.project_id:
        raise AgentError("可见范围为「项目」时必须指定 project_id")
    if row.published_version_id:
        # 草稿已偏离已发布快照：标回 draft（运行时仍用 last published 快照，不影响已有会话）
        row.status = "draft"
    row.updated_by = actor_user_id
    row.updated_at = datetime.now()
    await db.flush()
    return row


async def publish_agent(
    db: AsyncSession,
    *,
    row: AiAgent,
    actor_user_id: int,
    change_summary: str = "",
) -> AiAgentVersion:
    """把草稿当前值固化成新版本并发布（`published_version_id` 指向它）。

    内容没变时**不新增空版本**（避免"点了下发布"把版本历史灌满）。
    """

    if row.builtin_key:
        raise AgentNotEditableError("平台内置 Agent 的版本由代码事实源镜像，不接受手工发布")
    snapshot = agent_row_snapshot(row)
    content_hash = agent_content_hash(snapshot)
    latest = (
        (
            await db.execute(
                select(AiAgentVersion)
                .where(AiAgentVersion.agent_id == int(row.id))
                .order_by(AiAgentVersion.version_no.desc())
            )
        )
        .scalars()
        .first()
    )
    if (
        latest is not None
        and str(latest.content_hash) == content_hash
        and str(latest.status) == "published"
    ):
        row.published_version_id = int(latest.id)
        row.status = "published"
        row.updated_at = datetime.now()
        await db.flush()
        return latest
    now = datetime.now()
    version = AiAgentVersion(
        agent_id=int(row.id),
        version_no=int(latest.version_no) + 1 if latest is not None else 1,
        snapshot=snapshot,
        content_hash=content_hash,
        change_summary=str(change_summary or ""),
        status="published",
        published_at=now,
        published_by=actor_user_id,
        created_at=now,
    )
    db.add(version)
    await db.flush()
    row.published_version_id = int(version.id)
    row.status = "published"
    row.updated_by = actor_user_id
    row.updated_at = now
    await db.flush()
    return version


async def list_agent_versions(db: AsyncSession, *, agent_id: int) -> list[AiAgentVersion]:
    return list(
        (
            await db.execute(
                select(AiAgentVersion)
                .where(AiAgentVersion.agent_id == int(agent_id))
                .order_by(AiAgentVersion.version_no.desc())
            )
        )
        .scalars()
        .all()
    )


async def delete_agent(db: AsyncSession, *, row: AiAgent) -> None:
    """删除用户自建 Agent（版本行由 FK CASCADE 清理）；内置行禁止。"""

    if row.builtin_key:
        raise AgentNotEditableError("平台内置 Agent 不可删除")
    await db.delete(row)
    await db.flush()


async def list_agents_for_user(
    db: AsyncSession,
    *,
    user_id: int,
    project_id: int | None = None,
    scope: str = "mine",
    keyword: str = "",
) -> list[AiAgent]:
    """按可见范围列出**用户自建** Agent（内置线由代码清单单独给）。"""

    normalized_scope = str(scope or "mine").strip().lower()
    if normalized_scope not in {"mine", "project", "all"}:
        return []
    stmt = select(AiAgent).where(AiAgent.builtin_key.is_(None))
    if normalized_scope == "project" and project_id:
        stmt = stmt.where(
            (AiAgent.owner_user_id == user_id)
            | ((AiAgent.visibility == "project") & (AiAgent.project_id == project_id))
        )
    elif normalized_scope == "all":
        if project_id:
            stmt = stmt.where(
                (AiAgent.owner_user_id == user_id)
                | (
                    (AiAgent.visibility == "project")
                    & (AiAgent.project_id == project_id)
                )
            )
        else:
            stmt = stmt.where(AiAgent.owner_user_id == user_id)
    else:
        stmt = stmt.where(AiAgent.owner_user_id == user_id)
    rows = list(
        (await db.execute(stmt.order_by(AiAgent.updated_at.desc(), AiAgent.id.desc())))
        .scalars()
        .all()
    )
    spaced = str(keyword or "").strip().lower()
    if spaced:
        rows = [
            row
            for row in rows
            if spaced
            in f"{row.name or ''} {row.summary or ''} {row.category or ''} {row.slug or ''}".lower()
        ]
    return rows


# ──────────────────────────────────────────────────────────────────────────────
# API 序列化（前端契约：`tool_keys/skill_keys` 全量输出 `null`）
# ──────────────────────────────────────────────────────────────────────────────


def agent_payload(row: AiAgent | None = None, *, profile: AgentProfile | None = None) -> dict[str, Any]:
    """把 Agent 行（或代码内置 profile）转成 `/api/v1/ai/agents` 的响应形状。"""

    if row is None and profile is None:
        raise AgentError("agent_payload 需要 row 或 profile")
    if row is None:
        assert profile is not None
        snapshot = agent_snapshot(profile)
        return {
            "id": None,
            "agent_key": snapshot["agent_key"],
            "slug": snapshot["slug"],
            "name": snapshot["display_name"],
            "icon": snapshot["icon"],
            "summary": snapshot["description"],
            "category": snapshot["category"],
            "greeting": "",
            "suggested_questions": [],
            "persona": snapshot["persona"],
            "instructions": snapshot["instructions"],
            "domain_pack_key": snapshot["domain_pack_key"] or None,
            "skill_keys": snapshot["skill_keys"],
            "tool_keys": snapshot["tool_keys"],
            "allowed_tool_layers": snapshot["allowed_tool_layers"],
            "extra_allowed_tool_keys": snapshot["extra_allowed_tool_keys"],
            "denied_tool_domain_prefixes": snapshot["denied_tool_domain_prefixes"],
            "denied_tool_keys": snapshot["denied_tool_keys"],
            "denied_tool_key_patterns": snapshot["denied_tool_key_patterns"],
            "model_profile": snapshot["model_profile"],
            "temperature": snapshot["temperature"],
            "max_steps": snapshot["max_steps"],
            "allow_subagents": snapshot["allow_subagents"],
            "subagent_keys": snapshot["subagent_keys"],
            "memory_scope": [],
            "knowledge_scope": [],
            "visibility": "builtin",
            "builtin_key": snapshot["slug"] or None,
            "owner_user_id": None,
            "project_id": None,
            "status": "published",
            "published_version_id": None,
            "published_content_hash": None,
            "is_builtin": True,
            "can_edit": False,
            "created_at": None,
            "updated_at": None,
        }
    return {
        "id": int(row.id),
        "agent_key": str(row.agent_key),
        "slug": str(row.slug or ""),
        "name": str(row.name or ""),
        "icon": str(row.icon or ""),
        "summary": str(row.summary or ""),
        "category": str(row.category or ""),
        "greeting": str(row.greeting or ""),
        "suggested_questions": list(row.suggested_questions or []),
        "persona": str(row.persona or ""),
        "instructions": str(row.instructions or ""),
        "domain_pack_key": row.domain_pack_key or None,
        "skill_keys": None if row.skill_keys is None else list(row.skill_keys or []),
        "tool_keys": None if row.tool_keys is None else list(row.tool_keys or []),
        "allowed_tool_layers": (
            None
            if row.allowed_tool_layers is None
            else list(row.allowed_tool_layers or [])
        ),
        "extra_allowed_tool_keys": list(row.extra_allowed_tool_keys or []),
        "denied_tool_domain_prefixes": list(row.denied_tool_domain_prefixes or []),
        "denied_tool_keys": list(row.denied_tool_keys or []),
        "denied_tool_key_patterns": list(row.denied_tool_key_patterns or []),
        "model_profile": str(row.model_profile or "default"),
        "temperature": row.temperature,
        "max_steps": int(row.max_steps or 12),
        "allow_subagents": bool(row.allow_subagents),
        "subagent_keys": list(row.subagent_keys or []),
        "memory_scope": list(row.memory_scope or []),
        "knowledge_scope": list(row.knowledge_scope or []),
        "visibility": str(row.visibility or "private"),
        "builtin_key": row.builtin_key,
        "owner_user_id": row.owner_user_id,
        "project_id": row.project_id,
        "status": str(row.status or "draft"),
        "published_version_id": row.published_version_id,
        "published_content_hash": None,
        "is_builtin": bool(row.builtin_key),
        "can_edit": not bool(row.builtin_key),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def agent_version_payload(version: AiAgentVersion) -> dict[str, Any]:
    return {
        "id": int(version.id),
        "agent_id": int(version.agent_id),
        "version_no": int(version.version_no or 0),
        "content_hash": str(version.content_hash or ""),
        "change_summary": str(version.change_summary or ""),
        "status": str(version.status or "published"),
        "prompt_revision": str(version.prompt_revision or ""),
        "skill_revision": str(version.skill_revision or ""),
        "tool_revision": str(version.tool_revision or ""),
        "published_at": version.published_at,
        "created_at": version.created_at,
        "snapshot": dict(version.snapshot or {}),
    }


__all__ = [
    "DRAFT_EDITABLE_FIELDS",
    "AgentError",
    "AgentForbiddenError",
    "AgentNotEditableError",
    "AgentNotFoundError",
    "AgentNotPublishedError",
    "ResolvedAgent",
    "agent_content_hash",
    "agent_payload",
    "agent_row_snapshot",
    "agent_snapshot",
    "agent_version_payload",
    "agent_visible_to_user",
    "create_agent",
    "delete_agent",
    "ensure_agent_usable",
    "get_agent_row",
    "get_agent_row_by_key",
    "list_agent_versions",
    "list_agents_for_user",
    "list_builtin_agent_profiles",
    "profile_from_snapshot",
    "publish_agent",
    "resolve_agent",
    "resolve_conversation_agent",
    "sync_builtin_agents",
    "system_role_for",
    "update_agent_draft",
]
