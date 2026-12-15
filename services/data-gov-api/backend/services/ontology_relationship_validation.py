"""Source-data verification for formal source-backed ontology relationships."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from collections import Counter
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from app.time_utils import utc_now
from services.ontology_relationship_contract import (
    find_relationship_identity_expression_conflicts,
)
from services.release_validation_service import (
    build_schema_context_fingerprint,
    build_table_schema_fingerprint,
)
from services.source_data_reader import SourceDataReader
from services.object_row_policy import (
    ROW_POLICY_DISTINCT_BY_IDENTITY,
    ROW_POLICY_PER_ROW,
    entity_object_row_policy,
)
from services.relationship_source_roles import bind_relationship_role_refs
from services.relationship_validation_evidence import RELATIONSHIP_SOURCE_VALIDATION_CONTRACT
from services.source_identity import canonical_source_token
from services.source_value_binding import (
    infer_value_binding,
    resolve_single,
    resolve_values,
)


_FIELD_EQUALITY = re.compile(
    r"^\s*([^\s=.]+)\.([^\s=.]+)\s*=\s*"
    r"([^\s=.]+)\.([^\s=.]+)\s*$"
)
_IDENTITY_FIELD = re.compile(r"\{\s*([^{}.\s]+)\.([^{}.\s]+)\s*\}")


def _text(value: Any) -> str:
    return str(value or "").strip()


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list(value: Any) -> list[Any]:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _as_positive_int(value: Any) -> int | None:
    try:
        normalized = int(value)
    except (TypeError, ValueError):
        return None
    return normalized if normalized > 0 else None


def _table_key(value: Any) -> str:
    return canonical_source_token(value)


def _value_key(value: Any, binding: Mapping[str, Any] | None = None) -> str:
    # 2026-10-23：嵌套值（如 API「关联记录」的 ``[{sid,name}]``）不再整体 ``str()`` 参与比较，
    # 统一走平台唯一取值口径投影成键（``sid`` 等）；原始值不受影响。
    resolved, _status = resolve_single(value, binding)
    return resolved or ""


def _rule_binding_for(
    rule: Mapping[str, Any],
    table: Any,
    field: Any,
) -> dict[str, Any] | None:
    bindings = _dict(_dict(rule).get("value_bindings"))
    table_text = _text(table)
    field_text = _text(field)
    if not table_text or not field_text:
        return None
    for key in (
        f"{table_text}.{field_text}",
        f"{canonical_source_token(table_text)}.{field_text}",
    ):
        value = bindings.get(key)
        if isinstance(value, Mapping):
            return dict(value)
    return None


def _digest(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _issue(code: str, message: str, *, severity: str = "error", **details: Any) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        **details,
    }


def _source_field_ref_items(value: Any) -> list[dict[str, Any]]:
    """Flatten legacy and structured source-field reference shapes."""

    result: list[dict[str, Any]] = []
    for raw in _list(value):
        item = _dict(raw)
        nested_fields = item.get("fields")
        if isinstance(nested_fields, list):
            base = {key: value for key, value in item.items() if key != "fields"}
            for field in nested_fields:
                if isinstance(field, Mapping):
                    result.append({**base, **dict(field)})
            continue
        if item:
            result.append(item)
    return result


def _table_aliases(ref: Mapping[str, Any]) -> set[str]:
    aliases: set[str] = set()
    for raw in (
        _table_key(ref.get("table_name")),
        _table_key(ref.get("table")),
        _table_key(ref.get("table_ref")),
        _table_key(ref.get("source_alias")),
    ):
        if not raw:
            continue
        aliases.add(raw)
        # SQL join conditions usually use the technical table token while a
        # source reference may carry a schema-qualified table_ref.
        if "." in raw:
            aliases.add(raw.rsplit(".", 1)[-1])
    return aliases


from services.relation_fetch_spec import build_relation_fetch_evidence
from services.relation_context_capability import contexts_read_relation_context


def _join_conditions(rule: Mapping[str, Any]) -> list[dict[str, str]]:
    """解析关系规则里的**全部**连接子句（唯一实现：`services.relationship_join_plan`）。

    历史实现只认字符串 AND 串/结构化数组；现在统一委托，避免「校验看到全部子句、
    生成只看第一条」这种半截口径（真机项目 198 的桥表关系就是这么被判 validated 的）。
    """

    from services.relationship_join_plan import parse_join_conditions

    return parse_join_conditions(rule)


def _generatability_issues(
    payload: Mapping[str, Any],
    rule: Mapping[str, Any],
    identity_rules_by_entity: Mapping[str, Mapping[str, Any]],
    *,
    resolve_via_context: bool = False,
) -> list[dict[str, Any]]:
    """关系实例可生成性：join 计划必须自洽（驱动表在每条子句里、两端主表连通）。

    这一层是 2026-09-17 第五轮新增的**不变量**：过去只验「这条子句两侧的值能对上」+
    「端点身份列各自非空唯一」，于是一条只连到桥表一跳、目标端身份来自第三张表的规则
    也能拿 `validated`，却产生不了任何实例（真机项目 198）。

    `resolve_via_context`（2026-10-15）：链路每张表都能由数据面按连接键补 JOIN 时
    （在线关系型 / 平台持久化来源），「子句不含驱动表」不再判错——执行层已经有这条通路
    （`ExternalDatabaseSourceReader` / `PostgresSourceReader` 的 `resolve_relation_contexts`）。
    连通性与端点可达性两条判据不受影响，永远生效。
    """

    from services.relationship_join_plan import build_join_plan

    driver = _dict(rule.get("materialization_driver"))
    source_table = ""
    target_table = ""
    for direction, expression_key in (
        ("source", "from_id_expression"),
        ("target", "to_id_expression"),
    ):
        endpoint = _endpoint_key(payload, direction)
        identity_rule = _dict((identity_rules_by_entity or {}).get(endpoint))
        effective_table, _fields = _effective_identity_source(
            identity_rule, rule.get(expression_key)
        )
        if direction == "source":
            source_table = effective_table
        else:
            target_table = effective_table
    plan = build_join_plan(
        rule=rule,
        source_table=source_table,
        target_table=target_table,
        driver_table=_text(driver.get("table")),
        resolve_via_context=resolve_via_context,
    )
    return [dict(item) for item in plan["issues"]]


def _identity_field_refs(expression: Any) -> list[tuple[str, str]]:
    seen: set[tuple[str, str]] = set()
    refs: list[tuple[str, str]] = []
    for table_name, field_name in _IDENTITY_FIELD.findall(_text(expression)):
        item = (table_name, field_name)
        if item not in seen:
            seen.add(item)
            refs.append(item)
    return refs


def _effective_identity_source(
    identity_rule: Mapping[str, Any],
    expression: Any,
) -> tuple[str, list[str]]:
    """Return the table + key fields the endpoint identity actually reads.

    A ``multi_table_merge`` endpoint may legitimately use one of its
    ``source_key_mappings`` local keys in ``from/to_id_expression`` instead of
    the primary table.  When the expression carries ``{table.field}`` refs, the
    referenced table is the effective identity source; otherwise fall back to
    the declared primary table/key (legacy ``hash_v1(table.field)`` form).
    """
    rule = _dict(identity_rule)
    refs = _identity_field_refs(expression)
    if refs:
        tables = {_table_key(table) for table, _ in refs}
        if len(tables) == 1:
            return next(iter(tables)), [field for _, field in refs]
    primary_table = _table_key(rule.get("primary_source_table"))
    key_fields = [
        _text(field)
        for field in _list(rule.get("source_key_fields"))
        if _text(field)
    ]
    return primary_table, key_fields


def _short_table(table_name: str) -> str:
    """'af_service_order' -> 'service_order'；无常见前缀时原样返回。"""
    normalized = _table_key(table_name)
    for prefix in ("af_", "ods_", "dwd_", "dws_", "dim_", "stg_", "t_"):
        if normalized.startswith(prefix) and len(normalized) > len(prefix) + 2:
            return normalized[len(prefix):]
    return normalized


def _identity_join_candidates(
    identity: Mapping[str, Any],
    entity_name: str,
    entity_key: str,
) -> list[dict[str, Any]]:
    """Primary-first identity join candidates for the draft engine.

    Each candidate carries ``table``, ``key_fields``, ``id_expression`` and the
    best-known ``datasource_id``.  For ``multi_table_merge`` objects the
    ``source_key_mappings`` extension tables become additional candidates, so a
    relationship can be drafted against the local key of the source that sits
    on the same datasource as the other endpoint.
    """
    from services.ontology_relationship_contract import _substitute_identity_source

    rule = _dict(identity)
    primary_table = _table_key(_text(rule.get("primary_source_table")))
    primary_fields = [
        _text(field)
        for field in _list(rule.get("source_key_fields"))
        if _text(field)
    ]
    primary_expr = _text(rule.get("id_expression"))
    datasource_id = rule.get("datasource_id")
    candidates: list[dict[str, Any]] = []
    if primary_table and primary_fields:
        candidates.append({
            "table": primary_table,
            "key_fields": primary_fields,
            "id_expression": primary_expr
            or f"{{namespace}}_{entity_name or entity_key}:{{{primary_table}.{primary_fields[0]}}}",
            "datasource_id": datasource_id,
        })
    if str(rule.get("strategy") or rule.get("rule_type") or "").strip().lower() != "multi_table_merge":
        return candidates
    mappings = rule.get("source_key_mappings")
    if not isinstance(mappings, list):
        return candidates
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        table = _table_key(_text(mapping.get("table_name")))
        fields = [
            _text(field)
            for field in _list(mapping.get("source_key_fields"))
            if _text(field)
        ]
        if not table or not fields or len(fields) != len(primary_fields):
            continue
        variant = (
            _substitute_identity_source(primary_expr, table, fields)
            if primary_expr
            else ""
        )
        if not variant:
            variant = f"{{namespace}}_{entity_name or entity_key}:{{{table}.{fields[0]}}}"
        candidates.append({
            "table": table,
            "key_fields": fields,
            "id_expression": variant,
            "datasource_id": mapping.get("datasource_id") or datasource_id,
        })
    return candidates


def draft_semantic_only_materialization_rule(
    *,
    source_entity_key: str,
    target_entity_key: str,
    source_entity_name: str,
    target_entity_name: str,
    source_identity: Mapping[str, Any],
    target_identity: Mapping[str, Any],
    schema_rows: list[Any],
    facts: list[Mapping[str, Any]],
    evidence_refs: list[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """为 semantic_only 关系推导可直接绑定的来源规则草稿（纯确定性函数）。

    优先级：已核验来源关系事实 > 表间声明外键 > 端点表上的同名键列 >
    依据中的桥接表。只有事实充足时返回 available=true 的 relationship_rule
    草稿；桥接/同名键列等名称推导的候选带 requires_validation=true，
    绑定后必须经 validate_ontology_relationships 样本验证才可发布。
    """
    src_table = _table_key(_text(source_identity.get("primary_source_table")))
    tgt_table = _table_key(_text(target_identity.get("primary_source_table")))
    src_keys = [_text(field).casefold() for field in _list(source_identity.get("source_key_fields")) if _text(field)]
    tgt_keys = [_text(field).casefold() for field in _list(target_identity.get("source_key_fields")) if _text(field)]
    src_pk = src_keys[0] if src_keys else ""
    tgt_pk = tgt_keys[0] if tgt_keys else ""
    reasons: list[str] = []
    if not src_table or not tgt_table:
        return {"available": False, "reasons": ["两端的对象还没有确定主来源表，无法推导来源绑定"]}
    if not src_pk or not tgt_pk:
        return {"available": False, "reasons": ["两端的对象还没有确定唯一标识字段，无法推导连接键"]}

    schema_by_table: dict[str, Any] = {}
    for row in schema_rows:
        table_name = _table_key(getattr(row, "table_name", ""))
        if table_name:
            schema_by_table.setdefault(table_name, row)
        # 实体身份里常用中文别名（table_ref）当主表，如宽表「订单」的物理名是
        # table_bb6d4f05；草稿引擎必须同时按 table_ref 索引，否则找不到 schema 行、
        # 读不到列，同表字段分组会被误判为「无可绑定来源」。
        table_ref = _table_key(getattr(row, "table_ref", ""))
        if table_ref and table_ref != table_name:
            schema_by_table.setdefault(table_ref, row)
            short_ref = table_ref.rsplit(".", 1)[-1]
            if short_ref and short_ref != table_ref:
                schema_by_table.setdefault(short_ref, row)

    def endpoint_id_expression(identity: Mapping[str, Any], entity_name: str, table: str, pk_field: str) -> str:
        expression = _text(identity.get("id_expression"))
        if expression:
            return expression
        return f"{{namespace}}_{entity_name}:{{{table}.{pk_field}}}"

    def build_rule(
        *,
        join_condition: str,
        driver_table: str,
        driver_side: str,
        basis: str,
        requires_validation: bool,
        reason: str,
        from_id_expression: str | None = None,
        to_id_expression: str | None = None,
        edge_generation_strategy: str | None = None,
    ) -> dict[str, Any]:
        rule: dict[str, Any] = {
            "version": "relationship_rule/v2",
            "join_condition": join_condition,
            "from_id_expression": (
                from_id_expression
                or endpoint_id_expression(
                    source_identity, source_entity_name or source_entity_key, src_table, src_pk
                )
            ),
            "to_id_expression": (
                to_id_expression
                or endpoint_id_expression(
                    target_identity, target_entity_name or target_entity_key, tgt_table, tgt_pk
                )
            ),
            "materialization_driver": {
                "side": driver_side,
                "table": driver_table,
                "reason": reason,
            },
        }
        if edge_generation_strategy:
            rule["edge_generation_strategy"] = edge_generation_strategy
        return {
            "available": True,
            "basis": basis,
            "requires_validation": requires_validation,
            "note": reason,
            "relationship_rule": rule,
        }

    # 1) 已核验来源关系事实（确定性最高，不需要再验证）
    for fact in facts:
        if _text(fact.get("status")) != "verified":
            continue
        fact_src = _table_key(fact.get("source_table_name"))
        fact_tgt = _table_key(fact.get("target_table_name"))
        if {fact_src, fact_tgt} != {src_table, tgt_table}:
            continue
        fact_src_field = _text(fact.get("source_field_name"))
        fact_tgt_field = _text(fact.get("target_field_name"))
        if not fact_src_field or not fact_tgt_field:
            continue
        if fact_src == src_table:
            join = f"{src_table}.{fact_src_field} = {tgt_table}.{fact_tgt_field}"
            driver_side = "from"
        else:
            join = f"{src_table}.{fact_tgt_field} = {tgt_table}.{fact_src_field}"
            driver_side = "to"
        return build_rule(
            join_condition=join,
            driver_table=src_table if driver_side == "from" else tgt_table,
            driver_side=driver_side,
            basis="verified_source_fact",
            requires_validation=False,
            reason=f"已核验来源关系事实 {_text(fact.get('relationship_key'))}",
        )

    # 2) 表间声明外键
    for table_key, endpoint_role, other_table, other_pk in (
        (src_table, "from", tgt_table, tgt_pk),
        (tgt_table, "to", src_table, src_pk),
    ):
        row = schema_by_table.get(table_key)
        if row is None:
            continue
        for fk in _list(getattr(row, "foreign_keys", None)):
            if not isinstance(fk, Mapping):
                continue
            ref_table = _table_key(
                _text(
                    fk.get("target_table")
                    or fk.get("referenced_table_ref")
                    or fk.get("referenced_table")
                )
            )
            fk_column = _text(
                fk.get("column") or fk.get("source_column") or fk.get("from_field")
            )
            ref_field = _text(fk.get("referenced_column") or fk.get("target_column")) or other_pk
            if not ref_table or not fk_column:
                continue
            if ref_table != other_table:
                continue
            if endpoint_role == "from":
                join = f"{src_table}.{fk_column} = {tgt_table}.{ref_field}"
                driver_table, driver_side = src_table, "from"
            else:
                join = f"{tgt_table}.{fk_column} = {src_table}.{ref_field}"
                driver_table, driver_side = tgt_table, "to"
            return build_rule(
                join_condition=join,
                driver_table=driver_table,
                driver_side=driver_side,
                basis="declared_foreign_key",
                requires_validation=False,
                reason=f"{table_key}.{fk_column} 声明外键指向 {other_table}",
            )
    reasons.append("两端主表之间没有已核验来源事实或声明外键")

    # 2.5) 同表拆分（same_table_split）：两端对象映射到同一张物理表（宽表拆字段分组，
    # 或同一宽行内不同身份字段），关系由驱动表同一行内 from/to 键字段共同非空生成，
    # 不需要跨表 join。父键是子组合键前缀的包含关系（订单→订单明细）正属此类。
    if src_table == tgt_table:
        shared_row = schema_by_table.get(src_table)
        if shared_row is not None and source_entity_key != target_entity_key:
            shared_columns = _schema_fields(shared_row)
            src_missing = [field for field in src_keys if field not in shared_columns]
            tgt_missing = [field for field in tgt_keys if field not in shared_columns]
            if not src_missing and not tgt_missing:
                return build_rule(
                    join_condition=f"{src_table}.{src_pk} = {src_table}.{src_pk}",
                    driver_table=src_table,
                    driver_side="from",
                    basis="same_table_split",
                    requires_validation=True,
                    reason=(
                        f"{source_entity_key or '源对象'} 与 {target_entity_key or '目标对象'} 映射到"
                        f"同一张表 {src_table} 的字段分组，关系由同一行内键字段共同非空生成，"
                        "需经样本验证确认后再绑定"
                    ),
                    edge_generation_strategy="same_table_split",
                )
            reasons.append(
                f"两端对象映射到同一张表 {src_table}，但键字段缺失："
                f"源缺 {src_missing or '无'}，目标缺 {tgt_missing or '无'}"
            )
        elif shared_row is not None:
            reasons.append(
                "两端对象为同一实体（自关系）；若为父子层级（同表自连接），需显式声明 "
                "direct_fk 自连接（join_condition=<表>.<父指针列>=<表>.<主键>，"
                "from/to_id_expression 复用对象 id_expression），草稿引擎无法自动识别父指针列"
            )
        else:
            reasons.append(f"两端主表同为 {src_table}，但项目 Schema 中未找到该表")

    # 3) 端点表上的键列（如 target 表持有 session_id 指向 source 表）
    for table_key, endpoint_role in ((src_table, "from"), (tgt_table, "to")):
        row = schema_by_table.get(table_key)
        if row is None:
            continue
        columns = _schema_fields(row)
        if endpoint_role == "from":
            other_table, other_pk = tgt_table, tgt_pk
        else:
            other_table, other_pk = src_table, src_pk
        # 优先 <短表名>_id 的强信号；其次才是与对端键同名（且对端键不是通用 id）
        short_id = f"{_short_table(other_table)}_id"
        match = next((col for col in sorted(columns) if col == short_id), None)
        join_target = other_pk
        if match is None and other_pk and other_pk != "id":
            match = next((col for col in sorted(columns) if col == other_pk), None)
        # 放宽：对端主键不命中时，允许非主键的高唯一率业务键 join（如 city.city_code）。
        # 非主键 join 合法——外键指向唯一键即可，不必是主键。
        if match is None:
            other_row = schema_by_table.get(other_table)
            for key in _high_uniqueness_columns(other_row) if other_row is not None else []:
                if not key or key == "id" or key == other_pk:
                    continue
                short_key = f"{_short_table(other_table)}_{key}"
                match = next((col for col in sorted(columns) if col == short_key), None)
                if match is None:
                    match = next((col for col in sorted(columns) if col == key), None)
                if match is not None:
                    join_target = key
                    break
        if not match:
            continue
        if endpoint_role == "from":
            join = f"{tgt_table}.{join_target} = {src_table}.{match}"
            driver_table, driver_side = src_table, "from"
        else:
            join = f"{src_table}.{join_target} = {tgt_table}.{match}"
            driver_table, driver_side = tgt_table, "to"
        return build_rule(
            join_condition=join,
            driver_table=driver_table,
            driver_side=driver_side,
            basis="endpoint_key_column",
            requires_validation=True,
            reason=f"{table_key}.{match} 与对端键 {other_table}.{join_target} 同名，需经样本验证确认取值一致后再绑定",
        )
    reasons.append("两端的表上没有与对端键同名的键列")

    # 4) 依据引用中的桥接表（如 af_service_conversation_link 同时持有两端键）
    refs: list[tuple[str, str]] = []
    for ref in _list(evidence_refs):
        item = _dict(ref)
        if not item:
            continue
        table = _table_key(item.get("table_name") or item.get("table"))
        field = _text(item.get("field_name") or item.get("field"))
        if table and field:
            refs.append((table, field.casefold()))
    if refs:
        endpoint_tables = {src_table, tgt_table}
        bridge_tables = {table for table, _ in refs if table not in endpoint_tables}
        for bridge in sorted(bridge_tables):
            bridge_row = schema_by_table.get(bridge)
            if bridge_row is None:
                continue
            bridge_cols = _schema_fields(bridge_row)
            # 优先匹配 <短表名>_id 形式的桥接列，避免把桥接表自己的主键 id 误当连接键
            def bridge_key_field(other_pk: str, other_table: str, exclude: str | None = None) -> str | None:
                short_id = f"{_short_table(other_table)}_id"
                primary = next((col for col in sorted(bridge_cols) if col == short_id and col != exclude), None)
                if primary:
                    return primary
                if other_pk and other_pk != "id":
                    fallback = next(
                        (col for col in sorted(bridge_cols) if col == other_pk and col != exclude),
                        None,
                    )
                    if fallback:
                        return fallback
                return None

            src_bridge_field = bridge_key_field(src_pk, src_table)
            tgt_bridge_field = bridge_key_field(tgt_pk, tgt_table, exclude=src_bridge_field)
            if src_bridge_field and tgt_bridge_field:
                return build_rule(
                    join_condition=(
                        f"{src_table}.{src_pk} = {bridge}.{src_bridge_field} "
                        f"AND {bridge}.{tgt_bridge_field} = {tgt_table}.{tgt_pk}"
                    ),
                    driver_table=bridge,
                    driver_side="from",
                    basis="bridge_table",
                    requires_validation=True,
                    reason=f"中间关联表 {bridge} 同时持有两端键字段，需经样本验证确认取值一致后再绑定",
                )
        reasons.append("依据引用的中间关联表没有同时持有两端键字段")
    else:
        reasons.append("关系没有记录可用的 source_field 依据引用")

    # 5) 跨数据源 multi_table_merge 的同源本地键连接：主表跨数据源导致前四步
    #    （只认主表）找不到同源 join 时，尝试用 source_key_mappings 里与对端同
    #    数据源的扩展表作为连接侧，并用其本地键表达式生成端点 ID。
    src_candidates = _identity_join_candidates(source_identity, source_entity_name, source_entity_key)
    tgt_candidates = _identity_join_candidates(target_identity, target_entity_name, target_entity_key)
    table_datasource: dict[str, Any] = {}
    for row in schema_rows:
        table_key = _table_key(getattr(row, "table_name", ""))
        if table_key and getattr(row, "data_source_id", None) is not None:
            table_datasource.setdefault(table_key, getattr(row, "data_source_id", None))

    def _candidate_datasource(candidate: dict[str, Any]) -> int | None:
        ds = candidate.get("datasource_id")
        try:
            if ds not in (None, "", 0, "0"):
                return int(ds)
        except (TypeError, ValueError):
            pass
        ds = table_datasource.get(candidate["table"])
        try:
            return int(ds) if ds not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            return None

    for src_cand in src_candidates:
        for tgt_cand in tgt_candidates:
            if (src_cand["table"], tgt_cand["table"]) == (src_table, tgt_table):
                continue
            src_ds = _candidate_datasource(src_cand)
            tgt_ds = _candidate_datasource(tgt_cand)
            if src_ds is None or tgt_ds is None or src_ds != tgt_ds:
                continue
            src_pk_c = src_cand["key_fields"][0] if src_cand["key_fields"] else ""
            tgt_pk_c = tgt_cand["key_fields"][0] if tgt_cand["key_fields"] else ""
            src_row = schema_by_table.get(src_cand["table"])
            tgt_row = schema_by_table.get(tgt_cand["table"])
            if src_row is None or tgt_row is None:
                continue
            src_cols = _schema_fields(src_row)
            tgt_cols = _schema_fields(tgt_row)
            # 目标表持有源本地键列（如 af_service_intake.dialogue_id 指向 af_customer_service_session.dialogue_id）
            tgt_match = next(
                (col for col in sorted(tgt_cols) if col == f"{_short_table(src_cand['table'])}_id"),
                None,
            )
            if tgt_match is None and src_pk_c and src_pk_c != "id":
                tgt_match = next((col for col in sorted(tgt_cols) if col == src_pk_c), None)
            if tgt_match:
                return build_rule(
                    join_condition=f"{src_cand['table']}.{src_pk_c} = {tgt_cand['table']}.{tgt_match}",
                    driver_table=tgt_cand["table"],
                    driver_side="to",
                    basis="multi_table_merge_local_key",
                    requires_validation=True,
                    reason=(
                        f"源对象为 multi_table_merge，用其扩展表 {src_cand['table']} 的本地键 "
                        f"与目标表 {tgt_cand['table']}.{tgt_match} 在同数据源内连接，"
                        "需经样本验证确认取值一致后再绑定"
                    ),
                    from_id_expression=src_cand["id_expression"],
                    to_id_expression=tgt_cand["id_expression"],
                )
            # 源表持有目标本地键列
            src_match = next(
                (col for col in sorted(src_cols) if col == f"{_short_table(tgt_cand['table'])}_id"),
                None,
            )
            if src_match is None and tgt_pk_c and tgt_pk_c != "id":
                src_match = next((col for col in sorted(src_cols) if col == tgt_pk_c), None)
            if src_match:
                return build_rule(
                    join_condition=f"{src_cand['table']}.{src_match} = {tgt_cand['table']}.{tgt_pk_c}",
                    driver_table=src_cand["table"],
                    driver_side="from",
                    basis="multi_table_merge_local_key",
                    requires_validation=True,
                    reason=(
                        f"源对象为 multi_table_merge，用其扩展表 {src_cand['table']}.{src_match} "
                        f"连接目标表 {tgt_cand['table']} 的本地键，"
                        "需经样本验证确认取值一致后再绑定"
                    ),
                    from_id_expression=src_cand["id_expression"],
                    to_id_expression=tgt_cand["id_expression"],
                )
    reasons.append("跨数据源 multi_table_merge 的扩展表与对端表之间没有同源键列")
    return {"available": False, "reasons": reasons}


def _schema_fields(schema: TableSchema) -> set[str]:
    fields: set[str] = set()
    for raw in list(schema.columns or []):
        field_name = (
            raw.get("name") or raw.get("column_name")
            if isinstance(raw, Mapping)
            else raw
        )
        normalized = _text(field_name)
        if normalized:
            fields.add(normalized.casefold())
    return fields


def _schema_column_map(schema: TableSchema) -> dict[str, dict[str, Any]]:
    """返回 {casefolded 列名: 列元数据}，元数据含原始名/主键/身份/唯一率信号。"""
    columns: dict[str, dict[str, Any]] = {}
    for raw in list(schema.columns or []):
        if isinstance(raw, Mapping):
            column = dict(raw)
            field_name = column.get("name") or column.get("column_name")
        else:
            column = {"name": raw}
            field_name = raw
        normalized = _text(field_name)
        if not normalized:
            continue
        columns.setdefault(normalized.casefold(), {
            "name": normalized,
            "primary_key": bool(column.get("primary_key") or column.get("is_primary_key")),
            "is_identifier": bool(column.get("is_identifier")),
            "field_role": _text(column.get("field_role") or "").strip(),
            "unique_rate": column.get("unique_rate"),
        })
    return columns


def _high_uniqueness_columns(schema: TableSchema) -> list[str]:
    """可作为 join 目标端的候选列名（主键/身份字段/唯一率≥0.95 的业务键），casefolded。"""
    column_map = _schema_column_map(schema)
    keys: list[str] = []
    business: list[str] = []
    for folded, meta in column_map.items():
        rate = meta.get("unique_rate")
        try:
            numeric_rate = float(rate) if rate is not None else None
        except (TypeError, ValueError):
            numeric_rate = None
        if meta.get("primary_key") or meta.get("is_identifier"):
            keys.append(folded)
        elif numeric_rate is not None and numeric_rate >= 0.95:
            business.append(folded)
    return [*keys, *business]


def _endpoint_key(relationship: Mapping[str, Any], direction: str) -> str:
    keys = (
        ("source_entity_key", "from_class", "source_entity", "from")
        if direction == "source"
        else ("target_entity_key", "to_class", "target_entity", "to")
    )
    return next((_text(relationship.get(key)) for key in keys if _text(relationship.get(key))), "")


def _identity_contract_issues(
    relationship: Mapping[str, Any],
    identity_rules_by_entity: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    rule = _dict(relationship.get("relationship_rule"))
    if _dict(relationship.get("relationship_definition")):
        # 新定义的行角色只改变取值上下文，不能改变对象所属的物理来源或身份值。
        from services.relationship_source_roles import relationship_table_sources

        sources = relationship_table_sources(rule)
        for direction in ("source", "target"):
            endpoint = _endpoint_key(relationship, direction)
            identity = _dict(identity_rules_by_entity.get(endpoint))
            alias = _text(rule.get(direction + "_table_alias"))
            source = _dict(sources.get(alias))
            expected_table = identity.get("primary_source_table") or identity.get("table_name")
            valid = bool(alias and source and _table_key(source.get("table_name")) == _table_key(expected_table))
            for key in ("datasource_id", "schema_name", "table_ref"):
                expected = identity.get(key)
                actual = source.get(key)
                if key == "datasource_id":
                    valid = valid and _as_positive_int(expected) is not None and _as_positive_int(actual) == _as_positive_int(expected)
                else:
                    valid = valid and _text(actual) == _text(expected)
            if not valid:
                issues.append(_issue(
                    "relationship_endpoint_role_source_mismatch",
                    "关系行角色必须绑定对应端点对象的身份来源。",
                    direction=direction, endpoint=endpoint, source_alias=alias,
                    actual_source=source,
                ))
    for direction, expression_key in (
        ("source", "from_id_expression"),
        ("target", "to_id_expression"),
    ):
        endpoint = _endpoint_key(relationship, direction)
        identity_rule = _dict(identity_rules_by_entity.get(endpoint))
        if _text(identity_rule.get("id_expression")):
            continue
        issues.append(_issue(
            "relationship_endpoint_identity_missing",
            "关系两端的对象尚未配置可验证的 identity_rule.id_expression。",
            direction=direction,
            endpoint=endpoint or None,
            expression_key=expression_key,
        ))
    for conflict in find_relationship_identity_expression_conflicts(
        [dict(relationship)],
        identity_rules_by_entity={
            str(key): _dict(value)
            for key, value in identity_rules_by_entity.items()
        },
    ):
        issues.append(_issue(
            "relationship_rule_identity_expression_mismatch",
            "关系两端 ID 表达式未复用对象当前身份规则。",
            **conflict,
        ))
    return issues


async def _resolve_table_contexts(
    db: AsyncSession,
    *,
    project_id: int,
    source_refs: list[dict[str, Any]],
    required_fields: Mapping[str, set[str]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Resolve table labels to one project-owned datasource and schema each."""

    contexts: dict[str, dict[str, Any]] = {}
    issues: list[dict[str, Any]] = []
    for table_key, fields in required_fields.items():
        candidates = [
            ref for ref in source_refs
            if table_key in _table_aliases(ref)
            and _as_positive_int(ref.get("datasource_id")) is not None
        ]
        if not candidates:
            # 旧数据可能只保存了表名而没有 datasource_id（编辑弹框历史版本、
            # 第三方写入等）：按项目范围自动解析。项目内唯一匹配直接绑定；
            # 多个数据源同名时给出可执行的两义提示，而不是笼统的“未绑定”。
            project_schemas = (
                await db.execute(
                    select(TableSchema)
                    .join(DataSource, TableSchema.data_source_id == DataSource.id)
                    .where(DataSource.project_id == int(project_id))
                )
            ).scalars().all()
            fallback_matches = [
                schema for schema in project_schemas
                if table_key in {
                    _table_key(schema.table_name),
                    _table_key(schema.table_ref),
                    (
                        _table_key(schema.table_ref).rsplit(".", 1)[-1]
                        if _table_key(schema.table_ref)
                        else ""
                    ),
                }
            ]
            datasource_ids = sorted({int(schema.data_source_id) for schema in fallback_matches})
            if len(datasource_ids) == 1:
                candidates = [{
                    "datasource_id": datasource_ids[0],
                    "table_name": table_key,
                }]
            elif not datasource_ids:
                issues.append(_issue(
                    "relationship_source_binding_missing",
                    "项目内没有找到该来源表（表尚未纳入当前 Schema，或引用的是其他项目的表）。",
                    table_name=table_key,
                ))
                continue
            else:
                issues.append(_issue(
                    "relationship_source_binding_ambiguous",
                    "关系规则引用的表在项目多个数据源中存在，请在编辑弹框中选择并绑定唯一数据源。",
                    table_name=table_key,
                    datasource_ids=datasource_ids,
                ))
                continue
        candidates_by_datasource: dict[int, list[dict[str, Any]]] = {}
        for candidate in candidates:
            datasource_id = _as_positive_int(candidate.get("datasource_id"))
            if datasource_id is not None:
                candidates_by_datasource.setdefault(datasource_id, []).append(candidate)
        matching_datasources = []
        for datasource_id, refs in candidates_by_datasource.items():
            known_fields = {
                _text(ref.get("field_name") or ref.get("field")).casefold()
                for ref in refs
                if _text(ref.get("field_name") or ref.get("field"))
            }
            if not known_fields or {field.casefold() for field in fields}.issubset(known_fields):
                matching_datasources.append(datasource_id)
        selected_datasources = matching_datasources or sorted(candidates_by_datasource)
        if len(selected_datasources) != 1:
            issues.append(_issue(
                "relationship_source_binding_ambiguous",
                "关系规则引用的表在多个数据源中存在，请使用 datasource_id 绑定唯一来源。",
                table_name=table_key,
                datasource_ids=selected_datasources,
            ))
            continue
        datasource_id = selected_datasources[0]
        refs = candidates_by_datasource[datasource_id]
        reference = next(
            (ref for ref in refs if _table_key(ref.get("table_name")) == table_key),
            refs[0],
        )
        datasource = await db.scalar(
            select(DataSource).where(
                DataSource.id == datasource_id,
                DataSource.project_id == int(project_id),
            )
        )
        if datasource is None:
            issues.append(_issue(
                "relationship_source_datasource_not_found",
                "关系引用的数据源不存在或不属于当前项目。",
                table_name=table_key,
                datasource_id=datasource_id,
            ))
            continue
        schema_rows = await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == datasource_id)
        )
        requested_schema_name = _text(reference.get("schema_name"))
        requested_ref = _table_key(reference.get("table_ref"))
        requested_physical = _table_key(reference.get("table_name"))
        schema_matches = [
            schema for schema in schema_rows.scalars().all()
            if (
                not requested_schema_name
                or _text(schema.schema_name) == requested_schema_name
            )
            and (
                table_key in {
                    _table_key(schema.table_name),
                    _table_key(schema.table_ref),
                    _table_key(schema.table_ref).rsplit(".", 1)[-1]
                    if _table_key(schema.table_ref)
                    else "",
                }
                or requested_physical and requested_physical == _table_key(schema.table_name)
                or requested_ref
                and requested_ref in {
                    _table_key(schema.table_name),
                    _table_key(schema.table_ref),
                }
            )
        ]
        if len(schema_matches) != 1:
            issues.append(_issue(
                "relationship_source_schema_unavailable",
                "关系引用的来源表没有唯一的当前 Schema，无法验证字段和版本。",
                table_name=table_key,
                datasource_id=datasource_id,
                schema_match_count=len(schema_matches),
            ))
            continue
        schema = schema_matches[0]
        contexts[table_key] = {
            "datasource": datasource,
            "schema": schema,
            "table_name": str(schema.table_name),
            "schema_name": schema.schema_name,
            "table_ref": schema.table_ref,
            "required_fields": set(fields),
        }
    return contexts, issues


