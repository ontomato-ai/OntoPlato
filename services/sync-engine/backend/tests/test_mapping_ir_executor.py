import asyncio
from decimal import Decimal

import pytest
from test_publication_plan_contract import controlled_edge_evidence


def test_frozen_expression_requires_an_executable_rule_before_reading_rows():
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor

    plan = _plan()
    params = {"expression": "upper({source})"}
    derived = _rule(
        "derived_rule", table="fact_paper_trade_record", source_field="notional",
        entity="PaperTradeRecord", target_field="derived", target_type="decimal",
        mapping_type="expression", execution_plan=[{"type": "expression", "params": params}],
    )
    derived["validation_summary"] = {"status": "passed", "passed_rows": 0}
    plan["mapping"]["rules"].append(derived)

    with pytest.raises(MappingIRContractError, match="derived_rule.*重新生成规则"):
        MappingIRExecutor(plan)

    MappingIRExecutor(plan, skipped_rule_targets={("PaperTradeRecord", "derived")})
    params["expression"] = "value * 2 + end"
    result = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact", row_index=0, row={"trade_record_id": "F-1", "notional": 3, "end": 1},
    )
    assert not result.failures
    assert result.objects[0].values["derived"] == 7


def test_sync_text_only_clean_preserves_native_types_and_legacy_contract():
    from datetime import date
    from decimal import Decimal
    from app.pipeline.mapping_ir import _apply_step

    step = {"type": "clean", "params": {"preserve_non_text": True, "empty_to_null": True}}
    for value in (1, False, Decimal("1.25"), date(2026, 12, 1), None, {"key": "08"}):
        assert _apply_step(value, step, {}) is value
    assert _apply_step(" 08 ", step, {}) == "08"
    assert _apply_step(" ", step, {}) is None
    assert _apply_step(1, {"type": "clean", "params": {}}, {}) == "1"


@pytest.mark.parametrize("independent", [True, False])
def test_secondary_source_generates_objects_only_when_explicitly_marked(independent):
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor

    plan = _plan()
    entity = plan["ontology"]["classes"][0]
    identity = entity["identity_rule"]
    identity["strategy"] = "multi_table_merge"
    identity["source_key_mappings"] = [{
        "datasource_id": 4676, "table_name": "lead",
        "source_key_fields": ["record_id"], "materialize_rows": independent,
    }]
    plan["sources"].append({"scan_id": "lead_scan", "datasource_id": 4676, "table_name": "lead"})
    plan["mapping"]["rules"].append(_rule(
        "map_lead", table="lead", source_field="title", entity=entity["class_name"], target_field="name",
    ))
    if not independent:
        with pytest.raises(MappingIRContractError, match="同一扫描"):
            MappingIRExecutor(plan)
        return
    executor = MappingIRExecutor(plan)
    result = executor.transform_row(scan_id="lead_scan", row_index=0, row={"record_id": "L-7", "title": "API lead"})
    assert not result.failures
    assert [(item.object_id, item.values) for item in result.objects] == [
        ("paper_PaperTradeRecord:L-7", {"name": "API lead"}),
    ]


@pytest.mark.parametrize("fault", ["no_mapping", "wrong_datasource", "duplicate", "incomplete_keys"])
def test_independent_source_rejects_an_incomplete_or_unbound_contract(fault):
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor

    plan = _plan()
    identity = plan["ontology"]["classes"][0]["identity_rule"]
    local = {
        "datasource_id": 4676, "table_name": "lead",
        "source_key_fields": ["record_id"], "materialize_rows": True,
    }
    identity.update(strategy="multi_table_merge", source_key_mappings=[local])
    plan["sources"].append({"scan_id": "lead_scan", "datasource_id": 4676, "table_name": "lead"})
    if fault != "no_mapping":
        plan["mapping"]["rules"].append(_rule(
            "lead", table="lead", source_field="title", entity="PaperTradeRecord", target_field="name",
        ))
    if fault == "wrong_datasource":
        local["datasource_id"] = 9999
    elif fault == "duplicate":
        identity["source_key_mappings"].append(dict(local))
    elif fault == "incomplete_keys":
        local["source_key_fields"] = []
    with pytest.raises(MappingIRContractError):
        MappingIRExecutor(plan)


def test_logical_row_union_injects_branch_identity_without_intermediate_dataset():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    primary = "fact_paper_trade_record"
    secondary = "lead"
    uid = "objtype_" + "a" * 32
    identity = plan["ontology"]["classes"][0]["identity_rule"]
    identity.update({
        "strategy": "multi_table_merge",
        "primary_source_table": primary,
        "source_key_fields": ["trade_record_id"],
        "source_constants": {"composition_source": "branch-a"},
        "id_expression": (
            f"object_id_v2({{{uid}}},"
            f"{{{primary}.composition_source}},{{{primary}.trade_record_id}})"
        ),
        "source_key_mappings": [{
            "datasource_id": 4676,
            "table_name": secondary,
            "source_key_fields": ["record_id"],
            "source_constants": {"composition_source": "branch-b"},
            "materialize_rows": True,
        }],
    })
    plan["sources"].append({"scan_id": "lead_scan", "datasource_id": 4676, "table_name": secondary})
    plan["mapping"]["rules"].extend([
        _rule("primary_type", table=primary, source_field="trade_record_id", entity="PaperTradeRecord",
              target_field="tradeType", execution_plan=[{"type": "fixed_value", "params": {"value": "A"}}]),
        _rule("lead_name", table=secondary, source_field="title", entity="PaperTradeRecord", target_field="name"),
        _rule("lead_type", table=secondary, source_field="record_id", entity="PaperTradeRecord",
              target_field="tradeType", execution_plan=[{"type": "fixed_value", "params": {"value": "B"}}]),
    ])
    plan["ontology"]["classes"][0]["attributes"].append({
        "attr_key": "tradeType", "field_name": "tradetype", "data_type": "string",
    })

    executor = MappingIRExecutor(plan)
    first = executor.transform_row(
        scan_id="ds-4676-fact", row_index=0,
        row={"trade_record_id": "T-1", "title": "A title"},
    )
    second = executor.transform_row(
        scan_id="lead_scan", row_index=0,
        row={"record_id": "T-1", "title": "B title"},
    )
    assert not first.failures and not second.failures
    assert first.objects[0].object_id != second.objects[0].object_id
    assert first.objects[0].values["tradetype"] == "A"
    assert second.objects[0].values["tradetype"] == "B"
    assert second.objects[0].datasource_id == 4676
    assert second.objects[0].table_name == secondary

def test_logical_join_uses_sync_time_context_rows_without_intermediate_dataset():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["relationships"] = []
    primary = "fact_paper_trade_record"
    secondary = "lead"
    key = "manual-union-v1-PaperTradeRecord-join"
    uid = "objtype_" + "e" * 32
    identity = plan["ontology"]["classes"][0]["identity_rule"]
    identity.update({
        "strategy": "single_table",
        "primary_source_table": primary,
        "source_key_fields": ["trade_record_id"],
        "id_expression": f"object_id_v2({{{uid}}},{{{primary}.trade_record_id}})",
        "composition": {
            "contract": "object-composition-lineage/v1",
            "kind": "join",
            "view_key": key,
            "driver_alias": "c0",
            "sources": [
                {"branch_alias": "c0", "datasource_id": 4676, "table_name": primary},
                {"branch_alias": "c1", "datasource_id": 4676, "table_name": secondary},
            ],
            "joins": [{
                "type": "left", "leftTable": f"4676::{primary}", "leftField": "trade_record_id",
                "rightTable": f"4676::{secondary}", "rightField": "record_id",
            }],
        },
    })
    plan["sources"].append({"scan_id": "lead_scan", "datasource_id": 4676, "table_name": secondary})
    base_rule = _rule("driver_name", table=primary, source_field="trade_record_id", entity="PaperTradeRecord", target_field="name")
    driver_ir = base_rule["mapping_ir"]
    driver_ir["composition"] = {
        "contract": "object-composition-lineage/v1", "kind": "join",
        "composition_key": key, "branch_alias": "c0",
        "source": {"datasource_id": 4676, "table_name": primary, "field_name": "trade_record_id"},
    }
    lead_rule = _rule("lead_code", table=primary, source_field="record_id", entity="PaperTradeRecord", target_field="code")
    lead_ir = lead_rule["mapping_ir"]
    lead_ir["composition"] = {
        "contract": "object-composition-lineage/v1", "kind": "join",
        "composition_key": key, "branch_alias": "c1",
        "source": {"datasource_id": 4676, "table_name": secondary, "field_name": "record_id"},
    }
    plan["mapping"]["rules"].extend([base_rule, lead_rule])
    plan["ontology"]["classes"][0]["attributes"].append({"attr_key": "code", "field_name": "code", "data_type": "string"})

    executor = MappingIRExecutor(plan)
    driver_row = {"trade_record_id": "TR-1", "title": "driver"}
    joined_row = {"record_id": "L-1", "title": "joined"}
    output = executor.transform_row(
        scan_id="ds-4676-fact", row_index=0, row=driver_row,
        relation_contexts={key: [{"c0": driver_row, "c1": joined_row}]},
    )
    assert not output.failures
    assert len(output.objects) == 1
    assert output.objects[0].values["name"] == "TR-1"
    assert output.objects[0].values["code"] == "L-1"
    assert output.objects[0].table_name == primary

    no_match = executor.transform_row(
        scan_id="ds-4676-fact", row_index=1, row={**driver_row, "record_id": "must-not-leak-from-left"},
        relation_contexts={key: []},
    )
    assert not no_match.failures
    assert len(no_match.objects) == 1
    assert no_match.objects[0].object_id == output.objects[0].object_id
    assert no_match.objects[0].values["code"] is None
    specs = executor.relation_context_specs_for_scan("ds-4676-fact")
    assert any(spec["relationship_key"] == key and spec["joins"] for spec in specs)
    projection = {"target_type": "string", "execution_plan": [], "source_fields": ["trade_record_id"]}
    identity["composition"]["joins"][0].update(
        left_projection=projection,
        right_projection={**projection, "source_fields": ["record_id"]},
    )
    projected_specs = MappingIRExecutor(plan).relation_context_specs_for_scan("ds-4676-fact")
    assert projected_specs[0]["joins"][0]["left_projection"] == projection
    identity["composition"]["joins"][0]["type"] = "inner"
    unmatched = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact", row_index=0, row=driver_row,
        relation_contexts={key: [{"c0": driver_row, "c1": {}}]},
    )
    assert not unmatched.objects

