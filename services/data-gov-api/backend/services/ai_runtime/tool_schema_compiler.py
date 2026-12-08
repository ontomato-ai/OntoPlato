"""Compile canonical ToolGateway schemas into provider-facing tool schemas.

The JSON schema stored with a tool is the execution contract.  It may contain
runtime-injected fields and compatibility metadata that are useful to the
gateway but only add noise to a model call.  This module creates a detached,
provider-facing view without mutating or weakening the canonical contract.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any


# These values are supplied by ``ToolContext``/``ToolGateway._build_payload``.
# They must not be requested from the model, and keeping them in the wire
# schema makes models repeatedly echo internal routing state.
RUNTIME_INJECTED_FIELDS = frozenset(
    {
        "project_id",
        "user_id",
        "current_user_id",
        "conversation_id",
        "execution_id",
        "source_message_id",
        "mutation_denied_by_user",
        "_governed_model_prompts",
        "module",
        "stage",
        "workspace_root",
        "allowed_memory_scopes",
        "_tool_attempts",
        "_explicit_tool_arg_keys",
        "_registered_tool_keys",
        "runtime_progress_callback",
        "knowledge_scope_authorized",
        "internal_call",
    }
)


# Pydantic/provider metadata is useful for local validation but does not help
# a model decide how to call a tool.  The canonical schema remains untouched.
_MODEL_SCHEMA_DROP_KEYS = frozenset(
    {
        "$schema",
        "$id",
        "$comment",
        "title",
        "default",
        "examples",
        "example",
        "deprecated",
        "readOnly",
        "writeOnly",
    }
)


# Canonical ToolGateway schemas may preserve compatibility fields that should
# not be advertised to a model. These controls are consumed only while
# projecting the detached provider-facing schema and never leave the runtime.
_MODEL_SCHEMA_CONTROL_KEYS = frozenset(
    {
        "x-model-hidden",
        "x-model-required",
    }
)


def compile_model_tool_schema(
    schema: dict[str, Any] | None,
) -> dict[str, Any]:
    """Return a compact model-facing schema.

    Only provider noise and runtime-owned root fields are removed; nested
    business structure and descriptions stay intact.  Keeping one canonical
    schema avoids drift between execution and model contracts.
    """

    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    compiled = _compile_node(schema, root=True)
    if not isinstance(compiled, dict):
        return {"type": "object", "properties": {}}
    compiled.setdefault("type", "object")
    return compiled


def _compile_node(value: Any, *, root: bool = False) -> Any:
    if isinstance(value, list):
        return [_compile_node(item) for item in value]
    if not isinstance(value, dict):
        return deepcopy(value)

    result: dict[str, Any] = {}
    for key, child in value.items():
        if key in _MODEL_SCHEMA_DROP_KEYS or key in _MODEL_SCHEMA_CONTROL_KEYS:
            continue
        if key == "description":
            description = " ".join(str(child or "").split())
            if description:
                result[key] = description
            continue
        if key == "properties" and isinstance(child, dict):
            result[key] = {
                str(name): _compile_node(item)
                for name, item in child.items()
                if not (root and str(name) in RUNTIME_INJECTED_FIELDS)
                and not (
                    isinstance(item, dict)
                    and item.get("x-model-hidden") is True
                )
            }
            continue
        if key == "required" and isinstance(child, list):
            required = [
                str(name)
                for name in child
                if not (root and str(name) in RUNTIME_INJECTED_FIELDS)
            ]
            if required:
                result[key] = required
            continue
        if key in {"items", "additionalProperties", "propertyNames", "contains"}:
            result[key] = _compile_node(child)
            continue
        if key in {"anyOf", "oneOf", "allOf", "prefixItems"} and isinstance(child, list):
            result[key] = [_compile_node(item) for item in child]
            continue
        if key in {"$defs", "definitions"} and isinstance(child, dict):
            result[key] = {
                str(name): _compile_node(item) for name, item in child.items()
            }
            continue
        result[key] = deepcopy(child)

    properties = result.get("properties")
    visible_property_names = set(properties) if isinstance(properties, dict) else set()
    model_required = value.get("x-model-required")
    if isinstance(model_required, list):
        result["required"] = [
            str(name)
            for name in model_required
            if str(name) in visible_property_names
        ]
    elif isinstance(result.get("required"), list) and visible_property_names:
        result["required"] = [
            str(name)
            for name in result["required"]
            if str(name) in visible_property_names
        ]

    # Empty ``required``/``properties`` are noise and are rejected by a few
    # provider adapters when combined with strict mode.
    if not result.get("properties"):
        result.pop("properties", None)
    if not result.get("required"):
        result.pop("required", None)
    return result


def runtime_schema_for_validation(schema: dict[str, Any] | None) -> dict[str, Any]:
    """Make runtime-owned fields optional for the local argument model.

    ToolGateway injects these fields after the model call.  Keeping their
    properties in the execution model preserves compatibility for direct
    callers, while removing them from ``required`` lets a model omit them.
    """

    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    result = _resolve_local_refs(schema, root=schema, ref_stack=())
    # References have been expanded for the dynamic Pydantic model. Keeping
    # the definition catalog would only duplicate a potentially large schema
    # in the local cache; the provider-facing projection still retains the
    # canonical compact ``$defs``/``$ref`` form.
    result.pop("$defs", None)
    result.pop("definitions", None)
    required = [
        str(name)
        for name in result.get("required") or []
        if str(name) not in RUNTIME_INJECTED_FIELDS
    ]
    if required:
        result["required"] = required
    else:
        result.pop("required", None)
    return result


def _resolve_local_refs(
    value: Any,
    *,
    root: dict[str, Any],
    ref_stack: tuple[str, ...],
) -> Any:
    """Expand local JSON Schema references for runtime argument validation.

    ``DeepAgentsToolAdapter`` builds a dynamic Pydantic model from this view.
    A node containing only ``$ref`` has no local ``type`` and was previously
    miscompiled as ``str``.  Keeping resolution here makes the canonical Tool
    schema the single fact source for both provider exposure and execution.
    """

    if isinstance(value, list):
        return [
            _resolve_local_refs(item, root=root, ref_stack=ref_stack)
            for item in value
        ]
    if not isinstance(value, dict):
        return deepcopy(value)

    reference = value.get("$ref")
    if isinstance(reference, str):
        if reference in ref_stack:
            chain = " -> ".join((*ref_stack, reference))
            raise ValueError(f"Tool JSON Schema contains a cyclic local reference: {chain}")
        target = _resolve_json_pointer(root, reference)
        if not isinstance(target, dict):
            raise ValueError(f"Tool JSON Schema reference cannot be resolved: {reference}")
        resolved = _resolve_local_refs(
            target,
            root=root,
            ref_stack=(*ref_stack, reference),
        )
        siblings = {key: child for key, child in value.items() if key != "$ref"}
        if siblings:
            resolved.update(
                _resolve_local_refs(
                    siblings,
                    root=root,
                    ref_stack=ref_stack,
                )
            )
        return resolved

    result: dict[str, Any] = {}
    for key, child in value.items():
        if key in {"$defs", "definitions"}:
            # The raw catalog remains available through ``root`` while nested
            # references are expanded. It is removed from the returned root.
            result[key] = deepcopy(child)
            continue
        result[key] = _resolve_local_refs(
            child,
            root=root,
            ref_stack=ref_stack,
        )
    return result


def _resolve_json_pointer(root: dict[str, Any], reference: str) -> Any:
    """Resolve one RFC 6901 local pointer from the canonical Tool schema."""

    if reference == "#":
        return root
    if not reference.startswith("#/"):
        return None
    current: Any = root
    for raw_part in reference[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current
