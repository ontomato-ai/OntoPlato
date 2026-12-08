"""data-sync 消费平台侧 relation_fetch_spec/v1（第二步：跨服务同一套 hop 语义）。"""

from __future__ import annotations

from app.pipeline.mapping_ir import _joins_for_relationship, _joins_from_fetch_spec

_SESSION = "af_customer_service_session"
_LINK = "af_service_conversation_link"
_ORDER = "af_service_order"

_SPEC = {
    "contract": "relation_fetch_spec/v1",
    "driver": {"table": _LINK, "datasource_id": 254},
    "hops": [
        {
            "operator": "field_eq",
            "left_table": _LINK,
            "left_field": "dialogue_id",
            "right_table": _SESSION,
            "right_field": "dialogue_id",
        },
        {
            "operator": "field_eq",
            "left_table": _LINK,
            "left_field": "service_order_id",
            "right_table": _ORDER,
            "right_field": "id",
        },
    ],
    "filters": [
        {"operator": "literal_eq", "table": _LINK, "field": "aggregate_type", "literal": "SERVICE"},
    ],
    "not_null": [
        {"operator": "is_not_null", "table": _LINK, "field": "dialogue_id"},
    ],
    "endpoint_ids": {
        "from": "{namespace}_ServiceSession:{af_customer_service_session.dialogue_id}",
        "to": "{namespace}_AfterSalesOrder:{af_service_order.id}",
    },
}


def test_spec_conditions_become_joins_with_same_operators():
    joins = _joins_from_fetch_spec(_SPEC)
    assert [(join.operator, join.left_table, join.left_field) for join in joins] == [
        ("field_eq", _LINK, "dialogue_id"),
        ("field_eq", _LINK, "service_order_id"),
        ("literal_eq", _LINK, "aggregate_type"),
        ("is_not_null", _LINK, "dialogue_id"),
    ]
    assert joins[0].right_table == _SESSION
    assert joins[2].literal == "SERVICE"
    assert joins[3].right_field == ""


def test_missing_sections_are_tolerated():
    assert _joins_from_fetch_spec({"contract": "relation_fetch_spec/v1"}) == ()


def test_spec_branch_and_legacy_join_string_agree_on_operators():
    """同一组条件下，spec 分支与既有 join_condition 字符串解析出**同一套算子与字段**。

    这是第二步「同一套 hop 语义」的直接证据：平台下发 spec 不会改变同步执行期的行为。
    """

    from app.pipeline.mapping_ir import _parse_joins

    legacy = (
        f"{_LINK}.dialogue_id = {_SESSION}.dialogue_id AND "
        f"{_LINK}.service_order_id = {_ORDER}.id AND "
        f"{_LINK}.aggregate_type = 'SERVICE' AND "
        f"{_LINK}.dialogue_id is not null"
    )
    spec_shape = [
        (join.operator, join.left_table, join.left_field, join.right_table, join.right_field)
        for join in _joins_from_fetch_spec(_SPEC)
    ]
    legacy_shape = [
        (join.operator, join.left_table, join.left_field, join.right_table, join.right_field)
        for join in _parse_joins(legacy)
    ]
    assert spec_shape == legacy_shape
    # 字面量也要一致（去掉引号后的原值）
    assert [join.literal for join in _joins_from_fetch_spec(_SPEC)] == [
        join.literal for join in _parse_joins(legacy)
    ]


def test_empty_spec_falls_back_to_legacy_parser_instead_of_silently_dropping_joins():
    """spec 解析不出条件时不许静默产出「无 join 的边」（2026-09-17 复核发现）。

    平台侧条件解析比 data-sync 保守：认不出的行会被丢掉，而 spec 仍然是 active。
    若直接采信空 hops，同步执行期就会在没有 join 的情况下造边——**静默的错误数据**，
    比报错危险得多。回退既有解析器后，认不出的条件按既有契约抛错。
    """

    legacy_condition = f"{_LINK}.dialogue_id = {_SESSION}.dialogue_id"
    empty_spec = {"contract": "relation_fetch_spec/v1", "hops": [], "filters": [], "not_null": []}

    joins = _joins_for_relationship(
        fetch_spec=empty_spec,
        join_condition=legacy_condition,
        edge_strategy="direct_fk",
    )
    assert [(join.operator, join.left_table, join.left_field, join.right_table) for join in joins] == [
        ("field_eq", _LINK, "dialogue_id", _SESSION)
    ]

    # 认不出的条件：既有契约就是报错，不许悄悄退化成「无边」
    import pytest

    from app.pipeline.mapping_ir import MappingIRContractError

    with pytest.raises(MappingIRContractError):
        _joins_for_relationship(
            fetch_spec=empty_spec,
            join_condition="1 = 1",
            edge_strategy="direct_fk",
        )


