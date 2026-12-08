"""Project M3 preview columns from the immutable publication plan."""

from __future__ import annotations

from app.publication.published_release import published_release_is_legacy

import json
import math
import re
from decimal import Decimal
from typing import Any

from app.api.schemas import M3RelationPreviewPayload
from app.m3_incremental import M3ValueError
from app.publication.context import (
    is_publishable_relationship,
    waived_relationship_keys as _waived_relationship_keys_from_plan,
)

from .mql import M3MQLContract
from .schema import (
    class_properties,
    property_name,
    m3_class_name,
    m3_field_name,
    m3_identifier,
    m3_relation_class_name,
    m3_rid_token_issue,
    m3_scoped_identifier,
)


SYSTEM_COLUMNS = frozenset({"_group", "_owner", "_tokens", "class", "day", "tags", "vtime"})


def _normalized(value: Any) -> str:
    return m3_identifier(value, fallback="unknown_field")


def _relation_columns(plan: dict[str, Any], contract: M3MQLContract) -> set[str]:
    ontology = plan.get("ontology") if isinstance(plan.get("ontology"), dict) else {}
    result = {_normalized(value) for value in contract.relation_names.values()}
    # 用户在治理待办里忽略过的关系（`relationship:<key>`）按"不进入投影"处理（2026-09-21 ③）
    waived_relationship_keys = _waived_relationship_keys_from_plan(plan)
    for relation in ontology.get("relationships") or []:
        if not isinstance(relation, dict):
            continue
        if not is_publishable_relationship(
            relation, waived_relationship_keys=waived_relationship_keys,
                allow_legacy_published=published_release_is_legacy(ontology, plan.get("project_id")) and not relation.get("relationship_definition")
        ):
            continue
        for value in (
            relation.get("relationship_key"),
            relation.get("relation_key"),
            relation.get("edge_name"),
            relation.get("relation_name"),
        ):
            if str(value or "").strip():
                result.add(_normalized(value))
        key = relation.get("relationship_key") or relation.get("relation_key")
        if key:
            result.add(_normalized(m3_scoped_identifier(
                contract.namespace,
                key,
                fallback="relation",
            )))
    return result


def allowed_columns(
    plan: dict[str, Any] | None,
    class_name: str,
    raw_columns: list[str],
) -> list[str]:
    if not plan:
        return [raw for raw in raw_columns if _normalized(raw) not in SYSTEM_COLUMNS]
    contract = M3MQLContract(plan)
    raw_by_name: dict[str, str] = {}
    for raw in raw_columns:
        normalized = _normalized(raw)
        if normalized and normalized not in raw_by_name:
            raw_by_name[normalized] = raw

    normalized_class = _normalized(class_name)
    declared = contract.column_types.get(normalized_class)
    if declared:
        return [raw_by_name[name] for name in declared if name in raw_by_name]

    excluded = SYSTEM_COLUMNS | _relation_columns(plan, contract)
    return [raw for raw in raw_columns if _normalized(raw) not in excluded]


def filter_class_fields(plan: dict[str, Any] | None, item: dict[str, Any]) -> dict[str, Any]:
    fields = [field for field in item.get("fields") or [] if isinstance(field, dict)]
    raw_names = [str(field.get("name") or "") for field in fields if field.get("name")]
    columns = allowed_columns(plan, str(item.get("name") or ""), raw_names)
    fields_by_name = {str(field.get("name") or ""): field for field in fields}
    filtered = [fields_by_name[name] for name in columns if name in fields_by_name]
    return {**item, "fields": filtered, "field_count": len(filtered)}


def _preview_json_value(value, kind):
    if kind not in {"json", "jsonb", "object", "array"} or not isinstance(value, str):
        return value

    def number(token):
        parsed = float(token)
        if not math.isfinite(parsed) or Decimal(str(parsed)) != Decimal(token):
            raise ValueError("value requires exact numeric text")
        return parsed

    try:
        decoded = json.loads(value, parse_float=number, parse_constant=number)
    except (ValueError, RecursionError):
        return value
    if kind == "array" and not isinstance(decoded, list) or kind == "object" and not isinstance(decoded, dict):
        return value
    return decoded


