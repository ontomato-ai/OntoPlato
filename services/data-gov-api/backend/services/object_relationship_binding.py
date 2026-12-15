"""纯桥表的独立物理绑定契约；桥表不创建本体对象。"""
from collections import defaultdict
from collections.abc import Mapping, Sequence
from copy import deepcopy
import hashlib
import json
import re

VERSION = 'object-relationship-mapping/v1'


def normalize_relationship_mapping(value, *, source_entity=None, target_entity=None):
    from services.object_relationship_definition import _attributes
    if not isinstance(value, Mapping):
        raise ValueError('relationship_mapping 必须是对象')
    if not value:
        return {}
    allowed = {'version', 'kind', 'datasource_id', 'table_name', 'schema_name', 'table_ref', 'source_conditions', 'target_conditions'}
    if set(value) - allowed:
        raise ValueError('relationship_mapping 含未知字段')
    if value.get('version') != VERSION or value.get('kind') != 'junction':
        raise ValueError('relationship_mapping 版本或 kind 无效')
    if type(value.get('datasource_id')) is not int or value['datasource_id'] <= 0:
        raise ValueError('relationship_mapping.datasource_id 必须是正整数')
    result = deepcopy(dict(value))
    for key in ('table_name', 'schema_name', 'table_ref'):
        if key not in result:
            continue
        if not isinstance(result[key], str) or not result[key].strip() or not re.fullmatch(r'[\w.]+', result[key].strip()):
            raise ValueError(f'relationship_mapping.{key} 必须是技术标识')
        result[key] = result[key].strip()
    if not result.get('table_name'):
        raise ValueError('relationship_mapping.table_name 必填')
    for side, entity in (('source', source_entity), ('target', target_entity)):
        conditions = result.get(side + '_conditions')
        if not isinstance(conditions, list) or not conditions:
            raise ValueError(f'relationship_mapping.{side}_conditions 至少一个条件')
        for condition in conditions:
            if not isinstance(condition, Mapping) or set(condition) != {'relationship_field', 'object_attribute'}:
                raise ValueError('桥绑定条件只允许 relationship_field 和 object_attribute')
            for key in ('relationship_field', 'object_attribute'):
                if not isinstance(condition[key], str) or not re.fullmatch(r'\w+', condition[key].strip()):
                    raise ValueError(f'{key} 必须是稳定技术标识')
                condition[key] = condition[key].strip()
            if entity is not None and condition['object_attribute'] not in _attributes(entity):
                raise ValueError(f"桥绑定对象属性不存在: {side}.{condition['object_attribute']}")
    return result


_TABLE_KEYS = ('datasource_id', 'table_name', 'schema_name', 'table_ref')


def resolve_junction_relationship(bridge, *, source_keys, target_keys, identity_reference_facts,
                                  source_conditions=None, target_conditions=None):
    """用已声明的关系来源表和完整可信键组解析绑定，返回 (绑定与证据, 依赖)。

    两端 keys 为有序的 (物理字段引用, 对象属性) 对。已显式绑定时可传入两端
    conditions 固定角色字段；调用方须先确认 bridge 来自本条关系的声明或绑定。
    """
    from services.relationship_identity_evidence import _AUTHORITIES, _endpoint_key

    if not bridge:
        return None, [{'code': 'junction_declaration_required'}]
    if not isinstance(bridge, Mapping):
        return None, [{'code': 'junction_key_group_invalid'}]
    scope = {key: bridge[key] for key in _TABLE_KEYS if bridge.get(key) not in (None, '')}
    probe = _endpoint_key({**scope, 'field_name': '_'})
    if not probe or not all(re.fullmatch(r'[\w.]+', text) for text in probe[1:4] if text):
        return None, [{'code': 'junction_key_group_invalid'}]
    bridge_key = probe[:-1]

    groups = defaultdict(lambda: defaultdict(set))
    invalid_groups = set()
    by_field = defaultdict(set)
    for fact in identity_reference_facts or ():
        if not isinstance(fact, Mapping):
            continue
        authority = fact.get('authority')
        reference = fact.get('reference')
        group = fact.get('group') or reference
        if not isinstance(authority, str) or authority not in _AUTHORITIES:
            continue
        if not all(isinstance(token, str) and token.strip() for token in (reference, group)):
            continue
        group_key = authority, group
        left, right = (_endpoint_key(fact.get(side)) for side in ('source', 'target'))
        if not left or not right:
            invalid_groups.add(group_key)
            continue
        groups[group_key][left, right].add(reference)
        if left[:-1] == bridge_key:
            by_field[left].add(right)

    mapping = {'version': VERSION, 'kind': 'junction', **scope}
    evidence = {}
    dependencies = []
    for side, keys, explicit in (('source', source_keys, source_conditions),
                                 ('target', target_keys, target_conditions)):
        pairs, issue = _resolve_junction_hop(keys, explicit, bridge_key, groups, invalid_groups, by_field)
        if issue:
            dependencies.append({'code': issue, 'side': side})
            continue
        mapping[side + '_conditions'] = [condition for condition, _ in pairs]
        evidence[side] = [component for _, component in pairs]
    if dependencies:
        return None, dependencies
    # 复合键可以共用分区列，其他未选中的来源引用仍视为冲突。
    selected = defaultdict(set)
    for components in evidence.values():
        for part in components:
            selected[_endpoint_key(part['source'])].add(_endpoint_key(part['target']))
    if any(by_field[left] - rights for left, rights in selected.items()):
        return None, [{'code': 'junction_key_group_conflict'}]
    # 两个角色必须由独立键组确定。
    if {part['relationship_field'] for part in mapping['source_conditions']} == {
            part['relationship_field'] for part in mapping['target_conditions']}:
        return None, [{'code': 'junction_key_group_conflict'}]
    return {'relationship_mapping': normalize_relationship_mapping(mapping), 'evidence': evidence}, []


