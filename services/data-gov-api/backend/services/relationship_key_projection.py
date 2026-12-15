"""关系比较复用已发布字段转换的确定性运行时。"""
import json
import re
from collections.abc import Mapping
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from app.services.mapping_value_executor import apply_mapping_transform, canonical_type
from services.mapping_operator_contract import normalize_operator_params

# 仅执行无外部依赖、已具备对象映射执行契约的操作。
_ROW_OPERATORS = frozenset({
    'direct', 'clean', 'trim', 'null_normalize', 'type_cast', 'cast', 'split',
    'json_extract', 'json_path', 'date_format', 'format_date', 'enum_map', 'mapping',
    'regex_extract', 'regexp_extract', 'lookup_map', 'dictionary_lookup', 'lookup',
    'concat', 'merge', 'coalesce', 'date_diff', 'classify', 'expression', 'compute',
    'fixed_value', 'default_value',
})


def projection_fields(field, steps):
    """Collect the physical fields used by a row-local comparison plan."""
    import ast

    names = [field]
    for step in steps:
        params = step.get('params') or {}
        refs = params.get('fields') or params.get('source_fields') or []
        refs = list(refs) if isinstance(refs, list) else []
        refs.extend(params[key] for key in ('field', 'source_field', 'sourceField', 'input_field') if params.get(key))
        if step.get('type') in {'expression', 'compute'}:
            variables = params.get('variables') or {}
            tree = ast.parse(params.get('expression') or params.get('code'), mode='eval')
            refs.extend(variables.get(node.id, node.id) for node in ast.walk(tree)
                        if isinstance(node, ast.Name) and (node.id != 'value' or node.id in variables))
        for ref in refs:
            name = (ref.get('field_name') or ref.get('fieldName') or ref.get('field') or ref.get('name')) if isinstance(ref, Mapping) else ref
            if not isinstance(name, str) or not name.strip():
                raise ValueError('连接规则包含无法定位的输入字段')
            names.append(name.rsplit('.', 1)[-1])
    return list(dict.fromkeys(names))
_NUMERIC = frozenset({'int', 'integer', 'bigint', 'smallint', 'float', 'double', 'decimal', 'numeric', 'number'})


def comparison_domain(target_type):
    kind = canonical_type(target_type)
    if kind in _NUMERIC:
        return 'numeric'
    return kind if kind in {'string', 'boolean', 'date', 'datetime', 'timestamp', 'timestamptz', 'timestamp_tz'} else None


MAX_PATH_BRANCHES = 1_000
_MAX_PATH_LENGTH = 256
_PATH_SEGMENT = re.compile(r"(?:\.?([^.$\[\]\s*\\?@'\"()]+)|\[(\*|\d{1,9})\])")


class PathProjectionLimitExceeded(ValueError):
    def __init__(self, observed):
        super().__init__('关系取值路径展开超过安全上限')
        self.observed = observed


@lru_cache(maxsize=256)
def _explicit_path_tokens(path):
    if not path or len(path) > _MAX_PATH_LENGTH:
        return ()
    raw = path.removeprefix('$')
    tokens = []
    offset = 0
    while offset < len(raw):
        match = _PATH_SEGMENT.match(raw, offset)
        if match is None:
            return ()
        key, index = match.groups()
        if key is not None and not raw[offset:].startswith('.') and (offset or path.startswith('$')):
            return ()
        tokens.append('*' if index == '*' else int(index) if index is not None else key)
        offset = match.end()
    return tuple(tokens)


def approved_path_binding(binding):
    if not isinstance(binding, Mapping) or binding.get('source') != 'manual':
        return None
    if set(binding) - {'key_path', 'source', 'key_priority'}:
        return None
    path = binding.get('key_path')
    if not isinstance(path, str) or not _explicit_path_tokens(path):
        return None
    return {'key_path': path, 'source': 'manual'}


def _explicit_path_values(raw, path):
    if isinstance(raw, (str, bytes, bytearray)):
        try:
            raw = json.loads(raw, parse_float=Decimal)
        except (ValueError, UnicodeError, RecursionError):
            return ()
    values = [raw]
    for token in _explicit_path_tokens(path):
        expanded = []
        for value in values:
            if token == '*' and isinstance(value, (list, tuple)):
                observed = len(expanded) + len(value)
                if observed > MAX_PATH_BRANCHES:
                    raise PathProjectionLimitExceeded(observed)
                expanded.extend(value)
            elif isinstance(token, int) and isinstance(value, (list, tuple)) and token < len(value):
                expanded.append(value[token])
            elif isinstance(token, str) and token != '*' and isinstance(value, Mapping) and token in value:
                expanded.append(value[token])
        values = expanded
        if not values:
            break
    return values


