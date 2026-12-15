"""工具安全分类 —— 每个 Tool 注册时声明 safety 类型。

对齐 hermes-agent ToolCallGuardrailConfig 的设计：
  IDEMPOTENT  — 幂等：重复调用结果相同（read/search/analyze）
  MUTATING     — 变异：每次调用改变状态（write/create）
  SENSITIVE    — 敏感：涉及密钥/权限（delete/publish/sync）
"""

from __future__ import annotations

from enum import Enum


class ToolSafety(Enum):
    IDEMPOTENT = "idempotent"
    MUTATING = "mutating"
    SENSITIVE = "sensitive"


# ── 内置工具安全分类表 ──────────────────────────────────────────

_BUILTIN_SAFETY_MAP: dict[str, ToolSafety] = {
    # ── 数据接入 ──
    "test_connection": ToolSafety.IDEMPOTENT,
    "parse_document_source": ToolSafety.IDEMPOTENT,
    "apply_datasource_operations": ToolSafety.MUTATING,
    "query_sync_status": ToolSafety.IDEMPOTENT,
    # ── 知识提取 ──
    "load_knowledge_extraction_input": ToolSafety.IDEMPOTENT,
    "save_knowledge_candidates": ToolSafety.MUTATING,
    "finalize_knowledge_extraction": ToolSafety.MUTATING,
    "read_knowledge": ToolSafety.IDEMPOTENT,
    # ── 本体建模 ──
    "fetch_schemas": ToolSafety.IDEMPOTENT,
    "preview_data": ToolSafety.IDEMPOTENT,
    "search_question_support_paths": ToolSafety.IDEMPOTENT,
    "check_ontology_field_coverage": ToolSafety.IDEMPOTENT,
    "validate_ontology_modeling_completion": ToolSafety.IDEMPOTENT,
    "assign_entities_to_domains": ToolSafety.MUTATING,
    "persist_ontology_modeling_report": ToolSafety.MUTATING,
    "commit_ontology_change_set": ToolSafety.MUTATING,
    "profile_data_quality": ToolSafety.IDEMPOTENT,
    "apply_quality_report_operations": ToolSafety.MUTATING,
    "inspect_mapping_context": ToolSafety.IDEMPOTENT,
    "apply_mapping_operations": ToolSafety.MUTATING,
    # ── 数据清洗 ──
    # ── 通用 ──
    "create_plan": ToolSafety.MUTATING,
    "update_plan_status": ToolSafety.MUTATING,
}


def get_tool_safety(tool_key: str) -> ToolSafety:
    """获取工具的安全分类，未注册默认 IDEMPOTENT。"""
    return _BUILTIN_SAFETY_MAP.get(tool_key, ToolSafety.IDEMPOTENT)


def is_mutating(tool_key: str) -> bool:
    return get_tool_safety(tool_key) in (ToolSafety.MUTATING, ToolSafety.SENSITIVE)


def is_sensitive(tool_key: str) -> bool:
    return get_tool_safety(tool_key) == ToolSafety.SENSITIVE
