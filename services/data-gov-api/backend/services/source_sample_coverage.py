"""Summarize API sample coverage for evidence that may outlive a preview token."""
from collections.abc import Mapping
from typing import Any


def api_sample_coverage(
    pagination: Mapping[str, Any] | None, *, returned_count: int, offset: int = 0,
) -> dict[str, Any] | None:
    if not pagination:
        return None
    total = pagination.get('total_count') if pagination.get('total_known') is True else None
    more = pagination.get('has_more')
    filter_scope = pagination.get('filter_scope')
    truncated = pagination.get('truncated') is True
    complete = offset == 0 and total is not None and total == returned_count and more is False and not truncated
    if more is True and pagination.get('next_page_token'):
        action = 'preview_data'
    elif not complete:
        action = 'export_source_rows'
    else:
        action = None
    return {
        'scope': 'provider_page' if offset else 'first_provider_page',
        'mode': pagination.get('mode'),
        'consistency': pagination.get('consistency') or 'live',
        'total_count': total,
        'total_known': total is not None,
        'has_more': more,
        'truncated': truncated,
        'filter_scope': filter_scope,
        'complete': complete,
        'next_action': action,
    }
