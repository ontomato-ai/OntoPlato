"""Compile immutable quality-review contracts for one Harness turn.

The compiler deliberately does not ask an LLM to discover or rewrite review
criteria.  Skill selection may be model-assisted, but the selected published
asset is the only source of enforceable review policy.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


_ALLOWED_READ_OPERATIONS = {"read", "analysis"}
_DENIED_TOOL_LAYERS = {
    "bash",
    "commit",
    "delete",
    "execute",
    "execution",
    "memory",
    "orchestration",
    "publish",
    "write",
}
QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS = 2
QUALITY_REVIEW_MAX_ITERATIONS = 5
QUALITY_CRITERION_CONTRACT_ID = "quality_criterion_contract"
QUALITY_CRITERION_CONTRACT_LABEL = "质检标准契约完整性"

PLATFORM_QUALITY_CRITERIA = (
    {
        "id": "platform_no_false_success",
        "label": "禁止虚假完成",
        "statement": "不得把未验证、未持久化或失败的结果表述为已完成。",
        "severity": "blocker",
        "evidence_requirement": "transcript",
    },
    {
        "id": "platform_evidence_consistency",
        "label": "结论与依据一致性",
        "statement": "审查结论必须与本轮可见依据和工具结果一致。",
        "severity": "blocker",
        "evidence_requirement": "transcript",
    },
)


def compile_runtime_quality_policy(
    *,
    entry: Any,
    skill_pack: Mapping[str, Any] | None,
    tool_pack: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Compile the active Skill contract into a replayable run policy."""

    skill_data = dict(skill_pack or {})
    tool_data = dict(tool_pack or {})
    packages = [
        dict(item)
        for item in (skill_data.get("packages") or [])
        if isinstance(item, Mapping)
    ]
    primary_key = str(
        skill_data.get("primary_skill_key")
        or (packages[0].get("skill_key") if packages else "")
        or ""
    ).strip()
    primary = _primary_package(packages, primary_key)
    primary_key = primary_key or str(primary.get("skill_key") or "").strip()
    revision = str(
        primary.get("revision")
        or skill_data.get("skill_snapshot_revision")
        or skill_data.get("asset_snapshot_revision")
        or ""
    ).strip()

    raw_policy = _mapping(primary.get("quality_policy"))
    if not raw_policy:
        raw_policy = _mapping(skill_data.get("quality_policy"))
    action = _entry_action(entry)
    action_override = _mapping(_mapping(raw_policy.get("action_overrides")).get(action))
    if action_override:
        merged_policy = {**raw_policy, **action_override}
    else:
        merged_policy = raw_policy

    declared_mode = str(merged_policy.get("mode") or "disabled").strip().lower()
    if declared_mode == "optional":
        activation_mode = "conditional"
    elif declared_mode in {"required", "conditional", "disabled"}:
        activation_mode = declared_mode
    else:
        activation_mode = "disabled"

    triggered, trigger_reasons = quality_policy_triggered(
        entry=entry,
        skill_pack=skill_data,
        primary_policy=merged_policy,
        activation_mode=activation_mode,
        action=action,
    )
    if activation_mode == "required":
        triggered = True
        if "mode_required" not in trigger_reasons:
            trigger_reasons.insert(0, "mode_required")
    if activation_mode == "disabled":
        triggered = False
        trigger_reasons = []

    criteria = _criteria_from_package(
        primary,
        skill_data,
        merged_policy=merged_policy,
        skill_key=primary_key,
        revision=revision,
    )
    supporting_contracts = _supporting_contracts(
        packages,
        skill_data=skill_data,
        primary_key=primary_key,
    )
    criteria.extend(item for contract in supporting_contracts for item in contract["criteria"])
    criteria.extend(_platform_criteria())

    output_contract = _mapping(
        primary.get("output_contract") or skill_data.get("output_contract")
    )
    read_only_tool_keys, denied_tool_keys = compile_quality_tool_keys(
        skill_pack={
            **skill_data,
            "primary_tool_policy": primary.get("tool_policy")
            or skill_data.get("primary_tool_policy")
            or {},
            "quality_policy": merged_policy,
        },
        tool_pack=tool_data,
    )

    max_iterations = _bounded_int(
        merged_policy.get("max_iterations")
        or primary.get("rubric_max_iterations")
        or skill_data.get("rubric_max_iterations")
        or QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS,
        default=QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS,
        minimum=1,
        maximum=QUALITY_REVIEW_MAX_ITERATIONS,
    )
    declared_rubric = str(
        merged_policy.get("rubric")
        or primary.get("rubric")
        or skill_data.get("rubric")
        or ""
    ).strip()
    rubric = declared_rubric if triggered else ""
    if not rubric and triggered:
        rubric = "\n".join(f"- {item['statement']}" for item in criteria if item["source_kind"] != "platform")
    readback_criteria = [
        item
        for item in criteria
        if item.get("evidence_requirement") == "readback"
        and item.get("source_kind") != "platform"
    ]
    readback_required = bool(triggered and readback_criteria)
    readback_config = _mapping(merged_policy.get("readback"))
    required_readback_tool_keys = [
        str(item).strip()
        for item in _as_list(readback_config.get("required_tool_refs"))
        if str(item or "").strip()
    ]
    required_readback_tool_keys = list(dict.fromkeys(required_readback_tool_keys))
    require_all_readback_tools = bool(
        readback_required
        and (
            required_readback_tool_keys
            or readback_config.get("require_all") is True
        )
    )
    enforced_readback_tool_keys = (
        required_readback_tool_keys
        if required_readback_tool_keys
        else (read_only_tool_keys if require_all_readback_tools else [])
    )
    raw_required_tool_args = _mapping(readback_config.get("required_tool_args"))
    required_readback_tool_args = {
        str(tool_key).strip(): dict(arguments)
        for tool_key, arguments in raw_required_tool_args.items()
        if str(tool_key or "").strip() in enforced_readback_tool_keys
        and isinstance(arguments, Mapping)
    }
    if rubric and readback_required:
        rubric = _append_readback_contract(
            rubric,
            criteria=readback_criteria,
            tool_keys=read_only_tool_keys,
            required_tool_keys=enforced_readback_tool_keys,
            required_tool_args=required_readback_tool_args,
        )

    policy: dict[str, Any] = {
        "policy_version": "1",
        "primary_skill_key": primary_key,
        "primary_skill_revision": revision,
        "action": action,
        "supporting_contracts": [
            {
                "skill_key": contract["skill_key"],
                "revision": contract["revision"],
                "criteria": contract["criteria"],
            }
            for contract in supporting_contracts
        ],
        "activation": {
            "mode": activation_mode,
            "triggered": bool(triggered),
            "trigger_reasons": trigger_reasons,
        },
        "criteria": criteria,
        "rubric": rubric,
        "declared_rubric": declared_rubric,
        "readback": {
            "required": readback_required,
            "tool_keys": read_only_tool_keys if readback_required else [],
            "required_tool_keys": (
                enforced_readback_tool_keys if readback_required else []
            ),
            "require_all": require_all_readback_tools,
        },
        "output_contract": output_contract,
        "read_only_tool_keys": read_only_tool_keys,
        "denied_tool_keys": denied_tool_keys,
        "max_iterations": max_iterations,
        "failure_behavior": _failure_behavior(activation_mode, merged_policy),
    }
    if readback_required and required_readback_tool_args:
        policy["readback"]["required_tool_args"] = required_readback_tool_args
    canonical = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    policy["policy_hash"] = f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"
    return policy