def _source_version(context: Mapping[str, Any]) -> dict[str, Any]:
    datasource = context["datasource"]
    schema = context["schema"]
    return {
        "datasource_id": int(datasource.id),
        "datasource_type": str(datasource.type or ""),
        "table_name": str(schema.table_name or ""),
        "schema_name": schema.schema_name,
        "table_ref": schema.table_ref,
        "schema_fingerprint": build_table_schema_fingerprint(schema.columns),
        "data_revision_id": getattr(datasource, "current_data_revision_id", None),
        "datasource_updated_at": (
            datasource.updated_at.isoformat()
            if getattr(datasource, "updated_at", None) is not None
            else None
        ),
    }


async def _read_source_samples(
    reader: SourceDataReader,
    *,
    db: AsyncSession,
    project_id: int,
    contexts: Mapping[str, Mapping[str, Any]],
    sample_size: int,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    samples: dict[str, list[dict[str, Any]]] = {}
    issues: list[dict[str, Any]] = []
    for table_key, context in contexts.items():
        datasource = context["datasource"]
        # begin_nested 会先 flush 外层编辑；建立失败必须上抛，不能伪装成读失败。
        nested = await db.begin_nested()
        try:
            result = await reader.read_table_sample(
                project_id=project_id,
                datasource_id=int(datasource.id),
                table_name=context["table_name"],
                schema_name=context["schema_name"],
                table_ref=context["table_ref"],
                limit=sample_size,
                purpose="relationship_validation",
                strategy="spread",
            )
            await nested.commit()
        except Exception as exc:
            await nested.rollback()
            issues.append(_issue(
                "relationship_source_sample_read_failed",
                "无法读取关系来源表的受控样本。",
                blocking=True,
                technical_issue=True,
                table_name=table_key,
                datasource_id=int(datasource.id),
                detail=str(exc)[:300],
            ))
            continue
        rows = [dict(row) for row in (result.rows or []) if isinstance(row, Mapping)]
        samples[table_key] = rows
        if not rows:
            issues.append(_issue(
                "relationship_source_sample_empty",
                "关系来源表当前没有可验证的样本行。",
                severity="warning",
                table_name=table_key,
                datasource_id=int(datasource.id),
            ))
    return samples, issues


def _required_fields(
    rule: Mapping[str, Any],
    conditions: list[dict[str, str]],
    identity_rules_by_entity: Mapping[str, Mapping[str, Any]] | None = None,
    relationship: Mapping[str, Any] | None = None,
) -> dict[str, set[str]]:
    required: dict[str, set[str]] = {}

    def add(table_name: Any, field_name: Any) -> None:
        table_key = _table_key(table_name)
        field = _text(field_name)
        if table_key and field:
            required.setdefault(table_key, set()).add(field)

    for condition in conditions:
        add(condition["left_table"], condition["left_field"])
        add(condition["right_table"], condition["right_field"])
    driver = _dict(rule.get("materialization_driver"))
    driver_table = _text(driver.get("table"))
    if driver_table:
        required.setdefault(_table_key(driver_table), set())
    # 身份字段按表达式实际引用的表取：multi_table_merge 端点可能用扩展表本地键，
    # 不能无条件把身份主表（可能落在另一数据源）拉进关系来源上下文。
    for direction, expression_key in (
        ("source", "from_id_expression"),
        ("target", "to_id_expression"),
    ):
        endpoint = _endpoint_key(relationship or {}, direction)
        identity_rule = _dict((identity_rules_by_entity or {}).get(endpoint))
        effective_table, effective_fields = _effective_identity_source(
            identity_rule, rule.get(expression_key)
        )
        for field_name in effective_fields:
            add(effective_table, field_name)
    return required


def _schema_field_issues(
    contexts: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for table_key, context in contexts.items():
        available = _schema_fields(context["schema"])
        missing = sorted(
            field for field in context["required_fields"]
            if field.casefold() not in available
        )
        if missing:
            issues.append(_issue(
                "relationship_source_field_not_found",
                "关系规则引用的字段不在当前来源 Schema 中。",
                table_name=table_key,
                missing_fields=missing,
            ))
    return issues


def _identity_sample_evidence(
    rule: Mapping[str, Any],
    samples: Mapping[str, list[dict[str, Any]]],
    identity_rules_by_entity: Mapping[str, Mapping[str, Any]],
    relationship: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    evidence: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for direction, expression_key in (
        ("source", "from_id_expression"),
        ("target", "to_id_expression"),
    ):
        endpoint = _endpoint_key(relationship, direction)
        identity_rule = _dict(identity_rules_by_entity.get(endpoint))
        effective_table, effective_fields = _effective_identity_source(
            identity_rule, rule.get(expression_key)
        )
        if effective_table and effective_fields:
            identity_rows = samples.get(effective_table, [])
            identity_values = [
                tuple(
                    _value_key(
                        row.get(field),
                        _rule_binding_for(rule, effective_table, field),
                    )
                    for field in effective_fields
                )
                for row in identity_rows
            ]
            non_empty_identities = [
                value for value in identity_values
                if all(value)
            ]
            distinct_identity_count = len(set(non_empty_identities))
            empty_identity_count = len(identity_values) - len(non_empty_identities)
            duplicate_identity_count = len(non_empty_identities) - distinct_identity_count
            # 2026-11-04：端点对象的去重口径（显式 row_policy 或 strategy 等价写法）——
            # 维对象在事实表里同一身份多行是正常形态，不能按 per_row 一律阻断。
            endpoint_row_policy = entity_object_row_policy({"identity_rule": identity_rule})
            endpoint_explicit_row_policy = str(identity_rule.get("row_policy") or "").strip().lower()
            identity_item = {
                "direction": direction,
                "endpoint": endpoint or None,
                "table_name": effective_table,
                "key_fields": effective_fields,
                "row_policy": endpoint_row_policy,
                "sample_row_count": len(identity_rows),
                "non_empty_identity_count": len(non_empty_identities),
                "distinct_identity_count": distinct_identity_count,
                "empty_identity_count": empty_identity_count,
                "duplicate_identity_count": duplicate_identity_count,
            }
            evidence.append(identity_item)
            if empty_identity_count:
                issues.append(_issue(
                    "relationship_endpoint_identity_values_missing",
                    "关系两端的对象的已声明身份字段在当前来源样本中存在空值。",
                    **identity_item,
                ))
            if duplicate_identity_count:
                duplicates_allowed = (
                    endpoint_row_policy == ROW_POLICY_DISTINCT_BY_IDENTITY
                    or endpoint_explicit_row_policy != ROW_POLICY_PER_ROW
                )
                if duplicates_allowed:
                    issues.append(_issue(
                        "relationship_endpoint_identity_deduplicated",
                        (
                            "关系端点的对象在来源样本中同一身份多行；该对象按身份去重"
                            f"（row_policy={endpoint_row_policy}），物化时会收敛为一条，不阻断关系。"
                        ),
                        severity="info",
                        **identity_item,
                        recommended_identity_rule={
                            "row_policy": ROW_POLICY_DISTINCT_BY_IDENTITY,
                            "source_key_fields": list(effective_fields),
                            "primary_source_table": effective_table,
                            "id_expression": str(identity_rule.get("id_expression") or "").strip() or None,
                        },
                        accepted_expressions=[
                            value
                            for value in [str(identity_rule.get("id_expression") or "").strip()]
                            if value
                        ],
                    ))
                else:
                    issues.append(_issue(
                        "relationship_endpoint_identity_duplicates",
                        "关系两端的对象的已声明身份字段在当前来源样本中不唯一。",
                        **identity_item,
                        recommended_identity_rule={
                            "row_policy": ROW_POLICY_DISTINCT_BY_IDENTITY,
                            "source_key_fields": list(effective_fields),
                            "primary_source_table": effective_table,
                            "id_expression": str(identity_rule.get("id_expression") or "").strip() or None,
                        },
                        accepted_expressions=[
                            value
                            for value in [str(identity_rule.get("id_expression") or "").strip()]
                            if value
                        ],
                    ))
        refs = _identity_field_refs(rule.get(expression_key))
        if not refs and effective_table and effective_fields:
            # Legacy identity expressions commonly use ``{id}`` rather than
            # ``{table.id}``; the endpoint rule still gives us an explicit
            # table/key contract to verify.
            refs = [
                (effective_table, field)
                for field in effective_fields
            ]
        if not refs:
            issues.append(_issue(
                "relationship_endpoint_identity_unverifiable",
                "关系两端 ID 表达式没有可读取的 {table.field} 引用。",
                direction=direction,
                expression_key=expression_key,
            ))
            continue
        for table_name, field_name in refs:
            rows = samples.get(_table_key(table_name), [])
            binding = _rule_binding_for(rule, table_name, field_name)
            non_empty = sum(1 for row in rows if _value_key(row.get(field_name), binding))
            item = {
                "direction": direction,
                "expression_key": expression_key,
                "table_name": table_name,
                "field_name": field_name,
                "sample_row_count": len(rows),
                "non_empty_value_count": non_empty,
            }
            evidence.append(item)
            # 空表（暂无数据）不阻断：与 data_quality_investigations 的
            # zero_materialized 空表不阻断口径一致，避免「来源表尚无数据」
            # 被误判为「端点身份字段为空」而阻断手动关系校验。
            if rows and not non_empty:
                issues.append(_issue(
                    "relationship_endpoint_identity_values_missing",
                    "关系两端 ID 表达式在当前来源样本中没有非空值。",
                    direction=direction,
                    expression_key=expression_key,
                    table_name=table_name,
                    field_name=field_name,
                ))
    return evidence, issues


def _join_sample_evidence(
    rule: Mapping[str, Any],
    conditions: list[dict[str, str]],
    samples: Mapping[str, list[dict[str, Any]]],
    relationship: Mapping[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    evidence: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    driver_table = _table_key(_dict(rule.get("materialization_driver")).get("table"))
    orphan_handling = _text(rule.get("orphan_handling")) or "report"
    value_bindings = _dict(rule.get("value_bindings"))

    def binding_for(table: Any, field: Any) -> dict[str, Any] | None:
        table_text = _text(table)
        field_text = _text(field)
        if not table_text or not field_text:
            return None
        for key in (
            f"{table_text}.{field_text}",
            f"{canonical_source_token(table_text)}.{field_text}",
        ):
            value = value_bindings.get(key)
            if isinstance(value, Mapping):
                return dict(value)
        return None
    oriented_conditions: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for condition in conditions:
        left_table = _table_key(condition["left_table"])
        left_field = condition["left_field"]
        right_table = _table_key(condition["right_table"])
        right_field = condition["right_field"]
        if driver_table == right_table and driver_table != left_table:
            left_table, left_field, right_table, right_field = (
                right_table,
                right_field,
                left_table,
                left_field,
            )
        oriented_conditions.setdefault((left_table, right_table), []).append({
            "left_field": left_field,
            "right_field": right_field,
            "condition": condition,
        })
        left_rows = samples.get(left_table, [])
        right_rows = samples.get(right_table, [])
        # 2026-10-23：连接字段可能是 API 的「关联记录」数组（``[{sid,name}]``），
        # 由平台统一投影成键后再比较；多值按「一对多」逐值计数（物化侧同步扇出）。
        left_lists = [
            resolve_values(row.get(left_field), binding_for(left_table, left_field))
            for row in left_rows
        ]
        right_lists = [
            resolve_values(row.get(right_field), binding_for(right_table, right_field))
            for row in right_rows
        ]
        ambiguous_row_count = sum(
            1 for values in (*left_lists, *right_lists) if len(values) > 1
        )
        left_values = [value for values in left_lists for value in values]
        left_counts = Counter(left_values)
        right_values = {value for values in right_lists for value in values}
        right_counts = Counter(value for values in right_lists for value in values)
        # 嵌套结构但取不到可用键：给出「声明取值路径」的具体提示，而不是只说 0 命中。
        nested_unresolved_values: list[Any] = []
        for row in (*left_rows, *right_rows):
            for field, table in ((left_field, left_table), (right_field, right_table)):
                binding = binding_for(table, field)
                raw = row.get(field)
                if isinstance(raw, (list, dict)) and not resolve_values(raw, binding):
                    nested_unresolved_values.append(raw)
        matched_count = sum(1 for value in left_values if value in right_values)
        orphan_count = len(left_values) - matched_count
        left_many = any(count > 1 for count in left_counts.values())
        right_many = any(count > 1 for count in right_counts.values())
        # 连接预期样本：给前端第三栏展示「哪些能连、哪些不能连」。
        matched_sample_keys: list[str] = []
        orphan_sample_keys: list[str] = []
        seen_matched: set[str] = set()
        seen_orphan: set[str] = set()
        for value in left_values:
            if value in right_values:
                if value not in seen_matched and len(matched_sample_keys) < 5:
                    seen_matched.add(value)
                    matched_sample_keys.append(value)
            else:
                if value not in seen_orphan and len(orphan_sample_keys) < 5:
                    seen_orphan.add(value)
                    orphan_sample_keys.append(value)
            if len(matched_sample_keys) >= 5 and len(orphan_sample_keys) >= 5:
                break
        inferred_cardinality = (
            "many_to_many" if left_many and right_many
            else "many_to_one" if left_many
            else "one_to_many" if right_many
            else "one_to_one"
        )
        item = {
            "condition": (
                f"{condition['left_table']}.{condition['left_field']} = "
                f"{condition['right_table']}.{condition['right_field']}"
            ),
            "driver_table": driver_table or None,
            "source_table": left_table,
            "source_field": left_field,
            "target_table": right_table,
            "target_field": right_field,
            "source_non_empty_row_count": len(left_values),
            "target_distinct_value_count": len(right_values),
            "matched_row_count": matched_count,
            "orphan_row_count": orphan_count,
            "match_rate": matched_count / len(left_values) if left_values else 0.0,
            "orphan_rate": orphan_count / len(left_values) if left_values else 0.0,
            "matched_sample_keys": matched_sample_keys,
            "orphan_sample_keys": orphan_sample_keys,
            "inferred_cardinality": inferred_cardinality,
            "source_duplicate_key_count": sum(1 for count in left_counts.values() if count > 1),
            "target_duplicate_key_count": sum(1 for count in right_counts.values() if count > 1),
            "max_source_fanout": max(left_counts.values(), default=0),
            "max_target_fanout": max(right_counts.values(), default=0),
            "value_ambiguous_row_count": ambiguous_row_count,
            "nested_value_unresolved_row_count": len(nested_unresolved_values),
            "declared_cardinality": _text((relationship or {}).get("cardinality")) or None,
        }
        evidence.append(item)
        if ambiguous_row_count:
            issues.append(_issue(
                "relationship_join_value_ambiguous",
                "关系连接字段在来源样本中存在多值（一个值指向多个对端），"
                "物化时会按每个值各生成一条关系边（一对多）。",
                severity="warning",
                **item,
            ))
        if nested_unresolved_values:
            suggestion = infer_value_binding(nested_unresolved_values)
            issues.append(_issue(
                "relationship_join_value_nested",
                "关系连接字段是嵌套结构，平台无法从中确定关联键；请为该字段声明取值路径"
                "（例如 [*].sid）。",
                severity="warning",
                suggested_key_path=(suggestion or {}).get("key_path") or None,
                **item,
            ))
        if not left_rows or not right_rows:
            # 空表（暂无数据）不阻断：与 data_quality_investigations 的
            # zero_materialized 空表不阻断口径一致——「暂无数据」不是「规则错误」，
            # 避免手动关系校验在来源表尚无数据时被误判阻断。
            continue
        if not left_values or not right_values:
            issues.append(_issue(
                "relationship_join_values_missing",
                "关系连接字段在当前来源样本中没有足够的非空值。",
                **item,
            ))
            continue
        if not matched_count:
            # 2026-09-21 用户拍板：受控样本内 0 命中**不再阻断发布**，降为 warning。
            # 命中率是按受控样本（默认每表 200 行）算的，与「扫描范围内没有 ≠ 数据源里没有」
            # 的口径一致——样本里没交集不等于全量连不上，只提示用户扩大采样或做全量核对；
            # 关系物化状态因此仍可为 validated，不再进治理待办阻断项。
            issues.append(_issue(
                "relationship_join_no_matches",
                "关系连接条件在当前受控样本内没有命中记录：源值与目标样本没有交集。"
                "这不代表全量数据连不上（样本量有限），建议扩大采样或做一次全量核对后再判断。",
                severity="warning",
                **item,
            ))
            continue
        if orphan_count:
            issues.append(_issue(
                "relationship_join_orphans_detected",
                "关系驱动侧存在无法连接到目标对象的孤儿记录。",
                severity="error" if orphan_handling == "block" else "warning",
                orphan_handling=orphan_handling,
                **item,
            ))
    # Evaluate composite joins as tuples, not independent single-column
    # overlaps. Otherwise a matching first column can hide a second-column
    # tenant/key mismatch.
    for (left_table, right_table), specs in oriented_conditions.items():
        if len(specs) <= 1:
            continue
        left_rows = samples.get(left_table, [])
        right_rows = samples.get(right_table, [])
        left_fields = [spec["left_field"] for spec in specs]
        right_fields = [spec["right_field"] for spec in specs]
        left_keys = [
            tuple(_value_key(row.get(field)) for field in left_fields)
            for row in left_rows
        ]
        right_keys = {
            tuple(_value_key(row.get(field)) for field in right_fields)
            for row in right_rows
        }
        left_keys = [key for key in left_keys if all(key)]
        right_keys = {key for key in right_keys if all(key)}
        matched_count = sum(1 for key in left_keys if key in right_keys)
        orphan_count = len(left_keys) - matched_count
        composite_item = {
            "composite": True,
            "conditions": [
                (
                    f"{spec['condition']['left_table']}.{spec['condition']['left_field']} = "
                    f"{spec['condition']['right_table']}.{spec['condition']['right_field']}"
                )
                for spec in specs
            ],
            "source_table": left_table,
            "target_table": right_table,
            "source_non_empty_row_count": len(left_keys),
            "target_distinct_value_count": len(right_keys),
            "matched_row_count": matched_count,
            "orphan_row_count": orphan_count,
            "match_rate": matched_count / len(left_keys) if left_keys else 0.0,
            "orphan_rate": orphan_count / len(left_keys) if left_keys else 0.0,
        }
        evidence.append(composite_item)
        if not matched_count and left_keys and right_keys:
            # 与单列连接同口径（2026-09-21）：受控样本内 0 命中只提示，不阻断发布。
            issues.append(_issue(
                "relationship_join_composite_no_matches",
                "关系复合连接条件在当前受控样本内没有命中记录：源值组合与目标样本没有交集。"
                "这不代表全量数据连不上（样本量有限），建议扩大采样或做一次全量核对后再判断。",
                severity="warning",
                **composite_item,
            ))
        elif orphan_count:
            issues.append(_issue(
                "relationship_join_composite_orphans_detected",
                "关系复合连接条件存在无法连接到目标对象的孤儿记录。",
                severity="error" if orphan_handling == "block" else "warning",
                orphan_handling=orphan_handling,
                **composite_item,
            ))
    return evidence, issues


def _same_table_split_issues(
    rule: Mapping[str, Any],
    conditions: list[dict[str, str]],
) -> list[dict[str, Any]]:
    """自等式必须显式声明 same_table_split；声明后走独立的同一行字段簇验证。

    ``same_table_split`` 的物化语义是「驱动表同一行内 from_id 字段与 to_id 字段
    都非空 → 生成一条边」，不是双表 join，因此不再用双表 join 样本阻塞，改由
    ``_same_table_split_sample_evidence`` 独立验证。
    """

    strategy = _text(rule.get("edge_generation_strategy"))
    if strategy == "same_table_split":
        return []
    issues: list[dict[str, Any]] = []
    for condition in conditions:
        same_table = _table_key(condition["left_table"]) == _table_key(condition["right_table"])
        same_field = _text(condition["left_field"]).casefold() == _text(condition["right_field"]).casefold()
        if not (same_table and same_field):
            continue
        issues.append(_issue(
            "relationship_same_table_split_strategy_required",
            "同表同字段自等式必须显式声明 edge_generation_strategy=same_table_split。",
            condition=condition,
        ))
    return issues


def _same_table_split_sample_evidence(
    rule: Mapping[str, Any],
    samples: Mapping[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """同一行字段簇验证：from_id 与 to_id 字段必须来自同一张表，且同一行都非空。"""

    evidence: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    from_refs = _identity_field_refs(rule.get("from_id_expression"))
    to_refs = _identity_field_refs(rule.get("to_id_expression"))
    if not from_refs or not to_refs:
        issues.append(_issue(
            "relationship_same_table_split_unverifiable",
            "same_table_split 需要 from_id_expression 与 to_id_expression 都携带 {table.field} 字段引用。",
        ))
        return evidence, issues
    from_table, from_field = from_refs[0]
    to_table, to_field = to_refs[0]
    from_table_key = _table_key(from_table)
    to_table_key = _table_key(to_table)
    if from_table_key != to_table_key:
        issues.append(_issue(
            "relationship_same_table_split_unverifiable",
            "same_table_split 的 from 与 to 字段必须来自同一张表。",
            from_table=from_table,
            to_table=to_table,
        ))
        return evidence, issues
    rows = samples.get(from_table_key, [])
    non_empty_both = sum(
        1
        for row in rows
        if _value_key(row.get(from_field)) and _value_key(row.get(to_field))
    )
    item = {
        "driver_table": from_table_key,
        "from_field": from_field,
        "to_field": to_field,
        "same_row_non_empty_count": non_empty_both,
        "same_row_rate": non_empty_both / len(rows) if rows else 0.0,
    }
    evidence.append(item)
    # 空表（暂无数据）不阻断——同关系 join/身份字段口径，避免「暂无数据」误判阻断。
    if rows and not non_empty_both:
        issues.append(_issue(
            "relationship_same_table_split_empty",
            "same_table_split 的 from/to 字段在来源样本同一行中没有同时非空的记录。",
            **item,
        ))
    return evidence, issues


def summarize_join_evidence(
    validation_evidence: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """把关系校验里的 ``join_evidence`` 压成"连接覆盖 / 扇出"结构化字段。

    这些数字校验时已经算出来了（``match_rate`` / ``max_source_fanout`` 等），但此前只
    沉在 ``validation_evidence`` 里，写工具返回只回 validated/blocked 计数——AI 看不到
    "这条关系在样本里能连上多少、会不会放大行数"。这里抽成稳定字段供写入返回消费：

    - ``observed_coverage``：样本里能连上的比例（不是 100% 就要说明孤儿行原因）；
    - ``max_source_fanout`` / ``max_target_fanout``：一条来源行/目标行最多连出多少条；
    - ``inferred_cardinality`` 是样本形态。违反单值约束需以实际端点对反例为证。
    - ``scope`` / ``sample_size``：证据口径（受控样本还是全量），避免把小样本当全量结论。
    """

    evidence = validation_evidence if isinstance(validation_evidence, Mapping) else {}
    scope = _text(evidence.get("validation_scope"))
    sample_size = evidence.get("sample_size")
    summarized: list[dict[str, Any]] = []
    for item in _list(evidence.get("join_evidence")):
        if not isinstance(item, Mapping):
            continue
        summarized.append(
            {
                "condition": _text(item.get("condition")),
                "observed_coverage": item.get("match_rate"),
                "orphan_rate": item.get("orphan_rate"),
                "match_rate": item.get("match_rate"),
                "inferred_cardinality": _text(item.get("inferred_cardinality")) or None,
                "declared_cardinality": _text(item.get("declared_cardinality")) or None,
                "max_source_fanout": item.get("max_source_fanout"),
                "max_target_fanout": item.get("max_target_fanout"),
                "source_non_empty_row_count": item.get("source_non_empty_row_count"),
                "matched_row_count": item.get("matched_row_count"),
                "orphan_row_count": item.get("orphan_row_count"),
                "source_row_count": item.get("source_row_count"),
                "blank_key_row_count": item.get("blank_key_row_count"),
                "match_rate_denominator": item.get("match_rate_denominator"),
                "driver_match_rate": item.get("driver_match_rate"),
                "coverage_basis": item.get("coverage_basis"),
                "verification_status": item.get("verification_status"),
                "scope": scope or None,
                "sample_size": sample_size,
            }
        )
    return summarized


# 来源行质量不决定关系规则是否有效。保留计数与告警，执行期跳过无法构边的行。
_RELATION_DATA_CONDITION_CODES = frozenset({
    "relationship_endpoint_identity_values_missing",
    "relationship_endpoint_identity_duplicates",
    "relationship_join_values_missing",
    "relationship_join_no_matches", "relationship_join_composite_no_matches",
    "relationship_join_orphans_detected", "relationship_join_composite_orphans_detected",
    "relationship_join_value_ambiguous", "relationship_join_value_nested",
    "relationship_same_table_split_empty", "relationship_source_sample_empty",
})


def classify_relationship_validation_issues(issues):
    return [
        {**item, "severity": "warning", "blocking": False, "data_condition": True}
        if item.get("code") in _RELATION_DATA_CONDITION_CODES else item
        for item in issues
    ]


_SAMPLE_JOIN_PRESENCE_CODES = frozenset({
    "relationship_join_no_matches", "relationship_join_composite_no_matches",
    "relationship_join_orphans_detected", "relationship_join_composite_orphans_detected",
})


def _sample_only_join_evidence(item: Mapping[str, Any]) -> dict[str, Any]:
    """Independent target samples cannot establish absence in the real source."""
    sample_keys = {"matched_row_count", "orphan_row_count", "match_rate", "orphan_rate", "matched_sample_keys", "orphan_sample_keys"}
    result = {key: value for key, value in item.items() if key not in sample_keys}
    for key in sample_keys:
        if key in item:
            result["sample_" + key.replace("orphan", "unmatched")] = item[key]
    result.update(coverage_basis="controlled_sample_intersection", verification_status="sample_only_not_verified")
    return result


def _actual_join_path_evidence(fetch: Mapping[str, Any], rule: Mapping[str, Any], relationship: Mapping[str, Any]) -> dict[str, Any]:
    stats = _dict(fetch.get("stats"))
    verified = fetch.get("available") is True and fetch.get("endpoint_presence_verified") is True
    total = int(stats.get("source_row_count") or 0)
    blank = int(stats.get("blank_key_row_count") or 0)
    non_empty = max(0, total - blank)
    matched = int(stats.get("resolved_row_count") or 0) if verified else None
    orphan = int(stats.get("unmatched_row_count") or 0) if verified else None
    return {
        "condition": rule.get("join_condition"), "evidence_scope": "relationship_join_path",
        "driver_table": _dict(rule.get("materialization_driver")).get("table"),
        "coverage_basis": fetch.get("coverage_basis"),
        "verification_status": "verified" if verified else "stale_not_verified",
        "endpoint_presence_verified": verified,
        "source_row_count": total, "source_non_empty_row_count": non_empty,
        "blank_key_row_count": blank, "matched_row_count": matched, "orphan_row_count": orphan,
        "match_rate": matched / non_empty if verified and non_empty else None,
        "orphan_rate": orphan / non_empty if verified and non_empty else None,
        "match_rate_denominator": "non_empty_driver_rows",
        "driver_match_rate": matched / total if verified and total else None,
        "driver_match_rate_denominator": "all_driver_rows",
        "declared_cardinality": relationship.get("cardinality"),
    }


def _sample_contexts_for_driver_rows(
    *,
    rule: Mapping[str, Any],
    driver_rows: list[Mapping[str, Any]],
    samples: Mapping[str, list[Mapping[str, Any]]],
    max_contexts: int = 200,
) -> dict[int, list[dict[str, dict[str, Any]]]]:
    """Join already-read controlled samples into renderable row contexts.

    API sources currently do not expose the runtime relation-context endpoint.
    Their validation still reads bounded samples for every table in the join
    chain, so the sample preview can perform the same bounded join in memory.
    This improves sample evidence only; it does not claim unbounded runtime
    context support for API sources.
    """

    from services.relationship_join_plan import parse_join_conditions

    clauses = parse_join_conditions(rule)
    driver = _dict(rule.get("materialization_driver"))
    driver_table = _table_key(driver.get("table"))
    if not clauses or not driver_table or not driver_rows:
        return {}

    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for table, rows in (samples or {}).items():
        token = _table_key(table)
        rows_by_table[token] = [dict(row) for row in rows or [] if isinstance(row, Mapping)]
    bindings = _dict(rule.get("value_bindings"))

    def binding_for(table: str, field: str) -> Mapping[str, Any] | None:
        value = bindings.get(f"{table}.{field}")
        return value if isinstance(value, Mapping) else None

    def values_for(ctx: Mapping[str, Mapping[str, Any]], table: str, field: str) -> set[str]:
        row = ctx.get(_table_key(table)) or {}
        return set(resolve_values(row.get(field), binding_for(table, field)))

    def expand(
        ctx: dict[str, dict[str, Any]],
        remaining: tuple[Mapping[str, str], ...],
    ):
        if not remaining:
            yield dict(ctx)
            return
        selected: tuple[int, Mapping[str, str]] | None = None
        for index, clause in enumerate(remaining):
            left = _table_key(clause.get("left_table"))
            right = _table_key(clause.get("right_table"))
            if left in ctx or right in ctx:
                selected = (index, clause)
                break
        if selected is None:
            return
        index, clause = selected
        left = _table_key(clause.get("left_table"))
        right = _table_key(clause.get("right_table"))
        left_field = _text(clause.get("left_field"))
        right_field = _text(clause.get("right_field"))
        rest = remaining[:index] + remaining[index + 1:]
        if left in ctx and right in ctx:
            if values_for(ctx, clause.get("left_table"), left_field).intersection(
                values_for(ctx, clause.get("right_table"), right_field)
            ):
                yield from expand(ctx, rest)
            return
        present, missing = (left, right) if left in ctx else (right, left)
        present_table = clause.get("left_table") if present == left else clause.get("right_table")
        missing_table = clause.get("right_table") if present == left else clause.get("left_table")
        present_field = left_field if present == left else right_field
        missing_field = right_field if present == left else left_field
        present_values = values_for(ctx, present_table, present_field)
        if not present_values:
            return
        for candidate in rows_by_table.get(missing, []):
            candidate_values = set(resolve_values(
                candidate.get(missing_field),
                binding_for(missing_table, missing_field),
            ))
            if present_values.intersection(candidate_values):
                yield from expand({**ctx, missing: dict(candidate)}, rest)

    result: dict[int, list[dict[str, dict[str, Any]]]] = {}
    for row_index, driver_row in enumerate(driver_rows):
        contexts: list[dict[str, dict[str, Any]]] = []
        for context in expand({driver_table: dict(driver_row)}, tuple(clauses)):
            contexts.append(context)
            if len(contexts) >= max_contexts:
                break
        if contexts:
            result[row_index] = contexts
    return result


def replace_relationship_validation_evidence(
    existing: Any,
    validation_evidence: Mapping[str, Any],
) -> list[Any]:
    """Keep user evidence while replacing the latest deterministic validation."""

    retained = [
        item for item in _list(existing)
        if not (
            isinstance(item, Mapping)
            and _text(item.get("evidence_type")) == "relationship_source_validation"
        )
    ]
    return [*retained, dict(validation_evidence)]


async def validate_source_backed_relationship(
    db: AsyncSession,
    *,
    project_id: int,
    relationship: Mapping[str, Any],
    identity_rules_by_entity: Mapping[str, Mapping[str, Any]],
    sample_size: int = 200,
    full_source_audit: bool = False,
) -> dict[str, Any]:
    """Verify an already-structurally-valid source-backed relationship.

    The verifier deliberately reads only explicitly bound source tables. It
    does not infer pairs from field names or value overlap, and it marks the
    relation validated only when sample joins and endpoint ID values are real.
    """

    payload = bind_relationship_role_refs(relationship)
    # 新定义只验证编译器给出的执行语义；列级取值已在编译输入与摘要中绑定。
    # legacy 仍维持原来的列级覆盖路径。
    from services.field_value_binding_index import apply_column_bindings_to_relationship

    if not _dict(payload.get("relationship_definition")):
        payload = await apply_column_bindings_to_relationship(
            db,
            project_id=int(project_id),
            relationship=payload,
        )
    rule = _dict(payload.get("relationship_rule"))
    strategy = _text(rule.get("edge_generation_strategy"))
    sample_size = max(20, min(int(sample_size or 200), 1000))
    issues = _identity_contract_issues(payload, identity_rules_by_entity)
    conditions = _join_conditions(rule)
    if strategy != "same_table_split" and not conditions:
        issues.append(_issue(
            "relationship_join_condition_unverifiable",
            "关系连接条件不是可验证的 table.field = table.field 形式。",
        ))
    issues.extend(_same_table_split_issues(rule, conditions))
    required_fields = _required_fields(
        rule,
        conditions,
        identity_rules_by_entity,
        payload,
    )
    from services.relation_fetch_spec import relationship_presence_fields
    presence = relationship_presence_fields(rule, _endpoint_key(payload, "source"),
                                            _endpoint_key(payload, "target"), identity_rules_by_entity)
    lookup_fields = {}
    from services.relation_fetch_spec import parse_relation_conditions
    conditions_spec = parse_relation_conditions(rule)
    for item in (*conditions_spec["filters"], *conditions_spec["not_null"]):
        role, field = item["table"], item["field"]
        required_fields.setdefault(_table_key(role), set()).add(field)
        lookup_fields.setdefault(role, set()).add(field)
    for role, fields in presence:
        if role:
            required_fields.setdefault(_table_key(role), set()).update(fields)
            lookup_fields.setdefault(role, set()).update(fields)
    source_refs = _source_field_ref_items(payload.get("source_field_refs"))
    from services.relationship_source_roles import relationship_table_sources
    table_sources = relationship_table_sources(rule)
    source_refs.extend({**binding, "source_alias": alias}
                       for alias, binding in table_sources.items())
    driver = _dict(rule.get("materialization_driver"))
    if _as_positive_int(driver.get("datasource_id")) and _text(driver.get("table")) and driver.get("table") not in table_sources:
        source_refs.append({
            "datasource_id": driver.get("datasource_id"),
            "table_name": driver.get("table"),
            "schema_name": driver.get("schema_name"),
            "table_ref": driver.get("table_ref"),
        })
    contexts, context_issues = await _resolve_table_contexts(
        db,
        project_id=project_id,
        source_refs=source_refs,
        required_fields=required_fields,
    )
    issues.extend(context_issues)
    issues.extend(_schema_field_issues(contexts))
    # 旧规则可能只有驱动表名；只复用本轮已按项目唯一解析的绑定，不猜多源。
    driver_context = contexts.get(_table_key(driver.get("table")))
    if driver_context is not None and not _as_positive_int(driver.get("datasource_id")):
        driver = {
            **driver,
            "datasource_id": int(driver_context["datasource"].id),
            "schema_name": driver_context.get("schema_name"),
            "table_ref": driver_context.get("table_ref"),
        }
        rule = {**rule, "materialization_driver": driver}
        payload = {**payload, "relationship_rule": rule}
    # 实例可生成性不变量：规则自身不自洽时**不允许**判 validated（真机项目 198 的
    # 桥表一跳规则曾拿到 validated，却生成不了任何实例）。判「子句不含驱动表」之前
    # 先看链路表的数据面可读性（2026-10-15）：可读时执行层会按连接键补 JOIN，不算错。
    resolve_via_context = contexts_read_relation_context(
        contexts,
        clauses=conditions,
        driver_table=_text(driver.get("table")),
    )
    if strategy != "same_table_split":
        issues.extend(
            _generatability_issues(
                payload,
                rule,
                identity_rules_by_entity,
                resolve_via_context=resolve_via_context,
            )
        )

    if full_source_audit:
        from services.source_relationship_audit import audit_relationship_source
        if any(item.get("severity") == "error" for item in issues):
            return {"status": "unverified", "issues": issues, "reason": "请先处理关系定义或来源绑定中的问题。"}
        return await audit_relationship_source(db, payload, identity_rules_by_entity, driver_context, resolve_via_context)

    samples: dict[str, list[dict[str, Any]]] = {}
    if not any(item["severity"] == "error" for item in issues):
        reader = SourceDataReader(db)
        samples, read_issues = await _read_source_samples(
            reader,
            db=db,
            project_id=project_id,
            contexts=contexts,
            sample_size=sample_size,
        )
        issues.extend(read_issues)

    endpoint_evidence: list[dict[str, Any]] = []
    join_evidence: list[dict[str, Any]] = []
    if samples and not any(item["severity"] == "error" for item in issues):
        endpoint_evidence, endpoint_issues = _identity_sample_evidence(
            rule,
            samples,
            identity_rules_by_entity,
            payload,
        )
        if strategy == "same_table_split":
            join_evidence, join_issues = _same_table_split_sample_evidence(rule, samples)
        elif rule.get('join_projections'):
            # 比较键由下方实际关联上下文验证，独立原值样本没有等值判断权限。
            join_issues = []
        else:
            join_evidence, join_issues = _join_sample_evidence(
                rule,
                conditions,
                samples,
                payload,
            )
        issues.extend(endpoint_issues)
        issues.extend(join_issues)

    source_versions = [
        _source_version(context)
        for _table_key, context in sorted(contexts.items())
    ]
    schema_fingerprint = build_schema_context_fingerprint([
        {
            "datasource_id": item["datasource_id"],
            "table_name": item["table_name"],
            "schema_fingerprint": item["schema_fingerprint"],
        }
        for item in source_versions
    ]) if source_versions else None
    source_scope_hash = _digest({
        "contract": RELATIONSHIP_SOURCE_VALIDATION_CONTRACT,
        "sources": source_versions,
    }) if source_versions else None
    issues = classify_relationship_validation_issues(issues)
    # 独立样本可能漏掉真实端点。样本关联存在类问题交给实际 join 证据复核，
    # 结构、绑定和读取错误仍然阻断。
    passed = not any(
        item["severity"] == "error" and item.get("code") not in _SAMPLE_JOIN_PRESENCE_CODES
        for item in issues
    )
    # 「关系实例」证据（2026-09-17 第一步收口）：用**同一份 spec + 同一个渲染器**，把驱动表的
    # 受控样本行渲染成实例，统计与样例数据完全一致——校验说命中 100%、样例说连不上这类
    # 矛盾从此在数据层不可能出现（前端「连接预期」也展示这组数字）。
    # 2026-10-15 第二步：需要数据面按连接键补 JOIN 的关系（跨跳），证据渲染改用**同一份
    # 上下文能力**（relation_context_resolution），否则这类关系在证据里恒报 0 边。
    driver_table_key = _table_key(_text(_dict(rule.get("materialization_driver")).get("table")))
    evidence_driver_rows = list(samples.get(driver_table_key) or [])
    evidence_contexts: dict[int, list[dict[str, dict[str, Any]]]] = {}
    evidence_context_reason = ""
    evidence_context_error = {}
    incomplete_context_budget = False
    sample_only_contexts = False
    lookup_resolver = None
    if resolve_via_context and conditions and evidence_driver_rows and passed:
        from services.relation_context_resolution import resolve_contexts_for_driver_rows

        # 与样本探测相同：只回滚读取，保留进入校验前的外层编辑。
        nested = await db.begin_nested()
        try:
            resolution = await resolve_contexts_for_driver_rows(
                db,
                project_id=int(project_id),
                relationship={
                    **payload,
                    "relationship_rule": rule,
                    "relationship_key": _text(payload.get("relationship_key")),
                },
                driver_rows=evidence_driver_rows,
                **({"extra_fields": lookup_fields} if lookup_fields else {}),
            )
            # 下层可能把可恢复解析错误转成 reason；同样回滚读探测，避免留下 aborted 事务。
            if resolution.get("reason"):
                await nested.rollback()
            else:
                await nested.commit()
        except Exception as exc:
            await nested.rollback()
            resolution = {"contexts": {}, "reason": str(exc)}
        evidence_contexts = dict(resolution.get("contexts") or {})
        lookup_resolver = resolution.get('lookup_resolver')
        evidence_context_reason = _text(resolution.get("reason"))
        evidence_context_error = _dict(resolution.get("context_resolution_error"))
        incomplete_context_budget = "limit" in evidence_context_error
        if incomplete_context_budget:
            issues.append(_issue(
                "relationship_source_context_budget_exceeded",
                "实际关系读取达到预算，当前仅保留已观察到的实例，覆盖尚未核验。",
                severity="warning",
                blocking=False,
                context_resolution_error=evidence_context_error,
            ))
        elif evidence_context_reason and evidence_context_reason != "no_context_rows":
            issues.append(_issue(
                "relationship_source_context_read_failed",
                "无法读取关系来源的实际关联上下文，校验未完成。",
                blocking=True,
                technical_issue=True,
                detail=evidence_context_reason[:300],
            ))
            evidence_contexts = {}
    elif evidence_driver_rows and passed and not rule.get('join_projections'):
        # 支持从 API 受控样本预览实例，但样本集合不能证明实际连接覆盖率。
        evidence_contexts = _sample_contexts_for_driver_rows(
            rule=rule, driver_rows=evidence_driver_rows, samples=samples,
        )
        sample_only_contexts = bool(evidence_contexts)
    relation_fetch_evidence = build_relation_fetch_evidence(
        relationship={
            **payload,
            "source_entity_key": payload.get("source_entity_key") or _endpoint_key(payload, "source"),
            "target_entity_key": payload.get("target_entity_key") or _endpoint_key(payload, "target"),
            "relationship_rule": rule,
        },
        identity_rules_by_entity=identity_rules_by_entity,
        namespace=_text(payload.get("namespace")),
        driver_rows=evidence_driver_rows,
        resolve_via_context=resolve_via_context,
        contexts=evidence_contexts, lookup_resolver=lookup_resolver,
    )
    if sample_only_contexts and strategy != "same_table_split" and relation_fetch_evidence.get("stats"):
        stats = relation_fetch_evidence["stats"]
        relation_fetch_evidence.update(
            available=False,
            endpoint_presence_verified=False,
            reason="endpoint_presence_not_verified",
            coverage_basis="controlled_sample_intersection",
            data_condition={"status": "not_verified", "blocking": False},
            stats={**stats, "match_rate": None, "verified_driver_row_count": 0},
        )
    if incomplete_context_budget or any(item.get("technical_issue") for item in issues):
        # 未完成读取不能证明覆盖率。保留已观察到的边作为部分证据。
        relation_fetch_evidence.update(available=False, endpoint_presence_verified=False, reason="endpoint_presence_not_verified")
        if "stats" in relation_fetch_evidence:
            relation_fetch_evidence["stats"]["match_rate"] = None
        relation_fetch_evidence["data_condition"] = {"status": "not_verified", "blocking": False}
    verified_context = relation_fetch_evidence.get("coverage_basis") != "controlled_sample_intersection"
    issues.extend({**item, "severity": "error" if verified_context else "warning", "blocking": verified_context}
                  for item in relation_fetch_evidence.get("issues") or [])
    if evidence_context_reason and (not evidence_contexts or incomplete_context_budget):
        relation_fetch_evidence["context_resolution_note"] = evidence_context_reason
    if evidence_context_error:
        relation_fetch_evidence["context_resolution_error"] = evidence_context_error
    if incomplete_context_budget and "stats" in relation_fetch_evidence:
        stats = relation_fetch_evidence["stats"]
        stats["observed_matched_driver_row_count"] = stats.get("resolved_row_count")
        stats["verified_driver_row_count"] = 0
        stats["unmatched_row_count"] = None
    sample_join_evidence = [_sample_only_join_evidence(item) for item in join_evidence]
    # v2 publishes one actual path result. A target's independent 200-row
    # sample cannot call legitimate source keys outside that sample orphans.
    issues = [_sample_only_join_evidence(item) if str(item.get("code") or "").startswith("relationship_join_")
              and any(key in item for key in ("matched_row_count", "orphan_row_count", "match_rate")) else item
              for item in issues if item.get("code") not in _SAMPLE_JOIN_PRESENCE_CODES]
    actual_join_evidence = _actual_join_path_evidence(relation_fetch_evidence, rule, payload)
    join_evidence = [actual_join_evidence]
    if actual_join_evidence["orphan_row_count"]:
        issues.append(_issue(
            "relationship_join_orphans_detected",
            "实际关联上下文中存在未命中完整关系路径的非空驱动记录。",
            severity="error" if _text(rule.get("orphan_handling")) == "block" else "warning",
            orphan_handling=_text(rule.get("orphan_handling")) or "report",
            **actual_join_evidence,
        ))
    issues = classify_relationship_validation_issues(issues)
    passed = not any(item["severity"] == "error" for item in issues)
    # 完成覆盖统计（包括查实为零）与证实存在关系实例是两件事。
    presence_verified = (
        relation_fetch_evidence.get("endpoint_presence_verified") is True
        and relation_fetch_evidence.get("available") is True
        and int(_dict(relation_fetch_evidence.get("stats")).get("edge_count") or 0) > 0
    )
    materialization_status = "blocked" if not passed else "validated" if presence_verified else "stale"
    passed = passed and presence_verified
    validation_evidence = {
        "evidence_type": "relationship_source_validation",
        "contract": RELATIONSHIP_SOURCE_VALIDATION_CONTRACT,
        "validated_at": utc_now().isoformat(),
        "validation_scope": "controlled_sample",
        "coverage_basis": "sample",
        "validation_claim": "relationship_instances_observed_in_sample" if presence_verified else "instances_not_established",
        "not_proven": [
            "full_source_coverage",
            "absence_of_orphans",
            "statistical_confidence",
            "actual_target_write",
        ],
        "status": materialization_status,
        "verification_status": "verified" if presence_verified else "stale_not_verified",
        "sample_size": sample_size,
        "relation_fetch": relation_fetch_evidence,
        "data_condition": dict(relation_fetch_evidence.get("data_condition") or {}),
        # 执行期需要数据面按连接键补 JOIN（受控样本证据不足以判定实例数）
        "requires_data_plane_context": bool(
            relation_fetch_evidence.get("requires_data_plane_context")
        ),
        "source_versions": source_versions,
        "endpoint_identity_evidence": endpoint_evidence,
        "join_evidence": join_evidence,
        "sample_join_evidence": sample_join_evidence,
        "issues": issues,
    }
    from services.sample_evidence import digest, observation
    from services.sample_source_scope import descriptor
    validation_evidence["sample_evidence"] = observation(
        kind="relationship", origin="controlled_source", subject={"relationship_key": payload.get("relationship_key"),
        "source_scope_hash": source_scope_hash, "schema_hash": schema_fingerprint},
        sources=[descriptor(c["datasource"], c["schema"]) for c in contexts.values()],
        strategy="controlled_driver_and_join", sampled_rows=len(evidence_driver_rows),
        source_rows=getattr(contexts[driver_table_key]["schema"], "row_count", None) if driver_table_key in contexts else None,
        observed_at=validation_evidence["validated_at"], outcome={"status": materialization_status,
        "relation_fetch_hash": digest(relation_fetch_evidence), "issues_hash": digest(issues)},
        claim=validation_evidence["validation_claim"], sample_hash=digest(samples),
    )
    return {
        "passed": passed,
        "materialization_status": materialization_status,
        "issues": issues,
        "validation_evidence": validation_evidence,
        "source_scope_hash": source_scope_hash,
        "schema_fingerprint": schema_fingerprint,
        "resolved_relationship_rule": deepcopy(rule),
        # 校验解析出的表绑定，供仓储层把缺失的 datasource_id 回填进 source_field_refs
        "resolved_tables": {
            table_key: {
                "datasource_id": int(context["datasource"].id),
                "table_name": str(context["table_name"] or ""),
                "schema_name": context["schema_name"],
                "table_ref": context["table_ref"],
            }
            for table_key, context in contexts.items()
        },
    }


__all__ = [
    "RELATIONSHIP_SOURCE_VALIDATION_CONTRACT",
    "replace_relationship_validation_evidence",
    "summarize_join_evidence",
    "validate_source_backed_relationship",
]
