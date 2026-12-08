"""平台级自由文本话术（数据，不含执行逻辑）。

本模块只承载「会话标题的确定性兜底」：LLM 标题不可用时，按模块/路由/工具关键词
映射到中文分类标签。

**已退役（2026-09-16）**：这里曾有「下游治理意图关键词 → 推导需要哪些完成门禁工具」
的一整套常量（`NEGATIVE_DOWNSTREAM_MARKERS` / `*_MARKERS` /
`DERIVED_COMPLETION_MARKERS_BY_DOMAIN` / `DOWNSTREAM_COMPLETION_TOOL_BY_DOMAIN`）。
运行时的「事后完成门禁 + 补齐回收」已按用户拍板整体退役：Harness 不再用关键词判断
用户意图、也不再在轮次结束后判定业务产物是否完成（见 docs/lessons/bugs.md
「远端修复：移除 harness 事后完成门禁」条目）。业务语义与门禁的权威来源是各 Skill
的 `when_to_use` / `entry_actions` 契约与**工具级校验**，不是这里的关键词。

标题兜底话术修改只改这里，不要散落回核心执行代码。
"""

from __future__ import annotations

# 会话标题模块分类：按上下文（模块/路由/工具）关键词 → 中文分类标签，
# 顺序即优先级；仅作 LLM 标题不可用时的确定性兜底
TITLE_MODULE_CLASSIFICATION_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("知识提取", ("knowledge", "建模知识", "evidence")),
    ("建模报告", ("report", "建模报告", "modeling_report")),
    ("数据接入", ("data_access", "datasource", "source_structure", "schema", "upload", "数据源", "结构识别")),
    ("问数语义", ("analytics_semantic", "问数", "smartqa")),
    ("问答验证", ("question", "validation", "问答验证", "业务问题")),
    ("映射规则", ("mapping", "映射规则", "field_mapping", "data_mapping")),
    ("数据同步", ("sync", "publish", "release", "数据同步")),
    ("本体建模", ("project_workbench",)),
    ("本体建模", ("ontology", "modeling", "本体", "建模")),
)
TITLE_FALLBACK_LABEL = "AI工作台"


def contains_any(text: str, markers: tuple[str, ...]) -> bool:
    """规范化文本是否命中任一关键词（标题兜底判断，不参与 Skill 路由）。"""
    return any(marker in text for marker in markers)
