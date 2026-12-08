"""兼容旧迁移包中的持久化合并中间表投影。

合并画布计划是逻辑血缘的事实源；旧版本曾把计划物化成 ``staging`` 数据源
（表名通常为 ``ds_composition_*``）。迁移包不能把这一历史实现细节带到目标
项目，否则数据同步前就会出现一份会被误用作真实来源的快照。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Mapping, Sequence


DATASOURCE_KEYS = ("datasource_id", "data_source_id")
DATASOURCE_LIST_KEYS = ("source_datasource_ids", "datasource_ids")
DATASOURCE_REF_KEY = "datasource_ref"
SYNTHETIC_COMPOSITION_FIELDS = frozenset({"composition_source", "source_branch"})


@dataclass(frozen=True)
class CompositionPlanRecord:
    target: str
    plan: dict[str, Any]
    legacy_staging: bool = False


@dataclass
class CompositionPackageAnalysis:
    definitions: list[dict[str, Any]]
    schemas: list[dict[str, Any]]
    model: dict[str, Any]
    mappings: list[dict[str, Any]]
    rows_section: Any
    layout: dict[str, Any]
    plans: list[CompositionPlanRecord]
    legacy_datasource_refs: set[str]
    legacy_tables: set[str]

    @property
    def skipped_datasources(self) -> int:
        return len(self.legacy_datasource_refs)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _datasource_ref(value: Mapping[str, Any]) -> str:
    return _text(value.get(DATASOURCE_REF_KEY))


def _schema_metadata(schema: Mapping[str, Any]) -> dict[str, Any]:
    value = schema.get("semantic_metadata")
    return dict(value) if isinstance(value, Mapping) else {}


def _composition_payload(schema: Mapping[str, Any]) -> dict[str, Any]:
    value = _schema_metadata(schema).get("composition")
    return dict(value) if isinstance(value, Mapping) else {}


def _schema_plan(schema: Mapping[str, Any]) -> dict[str, Any] | None:
    plan = _composition_payload(schema).get("plan")
    if (_looks_like_plan(plan) and len(plan["sources"]) >= 2
            and all(_text(source).partition("::")[0] and _text(source).partition("::")[2]
                    for source in plan["sources"])):
        return copy.deepcopy(dict(plan))
    return None


def _looks_like_plan(value: Any) -> bool:
    return isinstance(value, Mapping) and bool(_text(value.get("target"))) and isinstance(value.get("sources"), list)


def _layout_plan(view: Mapping[str, Any]) -> dict[str, Any] | None:
    nodes = view.get("node_positions")
    if not isinstance(nodes, Mapping):
        nodes = view.get("nodes")
    if isinstance(nodes, Mapping):
        nested = nodes.get("union") or nodes.get("plan")
        if _looks_like_plan(nested):
            return copy.deepcopy(dict(nested))
        if _looks_like_plan(nodes):
            return copy.deepcopy(dict(nodes))
    nested = view.get("union") or view.get("plan")
    if _looks_like_plan(nested):
        return copy.deepcopy(dict(nested))
    if _looks_like_plan(view):
        return copy.deepcopy(dict(view))
    return None


def composition_layout_plans(layout: Any) -> list[dict[str, Any]]:
    if not isinstance(layout, Mapping):
        return []
    plans: list[dict[str, Any]] = []
    seen: set[str] = set()
    for view_key, view in layout.items():
        if _text(view_key) in {"nodes", "viewport", "node_positions"} or not isinstance(view, Mapping):
            continue
        plan = _layout_plan(view)
        target = _text(plan.get("target")) if plan else ""
        if not target or target in seen:
            continue
        seen.add(target)
        plans.append(plan)
    return plans


def _is_view_container(value: Any) -> bool:
    return isinstance(value, Mapping) and any(key in value for key in ("node_positions", "nodes", "viewport"))


def normalize_layout_section(layout: Any, *, include_composition: bool = False) -> dict[str, Any]:
    """统一布局形态；根级 nodes/viewport 视为 default，而不是两个 view_key。"""
    if not isinstance(layout, Mapping) or not layout:
        return {}
    root_nodes = layout.get("node_positions")
    if not isinstance(root_nodes, Mapping):
        root_nodes = layout.get("nodes")
    if isinstance(root_nodes, Mapping):
        nested_views = any(
            _is_view_container(value)
            for key, value in layout.items()
            if _text(key) not in {"nodes", "node_positions", "viewport"}
        )
        if not nested_views:
            viewport = layout.get("viewport") if isinstance(layout.get("viewport"), Mapping) else {}
            return {"default": {"node_positions": copy.deepcopy(dict(root_nodes)), "viewport": copy.deepcopy(dict(viewport))}}
    normalized: dict[str, Any] = {}
    for raw_key, raw_view in layout.items():
        view_key = _text(raw_key)
        if view_key in {"nodes", "viewport", "node_positions"} or not isinstance(raw_view, Mapping):
            continue
        if view_key.startswith("manual-union-v1-") and not include_composition:
            continue
        nodes = raw_view.get("node_positions")
        if not isinstance(nodes, Mapping):
            nodes = raw_view.get("nodes")
        viewport = raw_view.get("viewport")
        if not isinstance(nodes, Mapping) and not isinstance(viewport, Mapping):
            continue
        normalized[view_key] = {
            "node_positions": copy.deepcopy(dict(nodes if isinstance(nodes, Mapping) else {})),
            "viewport": copy.deepcopy(dict(viewport if isinstance(viewport, Mapping) else {})),
        }
    return normalized



def remap_plan_sources(plan: Mapping[str, Any], resolver: Any) -> dict[str, Any]:
    payload = copy.deepcopy(dict(plan))
    sources = list(payload.get("sources") or [])
    if len(sources) < 2:
        raise ValueError("合并计划至少需要两个来源表")
    rewritten: list[str] = []
    for item in sources:
        source = _text(item)
        token, separator, table = source.partition("::")
        if not separator or not token or not table:
            raise ValueError(f"合并来源格式非法：{source}")
        resolved = resolver(token)
        if resolved is None:
            raise ValueError(f"合并来源无法在当前项目解析：{source}")
        rewritten.append(f"{resolved}::{table}")
    payload["sources"] = rewritten
    return payload


def _contains_source_reference(value: Any, *, refs: set[str], datasource_ids: set[int], tables: set[str]) -> bool:
    if isinstance(value, list):
        return any(_contains_source_reference(item, refs=refs, datasource_ids=datasource_ids, tables=tables) for item in value)
    if not isinstance(value, Mapping):
        return False
    ref = _text(value.get(DATASOURCE_REF_KEY))
    if ref and ref in refs:
        return True
    for key in DATASOURCE_KEYS:
        raw = value.get(key)
        try:
            datasource_id = int(raw) if raw is not None else None
        except (TypeError, ValueError):
            datasource_id = None
        if datasource_id is not None and datasource_id in datasource_ids:
            return True
    for key in DATASOURCE_LIST_KEYS:
        raw_items = value.get(key)
        for raw in raw_items if isinstance(raw_items, list) else []:
            try:
                datasource_id = int(raw)
            except (TypeError, ValueError):
                continue
            if datasource_id in datasource_ids:
                return True
    table = _text(value.get("table_name"))
    has_source = ref or any(value.get(key) is not None for key in DATASOURCE_KEYS)
    if not has_source and table and table in tables:
        return True
    return any(
        _contains_source_reference(item, refs=refs, datasource_ids=datasource_ids, tables=tables)
        for item in value.values()
    )


def _strip_model_sources(
    model: Mapping[str, Any], *, refs: set[str], datasource_ids: set[int], tables: set[str],
) -> dict[str, Any]:
    payload = copy.deepcopy(dict(model))
    for entity in payload.get("classes") or []:
        if not isinstance(entity, dict):
            continue
        entity_refs = entity.get("source_refs")
        if _contains_source_reference(entity_refs, refs=refs, datasource_ids=datasource_ids, tables=tables):
            entity["source_refs"] = []
            entity.pop("identity_rule", None)
            entity["source_datasource_ids"] = []
        attributes = []
        for attribute in entity.get("attributes") or []:
            if not isinstance(attribute, dict):
                attributes.append(attribute)
                continue
            attr_key = _text(attribute.get("attr_key") or attribute.get("name") or attribute.get("name_en")).casefold()
            source_refs = attribute.get("source_field_refs")
            if _contains_source_reference(source_refs, refs=refs, datasource_ids=datasource_ids, tables=tables):
                if attr_key in SYNTHETIC_COMPOSITION_FIELDS:
                    continue
                attribute.pop("source_field_refs", None)
            attributes.append(attribute)
        entity["attributes"] = attributes
    return payload


def _filter_rows(rows_section: Any, legacy_refs: set[str]) -> Any:
    if not isinstance(rows_section, Mapping) or not legacy_refs:
        return copy.deepcopy(rows_section)
    payload = copy.deepcopy(dict(rows_section))
    original_rows = payload.get("rows", [])
    if not isinstance(original_rows, list):
        return payload  # 由行分区校验器报告格式错误。
    rows = []
    for row in original_rows:
        if isinstance(row, Mapping) and _text(row.get(DATASOURCE_REF_KEY)) in legacy_refs:
            continue
        rows.append(row)
    payload["rows"] = rows
    if isinstance(payload.get("counts"), Mapping):
        payload["counts"] = {ref: count for ref, count in payload["counts"].items() if ref not in legacy_refs}
    completeness = payload.get("completeness")
    if isinstance(completeness, dict) and isinstance(completeness.get("sources"), list):
        sources = [source for source in completeness["sources"] if source.get(DATASOURCE_REF_KEY) not in legacy_refs]
        completeness["sources"] = sources
        completeness["complete"] = all(source.get("complete") is True for source in sources)
        payload["data_mode"] = "full_snapshot" if completeness["complete"] else "schema_only"
        payload["estimated_bytes"] = sum(source.get("exported_bytes", 0) for source in sources)
    if payload.get("snapshot_digest"):
        from services.ontology_package.row_snapshot import snapshot_digest

        if payload["snapshot_digest"] != snapshot_digest(original_rows):
            raise ValueError("迁移包中的数据记录校验失败，请重新获取迁移包。")
        payload["snapshot_digest"] = snapshot_digest(rows)
    return payload


def _plan_source_ids(plan: Mapping[str, Any]) -> list[str]:
    result: list[str] = []
    for item in plan.get("sources") or []:
        token = _text(item).split("::", 1)[0]
        if token:
            result.append(token)
    return result


def plan_source_ids(plan: Mapping[str, Any]) -> list[int]:
    result: list[int] = []
    for token in _plan_source_ids(plan):
        try:
            value = int(token)
        except (TypeError, ValueError):
            continue
        if value > 0:
            result.append(value)
    return result


def key_fields_from_identity(entity: Mapping[str, Any]) -> list[str]:
    return _key_fields_from_identity(entity)


def _key_fields_from_identity(entity: Mapping[str, Any]) -> list[str]:
    refs = entity.get("source_refs")
    identities: list[Mapping[str, Any]] = []
    if isinstance(refs, Mapping):
        identities.append(refs)
    if isinstance(refs, list):
        identities.extend(item for item in refs if isinstance(item, Mapping))
    for item in identities:
        rule = item.get("identity_rule") if isinstance(item.get("identity_rule"), Mapping) else item
        fields = [_text(field) for field in (rule.get("source_key_fields") or []) if _text(field)]
        fields = [field for field in fields if field not in SYNTHETIC_COMPOSITION_FIELDS]
        if fields:
            return fields
    return []


def _enrich_plan_key_fields(plan: Mapping[str, Any], schema: Mapping[str, Any] | None, entity: Mapping[str, Any] | None) -> dict[str, Any]:
    payload = copy.deepcopy(dict(plan))
    if payload.get("key_fields"):
        payload["key_fields"] = [field for field in payload.get("key_fields") or [] if _text(field) not in SYNTHETIC_COMPOSITION_FIELDS]
        return payload
    candidates: list[str] = []
    if schema is not None:
        dataset = _schema_metadata(schema).get("dataset")
        if isinstance(dataset, Mapping):
            candidates.extend(_text(field) for field in (dataset.get("key_fields") or []))
        candidates.extend(_text(field) for field in (_composition_payload(schema).get("key_fields") or []))
    if not any(candidates) and entity is not None:
        candidates.extend(_key_fields_from_identity(entity))
    candidates = [field for field in candidates if field and field not in SYNTHETIC_COMPOSITION_FIELDS]
    if candidates:
        payload["key_fields"] = list(dict.fromkeys(candidates))
    return payload


def analyze_composition_package(
    *, definitions: Sequence[Mapping[str, Any]], schemas: Sequence[Mapping[str, Any]],
    model: Mapping[str, Any], mappings: Sequence[Mapping[str, Any]],
    rows_section: Any = None, layout: Any = None,
) -> CompositionPackageAnalysis:
    definitions_copy = [copy.deepcopy(dict(item)) for item in definitions if isinstance(item, Mapping)]
    schemas_copy = [copy.deepcopy(dict(item)) for item in schemas if isinstance(item, Mapping)]
    mappings_copy = [copy.deepcopy(dict(item)) for item in mappings if isinstance(item, Mapping)]
    model_copy = copy.deepcopy(dict(model)) if isinstance(model, Mapping) else {}
    schemas_by_ref: dict[str, list[dict[str, Any]]] = {}
    for schema in schemas_copy:
        ref = _datasource_ref(schema)
        if ref:
            schemas_by_ref.setdefault(ref, []).append(schema)
    legacy_refs: set[str] = set()
    for definition in definitions_copy:
        ref = _datasource_ref(definition)
        if (ref and _text(definition.get("type")).lower() == "staging"
                and _all_tables_have_composition_plans(schemas_by_ref.get(ref, []), model_copy)):
            legacy_refs.add(ref)
    legacy_tables = {
        _text(schema.get("table_name"))
        for schema in schemas_copy
        if _datasource_ref(schema) in legacy_refs and _text(schema.get("table_name"))
    }
    classes = [item for item in (model_copy.get("classes") or []) if isinstance(item, Mapping)]
    class_by_target: dict[str, Mapping[str, Any]] = {}
    for entity in classes:
        for key in (entity.get("class_name"), entity.get("entity_key"), entity.get("class_alias")):
            if _text(key):
                class_by_target.setdefault(_text(key), entity)
    plans_by_target: dict[str, CompositionPlanRecord] = {}
    def add_plan(plan: Mapping[str, Any], *, legacy: bool) -> None:
        target = _text(plan.get("target"))
        if not target:
            return
        schema = next((
            item for item in schemas_copy
            if _datasource_ref(item) in legacy_refs
            and _text((_schema_plan(item) or {}).get("target")) == target
        ), None)
        enriched = _enrich_plan_key_fields(plan, schema, class_by_target.get(target))
        previous = plans_by_target.get(target)
        if previous is None or (legacy and not previous.legacy_staging):
            plans_by_target[target] = CompositionPlanRecord(target=target, plan=enriched, legacy_staging=legacy)
    for schema in schemas_copy:
        if _datasource_ref(schema) in legacy_refs:
            plan = _schema_plan(schema)
            if plan:
                add_plan(plan, legacy=True)
    for plan in composition_layout_plans(layout):
        target = _text(plan.get("target"))
        entity = class_by_target.get(target)
        legacy = bool(
            legacy_refs
            and entity is not None
            and _contains_source_reference(
                entity.get("source_refs"), refs=legacy_refs, datasource_ids=set(), tables=legacy_tables,
            )
        )
        add_plan(plan, legacy=legacy)
    cleaned_model = _strip_model_sources(model_copy, refs=legacy_refs, datasource_ids=set(), tables=legacy_tables)
    cleaned_mappings = [
        item for item in mappings_copy
        if not _contains_source_reference(item, refs=legacy_refs, datasource_ids=set(), tables=legacy_tables)
    ]
    filtered_definitions = [item for item in definitions_copy if _datasource_ref(item) not in legacy_refs]
    filtered_schemas = [item for item in schemas_copy if _datasource_ref(item) not in legacy_refs]
    return CompositionPackageAnalysis(
        definitions=filtered_definitions,
        schemas=filtered_schemas,
        model=cleaned_model,
        mappings=cleaned_mappings,
        rows_section=_filter_rows(rows_section, legacy_refs),
        layout=normalize_layout_section(layout, include_composition=False),
        plans=list(plans_by_target.values()),
        legacy_datasource_refs=legacy_refs,
        legacy_tables=legacy_tables,
    )


def _all_tables_have_composition_plans(schemas: Sequence[Mapping[str, Any]], model: Mapping[str, Any]) -> bool:
    """只有全部表都能对应到本体对象的合并定义，才可以替换整个来源。"""
    targets = {
        _text(entity.get(key))
        for entity in model.get("classes") or [] if isinstance(entity, Mapping)
        for key in ("class_name", "entity_key", "class_alias")
    } - {""}
    plans = [_schema_plan(schema) for schema in schemas]
    planned_targets = {_text(plan.get("target")) for plan in plans if plan}
    return bool(plans) and all(plans) and len(planned_targets) == len(plans) and planned_targets <= targets


def legacy_datasource_ids_from_assets(*, datasources: Sequence[Any], schemas: Sequence[Mapping[str, Any]], model: Mapping[str, Any]) -> set[int]:
    """导入导出共用的合并快照识别规则。"""
    schemas_by_id: dict[int, list[Mapping[str, Any]]] = {}
    for schema in schemas:
        try:
            datasource_id = int(schema.get("data_source_id") or schema.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if datasource_id > 0:
            schemas_by_id.setdefault(datasource_id, []).append(schema)
    result: set[int] = set()
    for datasource in datasources:
        datasource_id = int(getattr(datasource, "id", 0) or 0)
        if (_text(getattr(datasource, "type", None)).lower() == "staging"
                and _all_tables_have_composition_plans(schemas_by_id.get(datasource_id, []), model)):
            result.add(datasource_id)
    return result


def _referenced_datasource_ids(value: Any) -> set[int]:
    result: set[int] = set()
    if isinstance(value, list):
        for item in value:
            result.update(_referenced_datasource_ids(item))
        return result
    if not isinstance(value, Mapping):
        return result
    for key in DATASOURCE_KEYS:
        try:
            datasource_id = int(value.get(key) or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if datasource_id > 0:
            result.add(datasource_id)
    for key in DATASOURCE_LIST_KEYS:
        for item in value.get(key) or [] if isinstance(value.get(key), list) else []:
            try:
                datasource_id = int(item)
            except (TypeError, ValueError):
                continue
            if datasource_id > 0:
                result.add(datasource_id)
    for item in value.values():
        result.update(_referenced_datasource_ids(item))
    return result


def prune_stale_composition_source_refs(model: Mapping[str, Any]) -> dict[str, Any]:
    """去掉逻辑合并对象的属性上仍指向已删除 staging 的旧来源证据。"""
    payload = copy.deepcopy(dict(model))
    for entity in payload.get("classes") or []:
        if not isinstance(entity, dict):
            continue
        source_refs = entity.get("source_refs")
        rules = source_refs if isinstance(source_refs, list) else [source_refs]
        is_composition = False
        for ref in rules:
            if not isinstance(ref, Mapping):
                continue
            rule = ref.get("identity_rule") if isinstance(ref.get("identity_rule"), Mapping) else ref
            if isinstance(ref.get("composition"), Mapping) or (
                isinstance(rule, Mapping)
                and str(rule.get("strategy") or rule.get("rule_type") or "").strip().lower() == "multi_table_merge"
            ):
                is_composition = True
                break
        if not is_composition:
            continue
        branch_ids = _referenced_datasource_ids(source_refs)
        if not branch_ids:
            continue
        for attribute in entity.get("attributes") or []:
            if not isinstance(attribute, dict):
                continue
            ref_ids = _referenced_datasource_ids(attribute.get("source_field_refs"))
            if ref_ids - branch_ids:
                attribute.pop("source_field_refs", None)
    return payload

def clean_internal_model_sources(model: Mapping[str, Any], *, datasource_ids: set[int], tables: set[str]) -> dict[str, Any]:
    return _strip_model_sources(model, refs=set(), datasource_ids=datasource_ids, tables=tables)


def filter_internal_mapping_definitions(
    mappings: Sequence[Mapping[str, Any]], *, datasource_ids: set[int], tables: set[str],
) -> list[dict[str, Any]]:
    return [
        copy.deepcopy(dict(item)) for item in mappings
        if isinstance(item, Mapping)
        and not _contains_source_reference(item, refs=set(), datasource_ids=datasource_ids, tables=tables)
    ]


def plan_schema_records(*, datasources: Sequence[Any], schemas: Sequence[Mapping[str, Any]], model: Mapping[str, Any]) -> list[CompositionPlanRecord]:
    classes = [item for item in (model.get("classes") or []) if isinstance(item, Mapping)]
    class_by_target: dict[str, Mapping[str, Any]] = {}
    for entity in classes:
        for key in (entity.get("class_name"), entity.get("entity_key"), entity.get("class_alias")):
            if _text(key):
                class_by_target.setdefault(_text(key), entity)
    by_id = {int(getattr(item, "id", 0) or 0) for item in datasources}
    records: dict[str, CompositionPlanRecord] = {}
    for schema in schemas:
        try:
            datasource_id = int(schema.get("data_source_id") or schema.get("datasource_id") or 0)
        except (TypeError, ValueError):
            datasource_id = 0
        if datasource_id not in by_id:
            continue
        plan = _schema_plan(schema)
        target = _text((plan or {}).get("target"))
        if not plan or not target:
            continue
        records[target] = CompositionPlanRecord(
            target=target,
            plan=_enrich_plan_key_fields(plan, schema, class_by_target.get(target)),
            legacy_staging=True,
        )
    return list(records.values())


__all__ = [
    "CompositionPackageAnalysis",
    "CompositionPlanRecord",
    "analyze_composition_package",
    "clean_internal_model_sources",
    "composition_layout_plans",
    "filter_internal_mapping_definitions",
    "legacy_datasource_ids_from_assets",
    "key_fields_from_identity",
    "normalize_layout_section",
    "plan_source_ids",
    "plan_schema_records",
    "prune_stale_composition_source_refs",
    "remap_plan_sources",
]
