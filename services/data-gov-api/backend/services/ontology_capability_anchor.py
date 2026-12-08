"""Deterministic governance anchors for ontology Actions and Functions.

Anchors explain why a capability exists, what ontology semantics it targets,
which evidence supports it, how it is implemented, and whether that
implementation has been verified.  The module is intentionally storage and
LLM agnostic so CRUD, code generation, release validation, and runtime callers
can share one contract.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from datetime import datetime
from typing import Any


class CapabilityAnchorError(ValueError):
    """A capability anchor is malformed or insufficient for activation."""


_REF_KEYS = frozenset({"type", "ref", "label", "location", "revision_id", "metadata"})
_ORIGINS = frozenset({"manual", "ai_generated", "imported", "platform", "unknown"})
_VERIFICATION_STATUSES = frozenset({"unverified", "pending", "passed", "failed", "verified"})


def _text(value: Any) -> str:
    return str(value or "").strip()


def _mapping(value: Any, *, label: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise CapabilityAnchorError(f"{label} 必须是对象")
    return copy.deepcopy(dict(value))


def _refs(value: Any, *, label: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise CapabilityAnchorError(f"{label} 必须是数组")
    result: list[dict[str, Any]] = []
    for index, item in enumerate(value[:100]):
        if isinstance(item, str):
            ref = _text(item)
            if ref:
                result.append({"type": "reference", "ref": ref, "label": ref})
            continue
        if not isinstance(item, Mapping):
            raise CapabilityAnchorError(f"{label}[{index}] 必须是字符串或对象")
        normalized = copy.deepcopy(dict(item))
        unknown = set(normalized) - _REF_KEYS
        if unknown:
            raise CapabilityAnchorError(
                f"{label}[{index}] 包含不支持的字段: {', '.join(sorted(str(key) for key in unknown))}"
            )
        ref = _text(normalized.get("ref") or normalized.get("label"))
        if not ref:
            raise CapabilityAnchorError(f"{label}[{index}].ref 不能为空")
        normalized["ref"] = ref
        normalized.setdefault("type", "reference")
        if normalized.get("label") is not None:
            normalized["label"] = _text(normalized["label"])
        result.append(normalized)
    return result


def _verification(value: Any) -> dict[str, Any]:
    result = _mapping(value, label="verification")
    status = _text(result.get("status") or "unverified").lower()
    if status not in _VERIFICATION_STATUSES:
        raise CapabilityAnchorError("verification.status 只支持 unverified、pending、passed、failed、verified")
    result["status"] = status
    if result.get("test_case_count") is not None:
        try:
            result["test_case_count"] = max(0, int(result["test_case_count"]))
        except (TypeError, ValueError) as exc:
            raise CapabilityAnchorError("verification.test_case_count 必须是整数") from exc
    if result.get("checked_at") is not None:
        checked_at = _text(result["checked_at"])
        try:
            datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise CapabilityAnchorError("verification.checked_at 必须是 ISO 时间") from exc
        result["checked_at"] = checked_at
    return result


def normalize_capability_anchor(value: Any, *, kind: str) -> dict[str, Any]:
    """Normalize the capability anchor and return a detached JSON object."""

    normalized_kind = _text(kind).lower()
    if normalized_kind not in {"action", "function"}:
        raise CapabilityAnchorError("能力锚点类型只支持 action 或 function")
    payload = _mapping(value, label="capability_anchor")
    supported = {"intent_refs", "semantic_refs", "evidence_refs", "implementation_ref", "verification", "origin", "anchor_status"}
    unknown = set(payload) - supported
    if unknown:
        raise CapabilityAnchorError(
            f"capability_anchor 包含不支持的字段: {', '.join(sorted(str(key) for key in unknown))}"
        )
    result = {
        "intent_refs": _refs(payload.get("intent_refs"), label="capability_anchor.intent_refs"),
        "semantic_refs": _refs(payload.get("semantic_refs"), label="capability_anchor.semantic_refs"),
        "evidence_refs": _refs(payload.get("evidence_refs"), label="capability_anchor.evidence_refs"),
        "implementation_ref": _mapping(payload.get("implementation_ref"), label="capability_anchor.implementation_ref"),
        "verification": _verification(payload.get("verification")),
        "origin": _text(payload.get("origin") or "unknown").lower(),
    }
    if result["origin"] not in _ORIGINS:
        raise CapabilityAnchorError("capability_anchor.origin 不受支持")
    verification_status = result["verification"]["status"]
    result["anchor_status"] = (
        "verified" if verification_status in {"passed", "verified"}
        and result["intent_refs"] and result["semantic_refs"] and result["implementation_ref"]
        else "anchored" if result["intent_refs"] and result["semantic_refs"]
        else "incomplete"
    )
    return result


def normalize_capability_evidence(value: Any) -> list[dict[str, Any]]:
    """Normalize supporting evidence records kept beside the anchor."""

    return _refs(value, label="capability_evidence")


def normalize_runtime_feedback(value: Any) -> dict[str, Any]:
    """Normalize bounded runtime feedback without accepting credentials/code."""

    result = _mapping(value, label="runtime_feedback")
    allowed = {"invocation_count", "success_count", "failure_count", "last_status", "last_error_code", "last_duration_ms", "last_invoked_at", "last_effect_check"}
    unknown = set(result) - allowed
    if unknown:
        raise CapabilityAnchorError(
            f"runtime_feedback 包含不支持的字段: {', '.join(sorted(str(key) for key in unknown))}"
        )
    for key in ("invocation_count", "success_count", "failure_count", "last_duration_ms"):
        if key in result and result[key] is not None:
            try:
                result[key] = max(0, int(result[key]))
            except (TypeError, ValueError) as exc:
                raise CapabilityAnchorError(f"runtime_feedback.{key} 必须是整数") from exc
    return result


def validate_capability_implementation_binding(
    anchor: Any,
    *,
    kind: str,
    execution_mode: str | None = None,
    execution_binding: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Ensure the implementation anchor names the same executable contract.

    The anchor is deliberately a reference, not a second copy of the
    execution binding.  When an HTTP provider is used, the provider and data
    source identifiers must agree.  Local Functions must point at an
    immutable code version and its content hash.
    """

    normalized = normalize_capability_anchor(anchor, kind=kind)
    implementation = normalized["implementation_ref"]
    if not implementation:
        raise CapabilityAnchorError("implementation_ref 不能为空")

    normalized_kind = _text(kind).lower()
    reference_kind = _text(implementation.get("kind") or implementation.get("type")).lower()
    mode = _text(execution_mode).lower()
    binding = _mapping(execution_binding, label="execution_binding")

    if normalized_kind == "function" and mode == "sandbox_code":
        if reference_kind != "function_version":
            raise CapabilityAnchorError("本地 Function 的实现锚点必须指向 function_version")
        if not _text(implementation.get("content_hash")):
            raise CapabilityAnchorError("Function 实现锚点必须包含 content_hash")
        version_id = implementation.get("version_id") or implementation.get("function_version_id")
        if version_id in (None, ""):
            raise CapabilityAnchorError("Function 实现锚点必须包含 version_id")
    elif reference_kind == "function_version":
        raise CapabilityAnchorError("只有 sandbox_code Function 才能使用 function_version 实现锚点")

    locator_values = (
        implementation.get("key"),
        implementation.get("provider_key"),
        implementation.get("tool_key"),
        implementation.get("version_id"),
        implementation.get("function_version_id"),
        implementation.get("content_hash"),
    )
    if not any(_text(value) for value in locator_values):
        raise CapabilityAnchorError("implementation_ref 必须包含可定位的 key、version_id 或 content_hash")

    if binding:
        expected_provider = _text(binding.get("provider_key")).lower()
        declared_provider = _text(implementation.get("provider_key") or (
            implementation.get("key")
            if reference_kind in {"provider", "http_api", "api", "external"}
            else ""
        )).lower()
        if expected_provider and declared_provider and expected_provider != declared_provider:
            raise CapabilityAnchorError("implementation_ref.provider_key 与 execution_binding.provider_key 不一致")

        expected_datasource = binding.get("datasource_id")
        declared_datasource = implementation.get("datasource_id")
        if expected_datasource not in (None, "") and declared_datasource not in (None, ""):
            try:
                if int(expected_datasource) != int(declared_datasource):
                    raise CapabilityAnchorError("implementation_ref.datasource_id 与 execution_binding.datasource_id 不一致")
            except (TypeError, ValueError) as exc:
                raise CapabilityAnchorError("implementation_ref.datasource_id 必须是整数") from exc

    return normalized


