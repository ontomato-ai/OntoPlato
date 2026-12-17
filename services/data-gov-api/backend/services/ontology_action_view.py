"""Strict product projections over one released Action; legacy blueprints are unchanged."""
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

ACTION_VIEW = "action-view/v1"
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ActionRef(_Strict):
    kind: Literal["action"]
    key: Label


class ActionPage(_Strict):
    key: Label
    title: Label
    capabilities: list[ActionRef] = Field(min_length=1, max_length=1)


class ActionView(_Strict):
    schema_version: Literal["action-view/v1"]
    pages: list[ActionPage] = Field(min_length=1, max_length=1)


def action_index(registry):
    """Never infer ownership from the live object, a page label, or list order."""
    from services.ontology_capability_executor import normalize_capability_binding
    from services.ontology_service_catalog import capability_runtime_contract_digest

    from services.ontology_registry_service import _capability_projection, _entity_items, _items, _key

    # The public catalogue deduplicates declarations for display. Validate the
    # original release instead so conflicting mirrors cannot silently win.
    snapshot = registry.get("snapshot") or {}
    objects = set()
    declarations = defaultdict(list)
    conflicts = set()
    for raw in _items(snapshot.get("actions")):
        item = _capability_projection(raw, "actions")
        declarations[item.get("action_key")].append(item)
    for obj in _entity_items(snapshot):
        owner = _key(obj, ("entity_key", "class_name", "name_en", "name"))
        objects.add(owner)
        for raw in _items(obj.get("actions")):
            item = _capability_projection(raw, "actions")
            if item.get("entity_key") and item["entity_key"] != owner:
                conflicts.add(item.get("action_key"))
            item["entity_key"] = owner
            declarations[item.get("action_key")].append(item)
    index = {}
    for key, items in declarations.items():
        owners = {item["entity_key"] for item in items if item.get("entity_key")}
        if not key or key in conflicts or len(owners) != 1 or not owners.issubset(objects):
            continue
        if any(str(item.get("status", "")).lower() not in {"active", "published", "ready"} for item in items):
            continue
        digests = {capability_runtime_contract_digest(item, kind="action") for item in items}
        if len(digests) != 1:
            continue
        item = items[0]
        try:
            normalize_capability_binding(item.get("execution_binding"), capability_kind="action")
        except (TypeError, ValueError):
            continue
        index[key] = {"entity_key": next(iter(owners)), "action_key": key,
                      "label": item.get("name_zh") or item.get("name_en") or key, "digest": next(iter(digests))}
    return index


def validate_view(definition, registry=None):
    from services.ontology_manager_runtime import OntologyBindingError

    try:
        view = ActionView.model_validate(definition)
    except ValidationError as exc:
        raise OntologyBindingError("操作页只接受标题、页面标识和一个 Action 引用，不允许内联逻辑") from exc
    key = view.pages[0].capabilities[0].key
    if registry is not None and key not in action_index(registry):
        raise OntologyBindingError(f"绑定的发布版本没有归属明确、已启用且有执行绑定的 Action：{key}")
    return view.model_dump()