def _resolve_junction_hop(keys, explicit, bridge_key, groups, invalid_groups, by_field):
    from services.relationship_identity_evidence import _endpoint_key

    invalid = 'junction_key_group_invalid'
    conflict = 'junction_key_group_conflict'
    if not isinstance(keys, Sequence) or isinstance(keys, (str, bytes)) or not keys:
        return None, invalid
    required = {}
    for item in keys:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None, invalid
        endpoint, attr = item
        key = _endpoint_key(endpoint)
        if (not key or not re.fullmatch(r'\w+', key[-1]) or not isinstance(attr, str)
                or not re.fullmatch(r'\w+', attr) or key in required or attr in required.values()):
            return None, invalid
        if key[0] != bridge_key[0]:
            return None, 'cross_datasource_unsupported'
        required[key] = attr
    if len({key[:-1] for key in required}) != 1 or next(iter(required))[:-1] == bridge_key:
        return None, invalid

    pinned = {}
    if explicit is not None:
        if not isinstance(explicit, list) or len(explicit) != len(required):
            return None, invalid
        for condition in explicit:
            if not isinstance(condition, Mapping) or set(condition) != {'relationship_field', 'object_attribute'}:
                return None, invalid
            field, attr = condition['relationship_field'], condition['object_attribute']
            if not all(isinstance(value, str) and re.fullmatch(r'\w+', value) for value in (field, attr)) or attr in pinned:
                return None, invalid
            pinned[attr] = field
        if set(pinned) != set(required.values()) or len(set(pinned.values())) != len(required):
            return None, invalid

    # 同一物理键组的多条权威记录可以互证，不能跨组拼接分量。
    candidates = defaultdict(lambda: defaultdict(set))
    pinned_pairs = {((*bridge_key, pinned[attr]), right) for right, attr in required.items()} if pinned else None
    for group_key, group in groups.items():
        if group_key in invalid_groups or len(group) != len(required) or {right for _, right in group} != required.keys():
            continue
        lefts = {left for left, _ in group}
        if len(lefts) != len(required) or any(left[:-1] != bridge_key or not re.fullmatch(r'\w+', left[-1]) for left in lefts):
            continue
        if pinned_pairs is not None and group.keys() != pinned_pairs:
            continue
        candidate = candidates[frozenset(group)]
        for pair, refs in group.items():
            candidate[pair].update(refs)
    if len(candidates) > 1:
        return None, conflict
    if not candidates:
        if pinned_pairs and any(by_field[left] - {right} for left, right in pinned_pairs):
            return None, conflict
        return None, 'junction_key_group_required'
    selected = next(iter(candidates.values()))
    by_target = {right: (left, sorted(refs)) for (left, right), refs in selected.items()}

    def physical_ref(key):
        return dict(zip((*_TABLE_KEYS, 'field_name'), key))

    return [({'relationship_field': by_target[right][0][-1], 'object_attribute': attr},
             {'source': physical_ref(by_target[right][0]), 'target': physical_ref(right),
              'evidence': by_target[right][1]}) for right, attr in required.items()], None


