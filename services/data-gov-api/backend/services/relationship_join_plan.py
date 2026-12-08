"""关系 join 计划的**唯一实现**：解析全部连接子句 + 判定「实例可生成性」（2026-09-17）。

背景（真机项目 198）：关系 `session_converts_to_service_order`（会话→工单，经桥表
`af_service_conversation_link`）只写了一条连接子句（会话↔桥表），`to_id_expression`
却指向第三张表 `af_service_order.id`。结果：

- 来源样本校验只验「这一条子句两侧的值能对上」+「端点身份列各自非空唯一」→ 判 **validated**，
  而这条关系**产生不了任何会话→工单实例**；
- 补全逻辑随后按 `side` 猜归属，在**工单对象**上建了一条来源指向**会话表**的承载属性，
  并自动编译成一条看起来正常的直连映射；
- 治理门禁最后报出一句**归错因**的话（「`service_session.dialogue_id` 缺承载属性」）。

这里把判定收拢成一份「join 计划」，供写入校验、治理门禁、补全逻辑、样例生成共用：

1. **驱动表必须出现在每一条连接子句里**——这是 data-sync `mapping_ir` 的硬契约
   （`关系 X 的连接条件不包含驱动表 Y；需要数据面提供多表关联上下文`）：驱动行是唯一
   能提供物理值的上下文。**例外（2026-10-15）**：当链路每张表都能由数据面按连接键补
   JOIN（在线关系型数据源 / 平台持久化来源，见 `services.relation_context_capability`）
   时，不含驱动表的子句不再判错，改记 `context_clauses` / `requires_data_plane_context`；
   调用方用 `resolve_via_context=True` 表达这一点。不可读的来源仍按硬错误处理。
2. **子句链必须把源端表与目标端表连起来**——否则这条关系不可能生成任何实例。
3. **两端点身份表都必须出现在链上**——`from/to_id_expression` 引用的是端点身份列，
   链上到不了那张表就没有值可渲染。

桥表（既非源端表也非目标端表）**允许**出现：data-sync 会沿子句把驱动行的值传播到
`rows_by_table`，两跳关系因此可以按驱动行直接生成实例；桥表是否建模成对象决定了
承载属性该落在哪里（见 `carrier_requirements`），但**不**决定关系能否生成。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from services.source_identity import canonical_source_token

RELATIONSHIP_JOIN_CONDITION_MISSING = "relationship_join_condition_missing"
RELATIONSHIP_JOIN_DRIVER_NOT_IN_CONDITION = "relationship_join_driver_not_in_condition"
RELATIONSHIP_JOIN_CHAIN_DISCONNECTED = "relationship_join_chain_disconnected"
RELATIONSHIP_JOIN_ENDPOINT_TABLE_NOT_REACHED = "relationship_join_endpoint_table_not_reached"

# 与 data-sync `pipeline/mapping_ir` 的 join 解析同形：table.field = table.field
_FIELD_EQUALITY = re.compile(
    r"^\s*([\w\u4e00-\u9fff.\-]+)\s*\.\s*([\w\u4e00-\u9fff\-]+)\s*=\s*"
    r"([\w\u4e00-\u9fff.\-]+)\s*\.\s*([\w\u4e00-\u9fff\-]+)\s*$"
)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple, set)) else [value]


def _clause_from_mapping(item: Mapping[str, Any]) -> dict[str, str] | None:
    left_table = _text(
        item.get("from_table") or item.get("left_table") or item.get("source_table")
    )
    left_field = _text(
        item.get("from_field") or item.get("left_field") or item.get("source_field")
    )
    right_table = _text(
        item.get("to_table") or item.get("right_table") or item.get("target_table")
    )
    right_field = _text(
        item.get("to_field") or item.get("right_field") or item.get("target_field")
    )
    if all((left_table, left_field, right_table, right_field)):
        return {
            "left_table": left_table,
            "left_field": left_field,
            "right_table": right_table,
            "right_field": right_field,
        }
    return None


def parse_join_conditions(rule: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """解析关系规则里的**全部**连接子句（字符串 AND 串 / 结构化数组两种历史形状）。

    这是 join 解析的唯一实现：`ontology_relationship_validation`、
    `ontology_workbench_quality`、`ontology_generation_service` 都必须走它，
    避免「校验看到全部子句、生成只看第一条」这种半截口径。
    """

    rule = _as_dict(rule)
    conditions: list[dict[str, str]] = []
    rows = rule.get("join_rows") or rule.get("joinRows") or rule.get("joins") or []
    for raw in _as_list(rows):
        clause = _clause_from_mapping(_as_dict(raw))
        if clause:
            conditions.append(clause)
    if conditions:
        return conditions

    raw_condition = rule.get("join_condition")
    raw_parts = _as_list(raw_condition)
    if isinstance(raw_condition, str):
        raw_parts = [
            part.strip()
            for part in re.split(r"\s+AND\s+", raw_condition, flags=re.IGNORECASE)
            if part.strip()
        ]
    for raw in raw_parts:
        if isinstance(raw, Mapping):
            clause = _clause_from_mapping(raw)
            if clause:
                conditions.append(clause)
            continue
        match = _FIELD_EQUALITY.fullmatch(_text(raw))
        if match:
            left_table, left_field, right_table, right_field = match.groups()
            conditions.append({
                "left_table": left_table,
                "left_field": left_field,
                "right_table": right_table,
                "right_field": right_field,
            })
    return conditions


def _issue(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "message": message, "severity": "error", **details}


def build_join_plan(
    *,
    rule: Mapping[str, Any] | None,
    source_table: str,
    target_table: str,
    driver_table: str = "",
    resolve_via_context: bool = False,
) -> dict[str, Any]:
    """返回 join 计划：子句、跳、端点表可达性与问题清单（纯函数）。

    ``keys`` 是每条子句在两端的 ``(table, field)``；``tables`` 是从源端表出发的
    连通顺序；``issues`` 非空表示这条关系**不可能生成实例**（必须 blocked/拒写）。

    ``resolve_via_context``（2026-10-15）：数据面能否为「不含驱动表的连接子句」补一次
    按连接键的 JOIN——在线关系型数据源与平台持久化来源都可以（判定见
    `services.relation_context_capability`）。为真时，这类子句**不再判为 error**，
    而是记进 `context_clauses` + `requires_data_plane_context`；为假时保持原有硬错误。
    """

    clauses = parse_join_conditions(rule)
    source_token = canonical_source_token(source_table)
    target_token = canonical_source_token(target_table)
    driver_token = canonical_source_token(driver_table)
    issues: list[dict[str, Any]] = []

    if not clauses:
        row_rule = _as_dict(rule)
        same_row = (
            row_rule.get('edge_generation_strategy') == 'same_table_split'
            and not any(row_rule.get(key) for key in ('join_condition', 'join_rows', 'joinRows', 'joins'))
            and bool(driver_token) and source_token == target_token == driver_token
        )
        if not same_row:
            issues.append(
                _issue(
                    RELATIONSHIP_JOIN_CONDITION_MISSING,
                    "关系没有可解析的连接条件（table.field = table.field），无法生成关系数据。",
                )
            )
        return {
            "ok": same_row,
            "clauses": [],
            "keys": [],
            "tables": [driver_token] if same_row else [],
            "driver_table": _text(driver_table),
            "bridge_tables": [],
            "issues": issues,
            "context_clauses": [],
            "requires_data_plane_context": False,
        }

    # ① 不含驱动表的连接子句：数据面可解析时不算错误（跨跳关系靠按连接键补 JOIN），
    #    否则保持硬错误——data-sync 只能按驱动行提供物理值。
    context_clauses: list[dict[str, Any]] = []
    if driver_token:
        for clause in clauses:
            left_token = canonical_source_token(clause["left_table"])
            right_token = canonical_source_token(clause["right_table"])
            if driver_token not in {left_token, right_token}:
                if resolve_via_context:
                    context_clauses.append(dict(clause))
                    continue
                issues.append(
                    _issue(
                        RELATIONSHIP_JOIN_DRIVER_NOT_IN_CONDITION,
                        (
                            "连接条件 "
                            f"{clause['left_table']}.{clause['left_field']} = "
                            f"{clause['right_table']}.{clause['right_field']} "
                            f"不包含驱动表 {_text(driver_table)}，且来源表当前无法由数据面补连接上下文；"
                            "请把驱动表放到每一条连接条件里（或改用可解析的驱动表），"
                            "或改用平台可读取的来源。"
                        ),
                        driver_table=_text(driver_table),
                        clause=dict(clause),
                    )
                )

    # ② 子句链必须把源端表与目标端表连通；③ 两端身份表必须在链上
    adjacency: dict[str, set[str]] = {}
    tables_in_order: list[str] = []
    for clause in clauses:
        left_token = canonical_source_token(clause["left_table"])
        right_token = canonical_source_token(clause["right_table"])
        for token in (left_token, right_token):
            if token and token not in tables_in_order:
                tables_in_order.append(token)
        if left_token and right_token and left_token != right_token:
            adjacency.setdefault(left_token, set()).add(right_token)
            adjacency.setdefault(right_token, set()).add(left_token)

    reached: set[str] = set()
    if source_token:
        queue = [source_token]
        reached.add(source_token)
        while queue:
            current = queue.pop()
            for neighbour in adjacency.get(current, set()):
                if neighbour not in reached:
                    reached.add(neighbour)
                    queue.append(neighbour)

    missing_endpoints = [
        table
        for table, token in (("source", source_token), ("target", target_token))
        if token and token not in tables_in_order
    ]
    if missing_endpoints:
        issues.append(
            _issue(
                RELATIONSHIP_JOIN_ENDPOINT_TABLE_NOT_REACHED,
                (
                    "连接条件没有引用"
                    + "、".join("源端对象主表" if item == "source" else "目标端对象主表" for item in missing_endpoints)
                    + "，两端的唯一标识就无从产生；请补上指向这一端主来源表的连接条件；"
                    "只做语义表达时保持现状即可。"
                ),
                missing_endpoints=missing_endpoints,
                source_table=_text(source_table),
                target_table=_text(target_table),
            )
        )
    elif target_token and reached and target_token not in reached:
        issues.append(
            _issue(
                RELATIONSHIP_JOIN_CHAIN_DISCONNECTED,
                (
                    f"连接条件把源端表 {_text(source_table)} 与目标端表 {_text(target_table)} "
                    "分别连到了不同的表上，两者不连通，无法生成关系数据；"
                    "请补齐中间跳（例如经关联表的第二跳）或改成「只写语义，不产生数据」。"
                ),
                source_table=_text(source_table),
                target_table=_text(target_table),
            )
        )

    keys: list[dict[str, str]] = []
    for clause in clauses:
        left_token = canonical_source_token(clause["left_table"])
        right_token = canonical_source_token(clause["right_table"])
        for table, field, counterpart_table, counterpart_field in (
            (
                clause["left_table"],
                clause["left_field"],
                clause["right_table"],
                clause["right_field"],
            ),
            (
                clause["right_table"],
                clause["right_field"],
                clause["left_table"],
                clause["left_field"],
            ),
        ):
            token = canonical_source_token(table)
            if token == source_token:
                role = "source"
            elif token == target_token:
                role = "target"
            else:
                # 既非源端表也非目标端表：桥接/中间表（驱动表常常就是这张桥表）
                role = "bridge"
            keys.append({
                "table": _text(table),
                "field": _text(field),
                "counterpart_table": _text(counterpart_table),
                "counterpart_field": _text(counterpart_field),
                "role": role,
            })

    bridge_tokens = {
        token
        for token in tables_in_order
        if token and token not in {source_token, target_token}
    }
    bridge_tables: list[str] = []
    for key in keys:
        if key["role"] != "bridge":
            continue
        if canonical_source_token(key["table"]) not in bridge_tokens:
            continue
        if key["table"] not in bridge_tables:
            bridge_tables.append(key["table"])
    return {
        "ok": not issues,
        "clauses": [dict(clause) for clause in clauses],
        "keys": keys,
        "tables": tables_in_order,
        "driver_table": _text(driver_table),
        "bridge_tables": bridge_tables,
        "issues": issues,
        # 需要数据面按连接键补一次 JOIN 的子句（数据面可解析时为真，见 resolve_via_context）
        "context_clauses": context_clauses,
        "requires_data_plane_context": bool(context_clauses),
    }
