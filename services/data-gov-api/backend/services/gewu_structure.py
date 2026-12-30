"""Pure stable-key planning shared by read-only impact and locked execution."""
import hashlib
import json
from copy import deepcopy

from app.schemas.field_mapping import mapping_definition_is_inactive
from services.generated_identity_attribute_contract import is_generated_identity_attribute
from services.ontology_identity_compatibility import persisted_identity, prepare_platform_identity
from services.object_relationship_definition import validate_relationship_definition
from services.ontology_technical_identity import (
    sql_projection_name_issue, validate_attribute_key, validate_entity_key, validate_relationship_key,
)
from services.relationship_predicate_contract import normalize_relationship_predicate
from services.ontology_relationship_lifecycle import normalize_relationship_lifecycle
from services.relationship_scalar_contract import normalize_relationship_scalars

KEYS = {'entity': 'entity_key', 'attribute': 'attr_key', 'relationship': 'relationship_key', 'domain': 'domain_key'}
KINDS = (*KEYS, 'mapping')
ENDS = ('source_entity_key', 'target_entity_key')
PREDICATES = ('predicate_en', 'predicate_zh')
REL_FIELDS = (*ENDS, *PREDICATES, 'cardinality', 'relationship_definition')


def digest(value):
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


class StructureBlocked(ValueError):
    """Expose only fixed categories and authorized stable keys at the native boundary."""

    def __init__(self, message, category, targets=()):
        super().__init__(message)
        self.category = category
        self.targets = targets


def require(valid, message, *, category=None, targets=()):
    if not valid:
        if category:
            raise StructureBlocked(message, category, targets)
        raise ValueError(message)


def text(value):
    require(type(value) is str and 0 < len(value) <= 200 and value == value.strip()
            and value.isprintable(), '缺少有效的稳定键或名称')
    return value


def check_key(kind, key, existing):
    validator = {'entity': validate_entity_key, 'attribute': validate_attribute_key,
                 'relationship': validate_relationship_key}[kind]
    require(validator(key) == key and not sql_projection_name_issue(kind, key, existing_keys=existing, include_exact=True),
            f'技术键冲突：{key}')


def bound(edge):
    return bool(edge.get('relationship_mapping') or edge.get('relationship_rule') or edge.get('source_field_refs')
                or (edge.get('relationship_definition') or {}).get('realization') == 'materialize')


def validate_graph(graph, changed_edges):
    entities = graph['entity']
    for kind in ('domain', 'entity'):
        owners = {}
        for key, item in graph[kind].items():
            for alias in (key, item.get('name_zh'), item.get('name_en')):
                if alias:
                    require(owners.setdefault(alias, key) == key, '名称与其他对象或域的稳定键冲突')
    for row in entities.values():
        require(not row.get('domain_key') or row['domain_key'] in graph['domain'], '域内仍有对象，请先明确移动')
    for row in graph['domain'].values():
        require(not row.get('parent_key') or row['parent_key'] in graph['domain'], '业务域仍含子域')
    for row in graph['attribute'].values():
        require(row['entity_key'] in entities, '对象仍含未明确迁移或删除的属性')
    for row in graph['mapping'].values():
        pair = (row['entity_key'], row['attr_key'])
        if any(pair):
            require(pair in graph['attribute'], '字段映射目标缺失，不能隐式解绑')
    seen = set()
    for key, edge in graph['relationship'].items():
        ends = [edge[k] for k in ENDS]
        require(all(k in entities for k in ends), f'{key} 缺少显式删除或重接计划')
        endpoints = [dict(entity_key=k, attributes=[a for (owner, _), a in graph['attribute'].items() if owner == k])
                     for k in ends]
        definition = edge.get('relationship_definition') or {}
        issues = validate_relationship_definition(definition, source_entity=endpoints[0], target_entity=endpoints[1])
        require(not issues, f'{key} 关系条件无效：{issues[:1]}')
        if key in changed_edges:
            for lang in ('zh', 'en'):
                name = edge.get('predicate_' + lang)
                if name:
                    normalize_relationship_predicate(name, language=lang, endpoint_names=[entities[k]['name_' + lang] for k in ends])
        signature = (*ends, edge['predicate_zh'], digest(definition))
        require(signature not in seen, f'{key} 重复关系，需明确去重')
        seen.add(signature)