def comparable_scalar_type(value):
    text = str(value or '').strip().lower()
    text = re.sub(r'\s*\(.*\)$', '', text)
    aliases = {'int': 'integer', 'int4': 'integer', 'integer': 'integer', 'int8': 'bigint',
               'character varying': 'string', 'varchar': 'string', 'nvarchar': 'string', 'text': 'string', 'string': 'string',
               'bool': 'boolean', 'boolean': 'boolean', 'float8': 'double', 'double precision': 'double', 'double': 'double'}
    return aliases.get(text, text)


def mapping_references_attribute(relation, entity_id, attribute_key):
    mapping = getattr(relation, 'relationship_mapping', None) or {}
    return any(getattr(relation, side + '_entity_id', None) == entity_id and
        any(c.get('object_attribute') == attribute_key for c in mapping.get(side + '_conditions', []))
        for side in ('source', 'target'))


def _project_junction_column(field, physical_type, endpoint_projection):
    from services.relationship_key_projection import build_key_projection

    target_type = endpoint_projection['target_type']
    aliases = {'int': 'integer', 'int4': 'integer', 'int2': 'smallint', 'int8': 'bigint',
               'character varying': 'string', 'varchar': 'string', 'nvarchar': 'string', 'text': 'string',
               'bool': 'boolean'}

    def exact_type(raw):
        value = str(raw or '').strip().lower()
        # 可变长字符串的长度约束不改变已保存值；其他类型修饰不能在此推断等价。
        value = re.sub(r'^(varchar|nvarchar|character varying)\s*\(\s*\d+\s*\)$', r'\1', value)
        return aliases.get(value, value)

    if not physical_type or exact_type(physical_type) != exact_type(target_type):
        return None
    return build_key_projection({'_mapping_ir': {'execution_plan': []}}, field=field, target_type=target_type)


def _scalar_binding_supported(binding):
    return (isinstance(binding, Mapping) and not (set(binding) - {'kind', 'shape', 'mode', 'source', 'key_priority'})
            and binding.get('kind') in (None, 'scalar', 'identifier')
            and binding.get('shape') in (None, 'scalar')
            and binding.get('mode') in (None, 'auto', 'scalar', 'identifier')
            and ('key_priority' not in binding or (isinstance(binding['key_priority'], list)
                 and all(isinstance(key, str) and key for key in binding['key_priority']))))


