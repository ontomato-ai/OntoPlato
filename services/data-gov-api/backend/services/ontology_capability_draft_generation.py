"""Fixed-contract candidate generation for ontology Actions and Functions."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from services.ai_runtime.prompt_assets import load_builtin_prompt
from services.model_gateway import ModelGateway
from services.ontology_capability_contract import validate_capability_contract


_CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_ACTION_FIELDS = {
    "action_key",
    "name_zh",
    "name_en",
    "description",
    "status",
    "input_schema",
    "preconditions",
    "effects",
    "permission_policy",
    "execution_binding",
    "capability_anchor",
    "capability_evidence",
    "risk_level",
    "requires_confirmation",
}
_FUNCTION_FIELDS = {
    "function_key",
    "name_zh",
    "name_en",
    "description",
    "status",
    "input_schema",
    "output_schema",
    "expression",
    "purity",
    "data_scope",
    "permission_policy",
    "execution_binding",
    "execution_mode",
    "capability_anchor",
    "capability_evidence",
}

_MODEL_CURRENT_DRAFT_FIELDS = (_ACTION_FIELDS | _FUNCTION_FIELDS) - {
    "permission_policy",
    "execution_binding",
}
_MODEL_CURRENT_DRAFT_PRESENCE_FLAGS = (
    "has_existing_permission_policy",
    "has_existing_execution_binding",
    "has_existing_implementation_ref",
)
_SAFE_REFERENCE_FIELDS = ("type", "ref", "label", "location", "revision_id")
_SAFE_ANCHOR_FIELDS = ("origin",)
_SAFE_VERIFICATION_FIELDS = ("status", "test_case_count", "checked_at")


def _default_prompt_loader() -> str:
    return str(load_builtin_prompt("ontology_capability_draft.generate")["system_prompt"])


def _json_object(content: Any) -> dict[str, Any]:
    text = _CODE_FENCE.sub("", str(content or "").strip()).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end >= start:
        text = text[start : end + 1]
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("能力草稿模型没有返回 JSON 对象")
    return payload


def _mapping(value: Any) -> dict[str, Any]:
    return copy.deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _sanitize_references_for_generation(value: Any) -> list[Any]:
    """Project references to the model-safe identity and display fields."""

    if not isinstance(value, list):
        return []
    result: list[Any] = []
    for item in value[:100]:
        if isinstance(item, str):
            text = _text(item)
            if text:
                result.append(text)
            continue
        if not isinstance(item, Mapping):
            continue
        reference = {
            field: copy.deepcopy(item[field])
            for field in _SAFE_REFERENCE_FIELDS
            if field in item
        }
        if reference:
            result.append(reference)
    return result


def _sanitize_anchor_for_generation(value: Any) -> dict[str, Any]:
    """Remove implementation data and free-form reference metadata."""

    raw = _mapping(value)
    result: dict[str, Any] = {
        field: _text(raw.get(field))
        for field in _SAFE_ANCHOR_FIELDS
        if _text(raw.get(field))
    }
    for field in ("intent_refs", "semantic_refs", "evidence_refs"):
        references = _sanitize_references_for_generation(raw.get(field))
        if references:
            result[field] = references
    verification = {
        field: copy.deepcopy(raw[field])
        for field in _SAFE_VERIFICATION_FIELDS
        if field in raw
    }
    if verification:
        result["verification"] = verification
    return result


def sanitize_current_draft_for_generation(value: Any) -> dict[str, Any]:
    """Keep model jobs free of governed execution and implementation details.

    Capability design needs the semantic contract currently being edited, but
    it must not persist or show a model the configured permissions, provider
    binding, runtime feedback, or implementation locator.  The browser keeps
    those values locally when it applies a candidate, and deterministic
    configuration screens remain their only write path.
    """

    raw = _mapping(value)
    result = {
        field: copy.deepcopy(raw[field])
        for field in _MODEL_CURRENT_DRAFT_FIELDS
        if field in raw
    }
    for field in _MODEL_CURRENT_DRAFT_PRESENCE_FLAGS:
        if raw.get(field) is True:
            result[field] = True
    for field in ("permission_policy", "execution_binding"):
        if raw.get(field):
            result[f"has_existing_{field}"] = True

    raw_anchor = _mapping(raw.get("capability_anchor"))
    implementation_ref = raw_anchor.get("implementation_ref")
    if implementation_ref:
        result["has_existing_implementation_ref"] = True
    anchor = _sanitize_anchor_for_generation(raw_anchor)
    if anchor:
        result["capability_anchor"] = anchor
    else:
        result.pop("capability_anchor", None)
    evidence = _sanitize_references_for_generation(raw.get("capability_evidence"))
    if evidence:
        result["capability_evidence"] = evidence
    else:
        result.pop("capability_evidence", None)
    return result


def sanitize_capability_draft_request_snapshot(value: Any) -> dict[str, Any]:
    """Create the only request shape allowed in a durable draft job."""

    snapshot = _mapping(value)
    snapshot["current_draft"] = sanitize_current_draft_for_generation(
        snapshot.get("current_draft")
    )
    return snapshot


def sanitize_capability_candidate_for_draft_save(value: Any) -> dict[str, Any]:
    """Keep an AI capability candidate inside the semantic-draft boundary."""

    raw = _mapping(value)
    allowed_fields = _ACTION_FIELDS | _FUNCTION_FIELDS
    result = {
        field: copy.deepcopy(raw[field])
        for field in allowed_fields
        if field in raw
    }
    # These values are owned by deterministic configuration, execution, and
    # release workflows. A capability-design draft cannot introduce them.
    result.pop("permission_policy", None)
    result.pop("execution_binding", None)
    anchor = _sanitize_anchor_for_generation(raw.get("capability_anchor"))
    anchor.pop("verification", None)
    if anchor:
        result["capability_anchor"] = anchor
    else:
        result.pop("capability_anchor", None)
    evidence = _sanitize_references_for_generation(raw.get("capability_evidence"))
    if evidence:
        result["capability_evidence"] = evidence
    else:
        result.pop("capability_evidence", None)
    return result


def _summary_items(value: Any) -> list[str]:
    if isinstance(value, Mapping):
        return [
            f"{key}：{item}"
            for key, item in value.items()
            if _text(key) and _text(item)
        ][:20]
    if isinstance(value, list):
        return [_text(item) for item in value if _text(item)][:20]
    text = _text(value)
    return [text] if text else []


def _warning(code: str, message: str, field: str = "") -> dict[str, str]:
    return {
        "code": code,
        "message": message,
        **({"field": field} if field else {}),
    }


def _governed_value(
    *,
    field: str,
    generated: Mapping[str, Any],
    current: Mapping[str, Any],
    edit_mode: bool,
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    current_value = _mapping(current.get(field)) if edit_mode else {}
    attempted = _mapping(generated.get(field))
    if current_value:
        return current_value
    if attempted:
        if field == "permission_policy":
            warnings.append(
                _warning(
                    "permission_policy_requires_configuration",
                    "AI 不会生成真实权限编码，请在高级配置中按平台权限配置。",
                    field,
                )
            )
        else:
            warnings.append(
                _warning(
                    "execution_binding_requires_configuration",
                    "AI 不会猜测数据源或 API，执行方式需要稍后配置。",
                    field,
                )
            )
    return {}


def _normalize_common(
    generated: Mapping[str, Any],
    current: Mapping[str, Any],
    *,
    kind: str,
    edit_mode: bool,
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    key_field = "action_key" if kind == "action" else "function_key"
    generated_key = _text(generated.get(key_field))
    current_key = _text(current.get(key_field))
    key = current_key if edit_mode and current_key else generated_key
    if not key:
        raise ValueError(f"{key_field} 不能为空")
    name_zh = _text(generated.get("name_zh") or current.get("name_zh"))
    if not name_zh:
        raise ValueError("name_zh 不能为空")
    status = _text(current.get("status")) if edit_mode and current.get("status") else "draft"
    input_schema = copy.deepcopy(
        generated.get("input_schema")
        if "input_schema" in generated
        else current.get("input_schema")
    )
    return {
        key_field: key,
        "name_zh": name_zh,
        "name_en": _text(generated.get("name_en") or current.get("name_en")),
        "description": _text(generated.get("description") or current.get("description")),
        "status": status,
        "input_schema": input_schema,
        "permission_policy": _governed_value(
            field="permission_policy",
            generated=generated,
            current=current,
            edit_mode=edit_mode,
            warnings=warnings,
        ),
        "execution_binding": _governed_value(
            field="execution_binding",
            generated=generated,
            current=current,
            edit_mode=edit_mode,
            warnings=warnings,
        ),
    }


def normalize_capability_candidate(
    *,
    capability_kind: str,
    generated: Mapping[str, Any],
    current_draft: Mapping[str, Any] | None,
    mode: str = "create",
) -> dict[str, Any]:
    """Apply deterministic policy to one model-generated candidate."""

    kind = _text(capability_kind).lower()
    if kind not in {"action", "function"}:
        raise ValueError("capability_kind 只支持 action 或 function")
    payload = _mapping(generated.get("capability")) or _mapping(generated)
    allowed = _ACTION_FIELDS if kind == "action" else _FUNCTION_FIELDS
    payload = {key: value for key, value in payload.items() if key in allowed}
    current = _mapping(current_draft)
    edit_mode = _text(mode).lower() == "edit"
    warnings: list[dict[str, str]] = []
    capability = _normalize_common(
        payload,
        current,
        kind=kind,
        edit_mode=edit_mode,
        warnings=warnings,
    )

    if kind == "action":
        preconditions = copy.deepcopy(
            payload.get("preconditions")
            if "preconditions" in payload
            else current.get("preconditions")
        )
        risk_level = _text(payload.get("risk_level") or current.get("risk_level") or "medium").lower()
        if risk_level not in {"low", "medium", "high", "critical"}:
            risk_level = "medium"
        capability.update(
            {
                "preconditions": preconditions,
                "effects": copy.deepcopy(
                    payload.get("effects")
                    if "effects" in payload
                    else current.get("effects")
                ),
                "risk_level": risk_level,
                "requires_confirmation": (
                    bool(current.get("requires_confirmation", True)) if edit_mode else True
                ),
            }
        )
        if not capability["permission_policy"] and not any(
            item["code"] == "permission_policy_requires_configuration" for item in warnings
        ):
            warnings.append(
                _warning(
                    "permission_policy_requires_configuration",
                    "未配置额外权限时仍会校验项目成员身份。",
                    "permission_policy",
                )
            )
        if not capability["execution_binding"] and not any(
            item["code"] == "execution_binding_requires_configuration" for item in warnings
        ):
            warnings.append(
                _warning(
                    "execution_binding_requires_configuration",
                    "执行方式待配置，当前只能保存为草稿。",
                    "execution_binding",
                )
            )
        requires_code = False
    else:
        output_schema = copy.deepcopy(
            payload.get("output_schema")
            if "output_schema" in payload
            else current.get("output_schema")
        )
        purity = _text(payload.get("purity") or current.get("purity") or "pure").lower()
        if purity not in {"pure", "context_dependent", "external"}:
            purity = "pure"
        has_binding = bool(capability["execution_binding"])
        if has_binding:
            # Existing governed HTTP execution is protected in edit mode. A
            # model suggestion cannot relabel that Function as local code.
            purity = "external"
        requires_code = purity in {"pure", "context_dependent"} and not has_binding
        execution_mode = "sandbox_code" if requires_code else "http_api"
        capability.update(
            {
                "output_schema": output_schema,
                "expression": _text(payload.get("expression") or current.get("expression")),
                "purity": purity,
                "data_scope": copy.deepcopy(
                    payload.get("data_scope")
                    if "data_scope" in payload
                    else current.get("data_scope")
                ),
                "execution_mode": execution_mode,
            }
        )
        if purity == "external" and not has_binding:
            warnings.append(
                _warning(
                    "external_execution_requires_binding",
                    "该 Function 依赖外部数据或 API，不生成本地代码，执行方式需要稍后配置。",
                    "execution_binding",
                )
            )

    capability["capability_anchor"] = generated.get("capability_anchor") or current.get("capability_anchor") or {}
    capability["capability_evidence"] = generated.get("capability_evidence") or current.get("capability_evidence") or []
    capability = validate_capability_contract(kind, capability)

    model_warnings = generated.get("warnings")
    if isinstance(model_warnings, list):
        for item in model_warnings[:10]:
            message = _text(item.get("message") if isinstance(item, Mapping) else item)
            if message:
                warnings.append(_warning("model_advice", message))

    summary = _mapping(generated.get("summary"))
    summary["purpose"] = _text(summary.get("purpose") or capability.get("description"))
    summary["inputs"] = _summary_items(summary.get("inputs"))
    summary["outputs_or_effects"] = _summary_items(summary.get("outputs_or_effects"))
    if requires_code:
        summary["execution"] = "平台受限代码"
    elif capability.get("execution_binding"):
        summary["execution"] = "已配置执行方式"
    else:
        summary["execution"] = "执行方式待配置"

    return {
        "capability_kind": kind,
        "capability": capability,
        "summary": summary,
        "warnings": warnings,
        "requires_code": requires_code,
    }


class OntologyCapabilityDraftGenerationAgent:
    """Non-conversational model worker with no tools or persistence access."""

    def __init__(
        self,
        *,
        gateway: ModelGateway,
        prompt_loader: Callable[[], str] | None = None,
    ) -> None:
        self.gateway = gateway
        self.prompt_loader = prompt_loader or _default_prompt_loader

    async def generate(self, request: Mapping[str, Any]) -> dict[str, Any]:
        payload = dict(request or {})
        current_draft = sanitize_current_draft_for_generation(
            payload.get("current_draft")
        )
        model_payload = copy.deepcopy(payload)
        model_payload["current_draft"] = copy.deepcopy(current_draft)
        response = await self.gateway.invoke_text(
            system_prompt=self.prompt_loader(),
            user_prompt=json.dumps(model_payload, ensure_ascii=False, sort_keys=True, default=str),
            model_scene="default",
            max_tokens=8_000,
            temperature=0.1,
            response_format={"type": "json_object"},
            metadata={
                "task": "ontology_capability_draft_generation",
                "agent_role": "ontology_capability_draft",
                "project_id": payload.get("project_id"),
                "ontology_id": payload.get("ontology_id"),
                "entity_key": payload.get("entity_key"),
                "capability_kind": payload.get("capability_kind"),
            },
        )
        generated = _json_object(response.content)
        normalized = normalize_capability_candidate(
            capability_kind=_text(payload.get("capability_kind")),
            generated=generated,
            current_draft=current_draft,
            mode=_text(payload.get("mode") or "create"),
        )
        raw = getattr(response, "raw", None)
        normalized["model"] = {
            "provider": _text(getattr(raw, "provider", "")),
            "model": _text(getattr(raw, "model", "")),
            "requested_scene": "default",
            "resolved_scene": _text(getattr(raw, "resolved_scene", "default")) or "default",
        }
        return normalized


__all__ = [
    "OntologyCapabilityDraftGenerationAgent",
    "normalize_capability_candidate",
    "sanitize_capability_candidate_for_draft_save",
    "sanitize_capability_draft_request_snapshot",
    "sanitize_current_draft_for_generation",
]