def test_narrowed_source_can_materialize_without_rereading_the_primary_table():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    identity = plan["ontology"]["classes"][0]["identity_rule"]
    identity.update(strategy="multi_table_merge", source_key_mappings=[{
        "datasource_id": 4676, "table_name": "lead",
        "source_key_fields": ["record_id"], "materialize_rows": True,
    }])
    plan["ontology"]["relationships"] = []
    plan["sources"] = [{"scan_id": "lead_scan", "datasource_id": 4676, "table_name": "lead"}]
    plan["release_scope"] = {"scope_type": "incremental"}
    plan["mapping"]["rules"].append(_rule(
        "lead", table="lead", source_field="title", entity="PaperTradeRecord", target_field="name",
    ))
    result = MappingIRExecutor(plan).transform_row(
        scan_id="lead_scan", row_index=0, row={"record_id": "L-7", "title": "API lead"},
    )
    assert not result.failures
    assert result.objects[0].object_id == "paper_PaperTradeRecord:L-7"


def _rule(
    rule_id: str,
    *,
    table: str,
    source_field: str,
    entity: str,
    target_field: str,
    target_type: str = "string",
    mapping_type: str = "direct",
    execution_plan: list[dict] | None = None,
) -> dict:
    return {
        "mapping_definition_id": rule_id,
        "mapping_type": mapping_type,
        "status": "ready",
        "mapping_ir": {
            "mapping_definition_id": rule_id,
            "status": "ready",
            "mapping_type": mapping_type,
            "source_refs": [
                {
                    "datasource_id": 4676,
                    "table_name": table,
                    "field_name": source_field,
                }
            ],
            "target_ref": {
                "entity_key": entity,
                "attribute_key": target_field,
                "field_name": target_field.lower(),
                "canonical_type": target_type,
            },
            "execution_plan": list(execution_plan or []),
            "conditions": [],
            "error_policy": {"on_failure": "quarantine"},
        },
    }


def _plan() -> dict:
    fact_table = "fact_paper_trade_record"
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 956255,
        "ontology": {
            "publish_namespace": "paper",
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {
                    "class_name": "PaperTradeRecord",
                    "attributes": [],
                    "source_refs": [{"datasource_id": 4676, "table_name": fact_table}],
                    "identity_rule": {
                        "primary_source_table": fact_table,
                        "source_key_fields": ["trade_record_id"],
                        "id_expression": "{namespace}_PaperTradeRecord:{fact_paper_trade_record.trade_record_id}",
                        "strategy": "single_table",
                    },
                },
                {
                    "class_name": "Counterparty",
                    "source_refs": [{"datasource_id": 4676, "table_name": "dim_counterparty"}],
                    "identity_rule": {
                        "primary_source_table": "dim_counterparty",
                        "source_key_fields": ["counterparty_id"],
                        "id_expression": "{namespace}_Counterparty:{dim_counterparty.counterparty_id}",
                        "strategy": "single_table",
                    },
                },
            ],
            "relationships": [
                {
                    "relationship_key": "paper_trade_record_involves_counterparty",
                    "edge_name": "involves",
                    "from_class": "PaperTradeRecord",
                    "to_class": "Counterparty",
                    "materialization_mode": "source_backed",
                    "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("paper_trade_record_involves_counterparty"),
                    "relationship_rule": {
                        "join_condition": (
                            "fact_paper_trade_record.counterparty_id = "
                            "dim_counterparty.counterparty_id"
                        ),
                        "from_id_expression": (
                            "{namespace}_PaperTradeRecord:"
                            "{fact_paper_trade_record.trade_record_id}"
                        ),
                        "to_id_expression": (
                            "{namespace}_Counterparty:{dim_counterparty.counterparty_id}"
                        ),
                        "materialization_driver": {
                            "side": "from",
                            "table": fact_table,
                        },
                        "null_handling": "skip",
                        "orphan_handling": "retain",
                    },
                }
            ],
        },
        "mapping": {
            "contract": "mapping-ir-bundle/v1",
            "rules": [
                _rule(
                    "map_id",
                    table=fact_table,
                    source_field="trade_record_id",
                    entity="PaperTradeRecord",
                    target_field="tradeRecordId",
                ),
                _rule(
                    "map_price",
                    table=fact_table,
                    source_field="price",
                    entity="PaperTradeRecord",
                    target_field="price",
                    target_type="decimal",
                    mapping_type="type_cast",
                    execution_plan=[{
                        "type": "type_cast",
                        "params": {"target_type": "decimal"},
                    }],
                ),
                _rule(
                    "map_trade_date",
                    table=fact_table,
                    source_field="trade_date",
                    entity="PaperTradeRecord",
                    target_field="tradeDate",
                    mapping_type="date_format",
                    execution_plan=[{
                        "type": "date_format",
                        "params": {
                            "input_format": "yyyy-MM-dd",
                            "output_format": "yyyy-MM-dd",
                        },
                    }],
                ),
                _rule(
                    "map_counterparty_name",
                    table="dim_counterparty",
                    source_field="cp",
                    entity="Counterparty",
                    target_field="cp",
                ),
            ],
        },
        "sources": [
            {
                "scan_id": "ds-4676-fact",
                "datasource_id": 4676,
                "table_name": fact_table,
            },
            {
                "scan_id": "ds-4676-counterparty",
                "datasource_id": 4676,
                "table_name": "dim_counterparty",
            },
        ],
        "quality_policy": {},
    }


def test_executor_applies_real_mapping_ir_and_emits_driver_relation():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )

    assert output.failures == []
    assert len(output.objects) == 1
    assert output.objects[0].class_name == "PaperTradeRecord"
    assert output.objects[0].object_id == "paper_PaperTradeRecord:TR-12"
    assert output.objects[0].values == {
        "traderecordid": "TR-12",
        "price": Decimal("1234.50"),
        "tradedate": "2026-07-30",
    }
    assert len(output.relations) == 1
    assert output.relations[0].relationship_key == "paper_trade_record_involves_counterparty"
    assert output.relations[0].from_id == "paper_PaperTradeRecord:TR-12"
    assert output.relations[0].to_id == "paper_Counterparty:CP-7"


def test_executor_preserves_deleted_row_state_on_objects_and_relations():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
        row_state="deleted",
    )

    assert output.row_state == "deleted"
    assert output.objects[0].row_state == "deleted"
    assert output.relations[0].row_state == "deleted"


def test_executor_renders_datasource_identity_token_for_objects_and_relations():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = (
        "{datasource_4676}_PaperTradeRecord:"
        "{fact_paper_trade_record.trade_record_id}"
    )
    relation_rule = plan["ontology"]["relationships"][0]["relationship_rule"]
    relation_rule["from_id_expression"] = (
        "{datasource_4676}_PaperTradeRecord:"
        "{fact_paper_trade_record.trade_record_id}"
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )

    assert output.failures == []
    assert output.objects[0].object_id == "datasource_4676_PaperTradeRecord:TR-12"
    assert output.relations[0].from_id == "datasource_4676_PaperTradeRecord:TR-12"
    assert output.relations[0].to_id == "paper_Counterparty:CP-7"


def test_executor_records_unresolved_identity_expression_instead_of_dropping_object():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = (
        "{unknown_prefix}_PaperTradeRecord:"
        "{fact_paper_trade_record.trade_record_id}"
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )

    assert output.objects == []
    assert output.failures[0].code == "identity_expression_unresolved"
    assert output.failures[0].row_index == 12
    assert output.failures[0].details == {
        "class_name": "PaperTradeRecord",
        "id_expression": (
            "{unknown_prefix}_PaperTradeRecord:"
            "{fact_paper_trade_record.trade_record_id}"
        ),
        "unknown_tokens": ["unknown_prefix"],
    }


def test_executor_records_cross_table_identity_expression_instead_of_silent_zero_rows():
    """跨表身份（多表合一引用扩展表键）必须报配置类失败，不允许静默 0 行。

    真机证据：模型库 27 个 `multi_table_merge` 对象里有 3 个（项目 105）的身份表达式
    引用了第二张表（如 `hash_v1({Contract}:{table_58e77282.f},{table_155bf0cd.f})`）。
    执行层一次只渲染当前行 → 渲染失败 → 过去是"这一行什么都不产出"且**不留任何记录**，
    run 仍显示 completed、写入 0 行。该失败码不在 SKIPPABLE_ROW_FAILURE_CODES 里，
    因此会按「配置问题」阻断整批（口径见 orchestrator.py:1140-1180）。
    """

    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = (
        "hash_v1({fact_paper_trade_record.trade_record_id},"
        "{dim_counterparty.counterparty_id})"
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )

    assert output.objects == []
    failure = output.failures[0]
    assert failure.code == "identity_expression_out_of_row_context"
    assert failure.row_index == 12
    assert failure.details["out_of_row_context_tokens"] == [
        "dim_counterparty.counterparty_id"
    ]
    assert failure.details["row_context_tables"] == ["fact_paper_trade_record"]


def test_executor_reads_identity_rule_nested_in_source_refs():
    """发布侧接受 source_refs[].identity_rule，执行侧不能只读顶层身份规则。"""

    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    class_item = plan["ontology"]["classes"][0]
    nested_rule = class_item.pop("identity_rule")
    class_item["source_refs"][0]["identity_rule"] = nested_rule

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )

    assert output.failures == []
    assert output.objects[0].class_name == "PaperTradeRecord"
    assert output.objects[0].object_id == "paper_PaperTradeRecord:TR-12"


def test_executor_identity_failure_code_is_not_skippable():
    """失败码不能在"可跳过"白名单里：跳过等于整类静默丢对象。"""

    from app.pipeline.orchestrator import SKIPPABLE_ROW_FAILURE_CODES

    assert "identity_expression_out_of_row_context" not in SKIPPABLE_ROW_FAILURE_CODES
    assert "identity_expression_unresolved" not in SKIPPABLE_ROW_FAILURE_CODES