def edit_edge(item, row, verb):
    require(not bound(item), '物理绑定关系需要专门的迁移规则',
            category='physical_relationship', targets=(('relationship', item['relationship_key']),))
    if verb == 'add' or any(f in row for f in ENDS):
        require(all(f in row for f in (*ENDS, 'relationship_definition')), '改接必须提供双端和完整条件')
    if verb == 'add':
        require(all(f in row for f in PREDICATES), '缺少关系谓词')
    allowed = PREDICATES if verb == 'rename' else REL_FIELDS
    patch = normalize_relationship_scalars({k: v for k, v in row.items() if k in allowed})
    for field, value in patch.items():
        if field == 'relationship_definition':
            require(type(value) is dict and value.get('realization') in ('deferred', 'semantic_only'), '仅支持对象级关系定义')
            require(not (item.get(field) or {}).get('match') or value.get('match'), '不可隐式清空关系条件')
            item[field] = value
        else:
            item[field] = text(value)
    if 'relationship_definition' in patch:
        lifecycle = normalize_relationship_lifecycle(item, reject_weak=True)
        for field in ('relationship_definition', 'materialization_mode', 'materialization_status'):
            item[field] = lifecycle[field]
    return allowed


def identity_inputs(entity):
    # Ignore only the two server-derived, type-specific values after recompiling both.
    refs = deepcopy(entity['source_refs'])
    rule, carrier = persisted_identity(refs)
    uid = entity.get('platform_identity_uid')
    require(rule and uid and carrier.get('datasource_id') and rule.get('datasource_id') == carrier['datasource_id']
            and carrier.get('table_name') == rule.get('primary_source_table'), '缺少明确的对象身份来源')
    compiled = prepare_platform_identity(rule, uid)
    require(compiled.get('id_expression') and all(rule.get(k, compiled[k]) == compiled[k]
            for k in ('object_type_uid', 'id_expression', 'object_id_algorithm')), '原对象身份与平台规则不一致')
    carrier['identity_rule'] = {k: v for k, v in compiled.items() if k not in ('object_type_uid', 'id_expression')}
    return refs


def merge_identity(before, graph, src, dest, spec, replacements, removed):
    require(type(spec) is dict and set(spec) == {'attr_key', 'mapping_key', 'keep_attr_key', 'keep_mapping_key'},
            '须明确两端系统身份属性及映射键')
    require(src in before['entity'] and dest in before['entity'] and src != dest, '无效的身份合并目标')
    pairs = []
    for owner, prefix in ((src, ''), (dest, 'keep_')):
        key, mk = text(spec[prefix + 'attr_key']), text(spec[prefix + 'mapping_key'])
        attr = before['attribute'][owner, key]
        require(is_generated_identity_attribute(attr) and attr['enabled'] and attr['required']
                and not any(attr.get(k) for k in ('constraint_spec', 'governance_spec', 'evidence_refs', 'sensitivity_label')),
                '仅可合并无额外绑定的系统唯一标识')
        ids = [k for k, m in before['mapping'].items() if (m['entity_key'], m['attr_key']) == (owner, key)]
        require(ids == [mk] and mk == f'identity_{owner}_{key}_rid', '系统身份映射不唯一或非标准')
        mapping = before['mapping'][mk]
        raw = mapping['raw_payload'] or {}
        semantic = raw.get('semantic_mapping') or {}
        rule, _ = persisted_identity(before['entity'][owner]['source_refs'])
        require(not mapping_definition_is_inactive(mapping) and mapping['mapping_type'] == 'identity'
                and semantic.get('is_manual') is False and semantic.get('source_lineage_type') == 'identity_rule'
                and rule and rule.get('id_expression') and raw.get('identity_rule') == rule
                and (attr['source_field_refs'] or {}).get('identity_rule') == rule
                and raw.get('source_fields') and not mapping.get('evidence_refs')
                and mapping['datasource_id'] == rule.get('datasource_id') and mapping['table_name'] == rule.get('primary_source_table')
                and [s.get('field_name') for s in raw['source_fields']] == rule.get('source_key_fields')
                and all(s.get('datasource_id') == mapping['datasource_id'] and s.get('table_name') == mapping['table_name']
                        for s in raw['source_fields']), '身份写入规则不完整或不是系统生成')
        pairs.append((key, mk, raw['source_fields']))
    (key, mk, sources), (keep, keep_mk, retained) = pairs
    require(sources == retained, '身份字段或顺序不一致', category='identity_mismatch',
            targets=(('entity', src), ('entity', dest)))
    # The repository reconciles the redundant system writer into an audit row; no mapping key is lost.
    replacements[mk] = keep_mk
    target = before['attribute'][dest, keep]
    graph['mapping'][mk].update(entity_key=dest, attr_key=keep, attribute_id=target['id'])
    del graph['attribute'][src, key]
    removed.append(f'attribute:{src}.{key}')


