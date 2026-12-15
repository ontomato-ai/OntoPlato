"""物化侧：嵌套外键（任意 API「关联记录」形态）必须在**同步执行期**也能取到键。

回归来源（2026-10-23，项目 317）：明道云关联记录 ``[{"sid":"…","name":"…"}]``，
``sid`` == 目标行 ``rowid``。此前平台侧校验会因为整数组 ``str()`` 而 0 命中；即使只修校验，
同步侧 ``mapping_ir`` 仍会把整个数组当外键复制/比较 → 发不出边或写出错 ID。
本文件锁住"校验通过的关系在同步侧同样能落成边"，并锁住与后端解析器的逐字一致性。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from app.pipeline.mapping_ir import _joins_from_fetch_spec, MappingIRExecutor
from app.pipeline.value_binding import resolve_single, resolve_values

_REPO_ROOT = Path(__file__).resolve().parents[3]
_BACKEND_MODULE_PATH = _REPO_ROOT / "backend" / "services" / "source_value_binding.py"

_CORPUS = [
    [{"sid": "01518bea-8797-4447-b4e7-9ef328a687cc", "name": "会议"}],
    '[{"sid":"m1","name":"会议"}]',
    {"id": 7, "name": "x"},
    [{"key": "K1", "value": "v"}],
    {"name": "only-name"},
    "0909f9d9-1ee5-46f5-9b3e-0e4e2f9b0e6a",
    [{"sid": "a"}, {"sid": "b"}],
    [],
    None,
    '{"sid":9007199254740993.01}',
    '{"id":0.0000000000000000000000000001}',
]


def _backend_resolver():
    spec = importlib.util.spec_from_file_location(
        "backend_source_value_binding_for_parity",
        _BACKEND_MODULE_PATH,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_resolver_is_identical_to_backend_module():
    backend = _backend_resolver()
    for raw in _CORPUS:
        assert resolve_values(raw) == backend.resolve_values(raw), raw
        assert resolve_single(raw) == backend.resolve_single(raw), raw
    binding = {"key_path": "[*].sid"}
    for raw in _CORPUS:
        assert resolve_values(raw, binding) == backend.resolve_values(raw, binding), raw


def test_json_text_identity_decimal_is_never_decoded_through_float():
    assert resolve_values('{"sid":9007199254740993.01}') == ["9007199254740993.01"]
    assert resolve_values('{"id":0.0000000000000000000000000001}') == ["0.0000000000000000000000000001"]


def test_fetch_spec_carries_hop_value_binding():
    spec = {
        "contract": "relation_fetch_spec/v1",
        "driver": {"table": "topic", "datasource_id": 1580},
        "hops": [
            {
                "operator": "field_eq",
                "left_table": "topic",
                "left_field": "biz_tpc_meeting",
                "right_table": "meeting",
                "right_field": "rowid",
                "left_binding": {"key_path": "[*].sid"},
            }
        ],
    }
    joins = _joins_from_fetch_spec(spec)
    assert joins[0].left_binding == {"key_path": "[*].sid"}
    assert joins[0].right_binding is None


def _mapping_rule(rule_id: str, table: str, source_field: str, entity: str, target_field: str) -> dict:
    return {
        "mapping_definition_id": rule_id,
        "mapping_type": "direct",
        "status": "ready",
        "mapping_ir": {
            "mapping_definition_id": rule_id,
            "status": "ready",
            "mapping_type": "direct",
            "source_refs": [
                {
                    "datasource_id": 1580,
                    "table_name": table,
                    "field_name": source_field,
                }
            ],
            "target_ref": {
                "entity_key": entity,
                "attribute_key": target_field,
                "field_name": target_field,
                "canonical_type": "string",
            },
            "execution_plan": [],
            "conditions": [],
            "error_policy": {"on_failure": "quarantine"},
        },
    }


def _plan() -> dict:
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 317,
        "ontology": {
            "publish_namespace": "ns",
            "identity_value_contract": "typed-numeric/v2",
            "classes": [
                {
                    "class_name": "Topic",
                    "source_refs": [{"datasource_id": 1580, "table_name": "topic"}],
                    "identity_rule": {
                        "primary_source_table": "topic",
                        "source_key_fields": ["rowid"],
                        "id_expression": "{namespace}_Topic:{topic.rowid}",
                        "strategy": "single_table",
                    },
                },
                {
                    "class_name": "Meeting",
                    "source_refs": [{"datasource_id": 1580, "table_name": "meeting"}],
                    "identity_rule": {
                        "primary_source_table": "meeting",
                        "source_key_fields": ["rowid"],
                        "id_expression": "{namespace}_Meeting:{meeting.rowid}",
                        "strategy": "single_table",
                    },
                },
            ],
            "relationships": [
                {
                    "relationship_key": "topic_belongs_to_meeting",
                    "edge_name": "belongs_to",
                    "from_class": "Topic",
                    "to_class": "Meeting",
                    "materialization_mode": "source_backed",
                    "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
                    "relationship_rule": {
                        "join_condition": "topic.biz_tpc_meeting = meeting.rowid",
                        "from_id_expression": "{namespace}_Topic:{topic.rowid}",
                        "to_id_expression": "{namespace}_Meeting:{meeting.rowid}",
                        "materialization_driver": {"side": "from", "table": "topic"},
                        "null_handling": "skip",
                        "orphan_handling": "retain",
                    },
                }
            ],
        },
        "mapping": {
            "contract": "mapping-ir-bundle/v1",
            "rules": [
                _mapping_rule("map_topic", "topic", "rowid", "Topic", "rowid"),
                _mapping_rule("map_meeting", "meeting", "rowid", "Meeting", "rowid"),
            ],
        },
        "sources": [
            {"scan_id": "scan-topic", "datasource_id": 1580, "table_name": "topic"},
            {"scan_id": "scan-meeting", "datasource_id": 1580, "table_name": "meeting"},
        ],
        "quality_policy": {},
    }


def test_executor_materializes_relation_from_nested_fk():
    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="scan-topic",
        row_index=0,
        row={
            "rowid": "t1",
            "biz_tpc_meeting": [{"sid": "m1", "name": "会议1"}],
        },
    )
    assert [(item.from_id, item.to_id) for item in output.relations] == [
        ("ns_Topic:t1", "ns_Meeting:m1")
    ]


def test_executor_fans_out_multi_value_relation():
    """多值关联（一个外键指向多个对端）→ 每个值各发一条边，而不是取第一个。"""

    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="scan-topic",
        row_index=0,
        row={
            "rowid": "t1",
            "biz_tpc_meeting": [{"sid": "m1"}, {"sid": "m2"}],
        },
    )
    assert [(item.from_id, item.to_id) for item in output.relations] == [
        ("ns_Topic:t1", "ns_Meeting:m1"),
        ("ns_Topic:t1", "ns_Meeting:m2"),
    ]
    assert any(item.materialized_relation_count == 2 for item in output.relation_quality)

def test_executor_identity_uses_value_binding_for_nested_identity_field():
    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"] = {
        "primary_source_table": "topic",
        "source_key_fields": ["nested_id"],
        "id_expression": "{namespace}_Topic:{topic.nested_id}",
        "value_bindings": {"topic.nested_id": {"key_path": "[*].sid"}},
    }
    plan["mapping"]["rules"].append(
        _mapping_rule("map_topic_nested", "topic", "nested_id", "Topic", "nested_id")
    )
    output = MappingIRExecutor(plan).transform_row(
        scan_id="scan-topic",
        row_index=0,
        row={"nested_id": [{"sid": "m1", "name": "会议1"}], "rowid": "t1"},
    )
    assert [(item.object_id, item.class_name) for item in output.objects] == [
        ("ns_Topic:m1", "Topic")
    ]


def test_rule_binding_is_preserved_without_fetch_spec():
    plan = _plan()
    relation = plan["ontology"]["relationships"][0]
    relation.pop("relation_fetch_spec", None)
    relation["relationship_rule"]["value_bindings"] = {
        "topic.biz_tpc_meeting": {"key_path": "[*].name"},
    }
    output = MappingIRExecutor(plan).transform_row(
        scan_id="scan-topic", row_index=0,
        row={"rowid": "t1", "biz_tpc_meeting": '[{"sid":"different-id","name":"m1"}]'},
    )
    assert [(item.from_id, item.to_id) for item in output.relations] == [("ns_Topic:t1", "ns_Meeting:m1")]


def test_executor_caps_multi_value_fanout():
    plan = _plan()
    values = [{"sid": f"m{i}"} for i in range(1001)]
    output = MappingIRExecutor(plan).transform_row(
        scan_id="scan-topic",
        row_index=0,
        row={"rowid": "t1", "biz_tpc_meeting": values},
    )
    assert output.relations == []
    assert [(record.class_name, record.object_id) for record in output.objects] == [("Topic", "ns_Topic:t1")]
    assert output.relation_quality[0].fanout_limit_exceeded_count == 1
    assert output.failures[0].code == "relation_fanout_limit_exceeded"
    assert output.failures[0].details["combination_count"] == 1001


def test_executor_preserves_explicit_binding_through_full_compilation():
    plan = _plan()
    relation = plan["ontology"]["relationships"][0]
    relation["relation_fetch_spec"] = {
        "contract": "relation_fetch_spec/v1",
        "driver": {"table": "topic", "datasource_id": 1580},
        "endpoint_ids": {"from": "{namespace}_Topic:{topic.rowid}", "to": "{namespace}_Meeting:{meeting.rowid}"},
        "hops": [{"left_table": "topic", "left_field": "biz_tpc_meeting",
                  "right_table": "meeting", "right_field": "rowid",
                  "left_binding": {"key_path": "custom.business_key"},
                  "right_binding": {"key_path": "business_key"}}],
    }
    executor = MappingIRExecutor(plan)
    output = executor.transform_row(scan_id="scan-topic", row_index=0,
        row={"rowid": "t1", "biz_tpc_meeting": {"custom": {"business_key": "m1"}}})
    assert [(item.from_id, item.to_id) for item in output.relations] == [("ns_Topic:t1", "ns_Meeting:m1")]
    compiled = executor._relations_by_table["scan-topic"][0].joins[0]
    assert compiled.left_binding == {"key_path": "custom.business_key"}
    assert compiled.right_binding == {"key_path": "business_key"}
    contextual = executor.transform_row(scan_id="scan-topic", row_index=1,
        row={"rowid": "t2", "biz_tpc_meeting": {"custom": {"business_key": "m2"}}},
        relation_contexts={"topic_belongs_to_meeting": [{"meeting": {"rowid": {"business_key": "m2"}}}]})
    assert [(item.from_id, item.to_id) for item in contextual.relations] == [("ns_Topic:t2", "ns_Meeting:m2")]


def test_supplied_context_multivalue_intersections_do_not_mutate_next_driver_context():
    plan = _plan()
    executor = MappingIRExecutor(plan)
    row = {"rowid": "t1", "biz_tpc_meeting": [{"sid": "m1"}, {"sid": "m2"}]}
    output = executor.transform_row(scan_id="scan-topic", row_index=0, row=row,
        relation_contexts={"topic_belongs_to_meeting": [{"meeting": {"rowid": "m1"}}, {"meeting": {"rowid": "m2"}}]})
    assert [(edge.from_id, edge.to_id) for edge in output.relations] == [("ns_Topic:t1", "ns_Meeting:m1"), ("ns_Topic:t1", "ns_Meeting:m2")]
    assert row["biz_tpc_meeting"] == [{"sid": "m1"}, {"sid": "m2"}]


def test_online_wildcard_capability_guard_only_applies_when_helper_is_needed():
    import pytest
    from app.pipeline.mapping_ir import MappingIRContractError
    plan = _plan()
    for source in plan["sources"]:
        source["storage"] = "external_source"
    relation = plan["ontology"]["relationships"][0]
    relation["relation_fetch_spec"] = {"contract": "relation_fetch_spec/v1", "driver": {"table": "topic", "datasource_id": 1580},
        "endpoint_ids": {"from": "{namespace}_Topic:{topic.rowid}", "to": "{namespace}_Meeting:{meeting.rowid}"},
        "hops": [{"left_table": "topic", "left_field": "biz_tpc_meeting", "right_table": "meeting", "right_field": "rowid",
                  "left_binding": {"key_path": "[*].sid"}}]}
    assert MappingIRExecutor(plan).relation_context_specs_for_scan("scan-topic") == ()
    relation["relation_fetch_spec"]["endpoint_ids"]["to"] = "{namespace}_Meeting:{meeting.code}"
    with pytest.raises(MappingIRContractError, match="relation_context_multivalue_binding_unsupported"):
        MappingIRExecutor(plan).relation_context_specs_for_scan("scan-topic")
    for source in plan["sources"]:
        source["storage"] = "postgresql_view_v2"
    relation["relation_fetch_spec"]["hops"][0]["left_binding"] = {"key_path": "groups[*].items[*].sid"}
    with pytest.raises(MappingIRContractError, match="relation_context_value_binding_unsupported"):
        MappingIRExecutor(plan).relation_context_specs_for_scan("scan-topic")


def test_typed_numeric_fk_targets_the_same_integer_object_identity():
    from decimal import Decimal
    executor = MappingIRExecutor(_plan())
    target = executor.transform_row(scan_id="scan-meeting", row_index=0, row={"rowid": 1})
    for value in (Decimal("1.00"), 1.0, 1):
        source = executor.transform_row(scan_id="scan-topic", row_index=0, row={"rowid": "t1", "biz_tpc_meeting": value})
        assert source.relations[0].to_id == target.objects[0].object_id == "ns_Meeting:1"


def test_legacy_relation_plan_cannot_change_numeric_endpoint_during_resume():
    from decimal import Decimal
    import pytest
    from app.pipeline.mapping_ir import MappingIRContractError
    plan = _plan()
    plan["ontology"].pop("identity_value_contract")
    with pytest.raises(MappingIRContractError, match="identity_contract_upgrade_required"):
        MappingIRExecutor(plan).transform_row(scan_id="scan-topic", row_index=0,
            row={"rowid": "t1", "biz_tpc_meeting": Decimal("1.00")})


def test_rowlocal_and_constraints_cannot_overwrite_the_same_target_field():
    plan = _plan()
    rule = plan["ontology"]["relationships"][0]["relationship_rule"]
    rule["join_condition"] = "topic.biz_tpc_meeting = meeting.rowid AND topic.other_meeting = meeting.rowid"
    executor = MappingIRExecutor(plan)
    mismatch = executor.transform_row(scan_id="scan-topic", row_index=0,
        row={"rowid": "t1", "biz_tpc_meeting": "m1", "other_meeting": "m2"})
    assert mismatch.relations == []
    assert mismatch.relation_quality[0].unmatched_join_count == 1
    matched = executor.transform_row(scan_id="scan-topic", row_index=1,
        row={"rowid": "t2", "biz_tpc_meeting": ["m1", "m2"], "other_meeting": ["m2", "m3"]})
    assert [edge.to_id for edge in matched.relations] == ["ns_Meeting:m2"]
    assert matched.relation_quality[0].unmatched_join_count == 0


def test_composite_hash_endpoints_preserve_typed_values_with_and_without_context():
    from decimal import Decimal
    plan = _plan()
    target_expression = "{namespace}_Meeting:hash_v1(meeting.tenant,meeting.rowid,meeting.version)"
    plan["ontology"]["classes"][1]["identity_rule"]["id_expression"] = target_expression
    rule = plan["ontology"]["relationships"][0]["relationship_rule"]
    rule["to_id_expression"] = target_expression
    rule["join_condition"] = (
        "topic.tenant = meeting.tenant AND topic.biz_tpc_meeting = meeting.rowid "
        "AND topic.version = meeting.version"
    )
    executor = MappingIRExecutor(plan)
    assert executor.relation_context_specs_for_scan("scan-topic")
    target_row = {"tenant": 7, "rowid": "001", "version": 1}
    target = executor.transform_row(scan_id="scan-meeting", row_index=0, row=target_row).objects[0].object_id
    string_version = executor.transform_row(scan_id="scan-meeting", row_index=1,
        row={**target_row, "version": "1"}).objects[0].object_id
    assert string_version != target
    for version in (1, 1.0, Decimal("1.00")):
        source_row = {"rowid": "t1", "tenant": 7, "biz_tpc_meeting": "001", "version": version}
        local = executor.transform_row(scan_id="scan-topic", row_index=0, row=source_row)
        assert local.relations == []  # Target raw hash atoms must come from its actual row.
        output = executor.transform_row(scan_id="scan-topic", row_index=0, row=source_row,
            relation_contexts={"topic_belongs_to_meeting": [{"meeting": target_row}]})
        assert [edge.to_id for edge in output.relations] == [target]
        # Canonical comparison may join a native number to a text column;
        # the actual target row still owns its distinct string identity.
        output = executor.transform_row(scan_id="scan-topic", row_index=1, row=source_row,
            relation_contexts={"topic_belongs_to_meeting": [{"meeting": {**target_row, "version": "1"}}]})
        assert [edge.to_id for edge in output.relations] == [string_version]
        assert source_row["version"] == version and target_row["version"] == 1
    no_match = executor.transform_row(scan_id="scan-topic", row_index=2,
        row={"rowid": "t1", "tenant": 7, "biz_tpc_meeting": 1, "version": 1},
        relation_contexts={"topic_belongs_to_meeting": [{"meeting": target_row}]})
    assert no_match.relations == []  # Business identifier "001" must stay distinct from numeric 1.
