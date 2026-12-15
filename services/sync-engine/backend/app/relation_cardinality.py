"""同步端的基数执行契约：判定对象身份对，而不是来源行数。"""

from __future__ import annotations

import re
from typing import Any


_ALIASES = {
    "one_to_one": {"one_to_one", "1_1", "o2o"},
    "one_to_many": {"one_to_many", "1_n", "1_m", "1_to_n", "one_to_n", "1_many"},
    "many_to_one": {"many_to_one", "n_1", "m_1", "many_1", "many_to_1", "n_to_1"},
    "many_to_many": {"many_to_many", "n_n", "n_m", "m_n", "m_m", "n_to_m", "m_to_n", "many_to_m"},
}
_NORMALIZED = {alias: name for name, aliases in _ALIASES.items() for alias in aliases}
_CONSTRAINED_SIDES = {"one_to_one": ("from", "to"), "one_to_many": ("to",), "many_to_one": ("from",)}


def relation_cardinality(relation: dict[str, Any]) -> str:
    value = str(relation.get("cardinality") or relation.get("relation_type") or "").strip().lower()
    key = re.sub(r"[:\- /\\_]+", "_", value).strip("_")
    return _NORMALIZED.get(key, "")


def constrained_sides(cardinality: str) -> tuple[str, ...]:
    return _CONSTRAINED_SIDES.get(cardinality, ())


def conflict_sample(conflict: dict[str, Any], cardinality: str) -> dict[str, Any]:
    return {
        "code": "relationship_cardinality_conflict",
        "message": (f"关系 {conflict['relationship_key']} 声明为 {cardinality}，"
                    f"同一{'终点' if conflict['constrained_side'] == 'to' else '起点'}关联了多个不同的"
                    f"{'起点' if conflict['constrained_side'] == 'to' else '终点'}。请核对端点身份、关系方向和基数。"),
        "details": {**conflict, "cardinality": cardinality},
    }