def test_executor_renders_legacy_entity_key_prefix_alias_for_object_and_relation():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = (
        "{PaperTradeRecord}:{fact_paper_trade_record.trade_record_id}"
    )
    plan["ontology"]["classes"][1]["identity_rule"]["id_expression"] = (
        "{Counterparty}:{dim_counterparty.counterparty_id}"
    )
    plan["ontology"]["relationships"][0]["relationship_rule"]["from_id_expression"] = (
        "{PaperTradeRecord}:{fact_paper_trade_record.trade_record_id}"
    )
    plan["ontology"]["relationships"][0]["relationship_rule"]["to_id_expression"] = (
        "{Counterparty}:{dim_counterparty.counterparty_id}"
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=0,
        row={"trade_record_id": "T-100", "counterparty_id": "C-100"},
    )

    assert {item.object_id for item in output.objects} == {"PaperTradeRecord:T-100"}
    assert output.relations[0].from_id == "PaperTradeRecord:T-100"
    assert output.relations[0].to_id == "Counterparty:C-100"


def test_executor_emits_relation_from_batched_multi_hop_context():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    relation = plan["ontology"]["relationships"][0]
    relation["relationship_rule"]["join_condition"] = [
        {
            "from_table": "fact_paper_trade_record",
            "from_field": "counterparty_ref",
            "to_table": "counterparty_bridge",
            "to_field": "counterparty_ref",
        },
        {
            "from_table": "counterparty_bridge",
            "from_field": "counterparty_id",
            "to_table": "dim_counterparty",
            "to_field": "counterparty_id",
        },
    ]
    plan["sources"].append({
        "scan_id": "ds-4676-bridge",
        "datasource_id": 4676,
        "table_name": "counterparty_bridge",
    })

    executor = MappingIRExecutor(plan)
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_ref": "REF-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
        relation_contexts={
            "paper_trade_record_involves_counterparty": [{
                "fact_paper_trade_record": {
                    "counterparty_ref": "REF-7",
                },
                "counterparty_bridge": {
                    "counterparty_ref": "REF-7",
                    "counterparty_id": "CP-7",
                },
                "dim_counterparty": {"counterparty_id": "CP-7"},
            }],
        },
    )

    assert output.failures == []
    assert len(output.relations) == 1
    assert output.relations[0].from_id == "paper_PaperTradeRecord:TR-12"
    assert output.relations[0].to_id == "paper_Counterparty:CP-7"


def test_executor_requests_batched_context_when_external_identity_uses_non_join_field():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    relation = plan["ontology"]["relationships"][0]
    relation["cardinality"] = "one_to_many"
    relation["materialization_status"] = "validated"
    relation["relationship_rule"]["join_condition"] = (
        "fact_paper_trade_record.counterparty_id = dim_counterparty.lookup_id"
    )
    relation["relationship_rule"]["to_id_expression"] = (
        "{namespace}_Counterparty:{dim_counterparty.counterparty_id}"
    )

    executor = MappingIRExecutor(plan)

    specs = executor.relation_context_specs_for_scan("ds-4676-fact")
    assert len(specs) == 1
    assert specs[0]["relationship_key"] == "paper_trade_record_involves_counterparty"
    assert specs[0]["driver_table"] == "fact_paper_trade_record"
    assert specs[0]["driver_side"] == "from"
    assert specs[0]["cardinality"] == "one_to_many"

    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "LOOKUP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
        relation_contexts={
            "paper_trade_record_involves_counterparty": [{
                "fact_paper_trade_record": {
                    "trade_record_id": "TR-12",
                    "counterparty_id": "LOOKUP-7",
                },
                "dim_counterparty": {
                    "lookup_id": "LOOKUP-7",
                    "counterparty_id": "CP-7",
                },
            }],
        },
    )

    assert output.failures == []
    assert len(output.relations) == 1
    assert output.relations[0].from_id == "paper_PaperTradeRecord:TR-12"
    assert output.relations[0].to_id == "paper_Counterparty:CP-7"


def test_executor_resolves_entity_join_aliases_to_same_physical_table():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    fact_table = "fact_paper_trade_record"
    counterparty = plan["ontology"]["classes"][1]
    counterparty["source_refs"] = [
        {"datasource_id": 4676, "table_name": fact_table}
    ]
    counterparty["identity_rule"] = {
        "primary_source_table": fact_table,
        "source_key_fields": ["counterparty_id"],
        "id_expression": (
            "{namespace}_Counterparty:"
            "{fact_paper_trade_record.counterparty_id}"
        ),
        "strategy": "single_table",
    }
    plan["mapping"]["rules"][3]["mapping_ir"]["source_refs"][0].update(
        table_name=fact_table,
        field_name="counterparty_id",
    )
    plan["sources"] = [plan["sources"][0]]
    relation_rule = plan["ontology"]["relationships"][0]["relationship_rule"]
    relation_rule["join_condition"] = (
        "PaperTradeRecord.counterparty_id = Counterparty.counterparty_id"
    )
    relation_rule["to_id_expression"] = (
        "{namespace}_Counterparty:{fact_paper_trade_record.counterparty_id}"
    )

    executor = MappingIRExecutor(plan)

    assert executor.relation_context_specs_for_scan("ds-4676-fact") == ()
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )
    assert {item.class_name for item in output.objects} == {
        "PaperTradeRecord",
        "Counterparty",
    }
    assert len(output.relations) == 1
    assert output.relations[0].from_id == "paper_PaperTradeRecord:TR-12"
    assert output.relations[0].to_id == "paper_Counterparty:CP-7"


def test_executor_renders_plain_qualified_identity_field_references():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = (
        f"{fact_table}.trade_record_id"
    )
    relation_rule = plan["ontology"]["relationships"][0]["relationship_rule"]
    relation_rule["from_id_expression"] = f"{fact_table}.trade_record_id"
    relation_rule["to_id_expression"] = f"{fact_table}.counterparty_id"

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={
            "trade_record_id": "TR-12",
            "counterparty_id": "CP-7",
            "price": "1,234.50",
            "trade_date": "2026-07-30",
        },
    )

    assert output.objects[0].object_id == "TR-12"
    assert output.relations[0].from_id == "TR-12"


def test_executor_records_blank_join_quality_without_silent_failure():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=13,
        row={
            "trade_record_id": "TR-13",
            "counterparty_id": None,
            "price": "1",
            "trade_date": "2026-07-30",
        },
    )

    assert output.relations == []
    assert len(output.relation_quality) == 1
    fact = output.relation_quality[0]
    assert fact.relationship_key == "paper_trade_record_involves_counterparty"
    assert fact.driver_row_count == 1
    assert fact.blank_join_count == 1
    assert fact.unmatched_join_count == 0
    assert fact.endpoint_id_failure_count == 0
    assert fact.materialized_relation_count == 0


def test_executor_excludes_rows_outside_literal_relationship_scope():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["relationships"][0]["relationship_rule"]["join_condition"] = (
        "fact_paper_trade_record.counterparty_id = dim_counterparty.counterparty_id "
        "AND fact_paper_trade_record.record_type = 'TRADE'"
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=13,
        row={
            "trade_record_id": "TR-13",
            "counterparty_id": "CP-13",
            "record_type": "REFUND",
            "price": "1",
            "trade_date": "2026-07-30",
        },
    )

    assert output.relations == []
    assert output.relation_quality == []


def test_executor_records_unmatched_external_context_instead_of_dropping_driver_row():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    relation = plan["ontology"]["relationships"][0]
    relation["relationship_rule"]["join_condition"] = [
        {
            "from_table": "fact_paper_trade_record",
            "from_field": "counterparty_ref",
            "to_table": "counterparty_bridge",
            "to_field": "counterparty_ref",
        },
        {
            "from_table": "counterparty_bridge",
            "from_field": "counterparty_id",
            "to_table": "dim_counterparty",
            "to_field": "counterparty_id",
        },
    ]
    plan["sources"].append({
        "scan_id": "ds-4676-bridge",
        "datasource_id": 4676,
        "table_name": "counterparty_bridge",
    })

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=14,
        row={
            "trade_record_id": "TR-14",
            "counterparty_ref": "REF-MISSING",
            "price": "1",
            "trade_date": "2026-07-30",
        },
        relation_contexts={},
    )

    assert output.relations == []
    assert len(output.relation_quality) == 1
    fact = output.relation_quality[0]
    assert fact.blank_join_count == 0
    assert fact.unmatched_join_count == 1
    assert fact.materialized_relation_count == 0


def test_executor_records_endpoint_id_failure_and_successful_relation_counts():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["relationships"][0]["relationship_rule"]["to_id_expression"] = (
        "{namespace}_Counterparty:{dim_counterparty.missing_id}"
    )
    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=15,
        row={
            "trade_record_id": "TR-15",
            "counterparty_id": "CP-15",
            "price": "1",
            "trade_date": "2026-07-30",
        },
        relation_contexts={
            "paper_trade_record_involves_counterparty": [{
                "fact_paper_trade_record": {
                    "trade_record_id": "TR-15",
                    "counterparty_id": "CP-15",
                },
                "dim_counterparty": {
                    "counterparty_id": "CP-15",
                    "missing_id": None,
                },
            }],
        },
    )

    assert output.relations == []
    fact = output.relation_quality[0]
    assert fact.blank_join_count == 0
    assert fact.unmatched_join_count == 0
    assert fact.endpoint_id_failure_count == 1
    assert fact.materialized_relation_count == 0


def test_executor_renders_versioned_hash_identity_from_composite_fields():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["classes"].append({
        "class_name": "StatusHistory",
        "identity_rule": {
            "primary_source_table": "af_status_history",
            "source_key_fields": ["entity_type", "entity_id", "created_at"],
            "id_expression": (
                "{namespace}_StatusHistory:"
                "hash_v1(af_status_history.entity_type,"
                "af_status_history.entity_id,af_status_history.created_at)"
            ),
        },
    })
    plan["sources"].append({
        "scan_id": "ds-4676-status",
        "datasource_id": 4676,
        "table_name": "af_status_history",
    })

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-status",
        row_index=1,
        row={
            "entity_type": "SERVICE",
            "entity_id": 3000001,
            "created_at": "2026-04-01 08:00:00",
        },
    )

    assert output.failures == []
    assert [item.object_id for item in output.objects] == [
        "paper_StatusHistory:843d9fe55966bd56227d498c076996fe"
    ]