def validate_capability_anchor_for_activation(
    anchor: Any,
    *,
    kind: str,
    implementation_ref: Mapping[str, Any] | None = None,
    evidence: Any = None,
    execution_mode: str | None = None,
    execution_binding: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Require the operational anchors before an Action/Function becomes active.

    生效（内部可用）只校验运行必需依据：语义对象（semantic_refs，由能力
    所属对象自动满足）、实现定位（implementation_ref，由执行绑定或代码版本
    自动满足）与验证通过（verification）。业务问题（intent_refs）与业务材料
    （capability_evidence）属于发布完整度，由 validate_capability_anchor_for_release
    与 capability_anchor_release_issues 在发布/Registry 门禁把关。
    """

    result = normalize_capability_anchor(anchor, kind=kind)
    if not result["semantic_refs"]:
        raise CapabilityAnchorError("能力生效前必须提供 semantic_refs（本体对象、属性、关系或状态）")
    effective_implementation = _mapping(implementation_ref, label="implementation_ref") or result["implementation_ref"]
    if not effective_implementation:
        raise CapabilityAnchorError("能力生效前必须提供 implementation_ref（平台工具、Provider、API 或代码版本）")
    if result["verification"]["status"] not in {"passed", "verified"}:
        raise CapabilityAnchorError("能力生效前必须通过 verification 验证")
    result["implementation_ref"] = effective_implementation
    result = validate_capability_implementation_binding(
        result,
        kind=kind,
        execution_mode=execution_mode,
        execution_binding=execution_binding,
    )
    result["anchor_status"] = "verified"
    return result


def validate_capability_anchor_for_release(
    anchor: Any,
    *,
    kind: str,
    implementation_ref: Mapping[str, Any] | None = None,
    evidence: Any = None,
    execution_mode: str | None = None,
    execution_binding: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Require the complete governance anchor set before publication.

    发布/Registry 门禁保持完整口径：业务问题、本体语义、业务材料、
    实现定位与验证缺一不可，且实现锚点必须与执行绑定一致。
    """

    result = normalize_capability_anchor(anchor, kind=kind)
    if not result["intent_refs"]:
        raise CapabilityAnchorError("能力发布前必须提供 intent_refs（用户需求、业务问题或流程目标）")
    if not result["semantic_refs"]:
        raise CapabilityAnchorError("能力发布前必须提供 semantic_refs（本体对象、属性、关系或状态）")
    evidence_items = normalize_capability_evidence(evidence) or result["evidence_refs"]
    if not evidence_items:
        raise CapabilityAnchorError("能力发布前必须提供 capability_evidence（业务规则、字段、样本或 API 文档）")
    effective_implementation = _mapping(implementation_ref, label="implementation_ref") or result["implementation_ref"]
    if not effective_implementation:
        raise CapabilityAnchorError("能力发布前必须提供 implementation_ref（平台工具、Provider、API 或代码版本）")
    if result["verification"]["status"] not in {"passed", "verified"}:
        raise CapabilityAnchorError("能力发布前必须通过 verification 验证")
    result["implementation_ref"] = effective_implementation
    result = validate_capability_implementation_binding(
        result,
        kind=kind,
        execution_mode=execution_mode,
        execution_binding=execution_binding,
    )
    result["anchor_status"] = "verified"
    return result


def capability_anchor_release_issues(snapshot: Any) -> list[dict[str, Any]]:
    """Return release blockers for active/published capability declarations."""

    payload = snapshot if isinstance(snapshot, Mapping) else {}
    issues: list[dict[str, Any]] = []
    collections: list[tuple[str, Any]] = [("action", payload.get("actions")), ("function", payload.get("functions"))]
    for container in ("classes", "entities", "objects"):
        for entity in payload.get(container) or []:
            if not isinstance(entity, Mapping):
                continue
            collections.extend((("action", entity.get("actions")), ("function", entity.get("functions"))))
    for kind, items in collections:
        for item in items or []:
            if not isinstance(item, Mapping):
                continue
            status = _text(item.get("status") or "draft").lower()
            if status not in {"active", "published", "ready"}:
                continue
            key = _text(item.get("action_key") if kind == "action" else item.get("function_key")) or "<unknown>"
            try:
                validate_capability_anchor_for_release(
                    item.get("capability_anchor") or {},
                    kind=kind,
                    evidence=item.get("capability_evidence") or (item.get("capability_anchor") or {}).get("evidence_refs") or [],
                    implementation_ref=(item.get("capability_anchor") or {}).get("implementation_ref")
                    if isinstance(item.get("capability_anchor"), Mapping)
                    else None,
                    execution_mode=item.get("execution_mode"),
                    execution_binding=item.get("execution_binding"),
                )
            except CapabilityAnchorError as exc:
                issues.append({"kind": kind, "key": key, "message": str(exc)})
    return issues


__all__ = [
    "CapabilityAnchorError",
    "normalize_capability_anchor",
    "normalize_capability_evidence",
    "normalize_runtime_feedback",
    "validate_capability_implementation_binding",
    "capability_anchor_release_issues",
    "validate_capability_anchor_for_activation",
    "validate_capability_anchor_for_release",
]