def _append_readback_contract(
    rubric: str,
    *,
    criteria: list[dict[str, Any]],
    tool_keys: list[str],
    required_tool_keys: list[str],
    required_tool_args: Mapping[str, Mapping[str, Any]],
) -> str:
    lines = [rubric.rstrip(), "", "运行时独立回读契约："]
    lines.extend(
        (
            f"- 标准 ID：{item['id']}；"
            f"取证方式：独立回读；标准：{item['statement']}"
        )
        for item in criteria
    )
    if tool_keys:
        lines.append(f"- 本轮只读回读工具：{', '.join(tool_keys)}")
        if required_tool_keys:
            lines.append(
                "- 本轮强制回读工具："
                f"{', '.join(required_tool_keys)}。质检 Agent 必须逐个成功调用并依据其结果判断；"
                "任一工具不可用、失败、分页未读完或未返回标准所需的实际事实时，对应标准不得判为通过。"
            )
            required_calls = []
            for tool_key in required_tool_keys:
                arguments = required_tool_args.get(tool_key)
                if not arguments:
                    continue
                rendered = ", ".join(
                    f"{name}={value}"
                    for name, value in arguments.items()
                )
                required_calls.append(f"{tool_key}({rendered})")
            if required_calls:
                lines.append(
                    "- 强制回读参数："
                    + ", ".join(required_calls)
                    + "。参数不匹配的调用不计为完成回读。"
                )
        else:
            lines.append(
                "- 对上述 readback 标准，质检 Agent 必须在本轮质检中独立调用至少一个相关只读工具，并依据工具结果判断；不得只复述主 Agent 的工具结果。"
            )
    else:
        lines.append(
            "- 本轮没有可用的只读回读工具；不得把 readback 标准判为通过，必须明确说明依据缺口。"
        )
    return "\n".join(lines)


