"""Compile the resource's existing read capabilities into a verifiable scan contract."""
import json
import re
from copy import deepcopy
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _profiles():
    return json.loads(Path(__file__).with_name("pagination_profiles.json").read_text(encoding="utf-8"))


def scan_pagination(provider, resource_id):
    contract = {"version": 1}
    if provider.pagination_mode not in {"page", "offset"} or provider.async_job:
        return contract
    values = provider.query if provider.method == "GET" else provider.body
    pagination = provider.pagination
    cursor = pagination.get("cursor_param")
    ordinal = pagination.get("page_param" if provider.pagination_mode == "page" else "offset_param")
    # Both ends of a cursor must come from the resource definition. A token in a
    # sample response alone says nothing about how to request the next page.
    if (cursor and pagination.get("next_cursor_path") and cursor != ordinal
            and values.get(cursor) in (None, "", "{{cursor}}")
            and not re.search(r"\{\{\s*(page|offset)\s*\}\}", json.dumps(values))):
        contract["cursor_alternative"] = {"ordinal_parameter": ordinal}
    preview = provider.preview_query_spec(resource_id)
    field = provider.id_field
    parameter = preview.get("sort_param")
    if parameter and field in (preview.get("sort_fields") or ()):
        wire_field = (preview.get("field_map") or {}).get(field, field)
        order = [{"column": wire_field, "direction": "asc"}]
        encoded = json.dumps(order, ensure_ascii=False) if provider.method == "GET" else order
    else:
        headers = {key.lower() for key in provider.headers}
        profile = next((p for p in _profiles()
                        if p["method"] == provider.method and p["identity_field"] == field
                        and set(p["required_headers"]) <= headers and re.search(p["path_suffix"], provider.resource_path)), None)
        if profile is None:
            return contract
        parameter, encoded = profile["parameter"], deepcopy(profile["value"])
    if parameter not in values or values[parameter] == encoded:
        contract["order"] = {"parameter": parameter, "value": encoded, "identity_field": field}
    return contract
