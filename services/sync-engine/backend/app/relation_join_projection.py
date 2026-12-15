"""同步端冻结关系投影契约与已验证的逐行匹配结果。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


PROJECTED_JOIN_STORAGES = frozenset({"postgresql_view", "postgresql_view_v1", "postgresql_view_v2", "external_source"})


def has_join_projection(joins: Any) -> bool:
    if not isinstance(joins, (list, tuple)):
        return False
    return any(isinstance(hop, Mapping) and any(f"{side}_projection" in hop for side in ("left", "right"))
               for hop in joins)


def same_projection(left: Any, right: Any) -> bool:
    # JSON 比较保留布尔、数字和字符串的类型区别。
    return json.dumps(left, sort_keys=True, separators=(",", ":")) == json.dumps(right, sort_keys=True, separators=(",", ":"))


def projections_from_hops(hops: Any) -> dict[str, dict[str, Any]]:
    projections: dict[str, dict[str, Any]] = {}
    if not has_join_projection(hops):
        return projections
    for hop in hops:
        if not isinstance(hop, Mapping):
            continue
        members = [side for side in ("left", "right") if f"{side}_projection" in hop]
        if not members:
            continue
        if len(members) != 2 or (hop.get("operator") or "field_eq") != "field_eq":
            raise ValueError("join_projection 必须同时绑定等式两端")
        for side in members:
            table, field = hop.get(f"{side}_table"), hop.get(f"{side}_field")
            value = hop[f"{side}_projection"]
            if (not isinstance(table, str) or not table or not isinstance(field, str) or not field
                    or not isinstance(value, dict)
                    or not {"target_type", "execution_plan", "source_fields"}.issubset(value)
                    or set(value) - {"target_type", "execution_plan", "source_fields", "mapping_definition_id", "rule_version_id", "path_binding"}
                    or (("mapping_definition_id" in value) != ("rule_version_id" in value))
                    or not isinstance(value["target_type"], str) or not value["target_type"].strip()
                    or not isinstance(value["execution_plan"], list)
                    or not all(isinstance(step, dict) for step in value["execution_plan"])
                    or not isinstance(value["source_fields"], list) or not value["source_fields"]
                    or not all(isinstance(source, str) and source.strip() for source in value["source_fields"])
                    or hop.get(f"{side}_binding") or hop.get(f"{'from' if side == 'left' else 'to'}_binding")):
                raise ValueError("join_projection 缺少有效角色、字段或冻结执行描述")
            if "path_binding" in value:
                binding = value["path_binding"]
                if (not isinstance(binding, dict) or set(binding) != {"source", "key_path"}
                        or binding["source"] != "manual" or not isinstance(binding["key_path"], str)
                        or not binding["key_path"].strip() or value["execution_plan"]
                        or value["source_fields"] != [field]):
                    raise ValueError("join_projection 缺少已确认的物理字段取值路径")
            key = f"{table}.{field}"
            if key in projections and not same_projection(projections[key], value):
                raise ValueError(f"join_projection 在多个 hop 中不一致：{key}")
            projections[key] = value
    for hop in hops:
        if not isinstance(hop, Mapping) or (hop.get("operator") or "field_eq") != "field_eq":
            continue
        for side in ("left", "right"):
            key = f"{hop.get(f'{side}_table')}.{hop.get(f'{side}_field')}"
            if key in projections and f"{side}_projection" not in hop:
                raise ValueError(f"join_projection 在 hop 中遗漏：{key}")
    return projections


class ProvenProjectedContext(dict):
    """原始角色行与经来源流验证的匹配结果分开保存。"""

    def __init__(self, rows: dict, *, matched: bool, driver_blank: bool) -> None:
        super().__init__(rows)
        self.matched = matched
        self.driver_blank = driver_blank