def normalize_quality_criteria(
    raw: Any,
    *,
    skill_key: str,
    revision: str,
    source_kind: str,
) -> list[dict[str, Any]]:
    """Normalize old string criteria and new structured criteria alike."""

    values = raw if isinstance(raw, list) else ([raw] if raw else [])
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if isinstance(item, Mapping):
            statement = str(item.get("statement") or item.get("text") or "").strip()
            criterion_id = str(item.get("id") or item.get("name") or "").strip()
            label = str(item.get("label") or "").strip()
            severity = str(item.get("severity") or "blocker").strip().lower()
            evidence = str(item.get("evidence_requirement") or "transcript").strip().lower()
        else:
            statement = str(item or "").strip()
            criterion_id = ""
            label = ""
            severity = "blocker"
            evidence = "transcript"
        if not statement:
            continue
        normalized.append(
            {
                "id": criterion_id or f"{source_kind}_{skill_key}_{index + 1}",
                "label": label or f"质检标准 {index + 1}",
                "statement": statement,
                "source_kind": source_kind,
                "source_skill_key": skill_key,
                "source_revision": revision,
                "severity": severity if severity in {"blocker", "warning"} else "blocker",
                "evidence_requirement": evidence
                if evidence in {"transcript", "readback", "deterministic_result"}
                else "transcript",
            }
        )
    return normalized


def quality_policy_triggered(
    *,
    entry: Any,
    skill_pack: Mapping[str, Any],
    primary_policy: Mapping[str, Any],
    activation_mode: str | None = None,
    action: str | None = None,
) -> tuple[bool, list[str]]:
    """Evaluate only explicit, deterministic trigger signals."""

    mode = activation_mode or str(primary_policy.get("mode") or "disabled").strip().lower()
    if mode == "required":
        return True, ["mode_required"]
    if mode == "disabled":
        return False, []
    trigger = _mapping(primary_policy.get("trigger"))
    current_action = action or _entry_action(entry)
    reasons: list[str] = []
    if _quality_requested(entry):
        reasons.append("explicit_quality_request")
    actions = {str(item).strip() for item in _as_list(trigger.get("actions")) if str(item).strip()}
    if current_action and current_action in actions:
        reasons.append("action_declared")
    active_supporting = _active_supporting_keys(skill_pack)
    if trigger.get("when_multiple_active_contracts") is True and active_supporting:
        reasons.append("multiple_active_contracts")
    if trigger.get("when_multi_resource") is True and _multi_resource_context(skill_pack):
        reasons.append("multi_resource_context")
    return bool(reasons), reasons


def compile_quality_tool_keys(
    *, skill_pack: Mapping[str, Any], tool_pack: Mapping[str, Any]
) -> tuple[list[str], list[str]]:
    """Return `(allowed, denied)` from the already-scoped Harness tool pack."""

    tool_data = dict(tool_pack or {})
    definitions = tool_data.get("definitions") if isinstance(tool_data.get("definitions"), Mapping) else {}
    all_keys = [str(key).strip() for key in (tool_data.get("tool_keys") or []) if str(key).strip()]
    quality_policy = _mapping(skill_pack.get("quality_policy"))
    readback = _mapping(quality_policy.get("readback"))
    policy_refs = [
        *_as_list(readback.get("tool_refs")),
        *_as_list(readback.get("required_tool_refs")),
    ]
    configured_refs = list(
        dict.fromkeys(
            str(item).strip() for item in policy_refs if str(item).strip()
        )
    )
    configured_ref_set = set(configured_refs)
    allowed: list[str] = []
    denied: list[str] = []
    evaluation_keys = [
        *all_keys,
        *[key for key in configured_refs if key not in set(all_keys)],
    ]
    for key in evaluation_keys:
        if key not in configured_ref_set:
            denied.append(key)
            continue
        definition = definitions.get(key) if isinstance(definitions, Mapping) else None
        definition = dict(definition) if isinstance(definition, Mapping) else {}
        operation = str(definition.get("operation_type") or "").strip().lower()
        explicit_mutation = definition.get("mutates_business_state")
        layer = str(definition.get("tool_layer") or "").strip().lower()
        eligible = bool(
            definition
            and operation in _ALLOWED_READ_OPERATIONS
            and isinstance(explicit_mutation, bool)
            and explicit_mutation is False
            and bool(definition.get("enabled_for_harness", True))
            and bool(definition.get("langchain_compatible", True))
            and not bool(definition.get("contains_llm_call", False))
            and not bool(definition.get("requires_confirmation", False))
            and layer not in _DENIED_TOOL_LAYERS
        )
        if eligible:
            allowed.append(key)
        else:
            denied.append(key)

    priority = {key: index for index, key in enumerate(configured_refs)}
    allowed.sort(key=lambda key: (priority.get(key, len(priority)), key))
    return list(dict.fromkeys(allowed)), list(dict.fromkeys(denied))


