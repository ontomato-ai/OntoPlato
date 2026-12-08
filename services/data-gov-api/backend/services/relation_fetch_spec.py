"""关系读取规则（relation_fetch_spec/v1）——「读驱动行 → 沿连接子句传播 → 渲染端点 ID」的唯一实现（2026-09-17）。

为什么要有这一层：同一件事过去散在四处各写一遍——data-sync 的 `pipeline/mapping_ir`（同步执行期）、
`services/ontology_relationship_validation`（校验的 join 证据）、`services/relationship_edge_dataset`
（样例数据的边表）、前端「连接预期」（展示）。任何一处归一化/空值/传播顺序的差异都会变成
「校验说命中 100%、样例说连不上」这种用户可见的自相矛盾。

本模块把这件事定成一份契约 + 一个执行器：

- **spec**：驱动表与数据源、hops（每条连接子句）、端点 ID 表达式、filters、null 策略、读取模式；
- **读取**：统一走 `SourceDataReader`——文件型读平台已物化行（`materialized`），在线关系型库走
  连接器采样（`sampled`）；用户口径：**允许读源**（只读、有界 limit、带 purpose 标记），不做限制；
- **渲染**：复用平台唯一表达式实现 `_render_identity_expression`；
- **统计**：同时给出「扫描行数 / 造出边数 / 键为空行数 / 键不匹配行数」——校验、预览、样例数据
  都消费同一份数字，不再各算一套。

第二步（跨服务）会把该 spec 与 data-sync 的 IR 对齐为同一套 hop 语义。
"""

from __future__ import annotations

import itertools
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from copy import deepcopy
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource
from app.services.ontology_mapping.support import _render_identity_expression
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.ontology_generation_service import _entity_primary_table
from services.relationship_join_plan import build_join_plan, parse_join_conditions
from services.source_data_reader import SourceDataReader
from services.relationship_source_roles import relationship_table_sources
from services.source_identity import canonical_source_token
from services.source_value_binding import resolve_single, resolve_values

RELATION_FETCH_SPEC_CONTRACT = "relation_fetch_spec/v1"
# 单行多值外键的扇出上限（防止异常数据把一行展开成海量边）。
RELATION_FANOUT_MAX_COMBINATIONS = 1_000
logger = logging.getLogger(__name__)

READ_MODE_MATERIALIZED = "materialized"
READ_MODE_SAMPLED = "sampled"

NULL_POLICY_SKIP = "skip"
NULL_POLICY_REPORT = "report"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def read_mode_for_datasource_type(datasource_type: Any) -> str:
    """文件型读平台已物化行；在线关系型库走连接器采样（用户口径：允许读源）。"""

    return (
        READ_MODE_MATERIALIZED
        if _text(datasource_type).lower() in LOCAL_STRUCTURED_SOURCE_TYPES
        else READ_MODE_SAMPLED
    )


_FIELD_EQUALITY = re.compile(
    r"^\s*([\w\u4e00-\u9fff.\-]+)\s*\.\s*([\w\u4e00-\u9fff\-]+)\s*=\s*"
    r"([\w\u4e00-\u9fff.\-]+)\s*\.\s*([\w\u4e00-\u9fff\-]+)\s*$"
)
_LITERAL_EQUALITY = re.compile(
    r"^\s*([\w\u4e00-\u9fff.\-]+)\s*\.\s*([\w\u4e00-\u9fff\-]+)\s*=\s*(.+?)\s*$"
)
_IS_NOT_NULL = re.compile(
    r"^\s*([\w\u4e00-\u9fff.\-]+)\s*\.\s*([\w\u4e00-\u9fff\-]+)\s+is\s+not\s+null\s*$",
    re.IGNORECASE,
)
_IDENTITY_FIELD_REF = re.compile(r"\{\s*([^{}.\s]+)\.([^{}.\s]+)\s*\}")


def _endpoint_source_table(entity: Any, expression: Any) -> str:
    """Return the source table actually referenced by an endpoint expression.

    A multi_table_merge object can have several independent source tables.
    The primary table is only the default identity source; a relationship may
    deliberately reference an extension table in from/to_id_expression. The
    join plan must use that effective table, otherwise a valid two-hop
    relationship is rejected as endpoint primary table not reached.
    """

    refs = {
        canonical_source_token(table)
        for table, _field in _IDENTITY_FIELD_REF.findall(_text(expression))
        if canonical_source_token(table)
    }
    if len(refs) == 1:
        return next(iter(refs))
    return _entity_primary_table(entity)


def _qualify_legacy_endpoint_expression(expression: str, entity: Any, table: str) -> str:
    entity = _as_dict(entity)
    identity = _as_dict(entity.get("identity_rule"))
    if not identity:
        identity = next((_as_dict(ref.get("identity_rule")) for ref in entity.get("source_refs") or []
                         if isinstance(ref, Mapping) and ref.get("identity_rule")), {})
    fields = {_text(field) for field in identity.get("source_key_fields") or []}
    if not table or not fields:
        return expression

    def qualify(match: re.Match[str]) -> str:
        field = match[1].strip()
        if field in fields and field != "namespace" and not re.fullmatch(r"datasource_\d+", field):
            return "{" + table + "." + field + "}"
        return match[0]

    return re.sub(r"\{([^{}.]+)\}(?!:)", qualify, expression)


def _strip_literal(value: str) -> str:
    text = _text(value)
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        return text[1:-1]
    return text