@pytest.mark.parametrize("direct", [False, True])
def test_new_plan_wall_clock_millis_and_legacy_precision(direct):
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    rule = next(item for item in plan["mapping"]["rules"] if item["mapping_definition_id"] == "map_trade_date")
    ir = rule["mapping_ir"]
    ir["target_ref"]["canonical_type"] = "timestamp"
    ir["execution_plan"] = [] if direct else [{"type": "date_format", "params": {}}]
    row = {"trade_record_id": "TR-20", "price": "8", "trade_date": "2026-07-31 12:30:00.123789+08:00"}

    def run():
        output = MappingIRExecutor(plan).transform_row(scan_id="ds-4676-fact", row_index=0, row=row)
        assert not output.failures
        return output.objects[0].values["tradedate"]

    assert run() == row["trade_date"]
    plan["ontology"]["temporal_output_contract"] = "wall-clock-millis/v1"
    assert run() == "2026-07-31 12:30:00.123"


@pytest.mark.parametrize(
    ("raw_value", "target_type", "expected"),
    [
        ("2026-07-31 12:30:00.123", "datetime", "2026-07-31 12:30:00.123"),
        ("2026-07-31T12:30:00.123+08:00", "datetime", "2026-07-31 12:30:00.123+08:00"),
        ("2026-07-31 12:30:00.123", "date", "2026-07-31"),
    ],
)
def test_executor_date_format_preserves_timestamp_precision_and_target_type(
    raw_value,
    target_type,
    expected,
):
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    date_rule = next(
        item
        for item in plan["mapping"]["rules"]
        if item["mapping_definition_id"] == "map_trade_date"
    )
    date_rule["mapping_ir"]["target_ref"]["canonical_type"] = target_type
    date_rule["mapping_ir"]["execution_plan"][0]["params"] = {}

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=20,
        row={
            "trade_record_id": "TR-20",
            "counterparty_id": None,
            "price": "8",
            "trade_date": raw_value,
        },
    )

    assert output.failures == []
    assert output.objects[0].values["tradedate"] == expected


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ('"1,234.50"', Decimal("1234.50")),
        ("12.5%", Decimal("12.5")),
    ],
)
def test_executor_type_cast_matches_profiled_numeric_text_formats(raw_value, expected):
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    price_rule = next(rule for rule in plan['mapping']['rules'] if rule['mapping_definition_id'] == 'map_price')
    price_rule['validation_summary'] = {'status': 'not_run'}
    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=21,
        row={
            "trade_record_id": "TR-21",
            "counterparty_id": None,
            "price": raw_value,
            "trade_date": "2026-07-31",
        },
    )

    assert output.failures == []
    assert output.objects[0].values["price"] == expected


def test_executor_type_cast_supports_date_target_used_by_compiled_mapping_rules():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    date_rule = next(
        item
        for item in plan["mapping"]["rules"]
        if item["mapping_definition_id"] == "map_trade_date"
    )
    date_rule["mapping_type"] = "type_cast"
    date_rule["mapping_ir"]["mapping_type"] = "type_cast"
    date_rule["mapping_ir"]["target_ref"]["canonical_type"] = "date"
    date_rule["mapping_ir"]["execution_plan"] = [
        {"type": "type_cast", "params": {"target_type": "date"}}
    ]

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=22,
        row={
            "trade_record_id": "TR-22",
            "counterparty_id": None,
            "price": "8",
            "trade_date": "2026/07/31",
        },
    )

    assert output.failures == []
    assert output.objects[0].values["tradedate"] == "2026-07-31"


@pytest.mark.parametrize("raw_value", [1_704_067_200, 1_704_067_200_000, 1_704_067_200_000_000])
def test_executor_date_format_converts_unix_epoch_units(raw_value):
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    date_rule = next(
        item
        for item in plan["mapping"]["rules"]
        if item["mapping_definition_id"] == "map_trade_date"
    )
    date_rule["mapping_ir"]["target_ref"]["canonical_type"] = "timestamp"
    date_rule["mapping_ir"]["execution_plan"][0]["params"] = {}

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=22,
        row={
            "trade_record_id": "TR-22",
            "counterparty_id": None,
            "price": "8",
            "trade_date": raw_value,
        },
    )

    assert output.failures == []
    assert output.objects[0].values["tradedate"] == "2024-01-01 00:00:00+00:00"


def test_executor_date_format_converts_excel_serial_numbers():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    date_rule = next(
        item
        for item in plan["mapping"]["rules"]
        if item["mapping_definition_id"] == "map_trade_date"
    )
    date_rule["mapping_ir"]["target_ref"]["canonical_type"] = "timestamp"
    date_rule["mapping_ir"]["execution_plan"][0]["params"] = {
        "source_format": "excel_serial",
    }

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=24,
        row={
            "trade_record_id": "TR-24",
            "counterparty_id": None,
            "price": "8",
            "trade_date": 46023.375,
        },
    )

    assert output.failures == []
    assert output.objects[0].values["tradedate"] == "2026-01-01 09:00:00"


def test_executor_rejects_final_value_that_does_not_match_numeric_target():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    price_rule = next(
        item
        for item in plan["mapping"]["rules"]
        if item["mapping_definition_id"] == "map_price"
    )
    price_rule["mapping_type"] = "null_normalize"
    price_rule["mapping_ir"]["mapping_type"] = "null_normalize"
    price_rule["mapping_ir"]["execution_plan"] = [{
        "type": "null_normalize",
        "params": {"null_values": ["N/A", "-"]},
    }]

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=23,
        row={
            "trade_record_id": "TR-23",
            "counterparty_id": None,
            "price": "128.50",
            "trade_date": "2026-07-31",
        },
    )

    assert output.objects == []
    assert len(output.failures) == 1
    assert output.failures[0].code == "mapping_conversion_error"
    assert "目标类型 decimal" in output.failures[0].message
    assert "第 24 行" in output.failures[0].message
    assert output.failures[0].table_name in output.failures[0].message
    assert "price" in output.failures[0].message
    assert output.failures[0].field_name == "price"
    assert output.failures[0].target_field == "price"
    assert output.failures[0].sample_value == "128.50"
    assert output.failures[0].target_type == "decimal"


def test_executor_splits_two_business_objects_from_one_wide_row():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["ontology"]["classes"].append({
        "class_name": "TradeInstrument",
        "source_refs": [{"datasource_id": 4676, "table_name": fact_table}],
        "identity_rule": {
            "primary_source_table": fact_table,
            "source_key_fields": ["instrument_id"],
            "id_expression": "{namespace}_TradeInstrument:{fact_paper_trade_record.instrument_id}",
            "strategy": "single_table",
        },
    })
    plan["mapping"]["rules"].append(
        _rule(
            "map_instrument",
            table=fact_table,
            source_field="instrument_id",
            entity="TradeInstrument",
            target_field="instrumentId",
        )
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=13,
        row={
            "trade_record_id": "TR-13",
            "instrument_id": "INS-3",
            "counterparty_id": None,
            "price": "5",
            "trade_date": "2026-07-30",
        },
    )

    assert {item.class_name for item in output.objects} == {
        "PaperTradeRecord",
        "TradeInstrument",
    }
    assert {item.object_id for item in output.objects} == {
        "paper_PaperTradeRecord:TR-13",
        "paper_TradeInstrument:INS-3",
    }
    assert output.relations == []


def test_executor_quarantines_conversion_failure_without_partial_object():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=14,
        row={
            "trade_record_id": "TR-14",
            "counterparty_id": "CP-8",
            "price": "not-a-number",
            "trade_date": "2026-07-30",
        },
    )

    assert output.objects == []
    assert output.relations == []
    assert len(output.failures) == 1
    assert output.failures[0].code == "mapping_conversion_error"
    assert output.failures[0].mapping_definition_id == "map_price"
    assert output.failures[0].row_index == 14


@pytest.mark.parametrize(
    "error_action",
    ["mark_pending_review", "null", "keep_original", "default", "record_and_continue"],
)
def test_executor_rejects_silent_or_approval_error_policies(error_action):
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor

    plan = _plan()
    price_rule = next(
        item
        for item in plan["mapping"]["rules"]
        if item["mapping_definition_id"] == "map_price"
    )
    price_rule["mapping_ir"]["error_policy"] = {"on_failure": error_action}

    with pytest.raises(MappingIRContractError, match="错误策略"):
        MappingIRExecutor(plan)


@pytest.mark.parametrize(
    ("value", "target_type"),
    [(Decimal("1.6"), "decimal"), (2, "integer"), (True, "boolean")],
)
def test_executor_null_normalize_preserves_non_string_value_types(value, target_type):
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_normalized_value",
            table="fact_paper_trade_record",
            source_field="normalized_value",
            entity="PaperTradeRecord",
            target_field="normalizedValue",
            target_type=target_type,
            mapping_type="null_normalize",
            execution_plan=[{
                "type": "null_normalize",
                "params": {"null_values": ["N/A", "-"]},
            }],
        )
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=16,
        row={
            "trade_record_id": "TR-16",
            "counterparty_id": None,
            "price": "5",
            "trade_date": "2026-07-30",
            "normalized_value": value,
        },
    )

    actual = output.objects[0].values["normalizedvalue"]
    assert actual == value
    assert type(actual) is type(value)


def test_executor_accepts_file_boolean_wire_values_on_direct_mapping():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_active",
            table="fact_paper_trade_record",
            source_field="active",
            entity="PaperTradeRecord",
            target_field="active",
            target_type="boolean",
            mapping_type="direct",
            execution_plan=[],
        )
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=17,
        row={
            "trade_record_id": "TR-17",
            "counterparty_id": "CP-7",
            "price": "5",
            "trade_date": "2026-07-30",
            "active": "是",
        },
    )

    assert output.failures == []
    assert output.objects[0].values["active"] is True


def test_executor_normalizes_literal_null_for_direct_numeric_mapping():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_nullable_decimal",
            table="fact_paper_trade_record",
            source_field="nullable_decimal",
            entity="PaperTradeRecord",
            target_field="nullableDecimal",
            target_type="decimal",
            mapping_type="direct",
            execution_plan=[],
        )
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=18,
        row={
            "trade_record_id": "TR-18",
            "counterparty_id": "CP-7",
            "price": "5",
            "trade_date": "2026-07-30",
            "nullable_decimal": "NULL",
        },
    )

    assert output.failures == []
    assert output.objects[0].values["nullabledecimal"] is None


def test_executor_preserves_literal_null_for_direct_string_mapping():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_text_value",
            table="fact_paper_trade_record",
            source_field="text_value",
            entity="PaperTradeRecord",
            target_field="textValue",
            target_type="string",
            mapping_type="direct",
            execution_plan=[],
        )
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=19,
        row={
            "trade_record_id": "TR-19",
            "counterparty_id": "CP-7",
            "price": "5",
            "trade_date": "2026-07-30",
            "text_value": "NULL",
        },
    )

    assert output.failures == []
    assert output.objects[0].values["textvalue"] == "NULL"


