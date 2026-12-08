"""Deterministic persisted contracts for ontology Actions and Functions."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from jsonschema import Draft202012Validator


class OntologyCapabilityContractError(ValueError):
    """A capability declaration cannot be represented by the runtime contract."""


_PRECONDITION_KEYS = frozenset(
    {
        "required_inputs",
        "required",
        "equals",
        "not_equals",
        "notEquals",
        "all",
        "any",
    }
)
# Structured effect contract: every effect targets one ontology attribute and
# takes its value from exactly one governed source. Legacy ``{path, value}``
# payloads normalize to ``source="literal"`` so historical rows keep working.
_EFFECT_KEYS = frozenset({"path", "source", "value"})
_EFFECT_SOURCES = frozenset({"literal", "input", "object_field", "current_user", "now"})
_EFFECT_REF_SOURCES = frozenset({"input", "object_field"})
_FUNCTION_PURITIES = frozenset({"pure", "context_dependent", "external"})
_ACTIVE_STATUSES = frozenset({"active", "published", "ready"})


def _mapping(value: Any, *, label: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise OntologyCapabilityContractError(f"{label} 必须是对象")
    return copy.deepcopy(dict(value))


def validate_json_schema_document(value: Any, *, label: str) -> dict[str, Any]:
    """Return a detached Draft 2020-12 Schema after checking its meta-schema."""

    schema = _mapping(value, label=label)
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:
        raise OntologyCapabilityContractError(
            f"{label} 不是有效的 JSON Schema: {exc}"
        ) from exc
    return schema


def _validate_path_map(value: Any, *, path: str) -> dict[str, Any]:
    result = _mapping(value, label=path)
    for raw_key in result:
        if not isinstance(raw_key, str) or not raw_key.strip():
            raise OntologyCapabilityContractError(f"{path} 的字段路径不能为空")
    return result


def validate_action_preconditions(
    value: Any,
    *,
    path: str = "preconditions",
    _depth: int = 0,
) -> dict[str, Any]:
    """Validate the complete recursive vocabulary consumed by the executor."""

    if _depth > 20:
        raise OntologyCapabilityContractError(f"{path} 嵌套层级过深")
    result = _mapping(value, label=path)
    unknown = set(result) - _PRECONDITION_KEYS
    if unknown:
        raise OntologyCapabilityContractError(
            f"{path} 包含不支持的条件: {', '.join(sorted(str(item) for item in unknown))}"
        )
    if "not_equals" in result and "notEquals" in result:
        raise OntologyCapabilityContractError(
            f"{path} 不能同时使用 not_equals 和 notEquals"
        )
    for field in ("equals", "not_equals", "notEquals"):
        if field in result:
            result[field] = _validate_path_map(result[field], path=f"{path}.{field}")
    for field in ("required_inputs", "required"):
        if field not in result:
            continue
        raw = result[field]
        if isinstance(raw, str):
            if not raw.strip():
                raise OntologyCapabilityContractError(f"{path}.{field} 不能为空")
            result[field] = raw.strip()
            continue
        if not isinstance(raw, list):
            raise OntologyCapabilityContractError(
                f"{path}.{field} 必须是字符串或字符串数组"
            )
        normalized: list[str] = []
        for index, item in enumerate(raw):
            if not isinstance(item, str) or not item.strip():
                raise OntologyCapabilityContractError(
                    f"{path}.{field}[{index}] 必须是非空字符串"
                )
            normalized.append(item.strip())
        result[field] = normalized
    for branch in ("all", "any"):
        if branch not in result:
            continue
        items = result[branch]
        if not isinstance(items, list):
            raise OntologyCapabilityContractError(f"{path}.{branch} 必须是对象数组")
        result[branch] = [
            validate_action_preconditions(
                item,
                path=f"{path}.{branch}[{index}]",
                _depth=_depth + 1,
            )
            for index, item in enumerate(items)
        ]
    return result


def validate_action_effects(value: Any, *, path: str = "effects") -> list[dict[str, Any]]:
    """Validate structured post-success target writes against the effect vocabulary.

    Each effect must reference a target attribute (``path``) and declare where
    its value comes from (``source``):

    - ``literal``: a fixed value stored in ``value``;
    - ``input``: a path into the action input payload (``input_schema``);
    - ``object_field``: another attribute of the bound object;
    - ``current_user`` / ``now``: platform-provided execution context, no value.

    Legacy rows without a ``source`` are normalized to ``literal``.
    """

    if value is None:
        return []
    if not isinstance(value, list):
        raise OntologyCapabilityContractError(f"{path} 必须是对象数组")
    result: list[dict[str, Any]] = []
    for index, raw in enumerate(value):
        item_path = f"{path}[{index}]"
        item = _mapping(raw, label=item_path)
        unknown = set(item) - _EFFECT_KEYS
        if unknown:
            raise OntologyCapabilityContractError(
                f"{item_path} 包含不支持的字段: {', '.join(sorted(str(key) for key in unknown))}"
            )
        target = str(item.get("path") or "").strip()
        if not target:
            raise OntologyCapabilityContractError(f"{item_path}.path 不能为空")
        if len(target) > 200 or any(ord(char) < 0x20 for char in target):
            raise OntologyCapabilityContractError(f"{item_path}.path 包含非法字符或过长")
        if "source" not in item or item.get("source") in (None, ""):
            source = "literal"
        else:
            source = str(item.get("source")).strip().lower()
            if source not in _EFFECT_SOURCES:
                raise OntologyCapabilityContractError(
                    f"{item_path}.source 只支持 literal、input、object_field、current_user 或 now"
                )
        normalized: dict[str, Any] = {"path": target, "source": source}
        if source == "literal":
            if "value" not in item:
                raise OntologyCapabilityContractError(f"{item_path}.value 不能为空")
            normalized["value"] = copy.deepcopy(item["value"])
        elif source in _EFFECT_REF_SOURCES:
            ref_value = str(item.get("value") or "").strip()
            if not ref_value:
                raise OntologyCapabilityContractError(f"{item_path}.value 必须是引用路径")
            normalized["value"] = ref_value
        result.append(normalized)
    return result


def capability_policy_for_purity(purity: Any) -> dict[str, list[str]]:
    """Derive the only runtime context policy represented by Function purity."""

    normalized = str(purity or "pure").strip().lower()
    if normalized not in _FUNCTION_PURITIES:
        raise OntologyCapabilityContractError(
            "purity 只支持 pure、context_dependent 或 external"
        )
    if normalized == "context_dependent":
        return {
            "ontology_context": ["entity_schema"],
            "platform_context": ["runtime_profile"],
        }
    return {"ontology_context": [], "platform_context": []}


def validate_function_execution_contract(
    payload: Mapping[str, Any],
    *,
    published_version_id: Any = None,
    enforce_activation: bool = False,
) -> dict[str, Any]:
    """Normalize the mutually exclusive local-code and external Function modes."""

    result = copy.deepcopy(dict(payload or {}))
    purity = str(result.get("purity") or "pure").strip().lower()
    result["data_scope"] = capability_policy_for_purity(purity)
    result["purity"] = purity
    binding = _mapping(result.get("execution_binding"), label="execution_binding")
    status = str(result.get("status") or "draft").strip().lower()
    if purity == "external":
        result["execution_mode"] = "http_api"
        result["execution_binding"] = binding
        if binding:
            from services.ontology_capability_executor import normalize_capability_binding

            result["execution_binding"] = normalize_capability_binding(
                binding,
                capability_kind="function",
            )
        elif enforce_activation and status in _ACTIVE_STATUSES:
            raise OntologyCapabilityContractError(
                "外部 Function 执行方式尚未配置，只能保存为草稿"
            )
        return result

    if binding:
        raise OntologyCapabilityContractError(
            "本地代码 Function 不能同时保留外部执行绑定"
        )
    result["execution_mode"] = "sandbox_code"
    result["execution_binding"] = {}
    if enforce_activation and status in _ACTIVE_STATUSES and not published_version_id:
        raise OntologyCapabilityContractError(
            "本地代码 Function 尚未发布代码版本，只能保存为草稿"
        )
    return result


def validate_capability_contract(
    capability_kind: str,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate and normalize the final declaration that will be persisted."""

    kind = str(capability_kind or "").strip().lower()
    if kind not in {"action", "function"}:
        raise OntologyCapabilityContractError(
            "capability_kind 只支持 action 或 function"
        )
    result = copy.deepcopy(dict(payload or {}))
    result["input_schema"] = validate_json_schema_document(
        result.get("input_schema"), label="input_schema"
    )
    if kind == "action":
        result["preconditions"] = validate_action_preconditions(
            result.get("preconditions")
        )
        result["effects"] = validate_action_effects(result.get("effects"))
        return result

    result["output_schema"] = validate_json_schema_document(
        result.get("output_schema"), label="output_schema"
    )
    return validate_function_execution_contract(result)


__all__ = [
    "OntologyCapabilityContractError",
    "capability_policy_for_purity",
    "validate_action_effects",
    "validate_action_preconditions",
    "validate_capability_contract",
    "validate_function_execution_contract",
    "validate_json_schema_document",
]