def build_key_projection(mapping, *, field, target_type, path_binding=None, source_fields=None, allow_table_lookup=False):
    ir = mapping.get('_mapping_ir')
    if not isinstance(ir, Mapping) or not comparison_domain(target_type):
        return None
    refs = ir.get('source_refs')
    if refs is not None:
        source = mapping.get('source') or {}
        if not isinstance(refs, list) or not refs:
            return None
        for ref in refs:
            if not isinstance(ref, Mapping):
                return None
            table = ref.get('table') or ref.get('table_name')
            if (any(ref.get(key) is not None and source.get(key) is not None
                    and str(ref[key]) != str(source[key]) for key in ('datasource_id', 'schema_name', 'table_ref'))
                    or (table and source.get('table_name') and table not in {source.get('table_name'), source.get('table_ref')})):
                return None
        declared = {ref.get('field') or ref.get('field_name') for ref in refs}
        if field not in declared:
            return None
        source_fields = declared if source_fields is None else declared.intersection(source_fields)
    steps = ir.get('execution_plan')
    if not isinstance(steps, list):
        return None
    normalized = []
    for step in steps:
        if not isinstance(step, Mapping):
            return None
        kind = str(step.get('type') or step.get('step_type') or step.get('node_subtype') or '').lower()
        if kind not in _ROW_OPERATORS:
            return None
        try:
            params = normalize_operator_params(kind, step.get('params') or step.get('step_params') or {})
        except ValueError:
            return None
        if kind in {'lookup_map', 'dictionary_lookup', 'lookup'}:
            from services.mapping_lookup import table_lookup_source

            try:
                lookup_source = table_lookup_source(params)
            except ValueError:
                return None
            if lookup_source is not None and not allow_table_lookup:
                return None
            if lookup_source is None and any(key in params for key in ('table', 'match_field', 'return_field', 'datasource_id')):
                return None
        normalized.append({'type': kind, 'params': deepcopy(params)})
    try:
        fields = projection_fields(field, normalized)
    except (ValueError, TypeError, AttributeError, SyntaxError):
        return None
    allowed = [field] if source_fields is None else source_fields
    if not set(fields).issubset(allowed):
        return None
    descriptor = {'target_type': target_type, 'execution_plan': normalized, 'source_fields': fields}
    if path_binding is not None:
        approved = approved_path_binding(path_binding)
        if approved is None or normalized:
            return None
        descriptor['path_binding'] = approved
    if mapping.get('rule_version_id') and mapping.get('id'):
        descriptor.update(mapping_definition_id=mapping['id'], rule_version_id=mapping['rule_version_id'])
    return descriptor


def project_join_key(row, field, projection, *, lookup_resolver=None):
    """返回单值映射的精确比较键。"""
    if field not in row:
        return None
    target_type = projection['target_type']
    raw = row[field]
    if not projection['execution_plan'] and not is_scalar_identity_value(raw):
        return None
    value = apply_mapping_transform(raw, {
        'target': {'target_type_final': target_type},
        '_mapping_ir': {'execution_plan': projection['execution_plan']},
    }, dict(row), lookup_resolver=lookup_resolver)
    return _comparison_key(value, comparison_domain(target_type))


def is_scalar_identity_value(value):
    return value is None or isinstance(value, (str, bool, int, float, Decimal, date))


def project_join_keys(row, field, projection, *, lookup_resolver=None):
    """按已批准的路径取标量集合，空路径结果不使用原列。"""
    if 'path_binding' not in projection:
        key = project_join_key(row, field, projection, lookup_resolver=lookup_resolver)
        return frozenset() if key is None else frozenset((key,))
    binding = approved_path_binding(projection['path_binding'])
    if binding is None or projection['execution_plan']:
        raise ValueError('关系比较缺少有效的人工取值路径')
    domain = comparison_domain(projection['target_type'])
    result = set()
    for value in _explicit_path_values(row.get(field), binding['key_path']):
        if domain == 'numeric':
            compatible = not isinstance(value, bool) and isinstance(value, (int, float, Decimal))
        elif domain == 'boolean':
            compatible = isinstance(value, bool)
        else:
            compatible = isinstance(value, str) or (domain != 'string' and isinstance(value, date))
        if compatible:
            key = _comparison_key(value, domain)
            if key is not None:
                result.add(key)
    return frozenset(result)


def _comparison_key(value, domain):
    if value is None or value == '':
        return None
    if domain == 'numeric':
        try:
            number = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError('关系比较值不是有限数值') from exc
        if not number.is_finite():
            raise ValueError('关系比较值不是有限数值')
        if not number:
            return 'numeric:0'
        # 指数仍保留在键里，避免将短输入（如 1e1000000）扩写成超大字符串。
        sign, digits, exponent = number.as_tuple()
        end = len(digits)
        while digits[end - 1] == 0:
            end -= 1
        coefficient = ''.join(map(str, digits[:end]))
        return f"numeric:{'-' if sign else ''}{coefficient}e{exponent + len(digits) - end}"
    if domain == 'boolean':
        if not isinstance(value, bool):
            raise ValueError('关系比较值不是布尔值')
        return 'boolean:true' if value else 'boolean:false'
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    if not isinstance(value, str) or domain is None:
        raise ValueError('关系比较值不是受支持的标量')
    return f'{domain}:{value}'