def test_same_table_split_never_produces_joins_even_with_spec():
    joins = _joins_for_relationship(
        fetch_spec=_SPEC,
        join_condition=f"{_LINK}.dialogue_id = {_LINK}.dialogue_id",
        edge_strategy="same_table_split",
    )
    assert joins == ()


# ── 接线测试：真实编译路径必须读得到 spec（2026-09-17 真机实证抓到的缺陷）──────────
#
# 回归点：spec 挂载在**关系条目**上（`relationships[i].relation_fetch_spec`，平台侧
# `attach_relation_fetch_specs` 就是这么写的），而消费端一度去 `relationship_rule` 里找它
# ——`spec_active` 恒为 False，data-sync 一直在静默走旧 `join_condition`，而单测只测了
# `_joins_from_fetch_spec` 这个纯函数、测不出接线断没断。
# 判据必须是**端到端**的：故意把原始 `join_condition` 换成诱饵，看编译结果跟谁走。


def _plan_with(relationship: dict) -> dict:
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 1,
        "ontology": {
            "publish_namespace": "ns",
            "classes": [
                {
                    "class_name": "ServiceSession",
                    "source_refs": [{"datasource_id": 254, "table_name": _SESSION}],
                    "identity_rule": {
                        "primary_source_table": _SESSION,
                        "source_key_fields": ["dialogue_id"],
                        "id_expression": "{namespace}_ServiceSession:{%s.dialogue_id}" % _SESSION,
                        "strategy": "single_table",
                    },
                },
                {
                    "class_name": "ServiceOrder",
                    "source_refs": [{"datasource_id": 254, "table_name": _ORDER}],
                    "identity_rule": {
                        "primary_source_table": _ORDER,
                        "source_key_fields": ["id"],
                        "id_expression": "{namespace}_ServiceOrder:{%s.id}" % _ORDER,
                        "strategy": "single_table",
                    },
                },
            ],
            "relationships": [relationship],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [{"scan_id": table, "datasource_id": 254, "table_name": table}
                    for table in (_SESSION, _LINK, _ORDER)],
        "quality_policy": {},
    }


def _relationship_item(*, with_spec: bool) -> dict:
    decoy = "decoy_left.decoy_a = decoy_right.decoy_b"
    item = {
        "relationship_key": "session_converts_to_service_order",
        "edge_name": "convertsToServiceOrder",
        "from_class": "ServiceSession",
        "to_class": "ServiceOrder",
        "materialization_mode": "source_backed",
        "materialization_status": "validated",
        "relationship_rule": {
            # 诱饵：编译结果若跟随它，说明 spec 没被消费
            "join_condition": decoy,
            "from_id_expression": "{namespace}_ServiceSession:{%s.dialogue_id}" % _SESSION,
            "to_id_expression": "{namespace}_ServiceOrder:{%s.id}" % _ORDER,
            "materialization_driver": {"side": "from", "table": _LINK, "datasource_id": 254},
            "null_handling": "skip",
            "orphan_handling": "retain",
        },
    }
    if with_spec:
        item["relation_fetch_spec"] = _SPEC
    return item


def _compiled_joins(plan: dict) -> list:
    from app.pipeline.mapping_ir import MappingIRExecutor

    executor = MappingIRExecutor(plan)
    joins = []
    for relations in executor._relations_by_table.values():
        for relation in relations:
            joins.extend(relation.joins)
    return joins


def test_compiler_consumes_relationship_level_spec_over_the_raw_join_condition():
    joins = _compiled_joins(_plan_with(_relationship_item(with_spec=True)))
    hop_joins = [join for join in joins if join.operator == "field_eq"]
    assert [
        (join.left_table, join.left_field, join.right_table, join.right_field)
        for join in hop_joins
    ] == [
        (_LINK, "dialogue_id", _SESSION, "dialogue_id"),
        (_LINK, "service_order_id", _ORDER, "id"),
    ]
    # 顺带锁住 filters/not_null 也一起被摊进来（同一套算子词表）
    assert [join.operator for join in joins] == [
        "field_eq",
        "field_eq",
        "literal_eq",
        "is_not_null",
    ]
    assert not any(join.left_table == "decoy_left" for join in joins)


def test_compiler_falls_back_to_raw_join_condition_when_spec_absent():
    plan = _plan_with(_relationship_item(with_spec=False))
    plan["sources"].extend({"scan_id": table, "datasource_id": 254, "table_name": table}
                           for table in ("decoy_left", "decoy_right"))
    joins = _compiled_joins(plan)
    assert [(join.left_table, join.left_field) for join in joins] == [("decoy_left", "decoy_a")]