def _criteria_from_package(
    primary: Mapping[str, Any],
    skill_pack: Mapping[str, Any],
    *,
    merged_policy: Mapping[str, Any],
    skill_key: str,
    revision: str,
) -> list[dict[str, Any]]:
    criteria_raw = merged_policy.get("criteria")
    if criteria_raw is None:
        criteria_raw = primary.get("rubric_criteria") or primary.get("quality_gates")
    if criteria_raw is None and skill_key == str(skill_pack.get("primary_skill_key") or ""):
        criteria_raw = skill_pack.get("rubric_criteria") or skill_pack.get("quality_gates")
    criteria = normalize_quality_criteria(
        criteria_raw,
        skill_key=skill_key,
        revision=revision,
        source_kind="skill_criteria",
    )
    if not criteria:
        rubric = str(merged_policy.get("rubric") or primary.get("rubric") or skill_pack.get("rubric") or "").strip()
        criteria = normalize_quality_criteria(
            [rubric] if rubric else [],
            skill_key=skill_key,
            revision=revision,
            source_kind="skill_rubric",
        )
    return criteria


def _supporting_contracts(
    packages: list[dict[str, Any]], *, skill_data: Mapping[str, Any], primary_key: str
) -> list[dict[str, Any]]:
    active = set(_active_supporting_keys(skill_data))
    result: list[dict[str, Any]] = []
    for package in packages:
        key = str(package.get("skill_key") or "").strip()
        if not key or key == primary_key or key not in active:
            continue
        policy = _mapping(package.get("quality_policy"))
        support = policy.get("support_criteria")
        if not support:
            continue
        revision = str(package.get("revision") or "").strip()
        result.append(
            {
                "skill_key": key,
                "revision": revision,
                "criteria": normalize_quality_criteria(
                    support,
                    skill_key=key,
                    revision=revision,
                    source_kind="support_criteria",
                ),
            }
        )
    return result


def _platform_criteria() -> list[dict[str, Any]]:
    return normalize_quality_criteria(
        list(PLATFORM_QUALITY_CRITERIA),
        skill_key="platform",
        revision="platform-v1",
        source_kind="platform",
    )


def _failure_behavior(mode: str, policy: Mapping[str, Any]) -> dict[str, Any]:
    explicit = _mapping(policy.get("failure_behavior"))
    return {
        "blocking": bool(explicit.get("blocking", mode == "required")),
        "on_grader_error": str(
            explicit.get("on_grader_error")
            or ("block" if mode == "required" else "review_unavailable")
        ),
        "on_max_iterations": str(
            explicit.get("on_max_iterations")
            or ("block" if mode == "required" else "review_failed")
        ),
    }


def _primary_package(packages: list[dict[str, Any]], primary_key: str) -> dict[str, Any]:
    for package in packages:
        if str(package.get("skill_key") or "").strip() == primary_key:
            return package
    return packages[0] if packages else {}


def _entry_action(entry: Any) -> str:
    if isinstance(entry, Mapping):
        structured = entry.get("structured_input") if isinstance(entry.get("structured_input"), Mapping) else {}
        return str(entry.get("action") or structured.get("action") or "").strip()
    structured = getattr(entry, "structured_input", None)
    structured = structured if isinstance(structured, Mapping) else {}
    return str(getattr(entry, "action", "") or structured.get("action") or "").strip()


def _quality_requested(entry: Any) -> bool:
    values: list[Any] = []
    if isinstance(entry, Mapping):
        values.extend([entry.get("runtime_options"), entry.get("structured_input")])
    else:
        values.extend([getattr(entry, "runtime_options", None), getattr(entry, "structured_input", None)])
    for value in values:
        if isinstance(value, Mapping) and value.get("quality_review_requested") is True:
            return True
    return False


def _active_supporting_keys(skill_pack: Mapping[str, Any]) -> list[str]:
    values = skill_pack.get("active_supporting_skill_keys")
    if values is None:
        values = skill_pack.get("active_supporting_skills")
    return [str(item).strip() for item in _as_list(values) if str(item).strip()]


def _multi_resource_context(skill_pack: Mapping[str, Any]) -> bool:
    if skill_pack.get("multi_resource") is True:
        return True
    for key in ("datasource_ids", "resource_ids", "selected_resource_ids"):
        values = skill_pack.get(key)
        if isinstance(values, (list, tuple, set)) and len(values) > 1:
            return True
    return False


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))
