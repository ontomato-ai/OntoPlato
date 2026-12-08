"""Agent 平面：内置专家 profile、按会话绑定解析、以及能力收窄（只减不增）。

口径来源 `docs/ai-harness-redesign/2026-11-02-通用Agent平台改造与评测方案.md` §5
（2026-11-02 用户拍板反转 2026-09-25「撤回 Agent 平面」的决定）：

- §5 安全边界：**生效能力 = agent 声明 ∩ 用户权限 ∩ 项目边界**，只能收窄、不能放大；
  提示词里的任何"提权/跳过"表述不产生授权效果，写动作仍由 `ToolGateway` 把关。
- 未绑定 Agent 的会话（`conversations.agent_key IS NULL`）行为与现状**零回退**：
  默认线 `data_governance` 的 `profile_key` 必须保持 `data_governance`
  （它参与 `checkpoint_ns = {profile_key}:harness_unified_v2`，改了会断历史会话续接）。

实现约定（与 `context_assembly` 的接口）：

- `resolve_agent_profile(entry, agent_key=...)`：纯函数，未知/缺省键**回落默认线**；
- `narrow_skill_keys_for_agent(skill_keys, profile)` / `narrow_tool_keys_for_agent(tool_keys, profile)`
  ：纯函数，只做减法（返回值 ⊆ 入参），全量声明（NULL）时原样返回；
- 数据库版本快照解析在 `services/ai_runtime/agent_registry.py`。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from pydantic import BaseModel, ConfigDict, Field

from services.ai_runtime.contracts import EntryEvent

#: 默认线 `profile_key`（参与 checkpoint_ns，**不得改动**）
DEFAULT_PROFILE_KEY = "data_governance"

#: 默认 agent 的公开键（会话绑定 / API 展示用）。`data_governance` 等历史写法是它的别名。
DEFAULT_AGENT_KEY = "builtin:data-governance"

#: 默认 agent 键别名（历史 profile_key / 早期 agent 键都按默认线处理）
_AGENT_KEY_ALIASES: dict[str, str] = {
    "": DEFAULT_AGENT_KEY,
    "default": DEFAULT_AGENT_KEY,
    "data_governance": DEFAULT_AGENT_KEY,
    "data-governance": DEFAULT_AGENT_KEY,
    "builtin:data_governance": DEFAULT_AGENT_KEY,
    "builtin:data-governance": DEFAULT_AGENT_KEY,
}

#: 「本体线」能力域的判定前缀（方案 §5 / 历史 §6.5.1：既有 `capability_domain` 的本体族）
_ONTOLOGY_DOMAIN_PREFIX = "ontology"

#: 本体 / 映射 / 问数语义专用工具里**不在** `ontology_*` 域内的那几个。
#: 通用线（非本体 Agent）必须显式排除它们，否则会出现"不显示本体工具、但映射编译还能跑"的口子。
_ONTOLOGY_LINE_EXTRA_TOOL_KEYS: tuple[str, ...] = (
    "persist_ontology_evidence_analysis",
    "batch_compile_field_mappings",
    "batch_compile_mapping_rules",
    "generate_mapping_rule_canvas",
    "save_ontology_field_mappings",
    "generate_passthrough_jsonrule",
    "apply_passthrough_semantic_enrichment",
    "resolve_relationship_candidate_reviews",
    "apply_analytics_semantic_operations",
    "save_business_questions",
)


class AgentProfile(BaseModel):
    """一个「专家 Agent」的装配声明（运行时视图，与 `ai_agent_versions.snapshot` 同形）。

    字段语义（实现时不得放宽）：

    - `profile_key`：运行时身份（checkpoint_ns / 审计 agent_role）；默认线必须保持
      `data_governance`，新专家各自独立（等于"另一个运行时命名空间"）。
    - `agent_key`：Agent 平面公开键（`builtin:*` / `user:*`），前端下拉 / 会话绑定 / 版本记录用它。
    - `persona` / `instructions`：渲染期叠加在「基座 + 领域包」之后（提示词不是授权来源）。
    - `domain_pack_key`：显式声明的领域包；空 = 按任务/Skill 由 `context_assembly` 判定（现状）。
    - `tool_keys`：`None` = 全量（不额外收窄，现状）；`[]` = 不给工具；非空 = 白名单。
    - `allowed_tool_layers`：只允许这些 `tool_layer`（evidence / draft / commit / utility）；
      `None` = 不限。
    - `denied_tool_domain_prefixes` / `denied_tool_keys` / `denied_tool_key_patterns`：硬排除。
    - `skill_keys` + `skill_scope_all`：技能声明。
      **为什么不用 `None` 表示全量**：`context_assembly._build_skill_pack` 里有
      `[*selected_keys, *profile.skill_keys]` 直接解引用，`None` 会让未绑定会话直接崩，
      而"未绑定会话零回退"是硬验收。所以这里 `skill_keys` 恒为 list，
      NULL（全量）语义由 `skill_scope_all=True` 承载；`declared_skill_keys` 给出与
      DB/快照一致的 `None=全量` 视图。
    """

    model_config = ConfigDict(protected_namespaces=())

    profile_key: str = DEFAULT_PROFILE_KEY
    agent_key: str = DEFAULT_AGENT_KEY
    #: 稳定 slug（`[a-z0-9][a-z0-9-]*`），用于审计标识 / 目录名
    slug: str = ""
    display_name: str = ""
    description: str = ""
    category: str = ""
    icon: str = ""
    persona: str = ""
    instructions: str = ""
    domain_pack_key: str = ""
    max_steps: int = 12
    toolsets: list[str] = Field(default_factory=list)
    tool_keys: list[str] | None = None
    allowed_tool_layers: list[str] | None = None
    extra_allowed_tool_keys: list[str] = Field(default_factory=list)
    denied_tool_domain_prefixes: list[str] = Field(default_factory=list)
    denied_tool_keys: list[str] = Field(default_factory=list)
    denied_tool_key_patterns: list[str] = Field(default_factory=list)
    skill_keys: list[str] = Field(default_factory=list)
    #: True = 全量（对应 DB `skill_keys IS NULL`）；False = 按 `skill_keys` 收窄（`[]` = 不给）
    skill_scope_all: bool = True
    allow_subagents: bool = False
    subagent_keys: list[str] = Field(default_factory=list)
    model_profile: str = "default"
    temperature: float | None = None

    @property
    def declared_skill_keys(self) -> list[str] | None:
        """与 DB/版本快照同形的技能声明视图（`None` = 全量）。"""

        if self.skill_scope_all:
            return None
        return [str(key) for key in self.skill_keys if str(key or "").strip()]

    @property
    def skill_scope(self) -> str:
        return "all" if self.skill_scope_all else "declared"

    @property
    def tool_scope(self) -> str:
        return "all" if self.tool_keys is None else "declared"


#: 内置专家（代码是内置线的事实源，DB 只是幂等镜像 + 版本快照）。
#: MVP 只有默认线 `data_governance`，装配与 2026-10 的现状**逐项一致**（零功能回退）。
BUILTIN_AGENT_PROFILES: dict[str, AgentProfile] = {
    "data_governance": AgentProfile(
        profile_key="data_governance",
        agent_key=DEFAULT_AGENT_KEY,
        slug="data-governance",
        display_name="数据治理专家",
        description=(
            "平台默认专家：数据接入、知识提取、本体对象/属性/关系、字段映射与同步发布引导。"
        ),
        category="数据治理",
        icon="ontology",
        max_steps=18,
        toolsets=[
            "basic_read",
            "data_access",
            "quality",
            "ontology",
            "mapping",
            "workspace",
        ],
        # 现状全量能力：不额外收窄工具与技能（零功能回退是本轮硬验收）
        tool_keys=None,
        allowed_tool_layers=None,
        skill_keys=[],
        skill_scope_all=True,
        allow_subagents=False,
        # 空 = 领域包仍按本次任务的 Skill / 入口判定（`ContextAssembly.resolve_domain_prompt_key`）
        domain_pack_key="",
        model_profile="reasoning",
    ),
}

_AGENT_KEY_INDEX: dict[str, AgentProfile] = {
    profile.agent_key: profile
    for profile in BUILTIN_AGENT_PROFILES.values()
    if profile.agent_key
}


def _normalize_agent_key(agent_key: Any) -> str:
    value = str(agent_key or "").strip()
    if not value:
        return ""
    return _AGENT_KEY_ALIASES.get(value, value)


def get_agent_profile(agent_key: Any) -> AgentProfile:
    """按公开 agent 键取 profile（未知键回落默认线，不静默给别的专家）。"""

    normalized = _normalize_agent_key(agent_key)
    profile = _AGENT_KEY_INDEX.get(normalized)
    if profile is None:
        profile = BUILTIN_AGENT_PROFILES[DEFAULT_PROFILE_KEY]
    return profile.model_copy(deep=True)


def is_known_agent_key(agent_key: Any) -> bool:
    """是否是已注册的内置 agent 键（写入侧校验用；不回落、不容错）。"""

    normalized = _normalize_agent_key(agent_key)
    return bool(normalized) and normalized in _AGENT_KEY_INDEX


def resolve_agent_profile(entry: EntryEvent, *, agent_key: Any = None) -> AgentProfile:
    """解析本次运行使用的 agent profile（**纯函数**，未知/缺省一律回落默认线）。

    `agent_key` 来自会话绑定 / 入口显式指定；缺省或未知回落默认线（`data_governance`），
    保证未绑定会话行为与现状一致。用户自建 Agent 的已发布版本快照由
    `agent_registry.resolve_conversation_agent` 解析（本函数只负责代码内置线）。

    `entry` 目前不参与判定（页面入口不改变 agent），保留形参以承载后续
    "入口推荐 agent"的口径，并保持既有调用点签名不变。
    """

    return get_agent_profile(agent_key if agent_key else DEFAULT_AGENT_KEY)


def list_builtin_agent_profiles() -> list[dict[str, Any]]:
    """内置专家清单（只读，供 `/api/v1/ai/agents?scope=builtin` 展示）。"""

    items: list[dict[str, Any]] = []
    for profile in BUILTIN_AGENT_PROFILES.values():
        items.append(
            {
                "agent_key": profile.agent_key,
                "profile_key": profile.profile_key,
                "slug": profile.slug,
                "display_name": profile.display_name,
                "name": profile.display_name,
                "description": profile.description,
                "summary": profile.description,
                "category": profile.category,
                "icon": profile.icon,
                "model_profile": profile.model_profile,
                "max_steps": profile.max_steps,
                "allow_subagents": profile.allow_subagents,
                "subagent_keys": list(profile.subagent_keys),
                "toolsets": list(profile.toolsets),
                # 声明面（真实生效仍要与用户权限求交）
                "skill_keys": profile.declared_skill_keys,
                "skill_scope": profile.skill_scope,
                "tool_keys": profile.tool_keys,
                "tool_scope": profile.tool_scope,
                "domain_pack_key": profile.domain_pack_key,
                "persona": profile.persona,
                "instructions": profile.instructions,
                "builtin": True,
                "is_builtin": True,
                "can_edit": False,
            }
        )
    return items


# ──────────────────────────────────────────────────────────────────────────────
# 能力收窄（纯函数，只减不增）
# ──────────────────────────────────────────────────────────────────────────────


def _tool_summaries_from_registry(tool_keys: Iterable[str]) -> dict[str, Mapping[str, Any]]:
    """从工具注册表取定义摘要（仅读取 `capability_domain` / `tool_layer` / `mutates_business_state`）。

    注册表不可用（例如纯单测环境）时返回空映射：此时**显式白名单 / 键名黑名单**仍然生效，
    但"按层 / 按域"这一类声明无法判定——调用方需要精确判定时请自行传 `definitions`。
    """

    keys = [str(key).strip() for key in tool_keys if str(key or "").strip()]
    if not keys:
        return {}
    try:
        from services.tools.registry import get_tool_registry

        registry = get_tool_registry()
        return {
            str(item.get("tool_key")): item
            for item in registry.get_tool_summaries(keys)
            if isinstance(item, Mapping) and item.get("tool_key")
        }
    except Exception:  # noqa: BLE001 - 注册表不可用时退化为"只按显式声明收窄"
        return {}


def is_ontology_line_tool(tool_key: str, definition: Mapping[str, Any] | None = None) -> bool:
    """该工具是否属于「本体线」（通用线隔离判据）。

    判据三层叠加：能力域前缀（`ontology_*`）→ 键名含 `ontology`（元数据缺口兜底）
    → 本体/映射/语义专用键清单。
    """

    key = str(tool_key or "").strip()
    if not key:
        return False
    domain = str((definition or {}).get("capability_domain") or "").strip().lower()
    if domain.startswith(_ONTOLOGY_DOMAIN_PREFIX):
        return True
    if _ONTOLOGY_DOMAIN_PREFIX in key.lower():
        return True
    return key in _ONTOLOGY_LINE_EXTRA_TOOL_KEYS


def narrow_tool_keys_for_agent(
    tool_keys: Iterable[str],
    profile: Any,
    definitions: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[str], list[str]]:
    """按 agent 声明收窄工具键，返回 ``(生效键, 被 agent 裁掉的键)``。

    **只做收窄**：入参已经是"用户权限内的 Harness 可见工具"，本函数不会引入任何新键
    （`kept ⊆ tool_keys`）。`definitions` 是 `tool_key → 工具定义/摘要`；省略时从工具注册表
    懒加载（只读 `capability_domain` / `tool_layer` / `mutates_business_state`）。
    """

    ordered = [str(key).strip() for key in tool_keys if str(key or "").strip()]
    # profile 允许是"鸭子类型"（测试替身 / DB 行视图）：一律 getattr 取字段，
    # 缺字段 = 不声明 = 不收窄（现状行为），避免新增 Agent 平面把既有装配路径打崩。
    declared_tool_keys = getattr(profile, "tool_keys", None)
    whitelist = (
        {str(key).strip() for key in declared_tool_keys if str(key or "").strip()}
        if declared_tool_keys is not None
        else None
    )
    declared_layers = getattr(profile, "allowed_tool_layers", None)
    allowed_layers = (
        {str(layer).strip().lower() for layer in declared_layers}
        if declared_layers is not None
        else None
    )
    extra_allowed = {
        str(key).strip() for key in (getattr(profile, "extra_allowed_tool_keys", None) or [])
    }
    denied_keys = {
        str(key).strip() for key in (getattr(profile, "denied_tool_keys", None) or [])
    }
    denied_prefixes = tuple(
        str(prefix).strip().lower()
        for prefix in (getattr(profile, "denied_tool_domain_prefixes", None) or [])
        if str(prefix or "").strip()
    )
    denied_patterns = tuple(
        str(pattern).strip().lower()
        for pattern in (getattr(profile, "denied_tool_key_patterns", None) or [])
        if str(pattern or "").strip()
    )

    definition_map: Mapping[str, Mapping[str, Any]] = (
        definitions if definitions is not None else _tool_summaries_from_registry(ordered)
    )

    kept: list[str] = []
    removed: list[str] = []
    for key in ordered:
        definition = definition_map.get(key) or {}
        if whitelist is not None and key not in whitelist:
            removed.append(key)
            continue
        if key in denied_keys:
            removed.append(key)
            continue
        domain = str(definition.get("capability_domain") or "").strip().lower()
        if denied_prefixes and domain and domain.startswith(denied_prefixes):
            removed.append(key)
            continue
        if denied_patterns and any(pattern in key.lower() for pattern in denied_patterns):
            removed.append(key)
            continue
        if allowed_layers is not None and key not in extra_allowed:
            layer = str(definition.get("tool_layer") or "").strip().lower()
            # 元数据缺失时**按保守方向判**：没有 layer 但会改业务状态的工具，一律不给通用线
            # （只有"没有 layer 且只读"才放过），避免工具包漏填 tool_layer 就成了写能力后门。
            if layer not in allowed_layers and (
                layer or bool(definition.get("mutates_business_state"))
            ):
                removed.append(key)
                continue
        kept.append(key)
    return kept, removed


def _normalize_skill_key(value: Any) -> str:
    """技能键归一（与运行时 `SkillPackage.skill_key` 同口径：`_` 与 `-` 视为同一键）。"""

    return str(value or "").strip().lower().replace("_", "-")


def _declared_skill_keys(profile: Any) -> list[str] | None:
    """读取 profile 的技能声明（`None` = 全量；list = 白名单，可为空）。"""

    scope_all = getattr(profile, "skill_scope_all", None)
    if isinstance(scope_all, bool):
        if scope_all:
            return None
        return [
            str(key).strip()
            for key in (getattr(profile, "skill_keys", None) or [])
            if str(key or "").strip()
        ]
    # 历史 / 鸭子类型 profile：`skill_keys` 直接承载声明（None = 全量）
    declared = getattr(profile, "skill_keys", None)
    if declared is None:
        return None
    return [str(key).strip() for key in declared if str(key or "").strip()]


def narrow_skill_keys_for_agent(skill_keys: Iterable[str], profile: Any) -> list[str]:
    """按 agent 声明过滤可见 Skill 键（保持入参顺序，`None` = 全量，只减不增）。"""

    ordered = [str(key).strip() for key in skill_keys if str(key or "").strip()]
    declared = _declared_skill_keys(profile)
    if declared is None:
        return ordered
    allowed = {_normalize_skill_key(key) for key in declared}
    return [key for key in ordered if _normalize_skill_key(key) in allowed]


def agent_skill_scope(profile: Any, available_keys: Iterable[str]) -> list[str]:
    """历史签名别名：`agent_skill_scope(profile, available_keys)`。

    等价于 ``narrow_skill_keys_for_agent(available_keys, profile)``，
    保留给按"profile 在前"参数顺序的既有调用点。
    """

    return narrow_skill_keys_for_agent(available_keys, profile)


__all__ = [
    "BUILTIN_AGENT_PROFILES",
    "DEFAULT_AGENT_KEY",
    "DEFAULT_PROFILE_KEY",
    "AgentProfile",
    "agent_skill_scope",
    "get_agent_profile",
    "is_known_agent_key",
    "is_ontology_line_tool",
    "list_builtin_agent_profiles",
    "narrow_skill_keys_for_agent",
    "narrow_tool_keys_for_agent",
    "resolve_agent_profile",
]