def move_attribute(before, graph, ref, row, migrated):
    owner, key = ref
    table = graph['attribute']
    item = table[ref]
    dest = text(row.get('to_entity_key'))
    require(dest in before['entity'] and (dest, key) not in table and (dest, key) not in before['attribute'],
            '迁移目标不存在或同名属性冲突')
    check_key('attribute', key, [k for e, k in table if e == dest])
    refs = item.get('source_field_refs') or {}
    require(isinstance(refs, dict) and not (is_generated_identity_attribute(item) or refs.get('identity_rule')),
            '身份属性不可按普通字段搬移')
    keys = sorted(k for k, m in before['mapping'].items() if (m['entity_key'], m['attr_key']) == ref)
    requested = row.get('mapping_keys')
    require(type(requested) is list and all(isinstance(k, str) for k in requested) and sorted(requested) == keys,
            '必须逐一列出原属性全部 mapping_keys')
    require(keys or not item.get('source_field_refs'), '有来源但缺少字段映射')
    require(not item.get('generation_spec'), '生成字段需先明确处理规则')
    if keys:
        require(len(keys) == 1 and identity_inputs(before['entity'][owner]) == identity_inputs(before['entity'][dest]),
                  '不能迁移多写入者或身份不等价的字段。请逐项列出来源、保留身份、写入优先级和去重规则；当前入口仅支持同源同身份且单写入者的显式迁移，不会猜测或强制合并',
                  category='mapping_migration', targets=(('entity', owner), ('entity', dest), ('attribute', owner + '.' + key)))
    for mk in keys:
        mapping = graph['mapping'][mk]
        require(mapping['mapping_type'] == 'direct' and not mapping.get('scope_suppressed') and mapping.get('datasource_id'),
                '仅支持有效的直接字段映射迁移')
        mapping['entity_key'] = dest
        migrated.append(mk)
    item['entity_key'] = dest
    table[dest, key] = table.pop(ref)
    return [owner, key, dest]


def refresh_mapping_labels(before, graph):
    # The read projection gives stored aliases precedence over current display names.
    def labels(data, mapping):
        key = mapping['entity_key']
        owner = data['entity'][key]
        domain = data['domain'].get(owner.get('domain_key')) or {}
        return dict(class_alias=owner['name_zh'], attribute_alias=data['attribute'][key, mapping['attr_key']]['name_zh'],
                    domain_name=domain.get('name_zh'))

    changed = []
    for key, row in graph['mapping'].items():
        if not row['entity_key'] or row['entity_key'] != before['mapping'][key]['entity_key']:
            continue
        old, new = labels(before, row), labels(graph, row)
        if old == new:
            continue
        raw = row['raw_payload'] or {}
        target = dict(raw.get('target') or {})
        for field, value in new.items():
            if old[field] != value:
                require(not target.get(field) or target[field] == old[field], '映射已有自定义名称，须先核对')
                target[field] = value
        row['raw_payload'] = dict(raw, target=target)
        changed.append(key)
    return changed


