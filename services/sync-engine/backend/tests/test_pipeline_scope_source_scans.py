"""P0-1：本次同步范围内的对象/关系必须有来源扫描，否则**报错**而不是静默写 0 行。

口径（用户 2026-10-10）：不允许「建模期接受、同步期静默 0 行」。执行层按
`primary_source_table` 把 class 挂到来源表上，来源表不在 `sources` 里就永远不会被遍历——
过去的 run 会显示 completed、写入 0 行，用户无从判断。关系侧同理（驱动表没有扫描）。
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.pipeline.orchestrator import PipelineOrchestrator

from app.pipeline.orchestrator import (
    PipelineScopeContractError,
    resolve_pipeline_scope,
)


def _plan(
    *,
    sources: list[dict],
    relationships: list[dict] | None = None,
) -> dict:
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 1001,
        "ontology": {
            "publish_namespace": "p",
            "classes": [
                {
                    "class_name": "Order",
                    "source_refs": [{"datasource_id": 7, "table_name": "crm_order"}],
                    "identity_rule": {
                        "datasource_id": 7,
                        "primary_source_table": "crm_order",
                        "source_key_fields": ["order_id"],
                        "id_expression": "{namespace}_Order:{crm_order.order_id}",
                        "strategy": "single_table",
                    },
                },
                {
                    "class_name": "Customer",
                    "source_refs": [{"datasource_id": 7, "table_name": "crm_customer"}],
                    "identity_rule": {
                        "datasource_id": 7,
                        "primary_source_table": "crm_customer",
                        "source_key_fields": ["customer_id"],
                        "id_expression": "{namespace}_Customer:{crm_customer.customer_id}",
                        "strategy": "single_table",
                    },
                },
            ],
            "relationships": list(relationships or []),
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": list(sources),
    }


def _scan(scan_id: str, table_name: str) -> dict:
    return {
        "scan_id": scan_id,
        "datasource_id": 7,
        "table_name": table_name,
        "storage": "external_source",
        "fields": ["order_id", "customer_id"],
    }


def _relationship(*, driver_table: str) -> dict:
    return {
        "relationship_key": "order_belongs_customer",
        "edge_name": "belongs_to",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "materialization_status": "validated",
        "evidence_refs": [{
            "evidence_type": "relationship_source_validation",
            "contract": "relationship_source_validation/v2",
            "status": "validated",
            "relation_fetch": {"available": True, "endpoint_presence_verified": True},
        }],
        "relationship_rule": {
            "join_condition": "crm_order.customer_id = crm_customer.customer_id",
            "from_id_expression": "{namespace}_Order:{crm_order.order_id}",
            "to_id_expression": "{namespace}_Customer:{crm_customer.customer_id}",
            "materialization_driver": {"side": "from", "table": driver_table},
            "null_handling": "skip",
        },
    }


def test_selected_class_without_source_scan_fails_closed():
    plan = _plan(sources=[_scan("ds-7-order", "crm_order")])

    with pytest.raises(PipelineScopeContractError) as excinfo:
        resolve_pipeline_scope(
            plan,
            {"selected_classes": ["Order", "Customer"], "class_row_limits": {}},
        )

    message = str(excinfo.value)
    # 报错必须点名"哪个对象、哪张表、哪个数据源"，并给出下一步
    assert "对象 Customer" in message
    assert "crm_customer" in message
    assert "数据源 7" in message
    assert "0 行" in message
    assert "取消勾选" in message


def test_selected_class_does_not_accept_same_named_scan_from_other_datasource():
    plan = _plan(sources=[{**_scan("ds-8-order", "crm_order"), "datasource_id": 8}])

    with pytest.raises(PipelineScopeContractError, match="对象 Order .*crm_order（数据源 7）"):
        resolve_pipeline_scope(plan, {"selected_classes": ["Order"]})


def test_selected_scope_narrowed_to_scanned_table_passes():
    """只选有扫描的表：正常通过，未选对象不参与（不误报）。"""

    plan = _plan(sources=[_scan("ds-7-order", "crm_order")])

    scope = resolve_pipeline_scope(
        plan,
        {"selected_classes": ["Order"], "class_row_limits": {}},
    )

    assert scope["enabled_classes"] == {"Order"}
    assert scope["skipped_scan_ids"] == set()


def test_selected_scope_skips_relation_to_unscanned_object():
    plan = _plan(
        sources=[_scan('ds-7-order', 'crm_order')],
        relationships=[_relationship(driver_table='crm_order')],
    )
    scope = resolve_pipeline_scope(plan, {'selected_classes': ['Order']})

    assert scope['enabled_classes'] == {'Order'}
    assert scope['auto_included_classes'] == []
    assert scope['skipped_relationship_keys'] == ['order_belongs_customer']


def test_api_single_table_scope_skips_relationships_whose_other_source_is_not_read():
    """API 单表同步不能因关系自动带入同项目其它未读取的表。"""
    plan = _plan(
        sources=[_scan("ds-7-order", "crm_order")],
        relationships=[_relationship(driver_table="crm_order")],
    )
    plan["release_scope"] = {
        "api_source_dispatch_key": "api-policy-1-20261111T000000Z",
        "api_source_sync": {"resource_id": "crm_order"},
    }

    scope = resolve_pipeline_scope(
        plan,
        {"selected_classes": ["Order"], "class_row_limits": {}},
    )

    assert scope["enabled_classes"] == {"Order"}
    assert scope["auto_included_classes"] == []
    assert scope["skipped_api_relations"] == ["order_belongs_customer"]


def test_relationship_driver_without_source_scan_fails_closed():
    """两端对象都有扫描，但关系驱动表没有：关系行同样会静默不物化 → 报错。"""

    plan = _plan(
        sources=[_scan("ds-7-order", "crm_order"), _scan("ds-7-customer", "crm_customer")],
        relationships=[_relationship(driver_table="crm_order_bridge")],
    )

    with pytest.raises(PipelineScopeContractError) as excinfo:
        resolve_pipeline_scope(
            plan,
            {"selected_classes": ["Order"], "class_row_limits": {}},
        )

    message = str(excinfo.value)
    assert "关系 order_belongs_customer" in message
    assert "crm_order_bridge" in message


def test_full_scope_is_not_blocked_by_scope_guard():
    """全量语义（未选对象）不由本闸判定：narrowed 计划的类清单天然大于来源清单。

    真机证据：增量发布计划（`release_scope.source_tables` 只含变更表）里
    `ontology.classes` 仍是全量类，全量闸会把正常收窄的批次误判成缺口。
    全量的静默 0 行由平台发布/同步预检负责（同一判据、可被治理待办忽略）。
    """

    plan = _plan(sources=[_scan("ds-7-order", "crm_order")])

    scope = resolve_pipeline_scope(plan, {"selected_classes": [], "class_row_limits": {}})

    assert scope["enabled_classes"] is None
    assert scope["skipped_scan_ids"] == set()


@pytest.mark.parametrize("selected", [[], ["Order"]])
def test_bound_api_table_does_not_inherit_other_classes_quality_skips(selected):
    from app.publication.quality import data_sync_skip_receipts, build_execution_skip_scope
    from app.identity_rebuild import _full_input

    plan = _plan(sources=[_scan("binding-182", "crm_order")],
                 relationships=[_relationship(driver_table="crm_order")])
    plan["release_scope"] = {"api_source_dispatch_key": "test407", "selected_classes": selected,
                             "api_source_sync": {"resource_ids": ["crm_order"], "read_mode": "full"}}
    plan["quality_policy"] = {"data_sync_skips": [{"code": "mapping_source_scan_unresolved",
        "level": "attribute", "class_name": "Customer", "field_name": "address"}]}
    assert {item["level"] for item in data_sync_skip_receipts(plan, dispatch_only=False)} == {
        "class", "attribute", "relationship"}
    assert not data_sync_skip_receipts(plan)
    assert _full_input(plan, {}, build_execution_skip_scope(data_sync_skip_receipts(plan)))
    plan["quality_policy"]["data_sync_skips"][0]["class_name"] = "Order"
    assert not _full_input(plan, {}, build_execution_skip_scope(data_sync_skip_receipts(plan)))
    del plan["release_scope"]["api_source_dispatch_key"]
    assert any(item["class_name"] == "Customer" for item in data_sync_skip_receipts(plan)) == (not selected)


@pytest.mark.parametrize("selected", [[], ["Order"]])
def test_scope_excludes_unavailable_physical_table_scans(selected):
    plan = _plan(sources=[
        _scan("ds-7-order", "crm_order"),
        _scan("ds-7-review", "review_items"),
        {**_scan("ds-7-review-alias", "review_items"), "source_alias": "review_alias"},
        {**_scan("ds-8-review", "review_items"), "datasource_id": 8},
    ])
    plan["quality_policy"] = {"unavailable_source_tables": [
        {"datasource_id": 7, "table_name": "review_items", "code": "source_data_revision_missing"},
    ]}

    from app.publication.quality import data_sync_skip_receipts

    scope = resolve_pipeline_scope(plan, {"selected_classes": selected})

    receipts = data_sync_skip_receipts(plan)
    assert [(item["code"], item["datasource_id"], item["table_name"])
            for item in receipts if item["level"] == "source"] == [("source_data_revision_missing", 7, "review_items")]
    assert {"ds-7-review", "ds-7-review-alias"}.issubset(scope["skipped_scan_ids"])
    assert "ds-7-order" not in scope["skipped_scan_ids"]
    if not selected:
        assert "ds-8-review" not in scope["skipped_scan_ids"]


def test_full_scope_with_class_row_limits_caps_source_scans():
    """未选对象（=全量）但设了每类行数上限：必须按来源表采样，不能静默跑全量。

    真机（2026-10-21 项目 601）：用户在「一键同步」里给每个对象设了"最多 10 行"做快速验证，
    但 `selected_classes` 为空时这里直接返回全量，结果写了 5 万对象 + 8.5 万关系，
    看起来像"卡死"。
    """

    plan = _plan(sources=[
        _scan("ds-7-order", "crm_order"),
        _scan("ds-7-customer", "crm_customer"),
    ])

    scope = resolve_pipeline_scope(
        plan,
        {"selected_classes": [], "class_row_limits": {"Order": 10, "Customer": 20}},
    )

    assert scope["enabled_classes"] is None
    assert scope["scan_row_limits"] == {
        "ds-7-order": 10,
        "ds-7-customer": 20,
    }


def test_full_scope_without_limits_keeps_no_scan_caps():
    plan = _plan(sources=[_scan("ds-7-order", "crm_order")])

    scope = resolve_pipeline_scope(plan, {"selected_classes": [], "class_row_limits": {}})

    assert scope["scan_row_limits"] == {}


def test_primary_table_alias_without_physical_name_fails_closed():
    """对象主表写成展示别名（中文表名）时，执行层认不出 → 必须报错而不是静默 0 行。

    真机先例：`docs/lessons/bugs.md`（项目 40）——身份规则写成中文表名后，
    `_classes_by_table` 的 key 与扫描的物理表名对不上，同步对象全部 0 行。
    写入层现在会把别名归一成物理表名；存量脏数据由本闸挡住（平台预检给可执行修复路径）。
    """

    plan = _plan(sources=[_scan("ds-7-order", "crm_order")])
    plan["ontology"]["classes"][0]["identity_rule"]["primary_source_table"] = "订单"
    plan["sources"][0]["table_ref"] = "订单"

    with pytest.raises(PipelineScopeContractError) as excinfo:
        resolve_pipeline_scope(
            plan,
            {"selected_classes": ["Order"], "class_row_limits": {}},
        )

    assert "订单" in str(excinfo.value)


def _api_plan(*, complete: bool = False, inline: bool = False, helper: bool = False) -> dict:
    plan = _plan(
        sources=[_scan("ds-7-order", "crm_order")],
        relationships=[_relationship(driver_table="crm_order")],
    )
    plan.update(plan_id="api-scope-test", plan_checksum="frozen-plan")
    plan["release_scope"] = {
        "api_source_dispatch_key": "api-group-7",
        "api_source_sync": {"resource_id": "crm_order"},
        "source_tables": ["crm_order"],
    }
    relation = plan["ontology"]["relationships"][0]
    relation["relationship_rule"]["join_condition"] = "crm_order.customer_id = crm_customer.external_key"
    if inline or helper:
        customer = plan["ontology"]["classes"][1]
        customer["source_refs"][0]["table_name"] = "crm_order"
        customer["identity_rule"]["primary_source_table"] = "crm_order"
        customer["identity_rule"]["id_expression"] = "{namespace}_Customer:{crm_order.customer_id}"
        relation["relationship_rule"]["to_id_expression"] = customer["identity_rule"]["id_expression"]
        relation["relationship_rule"]["join_condition"] = "crm_order.customer_id = crm_order.customer_id"
    if inline:
        relation["relationship_rule"]["edge_generation_strategy"] = "same_table_split"
    if helper:
        relation["relation_fetch_spec"] = {
            "contract": "relation_fetch_spec/v1",
            "driver": {"table": "crm_order", "datasource_id": 7},
            "endpoint_ids": {
                "from": relation["relationship_rule"]["from_id_expression"],
                "to": relation["relationship_rule"]["to_id_expression"],
            },
            "hops": [{"operator": "field_eq", "left_table": "crm_order", "left_field": "customer_id",
                      "right_table": "crm_helper", "right_field": "customer_id"}],
            "filters": [{"operator": "is_not_null", "table": "crm_helper", "field": "customer_id"}],
            "table_sources": {"crm_helper": {"datasource_id": 8, "table_name": "crm_helper"}},
        }
    if complete:
        plan["sources"].append(_scan("ds-7-customer", "crm_customer"))
        if helper:
            plan["sources"].append({**_scan("ds-8-helper", "crm_helper"), "datasource_id": 8})
    return plan


@pytest.mark.parametrize("api_dispatch", [False, True])
def test_partial_scope_scans_the_frozen_relation_driver_only(api_dispatch):
    plan = _api_plan(complete=True)
    if not api_dispatch:
        del plan["release_scope"]
    relation = plan["ontology"]["relationships"][0]
    relation["relationship_rule"]["edge_generation_strategy"] = "same_table_split"
    relation["relation_fetch_spec"] = {
        "contract": "relation_fetch_spec/v1",
        "driver": {"table": "link_role"},
        "endpoint_ids": {
            "from": "{namespace}_Order:{link_role.order_id}",
            "to": "{namespace}_Customer:{link_role.customer_id}",
        },
        "table_sources": {"link_role": {"table_name": "link_rows", "datasource_id": 8}},
    }
    plan["sources"].extend([
        {**_scan("ds-8-link", "link_rows"), "datasource_id": 8},
        {**_scan("ds-9-link", "link_rows"), "datasource_id": 9},
    ])

    scope = resolve_pipeline_scope(plan, {"selected_classes": ["Order"], "class_row_limits": {"Order": 5}})
    executor = MappingIRExecutor(
        plan, enabled_classes=scope["enabled_classes"],
        relation_scope_classes=scope["relation_scope_classes"],
        skipped_relationship_keys=set(scope["skipped_api_relations"]),
    )
    output = executor.transform_row(
        scan_id="ds-8-link", row_index=0, row={"order_id": "o1", "customer_id": "c1"},
    )

    assert len(output.relations) == 1
    assert "ds-8-link" not in scope["skipped_scan_ids"]
    assert "ds-9-link" in scope["skipped_scan_ids"]
    assert scope["scan_row_limits"]["ds-8-link"] == 5


def test_selected_api_binding_without_writer_is_still_scanned_for_checkpoint():
    plan = _api_plan()
    plan["sources"].append({
        **_scan("binding-113", "lookup_only_sheet"),
        "storage": "api_source", "source_role": "lookup",
        "source_ref": {"resource_binding_id": 113},
    })
    plan["release_scope"]["api_source_sync"]["resource_binding_ids"] = [113]
    scope = resolve_pipeline_scope(plan, {"selected_classes": ["Order"]})
    assert "binding-113" not in scope["skipped_scan_ids"]
    assert scope["scan_row_limits"]["binding-113"] == 0


def test_api_sample_only_caps_its_frozen_binding():
    plan = _api_plan()
    plan['sources'].append({**_scan('binding-113', 'limited_orders'), 'storage': 'api_source',
                            'source_role': 'lookup', 'source_ref': {'resource_binding_id': 113}})
    plan['release_scope']['api_source_sync'].update(resource_binding_ids=[113], read_mode='full', row_limit=500)
    scope = resolve_pipeline_scope(plan, {})
    assert scope['scan_row_limits'] == {'binding-113': 500}
    assert all(scan['scan_id'] in scope['skipped_scan_ids'] for scan in plan['sources'] if scan['scan_id'] != 'binding-113')
    plan['release_scope']['api_source_sync']['resource_binding_ids'] = [113, 114]
    with pytest.raises(ValueError, match='单张 API 表'):
        resolve_pipeline_scope(plan, {})


@pytest.mark.parametrize("selected", [["Order"], []])
@pytest.mark.parametrize("helper", [False, True])
def test_api_scope_reaches_real_executor_and_reports_skipped_relationship(monkeypatch, selected, helper):
    """使用真实计划/执行器走入口，确认跳过关系不再生成跨表上下文要求。"""
    from app.pipeline import orchestrator as module

    plan = _api_plan(helper=helper)
    original = deepcopy(plan)
    captured = {}

    def executor_factory(*args, **kwargs):
        captured["skip_keys"] = kwargs["skipped_relationship_keys"]
        captured["executor"] = MappingIRExecutor(*args, **kwargs)
        return captured["executor"]

    monkeypatch.setattr(module, "MappingIRExecutor", executor_factory)
    repository = SimpleNamespace(create_run=lambda **kwargs: None,
                                 processed_source_row_count=lambda **kwargs: 0)
    pipeline = PipelineOrchestrator(repository=repository, source_reader_factory=lambda scan: None)

    class Prepared(Exception):
        pass

    def stage_callback(stage):
        captured["stage"] = stage
        raise Prepared()

    with pytest.raises(Prepared):
        asyncio.run(pipeline._execute_guarded(
            plan=plan, run_id="scope-test", release_batch_id=1,
            sink=SimpleNamespace(), plan_prevalidated=True,
            sync_scope={"selected_classes": selected},
            issue_skip_scope={"relationships": ["user_waived_relation"]},
            stage_callback=stage_callback,
        ))

    assert captured["skip_keys"] == {"order_belongs_customer", "user_waived_relation"}
    executor = captured["executor"]
    assert executor.relation_context_specs_for_scan("ds-7-order") == ()
    output = executor.transform_row(scan_id="ds-7-order", row_index=0, row={"order_id": "o1", "customer_id": "c1"})
    assert output.relations == []
    assert "order_belongs_customer" in captured["stage"]["detail"]
    assert captured["stage"]["skipped_api_relations"] == ["order_belongs_customer"]
    assert plan == original


@pytest.mark.parametrize("selected", [["Order"], []])
@pytest.mark.parametrize("inline,helper", [(False, False), (True, False), (False, True)])
def test_api_complete_or_inline_relations_remain_materialized(selected, inline, helper):
    plan = _api_plan(complete=not inline, inline=inline, helper=helper)
    scope = resolve_pipeline_scope(plan, {"selected_classes": selected})
    assert scope["skipped_api_relations"] == []
    executor = MappingIRExecutor(
        plan, enabled_classes=scope["enabled_classes"],
        relation_scope_classes=scope["relation_scope_classes"],
        skipped_relationship_keys=set(scope["skipped_api_relations"]),
    )
    if inline:
        output = executor.transform_row(scan_id="ds-7-order", row_index=0,
                                        row={"order_id": "o1", "customer_id": "c1"})
        assert len(output.relations) == 1
        assert executor.relation_context_specs_for_scan("ds-7-order") == ()
    else:
        specs = executor.relation_context_specs_for_scan("ds-7-order")
        assert [item["relationship_key"] for item in specs] == ["order_belongs_customer"]
        context = {
            "crm_order": {"order_id": "o1", "customer_id": "c1"},
            "crm_helper": {"customer_id": "c1"},
        } if helper else {
            "crm_order": {"order_id": "o1", "customer_id": "external-c1"},
            "crm_customer": {"external_key": "external-c1", "customer_id": "c1"},
        }
        output = executor.transform_row(
            scan_id="ds-7-order", row_index=0, row=context["crm_order"],
            relation_contexts={"order_belongs_customer": [context]},
        )
        assert len(output.relations) == 1


def test_api_helper_same_table_name_from_other_datasource_is_not_available():
    plan = _api_plan(helper=True)
    plan["sources"].append(_scan("wrong-datasource-helper", "crm_helper"))
    scope = resolve_pipeline_scope(plan, {"selected_classes": ["Order"]})
    assert scope["skipped_api_relations"] == ["order_belongs_customer"]


@pytest.mark.parametrize("target_type", ["mql", "postgresql"])
@pytest.mark.parametrize("write_data", [None, False])
def test_release_pipeline_preserves_api_plan_and_sync_scope(monkeypatch, request, target_type, write_data):
    from contextlib import asynccontextmanager, nullcontext
    from app import release_pipeline as module
    from app import reference_rechecks
    from test_pipeline_orchestrator import _runtime

    plan = _api_plan()
    captured = {}
    skipped = {"relationships": ["ignored"]}

    async def execute(**kwargs):
        captured.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(module, "require_target_ready", lambda *args: None)
    monkeypatch.setattr(module, "execute_mql_export", execute)
    monkeypatch.setattr(module, "PostgresSourcePool", lambda *args, **kwargs: SimpleNamespace(connection=None, close=lambda: None))
    monkeypatch.setattr(module, "PipelineStageRepository", lambda connection: None)
    monkeypatch.setattr(module, "PostgresSourceReader", lambda connection: None)
    monkeypatch.setattr(module, "build_source_reader_registry", lambda **kwargs: SimpleNamespace(create=lambda scan: None))
    monkeypatch.setattr(module, "LeaseGuardedSink", lambda *args: SimpleNamespace())
    monkeypatch.setattr(module, "build_llm_structuring_runner", lambda *args: None)
    monkeypatch.setattr(module, "_build_lookup_resolver", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "PipelineOrchestrator", lambda **kwargs: SimpleNamespace(execute=execute))

    async def destination(_connection, _project, frozen_plan, _target, scope, **kwargs):
        assert frozen_plan is plan
        assert scope["selected_classes"] == ["Order"]
        assert kwargs["skips"] == skipped
        return None, None

    monkeypatch.setattr("app.identity_rebuild.assess_destination", destination)

    @asynccontextmanager
    async def waiting(*args, **kwargs):
        yield

    monkeypatch.setattr(reference_rechecks, "wait_for_target", waiting)
    monkeypatch.setattr(reference_rechecks, "recording_scope", lambda *args: nullcontext())
    runtime = _runtime()
    request.addfinalizer(runtime.drop_schema)
    result = asyncio.run(module.execute_publication_target(
        plan=plan, target={"id": 1, "target_type": target_type}, project_id=1001,
        release_batch_id=2, control_runtime=runtime,
        selected_classes=["Order"], class_row_limits={"Order": 10},
        write_data=write_data, issue_skip_scope=skipped, plan_prevalidated=True,
    ))
    assert result == {"ok": True}
    assert captured["plan"] is plan
    assert captured["issue_skip_scope"] is skipped
    assert captured["sync_scope"] == {
        "selected_classes": ["Order"], "class_row_limits": {"Order": 10},
        "include_related_classes": True,
        **({"write_data": False} if write_data is False else {}),
    }
    scope = resolve_pipeline_scope(captured["plan"], captured["sync_scope"])
    assert scope["skipped_api_relations"] == ([] if write_data is False else ["order_belongs_customer"])
