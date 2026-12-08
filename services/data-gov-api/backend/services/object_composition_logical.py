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
from services.object_composition import CompositionError, _target_mapping_state, plan_digest, view_key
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


def _composition_rule_rows(plan: Mapping[str, Any], *, target_entity: OntologyEntity, attributes: list[OntologyAttribute]) -> list[dict[str, Any]]:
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
                rules = column.get("inputRules") if isinstance(column.get("inputRules"), list) else []
                source_field = _text(inputs[branch_index]) if branch_index < len(inputs) else ""
                steps = []
                for rule in (rules[branch_index] if branch_index < len(rules) else None, column.get("outputRule")):
                    steps.extend(_steps_for_rule(rule, target_type=canonical_type(attribute.data_type)))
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

    def is_composition_mapping(mapping):
        semantic = (mapping.raw_payload or {}).get("semantic_mapping") or {}
        return semantic.get("source_lineage_type") == "object_composition"

    active_non_composition = [
        item for item in mappings
        if not item.scope_suppressed and item.attribute_id in affected_attributes and not is_composition_mapping(item)
    ]
    if active_non_composition and not replace_existing:
        keys = sorted({_text(getattr(item, "mapping_key", "")) for item in active_non_composition} - {""})
        await db.flush()
        return ({"success": True, "op": COMPOSITION_LINEAGE_OPERATION, "outcome": "needs_confirmation",
                 "target": target, "plan_digest": plan_digest(plan),
                 "stale_mapping_keys": keys, "requires_existing_mapping_replacement": True,
                 "effects": {"logical_plan": "saved", "existing_mappings": "active", "replacement": "awaiting_confirmation"},
                 "message": "逻辑合并已保存；替换已有直接映射需要用户确认。"}, "needs_action", True)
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
            mapping.attribute_id not in affected_attributes and not is_composition_mapping(mapping)
        ):
            continue
        if not bool(mapping.scope_suppressed):
            mapping.scope_suppressed = True
            mapping.scope_suppressed_reason = "已由逻辑合并中间表血缘接管"
            mapping.scope_suppressed_at = now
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
    entity.platform_identity_uid = uid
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
    entity.source_refs = branch_refs
    entity.source_datasource_ids = sorted({*[_source_parts(source)[0] for source in sources]})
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


__all__ = ["COMPOSITION_LINEAGE_OPERATION", "save_logical_composition"]