def plan_structure(before, operations):
    require(type(operations) is list and 0 < len(operations) <= 100, '须提交 1 至 100 个操作')
    graph = deepcopy(before)
    added, removed, changed, rewired, moved, migrated = [], [], [], [], [], []
    edge_changes, touched, retired, replacements = set(), set(), {}, {}
    for row in operations:
        require(type(row) is dict, '必须使用结构化操作')
        op = text(row.get('op'))
        verb, _, kind = op.partition('_')
        if op == 'move_entity_to_domain':
            kind = 'entity'
        require(kind in KEYS and (verb in {'delete', 'rename', 'update', 'add'} or
                op in ('move_entity_to_domain', 'move_attribute')), '不支持的结构变更：' + op)
        key_field = KEYS[kind]
        key = text(row.get(key_field))
        fields = {'op', key_field}
        ref = key
        if kind == 'attribute':
            owner = text(row.get('entity_key'))
            fields.add('entity_key')
            ref = (owner, key)
        label = kind + ':' + ('.'.join(ref) if isinstance(ref, tuple) else key)
        slot = 'move' if verb == 'move' and kind == 'entity' else 'edit'
        require((kind, ref, slot) not in touched, '重复或冲突操作：' + label)
        touched.add((kind, ref, slot))
        table = graph[kind]
        if verb == 'add':
            require(ref not in before[kind] and ref not in table, '禁止覆盖稳定键：' + label)
            if kind == 'domain':
                require(validate_entity_key(key) == key, '业务域键无效')
            else:
                existing = [k for e, k in table if e == owner] if kind == 'attribute' else table.keys()
                check_key(kind, key, existing)
            item = {key_field: key}
            if kind == 'attribute':
                item['entity_key'] = owner
                fields.add('data_type')
                require(row.get('data_type') in ('string', 'integer', 'decimal', 'boolean', 'date', 'datetime'), '属性类型不支持')
                item['data_type'] = row['data_type']
            if kind == 'entity':
                fields.add('domain_key')
                item['domain_key'] = text(row.get('domain_key'))
            table[ref] = item
            added.append(label)
        else:
            require(ref in before[kind] and ref in table, '稳定键不存在：' + label)
            item = table[ref]
        original = deepcopy(item)
        if kind == 'attribute' and verb != 'add':
            require(not is_generated_identity_attribute(item), '系统唯一标识仅允许随对象显式合并')
        if verb == 'delete':
            require(not item.get('governance_spec') and not item.get('evidence_refs'), '治理元数据或证据引用需要先明确迁移')
            if kind == 'entity':
                require(not item.get('quality_findings'), '对象仍有关联治理发现')
                fields.add('merge_into')
                if 'merge_into' in row:
                    retired[key] = text(row['merge_into'])
                    if 'identity_merge' in row:
                        fields.add('identity_merge')
                        merge_identity(before, graph, key, retired[key], row['identity_merge'], replacements, removed)
                else:
                    require(not any(item.get(k) for k in ('source_refs', 'source_datasource_ids')),
                            '有来源或身份的对象必须明确合并目标')
            if kind == 'attribute':
                require(not item.get('measure_contract') and not item.get('derivation') and not item.get('sensitivity_label'),
                        '属性仍有业务口径、派生或敏感字段约束')
                require(not item.get('source_field_refs') and not item.get('generation_spec') and not item.get('constraint_spec'),
                        '有来源或身份的属性必须迁移，不能直接删除')
            if kind == 'domain':
                require(not item.get('source_refs'), '来源域不能直接删除')
            if kind == 'relationship':
                require(not bound(item), '含物理绑定的关系不能直接移除',
                        category='physical_relationship', targets=(('relationship', key),))
            removed.append(label)
            del table[ref]
        elif op == 'move_entity_to_domain':
            fields.add('domain_key')
            item['domain_key'] = text(row.get('domain_key'))
            changed.append(label + '→' + item['domain_key'])
        elif op == 'move_attribute':
            fields.update(('to_entity_key', 'mapping_keys'))
            moved.append(move_attribute(before, graph, ref, row, migrated))
        elif kind == 'relationship':
            edge_changes.add(key)
            fields.update(edit_edge(item, row, verb))
            if verb != 'add':
                (rewired if any(original[f] != item[f] for f in ENDS) else changed).append(label)
        else:
            fields.add('name_zh')
            if verb == 'add':
                item['name_en'] = key
            if verb == 'update':
                fields.add('description')
                if 'description' in row:
                    item['description'] = text(row['description'])
            if verb != 'update' or 'name_zh' in row:
                item['name_zh'] = text(row.get('name_zh'))
            if verb != 'add':
                changed.append(label)
        require(not row.keys() - fields, '禁止未定义参数或删除标记：' + label)
        if verb not in ('add', 'delete'):
            require(item != original, '无效或未生效的操作：' + label)

    require(graph['entity'].keys() & before['entity'].keys(), '不得删除整模再重建')
    for src, dest in retired.items():
        require(src != dest and dest in before['entity'] and dest in graph['entity'], '合并必须指向存续对象')
        old, target = before['entity'][src], before['entity'][dest]
        require(not old.get('platform_identity_uid') or target.get('platform_identity_uid'), '合并目标缺少平台身份')
        if old.get('source_refs') or old.get('source_datasource_ids'):
            require(old['source_datasource_ids'] == target['source_datasource_ids']
                    and identity_inputs(old) == identity_inputs(target), '来源或身份不等价，需先明确身份对齐规则。请提供可验证的跨源对应键、基数、重复和空值处置及保留身份方案；当前入口不执行异源身份合并，请保留原对象或另行评审迁移',
                    category='identity_mismatch', targets=(('entity', src), ('entity', dest)))
    for src, attr, dest in moved:
        require(retired.get(src) == dest, '属性迁移必须匹配明确的合并目标')
    for kind, ref, slot in touched:
        if slot == 'move':
            require(ref in graph[kind], '不能先移动再删除同一对象')
    validate_graph(graph, edge_changes)
    relabeled = refresh_mapping_labels(before, graph)
    cascade = {f'attribute:{e}.{k}' for e, k in before['attribute'] if e not in graph['entity']}
    cascade.update('relationship:' + k for k, edge in before['relationship'].items()
                   if any(edge[f] not in graph['entity'] for f in ENDS))
    start, end = ({k: len(data[k]) for k in KINDS} for data in (before, graph))
    impact = dict(before=start, after=end, net={k: end[k] - start[k] for k in KINDS},
                  explicit_deletes=removed, cascade_already_explicit=sorted(set(removed) & cascade),
                  rewired=rewired, added=added, changed=changed, moved=moved, migrated=migrated, merged=retired,
                  identity_replacements=replacements, relabeled=relabeled)
    return graph, impact
