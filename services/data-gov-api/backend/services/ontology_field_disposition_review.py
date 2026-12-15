"""P09 describes source inventory, never the validity of a business object.

Snapshot consumers have only declared provenance; the live report instead uses
coverage calculated from scoped, structured mapping and relationship records.
Neither input proves that a mapping is executable.
"""
from collections.abc import Mapping

NAME = "源字段处置（治理提示）"
DESCRIPTION = "按当前范围核对字段去向，不要求每个源字段成为属性，不计入本体建模得分。"
GUIDANCE = "只为当前业务需要的字段建模；其余可明确忽略、记录待确认原因，或留待下一阶段。身份键、关系连接键和同步必填映射仍须单独校验。"


def _items(value):
    return value if isinstance(value, (list, tuple)) else []


def _name(value):
    if isinstance(value, Mapping):
        value = value.get('field_name') or value.get('field') or value.get('name')
    return value.strip() if isinstance(value, str) else ''


def snapshot_disposition(ontology, source_schemas=None):
    """Compare source identities, not target names or counts. A ref may serve several objects."""
    expected, handled = set(), set()
    owners = {}
    def key(ref, scope):
        ds, table = scope
        if isinstance(ref, Mapping):
            ds = str(ref.get('datasource_id') or ref.get('data_source_id') or ds)
            table = ref.get('table_name') or ref.get('source_table') or ref.get('table') or table
        return ds, table, _name(ref)

    for cls in _items(ontology.get('classes')):
        if not isinstance(cls, Mapping):
            continue
        owner = cls.get('class_name') or cls.get('entity_key') or ''
        scope = (str(cls.get('datasource_id') or cls.get('data_source_id') or ''), cls.get('table_name') or cls.get('source_table') or owner)
        for ref in _items(cls.get('source_fields')):
            k = key(ref, scope)
            if k[-1]:
                expected.add(k); owners.setdefault(k, owner)
        for attr in _items(cls.get('attributes')) + _items(cls.get('properties')):
            if not isinstance(attr, Mapping):
                continue
            refs = attr.get('source_field_refs') or []
            if isinstance(refs, Mapping):
                refs = refs.get('fields', [refs])
            default = (str(attr.get('datasource_id') or scope[0]), attr.get('source_table') or scope[1])
            for ref in [attr.get('source_field'), *_items(refs)]:
                if _name(ref):
                    handled.add(key(ref, default))
        for row in _items(cls.get('field_mappings')):
            if not isinstance(row, Mapping):
                continue
            status = row.get('status') or row.get('disposition')
            if status in {'mapped', 'ignored', 'hidden', 'transformed'} or (status == 'unresolved' and (row.get('reason') or row.get('unresolved_reason') or row.get('disposition_reason'))):
                ref = {**row, 'field_name': row.get('source_field') or row.get('field_name')}
                if _name(ref):
                    handled.add(key(ref, scope))
    for table, fields in (source_schemas or {}).items():
        expected.update(key(f, ('', table)) for f in _items(fields) if _name(f))
    # Legacy exclusions carry no datasource id. Do not guess across same-name tables.
    by_name = {}
    for k in expected:
        by_name.setdefault((k[1], k[2]), []).append(k)
    for raw in _items(ontology.get('ignored_source_fields')):
        if isinstance(raw, str) and '.' in raw:
            matches = by_name.get(tuple(raw.rsplit('.', 1)), [])
            if len(matches) == 1:
                handled.add(matches[0])
    missing = sorted(expected - handled)
    return {'total': len(expected), 'handled': len(expected & handled),
            'status': 'unknown' if not expected else 'review' if missing else 'complete',
            'missing': [{'class': owners.get(k, ''), 'datasource_id': k[0], 'source_table': k[1], 'source_field': k[2]} for k in missing]}


def live_disposition(coverage):
    total = int(coverage.get('total_field_count') or 0)
    handled = int(coverage.get('handled_field_count') or 0)
    invalid = int(coverage.get('invalid_mapping_count') or 0)
    pending = int(coverage.get('unresolved_field_count') or 0)
    unknown = total > 0 and 'handled_field_count' not in coverage
    status = ('review' if invalid else 'not_applicable' if coverage.get('status') == 'not_applicable'
              else 'unknown' if not total or unknown else 'review' if handled < total else 'complete')
    detail = {'not_applicable':'当前范围没有参与建模的结构化源字段。', 'unknown':'缺少当前范围的源字段清单或处置统计，不能判断处置进度。'}.get(status,
              f'范围内 {total} 个源字段，已记录去向 {handled} 个，其中待确认 {pending} 个；无效映射引用 {invalid} 条。')
    return {'passed': None, 'scored': False, 'status': status, 'detail': detail + ' 本项不计入本体建模得分。',
            'suggestion': GUIDANCE if status == 'review' else '', 'evidence': [detail]}