def compile_junction_relationship(definition, relationship_mapping, *, source_entity, target_entity,
                                  mapping_definitions=(), identity_rules=None, column_binding_index=None,
                                  junction_column_types=None):
    from services.object_relationship_definition import compile_relationship_definition
    from services.field_value_binding_index import lookup_column_binding
    mapping = normalize_relationship_mapping(relationship_mapping, source_entity=source_entity, target_entity=target_entity)
    result = {'definition': deepcopy(definition), 'relationship_mapping': mapping, 'status': 'pending',
              'relationship_rule': None, 'dependencies': [], 'binding_digest': None}
    rules, evidence, clauses, bindings, projections = {}, {}, [], {}, {}
    projection_types = {}
    bridge = {key: mapping[key] for key in _TABLE_KEYS if key in mapping}
    indexed_by_datasource = defaultdict(dict)
    for key, value in (column_binding_index or {}).items():
        indexed_by_datasource[str(key[0])][key] = value
    bridge_index = indexed_by_datasource[str(bridge['datasource_id'])]
    cross_source_sides = []

    def dependency(code, side, field=None):
        result['dependencies'].append({'code': code, 'side': side, **({'attribute': field} if field else {})})
    for side, entity in (('source', source_entity), ('target', target_entity)):
        conditions = mapping[side + '_conditions']
        # 复用 direct 等价、身份和列取值校验，不复制或放宽编译器的不变量。
        synthetic = {'version': 'object-relationship/v1', 'realization': 'materialize', 'match': {
            'kind': 'attribute_match', 'conditions': [{'source_attribute': c['object_attribute'],
                'target_attribute': c['object_attribute'], 'operator': 'eq'} for c in conditions]}}
        compiled = compile_relationship_definition(synthetic, source_entity=entity, target_entity=entity,
            mapping_definitions=mapping_definitions, identity_rules=identity_rules, column_binding_index=column_binding_index)
        evidence[side] = compiled
        if compiled['status'] != 'ready':
            result['dependencies'].extend({**d, 'side': side} for d in compiled['dependencies'])
            continue
        rule = compiled['relationship_rule']
        scope = rule['table_sources']['source_row']
        if str(scope['datasource_id']) != str(bridge['datasource_id']):
            cross_source_sides.append(side)
        rules[side] = rule
        endpoint_clauses = rule['join_condition'].split(' AND ')
        if len(endpoint_clauses) != len(conditions):
            dependency('junction_condition_shape_unsupported', side)
            continue
        for condition, clause in zip(conditions, endpoint_clauses):
            match = re.fullmatch(r'source_row\.(\w+) = target_row\.\1', clause)
            if not match:
                dependency('junction_condition_shape_unsupported', side)
                continue
            column = match.group(1)
            field = condition['relationship_field']
            bridge_ref, endpoint_ref = f'association_row.{field}', f'{side}_row.{column}'
            endpoint_projection = (rule.get('join_projections') or {}).get(f'source_row.{column}')
            clauses.append((bridge_ref, endpoint_ref, endpoint_projection is not None))
            binding = lookup_column_binding(bridge_index, table=bridge.get('table_ref') or bridge['table_name'], field=field,
                                            datasource_id=bridge['datasource_id'])
            if binding:
                bindings[bridge_ref] = deepcopy(binding)
                if not _scalar_binding_supported(binding):
                    dependency('value_binding_unsupported', 'association', field)
            if endpoint_projection is None:
                continue
            endpoint_index = indexed_by_datasource[str(scope['datasource_id'])]
            endpoint_binding = lookup_column_binding(endpoint_index, table=scope.get('table_ref') or scope['table_name'],
                                                     field=column, datasource_id=scope['datasource_id'])
            if endpoint_binding:
                # direct 投影分支只返回身份取值，保留当前连接列上的显式取值契约供冲突校验。
                bindings[endpoint_ref] = deepcopy(endpoint_binding)
            physical_type = (junction_column_types or {}).get(field)
            projection_types[field] = physical_type
            bridge_projection = _project_junction_column(field, physical_type, endpoint_projection)
            if bridge_projection is None:
                dependency('join_type_unsupported', 'association', field)
                continue
            for ref, projection in ((bridge_ref, bridge_projection), (endpoint_ref, endpoint_projection)):
                if ref in projections and projections[ref] != projection:
                    dependency('join_projection_conflict_unsupported', side, field)
                projections[ref] = deepcopy(projection)
        for key, value in (rule.get('value_bindings') or {}).items():
            if key.startswith('source_row.'):
                bindings[key.replace('source_row.', side + '_row.', 1)] = value
    # 带投影的规则使用集中上下文解析，逐角色读取各数据源。普通桥规则保持原来源边界。
    if not projections:
        for side in cross_source_sides:
            dependency('cross_datasource_unsupported', side)
    for ref in sorted(projections.keys() & bindings.keys()):
        # 冻结的投影 hop 不能同时声明列取值绑定，避免执行端忽略其中一套语义。
        role, field = ref.split('.', 1)
        dependency('join_projection_binding_unsupported', role.removesuffix('_row'), field)
    for bridge_ref, endpoint_ref, projected in clauses:
        if not projected and (bridge_ref in projections or endpoint_ref in projections):
            dependency('join_projection_conflict_unsupported', endpoint_ref.split('_row.', 1)[0],
                       bridge_ref.split('.', 1)[1])
    digest_input = {'definition': definition, 'mapping': mapping, 'endpoints': evidence, 'bindings': bindings}
    if projection_types:
        digest_input.update(join_projections=projections, junction_column_types=projection_types)
    result['binding_digest'] = hashlib.sha256(json.dumps(
        digest_input, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
    if result['dependencies']:
        result['status'] = 'unsupported' if any(d['code'].endswith('unsupported') for d in result['dependencies']) else 'pending'
        return result
    rule = {'materialization_type': 'source_backed', 'source_table': rules['source']['source_table'],
        'target_table': rules['target']['source_table'], 'source_table_alias': 'source_row', 'target_table_alias': 'target_row',
        'table_sources': {'source_row': rules['source']['table_sources']['source_row'],
                          'target_row': rules['target']['table_sources']['source_row'], 'association_row': bridge},
        'materialization_driver': {'table': 'association_row', **{k: v for k, v in bridge.items() if k != 'table_name'}},
        'join_condition': ' AND '.join(f'{left} = {right}' for left, right, _ in clauses),
        'from_id_expression': rules['source']['from_id_expression'],
        'to_id_expression': rules['target']['from_id_expression'].replace('{source_row.', '{target_row.')}
    if bindings:
        rule['value_bindings'] = bindings
    if projections:
        rule['join_projections'] = projections
        rule['require_endpoint_presence'] = True
        result['join_projection_keys'] = sorted(projections)
    result.update(status='ready', relationship_rule=rule)
    return result
