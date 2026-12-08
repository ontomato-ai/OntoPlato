"""Bounded key lookups with explicit coverage for preview consumers."""
from __future__ import annotations

import asyncio
import math
from decimal import Decimal
from time import monotonic
from typing import Any

from services.datasource_types import API_SOURCE_TYPES, DATABASE_SOURCE_TYPES, LOCAL_STRUCTURED_SOURCE_TYPES


MAX_KEYS = 50
PAGE_SIZE = 100
MAX_PAGES = 5
MAX_DIRECT_REQUESTS = MAX_KEYS
MAX_SECONDS = 20


def _key(value: Any) -> str:
    if type(value) not in (str, int, float) or (type(value) is float and not math.isfinite(value)):
        raise ValueError('键值只接受字符串或有限数字。')
    text = str(value)
    if not text.strip() or len(text) > 512:
        raise ValueError('键值不能为空，且最多 512 字符。')
    return text


async def lookup_source_keys(reader, *, scope: dict, datasource_type: str, lookup: dict,
                             columns: list[str], actor_id: int | None = None) -> dict:
    if not isinstance(lookup, dict) or set(lookup) - {'column', 'values'}:
        raise ValueError('key_lookup 只接受 column 和 values。')
    column = lookup.get('column')
    values = lookup.get('values')
    if not isinstance(column, str) or not column.strip() or not isinstance(values, list) or not 1 <= len(values) <= MAX_KEYS:
        raise ValueError('请指定键字段，并提供 1 至 50 个键值。')
    column = column.strip()
    keys = {_key(value): value for value in values}
    is_api = datasource_type in API_SOURCE_TYPES
    if not is_api and datasource_type not in LOCAL_STRUCTURED_SOURCE_TYPES | DATABASE_SOURCE_TYPES:
        raise ValueError('当前数据源没有可按键查询的表格行。')

    counts = dict.fromkeys(keys, 0)
    matches = {key: [] for key in keys}
    filters = [{'column': column, 'op': 'in', 'value': list(keys.values())}]
    projected = list(dict.fromkeys([*columns, column]))
    token = None
    seen_tokens = set()
    pages = 0
    scanned_rows = 0
    complete = False
    deadline = monotonic() + MAX_SECONDS
    reason = 'read_budget_reached'
    source_filter = False
    verified_keys = set()
    active_key = None
    remaining_keys = iter(())
    direct_lookup = getattr(reader, 'lookup_api_source_key', None) if is_api else None
    direct_used = False
    if callable(direct_lookup):
        for key, value in keys.items():
            try:
                remaining = deadline - monotonic()
                if remaining <= 0 or pages >= MAX_DIRECT_REQUESTS:
                    break
                result = await asyncio.wait_for(
                    direct_lookup(**scope, column=column, value=value, columns=projected), timeout=remaining,
                )
            except TimeoutError:
                reason = 'source_timeout'
                direct_used = True
                break
            if result is None:
                break
            direct_used = True
            source_filter = True
            pages += 1
            scanned_rows += result['rows_examined']
            rows = [row for row in result['rows'] if str(row.get(column)) == key]
            counts[key] = len(rows)
            matches[key] = [{field: row[field] for field in (columns or [column]) if field in row}
                            for row in rows[:2]]
            if result['complete'] and len(rows) == len(result['rows']):
                verified_keys.add(key)
            elif len(rows) != len(result['rows']):
                reason = 'source_filter_mismatch'
            else:
                reason = 'source_response_incomplete'
        complete = len(verified_keys) == len(keys)
    for _ in range(0 if direct_used else MAX_PAGES):
        if monotonic() >= deadline:
            break
        options = {'page_token': token, 'preview_actor_id': actor_id} if is_api else {}
        try:
            result = await asyncio.wait_for(reader.read_table_sample(
                **scope, **options, purpose='tool_key_lookup', limit=PAGE_SIZE, offset=0,
                strategy='first_n', columns=projected, filters=filters,
            ), timeout=max(0.01, deadline - monotonic()))
        except TimeoutError:
            reason = 'source_timeout'
            break
        pages += 1
        meta = result.sampling_meta or {}
        scanned_rows += int(meta.get('candidate_row_count') or len(result.rows))
        pagination = getattr(result, 'pagination', None) or {}
        unexpected_rows = False
        for row in result.rows:
            value = row.get(column)
            if active_key is not None and str(value) != active_key:
                unexpected_rows = True
                continue
            if type(value) not in (str, int, float, Decimal) or str(value) not in keys:
                unexpected_rows = True
                continue
            key = str(value)
            counts[key] += 1
            if len(matches[key]) < 2:
                matches[key].append({field: row[field] for field in (columns or [column]) if field in row})
        pushdown = (meta.get('pushdown') or {}).get('filters')
        if is_api:
            source_filter = pagination.get('filter_scope') == 'server' and pushdown == 'server_side'
            if source_filter and unexpected_rows:
                reason = 'source_filter_mismatch'
                break
            if not source_filter:
                operator_fields = pagination.get('filter_fields')
                operators = (operator_fields.get(column, []) if operator_fields is not None
                             else pagination.get('filter_operators') or [])
                if pages == 1 and 'eq' in operators:
                    remaining_keys = iter(keys)
                    active_key = next(remaining_keys)
                    counts = dict.fromkeys(keys, 0)
                    matches = {key: [] for key in keys}
                    filters = [{'column': column, 'op': 'eq', 'value': keys[active_key]}]
                    continue
                reason = 'bounded_scan'
                if pagination.get('has_more') is False:
                    complete = pagination.get('consistency') == 'snapshot'
                    reason = None if complete else 'source_consistency_unverified'
                    break
            elif pagination.get('has_more') is False:
                if pagination.get('truncated') or pagination.get('has_more_basis') == 'page_size_inference':
                    reason = 'source_end_unverified'
                    break
                if active_key is not None and token is None:
                    verified_keys.add(active_key)
                    active_key = next(remaining_keys, None)
                    if active_key is not None:
                        filters = [{'column': column, 'op': 'eq', 'value': keys[active_key]}]
                        continue
                    complete = len(verified_keys) == len(keys)
                else:
                    complete = pages == 1 or pagination.get('consistency') == 'snapshot'
                reason = None if complete else 'source_consistency_unverified'
                break
            token = pagination.get('next_page_token')
            if not token or token in seen_tokens:
                reason = 'continuation_unavailable'
                break
            seen_tokens.add(token)
        else:
            source_filter = datasource_type in LOCAL_STRUCTURED_SOURCE_TYPES or pushdown == 'server_side'
            if not source_filter or meta.get('filter_scope') == 'current_page':
                reason = 'current_page_only'
                break
            # One filtered query proves absence on that read. Subsequent offset
            # reads of a mutable source can move rows and cannot prove uniqueness.
            if len(result.rows) < PAGE_SIZE and not meta.get('order_by_note'):
                complete = True
            break

    return {
        'operation': 'key_lookup', 'key_column': column,
        'coverage': {'scope': 'requested_keys' if complete else 'bounded_read',
                     'complete': complete, 'pages_read': pages, 'rows_examined': scanned_rows,
                     'filter_execution': ('direct_key_endpoint' if direct_used else
                                          'source_or_persisted_rows' if source_filter else 'current_page'),
                     'reason': None if complete else reason},
        'results': [{'key': value, 'status': (
            'multiple_matches' if counts[key] > 1 else 'matched' if counts[key] else
            'not_found' if complete or key in verified_keys else 'not_verified'
        ), 'observed_matches': counts[key], 'match_count_complete': complete or key in verified_keys, 'rows': matches[key]}
                    for key, value in keys.items()],
        'next_action': ('按每个键的状态使用查询结果。' if complete else
                        '缺少完整覆盖。使用来源支持的键过滤，或用受控导出扫描核对未核验的键。'),
    }
