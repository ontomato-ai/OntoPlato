"""Persist object-composition lineage without materializing an intermediate dataset.

The canvas plan is the source of truth. Each source branch remains a real source
table and each output attribute gets a branch-local executable mapping. At sync
time the existing ``multi_table_merge`` identity contract emits one object per
source row, with a stable branch token injected into the identity expression.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update

from app.models import (
    AuditLog,
    DataSource,
    OntologyAttribute,
    OntologyEntity,
    OntologyFieldMapping,
    OntologyGraphLayout,
)
from app.models.mapping_rule_canvas import OntologyMappingRuleVersion
from app.time_utils import utc_now
from app.services.mapping_value_executor import canonical_type
from services.object_composition import CompositionError, _target_mapping_state, mapping_is_active, plan_digest, view_key
from services.ontology_repository import _is_generated_identity_attribute, _stable_object_type_uid
from services.platform_object_id import platform_identity_rule

COMPOSITION_LINEAGE_OPERATION = "materialize_object_composition"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _branch_id(source: str) -> str:
    return "branch_" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _source_parts(source: str) -> tuple[int, str]:
    parts = _text(source).split("::", 1)
    if len(parts) != 2 or not parts[1].strip():
        raise CompositionError(f"合并来源格式非法：{source}")
    try:
        datasource_id = int(parts[0])
    except (TypeError, ValueError) as exc:
        raise CompositionError(f"合并来源数据源 ID 非法：{source}") from exc
    if datasource_id <= 0:
        raise CompositionError(f"合并来源数据源 ID 非法：{source}")
    return datasource_id, parts[1].strip()


def normalize_join_plan(plan: Mapping[str, Any], key_fields: Any = None) -> dict[str, Any]:
    """归一化执行计划，画布草稿在预览时不会被改写。"""
    sources = plan.get("sources")
    if not isinstance(sources, list) or len(sources) < 2 or any(not isinstance(source, str) for source in sources):
        raise CompositionError("逻辑连接至少需要两张明确的来源表")
    if len(set(map(_source_parts, sources))) != len(sources):
        raise CompositionError("来源表不能重复")
    raw_columns = plan.get("columns")
    if not isinstance(raw_columns, list) or not raw_columns:
        raise CompositionError("逻辑连接必须声明输出列")
    if plan.get("constants"):
        raise CompositionError("分支常量仅用于按行合并")
    columns = []
    names = set()
    for raw in raw_columns:
        if not isinstance(raw, Mapping):
            raise CompositionError("连接输出列必须为对象")
        name = _text(raw.get("name"))
        if not name or name.casefold() in names:
            raise CompositionError("连接输出列名不能为空或重复")
        names.add(name.casefold())
        projection = raw.get("projection")
        inputs = raw.get("inputs")
        if inputs is not None and (
            not isinstance(inputs, list) or len(inputs) != len(sources)
            or any(value is not None and not isinstance(value, str) for value in inputs)
        ):
            raise CompositionError(f"连接输出列「{name}」的输入分支与来源表数量不一致")
        if projection is not None:
            if not isinstance(projection, Mapping) or projection.get("table") not in sources or not _text(projection.get("field")):
                raise CompositionError(f"连接输出列「{name}」缺少明确的投影来源表和字段")
            branch = sources.index(projection["table"])
            field = _text(projection["field"])
        else:
            wired = [(index, _text(value)) for index, value in enumerate(inputs or []) if _text(value)]
            if len(wired) != 1:
                raise CompositionError(f"连接输出列「{name}」必须指定一个来源分支及字段")
            branch, field = wired[0]
        aligned = [field if index == branch else None for index in range(len(sources))]
        if inputs is not None and [(_text(value) or None) for value in inputs] != aligned:
            raise CompositionError(f"连接输出列「{name}」的 projection 与 inputs 不一致")
        rules = raw.get("inputRules")
        if rules in (None, []):
            rules = [None] * len(sources)
        if not isinstance(rules, list) or len(rules) != len(sources) or any(
            rule is not None and (index != branch or not isinstance(rule, Mapping))
            for index, rule in enumerate(rules)
        ):
            raise CompositionError(f"连接输出列「{name}」的入线规则与来源分支不一致")
        columns.append({**raw, "name": name, "projection": {"table": sources[branch], "field": field},
                        "inputs": aligned, "inputRules": rules})
    declared_keys = plan.get("key_fields")
    if declared_keys and key_fields and declared_keys != key_fields:
        raise CompositionError("组合计划与请求声明的 key_fields 不一致")
    keys = declared_keys or key_fields
    if not isinstance(keys, list) or not keys or any(not isinstance(key, str) or not key.strip() for key in keys):
        raise CompositionError("逻辑连接必须声明非空 key_fields")
    keys = [key.strip() for key in keys]
    if len(keys) != len(set(keys)):
        raise CompositionError("逻辑连接的 key_fields 不得重复")
    result = {**plan, "kind": "join", "key_fields": keys, "columns": columns}
    _normalized_joins(result, sources)
    _branch_key_fields(result, _join_driver_index(result, sources))
    return result


def join_preview_plan_digest(plan: Mapping[str, Any], *, project_id: int, ontology_id: int) -> str:
    from services.modeling_operation_feedback import _signing_key

    body = f"object-composition-join-preview/v1:{project_id}:{ontology_id}:{plan_digest(dict(plan))}"
    return hmac.new(_signing_key(), body.encode("utf-8"), hashlib.sha256).hexdigest()


def _normalize_union_plan(plan, key_fields):
    sources = plan.get("sources")
    if not isinstance(sources, list) or not 2 <= len(sources) <= 16 or any(not isinstance(s, str) for s in sources):
        raise CompositionError("逻辑合并需要 2 至 16 张明确的来源表")
    if len(set(map(_source_parts, sources))) != len(sources):
        raise CompositionError("来源表不能重复")
    if plan.get("joins") or plan.get("grouping"):
        raise CompositionError("逻辑 UNION 不支持连接条件或聚合")
    declared_keys = plan.get("key_fields")
    if declared_keys and key_fields and declared_keys != key_fields:
        raise CompositionError("组合计划与请求声明的 key_fields 不一致")
    keys = declared_keys or key_fields
    if not isinstance(keys, list) or not keys or any(not isinstance(k, str) or not k.strip() for k in keys):
        raise CompositionError("逻辑合并必须声明非空 key_fields")
    keys = [k.strip() for k in keys]
    if len(keys) != len(set(keys)):
        raise CompositionError("逻辑合并的 key_fields 不得重复")
    columns = plan.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= 512:
        raise CompositionError("缺少中间表字段或列数超过 512")
    normalized = []
    for column in columns:
        if not isinstance(column, Mapping) or not isinstance(column.get("name"), str) or not _text(column["name"]):
            raise CompositionError("合并输出列必须有明确名称")
        inputs = column.get("inputs")
        rules = column.get("inputRules") or [None] * len(sources)
        if not isinstance(inputs, list) or len(inputs) != len(sources) or any(
            value is not None and not isinstance(value, str) for value in inputs
        ):
            raise CompositionError("每个合并列必须按来源表顺序声明输入")
        if not isinstance(rules, list) or len(rules) != len(sources) or any(
            rule is not None and (not _text(value) or not isinstance(rule, Mapping))
            for value, rule in zip(inputs, rules)
        ) or (column.get("outputRule") is not None and not isinstance(column["outputRule"], Mapping)):
            raise CompositionError("合并输出列的规则与来源分支不一致")
        normalized.append({**column, "name": _text(column["name"]),
                           "inputs": [_text(value) or None for value in inputs], "inputRules": rules})
    constants = plan.get("constants") or {}
    if not isinstance(constants, Mapping) or any(
        not _text(name) or not isinstance(values, list) or len(values) != len(sources)
        or any(value is not None and type(value) not in (str, int, float, bool) for value in values)
        for name, values in constants.items()
    ):
        raise CompositionError("合并常量必须为与来源顺序对应的标量")
    names = [column["name"] for column in normalized] + list(constants)
    if len({name.casefold() for name in names}) != len(names) or "composition_source" in {name.casefold() for name in names}:
        raise CompositionError("合并输出列重复或使用保留名称 composition_source")
    result = {**plan, "kind": "union", "columns": normalized, "constants": constants, "key_fields": keys}
    for col in normalized:
        if col["name"] in keys and (col.get("outputRule") or {}).get("mode") not in (None, "direct"):
            raise CompositionError(f"业务键 {col['name']} 不得使用计算结果")
    for index in range(len(sources)):
        _branch_key_fields(result, index)
    return result


def _branch_key_fields(plan: Mapping[str, Any], branch_index: int) -> list[str]:
    key_fields = [_text(field) for field in (plan.get("key_fields") or []) if _text(field)]
    if not key_fields:
        raise CompositionError("逻辑合并必须声明非空 key_fields")
    result: list[str] = []
    for key in key_fields:
        column = next((item for item in (plan.get("columns") or []) if _text(item.get("name")) == key), None)
        inputs = column.get("inputs") if isinstance(column, Mapping) else None
        value = _text(inputs[branch_index]) if isinstance(inputs, list) and branch_index < len(inputs) else ""
        if not value:
            raise CompositionError(f"来源分支 {branch_index + 1} 缺少业务键字段 {key} 的输入")
        rules = column.get("inputRules") or []
        rule = rules[branch_index] if branch_index < len(rules) else None
        key_rules = [rule, column.get("outputRule")] if plan.get("kind") == "join" else [rule]
        if any(item and item.get("mode") not in (None, "direct") for item in key_rules):
            raise CompositionError(f"业务键 {key} 使用了计算结果。请生成数据集，再将结果列选为身份字段")
        result.append(value)
    return result


def _join_driver_index(plan: Mapping[str, Any], sources: list[str]) -> int:
    right_steps = [index for index, join in enumerate(plan.get('joins') or [])
                   if isinstance(join, Mapping) and join.get('type') == 'right']
    if not right_steps:
        return 0
    if right_steps != [0]:
        raise CompositionError('连接链后续步骤的右外连接请先生成数据集，再选择稳定键映射对象')
    # 首步 A RIGHT JOIN B 与 B LEFT JOIN A 等价，后续连接仍按原顺序加入。
    return 1


def _normalized_joins(plan: Mapping[str, Any], sources: list[str], *, preserve_right=False) -> list[dict[str, Any]]:
    result = []
    configured = plan.get("joins") or []
    if not isinstance(configured, list) or len(configured) != len(sources) - 1:
        raise CompositionError("请为每张加入的表配置连接条件")
    for index, item in enumerate(configured, 1):
        if not isinstance(item, Mapping) or item.get("leftTable") not in sources[:index]:
            raise CompositionError(f"第 {index} 组连接必须引用已加入的左表")
        if item.get("type") not in {"left", "inner", "right"}:
            raise CompositionError(f"第 {index} 组连接方式无效")
        if item.get("rightTable") not in (None, sources[index]):
            raise CompositionError(f"第 {index} 组连接的右表与来源顺序不一致")
        join = {**dict(item), "rightTable": sources[index]}
        if join.get('type') == 'right':
            _join_driver_index(plan, sources)
        conditions = join.pop("conditions", []) or []
        if not isinstance(conditions, list) or len(conditions) > 15:
            raise CompositionError("每组连接最多支持 16 条等值条件")
        for raw in [join, *conditions]:
            if not isinstance(raw, Mapping):
                raise CompositionError("连接条件必须为对象")
            condition = {
                "type": join["type"], "leftTable": join.get("leftTable"), "rightTable": join["rightTable"],
                "leftField": raw.get("leftField"), "rightField": raw.get("rightField"),
            }
            if not all(_text(condition[key]) for key in ("leftField", "rightField")):
                raise CompositionError(f"请补全第 {index} 组关联字段")
            rules = {}
            types = {}
            for side in ("left", "right"):
                reference = raw.get(side + "RuleRef")
                rules[side] = raw.get(side + "Rule")
                if not reference:
                    continue
                branch = sources.index(condition[side + "Table"])
                column = next((column for column in plan.get("columns", []) if column.get("name") == reference), None)
                inputs = (column or {}).get("inputs") or []
                input_rules = (column or {}).get("inputRules") or []
                if (branch >= len(inputs) or inputs[branch] != condition[side + "Field"]
                        or branch >= len(input_rules) or not input_rules[branch]
                        or input_rules[branch].get("mode") in (None, "direct")):
                    raise CompositionError(f"连接引用的入线规则「{reference}」已变化，请重新选择")
                rules[side] = input_rules[branch]
                types[side] = canonical_type(column.get("type") or "string")
            if any(rules.values()):
                from services.relationship_key_projection import build_key_projection, comparison_domain, projection_fields

                target_type = _text(raw.get("comparisonType")) or next(iter(types.values()), "string")
                domains = set()
                for side in ("left", "right"):
                    field = _text(condition[side + "Field"])
                    side_type = types.get(side) or target_type
                    domains.add(comparison_domain(side_type))
                    steps = _steps_for_rule(rules[side], target_type=side_type)
                    projection = build_key_projection(
                        {"_mapping_ir": {"execution_plan": steps}},
                        field=field, target_type=side_type, source_fields=projection_fields(field, steps),
                        allow_table_lookup=True,
                    )
                    if projection is None:
                        raise CompositionError(f"第 {index} 组连接的{side}侧处理不能直接同步，请先生成数据集")
                    condition[side + "_projection"] = projection
                if len(domains) != 1 or None in domains:
                    raise CompositionError(f"第 {index} 组连接两端比较类型不一致")
            if condition['type'] == 'right' and not preserve_right:
                # The context reader preserves the driver. Reverse the pair before freezing it.
                condition['type'] = 'left'
                for suffix in ('Table', 'Field', '_projection'):
                    left, right = 'left' + suffix, 'right' + suffix
                    if left in condition:
                        condition[left], condition[right] = condition[right], condition[left]
            result.append(condition)
    return result


def _steps_for_rule(rule: Any, *, target_type: str) -> list[dict[str, Any]]:
    from services.canvas_composition_dataset import RowRule

    if not isinstance(rule, Mapping) or rule.get("mode") in (None, "direct"):
        return []
    mode = rule.get("mode")
    params = dict(rule.get("params") or {})
    if mode == "compound":
        steps = params.get("steps")
    else:
        if mode == "type_cast":
            params["target_type"] = params.get("target_type") or params.pop("to_type", None) or target_type
        elif mode == "enum_map" and "enum_mappings" in params:
            params["mapping"] = params.pop("enum_mappings")
        elif mode == "json_extract" and "json_path" in params:
            params["path"] = params.pop("json_path")
        steps = [{"type": mode, "params": params}]
    try:
        compiled = RowRule(target_type=target_type, steps=steps)
    except ValueError as exc:
        raise CompositionError(str(exc)) from exc
    return [step.model_dump() for step in compiled.steps]


def _join_column_steps(column: Mapping[str, Any], branch: int, *, target_type: str) -> list[dict[str, Any]]:
    rules = column.get("inputRules") or []
    steps = []
    for rule in (rules[branch] if branch < len(rules) else None, column.get("outputRule")):
        if rule is not None and not isinstance(rule, Mapping):
            raise CompositionError(f"连接输出列「{column.get('name')}」的规则必须为对象")
        steps.extend(_steps_for_rule(rule, target_type=target_type))
    return steps


def _composition_rule_rows(plan: Mapping[str, Any], *, target_entity: OntologyEntity, attributes: list[OntologyAttribute],
                           preserve_unwired_nulls: bool = False) -> list[dict[str, Any]]:
    sources = [_text(item) for item in (plan.get("sources") or []) if _text(item)]
    if len(sources) < 2:
        raise CompositionError("逻辑合并至少需要两个来源表")
    kind = _text(plan.get("kind") or "union").lower()
    if kind not in {"union", "join"}:
        raise CompositionError(f"不支持的合并方式：{kind}")
    attributes_by_alias: dict[str, OntologyAttribute] = {}
    for attribute in attributes:
        for alias in (attribute.attr_key, attribute.name_en, attribute.name_zh):
            key = _text(alias).casefold()
            if key:
                attributes_by_alias.setdefault(key, attribute)
    source_lookup: dict[str, dict[str, Any]] = {}
    for branch_index, source in enumerate(sources):
        datasource_id, table_name = _source_parts(source)
        source_lookup[source] = {
            "branch_id": _branch_id(source),
            "branch_index": branch_index,
            "branch_alias": f"c{branch_index}",
            "source": source,
            "datasource_id": datasource_id,
            "table_name": table_name,
        }
    driver_index = _join_driver_index(plan, sources) if kind == 'join' else 0
    driver = source_lookup[sources[driver_index]]
    joins = _normalized_joins(plan, sources) if kind == "join" else []
    rows: list[dict[str, Any]] = []
    seen_targets: set[tuple[int, str]] = set()

    def append_rule(*, branch: Mapping[str, Any], attr_key: str, attribute: OntologyAttribute,
                    source_field: str, steps: list[dict[str, Any]]) -> None:
        composition = {
            "contract": "object-composition-lineage/v1",
            "kind": kind,
            "composition_key": view_key(_text(plan.get("target"))),
            "plan_digest": plan_digest(dict(plan)),
            "target": _text(plan.get("target")),
            "key_fields": list(plan.get("key_fields") or []),
            "sources": list(source_lookup.values()),
            "driver_branch_id": driver["branch_id"],
            "driver_alias": driver["branch_alias"],
            "joins": joins,
            **branch,
            "source": {"datasource_id": branch["datasource_id"], "table_name": branch["table_name"],
                       "field_name": source_field},
        }
        # Join rules are grouped under the driver scan. Their real branch fields
        # are carried in composition.source and resolved from the joined context.
        scan_branch = driver if kind == "join" else branch
        rows.append({
            "mapping_key": "composition_" + hashlib.sha256(
                f"{composition['composition_key']}:{branch['branch_id']}:{attr_key}".encode("utf-8")
            ).hexdigest()[:48],
            "datasource_id": branch["datasource_id"],
            "table_name": branch["table_name"],
            "field_name": source_field,
            "scan_datasource_id": scan_branch["datasource_id"],
            "scan_table_name": scan_branch["table_name"],
            "attribute": attribute,
            "target_type": canonical_type(attribute.data_type),
            "steps": steps,
            "composition": composition,
            "source_constants": {"composition_source": branch["branch_id"]} if kind == "union" else {},
        })

    if kind == "union":
        constants = plan.get("constants") if isinstance(plan.get("constants"), Mapping) else {}
        for branch_index, source in enumerate(sources):
            branch = source_lookup[source]
            for column in plan.get("columns") or []:
                if not isinstance(column, Mapping):
                    continue
                attr_key = _text(column.get("target"))
                if not attr_key or (branch_index, attr_key) in seen_targets:
                    continue
                attribute = attributes_by_alias.get(attr_key.casefold())
                if attribute is None:
                    continue
                inputs = column.get("inputs") if isinstance(column.get("inputs"), list) else []
                source_field = _text(inputs[branch_index]) if branch_index < len(inputs) else ""
                steps = _union_column_steps(column, branch_index, target_type=canonical_type(attribute.data_type))
                if not source_field and preserve_unwired_nulls:
                    steps = [{"type": "fixed_value", "params": {"value": None}}, *steps]
                source_field = source_field or _branch_key_fields(plan, branch_index)[0]
                seen_targets.add((branch_index, attr_key))
                append_rule(branch=branch, attr_key=attr_key, attribute=attribute,
                            source_field=source_field, steps=steps)
            for target_key, values in constants.items():
                if not isinstance(values, list) or branch_index >= len(values) or (branch_index, _text(target_key)) in seen_targets:
                    continue
                attribute = attributes_by_alias.get(_text(target_key).casefold())
                if attribute is None:
                    continue
                seen_targets.add((branch_index, _text(target_key)))
                append_rule(branch=branch, attr_key=_text(target_key), attribute=attribute,
                            source_field=_branch_key_fields(plan, branch_index)[0],
                            steps=[{"type": "fixed_value", "params": {"value": values[branch_index]}}])
    else:
        source_by_key = dict(source_lookup)
        for column in plan.get("columns") or []:
            if not isinstance(column, Mapping):
                continue
            attr_key = _text(column.get("target"))
            if not attr_key or (0, attr_key) in seen_targets:
                continue
            attribute = attributes_by_alias.get(attr_key.casefold())
            projection = column.get("projection") if isinstance(column.get("projection"), Mapping) else {}
            source_key = _text(projection.get("table"))
            branch = source_by_key.get(source_key)
            if attribute is None or branch is None:
                continue
            index = branch["branch_index"]
            inputs = column.get("inputs") or []
            source_field = _text(inputs[index]) if index < len(inputs) else _text(projection.get("field"))
            if not source_field:
                continue
            steps = _join_column_steps(column, index, target_type=canonical_type(column.get("type") or attribute.data_type))
            seen_targets.add((0, attr_key))
            append_rule(branch=branch, attr_key=attr_key, attribute=attribute,
                        source_field=source_field, steps=steps)
    if not rows:
        raise CompositionError("合并计划没有可落到本体属性的输出字段")
    return rows


def _union_column_steps(column, index, *, target_type):
    rules = column.get("inputRules") or []
    steps = []
    for rule in (rules[index] if index < len(rules) else None, column.get("outputRule")):
        steps.extend(_steps_for_rule(rule, target_type=target_type))
    return steps


async def _validate_native_sources(db, project_id, plan, rows):
    from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES, ONLINE_STRUCTURED_SOURCE_TYPES, normalize_datasource_type
    from services.mapping_lookup import table_lookup_source
    from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard
    from services.relationship_key_projection import projection_fields

    sources = plan["sources"]
    join = plan["kind"] == "join"
    refs = set()

    def collect(source, field=None, steps=()):
        ds, table = _source_parts(source)
        refs.update((ds, table, name) for name in projection_fields(field, steps) if name)
        for step in steps:
            lookup = table_lookup_source(step["params"]) if step["type"] == "lookup_map" else None
            if lookup:
                refs.update((lookup.datasource_id, lookup.table_ref or lookup.table, name)
                            for name in (*lookup.match_fields, lookup.return_field))

    driver = _join_driver_index(plan, sources) if join else 0
    for index, source in enumerate(sources):
        ds, table = _source_parts(source)
        refs.add((ds, table, ""))
        if not join or index == driver:
            for field in _branch_key_fields(plan, index):
                collect(source, field)
    if join:
        for condition in _normalized_joins(plan, sources):
            for side in ("left", "right"):
                projection = condition.get(side + "_projection") or {}
                collect(condition[side + "Table"], condition[side + "Field"], projection.get("execution_plan") or [])
    for column in plan["columns"]:
        for index, source in enumerate(sources):
            field = column["inputs"][index]
            if join and not field:
                continue
            compiler = _join_column_steps if join else _union_column_steps
            steps = compiler(column, index, target_type=canonical_type(column.get("type") or "string"))
            collect(source, field, steps)
    for row in rows:
        collect(f"{row['datasource_id']}::{row['table_name']}", row["field_name"], row["steps"])
    scope = await OntologyModelingScopeGuard(db).validate_refs(
        project_id=project_id, read_only=True,
        refs=[{"datasource_id": ds, "table_name": table, "field_name": field} for ds, table, field in sorted(refs)],
    )
    structured = LOCAL_STRUCTURED_SOURCE_TYPES | ONLINE_STRUCTURED_SOURCE_TYPES
    allowed_ids = {item.datasource_id for item in scope.inventory if item.target_type == "datasource"
                   and normalize_datasource_type(item.resource_snapshot.get("datasource_type")) in structured}
    if any(ds not in allowed_ids for ds, _, _ in refs):
        raise CompositionError("逻辑组合仅支持已登记的结构化数据源")
    return scope


def _is_composition_mapping(mapping):
    semantic = (mapping.raw_payload or {}).get("semantic_mapping") or {}
    return semantic.get("source_lineage_type") == "object_composition"


@dataclass
class _NativePlanState:
    model: Any
    plan: dict
    entity: OntologyEntity | None
    attributes: list[OntologyAttribute]
    mappings: list[OntologyFieldMapping]
    rows: list[dict]
    stale_keys: list[str]
    feedback: dict


async def _native_plan_state(db, payload, conversation, *, lock=False):
    from app.models import Project
    from services.active_ontology import resolve_active_ontology
    from services.modeling_identity_feedback import preview_identity_edits
    from services.modeling_operation_feedback import _signing_key, lock_modeling_write
    from services.ontology_locks import ATTRIBUTE, ENTITY, assert_not_locked, attribute_target_key

    project_id, ontology_id, actor = conversation.project_id, payload["ontology_id"], conversation.user_id
    target = payload["composition_target"]
    key = view_key(target)
    if lock:
        await lock_modeling_write(db, project_id, ontology_id)
        await db.get(Project, project_id, populate_existing=True)
    active = await resolve_active_ontology(db, project_id)
    if lock and active:
        await db.refresh(active)
    if active is None or active.id != ontology_id or active.status not in {"draft", "approved", "published"}:
        raise CompositionError("当前可编辑本体已变化，请刷新后核对")
    query = select(OntologyGraphLayout).where(
        OntologyGraphLayout.project_id == project_id, OntologyGraphLayout.ontology_id == ontology_id,
        OntologyGraphLayout.view_key == key,
    )
    stored = await db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
    prior = (stored.node_positions or {}).get("union") if stored else None
    stored_digest = plan_digest(prior) if prior else None
    plan = payload.get("composition_plan")
    if plan is None:
        plan = prior
    if not isinstance(plan, Mapping) or plan.get("target") != target:
        raise CompositionError("缺少目标对象对应的组合计划")
    if lock and prior and plan != prior and payload.get("expected_composition_digest") != stored_digest:
        raise CompositionError("共享组合草稿已变化，请读取最新草稿后再修改")
    kind = plan.get("kind", "union")
    if kind not in ("union", "join"):
        raise CompositionError("逻辑组合仅支持 UNION 或 JOIN")
    normalizer = normalize_join_plan if kind == "join" else _normalize_union_plan
    if kind == "join":
        from services.canvas_composition_dataset import MAX_SOURCES

        if not isinstance(plan.get("sources"), list) or len(plan["sources"]) > MAX_SOURCES:
            raise CompositionError(f"逻辑连接最多支持 {MAX_SOURCES} 张表")
        if not isinstance(plan.get("columns"), list) or len(plan["columns"]) > 128 or plan.get("grouping"):
            raise CompositionError("逻辑连接最多支持 128 列且不支持聚合")
    plan = normalizer(plan, payload.get("key_fields"))
    targets = [column["target"] for column in plan["columns"] if column.get("target")] + list(plan.get("constants") or {})
    if not targets or any(not isinstance(item, str) or not item.strip() or item.strip().casefold() == "object_id" for item in targets):
        raise CompositionError("至少连接一个业务属性，不能映射平台生成的 object_id")
    if len({item.strip().casefold() for item in targets}) != len(targets):
        raise CompositionError("每个目标属性只能接一次")
    entity, attributes, mappings = await _target_mapping_state(
        db, project_id=project_id, ontology_id=ontology_id, target=target, lock=lock,
    )
    rows = _composition_rule_rows(plan, target_entity=entity, attributes=attributes,
                                  preserve_unwired_nulls=True) if entity else []
    affected_ids = {row["attribute"].id for row in rows}
    if entity and any(_is_generated_identity_attribute(row["attribute"]) for row in rows):
        raise CompositionError("平台生成的身份属性不能作为业务映射目标")
    binding_keys = {(row["composition"]["branch_index"] if kind == "union" else 0, row["attribute"].id) for row in rows}
    if len(binding_keys) != len(rows):
        raise CompositionError("每个目标属性只能接一次")
    if entity:
        aliases = {_text(alias).casefold() for attr in attributes for alias in (attr.attr_key, attr.name_en, attr.name_zh)}
        if any(item.strip().casefold() not in aliases for item in targets):
            raise CompositionError("组合计划引用不存在的目标属性")
    scope = await _validate_native_sources(db, project_id, plan, rows)
    affected = [item for item in mappings if item.attribute_id in affected_ids or _is_composition_mapping(item)]
    stale_keys = sorted({_text(item.mapping_key) for item in affected if item.attribute_id in affected_ids
                         and not item.scope_suppressed and not _is_composition_mapping(item)})
    attr_by_id = {attr.id: attr for attr in attributes}
    visible_fields = {(item.datasource_id, table, item.field_name)
                      for item in scope.inventory if item.target_type == "field" and not scope.is_excluded(item.resource_key)
                      for table in (item.table_name, item.table_ref)}
    details = []
    for item in affected:
        entry = {"mapping_key": item.mapping_key, "attribute_key": attr_by_id[item.attribute_id].attr_key,
                 "active": mapping_is_active(item)}
        if (item.datasource_id, item.table_name, item.field_name) in visible_fields:
            entry.update(datasource_id=item.datasource_id, table_name=item.table_name, field_name=item.field_name)
        details.append(entry)
    identity_impact, branch_refs, touched = None, None, set()
    if entity:
        touched = affected_ids | {item.attribute_id for item in affected} | {
            attr.id for attr in attributes if _is_generated_identity_attribute(attr)
            or _text(attr.attr_key or attr.name_en).casefold() in {"composition_source", "source_branch"}
        }
        await assert_not_locked(db, ontology_id=ontology_id, targets=[(ENTITY, target), *(
            (ATTRIBUTE, attribute_target_key(target, attr_by_id[attr_id].attr_key)) for attr_id in sorted(touched)
        )])
        if (entity.governance_spec or {}).get("core_locked"):
            raise CompositionError("目标对象核心已锁定")
        _rule, branch_refs = _build_identity(plan, entity=entity, target=target, project_id=project_id)
        identity_impact = await preview_identity_edits(db, project_id, ontology_id, [
            {"entity_key": target, "source_refs": branch_refs, "_replace_source_refs": True},
        ])
    replace = bool(payload.get("replace_existing_mappings"))
    effect = plan_digest({
        "project": project_id, "ontology": ontology_id, "actor": actor, "status": active.status,
        "plan": plan_digest(plan), "stored": stored_digest, "replace": replace,
        "scope": scope.scope_hash, "entity": [entity.id, entity.platform_identity_uid, entity.source_refs] if entity else None,
        "mappings": [[item.id, item.datasource_id, item.table_name, item.field_name, item.status, item.scope_suppressed, item.raw_payload,
                      item.updated_at.isoformat() if item.updated_at else None] for item in affected],
        "details": details, "rows": [[row["mapping_key"], row["attribute"].id, row["target_type"], row["steps"]] for row in rows],
        "attributes": [[attr.id, attr.attr_key, attr.data_type, attr.source_field_refs] for attr in attributes if attr.id in touched],
        "identity_impact": identity_impact, "identity_proposal": branch_refs,
    })
    receipt = hmac.new(_signing_key(), f"native-object-composition-preview/v1:{effect}".encode(), hashlib.sha256).hexdigest()
    feedback = {
        "kind": kind, "evidence_scope": "metadata_only" if kind == "union" else "bounded_execution",
        "plan_digest": plan_digest(plan), "stored_digest": stored_digest, "preview_plan_digest": receipt,
        "source_tables": [{"datasource_id": ds, "table_name": table} for ds, table in map(_source_parts, plan["sources"])],
        "key_fields": plan["key_fields"], "object_exists": entity is not None,
        "disposition": "needs_object" if entity is None else "needs_decision" if stale_keys and not replace else "ready",
        "affected_mappings": [item["mapping_key"] for item in details], "affected_mapping_details": details,
        "requires_existing_mapping_replacement": bool(stale_keys), "identity_impact": identity_impact,
    }
    return _NativePlanState(active, plan, entity, attributes, mappings, rows, stale_keys, feedback)


async def _save_native_logical_composition(db, payload, conversation):
    state = await _native_plan_state(db, payload, conversation, lock=True)
    receipt = payload.get("expected_preview_plan_digest")
    if not isinstance(receipt, str) or not hmac.compare_digest(receipt.encode(), state.feedback["preview_plan_digest"].encode()):
        raise CompositionError("组合计划或影响已变化，须重新预览并确认")
    target = payload["composition_target"]
    if state.stale_keys and not payload.get("replace_existing_mappings"):
        return ({"success": True, "op": COMPOSITION_LINEAGE_OPERATION, "outcome": "needs_confirmation",
                 "target": target, "plan_digest": plan_digest(state.plan), "stale_mapping_keys": state.stale_keys,
                 "requires_existing_mapping_replacement": True,
                 "effects": {"logical_plan": "not_saved", "existing_mappings": "active"},
                 "message": "替换已有直接映射需要预览并取得用户确认。"}, "needs_action", True)
    if state.model.status != "draft":
        state.model.status = "draft"
    return await _persist_logical_composition(
        db, payload, conversation, conversation.project_id, state.model.id, target, state.plan,
        state.entity, state.attributes, state.mappings, state.rows,
    )


async def _save_layout(db, *, project_id: int, ontology_id: int, target: str, plan: Mapping[str, Any]) -> None:
    key = view_key(target)
    stored = await db.scalar(select(OntologyGraphLayout).where(
        OntologyGraphLayout.project_id == int(project_id),
        OntologyGraphLayout.ontology_id == int(ontology_id),
        OntologyGraphLayout.view_key == key,
    ).with_for_update())
    if stored is None:
        db.add(OntologyGraphLayout(project_id=int(project_id), ontology_id=int(ontology_id),
                                   view_key=key, node_positions={"union": dict(plan)}, viewport={}))
    else:
        stored.node_positions = {**(stored.node_positions or {}), "union": dict(plan)}
    await db.flush()


async def save_logical_composition(
    db, payload: Mapping[str, Any], conversation: Any = None, *, require_preview: bool = False,
) -> tuple[dict[str, Any], str, bool]:
    from app.models import OntologyModel
    from services.modeling_operation_feedback import lock_modeling_write

    conversation_project = getattr(conversation, "project_id", None)
    project_id = int(conversation_project or payload.get("project_id") or 0)
    if payload.get("project_id") and int(payload["project_id"]) != project_id:
        raise CompositionError("组合计划不属于当前会话项目")
    ontology_id = int(payload.get("ontology_id") or 0)
    target = _text(payload.get("composition_target"))
    plan = payload.get("composition_plan")
    replace_existing = bool(payload.get("replace_existing_mappings"))
    if project_id <= 0 or ontology_id <= 0 or not target:
        raise CompositionError("逻辑合并缺少 project_id、ontology_id 或 composition_target")
    await lock_modeling_write(db, project_id)
    if await db.scalar(select(OntologyModel.id).where(
        OntologyModel.id == ontology_id, OntologyModel.project_id == project_id,
    )) is None:
        raise CompositionError("本体不属于当前项目")
    stored = await db.scalar(select(OntologyGraphLayout).where(
        OntologyGraphLayout.project_id == project_id, OntologyGraphLayout.ontology_id == ontology_id,
        OntologyGraphLayout.view_key == view_key(target),
    ).with_for_update())
    prior = (stored.node_positions or {}).get("union") if stored else None
    if plan is None:
        plan = prior
    if not isinstance(plan, Mapping) or _text(plan.get("target")) != target:
        raise CompositionError("缺少目标对象对应的组合计划")
    if prior and plan != prior and payload.get("expected_composition_digest") != plan_digest(prior):
        raise CompositionError("共享组合草稿已变化，请读取最新草稿后再修改")
    plan = dict(plan)
    if plan.get("kind") == "join":
        plan = normalize_join_plan(plan, payload.get("key_fields"))
        if require_preview:
            receipt = payload.get("expected_preview_plan_digest")
            if not isinstance(receipt, str) or not hmac.compare_digest(
                receipt.encode("utf-8"), join_preview_plan_digest(plan, project_id=project_id, ontology_id=ontology_id).encode("ascii"),
            ):
                raise CompositionError("缺少匹配当前 JOIN 计划的预览回执，请重新预览并提交相同计划")
        sources = plan["sources"]
        normalized = _normalized_joins(plan, sources)
        from services.ontology_modeling_source_evidence import OntologyModelingScopeGuard

        refs = []
        for join in normalized:
            for side in ("left", "right"):
                datasource_id, table_name = _source_parts(join[side + "Table"])
                fields = (join.get(side + "_projection") or {}).get("source_fields") or [join[side + "Field"]]
                refs.extend({"datasource_id": datasource_id, "table_name": table_name, "field_name": field}
                            for field in fields)
        from services.relationship_key_projection import projection_fields

        for column in plan["columns"]:
            projection = column["projection"]
            branch = sources.index(projection["table"])
            datasource_id, table_name = _source_parts(projection["table"])
            target_type = canonical_type(column.get("type") or "string")
            steps = _join_column_steps(column, branch, target_type=target_type)
            refs.extend({"datasource_id": datasource_id, "table_name": table_name, "field_name": field}
                        for field in projection_fields(projection["field"], steps))
        await OntologyModelingScopeGuard(db).validate_refs(project_id=project_id, refs=refs, read_only=True)
    elif not plan.get("key_fields") and payload.get("key_fields"):
        plan["key_fields"] = list(payload["key_fields"])
    await _save_layout(db, project_id=project_id, ontology_id=ontology_id, target=target, plan=plan)
    entity, attributes, mappings = await _target_mapping_state(
        db, project_id=project_id, ontology_id=ontology_id, target=target
    )
    if entity is None:
        await db.flush()
        return ({"success": True, "op": COMPOSITION_LINEAGE_OPERATION, "outcome": "needs_object",
                 "target": target, "plan_digest": plan_digest(plan),
                 "effects": {"logical_plan": "saved", "field_mappings": "not_created", "target_object": "missing"},
                 "message": "合并血缘已保存；目标对象尚不存在，尚未生成对象映射。"}, "needs_action", True)
    rows = _composition_rule_rows(plan, target_entity=entity, attributes=list(attributes))
    affected_attributes = {row["attribute"].id for row in rows}

    active_non_composition = [
        item for item in mappings
        if not item.scope_suppressed and item.attribute_id in affected_attributes and not _is_composition_mapping(item)
    ]
    if active_non_composition and not replace_existing:
        keys = sorted({_text(getattr(item, "mapping_key", "")) for item in active_non_composition} - {""})
        await db.flush()
        return ({"success": True, "op": COMPOSITION_LINEAGE_OPERATION, "outcome": "needs_confirmation",
                 "target": target, "plan_digest": plan_digest(plan),
                 "stale_mapping_keys": keys, "requires_existing_mapping_replacement": True,
                 "effects": {"logical_plan": "saved", "existing_mappings": "active", "replacement": "awaiting_confirmation"},
                 "message": "逻辑合并已保存；替换已有直接映射需要用户确认。"}, "needs_action", True)
    return await _persist_logical_composition(
        db, payload, conversation, project_id, ontology_id, target, plan, entity, attributes, mappings, rows,
        layout_saved=True,
    )


async def _persist_logical_composition(
    db, payload, conversation, project_id, ontology_id, target, plan, entity, attributes, mappings, rows,
    *, layout_saved=False,
):
    if not layout_saved:
        await _save_layout(db, project_id=project_id, ontology_id=ontology_id, target=target, plan=plan)
    if entity is None:
        return ({"success": True, "op": COMPOSITION_LINEAGE_OPERATION, "outcome": "needs_object",
                 "target": target, "plan_digest": plan_digest(plan),
                 "effects": {"logical_plan": "saved", "field_mappings": "not_created", "target_object": "missing"},
                 "message": "合并血缘已保存；目标对象尚不存在，尚未生成对象映射。"}, "needs_action", True)
    affected_attributes = {row["attribute"].id for row in rows}
    objects = {int(attribute.id): attribute for attribute in attributes}
    mapping_rows: list[OntologyFieldMapping] = []
    rule_versions: list[OntologyMappingRuleVersion] = []
    now = utc_now()
    for row in rows:
        attribute = objects[int(row["attribute"].id)]
        mapping = await db.scalar(select(OntologyFieldMapping).where(
            OntologyFieldMapping.ontology_id == int(ontology_id),
            OntologyFieldMapping.mapping_key == row["mapping_key"],
        ).with_for_update())
        source_payload = {
            "datasource_id": row["datasource_id"],
            "table_name": row["table_name"],
            "field_name": row["field_name"],
        }
        scan_payload = {
            "datasource_id": row["scan_datasource_id"],
            "table_name": row["scan_table_name"],
            "field_name": row["field_name"],
        }
        target_payload = {
            "entity_key": entity.entity_key,
            "class_name": entity.entity_key,
            "attribute_key": attribute.attr_key,
            "attribute_name": attribute.attr_key,
            "target_type_final": row["target_type"],
        }
        semantic_payload = {
            "mapping_type": "direct",
            "confidence": 1.0,
            "is_manual": True,
            "reasoning_summary": "逻辑合并中间表分支映射",
            "source_lineage_type": "object_composition",
            "composition": row["composition"],
        }
        raw_payload = {"source": source_payload, "source_fields": [source_payload], "target": target_payload,
                       "semantic_mapping": semantic_payload, "audit": {"updated_at": now.isoformat(), "updated_by": "object_composition_lineage"}}
        if mapping is None:
            mapping = OntologyFieldMapping(
                project_id=project_id, ontology_id=ontology_id,
                datasource_id=row["datasource_id"], table_name=row["table_name"], field_name=row["field_name"],
                entity_id=int(entity.id), attribute_id=int(attribute.id), mapping_key=row["mapping_key"],
                mapping_type="direct", confidence=1.0, evidence_refs=[], status=None,
                scope_suppressed=False, raw_payload=raw_payload,
            )
            db.add(mapping)
        else:
            mapping.datasource_id = row["datasource_id"]
            mapping.table_name = row["table_name"]
            mapping.field_name = row["field_name"]
            mapping.entity_id = int(entity.id)
            mapping.attribute_id = int(attribute.id)
            mapping.mapping_type = "direct"
            mapping.scope_suppressed = False
            mapping.scope_suppressed_reason = None
            mapping.raw_payload = raw_payload
            mapping.updated_at = now
        mapping_rows.append(mapping)
        await db.execute(update(OntologyMappingRuleVersion).where(
            OntologyMappingRuleVersion.ontology_id == int(ontology_id),
            OntologyMappingRuleVersion.mapping_definition_id == row["mapping_key"],
            OntologyMappingRuleVersion.status.in_(("ready", "published")),
        ).values(status="retired", updated_at=now))
        version_no = int((await db.scalar(select(func.max(OntologyMappingRuleVersion.version_no)).where(
            OntologyMappingRuleVersion.ontology_id == int(ontology_id),
            OntologyMappingRuleVersion.mapping_definition_id == row["mapping_key"],
        )) or 0)) + 1
        target_ref = {
            "entity_key": entity.entity_key,
            "entity_name": entity.name_zh,
            "attribute_key": attribute.attr_key,
            "attribute_name": attribute.name_zh,
            "field_name": attribute.attr_key,
            "canonical_type": row["target_type"],
        }
        mapping_ir = {
            "mapping_definition_id": row["mapping_key"],
            "version": version_no,
            "status": "ready",
            "mapping_type": "direct",
            "summary": "逻辑合并中间表分支映射",
            "source_refs": [scan_payload],
            "target_ref": target_ref,
            "execution_plan": row["steps"],
            "conditions": [],
            "error_policy": {"on_failure": "quarantine"},
            "validation_policy": {"required_before_publish": False},
            "composition": row["composition"],
        }
        version = OntologyMappingRuleVersion(
            project_id=project_id, ontology_id=ontology_id, mapping_definition_id=row["mapping_key"],
            version_no=version_no, status="ready", summary="逻辑合并中间表分支映射",
            mapping_type="direct", graph_snapshot={"composition": row["composition"]},
            ir_snapshot={"mapping_ir": mapping_ir},
            validation_summary={"status": "not_run", "reason": "logical_composition_static"},
            created_by="object_composition_lineage", created_at=now, updated_at=now,
        )
        db.add(version)
        rule_versions.append(version)
        attribute.source_field_refs = {
            **source_payload,
            "field_type": row["target_type"],
            "source_lineage_type": "object_composition",
            "composition": row["composition"],
        }
    new_keys = {item["mapping_key"] for item in rows}
    for mapping in mappings:
        if _text(mapping.mapping_key) in new_keys or (
            mapping.attribute_id not in affected_attributes and not _is_composition_mapping(mapping)
        ):
            continue
        if not bool(mapping.scope_suppressed):
            mapping.scope_suppressed = True
            mapping.scope_suppressed_reason = "已由逻辑合并中间表血缘接管"
            mapping.scope_suppressed_at = now
    identity_rule, branch_refs = _build_identity(plan, entity=entity, target=target, project_id=project_id)
    primary_ds = identity_rule["datasource_id"]
    primary_table = identity_rule["primary_source_table"]
    primary_keys = identity_rule["source_key_fields"]
    entity.platform_identity_uid = identity_rule["object_type_uid"]
    entity.source_refs = branch_refs
    sources = [_text(item) for item in plan["sources"] if _text(item)]
    entity.source_datasource_ids = sorted({_source_parts(source)[0] for source in sources})
    branch_datasource_ids = set(entity.source_datasource_ids)
    for attribute in attributes:
        attr_key = _text(attribute.attr_key or attribute.name_en).casefold()
        if _is_generated_identity_attribute(attribute):
            attribute.source_field_refs = {
                "datasource_id": primary_ds,
                "table_name": primary_table,
                "field_name": primary_keys[0],
                "field_type": attribute.data_type,
                "identity_rule": identity_rule,
                "source_lineage_type": "object_composition",
                "composition": identity_rule["composition"],
            }
            continue
        if attr_key in {"composition_source", "source_branch"}:
            refs = attribute.source_field_refs if isinstance(attribute.source_field_refs, Mapping) else {}
            fields = refs.get("fields") if isinstance(refs.get("fields"), list) else [refs]
            referenced_ids = set()
            for ref in fields:
                if not isinstance(ref, Mapping):
                    continue
                try:
                    referenced_ids.add(int(ref.get("datasource_id") or ref.get("data_source_id") or 0))
                except (TypeError, ValueError):
                    continue
            if referenced_ids - branch_datasource_ids:
                attribute.source_field_refs = None
    db.add(AuditLog(user_id=payload.get("current_user_id") or getattr(conversation, "user_id", None),
                     action="ontology.composition.lineage_save", module="ontology", resource_type="ontology",
                     resource_id=ontology_id, new_value={"target": target, "plan_digest": plan_digest(plan),
                     "mapping_keys": sorted(new_keys), "branch_ids": [_branch_id(source) for source in sources]}))
    await db.flush()
    return ({"success": True, "op": COMPOSITION_LINEAGE_OPERATION, "outcome": "applied", "target": target,
             "plan_digest": plan_digest(plan), "branch_ids": [_branch_id(source) for source in sources],
             "mapping_count": len(mapping_rows), "rule_version_count": len(rule_versions),
             "identity_rule": identity_rule,
             "next_step": "逻辑合并血缘已保存，未创建持久化中间表数据源。请编译规则并创建发布候选；数据同步时会直接读取 A/B 来源行写入本体。"}, "completed", True)


def _build_identity(plan, *, entity, target, project_id):
    sources = [_text(item) for item in (plan.get("sources") or []) if _text(item)]
    kind = _text(plan.get('kind') or 'union').lower()
    driver_index = _join_driver_index(plan, sources) if kind == 'join' else 0
    primary_ds, primary_table = _source_parts(sources[driver_index])
    primary_keys = _branch_key_fields(plan, driver_index)
    uid = _text(entity.platform_identity_uid)
    if not re.fullmatch(r"objtype_[0-9a-f]{32}", uid):
        uid = _stable_object_type_uid(project_id=project_id, entity_id=int(entity.id))
    identity_rule = {
        "strategy": "multi_table_merge" if kind == "union" else "single_table",
        "rule_type": "multi_table_merge" if kind == "union" else "single_table",
        "object_type_uid": uid,
        "object_id_algorithm": "object_id_v2",
        "primary_source_table": primary_table,
        "datasource_id": primary_ds,
        "source_key_fields": primary_keys,
        "source_constants": {"composition_source": _branch_id(sources[0])} if kind == "union" else {},
        "source_key_mappings": [{
            "datasource_id": _source_parts(source)[0],
            "table_name": _source_parts(source)[1],
            "source_key_fields": _branch_key_fields(plan, index),
            "source_constants": {"composition_source": _branch_id(source)},
            "materialize_rows": True,
        } for index, source in enumerate(sources[1:], 1)] if kind == "union" else [],
        "composition": {"contract": "object-composition-lineage/v1", "kind": kind,
                        "target": target, "plan_digest": plan_digest(plan),
                        "view_key": view_key(target),
                        **({'driver_alias': f'c{driver_index}'} if driver_index else {}),
                        "sources": [{"branch_id": _branch_id(source), "branch_alias": f"c{index}",
                                     "datasource_id": _source_parts(source)[0],
                                     "table_name": _source_parts(source)[1]}
                                    for index, source in enumerate(sources)],
                        "joins": _normalized_joins(plan, sources) if kind == "join" else []},
    }
    identity_rule = platform_identity_rule(identity_rule, uid)
    branch_refs = []
    joins = _normalized_joins(plan, sources) if kind == "join" else []
    for index, source in enumerate(sources):
        datasource_id, table_name = _source_parts(source)
        if index == driver_index:
            field_name = primary_keys[0]
        elif kind == "join":
            field_name = next(join["rightField"] for join in joins if join["rightTable"] == source)
        else:
            field_name = _branch_key_fields(plan, index)[0]
        branch_refs.append({
            "datasource_id": datasource_id,
            "table_name": table_name,
            "field_name": field_name,
        })
    branch_refs[driver_index] = {
        **branch_refs[driver_index],
        "identity_rule": identity_rule,
        "composition": identity_rule["composition"],
    }
    for index, ref in enumerate(branch_refs):
        ref["branch_id"] = _branch_id(sources[index])
        ref["branch_alias"] = f"c{index}"
    return identity_rule, branch_refs


__all__ = ["COMPOSITION_LINEAGE_OPERATION", "save_logical_composition"]