def test_executor_rejects_unknown_mapping_ir_opcode():
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [
        {"type": "guess_from_context", "params": {}}
    ]

    with pytest.raises(MappingIRContractError, match="guess_from_context"):
        MappingIRExecutor(plan)


def test_executor_runs_every_deterministic_rule_canvas_opcode():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["mapping"]["rules"].extend([
        _rule(
            "map_status",
            table=fact_table,
            source_field="raw_status",
            entity="PaperTradeRecord",
            target_field="statusLabel",
            execution_plan=[
                {"type": "clean", "params": {"trim": True, "collapse_spaces": True}},
                {"type": "split", "params": {"separator": "|", "index": 0}},
                {"type": "enum_map", "params": {
                    "mapping": {"已支付": "PAID"},
                    "default": "UNKNOWN",
                }},
                {"type": "lookup_map", "params": {
                    "lookup": {"PAID": "已付款状态"},
                    "default": "未知状态",
                }},
                {"type": "regex_extract", "params": {
                    "pattern": "^(.*状态)$",
                    "group": 1,
                }},
            ],
        ),
        _rule(
            "map_region",
            table=fact_table,
            source_field="province",
            entity="PaperTradeRecord",
            target_field="region",
            execution_plan=[{"type": "concat", "params": {
                "fields": [
                    {"tableName": fact_table, "fieldName": "province"},
                    {"tableName": fact_table, "fieldName": "city"},
                ],
                "separator": "-",
            }}],
        ),
        _rule(
            "map_preferred_amount",
            table=fact_table,
            source_field="amount",
            entity="PaperTradeRecord",
            target_field="preferredAmount",
            target_type="decimal",
            execution_plan=[
                {"type": "coalesce", "params": {
                    "fields": ["missing_amount", "amount"],
                }},
                {"type": "type_cast", "params": {"target_type": "decimal"}},
            ],
        ),
        _rule(
            "map_total",
            table=fact_table,
            source_field="amount",
            entity="PaperTradeRecord",
            target_field="totalAmount",
            target_type="decimal",
            execution_plan=[{"type": "expression", "params": {
                "expression": "amount + tax",
                "variables": {
                    "amount": f"{fact_table}.amount",
                    "tax": f"{fact_table}.tax",
                },
            }}],
        ),
    ])

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=15,
        row={
            "trade_record_id": "TR-15",
            "counterparty_id": "CP-9",
            "price": "8",
            "trade_date": "2026-07-30",
            "raw_status": "  已支付|2026/07/30  ",
            "province": "四川",
            "city": "成都",
            "amount": "100.50",
            "tax": "6.25",
        },
    )

    assert output.failures == []
    assert output.objects[0].values | {} == {
        "traderecordid": "TR-15",
        "price": Decimal("8"),
        "tradedate": "2026-07-30",
        "statuslabel": "已付款状态",
        "region": "四川-成都",
        "preferredamount": Decimal("100.50"),
        "totalamount": 106.75,
    }


def test_executor_runs_llm_structuring_group_once_and_maps_each_target_field():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].extend([
        _rule(
            "map_dialogue_intent",
            table="fact_paper_trade_record",
            source_field="dialogue",
            entity="PaperTradeRecord",
            target_field="intent_type",
            mapping_type="llm_structuring",
            execution_plan=[{
                "type": "llm_structuring",
                "node_key": "intent",
                "input_refs": [{"table": "fact_paper_trade_record", "field": "dialogue"}],
                "output_contract": {
                    "target_class": "PaperTradeRecord",
                    "fields": [{"attribute": "intentType", "type": "string", "required": True}],
                },
                "validation_policy": {"sample_required": True},
            }],
        ),
        _rule(
            "map_dialogue_sentiment",
            table="fact_paper_trade_record",
            source_field="dialogue",
            entity="PaperTradeRecord",
            target_field="customer_sentiment",
            mapping_type="llm_structuring",
            execution_plan=[{
                "type": "llm_structuring",
                "node_key": "sentiment",
                "input_refs": [{"table": "fact_paper_trade_record", "field": "dialogue"}],
                "output_contract": {
                    "target_class": "PaperTradeRecord",
                    "fields": [{"attribute": "customerSentiment", "type": "string", "required": True}],
                },
                "validation_policy": {"sample_required": True},
            }],
        ),
    ])

    class FakeRunner:
        def __init__(self):
            self.calls = 0

        async def run(self, **kwargs):
            self.calls += 1
            return {
                "values": {"intentType": "退货退款", "customerSentiment": "不满"},
                "generated": {
                    "value": {"intentType": "退货退款", "customerSentiment": "不满"},
                    "evidence": {"intentType": "退货", "customerSentiment": "不满"},
                },
            }

    runner = FakeRunner()
    output = asyncio.run(
        MappingIRExecutor(plan, llm_runner=runner).transform_row_async(
            scan_id="ds-4676-fact",
            row_index=16,
            row={
                "trade_record_id": "TR-16",
                "counterparty_id": "CP-9",
                "price": "8",
                "trade_date": "2026-07-30",
                "dialogue": "客户要求退货并表达不满",
            },
        )
    )

    assert runner.calls == 1
    assert output.failures == []
    assert output.objects[0].values["intent_type"] == "退货退款"
    assert output.objects[0].values["customer_sentiment"] == "不满"


def _llm_compound_rule(suffix, *, target_field="intent", target_type="integer"):
    table = "fact_paper_trade_record"
    return _rule(
        f"map_{target_field}", table=table, source_field="dialogue", entity="PaperTradeRecord",
        target_field=target_field, target_type=target_type, mapping_type="compound",
        execution_plan=[{
            "type": "llm_structuring", "params": {},
            "input_refs": [{"datasource_id": 4676, "table": table, "field": "dialogue"}],
            "output_contract": {"target_class": "PaperTradeRecord", "fields": [
                {"attribute": target_field, "type": "string", "required": True, "enum_values": ["A", "B"]},
            ]},
        }, *suffix],
    )


def test_preflight_estimates_grouped_model_calls_from_frozen_selected_rows():
    from app.publication.work_estimate import estimate_mapping_work

    plan = _plan()
    plan["mapping"]["rules"].extend([
        _llm_compound_rule([{"type": "enum_map", "params": {"mapping": {"A": "high", "B": "low"}}}],
                           target_field=attribute, target_type="string")
        for attribute in ("intent", "action")
    ])
    for source in plan["sources"]:
        source["row_count"] = 120
        source["prepared_extraction"] = {"data_revision_id": 9}
    scope = {"available": True, "effective_selected_classes": ["PaperTradeRecord"],
             "class_row_limits": {"PaperTradeRecord": 17}}
    estimate = estimate_mapping_work(plan, scope, {}, include_related=False)
    assert estimate["status"] == "estimated", estimate
    assert estimate["estimated_cold_model_calls"] == 17
    assert estimate["model_group_count"] == 1
    assert estimate["prepared_result_versions"] == 0 and estimate["prepared_results_without_fingerprint"] > 0
    assert "PaperTradeRecord" in {name for scan in estimate["scans"] for name in scan["object_names"]}
    assert estimate["estimated_warm_model_calls"] == 0
    delta = estimate_mapping_work(plan, scope, {}, incremental=True, include_related=False)
    assert delta["estimated_cold_model_calls"] is None
    assert delta["estimated_source_rows"] is None


def test_executor_postprocesses_each_llm_binding_after_one_shared_call():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].extend([
        _llm_compound_rule([{"type": "enum_map", "params": {"mapping": {"A": 1}}}]),
        _llm_compound_rule([{"type": "enum_map", "params": {"mapping": {"A": "紧急"}}}],
                           target_field="priority", target_type="string"),
    ])
    observed = []

    class Runner:
        async def run(self, **kwargs):
            step = kwargs["group"].execution_step
            observed.append(step)
            fields = step["output_contract"]["fields"]
            assert all(field["type"] == "string" and field["enum_values"] == ["A", "B"] for field in fields)
            return {"values": {field["attribute"]: "A" for field in fields}}

    result = asyncio.run(MappingIRExecutor(plan, llm_runner=Runner()).transform_row_async(
        scan_id="ds-4676-fact", row_index=1, row={"trade_record_id": "TR-1", "dialogue": "故障 A"},
    ))
    assert len(observed) == 1
    assert result.failures == []
    assert result.objects[0].values["intent"] == 1
    assert result.objects[0].values["priority"] == "紧急"


@pytest.mark.parametrize("empty_input", [True, False])
def test_executor_llm_suffix_respects_empty_input_and_checks_final_target(empty_input):
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(_llm_compound_rule([
        {"type": "enum_map", "node_key": "normalize", "params": {"mapping": {"A": "bad"}, "default": "wrong"}},
    ]))

    class Runner:
        async def run(self, **kwargs):
            if empty_input:
                return {"values": {}, "validation": {"status": "skipped", "reason": "empty_input"}}
            return {"values": {"intent": "A"}}

    result = asyncio.run(MappingIRExecutor(plan, llm_runner=Runner()).transform_row_async(
        scan_id="ds-4676-fact", row_index=1,
        row={"trade_record_id": "TR-1", "dialogue": "" if empty_input else "故障 A"},
    ))
    if empty_input:
        assert result.failures == []
        assert "intent" not in result.objects[0].values
    else:
        assert result.objects == []
        failure, = result.failures
        assert (failure.code, failure.mapping_definition_id) == ("mapping_conversion_error", "map_intent")
        assert failure.details["node_key"] == "normalize"


@pytest.mark.parametrize("fault", ["order", "repeat", "source", "multiple_refs", "target", "expression", "operator", "conditions"])
def test_executor_rejects_out_of_scope_llm_compound_contract(fault):
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor

    plan = _plan()
    rule = _llm_compound_rule([{"type": "enum_map", "params": {"mapping": {"A": 1}}}])
    ir = rule["mapping_ir"]
    llm, suffix = ir["execution_plan"]
    if fault == "order":
        ir["execution_plan"] = [suffix, llm]
    elif fault == "repeat":
        ir["execution_plan"].append(llm)
    elif fault == "source":
        llm["input_refs"][0]["field"] = "private_notes"
    elif fault == "multiple_refs":
        llm["input_refs"].append({"table": "fact_paper_trade_record", "field": "private_notes"})
    elif fault == "target":
        llm["output_contract"]["fields"][0]["attribute"] = "wrong"
    elif fault == "expression":
        suffix.update(type="expression", params={"expression": "value + other", "variables": {"other": "other"}})
    elif fault == "operator":
        suffix.update(type="concat", params={"fields": ["other"]})
    elif fault == "conditions":
        ir["conditions"] = [{"expression": "other"}]
    plan["mapping"]["rules"].append(rule)
    with pytest.raises(MappingIRContractError):
        MappingIRExecutor(plan)


