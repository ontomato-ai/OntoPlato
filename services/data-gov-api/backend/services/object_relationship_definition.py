"""对象关系的纯定义契约与保守编译器；不读取数据库，也不执行 legacy 规则。

实体输入为含 entity_key、attributes 的字典；attributes 使用 attribute_key。
映射输入沿用 source/target/semantic_mapping 定义。identity_rules 按 entity_key 索引。
编译 ready 仅表示 direct 等价规则可生成，不表示已采样验证或实例已生成。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
import hashlib
import json
import re
from typing import Any

from services.platform_object_id import ALGORITHM, parse_platform_identity_expression

VERSION = "object-relationship/v1"


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _key(entity: Mapping[str, Any]) -> str:
    return _text(entity.get("entity_key") or entity.get("class_name") or entity.get("name_en"))


def _attributes(entity: Mapping[str, Any]) -> dict[str, Any]:
    attributes = entity.get("attributes") or []
    if isinstance(attributes, Mapping):
        return dict(attributes)
    return {_text(a.get("attribute_key") or a.get("attr_key")): a
            for a in attributes if isinstance(a, Mapping)}


def validate_relationship_definition(
    definition: Any, *, source_entity: Mapping[str, Any] | None = None,
    target_entity: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    """返回结构/对象引用错误；无来源、身份或映射不是保存错误。"""
    errors: list[dict[str, str]] = []

    def issue(code: str, path: str, message: str) -> None:
        errors.append({"code": code, "path": path, "message": message})

    def fields(value: Mapping[str, Any], allowed: set[str], path: str) -> None:
        for field in value.keys() - allowed:
            issue("unknown_field", f"{path}.{field}", "对象关系定义含不支持的字段")

    if not isinstance(definition, Mapping):
        return [{"code": "invalid_definition", "path": "definition", "message": "定义必须是对象"}]
    if not definition:
        return errors  # 空定义只标识 legacy，不能自动反推对象条件。
    fields(definition, {"version", "realization", "match"}, "definition")
    if definition.get("version") != VERSION:
        issue("invalid_version", "version", f"版本必须为 {VERSION}")
    if definition.get("realization") not in ("deferred", "materialize", "semantic_only"):
        issue("invalid_realization", "realization", "未知关系实例化意图")
    match = definition.get("match")
    if match is not None and not isinstance(match, Mapping):
        issue("invalid_match", "match", "match 必须为空或对象")
    elif match:
        fields(match, {"kind", "conditions"}, "match")
        kind = match.get("kind")
        conditions = match.get("conditions")
        if kind == "same_row":
            if "conditions" in match and conditions != []:
                issue("invalid_conditions", "match.conditions", "同一行关系不接受属性匹配条件")
        elif kind != "attribute_match":
            issue("invalid_match_kind", "match.kind", "仅支持 attribute_match 或 same_row")
        elif not isinstance(conditions, list) or not conditions:
            issue("invalid_conditions", "match.conditions", "属性匹配需至少一个条件")
        else:
            for index, condition in enumerate(conditions):
                path = f"match.conditions[{index}]"
                if not isinstance(condition, Mapping):
                    issue("invalid_condition", path, "条件必须是对象")
                    continue
                fields(condition, {"source_attribute", "target_attribute", "operator"}, path)
                if condition.get("operator") != "eq":
                    issue("invalid_operator", path + ".operator", "当前只支持 eq")
                for side, entity in (("source", source_entity), ("target", target_entity)):
                    attr = condition.get(side + "_attribute")
                    if not isinstance(attr, str) or not attr.strip():
                        issue("invalid_attribute", path + "." + side + "_attribute", "必须引用 attribute_key")
                    elif entity is not None and attr.strip() not in _attributes(entity):
                        issue("attribute_not_found", path + "." + side + "_attribute", "对象属性不存在")
    for side, entity in (("source", source_entity), ("target", target_entity)):
        if entity is not None and not _key(entity):
            issue("endpoint_required", side + "_entity", "关系端点对象必须存在并具有稳定标识")
    if source_entity is not None and target_entity is not None:
        for name in ("project_id", "ontology_id"):
            left, right = source_entity.get(name), target_entity.get(name)
            if left is not None and right is not None and str(left) != str(right):
                issue("endpoint_scope_mismatch", name, "关系端点必须属于同一本体和项目")
    return errors


def normalize_relationship_definition(
    definition: Any, *, source_entity: Mapping[str, Any] | None = None,
    target_entity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """校验后返回独立副本；无效输入抛 ValueError，不修改调用方定义。"""
    errors = validate_relationship_definition(definition, source_entity=source_entity, target_entity=target_entity)
    if errors:
        raise ValueError(json.dumps(errors, ensure_ascii=False))
    result = deepcopy(dict(definition))
    if result:
        result["match"] = deepcopy(result.get("match") or {})
        for condition in result["match"].get("conditions", []):
            for side in ("source", "target"):
                condition[side + "_attribute"] = condition[side + "_attribute"].strip()
    return result


def _source(value: Mapping[str, Any]) -> dict[str, Any]:
    return {"datasource_id": value.get("datasource_id") or value.get("data_source_id"),
            "table_name": _text(value.get("primary_source_table") or value.get("table_name") or value.get("table")),
            "schema_name": value.get("schema_name"), "table_ref": value.get("table_ref")}


def _mapping_target(mapping: Mapping[str, Any]) -> tuple[str, str]:
    target = mapping.get('target') or {}
    return (_text(target.get('entity_key') or target.get('class_name')),
            _text(target.get('attribute_key') or target.get('attr_key') or target.get('attribute_name')))


def _same_source(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    # 不按短表名合并，不忽略 datasource/schema/table_ref 冲突。
    return all(_text(left.get(k)) == _text(right.get(k))
               for k in ("datasource_id", "table_name", "schema_name", "table_ref"))


def _unsafe_direct(mapping: Mapping[str, Any], attribute: Any, *, compare_declared_types: bool = True) -> bool:
    semantic = mapping.get("semantic_mapping") or {}
    if not isinstance(semantic, Mapping):
        return True
    if any(k not in {"mapping_type", "description", "reason", "confidence", "is_manual", "reasoning_summary", "source_lineage_type"}
           and v not in (None, "", {}, []) for k, v in semantic.items()):
        return True
    kinds = [mapping.get("mapping_type"), semantic.get("mapping_type"), mapping.get("rule_mapping_type")]
    if not any(kinds) or any(_text(k).lower() != "direct" for k in kinds if k):
        return True
    # direct 标签不是等价证明：任何显式变换/取值策略都交回扩展编译能力。
    risky = {"expression", "transform", "transforms", "transformations", "steps", "pipeline",
             "type_cast", "cast", "json_path", "path", "array_mode", "value_binding",
             "semantic_extraction_profile", "semantic_output_contract", "function", "code",
             "extraction", "extraction_strategy", "conversion", "format", "parameters",
             "transform_config", "mapping_config", "json_extract", "array_expand", "semantic",
             "normalization", "converter", "default_value", "fallback_value", "value_map"}

    def contains_transform(value: Any) -> bool:
        if isinstance(value, Mapping):
            return any((k in risky and v not in (None, "", {}, [])) or contains_transform(v)
                       for k, v in value.items())
        if isinstance(value, list):
            return any(contains_transform(v) for v in value)
        return False

    if contains_transform(mapping):
        return True
    if not compare_declared_types:
        return False
    # 只归一不改变值表示的精确别名；不借用会把 JSON/decimal 等降级的治理类型归一。
    aliases = {"string": "string", "varchar": "string", "character varying": "string",
               "nvarchar": "string", "text": "string", "int": "integer", "int4": "integer",
               "integer": "integer", "bool": "boolean", "boolean": "boolean",
               "float8": "double", "double precision": "double", "double": "double"}
    declared_types: set[str] = set()
    for container in (mapping, mapping.get("source") or {}, mapping.get("target") or {},
                      semantic, attribute if isinstance(attribute, Mapping) else {},
                      *(mapping.get("source_fields") or [])):
        if not isinstance(container, Mapping):
            continue
        for name in ("data_type", "type", "source_type", "target_type", "value_type",
                     "field_type", "target_type_final"):
            kind = _text(container.get(name)).lower()
            if not kind:
                continue
            if any(token in kind for token in ("json", "array", "list", "object", "[]", "map<", "struct")):
                return True
            # varchar 长度只是字段元数据；char 的填充语义不在此等价集合。
            base = re.sub(r"^(varchar|nvarchar|character varying)\s*\(\s*\d+\s*\)$", r"\1", kind)
            declared_types.add(aliases.get(base, base))
    return len(declared_types) > 1


def _reference_preserves_key(mapping: Mapping[str, Any], field: str) -> bool:
    """Accept only source-column reads and explicit representation casts for a proven FK."""
    ir = mapping.get('_mapping_ir')
    if ir is None:
        return not mapping.get('rule_version_id')
    if not isinstance(ir, Mapping) or ir.get('conditions'):
        return False
    source = mapping.get('source') or {}
    refs = ir.get('source_refs')
    if refs is not None:
        if not isinstance(refs, list) or len(refs) != 1 or not isinstance(refs[0], Mapping):
            return False
        ref = refs[0]
        if (ref.get('field') or ref.get('field_name')) != field:
            return False
        if (ref.get('table') or ref.get('table_name')) not in (None, source.get('table_name'), source.get('table_ref')):
            return False
        for key in ('datasource_id', 'schema_name', 'table_ref'):
            if ref.get(key) is not None and _text(ref[key]) != _text(source.get(key)):
                return False
    steps = ir.get('execution_plan')
    if not isinstance(steps, list) or len(steps) > 1:
        return False
    if not steps:
        return True
    step = steps[0]
    if not isinstance(step, Mapping):
        return False
    kind = step.get('type')
    params = step.get('params') or {}
    return isinstance(params, Mapping) and (
        (kind == 'direct' and not params)
        or (kind in {'cast', 'type_cast'} and bool(params.get('target_type')) and set(params) == {'target_type'})
    )


def compile_relationship_definition(
    definition: Any, *, source_entity: Mapping[str, Any], target_entity: Mapping[str, Any],
    mapping_definitions: Sequence[Mapping[str, Any]] = (),
    identity_rules: Mapping[str, Mapping[str, Any]] | None = None,
    column_binding_index: Mapping[tuple[Any, str, str], Mapping[str, Any]] | None = None,
    relationship_mapping: Mapping[str, Any] | None = None,
    identity_reference_facts: Sequence[Mapping[str, Any]] | None = None,
    junction_column_types: Mapping[str, str] | None = None,
    typed_direct: bool = False,
) -> dict[str, Any]:
    """编译对象属性等值为来源角色规则，所有未满足的依赖明确返回。

    status: legacy/deferred/not_required/pending/unsupported/ready。
    identity_rules 每项需 primary_source_table（兼容 table_name）/datasource_id/id_expression；schema_name/table_ref
    与映射 source 必须一致。最小能力仅支持两端各自身份主表上的唯一 direct 映射。
    column_binding_index 为列级取值索引；仅精确 datasource 命中，取值输入参与摘要。
    人工确认的列路径可用于比较。身份仍要求标量，验证器不得在编译后追加语义。
    """
    normalized = normalize_relationship_definition(
        definition, source_entity=source_entity, target_entity=target_entity)
    from services.object_relationship_binding import normalize_relationship_mapping, compile_junction_relationship
    binding = normalize_relationship_mapping({} if relationship_mapping is None else relationship_mapping, source_entity=source_entity, target_entity=target_entity)
    if binding and not normalized:
        raise ValueError('relationship_mapping 必须配合非空 relationship_definition')
    same_row = (normalized.get('match') or {}).get('kind') == 'same_row'
    if same_row and binding:
        raise ValueError('same_row 不接受独立桥表绑定')
    if binding and normalized and normalized['realization'] == 'materialize':
        return compile_junction_relationship(normalized, binding, source_entity=source_entity,
            target_entity=target_entity, mapping_definitions=mapping_definitions,
            identity_rules=identity_rules, column_binding_index=column_binding_index,
            **({'junction_column_types': junction_column_types} if junction_column_types is not None else {}))
    result: dict[str, Any] = {"definition": normalized, "status": "pending",
                              "relationship_rule": None, "dependencies": [], "binding_digest": None}
    if not normalized:
        result["status"] = "legacy"
        return result
    mode = normalized["realization"]
    if mode != "materialize":
        result["status"] = "deferred" if mode == "deferred" else "not_required"
        return result
    dependencies = result["dependencies"]

    def dependency(code: str, side: str = "", attribute: str = "", **detail: Any) -> None:
        dependencies.append({"code": code, "side": side, "attribute": attribute, **detail})

    conditions = normalized["match"].get("conditions", [])
    if not same_row and not conditions:
        dependency("match_required")
        return result
    identities: dict[str, dict[str, Any]] = {}
    bindings: dict[str, dict[str, Any]] = {}
    expressions: dict[str, str] = {}
    selected: list[Mapping[str, Any]] = []
    entities = {"source": source_entity, "target": target_entity}
    value_bindings: dict[str, Any] = {}
    binding_inputs: dict[str, Any] = {}

    def column_binding(side: str, field: str, *, exact: bool = False):
        from services.source_identity import canonical_source_token

        source = bindings[side]
        # 路径只接受完整表引用。短表名可以暴露不确定绑定，不能作为路径授权。
        table = source.get('table_ref') or (f"{source['schema_name']}.{source['table_name']}"
                                            if source.get('schema_name') else source['table_name'])
        index = column_binding_index or {}
        datasource_id = source['datasource_id']
        try:
            datasource_id = int(datasource_id)
        except (TypeError, ValueError):
            return None
        token = field.casefold()
        binding = index.get((datasource_id, canonical_source_token(table), token))
        if binding is not None or exact:
            return binding
        return index.get((datasource_id, canonical_source_token(source['table_name']), token))

    def bind_value(side: str, field: str, fallback: Any = None) -> None:
        binding = column_binding(side, field)
        if binding is None:
            binding = fallback
        if not binding:
            return
        binding_inputs[f"{side}_row.{field}"] = deepcopy(binding)
        # 仅标量取值等价契约可下发；路径/展开和未知扩展不能冒充 direct。
        allowed = {"kind", "shape", "mode", "source", "key_priority"}
        if (not isinstance(binding, Mapping) or set(binding) - allowed
                or binding.get("kind") not in (None, "scalar", "identifier")
                or binding.get("shape") not in (None, "scalar")
                or binding.get("mode") not in (None, "auto", "scalar", "identifier")
                or ("key_priority" in binding and
                    (not isinstance(binding["key_priority"], list)
                     or any(not isinstance(key, str) or not key for key in binding["key_priority"])))):
            dependency("value_binding_unsupported", side, field)
            return
        role = 'source_row' if same_row else f'{side}_row'
        key = f'{role}.{field}'
        if key in value_bindings and value_bindings[key] != dict(binding):
            dependency('value_binding_unsupported', side, field)
            return
        value_bindings[key] = deepcopy(dict(binding))

    for side, entity in entities.items():
        identity = (identity_rules or {}).get(_key(entity)) or entity.get("identity_rule") or {}
        identities[side] = dict(identity)
        binding = _source(identity)
        bindings[side] = binding
        expression = _text(identity.get("id_expression"))
        if not binding["datasource_id"] or not binding["table_name"] or not expression:
            dependency("identity_required", side)
            continue
        if expression.startswith(ALGORITHM + "("):
            parsed = parse_platform_identity_expression(expression)
            if parsed is None:
                dependency("identity_primary_table_unsupported", side)
                continue
            _, fields = parsed
            refs = [f"{table}.{field}" for table, field in fields]
        else:
            # namespace 是身份前缀参数，不能替换成行角色。
            refs = [ref for ref in re.findall(r"\{([^{}]+)\}", expression) if ref != "namespace"]
        prefix = binding["table_name"] + "."
        if not refs or any(not ref.startswith(prefix) or not re.fullmatch(r"\w+", ref[len(prefix):]) for ref in refs):
            dependency("identity_primary_table_unsupported", side)
            continue
        for ref in refs:
            field = ref[len(prefix):]
            identity_bindings = identity.get("value_bindings") or {}
            bind_value(side, field, identity_bindings.get(ref))
            role = 'source_row' if same_row else f'{side}_row'
            expression = expression.replace('{' + ref + '}', '{' + role + '.' + field + '}')
        expressions[side] = expression
    if same_row and len(expressions) == 2 and not _same_source(bindings['source'], bindings['target']):
        dependency('same_row_physical_source_unsupported')
    from services.generated_identity_attribute_contract import is_generated_identity_attribute

    reference_side = None
    if identity_reference_facts is not None:
        for side, entity in entities.items():
            if len(conditions) == 1 and is_generated_identity_attribute(
                _attributes(entity)[conditions[0][side + '_attribute']]
            ):
                reference_side = side if reference_side is None else 'both'
    reference_evidence = []
    clauses: list[str] = []
    join_projections = {}
    if reference_side in {'source', 'target'}:
        from services.relationship_identity_evidence import expand_identity_reference

        foreign_side = 'target' if reference_side == 'source' else 'source'
        condition = conditions[0]
        foreign_attr = condition[foreign_side + '_attribute']
        matching = [mapping for mapping in mapping_definitions
                    if _mapping_target(mapping) == (_key(entities[foreign_side]), foreign_attr)]
        if len(matching) != 1:
            dependency('mapping_ambiguous' if matching else 'mapping_required', foreign_side, foreign_attr)
        elif not dependencies:
            mapping = matching[0]
            selected.append(mapping)
            mapped_source = mapping.get('source') or {}
            field = _text(mapped_source.get('field_name') or mapped_source.get('field'))
            fields = mapping.get('source_fields') or []
            parts = list(dict.fromkeys(re.findall(r'\{' + reference_side + r'_row\.(\w+)\}', expressions[reference_side])))
            semantic_mapping = mapping.get('semantic_mapping') or {}
            # 仅允许物理列本身或其类型表示。表达式、回填及重编码不能借用外键证明。
            if (not isinstance(semantic_mapping, Mapping)
                    or _text(semantic_mapping.get('mapping_type') or mapping.get('mapping_type')) not in {'direct', 'type_cast'}
                    or (_text(mapping.get('rule_mapping_type')) and _text(mapping.get('rule_mapping_type'))
                        != _text(semantic_mapping.get('mapping_type') or mapping.get('mapping_type')))
                    or set(semantic_mapping) - {'mapping_type', 'confidence', 'description', 'is_manual', 'reason',
                                                'reasoning_summary', 'source_lineage_type', 'transform_description'}
                    or not _reference_preserves_key(mapping, field)
                    or any(mapping.get(key) for key in ('expression', 'transform', 'transforms', 'transformations',
                                                         'steps', 'pipeline', 'value_binding', 'mapping_config',
                                                         'transform_config', 'default_value', 'value_map'))
                    or not re.fullmatch(r'\w+', field) or not _same_source(_source(mapped_source), bindings[foreign_side])
                    or (fields and (len(fields) != 1 or not isinstance(fields[0], Mapping)
                        or not _same_source(_source(fields[0]), bindings[foreign_side])
                        or _text(fields[0].get('field_name') or fields[0].get('field')) != field))):
                dependency('identity_reference_source_unsupported', foreign_side, foreign_attr)
            else:
                source = {**bindings[foreign_side], 'field_name': field}
                target_fields = [{**bindings[reference_side], 'field_name': part} for part in parts]
                proof, issues = expand_identity_reference(source, target_fields, identity_reference_facts)
                if issues:
                    for issue in issues:
                        dependency(issue['code'], foreign_side, foreign_attr,
                                   **{key: value for key, value in issue.items() if key != 'code'})
                else:
                    reference_evidence = proof
                    for component in proof:
                        foreign_field = component['source']['field_name']
                        target_field = component['target']['field_name']
                        if not re.fullmatch(r'\w+', foreign_field):
                            dependency('identity_reference_source_unsupported', foreign_side, foreign_attr)
                            continue
                        bind_value(foreign_side, foreign_field)
                        clauses.append(f'{foreign_side}_row.{foreign_field} = {reference_side}_row.{target_field}')
        conditions = []
    elif reference_side == 'both':
        dependency('identity_reference_direction_required')
        conditions = []
    for condition in conditions:
        columns: dict[str, str] = {}
        operands = {}
        for side, entity in entities.items():
            attr = condition[side + "_attribute"]
            candidates = []
            for mapping in mapping_definitions:
                if _mapping_target(mapping) == (_key(entity), attr):
                    candidates.append(mapping)
            if len(candidates) != 1:
                dependency("mapping_ambiguous" if candidates else "mapping_required", side, attr,
                           candidate_count=len(candidates))
                continue
            mapping = candidates[0]
            selected.append(mapping)
            effective_ir = mapping.get('_mapping_ir') or {}
            steps = effective_ir.get('execution_plan') or []
            source = mapping.get("source") or {}
            source_fields = mapping.get("source_fields") or []
            declared_fields = [_text(ref.get('field_name') or ref.get('field'))
                               for ref in source_fields if isinstance(ref, Mapping)] if isinstance(source_fields, list) else []
            anchor = _text(source.get('field_name') or source.get('field'))
            if source_fields and (not isinstance(source_fields, list)
                                  or len(declared_fields) != len(source_fields)
                                  or len(set(declared_fields)) != len(declared_fields)
                                  or anchor not in declared_fields
                                  or (len(declared_fields) > 1 and not steps)
                                  or any(not _same_source(_source(ref), _source(source)) for ref in source_fields)):
                dependency("mapping_multisource_unsupported", side, attr)
                continue
            column = _text(source.get("field_name") or source.get("field"))
            if not source.get("datasource_id") or not _source(source)["table_name"] or not re.fullmatch(r"\w+", column):
                dependency("mapping_source_required", side, attr)
                continue
            if not _same_source(_source(source), bindings[side]):
                dependency("mapping_identity_source_unsupported", side, attr,
                           mapping_source=_source(source), identity_source=bindings[side])
                continue
            from services.relationship_key_projection import approved_path_binding, build_key_projection, comparison_domain

            attribute = _attributes(entity)[attr]
            binding = column_binding(side, column)
            path = approved_path_binding(column_binding(side, column, exact=True))
            if path and (steps or _unsafe_direct(mapping, attribute, compare_declared_types=False)):
                dependency('value_binding_transform_conflict_unsupported', side, column)
                continue
            needs_projection = bool(path or steps or _unsafe_direct(mapping, attribute))
            if needs_projection and not (path or effective_ir):
                dependency('mapping_transform_unsupported', side, attr)
                continue
            columns[side] = column
            operands[side] = (mapping, attribute, needs_projection, path, binding)
        if len(columns) == 2:
            target_types = {
                side: (mapping.get('target') or {}).get('target_type_final') or attribute.get('data_type')
                for side, (mapping, attribute, _, _, _) in operands.items()
            }
            if all(target_types.values()):
                domains = [comparison_domain(value) for value in target_types.values()]
                if domains[0] != domains[1] or (typed_direct and None in domains):
                    dependency('join_type_unsupported')
                    continue
            if any(item[2] for item in operands.values()) or (typed_direct and all(target_types.values())):
                projections = {}
                for side, (mapping, attribute, needs_projection, path, binding) in operands.items():
                    target = mapping.get('target') or {}
                    target_type = target.get('target_type_final') or attribute.get('data_type')
                    column = columns[side]
                    scalar_binding = isinstance(binding, Mapping) and binding.get('kind') in {'scalar', 'identifier'} and set(binding) <= {'kind'}
                    if binding and not path and not scalar_binding:
                        dependency('value_binding_unsupported', side, column)
                        continue
                    if f'{side}_row.{column}' in value_bindings:
                        dependency('join_projection_binding_unsupported', side, column)
                        continue
                    if binding:
                        binding_inputs[f'{side}_row.{column}'] = deepcopy(binding)
                    if path:
                        if ('{' + side + '_row.' + column + '}') in expressions.get(side, ''):
                            dependency('identity_path_unsupported', side, column)
                            continue
                    operand = mapping if (path or needs_projection) and mapping.get('_mapping_ir') else {
                        **mapping, '_mapping_ir': {'execution_plan': []}}
                    declared = [ref.get('field_name') or ref.get('field')
                                for ref in mapping.get('source_fields') or []]
                    projection = build_key_projection(operand, field=column, target_type=target_type,
                                                      path_binding=path, source_fields=declared or None,
                                                       allow_table_lookup=True)
                    if projection is None:
                        dependency('mapping_transform_unsupported', side, condition[side + '_attribute'])
                        continue
                    projections[f'{side}_row.{column}'] = projection
                if len(projections) != 2:
                    continue
                if len({comparison_domain(spec['target_type']) for spec in projections.values()}) != 1:
                    dependency('join_type_unsupported')
                    continue
                if any(key in join_projections and join_projections[key] != spec for key, spec in projections.items()):
                    dependency('join_projection_conflict')
                    continue
                join_projections.update(projections)
            else:
                for side, column in columns.items():
                    bind_value(side, column)
            clauses.append(f"source_row.{columns['source']} = target_row.{columns['target']}")
    if join_projections:
        for clause in clauses:
            left, right = clause.split(' = ', 1)
            if (left in join_projections) != (right in join_projections):
                dependency('join_projection_conflict')
    evidence = {"definition": normalized, "mappings": selected, "identities": identities,
                "value_bindings": binding_inputs}
    if reference_evidence:
        evidence['identity_reference'] = reference_evidence
    if join_projections:
        evidence['join_projections'] = join_projections
    result["binding_digest"] = hashlib.sha256(json.dumps(
        evidence, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    if dependencies:
        result["status"] = "unsupported" if any(d["code"].endswith("unsupported") for d in dependencies) else "pending"
        return result
    rule = {"materialization_type": "source_backed", "source_table": bindings["source"]["table_name"],
            "target_table": bindings["target"]["table_name"], "source_table_alias": "source_row",
            "target_table_alias": "target_row", "table_sources": {
                side + "_row": deepcopy(binding) for side, binding in bindings.items()},
            "materialization_driver": {"table": "source_row",
                                       **{k: v for k, v in bindings["source"].items() if k != "table_name"}},
            "join_condition": " AND ".join(clauses), "from_id_expression": expressions["source"],
            "to_id_expression": expressions["target"]}
    if same_row:
        rule['edge_generation_strategy'] = 'same_table_split'
        rule['target_table_alias'] = 'source_row'
        rule['table_sources'].pop('target_row')
    if value_bindings:
        rule["value_bindings"] = value_bindings
    if join_projections:
        rule['join_projections'] = join_projections
    if reference_evidence or join_projections:
        rule['require_endpoint_presence'] = True
    if join_projections:
        result['join_projection_keys'] = sorted(join_projections)
    result.update(status="ready", relationship_rule=rule)
    return result
