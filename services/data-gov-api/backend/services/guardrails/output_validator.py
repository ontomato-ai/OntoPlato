"""OutputValidator — Phase 4.2 Layer 3 (Post-execution)

工具输出 JSON Schema 验证器。
对齐 hermes-agent Guardrail 体系，对关键确定性工具输出进行 schema 校验。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, Optional

from .models import GuardrailResult

logger = logging.getLogger(__name__)

# 关键工具输出 schema 定义
_TOOL_OUTPUT_SCHEMAS: Dict[str, Dict[str, Any]] = {
    "upsert_ontology_entities": {
        "type": "object",
        "required": ["ontology_id"],
        "properties": {
            "ontology_id": {"type": "integer"},
            "upserted": {"type": "integer"},
            "entity_keys": {"type": "array"},
        },
    },
    "upsert_ontology_relationships": {
        "type": "object",
        "required": ["ontology_id"],
        "properties": {
            "ontology_id": {"type": "integer"},
            "upserted": {"type": "integer"},
            "relationship_keys": {"type": "array"},
        },
    },
    "save_ontology_field_mappings": {
        "type": "object",
        "required": ["success"],
        "properties": {
            "success": {"type": "boolean"},
            "mapping_definitions": {"type": "array"},
            "refresh_events": {"type": "array"},
        },
    },
    "generate_mapping_rules": {
        "type": "object",
        "required": ["success"],
        "properties": {
            "success": {"type": "boolean"},
            "rules": {"type": "array"},
            "error": {"type": "string"},
        },
    },
}


class OutputValidator:
    """工具输出 JSON Schema 验证器。

    对关键确定性工具输出进行结构校验，确保输出符合预期格式。
    """

    def __init__(self, schemas: Optional[Dict[str, Dict[str, Any]]] = None):
        self._schemas = dict(_TOOL_OUTPUT_SCHEMAS)
        if schemas:
            self._schemas.update(schemas)

    def validate(
        self,
        tool_key: str,
        tool_result: Dict[str, Any],
    ) -> GuardrailResult:
        """验证工具输出是否符合预期 schema。

        返回 GuardrailResult：passed=False 时 blocked=False（不阻断，仅警告）。
        """
        schema = self._schemas.get(tool_key)
        if schema is None:
            return GuardrailResult(
                passed=True, layer="post", detector="OutputValidator",
            )

        if not isinstance(tool_result, dict):
            return GuardrailResult(
                passed=False,
                layer="post",
                detector="OutputValidator",
                reason=f"工具 '{tool_key}' 输出不是 dict 类型: {type(tool_result).__name__}",
                suggestion="工具应返回 dict 类型的结果",
                metadata={"tool_key": tool_key},
            )

        issues = self._check_schema(tool_result, schema, "")

        if issues:
            return GuardrailResult(
                passed=False,
                layer="post",
                detector="OutputValidator",
                reason=f"工具 '{tool_key}' 输出 Schema 校验失败: {'; '.join(issues[:3])}",
                suggestion="请检查工具输出格式是否符合预期",
                metadata={"tool_key": tool_key, "issues": issues},
            )

        return GuardrailResult(
            passed=True,
            layer="post",
            detector="OutputValidator",
            metadata={"tool_key": tool_key},
        )

    def _check_schema(
        self, data: Any, schema: Dict[str, Any], path: str
    ) -> list:
        """递归检查数据是否符合 schema 定义。"""
        issues = []

        schema_type = schema.get("type")
        if schema_type and not self._type_matches(data, schema_type):
            issues.append(
                f"{path or 'root'}: 期望 {schema_type}, 实际 {type(data).__name__}"
            )
            return issues

        if schema_type == "object" and isinstance(data, dict):
            for key in schema.get("required", []):
                if key not in data:
                    issues.append(f"{path}.{key}: 缺少必需字段")

            for key, prop_schema in schema.get("properties", {}).items():
                if key in data:
                    sub_issues = self._check_schema(
                        data[key], prop_schema, f"{path}.{key}"
                    )
                    issues.extend(sub_issues)

        return issues

    @staticmethod
    def _type_matches(data: Any, schema_type: str) -> bool:
        if schema_type == "object":
            return isinstance(data, dict)
        if schema_type == "array":
            return isinstance(data, list)
        if schema_type == "string":
            return isinstance(data, str)
        if schema_type == "integer":
            return isinstance(data, int) and not isinstance(data, bool)
        if schema_type == "boolean":
            return isinstance(data, bool)
        if schema_type == "number":
            return isinstance(data, (int, float)) and not isinstance(data, bool)
        return True