def test_executor_shares_one_input_call_across_multiple_business_objects():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["ontology"]["classes"].append({
        "class_name": "TradeInstrument",
        "source_refs": [{"datasource_id": 4676, "table_name": fact_table}],
        "identity_rule": {
            "primary_source_table": fact_table,
            "source_key_fields": ["instrument_id"],
            "id_expression": "{namespace}_TradeInstrument:{fact_paper_trade_record.instrument_id}",
            "strategy": "single_table",
        },
    })
    for rule_id, entity, target_field, attribute in (
        ("map_trade_intent", "PaperTradeRecord", "intent_type", "intentType"),
        ("map_instrument_label", "TradeInstrument", "instrument_label", "instrumentLabel"),
    ):
        plan["mapping"]["rules"].append(
            _rule(
                rule_id,
                table=fact_table,
                source_field="dialogue",
                entity=entity,
                target_field=target_field,
                mapping_type="llm_structuring",
                execution_plan=[{
                    "type": "llm_structuring",
                    "input_refs": [{"table": fact_table, "field": "dialogue"}],
                    "output_contract": {
                        "target_class": entity,
                        "fields": [{"attribute": attribute, "type": "string", "required": True}],
                    },
                }],
            )
        )

    class FakeRunner:
        def __init__(self):
            self.calls = 0

        async def run(self, **kwargs):
            self.calls += 1
            fields = kwargs["group"].execution_step["output_contract"]["fields"]
            return {
                "values": {
                    field["attribute"]: f"generated:{field['attribute']}"
                    for field in fields
                },
            }

    runner = FakeRunner()
    output = asyncio.run(
        MappingIRExecutor(plan, llm_runner=runner).transform_row_async(
            scan_id="ds-4676-fact",
            row_index=19,
            row={
                "trade_record_id": "TR-19",
                "instrument_id": "INS-9",
                "dialogue": "客户咨询交易标的",
            },
        )
    )

    assert runner.calls == 1
    values_by_class = {item.class_name: item.values for item in output.objects}
    assert values_by_class["PaperTradeRecord"]["intent_type"] == "generated:intentType"
    assert values_by_class["TradeInstrument"]["instrument_label"] == "generated:instrumentLabel"


def test_executor_scopes_llm_cache_to_bound_model_and_prompt_runtime():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["quality_policy"] = {
        "llm_runtime_fingerprint": "model-a",
        "prompt_fingerprint": "prompt-a",
    }
    plan["mapping"]["rules"].append(
        _rule(
            "map_dialogue_runtime_scope",
            table="fact_paper_trade_record",
            source_field="dialogue",
            entity="PaperTradeRecord",
            target_field="intent_type",
            mapping_type="llm_structuring",
            execution_plan=[{
                "type": "llm_structuring",
                "input_refs": [{"table": "fact_paper_trade_record", "field": "dialogue"}],
                "output_contract": {
                    "target_class": "PaperTradeRecord",
                    "fields": [{"attribute": "intentType", "type": "string", "required": True}],
                },
            }],
        )
    )
    observed = []

    class Runner:
        async def run(self, **kwargs):
            observed.append(kwargs["group"].execution_step)
            return {"values": {"intentType": "退货退款"}}

    import asyncio

    output = asyncio.run(
        MappingIRExecutor(plan, llm_runner=Runner()).transform_row_async(
            scan_id="ds-4676-fact",
            row_index=21,
            row={"trade_record_id": "TR-21", "dialogue": "我要退货"},
        )
    )

    assert output.failures == []
    assert observed[0]["cache_runtime_fingerprint"]


def test_executor_records_llm_structuring_failure_as_row_failure():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_dialogue_intent_failure",
            table="fact_paper_trade_record",
            source_field="dialogue",
            entity="PaperTradeRecord",
            target_field="intent_type",
            mapping_type="llm_structuring",
            execution_plan=[{
                "type": "llm_structuring",
                "input_refs": [{"table": "fact_paper_trade_record", "field": "dialogue"}],
                "output_contract": {
                    "target_class": "PaperTradeRecord",
                    "fields": [{"attribute": "intentType", "type": "string", "required": True}],
                },
            }],
        )
    )

    class FailingRunner:
        async def run(self, **kwargs):
            raise RuntimeError("模型调用失败")

    output = asyncio.run(
        MappingIRExecutor(plan, llm_runner=FailingRunner()).transform_row_async(
            scan_id="ds-4676-fact",
            row_index=17,
            row={"trade_record_id": "TR-17", "counterparty_id": "CP-9", "dialogue": "文本"},
        )
    )

    assert output.objects == []
    assert len(output.failures) == 1
    assert output.failures[0].code == "llm_structuring_error"


def test_executor_attributes_grouped_llm_validation_failure_to_the_matching_rule():
    from app.pipeline.llm_structuring import LLMStructuringValidationError
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    for rule_id, attribute, target_field in (
        ("map_dialogue_intent", "intentType", "intent_type"),
        ("map_dialogue_resolution", "resolutionStatus", "resolution_status"),
    ):
        plan["mapping"]["rules"].append(
            _rule(
                rule_id,
                table="fact_paper_trade_record",
                source_field="dialogue",
                entity="PaperTradeRecord",
                target_field=target_field,
                mapping_type="llm_structuring",
                execution_plan=[{
                    "type": "llm_structuring",
                    "input_refs": [{"table": "fact_paper_trade_record", "field": "dialogue"}],
                    "output_contract": {
                        "target_class": "PaperTradeRecord",
                        "fields": [{"attribute": attribute, "type": "string", "required": True}],
                    },
                }],
            )
        )

    class FailingRunner:
        async def run(self, **kwargs):
            raise LLMStructuringValidationError(
                field_errors={"resolutionStatus": ["resolutionStatus 缺少证据片段"]},
            )

    output = asyncio.run(
        MappingIRExecutor(plan, llm_runner=FailingRunner()).transform_row_async(
            scan_id="ds-4676-fact",
            row_index=18,
            row={
                "trade_record_id": "TR-18",
                "counterparty_id": "CP-9",
                "dialogue": "客户问题仍未解决",
            },
        )
    )

    assert len(output.failures) == 1
    assert output.failures[0].mapping_definition_id == "map_dialogue_resolution"
    assert "resolutionStatus" in output.failures[0].message


def test_executor_partial_class_scope_only_materializes_selected_classes():
    from app.pipeline.mapping_ir import MappingIRExecutor

    executor = MappingIRExecutor(_plan(), enabled_classes={"PaperTradeRecord"})
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=19,
        row={"trade_record_id": "TR-19", "counterparty_id": "CP-9", "price": "12.5"},
    )

    assert [item.class_name for item in output.objects] == ["PaperTradeRecord"]
    assert executor.materializing_class_names() == ["PaperTradeRecord"]
    # 关系自动跟随：所选对象的关系仍会物化。
    assert [item.relationship_key for item in output.relations] == [
        "paper_trade_record_involves_counterparty"
    ]


def test_executor_partial_class_scope_drops_relations_without_selected_endpoint():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    # Counterparty 之外新增一个只连接未选对象的关系，用于验证过滤。
    plan["ontology"]["classes"].append({
        "class_name": "Vessel",
        "identity_rule": {
            "primary_source_table": "dim_vessel",
            "source_key_fields": ["vessel_id"],
            "id_expression": "{namespace}_Vessel:{dim_vessel.vessel_id}",
            "strategy": "single_table",
        },
    })
    plan["ontology"]["relationships"].append({
        "relationship_key": "counterparty_uses_vessel",
        "edge_name": "uses",
        "from_class": "Counterparty",
        "to_class": "Vessel",
        "materialization_mode": "source_backed",
        "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("counterparty_uses_vessel"),
        "relationship_rule": {
            "join_condition": "dim_counterparty.vessel_id = dim_vessel.vessel_id",
            "from_id_expression": "{namespace}_Counterparty:{dim_counterparty.counterparty_id}",
            "to_id_expression": "{namespace}_Vessel:{dim_vessel.vessel_id}",
            "materialization_driver": {"side": "from", "table": "dim_counterparty"},
            "null_handling": "skip",
            "orphan_handling": "retain",
        },
    })
    plan["sources"].append({
        "scan_id": "ds-4676-vessel",
        "datasource_id": 4676,
        "table_name": "dim_vessel",
    })

    # 关系端点 Counterparty 被自动带入物化，但关系跟随范围只有用户所选对象。
    executor = MappingIRExecutor(
        plan,
        enabled_classes={"PaperTradeRecord", "Counterparty"},
        relation_scope_classes={"PaperTradeRecord"},
    )
    output = executor.transform_row(
        scan_id="ds-4676-counterparty",
        row_index=20,
        row={"counterparty_id": "CP-20", "vessel_id": "V-7"},
    )

    # 端点对象被物化（保证所选对象的关系可写入），
    # 但未选端点之间的关系不会跟随扩散。
    assert [item.class_name for item in output.objects] == ["Counterparty"]
    assert output.relations == []


