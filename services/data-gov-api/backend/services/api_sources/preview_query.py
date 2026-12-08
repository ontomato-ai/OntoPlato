"""Validation and request capabilities for declarative preview operations."""
from collections.abc import Mapping
import re
from typing import Any

from services.source_row_filter import SUPPORTED_FILTER_OPERATORS

_PARAM = re.compile(r'[A-Za-z0-9_.-]+')


def _names(value: Any, label: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f'{label} 必须是非空名称组成的数组')
    return list(dict.fromkeys(value))


def _name_map(value: Any, label: str) -> dict[str, str]:
    if not isinstance(value, Mapping) or any(
        not isinstance(key, str) or not key.strip() or not isinstance(item, str) or not item.strip()
        for key, item in value.items()
    ):
        raise ValueError(f'{label} 必须是名称映射对象')
    return dict(value)


def normalize_exact_key_lookup(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError('key_lookup 必须是 JSON 对象')
    path = value.get('path')
    if not isinstance(path, str) or not path.startswith('/') or path.startswith('//') or any(c in path for c in '#?\\'):
        raise ValueError('key_lookup.path 必须是站内相对路径')
    literal_path = path.replace('{{resource_id}}', 'resource')
    if any(part in {'.', '..'} for part in literal_path.split('/')) or not re.fullmatch(r'/[A-Za-z0-9_./~-]*', literal_path):
        raise ValueError('key_lookup.path 只接受普通路径和 resource_id 占位符')
    for key in ('column', 'key_param', 'record_path'):
        if not isinstance(value.get(key), str) or (key != 'record_path' and not value[key].strip()):
            raise ValueError(f'key_lookup.{key} 配置无效')
    if not _PARAM.fullmatch(value['key_param']):
        raise ValueError('key_lookup.key_param 必须是请求参数名')
    resource_param = value.get('resource_param')
    if resource_param is not None and (
        not isinstance(resource_param, str) or not _PARAM.fullmatch(resource_param) or resource_param == value['key_param']
    ):
        raise ValueError('key_lookup.resource_param 必须是独立的请求参数名')
    if value.get('method', 'GET') != 'GET':
        raise ValueError('key_lookup.method 仅接受 GET')
    if 'complete_response' in value and not isinstance(value['complete_response'], bool):
        raise ValueError('key_lookup.complete_response 必须是布尔值')
    return dict(value)


def _normalize_preview(value: Mapping[str, Any]) -> dict[str, Any]:
    spec = dict(value)
    params = []
    for name in ('filter_param', 'projection_param', 'sort_param'):
        if spec.get(name) is not None:
            if not isinstance(spec[name], str) or not _PARAM.fullmatch(spec[name]):
                raise ValueError(f'preview.{name} 必须是请求参数名')
            params.append(spec[name])
    if len(params) != len(set(params)):
        raise ValueError('preview 的过滤、投影和排序参数必须各自独立')
    ops = _names(spec.get('filter_ops', []), 'preview.filter_ops')
    if set(ops) - SUPPORTED_FILTER_OPERATORS or bool(ops) != bool(spec.get('filter_param')):
        raise ValueError('preview.filter_param 和有效的非空 filter_ops 必须同时配置')
    spec['filter_ops'] = ops
    for name in ('field_map', 'filter_op_map'):
        if name in spec:
            spec[name] = _name_map(spec[name], f'preview.{name}')
    if set(spec.get('filter_op_map', {})) - set(ops):
        raise ValueError('preview.filter_op_map 包含未声明的过滤算子')
    if 'filter_fields' in spec:
        fields = spec['filter_fields']
        if not isinstance(fields, Mapping):
            raise ValueError('preview.filter_fields 必须是字段到算子的映射对象')
        spec['filter_fields'] = {}
        for field, allowed in fields.items():
            names = _names(allowed, 'preview.filter_fields')
            if not isinstance(field, str) or not field.strip() or set(names) - set(ops):
                raise ValueError('preview.filter_fields 含有无效字段或未声明算子')
            spec['filter_fields'][field] = names
    if 'sort_fields' in spec:
        spec['sort_fields'] = _names(spec['sort_fields'], 'preview.sort_fields')
    if bool(spec.get('sort_fields')) != bool(spec.get('sort_param')):
        raise ValueError('preview.sort_param 和非空 sort_fields 必须同时配置')
    if spec.get('key_lookup') is not None:
        spec['key_lookup'] = normalize_exact_key_lookup(spec['key_lookup'])
    return spec


def normalize_preview_query(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError('preview 配置必须是 JSON 对象')
    overrides = value.get('resources', {})
    if not isinstance(overrides, Mapping):
        raise ValueError('preview.resources 必须是资源 ID 到配置的映射对象')
    base = _normalize_preview({name: item for name, item in value.items() if name != 'resources'})
    resources = {}
    for resource_id, override in overrides.items():
        if not isinstance(resource_id, str) or not resource_id.strip() or not isinstance(override, Mapping) or 'resources' in override:
            raise ValueError('preview.resources 包含无效资源覆盖配置')
        resolved = _normalize_preview({**base, **override})
        resources[resource_id] = {name: resolved[name] for name in override}
    return {**base, 'resources': resources}
