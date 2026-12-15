"""统一 Tool Registry —— 合并 Tool 资产与治理索引。

Registry 负责全局治理、安全和权限门控。Skill 的 tool_policy 不能授予工具
权限；动态 Skill 激活只能从 Registry 已授权候选池中选择本轮可见工具。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.tools.assets import ToolAssetResolver


@dataclass
class ToolDefinition:
    """平台级工具定义。"""

    tool_key: str
    name: str
    category: str
    risk_level: str
    description: str
    operation_type: str = "read"
    availability_scope: str = "skill"
    suspends_run: bool = False
    may_interrupt: bool = False  # Mixed business tool: use native checkpoint only if its operation needs a decision.
    safety: str = "idempotent"
    # 语义（2026-09-17 明确）：``requires_confirmation`` 表达「**需要用户决策**」，
    # 不是「风险高」。风险等级只表达影响面与验证强度（高风险规则仍由平台自动编译 +
    # 定向样例试跑，不阻塞）。默认自主：Agent 结合上下文决策并执行；只有不可逆 /
    # 跨系统 / 需要业务判断而依据不足时才抛给用户（会话里 ask 或页面确认入口）。
    requires_confirmation: bool = False
    # 同一个工具里「混合读写」时按 op 细分的确认清单：请求的 op 命中这里就必须先取得
    # 用户确认（payload 带 ``user_confirmed=true``，由 Agent 在 ask 得到答复后回填）。
    confirmation_operations: List[str] = field(default_factory=list)
    enabled: bool = True
    skill_keys: List[str] = field(default_factory=list)
    contains_llm_call: bool = False
    governed_model_task: bool = False
    model_scene: str = ""
    governed_model_operations: List[str] = field(default_factory=list)
    governed_model_output_contract: str = ""
    replaced_by: List[str] = field(default_factory=list)
    enabled_for_harness: bool = True
    source_scope: str = ""
    tool_layer: str = "utility"
    capability_domain: str = ""
    langchain_compatible: bool = True
    input_schema: Dict[str, Any] = field(default_factory=dict)
    output_schema: Dict[str, Any] = field(default_factory=dict)
    asset_status: str = "missing"
    asset_path: str = ""
    mutates_business_state: bool = False
    business_refresh_events: List[str] = field(default_factory=list)
    required_connector_capabilities_any: List[str] = field(default_factory=list)

    def to_summary(self) -> Dict[str, Any]:
        return {
            "tool_key": self.tool_key,
            "name": self.name,
            "category": self.category,
            "risk_level": self.risk_level,
            "operation_type": self.operation_type,
            "availability_scope": self.availability_scope,
            "suspends_run": self.suspends_run,
            "may_interrupt": self.may_interrupt,
            "safety": self.safety,
            "requires_confirmation": self.requires_confirmation,
            "confirmation_operations": list(self.confirmation_operations),
            "enabled": self.enabled,
            "description": self.description,
            "skill_keys": self.skill_keys,
            "replaced_by": self.replaced_by,
            "contains_llm_call": self.contains_llm_call,
            "governed_model_task": self.governed_model_task,
            "model_scene": self.model_scene,
            "governed_model_operations": self.governed_model_operations,
            "governed_model_output_contract": self.governed_model_output_contract,
            "enabled_for_harness": self.enabled_for_harness,
            "source_scope": self.source_scope,
            "tool_layer": self.tool_layer,
            "capability_domain": self.capability_domain,
            "langchain_compatible": self.langchain_compatible,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "asset_status": self.asset_status,
            "asset_path": self.asset_path,
            "mutates_business_state": self.mutates_business_state,
            "business_refresh_events": self.business_refresh_events,
            "required_connector_capabilities_any": self.required_connector_capabilities_any,
        }


class ToolRegistry:
    """统一工具注册表。

    Tool runtime 候选池由全局治理、安全和权限策略生成。Skill 相关查询用于
    治理追溯、文档检查和测试契约。Harness 可在候选池内按已加载 Skill 的
    tool_policy 收敛可见集合，但 Skill 不能把未授权工具加入候选池。
    """

    def __init__(self, registry_path: Optional[Path] = None):
        if registry_path is None:
            project_root = Path(__file__).parent.parent.parent
            registry_path = project_root / "tools" / "_meta" / "tool_registry.json"
        self.registry_path = Path(registry_path)
        self.asset_resolver = ToolAssetResolver(self.registry_path.parent.parent)
        self._by_skill: Dict[str, List[str]] = {}
        self._by_module: Dict[str, List[str]] = {}
        self._by_category: Dict[str, List[str]] = {}
        self._tools: Dict[str, ToolDefinition] = {}
        self._loaded = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._tools = self.load_all()
        for tool in self._tools.values():
            for sk in tool.skill_keys:
                self._by_skill.setdefault(sk, []).append(tool.tool_key)
            self._by_module.setdefault(tool.category, []).append(tool.tool_key)
            self._by_category.setdefault(tool.category, []).append(tool.tool_key)
        self._loaded = True

    def load_all(self) -> Dict[str, ToolDefinition]:
        raw = json.loads(self.registry_path.read_text(encoding="utf-8")) if self.registry_path.exists() else {}
        registry_items = {
            str(item.get("tool_key") or "").strip(): item
            for item in raw.get("tools", [])
            if str(item.get("tool_key") or "").strip()
        }
        tool_keys = sorted(set(registry_items) | set(self.asset_resolver.list_tool_keys()))
        tools = {}
        for tool_key in tool_keys:
            item = registry_items.get(tool_key, {})
            asset = self.asset_resolver.resolve(tool_key)
            asset_metadata = dict(asset.metadata or {}) if asset is not None else {}
            merged = {**item, **asset_metadata}
            input_schema = (
                dict(asset.input_schema or {})
                if asset is not None and asset.input_schema
                else dict(merged.get("input_schema") or {})
            )
            output_schema = (
                dict(asset.output_schema or {})
                if asset is not None and asset.output_schema
                else dict(merged.get("output_schema") or {})
            )
            description = (
                asset.model_prompt
                if asset is not None and asset.model_prompt
                else str(merged.get("description") or "").strip()
            )
            tool = ToolDefinition(
                tool_key=tool_key,
                name=str(merged.get("name") or "").strip(),
                category=str(merged.get("category") or "").strip(),
                risk_level=str(merged.get("risk_level") or "low").strip(),
                operation_type=str(merged.get("operation_type") or "read").strip(),
                availability_scope=str(
                    merged.get("availability_scope") or "skill"
                ).strip(),
                suspends_run=bool(merged.get("suspends_run", False)),
                may_interrupt=bool(merged.get("may_interrupt", False)),
                safety=str(merged.get("safety") or "idempotent").strip(),
                requires_confirmation=bool(merged.get("requires_confirmation", False)),
                confirmation_operations=[
                    str(value).strip()
                    for value in (merged.get("confirmation_operations") or [])
                    if str(value).strip()
                ],
                description=description,
                enabled=bool(merged.get("enabled", True)),
                skill_keys=[str(s).strip() for s in (merged.get("skill_keys") or []) if str(s).strip()],
                contains_llm_call=bool(merged.get("contains_llm_call", False)),
                governed_model_task=bool(merged.get("governed_model_task", False)),
                model_scene=str(merged.get("model_scene") or "").strip(),
                governed_model_operations=[
                    str(value).strip()
                    for value in (merged.get("governed_model_operations") or [])
                    if str(value).strip()
                ],
                governed_model_output_contract=str(
                    merged.get("governed_model_output_contract") or ""
                ).strip(),
                replaced_by=[str(s).strip() for s in (merged.get("replaced_by") or []) if str(s).strip()],
                enabled_for_harness=bool(merged.get("enabled_for_harness", merged.get("enabled", True)))
                and bool(merged.get("langchain_compatible", True))
                and (
                    not bool(merged.get("contains_llm_call", False))
                    or (
                        bool(merged.get("governed_model_task", False))
                        and str(merged.get("model_scene") or "").strip() == "lightweight"
                        and not bool(merged.get("requires_confirmation", False))
                        and (
                            (
                                str(merged.get("operation_type") or "").strip()
                                in {"read", "analysis"}
                                and not bool(merged.get("mutates_business_state", False))
                            )
                            or (
                                bool(merged.get("governed_model_operations"))
                                and bool(
                                    str(
                                        merged.get("governed_model_output_contract")
                                        or ""
                                    ).strip()
                                )
                            )
                        )
                    )
                )
                and not bool(merged.get("replaced_by")),
                source_scope=str(merged.get("source_scope") or "").strip(),
                tool_layer=str(merged.get("tool_layer") or "").strip(),
                capability_domain=str(merged.get("capability_domain") or "").strip(),
                langchain_compatible=bool(merged.get("langchain_compatible", True)),
                input_schema=input_schema,
                output_schema=output_schema,
                asset_status="loaded" if asset is not None else "missing",
                asset_path=str(asset.root) if asset is not None else "",
                mutates_business_state=bool(merged.get("mutates_business_state", False)),
                business_refresh_events=[
                    str(s).strip()
                    for s in (merged.get("business_refresh_events") or [])
                    if str(s).strip()
                ],
                required_connector_capabilities_any=[
                    str(s).strip()
                    for s in (
                        merged.get("required_connector_capabilities_any") or []
                    )
                    if str(s).strip()
                ],
            )
            if tool.tool_key == "start_quality_run":
                from services.quality_execution.run_service import (
                    data_quality_assessment_enabled,
                )

                if not data_quality_assessment_enabled():
                    tool.enabled = False
                    tool.enabled_for_harness = False
            if tool.tool_key:
                tools[tool.tool_key] = tool
        return tools

    def get_active_tools(self) -> Dict[str, ToolDefinition]:
        self._ensure_loaded()
        return {k: v for k, v in self._tools.items() if v.enabled}

    # ── Skill 引用追溯（不参与运行时工具过滤） ────────────────

    def get_skill_tool_references(self, skill_key: str) -> List[ToolDefinition]:
        """读取某个 Skill 在治理元数据中引用过的工具。

        该方法用于审计、文档追溯和测试契约。Harness Agent 的安全候选工具
        必须先通过 get_runtime_tool_keys()/get_harness_tool_keys() 生成；当前
        Skill 只能影响推荐顺序，不能收窄本轮可见工具池。
        """
        self._ensure_loaded()
        tool_keys = self._by_skill.get(skill_key, [])
        return [
            self._tools[k]
            for k in tool_keys
            if k in self._tools
            and self._tools[k].enabled
            and self._tools[k].enabled_for_harness
            and (
                not self._tools[k].contains_llm_call
                or self._tools[k].governed_model_task
            )
            and self._tools[k].langchain_compatible
        ]

    def get_skill_tool_reference_keys(self, skill_key: str) -> List[str]:
        """获取某个 Skill 在治理元数据中引用过的工具 key 列表。"""
        self._ensure_loaded()
        return list(self._by_skill.get(skill_key, []))

    # ── 按模块过滤 ────────────────────────────────────────

    def by_module(self, module: str) -> List[ToolDefinition]:
        """按模块过滤工具列表。"""
        self._ensure_loaded()
        tool_keys = self._by_module.get(module, [])
        return [self._tools[k] for k in tool_keys if k in self._tools]

    # ── 权限过滤 ──────────────────────────────────────────

    def get_runtime_tool_keys(
        self,
        *,
        system_permissions: set[str],
        project_permissions: set[str],
        is_superuser: bool = False,
    ) -> List[str]:
        """应用全局运行时门控策略，生成 Harness Agent 可注入工具池。"""
        self._ensure_loaded()
        permitted: List[str] = []
        for tool_key, tool in self._tools.items():
            if not tool.enabled:
                continue
            if tool.asset_status != "loaded":
                continue
            if (
                not tool.enabled_for_harness
                or (tool.contains_llm_call and not tool.governed_model_task)
                or not tool.langchain_compatible
            ):
                continue
            if tool.risk_level in {"low", "medium"}:
                permitted.append(tool_key)
                continue
            if is_superuser:
                permitted.append(tool_key)
                continue
            if "system.setting.manage" in system_permissions:
                permitted.append(tool_key)
                continue
            if "project.tool.high_risk.execute" in project_permissions:
                permitted.append(tool_key)
                continue
            if (
                tool_key == "commit_api_source_draft"
                and "datasource.manage" in project_permissions
            ):
                permitted.append(tool_key)
        return sorted(permitted)

    def get_harness_tool_keys(
        self,
        *,
        system_permissions: set[str] | None = None,
        project_permissions: set[str] | None = None,
        is_superuser: bool = False,
    ) -> List[str]:
        """返回当前运行策略下可注入 Harness Agent 的平台工具。

        这里的过滤是全局安全/权限策略，不接受 Skill 参与授权；Skill 只在
        ContextAssembly 中提供 recommended_tool_keys 排序提示。
        """
        return self.get_runtime_tool_keys(
            system_permissions=set(system_permissions or set()),
            project_permissions=set(project_permissions or set()),
            is_superuser=is_superuser,
        )

    def get_tool_summaries(self, tool_keys: List[str]) -> List[Dict[str, Any]]:
        self._ensure_loaded()
        return [
            self._tools[tool_key].to_summary()
            for tool_key in tool_keys
            if tool_key in self._tools
        ]

    # ── 统计 ──────────────────────────────────────────────

    def skill_summary(self) -> Dict[str, int]:
        """每个 Skill 的工具数统计。"""
        self._ensure_loaded()
        return {k: len(v) for k, v in self._by_skill.items()}

    @property
    def total_count(self) -> int:
        self._ensure_loaded()
        return len(self._tools)


# ── 全局单例 ─────────────────────────────────────────────────

_registry_instance: Optional[ToolRegistry] = None


def get_tool_registry() -> ToolRegistry:
    """获取全局 ToolRegistry 单例。"""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = ToolRegistry()
    return _registry_instance


def reset_tool_registry() -> None:
    """重置全局单例（测试用）。"""
    global _registry_instance
    _registry_instance = None