def parse_relation_conditions(rule: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """把连接条件解析成**带算子**的三类条件（唯一实现）。

    与 data-sync `pipeline/mapping_ir` 的 join 算子词表对齐（第二步的基础）：

    - ``field_eq``：``表.字段 = 表.字段``（连接链，进 ``hops``）；
    - ``literal_eq``：``表.字段 = 'SERVICE'``（字面量过滤，进 ``filters``；过去平台侧被静默丢掉）；
    - ``is_not_null``：``表.字段 is not null``（非空约束，进 ``not_null``）。
    """

    raw = _as_dict(rule).get("join_condition")
    if raw in (None, "", [], {}):
        # 结构化写法（`join_rows`/`joins`）同样要能带出值绑定，否则「规则里声明了、
        # spec 里丢了」，校验和同步又各按自动识别跑一遍。
        raw = (
            _as_dict(rule).get("join_rows")
            or _as_dict(rule).get("joinRows")
            or _as_dict(rule).get("joins")
        )
    parts: list[Any] = list(raw) if isinstance(raw, (list, tuple)) else [raw]
    if isinstance(raw, str):
        parts = [item.strip() for item in re.split(r"\s+AND\s+", raw, flags=re.IGNORECASE) if item.strip()]
    hops: list[dict[str, Any]] = []
    filters: list[dict[str, Any]] = []
    not_null: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    for part in parts:
        if isinstance(part, Mapping):
            item = dict(part)
            operator = _text(item.get("operator") or "field_eq").lower()
            left_table = _text(item.get("from_table") or item.get("left_table") or item.get("source_table"))
            left_field = _text(item.get("from_field") or item.get("left_field") or item.get("source_field"))
            if operator in {"is_not_null", "not_null"}:
                if left_table and left_field:
                    item_out = {"operator": "is_not_null", "table": left_table, "field": left_field}
                    not_null.append(item_out)
                    items.append(item_out)
                continue
            if operator in {"literal_eq", "equals_literal", "value_eq"}:
                literal = item.get("literal", item.get("value"))
                if left_table and left_field and literal is not None:
                    item_out = {
                        "operator": "literal_eq",
                        "table": left_table,
                        "field": left_field,
                        "literal": _strip_literal(str(literal)),
                    }
                    filters.append(item_out)
                    items.append(item_out)
                continue
            right_table = _text(item.get("to_table") or item.get("right_table") or item.get("target_table"))
            right_field = _text(item.get("to_field") or item.get("right_field") or item.get("target_field"))
            if left_table and left_field and right_table and right_field:
                item_out: dict[str, Any] = {
                    "operator": "field_eq",
                    "left_table": left_table,
                    "left_field": left_field,
                    "right_table": right_table,
                    "right_field": right_field,
                }
                # 值绑定（2026-10-23）：任意 API 都可能把外键放在嵌套结构里
                # （明道「关联记录」= ``[{sid,name}]``）。平台解析出的契约随 hop 下发，
                # 校验/预览/同步消费同一份定义；未声明时两侧都按自动识别处理。
                left_binding = (
                    item.get("from_binding")
                    or item.get("left_binding")
                    or item.get("source_binding")
                )
                right_binding = (
                    item.get("to_binding")
                    or item.get("right_binding")
                    or item.get("target_binding")
                )
                if isinstance(left_binding, Mapping):
                    item_out["left_binding"] = dict(left_binding)
                if isinstance(right_binding, Mapping):
                    item_out["right_binding"] = dict(right_binding)
                hops.append(item_out)
                items.append(item_out)
            continue
        text = _text(part)
        if not text:
            continue
        field_match = _FIELD_EQUALITY.fullmatch(text)
        if field_match:
            left_table, left_field, right_table, right_field = field_match.groups()
            item_out = {
                "operator": "field_eq",
                "left_table": left_table,
                "left_field": left_field,
                "right_table": right_table,
                "right_field": right_field,
            }
            hops.append(item_out)
            items.append(item_out)
            continue
        not_null_match = _IS_NOT_NULL.fullmatch(text)
        if not_null_match:
            table, field = not_null_match.groups()
            item_out = {"operator": "is_not_null", "table": table, "field": field}
            not_null.append(item_out)
            items.append(item_out)
            continue
        literal_match = _LITERAL_EQUALITY.fullmatch(text)
        if literal_match:
            left, _, right = text.partition("=")
            table, _, field = left.strip().partition(".")
            if table and field:
                item_out = {
                    "operator": "literal_eq",
                    "table": table.strip(),
                    "field": field.strip(),
                    "literal": _strip_literal(right),
                }
                filters.append(item_out)
                items.append(item_out)
    # 规则级的「字段值绑定」（可选）：``value_bindings = {"表.字段": {...}}``。
    # 写入时可由平台解析后固化；缺省则校验/同步都走自动识别（同一实现，结果一致）。
    bindings = _as_dict(_as_dict(rule).get("value_bindings"))

    def _binding_for(table: Any, field: Any) -> dict[str, Any] | None:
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

    if bindings:
        for hop in hops:
            left_binding = _binding_for(hop.get("left_table"), hop.get("left_field"))
            right_binding = _binding_for(hop.get("right_table"), hop.get("right_field"))
            if left_binding:
                hop["left_binding"] = left_binding
            if right_binding:
                hop["right_binding"] = right_binding

    # items 保留**输入顺序**，供形状适配方（如源数据调查）按原顺序消费
    return {"hops": hops, "filters": filters, "not_null": not_null, "items": items}


def relationship_presence_fields(rule, source_key, target_key, identities):
    driver = (rule.get("materialization_driver") or {}).get("table")
    same_row = rule.get("edge_generation_strategy") == "same_table_split"
    fields = []
    for side, key in (("source", source_key), ("target", target_key)):
        identity = identities.get(key) or {}
        markers = identity.get("absence_if_all_blank") or []
        if markers:
            role = driver if same_row else rule.get(side + "_table_alias") or identity.get("primary_source_table")
            fields.append((role, markers))
    return fields


def build_relation_fetch_spec(
    *,
    snapshot: Mapping[str, Any] | None,
    entities: Mapping[str, Any],
    relationship: Mapping[str, Any],
    resolve_via_context: bool = False,
) -> dict[str, Any] | None:
    """把一条关系的物化规则整理成读取规格（纯函数；不自洽时 issues 非空）。

    ``resolve_via_context``（2026-10-15）：链路表数据面可读时，「连接条件不含驱动表」
    由执行层按连接键补 JOIN 解析，不再算规则问题（判定见 `relation_context_capability`）。
    """

    relation = _as_dict(relationship)
    definition = _as_dict(relation.get('relationship_definition'))
    if definition and definition.get('realization') in {'deferred', 'semantic_only'}:
        return {'contract': RELATION_FETCH_SPEC_CONTRACT, 'execution': 'not_requested', 'issues': [],
            'relationship_key': relation.get('relationship_key'), 'definition': definition}
    rule = _as_dict(relation.get("relationship_rule"))
    if definition and not rule:
        raise ValueError('对象关系尚未编译，不能回退来源规则')
    mode = _text(relation.get("materialization_mode") or "source_backed").lower()
    source_key = _text(
        relation.get("source_entity_key") or relation.get("source_entity") or relation.get("from_class")
    )
    target_key = _text(
        relation.get("target_entity_key") or relation.get("target_entity") or relation.get("to_class")
    )
    driver = _as_dict(rule.get("materialization_driver"))
    driver_table = _text(driver.get("table"))
    try:
        datasource_id = int(driver.get("datasource_id") or 0) or None
    except (TypeError, ValueError):
        datasource_id = None
    conditions = parse_relation_conditions(rule)
    same_row = (_as_dict(definition.get('match')).get('kind') == 'same_row' if definition
                else rule.get('edge_generation_strategy') == 'same_table_split')
    spec: dict[str, Any] = {
        "contract": RELATION_FETCH_SPEC_CONTRACT,
        **({'object_binding_digest': rule.get('object_binding_digest')} if definition else {}),
        **({'require_endpoint_presence': True} if definition and rule.get('require_endpoint_presence') is True else {}),
        **({'identity_value_bindings': deepcopy(rule['value_bindings'])}
           if (same_row or rule.get('join_projections')) and rule.get('value_bindings') else {}),
        **({'edge_generation_strategy': 'same_table_split'} if same_row else {}),
        "relationship_key": _text(
            relation.get("relationship_key") or relation.get("edge_name") or relation.get("predicate_en")
        ),
        "from_class": source_key,
        "to_class": target_key,
        "materialization_mode": mode,
        "driver": {"table": driver_table, "datasource_id": datasource_id},
        "table_sources": relationship_table_sources(rule),
        "hops": [dict(item) for item in conditions["hops"]],
        "filters": [dict(item) for item in conditions["filters"]],
        "not_null": [dict(item) for item in conditions["not_null"]],
        "endpoint_ids": {
            "from": _text(rule.get("from_id_expression")),
            "to": _text(rule.get("to_id_expression")),
        },
        "null_policy": _text(rule.get("null_handling") or NULL_POLICY_SKIP).lower() or NULL_POLICY_SKIP,
        "read_mode": None,
        "requires_data_plane_context": False,
        "issues": [],
    }
    if mode == "semantic_only" or _text(rule.get("materialization_type")).lower() == "semantic_only":
        spec["issues"] = [{"code": "semantic_only", "message": "该关系是「只写语义」关系，不读取驱动数据。"}]
        return spec
    if not rule:
        spec["issues"] = [{"code": "rule_missing", "message": "该关系没有数据生成规则，按「只写语义」处理。"}]
        return spec
    source_table = _endpoint_source_table(
        entities.get(source_key),
        rule.get("from_id_expression"),
    )
    target_table = _endpoint_source_table(
        entities.get(target_key),
        rule.get("to_id_expression"),
    )
    if not source_table or not target_table:
        spec["issues"] = [{"code": "endpoint_table_unknown", "message": "关系两端的对象缺少身份主表。"}]
        return spec
    markers = relationship_presence_fields(rule, source_key, target_key, {
        key: _as_dict(entities.get(key)).get("identity_rule") or {} for key in (source_key, target_key)
    })
    if markers:
        spec["endpoint_presence_fields"] = markers
    if definition and same_row and (
        rule.get('edge_generation_strategy') != 'same_table_split'
        or set(spec['table_sources']) != {driver_table}
        or any(spec[key] for key in ('hops', 'filters', 'not_null'))
        or any(({table for table, _ in _IDENTITY_FIELD_REF.findall(expression)} != {driver_table})
               for expression in spec['endpoint_ids'].values())
    ):
        spec['issues'] = [{'code': 'same_row_rule_invalid', 'message': '同一行关系必须从唯一驱动行读取两端身份。'}]
        return spec
    if not definition:
        spec["endpoint_ids"] = {
            "from": _qualify_legacy_endpoint_expression(
                spec["endpoint_ids"]["from"], entities.get(source_key), source_table,
            ),
            "to": _qualify_legacy_endpoint_expression(
                spec["endpoint_ids"]["to"], entities.get(target_key), target_table,
            ),
        }
    plan = build_join_plan(
        rule=rule,
        source_table=_text(rule.get("source_table_alias")) or source_table,
        target_table=_text(rule.get("target_table_alias")) or target_table,
        driver_table=driver_table,
        resolve_via_context=resolve_via_context,
    )
    # 把规则里已声明的「值绑定」合并回 plan 的连接子句：plan 只关心连接拓扑，
    # 而取值形态（如 API「关联记录」= ``[{sid,name}]``）需要一路带到校验/预览/同步。
    hop_bindings: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for hop in conditions["hops"]:
        key = (
            _text(hop.get("left_table")),
            _text(hop.get("left_field")),
            _text(hop.get("right_table")),
            _text(hop.get("right_field")),
        )
        carried = {
            name: dict(value)
            for name, value in (
                ("left_binding", hop.get("left_binding")),
                ("right_binding", hop.get("right_binding")),
            )
            if isinstance(value, Mapping)
        }
        if carried:
            hop_bindings[key] = carried
    merged_hops: list[dict[str, Any]] = []
    for clause in plan["clauses"]:
        hop = dict(clause)
        key = (
            _text(hop.get("left_table")),
            _text(hop.get("left_field")),
            _text(hop.get("right_table")),
            _text(hop.get("right_field")),
        )
        hop.update(hop_bindings.get(key, {}))
        merged_hops.append(hop)
    projections = rule.get('join_projections') or {}
    if not isinstance(projections, Mapping):
        raise ValueError('关系比较描述必须按来源角色及字段登记')
    consumed_projections = set()
    for hop in merged_hops:
        for side in ('left', 'right'):
            reference = f"{hop.get(side + '_table')}.{hop.get(side + '_field')}"
            if reference in projections:
                hop[side + '_projection'] = deepcopy(projections[reference])
                consumed_projections.add(reference)
    if projections:
        from services.source_relation_contexts import _validate_join_projections

        if consumed_projections != projections.keys():
            raise ValueError('关系比较描述未匹配连接条件')
        _validate_join_projections(merged_hops)
    spec["hops"] = merged_hops
    spec["requires_data_plane_context"] = bool(plan.get("requires_data_plane_context") or projections)
    spec["issues"] = [dict(item) for item in plan["issues"]]
    # 驱动表与驱动数据源是两件事，必须分开报：真机盘点里有大量历史关系写了
    # `materialization_driver.table` 却没写 `datasource_id`，过去一律报「缺少物化驱动表」，
    # 用户按提示去看会发现表明明在——口径错了，引导也就错了。
    if not driver_table and not spec["issues"]:
        spec["issues"] = [{"code": "driver_table_missing", "message": "关系没有确定由哪张来源表产生关系数据。"}]
    elif driver_table and not datasource_id and not spec["issues"]:
        spec["issues"] = [
            {
                "code": "driver_datasource_missing",
                "message": "关系没有确定由哪张来源表产生关系数据（materialization_driver.datasource_id 为空）。",
            }
        ]
    if not spec["endpoint_ids"]["from"] or not spec["endpoint_ids"]["to"]:
        spec["issues"] = [
            *spec["issues"],
            {"code": "endpoint_expression_missing", "message": "关系缺少两端的唯一标识表达式。"},
        ]
    return spec


def build_relation_fetch_evidence(
    *,
    relationship: Mapping[str, Any],
    identity_rules_by_entity: Mapping[str, Mapping[str, Any]],
    namespace: str,
    driver_rows: list[Mapping[str, Any]] | None,
    edge_sample_limit: int = 5,
    resolve_via_context: bool = False,
    contexts: Mapping[int, Sequence[Mapping[str, Mapping[str, Any]]]] | None = None,
    lookup_resolver=None,
) -> dict[str, Any]:
    """用**已读到的样本行**算「关系实例」证据（校验/连接预期与样例数据共用同一份数字）。

    校验流程本来就会把 join 涉及的表各读一份受控样本；这里不再重复读源，直接把驱动表的
    样本行喂给同一个渲染器，于是「关系校验说命中 100%」与「样例数据说连不上」这类矛盾
    在数据层就不可能再出现——两边用的是同一份 spec、同一个渲染器、同一组统计。
    """

    entities = {
        str(key): {"identity_rule": dict(rule or {})}
        for key, rule in (identity_rules_by_entity or {}).items()
        if str(key or "").strip()
    }
    spec = build_relation_fetch_spec(
        snapshot={},
        entities=entities,
        relationship=relationship,
        resolve_via_context=resolve_via_context,
    )
    if spec is None:
        return {"contract": RELATION_FETCH_SPEC_CONTRACT, "available": False, "reason": "spec_unavailable"}
    if spec.get("issues"):
        return {
            "contract": RELATION_FETCH_SPEC_CONTRACT,
            "available": False,
            "reason": spec["issues"][0].get("code") or "rule_problem",
            "issues": spec["issues"],
        }
    rows = [dict(item) for item in (driver_rows or []) if isinstance(item, Mapping)]
    verify_presence = bool(spec.get("hops"))
    result = render_relation_edges(
        spec=spec,
        rows=rows,
        namespace=namespace,
        contexts=contexts,
        verify_endpoint_presence=verify_presence, lookup_resolver=lookup_resolver,
        include_identity_labels=True,
    )
    stats = dict(result.get("stats") or {})
    from services.ontology_cardinality import normalize_cardinality, single_peer_sides
    cardinality = normalize_cardinality(relationship.get("cardinality"))
    constrained_sides = single_peer_sides(cardinality)
    edges = result.get('edges') or []
    labels = result.get("identity_labels") or {}
    for side in constrained_sides:
        opposite = 'to' if side == 'from' else 'from'
        references = {}
        for edge in edges:
            references.setdefault(edge[f'{side}_id'], set()).add(edge[f'{opposite}_id'])
        conflicts = sum(len(values) > 1 for values in references.values())
        if conflicts:
            spec['issues'].append({'code': 'relationship_cardinality_conflict',
                                  'message': f'样本中有 {conflicts} 个{"起点" if side == "from" else "终点"}各自关联多个不同的{"终点" if side == "from" else "起点"}，与声明的 {cardinality} 冲突。',
                                  'side': side, 'cardinality': cardinality, 'conflict_count': conflicts,
                                  'examples': [{'object_id': key, 'peer_ids': sorted(peers)[:2],
                                                'object_label': labels.get(key, key),
                                                'peer_labels': [labels.get(p, p) for p in sorted(peers)[:2]]}
                                               for key, peers in references.items() if len(peers) > 1][:5]})
    verified_rows = sum(1 for index in range(len(rows)) if contexts is not None and index in contexts)
    verified = (not verify_presence or verified_rows == len(rows)) and not (
        stats.get("context_missing_row_count") or stats.get("fanout_limit_row_count"))
    if not verified or not rows:
        stats["match_rate"] = None
    stats["verified_driver_row_count"] = verified_rows if verify_presence else len(rows)
    condition = ("not_verified" if not verified else "empty_driver" if not rows else
                 "no_matches" if not stats.get("resolved_row_count") else
                 "partial_matches" if int(stats.get("resolved_row_count") or 0) < len(rows) else "matched")
    return {
        "contract": RELATION_FETCH_SPEC_CONTRACT,
        "available": verified,
        "declared_cardinality": cardinality,
        **({"reason": "endpoint_presence_not_verified"} if not verified else {}),
        "read_mode": READ_MODE_MATERIALIZED,
        "driver": spec.get("driver"),
        "filters": spec.get("filters") or [],
        # 需要数据面按连接键补 JOIN 才渲染得出端点：已经带上 contexts 时统计与同步同源；
        # 没带 contexts 时这些行的未命中只代表「受控样本不足以判定」，不是规则错误。
        "requires_data_plane_context": bool(spec.get("requires_data_plane_context")),
        "contexts_supplied": bool(contexts),
        "coverage_basis": "actual_source_contexts" if verify_presence else "same_row",
        "endpoint_presence_verified": verified,
        "data_condition": {"status": condition, "blocking": False},
        "stats": stats,
        **({'issues': spec['issues']} if spec['issues'] else {}),
        "edge_sample": list(result.get("edges") or [])[: max(0, int(edge_sample_limit or 0))],
    }


def attach_relation_fetch_specs(
    ontology_snapshot: Mapping[str, Any] | None,
    *,
    context_resolvable_relationship_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    """给快照里的每条关系补上 `relation_fetch_spec`（下发点用，纯函数）。

    真机教训（2026-09-17）：这个字段最初加在 `normalize_ontology_snapshot()` 里，而运行时快照
    走的是 `plugin_runtime_context._normalize_ontology_class/_normalize_ontology_relationship`
    （发布计划组装路径），两条路径不同 → 字段**从未真正下发**（真机实测 21 条关系 0 条带字段）。
    所以下发必须在**发布计划组装处**做（`build_publication_plan` 调本函数），而不是快照归一化里。

    `context_resolvable_relationship_keys`（2026-10-15）：链路数据面可读的关系键——这些关系的
    「子句不含驱动表」由执行层按连接键补 JOIN，spec 不该带 `relationship_join_driver_not_in_condition`
    的错误条目（否则计划里躺着一条与校验结论矛盾的规则问题）。调用方（有 db 的组装路径）用
    `relation_context_capability.resolvable_relationship_rule_keys` 算好传入。
    """

    snapshot = dict(ontology_snapshot or {})
    resolvable_keys = {
        _text(item) for item in (context_resolvable_relationship_keys or []) if _text(item)
    }
    relationships = snapshot.get("relationships") or snapshot.get("relations") or []
    if not isinstance(relationships, list) or not relationships:
        return snapshot
    identity_by_entity: dict[str, dict[str, Any]] = {}
    for item in snapshot.get("classes") or snapshot.get("entities") or []:
        if not isinstance(item, Mapping):
            continue
        entity_key = _text(item.get("entity_key") or item.get("class_name"))
        if not entity_key:
            continue
        identity_rule = item.get("identity_rule") if isinstance(item.get("identity_rule"), Mapping) else {}
        source_refs = item.get("source_refs") if isinstance(item.get("source_refs"), list) else []
        if not identity_rule:
            for ref in source_refs:
                if isinstance(ref, Mapping) and isinstance(ref.get("identity_rule"), Mapping):
                    identity_rule = ref["identity_rule"]
                    break
        identity_by_entity[entity_key] = {"identity_rule": dict(identity_rule)}
    enriched: list[Any] = []
    for item in relationships:
        if not isinstance(item, Mapping):
            enriched.append(item)
            continue
        payload = dict(item)
        definition = _as_dict(payload.get('relationship_definition'))
        if definition.get('realization') == 'materialize' and not payload.get('relationship_rule'):
            payload['relation_fetch_spec'] = None
            enriched.append(payload)
            continue
        try:
            payload["relation_fetch_spec"] = build_relation_fetch_spec(
                snapshot=snapshot,
                entities=identity_by_entity,
                relationship=payload,
                resolve_via_context=(
                    _text(payload.get("relationship_key") or payload.get("edge_name"))
                    in resolvable_keys
                ),
            )
        except Exception as exc:
            if payload.get('relationship_definition'):
                raise ValueError('对象关系执行规格无效：' + str(payload.get('relationship_key') or '')) from exc
            # 单条关系整理失败不能带走整份计划，但也绝不能静默——消费方看到 None 会回退旧规则
            logger.warning(
                "关系 %s 的 relation_fetch_spec 构造失败，消费方将回退既有 relationship_rule：%s",
                payload.get("relationship_key") or payload.get("edge_name") or "<unknown>",
                exc,
            )
            payload["relation_fetch_spec"] = None
        enriched.append(payload)
    if "relationships" in snapshot:
        snapshot["relationships"] = enriched
    elif "relations" in snapshot:
        snapshot["relations"] = enriched
    return snapshot


async def resolve_read_mode(db: AsyncSession, spec: Mapping[str, Any]) -> str:
    driver = _as_dict(spec.get("driver"))
    binding = _as_dict(_as_dict(spec.get("table_sources")).get(_text(driver.get("table"))))
    datasource_id = binding.get("datasource_id") or driver.get("datasource_id")
    if not datasource_id:
        return READ_MODE_SAMPLED
    datasource = await db.get(DataSource, int(datasource_id))
    if datasource is None:
        return READ_MODE_SAMPLED
    return read_mode_for_datasource_type(datasource.type)


async def read_relation_driver_rows(
    db: AsyncSession,
    *,
    project_id: int,
    spec: Mapping[str, Any],
    limit: int = 200,
    max_pages: int = 3,
) -> dict[str, Any]:
    """按 spec 读驱动行（必要时翻页）；返回 ``{rows, pages, truncated, read_mode, error}``。"""

    driver = _as_dict(spec.get("driver"))
    # 角色名用于行上下文，读取必须使用它声明的完整物理来源。
    binding = _as_dict(_as_dict(spec.get("table_sources")).get(_text(driver.get("table"))))
    datasource_id = binding.get("datasource_id") or driver.get("datasource_id")
    table_name = _text(binding.get("table_name") or driver.get("table"))
    scope = {key: binding.get(key) or driver.get(key) for key in ("schema_name", "table_ref")}
    read_mode = await resolve_read_mode(db, spec)
    result: dict[str, Any] = {
        "rows": [],
        "pages": 0,
        "truncated": False,
        "read_mode": read_mode,
        "error": "",
    }
    if not datasource_id or not table_name:
        result["error"] = "关系缺少驱动表或数据源，无法读取实例。"
        return result
    reader = SourceDataReader(db)
    page_size = max(1, min(int(limit or 200), 500))
    offset = 0
    for _page in range(max(1, int(max_pages or 1))):
        try:
            page = await reader.read_table_sample(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=table_name,
                limit=page_size,
                offset=offset,
                purpose="relation_fetch_spec",
                **{key: value for key, value in scope.items() if value},
            )
        except Exception as exc:  # 读不到行不是错误：如实返回
            result["error"] = str(exc)
            return result
        page_rows = getattr(page, "rows", None)
        if page_rows is None and isinstance(page, Mapping):
            page_rows = page.get("rows")
        page_rows = list(page_rows or [])
        result["rows"].extend(page_rows)
        result["pages"] += 1
        if len(page_rows) < page_size:
            break
        offset += page_size
    else:
        result["truncated"] = True
    return result


def render_relation_edges(
    *,
    spec: Mapping[str, Any],
    rows: list[Mapping[str, Any]],
    namespace: str,
    contexts: Mapping[int, Sequence[Mapping[str, Mapping[str, Any]]]] | None = None,
    verify_endpoint_presence: bool = False,
    lookup_resolver=None,
    include_identity_labels=False,
) -> dict[str, Any]:
    """沿 hops 传播驱动行的值并渲染两端 ID；同时返回统计（校验/预览/样例共用）。

    ``contexts``（2026-10-15）：按**驱动行下标**给出的数据面来源行
    （`{下标: [ {表: 行} , ... ]}`，一次 JOIN 可能产生多组）。不含驱动表的跳需要它才能
    渲染——与执行层 `resolve_relation_contexts` 的输出同源，避免「校验说连不上、同步有边」。
    不传时行为与历史完全一致（只按驱动行传播）。
    """

    hops = [dict(item) for item in (spec.get("hops") or []) if isinstance(item, Mapping)]
    from services.relationship_key_projection import is_scalar_identity_value
    from services.source_relation_contexts import (
        RelationContextLimitExceeded, _projected_operand_keys, _uses_join_projection, _validate_join_projections,
    )

    same_row = spec.get('edge_generation_strategy') == 'same_table_split'
    projected = _uses_join_projection(hops)
    if projected:
        _validate_join_projections(hops)
    verify_endpoint_presence = projected or verify_endpoint_presence or spec.get('require_endpoint_presence') is True

    def comparison_values(row, field, hop, side):
        if projected:
            return _projected_operand_keys(row, hop, side, lookup_resolver)
        return set(resolve_values(row.get(field), hop.get(side + '_binding')))

    endpoint_ids = _as_dict(spec.get("endpoint_ids"))
    driver_table = _text((_as_dict(spec.get("driver")) or {}).get("table"))
    driver_token = canonical_source_token(driver_table)
    from_expression = _text(endpoint_ids.get("from"))
    to_expression = _text(endpoint_ids.get("to"))
    from_class = _text(spec.get("from_class"))
    to_class = _text(spec.get("to_class"))
    null_policy = _text(spec.get("null_policy")) or NULL_POLICY_SKIP
    edges: list[dict[str, Any]] = []
    blank_count = 0
    unmatched_count = 0
    context_missing_count = 0
    absent_endpoint_count = 0
    fanout_limit_count = 0
    resolved_rows: set[int] = set()
    verified_edge_keys: set[tuple[str, str]] = set()
    filter_fields = {}
    for item in (*spec.get("filters", ()), *spec.get("not_null", ())):
        filter_fields.setdefault(item["table"], set()).add(item["field"])
    source_row_count = len(rows) if isinstance(rows, list) else 0
    identity_labels = {}
    label_fields = [_IDENTITY_FIELD_REF.findall(expression)[:5] for expression in (from_expression, to_expression)] if include_identity_labels else ()

    def record_labels(from_id, to_id, role_rows):
        for rid, fields in zip((from_id, to_id), label_fields):
            if rid in identity_labels:
                continue
            parts = []
            for role, field in fields:
                values = role_rows.get(role) or role_rows.get(canonical_source_token(role)) or {}
                value = values.get(field)
                if isinstance(value, (str, int, float)) and str(value).strip():
                    parts.append(f"{field}={str(value)[:100]}")
            if parts:
                identity_labels[rid] = " · ".join(parts)

    for row_index, raw_row in enumerate(rows if isinstance(rows, list) else []):
        row = dict(raw_row) if isinstance(raw_row, Mapping) else {}
        if not row:
            continue
        supplied_contexts: list[Mapping[str, Mapping[str, Any]] | None] = [None]
        if contexts and not same_row:
            entry = contexts.get(row_index)
            if isinstance(entry, Sequence) and not isinstance(entry, (str, bytes)):
                prepared = [item for item in entry if isinstance(item, Mapping)]
                if prepared:
                    supplied_contexts = prepared
        for supplied_context in supplied_contexts:
            rows_by_table: dict[str, dict[str, Any]] = {}
            if supplied_context is not None:
                rows_by_table.update({
                    str(key): dict(value)
                    for key, value in supplied_context.items()
                    if isinstance(value, Mapping)
                })
            for key in (driver_table, driver_token):
                if key:
                    rows_by_table[key] = dict(row)
            # JOIN上下文可能用canonical表键；表达式渲染按原始表名读取，须保留两种别名。
            expression_tables = [token.split('.', 1)[0] for expression in (from_expression, to_expression)
                                 for token in re.findall(r'\{([^{}]+)\}', expression) if '.' in token]
            for table in expression_tables:
                token = canonical_source_token(table)
                if table not in rows_by_table and token in rows_by_table:
                    rows_by_table[table] = rows_by_table[token]
            filter_rows = {role: rows_by_table.get(role) or rows_by_table.get(canonical_source_token(role)) or {}
                           for role in filter_fields}
            if any(not fields.issubset(filter_rows[role]) for role, fields in filter_fields.items()):
                context_missing_count += 1
                continue
            if any(not condition_row_matches(values, table=role, spec=spec) for role, values in filter_rows.items()):
                continue
            if same_row or (verify_endpoint_presence and hops):
                # Coverage must prove real rows exist. Deriving a target key
                # from a driver's FK only proves that an ID can be rendered.
                state = "ok"
                # Composite joins must classify a NULL driver key before an
                # earlier clause encounters an absent target (root != orphan).
                try:
                    driver_key_missing = any(
                        canonical_source_token(_text(hop.get(side + '_table'))) == driver_token
                        and not comparison_values(row, _text(hop.get(side + '_field')), hop, side)
                        for hop in hops for side in ('left', 'right')
                    )
                except RelationContextLimitExceeded:
                    fanout_limit_count += 1
                    break
                if driver_key_missing:
                    state = "blank"
                elif same_row:
                    pass  # 驱动行已是两端的真实记录。
                elif supplied_context is None:
                    state = "unmatched" if contexts is not None and row_index in contexts else "unverified"
                else:
                    for hop in hops:
                        left, right = _text(hop.get("left_table")), _text(hop.get("right_table"))
                        lf, rf = _text(hop.get("left_field")), _text(hop.get("right_field"))
                        lr = rows_by_table.get(left) or rows_by_table.get(canonical_source_token(left)) or {}
                        rr = rows_by_table.get(right) or rows_by_table.get(canonical_source_token(right)) or {}
                        lv = comparison_values(lr, lf, hop, 'left')
                        rv = comparison_values(rr, rf, hop, 'right')
                        if (canonical_source_token(left) == driver_token and not lv) or (canonical_source_token(right) == driver_token and not rv):
                            state = "blank"
                            break
                        if not lr or not rr or not lv.intersection(rv):
                            state = "unmatched"
                            break
                if state != "ok":
                    if state == "blank": blank_count += 1
                    elif state == "unverified": context_missing_count += 1
                    else: unmatched_count += 1
                    continue
                presence = spec.get("endpoint_presence_fields") or ()
                if presence:
                    marker_rows = [(rows_by_table.get(role) or rows_by_table.get(canonical_source_token(role)) or {}, fields)
                                   for role, fields in presence]
                    if any(field not in values for values, fields in marker_rows for field in fields):
                        context_missing_count += 1
                        continue
                    if any(all(values[f] is None or isinstance(values[f], str) and not values[f].strip()
                               for f in fields) for values, fields in marker_rows):
                        absent_endpoint_count += 1
                        continue
                # Real joined rows already carry the correct native typed
                # endpoint values; do not overwrite them with canonical text.
                identity_rows = {role: dict(values) for role, values in rows_by_table.items()}
                if projected:
                    for expression in (from_expression, to_expression):
                        for role, field in _IDENTITY_FIELD_REF.findall(expression):
                            values = identity_rows.get(role, {})
                            if field in values and not is_scalar_identity_value(values[field]):
                                values[field] = None
                for reference, binding in (spec.get('identity_value_bindings') or {}).items():
                    role, field = reference.split('.', 1)
                    if role in identity_rows and field in identity_rows[role]:
                        value, status = resolve_single(identity_rows[role][field], binding)
                        identity_rows[role][field] = value if status == 'ok' else None
                from_id = _render_identity_expression(from_expression, namespace=namespace, row_by_table=identity_rows, entity_key=from_class)
                to_id = _render_identity_expression(to_expression, namespace=namespace, row_by_table=identity_rows, entity_key=to_class)
                if from_id and to_id:
                    edge_key = (from_id, to_id)
                    if edge_key not in verified_edge_keys:
                        edges.append({"from_id": from_id, "to_id": to_id})
                        if include_identity_labels:
                            record_labels(from_id, to_id, identity_rows)
                        verified_edge_keys.add(edge_key)
                    resolved_rows.add(row_index)
                else:
                    unmatched_count += 1
                continue
            blank = False
            context_missing = False
            unmatched = False
            # 1) 不含驱动表的跳：由数据面上下文提供两侧值，先校验/归一化一次。
            for hop in hops:
                left_table = _text(hop.get("left_table"))
                left_field = _text(hop.get("left_field"))
                right_table = _text(hop.get("right_table"))
                right_field = _text(hop.get("right_field"))
                left_token = canonical_source_token(left_table)
                right_token = canonical_source_token(right_table)
                if driver_token and (left_token == driver_token or right_token == driver_token):
                    continue
                if supplied_context is None:
                    unmatched = True
                    break
                left_row = rows_by_table.get(left_table) or rows_by_table.get(left_token) or {}
                right_row = rows_by_table.get(right_table) or rows_by_table.get(right_token) or {}
                if left_field not in left_row or right_field not in right_row:
                    context_missing = True
                    break
                left_value, left_status = resolve_single(
                    left_row.get(left_field), hop.get("left_binding")
                )
                right_value, right_status = resolve_single(
                    right_row.get(right_field), hop.get("right_binding")
                )
                if left_status != "ok" or right_status != "ok":
                    blank = True
                    break
                # 归一化写回：端点表达式若引用这些字段，拿到的也必须是可比较的键。
                left_row[left_field] = left_value
                right_row[right_field] = right_value
                if left_value != right_value:
                    unmatched = True
                    break
            if context_missing:
                context_missing_count += 1
                continue
            if blank:
                blank_count += 1
                continue
            if unmatched:
                unmatched_count += 1
                continue
            # 2) 驱动侧跳：一个外键可能指向多个对端（API 多值关联）→ 按值扇出成多条边。
            fanout_axes: list[list[str]] = []
            fanout_slots: list[tuple[Mapping[str, Any], str]] = []
            for hop in hops:
                left_table = _text(hop.get("left_table"))
                left_field = _text(hop.get("left_field"))
                right_table = _text(hop.get("right_table"))
                right_field = _text(hop.get("right_field"))
                left_token = canonical_source_token(left_table)
                right_token = canonical_source_token(right_table)
                if driver_token and left_token == driver_token:
                    values = resolve_values(row.get(left_field), hop.get("left_binding"))
                    fanout_slots.append((hop, "left"))
                elif driver_token and right_token == driver_token:
                    values = resolve_values(row.get(right_field), hop.get("right_binding"))
                    fanout_slots.append((hop, "right"))
                else:
                    continue
                if not values:
                    blank = True
                    break
                fanout_axes.append(values)
            if blank:
                blank_count += 1
                continue
            combinations = itertools.product(*fanout_axes) if fanout_axes else [()]
            total_combinations = 1
            for axis in fanout_axes:
                total_combinations *= max(1, len(axis))
            if total_combinations > RELATION_FANOUT_MAX_COMBINATIONS:
                fanout_limit_count += 1
                blank = True
                break
            produced = False
            row_seen: set[tuple[str, str]] = set()
            for combination in combinations:
                combo_rows = {key: dict(value) for key, value in rows_by_table.items()}
                for value, (hop, side) in zip(combination, fanout_slots):
                    left_table = _text(hop.get("left_table"))
                    left_field = _text(hop.get("left_field"))
                    right_table = _text(hop.get("right_table"))
                    right_field = _text(hop.get("right_field"))
                    if side == "left":
                        for key in (right_table, canonical_source_token(right_table)):
                            if key:
                                combo_rows.setdefault(key, {})[right_field] = value
                    else:
                        for key in (left_table, canonical_source_token(left_table)):
                            if key:
                                combo_rows.setdefault(key, {})[left_field] = value
                from_id = _render_identity_expression(
                    from_expression, namespace=namespace, row_by_table=combo_rows, entity_key=from_class
                )
                to_id = _render_identity_expression(
                    to_expression, namespace=namespace, row_by_table=combo_rows, entity_key=to_class
                )
                if not from_id or not to_id:
                    unmatched_count += 1
                    continue
                edge_key = (from_id, to_id)
                if edge_key in row_seen:
                    continue
                row_seen.add(edge_key)
                edges.append({"from_id": from_id, "to_id": to_id})
                if include_identity_labels:
                    record_labels(from_id, to_id, combo_rows)
                produced = True
            if produced:
                resolved_rows.add(row_index)
    return {
        "edges": edges,
        **({"identity_labels": identity_labels} if include_identity_labels else {}),
        "stats": {
            "contract": RELATION_FETCH_SPEC_CONTRACT,
            "source_row_count": source_row_count,
            "edge_count": len(edges),
            # 与同步口径一致：一行经数据面 JOIN 后可能产出多条边
            "resolved_row_count": len(resolved_rows),
            "blank_key_row_count": blank_count,
            "unmatched_row_count": unmatched_count,
            "context_missing_row_count": context_missing_count,
            **({"absent_endpoint_count": absent_endpoint_count} if spec.get("endpoint_presence_fields") else {}),
            "fanout_limit_row_count": fanout_limit_count,
            "fanout_limit": RELATION_FANOUT_MAX_COMBINATIONS,
            "null_policy": null_policy,
            "match_rate": (
                round(len(resolved_rows) / source_row_count, 4) if source_row_count else 0.0
            ),
        },
    }



# ── 共享判定（不属于某个读取模式）────────────────────────────────────────────
#
# 这里曾有一个 `read_mode=join`（行集 join，源数据调查用）。**2026-09-17 停役**：它要回答的问题
# 在执行面已有一份更好的实现（data-sync `_relation_requires_external_context` + 数据面批量桥接
# 查询，读真实数据、SQL 下推），而平台侧只读受控样本、结论系统性偏悲观；三条执行路径也都故意
# 没实现它。文件源缺跨表检查的真实缺口另立需求（见 decisions.md），方向是 `datasource_rows`
# 上的跨表 SQL 下推，不是复活 Python 行集 join。
# 下面两个判定与读取模式无关，是条件词表与空值的唯一实现，被传播模式与调查侧共用。


def is_blank_value(value: Any) -> bool:
    """唯一空值判定：None / 空串 / 纯空白都算「没有值」。

    传播模式过去只认 `None` 与 `""`，调查侧还认纯空白，于是一条 `"   "` 的键在两处会得出
    相反的结论。空值口径只能有一把尺子。
    """

    return value is None or (isinstance(value, str) and not value.strip())


def condition_row_matches(row: Mapping[str, Any], *, table: str, spec: Mapping[str, Any]) -> bool:
    """这一行是否满足 spec 里针对 `table` 的 filters（literal_eq）与 not_null（is_not_null）。"""

    table_name = _text(table)
    for item in spec.get("filters") or []:
        entry = _as_dict(item)
        if _text(entry.get("table")) != table_name:
            continue
        if _text(row.get(_text(entry.get("field")))) != _text(entry.get("literal")):
            return False
    for item in spec.get("not_null") or []:
        entry = _as_dict(item)
        if _text(entry.get("table")) != table_name:
            continue
        if is_blank_value(row.get(_text(entry.get("field")))):
            return False
    return True
