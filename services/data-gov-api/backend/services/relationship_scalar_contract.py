"""关系写入的基数与方向契约，保留已有基数别名和历史方向值。"""
from collections.abc import Mapping
from typing import Any

from services.ontology_cardinality import normalize_cardinality_or_none


DIRECTION_VALUES = frozenset({"forward", "reverse", "backward", "bidirectional", "outbound", "inbound"})


def normalize_relationship_scalars(payload: Mapping[str, Any]) -> dict[str, Any]:
    """仅校验显式字段，省略字段由写入入口保留已有值。"""
    result = dict(payload)
    if "cardinality" in result:
        value = result["cardinality"]
        normalized = normalize_cardinality_or_none(value)
        if value is not None and (not isinstance(value, str) or not normalized):
            raise ValueError("cardinality 必须为 one_to_one、one_to_many、many_to_one、many_to_many 或已支持的基数别名")
        result["cardinality"] = normalized
    if "direction" in result:
        value = result["direction"]
        if value is not None:
            if not isinstance(value, str) or value.strip() not in DIRECTION_VALUES:
                raise ValueError("direction 必须为 forward、reverse、backward、bidirectional、outbound 或 inbound")
            result["direction"] = value.strip()
    return result