def filter_rows(
    plan: dict[str, Any] | None,
    class_name: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    raw_columns: list[str] = []
    for row in rows:
        for key in row:
            if key not in raw_columns:
                raw_columns.append(key)
    columns = allowed_columns(plan, class_name, raw_columns)
    allowed = set(columns)
    classes = ((plan or {}).get("ontology") or {}).get("classes") or []
    selected = next((item for item in classes if m3_class_name(item) == m3_class_name(class_name)), {})
    types = {m3_field_name(property_name(prop)): str(prop.get("canonical_type") or prop.get("data_type")
             or prop.get("dataType") or prop.get("type") or "").lower() for prop in class_properties(selected)}
    return {
        "columns": columns,
        "rows": [
            {column: _preview_json_value(row[column], types.get(m3_field_name(column))) for column in columns if column in row}
            for row in rows
        ],
        "hidden_columns": len([name for name in raw_columns if name not in allowed]),
        "hidden_column_names": [name for name in raw_columns if name not in allowed],
    }


def m3_relation_namespace(value: Any) -> str:
    text = str(value or "").strip().strip("/")
    if not text:
        raise M3ValueError(
            "missing_relation_namespace",
            "M3 关系写入必须指定目标命名空间",
        )
    return m3_identifier(text, fallback="default")


def extract_relation_sample_from_mql(
    mql: str,
    relation_name: str | None = None,
) -> dict[str, Any]:
    relation = m3_relation_class_name(relation_name) if relation_name else r"[\w-]+"
    pattern = (
        r"create\s*\(\s*['\"](?P<source>[^'\"]+)['\"]\s*\)"
        rf"\s*-\s*\[:(?P<relation>{relation})\]\s*->\s*"
        r"\(\s*['\"](?P<target>[^'\"]+)['\"]\s*\)"
    )
    match = re.search(pattern, str(mql or ""), flags=re.IGNORECASE)
    if not match:
        return {}
    return {
        "relation": m3_relation_class_name(match.group("relation")),
        "source": match.group("source"),
        "target": match.group("target"),
    }


def m3_node_pattern(value: Any, *, allow_wildcard: bool = True) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("M3 关系查询节点 ID 不能为空")
    if not allow_wildcard and "*" in text:
        raise ValueError("M3 关系查询精确节点 ID 不能包含通配星号")
    # Object RIDs reuse the source identity value verbatim.  The local
    # identity may itself be scoped (for example ``table_name:record_id``), so
    # accept non-empty colon-delimited segments after the M3 nickname.
    #
    # 2026-10-10 归一（生产项目 12 / 记录 #50）：这里以前**另写了一套更窄的正则**，
    # 与写入侧口径不一致 —— 写入允许的原样值（典型是 `2025-08-19 06:00` 这种带空格的
    # 时间戳身份）在回读时被判"节点 ID 无效"，任务跑到 100% 才失败。
    # 现在改调 `schema.m3_rid_token_issue()`：**写入与回读共用同一份语法**，
    # 写入侧（`m3_object_rid`）也在写之前用同一判据拦截 ⇒ 不会再出现"能写不能读"。
    issue = m3_rid_token_issue(text, allow_wildcard=allow_wildcard)
    if issue is not None:
        raise ValueError(f"M3 关系查询节点 ID 无效：{text}（{issue}）")
    return text


def m3_relation_query_name(value: Any) -> str:
    text = str(value or "").strip()
    if not text or text == "*":
        return "*"
    relation_name = m3_relation_class_name(text)
    if not relation_name:
        raise ValueError(f"M3 关系类型无效：{text}")
    return relation_name


def m3_relation_query_node_id(
    namespace: str,
    value: Any,
    *,
    allow_wildcard: bool,
) -> str:
    normalized_namespace = m3_relation_namespace(namespace)
    node_id = m3_node_pattern(value, allow_wildcard=allow_wildcard)
    if node_id.startswith("/"):
        path_parts = node_id.strip("/").split("/", 1)
        if len(path_parts) != 2 or not path_parts[1]:
            raise ValueError(f"M3 关系查询端点路径无效：{node_id}")
        endpoint_namespace, node_id = path_parts
        if endpoint_namespace != normalized_namespace:
            raise ValueError(
                f"M3 关系查询端点命名空间 {endpoint_namespace} "
                f"与目标命名空间 {normalized_namespace} 不一致"
            )
    if ":" not in node_id:
        raise ValueError("M3 关系查询端点必须是完整 RID")
    rid_prefix = node_id.split(":", 1)[0]
    if not rid_prefix.startswith(f"{normalized_namespace}_"):
        raise ValueError(
            f"M3 关系端点 RID 前缀 {rid_prefix} 与目标命名空间类 "
            f"nickname 前缀 {normalized_namespace}_ 不一致"
        )
    return node_id


def build_m3_relation_match_mql(payload: M3RelationPreviewPayload) -> str:
    source = m3_node_pattern(payload.source_id, allow_wildcard=False)
    if payload.namespace:
        source = m3_relation_query_node_id(
            payload.namespace,
            source,
            allow_wildcard=False,
        )
    relation = m3_relation_query_name(payload.relation_name)
    max_hops = max(1, min(int(payload.max_hops or 1), 5))
    relation_clause = (
        f"*{max_hops}"
        if relation == "*"
        else f":{relation}{f'*{max_hops}' if max_hops > 1 else ''}"
    )
    if payload.target_id:
        target = m3_node_pattern(payload.target_id, allow_wildcard=False)
        if payload.namespace:
            target = m3_relation_query_node_id(
                payload.namespace,
                target,
                allow_wildcard=False,
            )
    elif payload.target_pattern:
        target = m3_node_pattern(payload.target_pattern, allow_wildcard=True)
        if payload.namespace:
            target = m3_relation_query_node_id(
                payload.namespace,
                target,
                allow_wildcard=True,
            )
    else:
        target = None
    target_clause = f'"{target}"' if target else ""
    direction = str(payload.direction or "out").strip().lower()
    if direction in {"in", "incoming", "reverse"}:
        pattern = f'("{source}")<-[{relation_clause}]-({target_clause})'
    elif direction in {"both", "any", "undirected"}:
        pattern = f'("{source}")-[{relation_clause}]-({target_clause})'
    else:
        pattern = f'("{source}")-[{relation_clause}]->({target_clause})'
    suffix = " with attr=(id,name,.*)" if payload.include_attributes else ""
    return f"match{pattern}{suffix}"


def m3_relation_endpoint_identity(
    value: Any,
    namespace: str | None,
) -> str | None:
    text = str(value or "").strip()
    if not text:
        return ""
    if not namespace:
        return text
    normalized_namespace = m3_relation_namespace(namespace)
    if text.startswith("/"):
        path_parts = text.strip("/").split("/", 1)
        if len(path_parts) != 2 or path_parts[0] != normalized_namespace:
            return None
        text = path_parts[1]
    if ":" not in text or not text.split(":", 1)[0].startswith(
        f"{normalized_namespace}_"
    ):
        return None
    return text


def m3_relation_edge_matches_payload(
    edge: dict[str, Any],
    payload: M3RelationPreviewPayload,
) -> bool:
    relation = m3_relation_query_name(payload.relation_name)
    edge_relation = m3_relation_query_name(
        edge.get("class") or edge.get("relation") or edge.get("name")
    )
    if relation != "*" and edge_relation != relation:
        return False
    source = m3_relation_endpoint_identity(payload.source_id, payload.namespace)
    target = m3_relation_endpoint_identity(payload.target_id, payload.namespace)
    edge_source = m3_relation_endpoint_identity(edge.get("source"), payload.namespace)
    edge_target = m3_relation_endpoint_identity(edge.get("target"), payload.namespace)
    if source is None or target is None or edge_source is None or edge_target is None:
        return False
    direction = str(payload.direction or "out").lower()
    if direction in {"in", "incoming"}:
        return edge_target == source and (not target or edge_source == target)
    if direction in {"both", "any", "undirected"}:
        forward = edge_source == source and (not target or edge_target == target)
        reverse = edge_target == source and (not target or edge_source == target)
        return forward or reverse
    return edge_source == source and (not target or edge_target == target)


__all__ = [
    "allowed_columns",
    "build_m3_relation_match_mql",
    "extract_relation_sample_from_mql",
    "filter_class_fields",
    "filter_rows",
    "m3_node_pattern",
    "m3_relation_edge_matches_payload",
    "m3_relation_endpoint_identity",
    "m3_relation_namespace",
    "m3_relation_query_name",
    "m3_relation_query_node_id",
]