def test_executor_partial_class_scope_materializes_auto_carried_endpoint_relation():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["ontology"]["classes"].append({
        "class_name": "Vessel",
        "identity_rule": {
            "primary_source_table": "dim_vessel",
            "source_key_fields": ["vessel_id"],
            "id_expression": "{namespace}_Vessel:{dim_vessel.vessel_id}",
            "strategy": "single_table",
        },
    })
    plan["ontology"]["relationships"].append({
        "relationship_key": "counterparty_uses_vessel",
        "edge_name": "uses",
        "from_class": "Counterparty",
        "to_class": "Vessel",
        "materialization_mode": "source_backed",
        "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("counterparty_uses_vessel"),
        "relationship_rule": {
            "join_condition": "dim_counterparty.vessel_id = dim_vessel.vessel_id",
            "from_id_expression": "{namespace}_Counterparty:{dim_counterparty.counterparty_id}",
            "to_id_expression": "{namespace}_Vessel:{dim_vessel.vessel_id}",
            "materialization_driver": {"side": "from", "table": "dim_counterparty"},
            "null_handling": "skip",
            "orphan_handling": "retain",
        },
    })
    plan["sources"].append({
        "scan_id": "ds-4676-vessel",
        "datasource_id": 4676,
        "table_name": "dim_vessel",
    })

    # 模拟 scope 解析结果：PaperTradeRecord 为用户所选，
    # Counterparty 作为关系端点自动带入。
    executor = MappingIRExecutor(
        plan,
        enabled_classes={"PaperTradeRecord", "Counterparty"},
        relation_scope_classes={"PaperTradeRecord"},
    )
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=21,
        row={"trade_record_id": "TR-21", "counterparty_id": "CP-9", "price": "9.9"},
    )

    # 所选对象的关系自动跟随：involves 保留并物化；
    # 仅连接自动带入端点的 uses 关系不会继续扩散。
    assert [item.class_name for item in output.objects] == ["PaperTradeRecord"]
    assert [item.relationship_key for item in output.relations] == [
        "paper_trade_record_involves_counterparty"
    ]


def test_executor_partial_class_scope_skips_unselected_rule_contract_checks():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    # 未选对象的规则即使状态不可执行，也不应影响所选对象的部分同步。
    for rule in plan["mapping"]["rules"]:
        if rule["mapping_ir"]["target_ref"]["entity_key"] == "Counterparty":
            rule["status"] = "draft"
            rule["mapping_ir"]["status"] = "draft"

    executor = MappingIRExecutor(plan, enabled_classes={"PaperTradeRecord"})
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=21,
        row={"trade_record_id": "TR-21", "counterparty_id": "CP-9", "price": "9.9"},
    )

    assert [item.class_name for item in output.objects] == ["PaperTradeRecord"]


def test_executor_planned_llm_rows_respects_scan_row_limits_and_skips():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_dialogue_scope",
            table="fact_paper_trade_record",
            source_field="dialogue",
            entity="PaperTradeRecord",
            target_field="dialogueSummary",
            mapping_type="llm_structuring",
            execution_plan=[{
                "type": "llm_structuring",
                "input_refs": [{"table": "fact_paper_trade_record", "field": "dialogue"}],
                "output_contract": {
                    "target_class": "PaperTradeRecord",
                    "fields": [{"attribute": "dialogueSummary", "type": "string", "required": True}],
                },
            }],
        )
    )
    plan["sources"] = [
        {**plan["sources"][0], "row_count": 9000},
        {**plan["sources"][1], "row_count": 400},
    ]

    executor = MappingIRExecutor(plan, enabled_classes={"PaperTradeRecord"})
    assert executor.planned_llm_rows(
        plan["sources"],
        scan_row_limits={"ds-4676-fact": 100},
        skipped_scan_ids={"ds-4676-counterparty"},
    ) == 100


def test_resolve_pipeline_scope_carries_relation_endpoints_and_caps_rows():
    from app.pipeline.orchestrator import resolve_pipeline_scope

    scope = resolve_pipeline_scope(
        _plan(),
        {
            "selected_classes": ["PaperTradeRecord"],
            "class_row_limits": {"PaperTradeRecord": 50, "Counterparty": 20},
        },
    )

    # Counterparty 是所选对象的关系端点，自动带入本次同步；
    # 其行数上限跟随所选对象（50），未选对象的手工上限不生效。
    assert scope["enabled_classes"] == {"PaperTradeRecord", "Counterparty"}
    assert scope["relation_scope_classes"] == {"PaperTradeRecord"}
    assert scope["auto_included_classes"] == ["Counterparty"]
    assert scope["scan_row_limits"]["ds-4676-fact"] == 50
    assert scope["scan_row_limits"]["ds-4676-counterparty"] == 50
    assert scope["skipped_scan_ids"] == set()


def test_resolve_pipeline_scope_relation_driver_table_capped_by_endpoint_limit():
    from app.pipeline.orchestrator import resolve_pipeline_scope

    plan = _plan()
    # 关系驱动表为自动带入端点的表时，该表仍需要读取（关系跟随），
    # 其行数上限取所选端点的上限。
    plan["ontology"]["relationships"][0]["relationship_rule"]["materialization_driver"] = {
        "side": "to",
        "table": "dim_counterparty",
    }
    scope = resolve_pipeline_scope(
        plan,
        {
            "selected_classes": ["PaperTradeRecord"],
            "class_row_limits": {"PaperTradeRecord": 30},
        },
    )

    assert scope["enabled_classes"] == {"PaperTradeRecord", "Counterparty"}
    assert scope["auto_included_classes"] == ["Counterparty"]
    assert scope["scan_row_limits"]["ds-4676-fact"] == 30
    # 关系跟随需要读取 dim_counterparty，且上限取自所选端点 PaperTradeRecord。
    assert "ds-4676-counterparty" not in scope["skipped_scan_ids"]
    assert scope["scan_row_limits"]["ds-4676-counterparty"] == 30


def test_resolve_pipeline_scope_rejects_unknown_classes():
    from app.pipeline.orchestrator import resolve_pipeline_scope

    with pytest.raises(ValueError, match="不存在于发布计划"):
        resolve_pipeline_scope(
            _plan(),
            {"selected_classes": ["PaperTradeRecord", "NotAClass"]},
        )


def test_resolve_pipeline_scope_empty_selection_means_full_sync():
    from app.pipeline.orchestrator import resolve_pipeline_scope

    scope = resolve_pipeline_scope(_plan(), {"selected_classes": [], "class_row_limits": {}})
    assert scope["enabled_classes"] is None
    assert scope["scan_row_limits"] == {}
    assert scope["skipped_scan_ids"] == set()


def _same_table_split_plan() -> dict:
    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["ontology"]["classes"] = [
        {
            "class_name": "PaperTradeRecord",
            "source_refs": [{"datasource_id": 4676, "table_name": fact_table}],
            "identity_rule": {
                "primary_source_table": fact_table,
                "source_key_fields": ["trade_record_id"],
                "id_expression": "{namespace}_PaperTradeRecord:{fact_paper_trade_record.trade_record_id}",
                "strategy": "table_split",
            },
        },
        {
            "class_name": "Counterparty",
            "source_refs": [{"datasource_id": 4676, "table_name": fact_table}],
            "identity_rule": {
                "primary_source_table": fact_table,
                "source_key_fields": ["counterparty_id"],
                "id_expression": "{namespace}_Counterparty:{fact_paper_trade_record.counterparty_id}",
                "strategy": "table_split",
            },
        },
    ]
    plan["ontology"]["relationships"] = [
        {
            "relationship_key": "trade_record_involves_counterparty",
            "edge_name": "involves",
            "from_class": "PaperTradeRecord",
            "to_class": "Counterparty",
            "materialization_mode": "source_backed",
            "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("trade_record_involves_counterparty"),
            "relationship_rule": {
                "edge_generation_strategy": "same_table_split",
                "join_condition": f"{fact_table}.counterparty_id = {fact_table}.counterparty_id",
                "from_id_expression": "{namespace}_PaperTradeRecord:{fact_paper_trade_record.trade_record_id}",
                "to_id_expression": "{namespace}_Counterparty:{fact_paper_trade_record.counterparty_id}",
                "materialization_driver": {"side": "from", "table": fact_table},
                "null_handling": "skip",
                "orphan_handling": "retain",
            },
        }
    ]
    # This plan materializes Counterparty from the fact row, so its attribute
    # rules must use the same row source as its identity.
    for rule in plan["mapping"]["rules"]:
        if rule["mapping_ir"]["target_ref"]["entity_key"] == "Counterparty":
            rule["mapping_ir"]["source_refs"][0]["table_name"] = fact_table
    return plan


def test_executor_materializes_same_table_split_relation_without_join():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_same_table_split_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"trade_record_id": "TR-12", "counterparty_id": "CP-7"},
    )

    assert output.failures == []
    assert len(output.relations) == 1
    assert output.relations[0].from_id == "paper_PaperTradeRecord:TR-12"
    assert output.relations[0].to_id == "paper_Counterparty:CP-7"


def test_executor_skips_same_table_split_relation_when_endpoint_field_blank():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_same_table_split_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"trade_record_id": "TR-12", "counterparty_id": None},
    )

    assert [failure.code for failure in output.failures] == ["identity_value_missing"]
    assert output.relation_quality[0].endpoint_id_failure_count == 1
    assert len(output.relations) == 0


def _self_join_plan() -> dict:
    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["ontology"]["classes"] = [
        {
            "class_name": "Employee",
            "source_refs": [{"datasource_id": 4676, "table_name": fact_table}],
            "identity_rule": {
                "primary_source_table": fact_table,
                "source_key_fields": ["employee_id"],
                "id_expression": "{namespace}_Employee:{fact_paper_trade_record.employee_id}",
                "strategy": "single_table",
            },
        }
    ]
    plan["ontology"]["relationships"] = [
        {
            "relationship_key": "employee_reports_to_manager",
            "edge_name": "reportsTo",
            "from_class": "Employee",
            "to_class": "Employee",
            "materialization_mode": "source_backed",
            "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("employee_reports_to_manager"),
            "relationship_rule": {
                "edge_generation_strategy": "direct_fk",
                "join_condition": f"{fact_table}.manager_id = {fact_table}.employee_id",
                "from_id_expression": "{namespace}_Employee:{fact_paper_trade_record.employee_id}",
                "to_id_expression": "{namespace}_Employee:{fact_paper_trade_record.manager_id}",
                "materialization_driver": {"side": "from", "table": fact_table},
                "null_handling": "skip",
                "orphan_handling": "retain",
            },
        }
    ]
    return plan


def test_executor_materializes_same_table_self_join_hierarchy_without_overwriting_id():
    from app.pipeline.mapping_ir import MappingIRExecutor

    output = MappingIRExecutor(_self_join_plan()).transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"employee_id": "E-2", "manager_id": "E-1"},
    )

    assert output.failures == []
    assert len(output.relations) == 1
    assert output.relations[0].from_id == "paper_Employee:E-2"
    assert output.relations[0].to_id == "paper_Employee:E-1"


def _table_lookup_plan() -> dict:
    plan = _plan()
    fact_table = "fact_paper_trade_record"
    plan["mapping"]["rules"].append(
        _rule(
            "map_counterparty_name",
            table=fact_table,
            source_field="counterparty_id",
            entity="PaperTradeRecord",
            target_field="counterpartyName",
            mapping_type="lookup_map",
            execution_plan=[
                {
                    "type": "lookup_map",
                    "params": {
                        "datasource_id": 4676,
                        "table": "dim_counterparty",
                        "match_field": "counterparty_id",
                        "return_field": "counterparty_name",
                    },
                }
            ],
        )
    )
    return plan


def test_single_step_multi_input_contracts_share_one_row():
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor, _apply_step

    refs = [dict(datasource_id=7, table_name="visit", field_name=name) for name in ("a", "b")]
    rule = dict(mapping_type="concat")
    step = dict(type="concat", params=dict(fields=["a", "b"], separator="\n"))
    check = MappingIRExecutor._validate_row_compound_plan
    check(rule, [step], "attachments", refs)
    assert _apply_step(None, step, {"a": "图纸", "b": "报价"}) == "图纸\n报价"
    rule["mapping_type"] = step["type"] = "llm_structuring"
    step["input_refs"] = [dict(table="visit", field=ref["field_name"]) for ref in reversed(refs)]
    check(rule, [step], "summary", refs)
    step["input_refs"][0]["field"] = "unbound"
    with pytest.raises(MappingIRContractError, match="抽取输入"):
        check(rule, [step], "summary", refs)
    refs[0]["table_name"] = "other"
    with pytest.raises(MappingIRContractError, match="同一表"):
        check(rule, [step], "summary", refs)


def test_composite_table_lookup_through_frozen_reader():
    from app.pipeline.mapping_ir import MappingIRExecutor
    from app.sources.lookup import build_lookup_resolver

    plan = _table_lookup_plan()
    ir = plan['mapping']['rules'][-1]['mapping_ir']
    first = ir['source_refs'][0]
    ir['source_refs'].append({**first, 'field_name': 'region'})
    ir['mapping_type'] = 'compound'
    params = ir['execution_plan'][0]['params']
    params.pop('match_field')
    params.update(match_fields=['counterparty_id', 'market'], default='missing', fields=[
        {'table_name': first['table_name'], 'field_name': ref['field_name']} for ref in ir['source_refs']
    ])
    ir['execution_plan'].append({'type': 'clean', 'params': {'trim': True}})

    class Registry:
        def create(self, scan):
            assert scan['table_ref'] == 'crm.dim_counterparty'
            return self

        def iter_rows(self, **kwargs):
            assert kwargs['fields'] == ['counterparty_id', 'market', 'counterparty_name']
            for market, name in [('north', ' North '), ('south', None)]:
                yield {'data': {'counterparty_id': '01', 'market': market, 'counterparty_name': name}}

    resolver = build_lookup_resolver(None, 122, reader_registry=Registry(), source_scans=[{
        'datasource_id': 4676, 'table_name': 'dim_counterparty', 'table_ref': 'crm.dim_counterparty',
        'storage': 'external_source', 'datasource_type': 'postgresql',
    }])
    executor = MappingIRExecutor(plan, lookup_resolver=resolver)
    for market, expected in [('north', 'North'), ('south', None), ('unknown', 'missing'), (None, 'missing')]:
        out = executor.transform_row(scan_id='ds-4676-fact', row_index=1,
                                     row={'trade_record_id': 'TR-1', 'counterparty_id': '01', 'region': market})
        assert not out.failures
        assert out.objects[0].values['counterpartyname'] == expected

    ir['execution_plan'].reverse()
    with pytest.raises(ValueError, match='同一行多字段首步'):
        MappingIRExecutor(plan, lookup_resolver=resolver)


@pytest.mark.parametrize('composite', [False, True])
def test_many_table_lookup_materializes_distinct_array_and_clears_last_match(composite):
    from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor
    from app.sources.lookup import build_lookup_resolver

    plan = _table_lookup_plan()
    ir = plan['mapping']['rules'][-1]['mapping_ir']
    params = ir['execution_plan'][0]['params']
    params.pop('match_field')
    params.update(cardinality='many', match_fields=['counterparty_id'])
    ir['target_ref']['canonical_type'] = 'array'
    if composite:
        first = ir['source_refs'][0]
        ir['source_refs'].append({**first, 'field_name': 'region'})
        params['match_fields'].append('market')
        params['fields'] = [{'table_name': ref['table_name'], 'field_name': ref['field_name']} for ref in ir['source_refs']]

    tags = [f'tag-{index}' for index in range(300)]
    tags += ['tag-1', None]

    class Registry:
        def create(self, scan):
            assert scan['table_ref'] == 'crm.dim_counterparty'
            return self

        def iter_rows(self, **kwargs):
            for tag in reversed(tags):
                yield {'data': {'counterparty_id': '01', 'market': 'north', 'counterparty_name': tag}}

    def executor():
        return MappingIRExecutor(plan, lookup_resolver=build_lookup_resolver(None, 122, reader_registry=Registry(), source_scans=[{
            'datasource_id': 4676, 'table_name': 'dim_counterparty', 'table_ref': 'crm.dim_counterparty',
            'storage': 'external_source', 'datasource_type': 'postgresql',
        }]))

    def output(executor):
        result = executor.transform_row(scan_id='ds-4676-fact', row_index=1,
            row={'trade_record_id': 'TR-1', 'counterparty_id': '01', 'region': 'north'})
        assert not result.failures
        return result.objects[0].values['counterpartyname']

    import json
    assert json.loads(output(executor())) == sorted(set(tags) - {None})
    tags[:] = ['last']
    assert json.loads(output(executor())) == ['last']
    tags.clear()
    assert output(executor()) == '[]'
    ir['target_ref']['canonical_type'] = 'string'
    with pytest.raises(MappingIRContractError, match='JSON 或数组属性'):
        executor()


def test_lookup_map_table_lookup_resolves_via_injected_resolver():
    from app.pipeline.mapping_ir import MappingIRExecutor

    captured = {}

    def fake_resolver(datasource_id, table, match_field, return_field):
        captured.update(
            datasource_id=datasource_id,
            table=table,
            match_field=match_field,
            return_field=return_field,
        )
        return {"CP-1": "交易对手一", "CP-2": "交易对手二"}

    executor = MappingIRExecutor(_table_lookup_plan(), lookup_resolver=fake_resolver)
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"trade_record_id": "TR-12", "counterparty_id": "CP-2"},
    )

    assert captured == {
        "datasource_id": 4676,
        "table": "dim_counterparty",
        "match_field": "counterparty_id",
        "return_field": "counterparty_name",
    }
    assert output.failures == []
    obj = next(o for o in output.objects if o.class_name == "PaperTradeRecord")
    # 表级查表被解析成内联字典后，按匹配值回填目标属性
    assert obj.values["counterpartyname"] == "交易对手二"


def test_lookup_map_table_lookup_with_unmatched_value_writes_null():
    from app.pipeline.mapping_ir import MappingIRExecutor

    def fake_resolver(datasource_id, table, match_field, return_field):
        return {"CP-1": "交易对手一"}

    executor = MappingIRExecutor(_table_lookup_plan(), lookup_resolver=fake_resolver)
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"trade_record_id": "TR-12", "counterparty_id": "CP-UNKNOWN"},
    )
    # 关联主数据未命中时写 null；不得把外键原值误当成业务字段值。
    obj = next(o for o in output.objects if o.class_name == "PaperTradeRecord")
    assert obj.values["counterpartyname"] is None


def test_lookup_map_table_lookup_with_explicit_default_uses_default():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _table_lookup_plan()
    plan["mapping"]["rules"][-1]["mapping_ir"]["execution_plan"][0]["params"]["default"] = "未知交易对手"

    def fake_resolver(datasource_id, table, match_field, return_field):
        return {"CP-1": "交易对手一"}

    executor = MappingIRExecutor(plan, lookup_resolver=fake_resolver)
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"trade_record_id": "TR-12", "counterparty_id": "CP-UNKNOWN"},
    )

    obj = next(o for o in output.objects if o.class_name == "PaperTradeRecord")
    assert obj.values["counterpartyname"] == "未知交易对手"


def test_missing_optional_source_field_writes_null_without_row_failure():
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    plan["mapping"]["rules"].append(
        _rule(
            "map_missing_optional_text",
            table="fact_paper_trade_record",
            source_field="optional_note",
            entity="PaperTradeRecord",
            target_field="optionalNote",
            target_type="string",
            mapping_type="direct",
            execution_plan=[],
        )
    )

    output = MappingIRExecutor(plan).transform_row(
        scan_id="ds-4676-fact",
        row_index=18,
        row={
            "trade_record_id": "TR-18",
            "counterparty_id": "CP-8",
            "price": "5",
            "trade_date": "2026-07-30",
        },
    )

    assert output.failures == []
    obj = next(o for o in output.objects if o.class_name == "PaperTradeRecord")
    assert obj.values["optionalnote"] is None


def test_lookup_map_table_lookup_requires_resolver():
    from app.pipeline.mapping_ir import MappingIRExecutor, MappingIRContractError

    with pytest.raises(MappingIRContractError, match="未注入字典查表解析器"):
        MappingIRExecutor(_table_lookup_plan())


def test_lookup_map_table_lookup_with_empty_dictionary_writes_null():
    from app.pipeline.mapping_ir import MappingIRExecutor

    def fake_resolver(datasource_id, table, match_field, return_field):
        return {}

    executor = MappingIRExecutor(_table_lookup_plan(), lookup_resolver=fake_resolver)
    output = executor.transform_row(
        scan_id="ds-4676-fact",
        row_index=12,
        row={"trade_record_id": "TR-12", "counterparty_id": "CP-1"},
    )

    assert output.failures == []
    obj = next(o for o in output.objects if o.class_name == "PaperTradeRecord")
    assert obj.values["counterpartyname"] is None

def test_executor_date_format_matches_backend_fallback_and_comma_formats():
    from app.pipeline.mapping_ir import MappingIRConversionError, _format_date

    assert _format_date("2025.12.20", {"input_format": "YYYY-MM-DD"}, target_type="date") == "2025-12-20"
    assert _format_date("2025/12/20", {"input_format": "YYYY-MM-DD,YYYY/MM/DD"}, target_type="date") == "2025-12-20"
    assert _format_date("20250606", {"input_format": "YYYY-MM-DD"}, target_type="date") == "2025-06-06"
    with pytest.raises(MappingIRConversionError):
        _format_date("8/18/26", {"input_format": "YYYY-MM-DD"}, target_type="date")
