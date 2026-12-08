import asyncio
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.targets.base import PipelineRunContext
from app.targets.m3.sink import M3Sink


@pytest.mark.asyncio
async def test_anchored_cardinality_probe_distinguishes_empty_occupied_and_unreadable():
    from app.targets.m3.sink import M3RelationConflict
    replies = []
    class Transport:
        async def execute(self, statement):
            return replies.pop(0)
    sink = M3Sink({"id": 9})
    contract = SimpleNamespace(namespace="qa", relations={"r": {"cardinality": "one_to_many"}},
                               relation_names={"r": "rel"}, object_rid=lambda cls, value: value)
    edge = {"relationship_key":"r", "from_class":"line", "from_id":"qa_line:A",
            "to_class":"notice", "to_id":"qa_notice:N"}
    transport = Transport()
    replies.append({"status":"ok", "message":[]})
    await sink._check_single_peer_assignments([edge, edge], contract, transport)
    for response in ({"status":"ok"}, {"status":"ok","message":[{"graph":{}}]},
                     {"status":"ok","message":[],"truncated":True}):
        replies.append(response)
        with pytest.raises(RuntimeError, match="邻接结果"):
            await sink._check_single_peer_assignments([edge], contract, transport)
    replies.append({"status":"ok","message":[{"graph":{"edges":[
        {"source":"qa_line:B","target":"qa_notice:N","class":"rel"}]}}]})
    with pytest.raises(M3RelationConflict) as exc:
        await sink._check_single_peer_assignments([edge], contract, transport)
    assert exc.value.details["constrained_side"] == "to"


class EmptySchemaTransport:
    """关系写入用例的目标端初始无业务字段；结构读取行为由专门测试覆盖。"""
    async def fetch_class_fields(self, namespace):
        return {}


def _plan():
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 42,
        "plan_id": "dsp-plan",
        "plan_checksum": "a" * 64,
        "ontology": {
            "publish_namespace": "sales",
            "classes": [{
                "class_name": "Customer",
                "attributes": [{
                    "attr_key": "name",
                    "field_name": "name",
                    "data_type": "string",
                }],
            }],
            "relationships": [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
    }


def test_m3_sink_reuses_mql_contract_and_executes_bounded_target_requests():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8", "ignore")
        calls.append((request.method, str(request.url), parse_qs(body).get("mql", [""])[0]))
        if request.method == "GET":
            return httpx.Response(200, json={"status": "ok", "message": []})
        return httpx.Response(200, json={"status": "ok"})

    transport = httpx.MockTransport(handler)

    async def execute():
        sink = M3Sink(
            {
                "id": 9,
                "endpoint": "http://m3.test",
                "auth_config": {"company": "wecise", "username": "admin", "password": "admin"},
            },
            concurrency=2,
            transport_factory=lambda target, timeout: __import__(
                "app.targets.m3.client", fromlist=["M3Transport"]
            ).M3Transport.connect(target, timeout=timeout, transport=transport),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, _plan())
        await sink.open(context)
        await sink.write_objects([{
            "class_name": "Customer",
            "object_id": "sales_Customer:C-1",
            "values": {"name": "Ada"},
        }])
        result = await sink.finish()
        return result

    result = asyncio.run(execute())
    assert result["object_count"] == 1
    assert any("create class if not exists" in item[2] for item in calls if item[0] == "POST")
    assert any("insert into /sales/customer" in item[2] for item in calls if item[0] == "POST")


def test_target_preparation_skips_known_classes_and_still_repairs_missing_fields():
    statements, updates = [], []
    class ExistingTarget:
        async def execute(self, statement):
            statements.append(statement)

        async def fetch_class_fields(self, namespace):
            return {"customer": {"id"}}

    async def connect(target, timeout):
        return ExistingTarget()

    async def report(detail):
        updates.append(detail)

    async def execute():
        sink = M3Sink({"id": 9}, transport_factory=connect)
        await sink.open(PipelineRunContext("run", 42, None, "plan", "a" * 64, _plan(), report_target_preparation=report))

    asyncio.run(execute())
    assert not any("create class if not exists /sales/customer(" in sql for sql in statements)
    assert any("alter class /sales/customer add column name" in sql for sql in statements)
    assert any("回读" in update for update in updates)


def test_m3_transport_accepts_host_port_endpoint_used_by_target_contract():
    from app.targets.m3.client import M3Transport

    seen_urls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, json={"status": "ok"})

    async def execute():
        transport = await M3Transport.connect(
            {
                "endpoint": "m3.test:19090",
                "auth_config": {
                    "company": "wecise",
                    "username": "admin",
                    "password": "admin",
                },
            },
            transport=httpx.MockTransport(handler),
        )
        try:
            assert transport.endpoint == "https://m3.test:19090"
        finally:
            await transport.close()

    asyncio.run(execute())
    assert seen_urls == ["https://m3.test:19090/mxobject/schema/class/list?id=%2F"]


def test_m3_contract_uses_class_technical_name_instead_of_display_name():
    from app.targets.m3.mql import M3MQLContract
    from app.targets.m3.schema import build_schema_ddl

    plan = _plan()
    plan["ontology"]["classes"][0].update(
        {
            "class_name": "PaperTradeRecord",
            "entity_key": "PaperTradeRecord",
            "name_en": "Paper Trade Record",
        }
    )

    contract = M3MQLContract(plan)
    shared_schema = build_schema_ddl(
        plan["ontology"]["publish_namespace"],
        plan["ontology"]["classes"],
        plan["ontology"]["relationships"],
    )

    assert set(contract.classes) == {"papertraderecord"}
    assert "/sales/papertraderecord(" in shared_schema["class_ddls"][0]
    assert contract.schema_statements() == [
        shared_schema["namespace_ddl"],
        *shared_schema["class_ddls"],
        *shared_schema["class_alter_ddls"],
        *shared_schema["edge_ddls"],
    ]


def test_m3_object_rid_accepts_pascal_case_name_en_prefix():
    from app.targets.m3.schema import m3_object_rid

    # 建模在 id_expression 里误用 name_en（PascalCase）作为类名前缀时，
    # M3 层按 snake_case 技术键归一化识别，而不是报「M3 nickname 不一致」。
    rid = m3_object_rid(
        "project_30_ontology",
        "customer_service_session",
        "project_30_ontology_CustomerServiceSession:DID1676",
    )
    assert rid == "project_30_ontology_customer_service_session:DID1676"


def test_m3_object_rid_rejects_unknown_namespace_prefix():
    from app.targets.m3.schema import M3ValueError, m3_object_rid

    with pytest.raises(M3ValueError, match="M3 nickname 不一致"):
        m3_object_rid(
            "project_30_ontology",
            "customer_service_session",
            "project_30_ontology_UnknownClass:DID1676",
        )


@pytest.mark.parametrize("rule_location", ["identity_rule", "primary_key", "source_refs"])
def test_declared_identity_prefix_is_shared_by_write_delete_relation_and_readback(rule_location):
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["publish_namespace"] = "guangdiansuo"
    rule = {"id_expression": "{namespace}_Limitation:{research_limitation.id}"}
    cls = {"class_name": "research_limitation", "attributes": []}
    cls[rule_location] = {"fields": [{"identity_rule": rule}]} if rule_location == "source_refs" else rule
    plan["ontology"]["classes"] = [cls]
    plan["ontology"]["relationships"] = [{
        "relationship_key": "related_limitations", "edge_name": "related_limitations",
        "from_class": "research_limitation", "to_class": "research_limitation",
        "materialization_status": "validated", "materialization_mode": "source_backed",
    }]
    contract = M3MQLContract(plan)
    legacy = "guangdiansuo_Limitation:L002:子项"
    canonical = "guangdiansuo_research_limitation:L002:子项"
    record = {"class_name": "research_limitation", "object_id": legacy, "values": {}}
    assert canonical in contract.object_statement(record)
    assert canonical in contract.delete_object_statement(record)
    relation = {
        "relationship_key": "related_limitations",
        "from_class": "research_limitation", "to_class": "research_limitation",
        "from_id": legacy, "to_id": legacy,
    }
    assert contract.relation_statement(relation).count(canonical) == 2
    sink = M3Sink({"id": 9, "endpoint": "http://m3.test"})
    sink._capture_relation_verification_payload(relation, contract)
    payload = next(iter(sink._relation_verification_payloads.values()))
    assert payload.source_id == payload.target_id == canonical
    # 重新同步已经规范化的 RID 必须保持不变，防止重复加前缀。
    assert contract.object_rid("research_limitation", canonical) == canonical
    # 仅声明的历史前缀放行，其他对象身份不能因此被静默挪到本类。
    with pytest.raises(ValueError, match="nickname 不一致"):
        contract.object_rid("research_limitation", "guangdiansuo_Unknown:L002")
    assert rule["id_expression"] == "{namespace}_Limitation:{research_limitation.id}"


def test_abbreviated_identity_without_published_rule_remains_rejected():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["classes"] = [{"class_name": "research_limitation", "attributes": []}]
    with pytest.raises(ValueError, match="nickname 不一致"):
        M3MQLContract(plan).object_rid("research_limitation", "sales_Limitation:L002")


def test_m3_relation_technical_names_match_m3_lowercase_persistence():
    from app.targets.m3.mql import M3MQLContract
    from app.targets.m3.schema import m3_relation_class_name

    plan = _plan()
    plan["ontology"]["classes"].append({"class_name": "Order"})
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_belongs_to_order",
        "materialization_status": "validated",
        "edge_name": "belongsTo",
        "from_class": "Customer",
        "to_class": "Order",
    }]

    contract = M3MQLContract(plan)

    assert m3_relation_class_name("belongsTo") == "belongsto"
    assert "create edge type sales.belongsto" in "\n".join(contract.schema_statements())
    assert contract.relation_statement({
        "relationship_key": "customer_belongs_to_order",
        "from_class": "Customer",
        "to_class": "Order",
        "from_id": "C-1",
        "to_id": "O-1",
    }) == "create ('sales_customer:C-1')-[:belongsto]->('sales_f_order:O-1')"


def test_m3_contract_uses_shared_reserved_identifier_for_schema_and_data():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["classes"][0].update(
        {
            "class_name": "Order",
            "entity_key": "Order",
            "name_en": "Order",
        }
    )

    contract = M3MQLContract(plan)

    assert set(contract.classes) == {"f_order"}
    assert any(
        "create class if not exists /sales/f_order(" in statement
        for statement in contract.schema_statements()
    )
    assert "insert into /sales/f_order" in contract.object_statement(
        {
            "class_name": "Order",
            "object_id": "sales_Order:O-1",
            "values": {"name": "订单 1"},
        }
    )


def test_m3_contract_requires_the_publication_plan_attribute_field_name():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    # L0/L2 契约：field_name 是 attr_key 的恒等拷贝，attr_key 本身就是技术键，
    # 单独存在即可发布，不再强制要求冗余 field_name。
    plan["ontology"]["classes"][0]["attributes"] = [{
        "attr_key": "bookingEntityId",
        "name_en": "Booking Entity ID",
        "data_type": "string",
    }]
    contract = M3MQLContract(plan)
    statements = contract.schema_statements()
    assert any("bookingentityid" in stmt for stmt in statements)

    # 两个技术键都缺失时才必须报错。
    plan["ontology"]["classes"][0]["attributes"] = [{
        "name_en": "Booking Entity ID",
        "data_type": "string",
    }]
    with pytest.raises(ValueError, match="field_name/attr_key"):
        M3MQLContract(plan)


def test_m3_contract_uses_plan_edge_name_and_canonical_class_rids():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["classes"].append({
        "class_name": "Order",
        "attributes": [{
            "attr_key": "amount",
            "field_name": "amount",
            "data_type": "double",
        }],
    })
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_places_order",
        "materialization_status": "validated",
        "edge_name": "places",
        "edge_alias": "下单",
        "from_class": "Customer",
        "to_class": "Order",
    }]

    contract = M3MQLContract(plan)

    assert "create edge type sales.places '下单'" in contract.schema_statements()
    assert contract.object_statement({
        "class_name": "Order",
        "object_id": "sales_Order:O-1",
        "values": {"amount": 19.8},
    }).endswith("values('sales_f_order:O-1',19.8)")
    assert contract.relation_statement({
        "relationship_key": "customer_places_order",
        "edge_name": "places",
        "from_class": "Customer",
        "to_class": "Order",
        "from_id": "C-1",
        "to_id": "Order:O-1",
    }) == "create ('sales_customer:C-1')-[:places]->('sales_f_order:O-1')"


def test_m3_contract_normalizes_datasource_scoped_identity_ids_once():
    from app.targets.m3.mql import M3MQLContract

    plan = _relation_plan()
    contract = M3MQLContract(plan)

    object_statement = contract.object_statement({
        "class_name": "Customer",
        "object_id": "datasource_4727_Customer:C-1",
        "values": {"name": "Ada"},
    })
    relation_statement = contract.relation_statement({
        "relationship_key": "customer_places_order",
        "from_class": "Customer",
        "to_class": "Order",
        "from_id": "datasource_4727_Customer:C-1",
        "to_id": "datasource_4727_Order:O-1",
    })

    assert "sales_customer:C-1" in object_statement
    assert "datasource_4727_Customer" not in object_statement
    assert relation_statement == (
        "create ('sales_customer:C-1')-[:places]->('sales_f_order:O-1')"
    )


def test_m3_contract_scopes_duplicate_semantic_edge_names_by_relationship_key():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["classes"].extend([
        {"class_name": "Agent"},
        {"class_name": "AgentTeam"},
        {"class_name": "Order"},
    ])
    plan["ontology"]["relationships"] = [
        {
            "relationship_key": "agent_belongs_to_team",
            "materialization_status": "validated",
            "edge_name": "belongsTo",
            "edge_alias": "归属团队",
            "from_class": "Agent",
            "to_class": "AgentTeam",
        },
        {
            "relationship_key": "after_sales_order_belongs_to",
            "materialization_status": "validated",
            "edge_name": "belongsTo",
            "edge_alias": "归属客户",
            "from_class": "Customer",
            "to_class": "Order",
        },
    ]

    contract = M3MQLContract(plan)

    assert "create edge type sales.agent_belongs_to_team" in "\n".join(contract.schema_statements())
    assert "create edge type sales.after_sales_order_belongs_to" in "\n".join(contract.schema_statements())
    assert contract.relation_statement({
        "relationship_key": "agent_belongs_to_team",
        "from_class": "Agent",
        "to_class": "AgentTeam",
        "from_id": "A-1",
        "to_id": "T-1",
    }).startswith("create ('sales_agent:A-1')-[:agent_belongs_to_team]->")


def test_m3_contract_rejects_relationship_without_plan_edge_name():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_places_order",
        "materialization_status": "validated",
        "from_class": "Customer",
        "to_class": "Order",
    }]

    with pytest.raises(ValueError, match="edge_name"):
        M3MQLContract(plan)


def test_m3_sink_treats_existing_relation_schema_as_idempotent():
    calls = []
    plan = _plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_belongs_to_region",
        "materialization_status": "validated",
        "edge_name": "belongsTo",
        "from_class": "Customer",
        "to_class": "Region",
    }]

    async def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8", "ignore")
        statement = parse_qs(body).get("mql", [""])[0]
        calls.append((request.method, statement))
        if request.method == "GET":
            return httpx.Response(200, json={"status": "ok", "message": []})
        if statement.startswith("create edge type"):
            return httpx.Response(
                500,
                json={
                    "status": "error",
                    "message": "belongsTo already exist",
                },
            )
        return httpx.Response(200, json={"status": "ok"})

    transport = httpx.MockTransport(handler)

    async def execute():
        sink = M3Sink(
            {
                "id": 9,
                "endpoint": "http://m3.test",
                "auth_config": {
                    "company": "wecise",
                    "username": "admin",
                    "password": "admin",
                },
            },
            transport_factory=lambda target, timeout: __import__(
                "app.targets.m3.client", fromlist=["M3Transport"]
            ).M3Transport.connect(target, timeout=timeout, transport=transport),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, plan)
        await sink.open(context)
        await sink.write_objects([{
            "class_name": "Customer",
            "object_id": "sales_customer:C-1",
            "values": {"name": "Ada"},
        }])
        return await sink.finish()

    result = asyncio.run(execute())

    assert result["object_count"] == 1
    assert any(statement.startswith("create edge type") for _, statement in calls)
    assert any("insert into /sales/customer" in statement for _, statement in calls)


def _relation_plan():
    plan = _plan()
    plan["ontology"]["classes"].append({
        "class_name": "Order",
        "attributes": [{
            "attr_key": "order_id",
            "field_name": "order_id",
            "data_type": "string",
        }],
    })
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_places_order",
        "materialization_status": "validated",
        "edge_name": "places",
        "edge_alias": "下单",
        "from_class": "Customer",
        "to_class": "Order",
    }]
    return plan


def test_reference_recheck_verifies_each_fanout_edge_without_schema_ddl():
    calls = []
    class Transport:
        async def execute(self, statement):
            calls.append(statement)
            return {'status': 'ok'}
        async def close(self): pass
    async def factory(*args, **kwargs): return Transport()
    async def run():
        sink = M3Sink({'id': 1}, transport_factory=factory)
        records = [{'relationship_key': 'customer_places_order', 'from_class': 'Customer', 'to_class': 'Order',
                    'from_id': 'sales_Customer:C-1', 'to_id': 'sales_Order:O-' + str(i)} for i in (1, 2)]
        plan = _relation_plan()
        plan['ontology']['relationships'][0].update(materialization_status='validated', materialization_mode='source_backed')
        context = PipelineRunContext('reference', 42, None, 'p', 'hash', plan)
        assert await sink.open_reference_recheck(context, records)
        for record in records:
            sink._capture_relation_verification_payload(record, sink.contract)
        assert len(sink._relation_verification_payloads) == 2
        assert calls == []
        await sink.abort(RuntimeError('probe finished'))
    asyncio.run(run())


def test_m3_sink_retries_eventually_visible_relation_types_and_verifies_edges():
    from app.sync_io_metrics import collect_sync_io, io_snapshot
    calls = []
    relation_attempts = 0
    plan = _relation_plan()

    class Transport(EmptySchemaTransport):
        async def execute(self, statement):
            nonlocal relation_attempts
            calls.append(statement)
            if statement.startswith("create ('sales_customer:C-1')"):
                relation_attempts += 1
                if relation_attempts < 3:
                    raise RuntimeError("relation places not exists")
            if statement.startswith("match"):
                return {
                    "status": "ok",
                    "data": [{
                        "graph": {
                            "edges": [{
                                "class": "places",
                                "source": "sales_customer:C-1",
                                    "target": "sales_f_order:O-1",
                            }],
                        },
                    }],
                }
            return {"status": "ok"}

        async def close(self):
            return None

    async def execute():
        async def transport_factory(_target, **_kwargs):
            return Transport()

        sink = M3Sink(
            {"id": 9},
            concurrency=1,
            batch_rows=1,
            transport_factory=transport_factory,
            relation_retry_delays=(0, 0, 0, 0, 0),
            relation_verify_delays=(0, 0, 0, 0),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, plan)
        await sink.open(context)
        await sink.write_relations([{
            "relationship_key": "customer_places_order",
            "from_class": "Customer",
            "to_class": "Order",
            "from_id": "C-1",
            "to_id": "O-1",
        }])
        return await sink.finish()

    with collect_sync_io():
        result = asyncio.run(execute())
        io = io_snapshot()
    assert io["target_write"]["calls"] == relation_attempts == 3
    assert io["target_readback"]["calls"] == result["relation_verification"]["request_count"]
    assert io["target_commit"]["calls"] == 0
    verification = result["relation_verification"]
    assert verification["verified"] is True
    assert verification["mode"] == "m3_match_relation_batch"
    assert verification["checked"] == verification["matched"] == 1
    assert verification["unmatched"] == 0
    sample = verification["samples"][0]
    assert sample["relation"] == "places"
    assert sample["source"] == "sales_customer:C-1"
    assert sample["target"] == "sales_f_order:O-1"
    assert sample["matched"] is True
    assert sample["edge_count"] == sample["matched_edge_count"] == 1
    assert sample["attempts"] == 1
    assert any(statement.startswith("create edge type sales.places") for statement in calls)


def test_m3_sink_rejects_unverified_relation_edges():
    from app.targets.m3.sink import M3SinkVerificationError

    class Transport(EmptySchemaTransport):
        async def execute(self, statement):
            if statement.startswith("match"):
                return {"status": "ok", "data": [{"graph": {"edges": []}}]}
            return {"status": "ok"}

        async def close(self):
            return None

    async def execute():
        async def transport_factory(_target, **_kwargs):
            return Transport()

        sink = M3Sink(
            {"id": 9},
            concurrency=1,
            batch_rows=1,
            transport_factory=transport_factory,
            relation_verify_delays=(0, 0, 0, 0),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, _relation_plan())
        await sink.open(context)
        await sink.write_relations([{
            "relationship_key": "customer_places_order",
            "from_class": "Customer",
            "to_class": "Order",
            "from_id": "C-1",
            "to_id": "O-1",
        }])
        await sink.finish()

    with pytest.raises(M3SinkVerificationError) as error:
        asyncio.run(execute())

    assert error.value.verification["verified"] is False
    assert error.value.verification["unmatched"] == 1


def test_m3_sink_verification_error_preserves_written_counts():
    from app.targets.m3.sink import M3SinkVerificationError

    error = M3SinkVerificationError(
        {"samples": [{"matched": False}], "unmatched": 1},
        object_count=12,
        relation_count=34,
    )

    assert error.object_count == 12
    assert error.relation_count == 34


def test_m3_sink_batches_exact_relation_verification_reads():
    plan = _relation_plan()
    plan["ontology"]["relationships"].append({
        "relationship_key": "customer_follows_order",
        "materialization_status": "validated",
        "edge_name": "follows",
        "edge_alias": "跟进",
        "from_class": "Customer",
        "to_class": "Order",
    })
    match_calls = []

    class Transport(EmptySchemaTransport):
        async def execute(self, statement):
            if statement.startswith("match"):
                match_calls.append(statement)
                return {
                    "status": "ok",
                    "data": [{"graph": {"edges": [
                        {
                            "class": "places",
                            "source": "sales_customer:C-1",
                            "target": "sales_f_order:O-1",
                        },
                        {
                            "class": "follows",
                            "source": "sales_customer:C-2",
                            "target": "sales_f_order:O-2",
                        },
                    ]}}],
                }
            return {"status": "ok"}

        async def close(self):
            return None

    async def execute():
        async def transport_factory(_target, **_kwargs):
            return Transport()

        sink = M3Sink(
            {"id": 9},
            batch_rows=2,
            transport_factory=transport_factory,
            relation_verify_delays=(0,),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, plan)
        await sink.open(context)
        await sink.write_relations([
            {
                "relationship_key": "customer_places_order",
                "from_class": "Customer",
                "to_class": "Order",
                "from_id": "C-1",
                "to_id": "O-1",
            },
            {
                "relationship_key": "customer_follows_order",
                "from_class": "Customer",
                "to_class": "Order",
                "from_id": "C-2",
                "to_id": "O-2",
            },
        ])
        return await sink.finish()

    result = asyncio.run(execute())

    assert len(match_calls) == 2
    assert set(match_calls) == {
        'match("sales_customer:C-1")-[:places]->("sales_f_order:O-1") with attr=(id,name,.*)',
        'match("sales_customer:C-2")-[:follows]->("sales_f_order:O-2") with attr=(id,name,.*)',
    }
    assert all('sales_customer:*' not in statement for statement in match_calls)
    verification = result["relation_verification"]
    assert verification["mode"] == "m3_match_relation_batch"
    assert verification["checked"] == verification["matched"] == 2
    assert verification["request_count"] == 2


def test_m3_sink_relation_verification_accepts_unicode_business_identity():
    plan = _relation_plan()
    match_calls = []

    class Transport(EmptySchemaTransport):
        async def execute(self, statement):
            if statement.startswith("match"):
                match_calls.append(statement)
                return {
                    "status": "ok",
                    "data": [{"graph": {"edges": [{
                        "class": "places",
                        "source": "sales_customer:\u7269\u6d41\u5ba2\u670d\u7ec4",
                        "target": "sales_f_order:O-1",
                    }]}}],
                }
            return {"status": "ok"}

        async def close(self):
            return None

    async def execute():
        async def transport_factory(_target, **_kwargs):
            return Transport()

        sink = M3Sink(
            {"id": 9},
            transport_factory=transport_factory,
            relation_verify_delays=(0,),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, plan)
        await sink.open(context)
        await sink.write_relations([{
            "relationship_key": "customer_places_order",
            "from_class": "Customer",
            "to_class": "Order",
            "from_id": "\u7269\u6d41\u5ba2\u670d\u7ec4",
            "to_id": "O-1",
        }])
        return await sink.finish()

    result = asyncio.run(execute())

    assert match_calls == [
        'match("sales_customer:\u7269\u6d41\u5ba2\u670d\u7ec4")-[:places]->("sales_f_order:O-1") with attr=(id,name,.*)'
    ]
    verification = result["relation_verification"]
    assert verification["verified"] is True
    assert verification["samples"][0]["source"] == "sales_customer:\u7269\u6d41\u5ba2\u670d\u7ec4"
    assert "\u7269\u6d41\u5ba2\u670d\u7ec4" in verification["samples"][0]["mql"]


def test_m3_sink_batches_by_source_class_without_cross_sample_graph_pairing():
    plan = _relation_plan()
    plan["ontology"]["relationships"].append({
        "relationship_key": "customer_follows_order",
        "materialization_status": "validated",
        "edge_name": "follows",
        "edge_alias": "跟进",
        "from_class": "Customer",
        "to_class": "Order",
    })
    calls = []

    class Transport(EmptySchemaTransport):
        async def execute(self, statement):
            if statement.startswith("match"):
                calls.append(statement)
                return {
                    "status": "ok",
                    "message": [{"graph": {"edges": [{
                        "class": "places",
                        "source": "sales_customer:C-1",
                        "target": "sales_f_order:O-1",
                    }]}}],
                }
            return {"status": "ok"}

        async def close(self):
            return None

    async def execute():
        async def transport_factory(_target, **_kwargs):
            return Transport()

        sink = M3Sink(
            {"id": 9},
            transport_factory=transport_factory,
            relation_verify_delays=(0,),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, plan)
        await sink.open(context)
        await sink.write_relations([
            {
                "relationship_key": "customer_places_order",
                "from_class": "Customer",
                "to_class": "Order",
                "from_id": "C-1",
                "to_id": "O-1",
            },
            {
                "relationship_key": "customer_follows_order",
                "from_class": "Customer",
                "to_class": "Order",
                "from_id": "C-2",
                "to_id": "O-2",
            },
        ])
        with pytest.raises(Exception) as error:
            await sink.finish()
        return error.value

    error = asyncio.run(execute())

    assert len(calls) == 3
    assert set(calls) == {
        'match("sales_customer:C-1")-[:places]->("sales_f_order:O-1") with attr=(id,name,.*)',
        'match("sales_customer:C-2")-[:follows]->("sales_f_order:O-2") with attr=(id,name,.*)',
    }
    assert error.verification["matched"] == 1
    assert error.verification["unmatched"] == 1
    assert error.verification["samples"][0]["matched"] is True
    assert error.verification["samples"][1]["matched"] is False


def test_m3_sink_batches_data_statements_over_the_shared_mql_contract():
    calls = []

    async def handler(request: httpx.Request) -> httpx.Response:
        body = request.content.decode("utf-8", "ignore")
        statement = parse_qs(body).get("mql", [""])[0]
        calls.append((request.method, statement))
        if request.method == "GET":
            return httpx.Response(200, json={"status": "ok", "message": []})
        return httpx.Response(200, json={"status": "ok"})

    transport = httpx.MockTransport(handler)

    async def execute():
        sink = M3Sink(
            {
                "id": 9,
                "endpoint": "http://m3.test",
                "auth_config": {
                    "company": "wecise",
                    "username": "admin",
                    "password": "admin",
                },
            },
            concurrency=2,
            batch_rows=2,
            transport_factory=lambda target, timeout: __import__(
                "app.targets.m3.client", fromlist=["M3Transport"]
            ).M3Transport.connect(target, timeout=timeout, transport=transport),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, _plan())
        await sink.open(context)
        await sink.write_objects([
            {
                "class_name": "Customer",
                "object_id": f"sales_customer:C-{index}",
                "values": {"name": f"Customer {index}"},
            }
            for index in range(5)
        ])
        return await sink.finish()

    result = asyncio.run(execute())

    data_calls = [
        statement
        for method, statement in calls
        if method == "POST" and "insert into /sales/customer" in statement
    ]
    assert result["object_count"] == 5
    assert len(data_calls) == 3
    assert data_calls[0].count("insert into /sales/customer") == 2
    assert ";\n" in data_calls[0]


def test_m3_sink_clamps_policy_overrides_to_the_inflight_resource_envelope(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "M3_WRITE_MAX_BATCH_ROWS", 1_000)
    monkeypatch.setattr(settings, "M3_WRITE_MAX_CONCURRENCY", 8)
    monkeypatch.setattr(settings, "M3_WRITE_MAX_INFLIGHT_ROWS", 2_000)

    sink = M3Sink({"id": 9}, batch_rows=100_000, concurrency=32)

    assert sink.concurrency == 8
    assert sink.batch_rows == 250
    assert sink.batch_rows * sink.concurrency == 2_000


def test_m3_sink_consumes_statement_iterators_one_concurrency_window_at_a_time():
    class Statements:
        def __init__(self):
            self.yielded = 0

        def __iter__(self):
            for index in range(20):
                self.yielded += 1
                yield f"statement-{index}"

    class Transport:
        def __init__(self, source):
            self.source = source
            self.yielded_at_first_execute = None

        async def execute(self, _statement):
            if self.yielded_at_first_execute is None:
                self.yielded_at_first_execute = self.source.yielded
            await asyncio.sleep(0)
            return {"status": "ok"}

    async def execute():
        statements = Statements()
        transport = Transport(statements)
        sink = M3Sink({"id": 9}, batch_rows=3, concurrency=2)
        await sink._execute_records("object", statements, transport)
        return transport

    transport = asyncio.run(execute())

    assert transport.yielded_at_first_execute == 6


def test_m3_sink_falls_back_to_individual_statements_when_a_batch_fails():
    calls = []

    class Transport:
        async def execute(self, statement):
            calls.append(statement)
            if "\n" in statement:
                raise RuntimeError("provider rejects multi-statement request")
            if statement == "bad":
                raise RuntimeError("invalid relation endpoint")
            return {"status": "ok"}

    async def execute():
        sink = M3Sink({"id": 9}, batch_rows=3, concurrency=1)
        await sink._execute_records(
            "relation",
            ["good-1", "bad", "good-2"],
            Transport(),
        )

    with pytest.raises(Exception) as error:
        asyncio.run(execute())

    from app.targets.m3.sink import M3SinkBatchError

    assert isinstance(error.value, M3SinkBatchError)
    assert error.value.failures == [{
        "index": 1,
        "count": 1,
        "message": "invalid relation endpoint",
        "statement": "bad",
        "retryable": False,
        "commit_unknown": False,
    }]
    assert calls == [
        "good-1;\nbad;\ngood-2;",
        "good-1",
        "bad",
        "good-2",
    ]


def test_m3_transport_treats_duplicate_http_failures_as_idempotent():
    from app.targets.m3.client import M3Transport

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"status": "ok", "message": []})
        return httpx.Response(
            409,
            json={"status": "error", "message": "relation already exists"},
        )

    transport = httpx.MockTransport(handler)

    async def execute():
        client = httpx.AsyncClient(transport=transport)
        instance = M3Transport(
            endpoint="http://m3.test",
            auth_header="Basic test",
            client=client,
        )
        try:
            return await instance.execute("create relation")
        finally:
            await instance.close()

    result = asyncio.run(execute())
    assert result["status"] == "ok"
    assert result["idempotent"] is True


def test_m3_publication_pipeline_uses_the_full_batch_concurrency_window(monkeypatch):
    from app import release_pipeline
    from app import reference_rechecks
    from app import identity_rebuild
    from unittest.mock import AsyncMock
    from contextlib import asynccontextmanager, nullcontext

    @asynccontextmanager
    async def no_target_io(*args, **kwargs):
        yield
    # 本例只校验构造时的并发窗口；数据库互斥与补偿持久化另有真实 PG 回归。
    monkeypatch.setattr(reference_rechecks, 'wait_for_target', no_target_io)
    monkeypatch.setattr(identity_rebuild, "assess_destination", AsyncMock(return_value=(None, None)))
    monkeypatch.setattr(reference_rechecks, 'recording_scope', lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(release_pipeline, "begin_scope_write", lambda *args: None)

    captured = {}
    monkeypatch.setattr(release_pipeline, "require_target_ready", lambda *_args: None)

    class FakePool:
        def __init__(self, *_args, **_kwargs):
            self.connection = object()

        def close(self):
            return None

    class FakeRepository:
        def __init__(self, _connection):
            pass

    class FakeReader:
        def __init__(self, _connection):
            pass

    class FakeOrchestrator:
        def __init__(self, *, sink_batch_size, **_kwargs):
            captured["sink_batch_size"] = sink_batch_size

        async def execute(self, **_kwargs):
            return {"status": "completed"}

    monkeypatch.setattr(release_pipeline, "PostgresSourcePool", FakePool)
    monkeypatch.setattr(release_pipeline, "PipelineStageRepository", FakeRepository)
    monkeypatch.setattr(release_pipeline, "PostgresSourceReader", FakeReader)
    monkeypatch.setattr(release_pipeline, "PipelineOrchestrator", FakeOrchestrator)
    monkeypatch.setattr(release_pipeline, "build_llm_structuring_runner", lambda _connection: None)

    result = asyncio.run(release_pipeline.execute_publication_target(
        plan={},
        target={"id": 9, "target_type": "m3"},
        project_id=42,
        release_batch_id=10,
        control_runtime=SimpleNamespace(connection=nullcontext),
    ))

    sink = M3Sink({"id": 9})
    assert result == {"status": "completed"}
    assert captured["sink_batch_size"] == sink.batch_rows * sink.concurrency


# ---------------------------------------------------------------------------
# 2026-10-09：「读不到」不等于「没有」
#
# `fetch_class_fields` 原先 `except Exception: return {}`，写入路径据此跳过补列，
# 最后由 M3 以 `field not exist` 拒绝写入——症状在写入、病因在读取（2026-09-02 事故）。
# 现在只有根清单**能证明**该命名空间不存在时才返回空映射。
# ---------------------------------------------------------------------------


def _m3_target():
    return {
        "id": 9,
        "endpoint": "http://m3.test",
        "auth_config": {"company": "wecise", "username": "admin", "password": "admin"},
    }


def _namespace_handler(root_names, *, namespace_status: int, root_calls_before_failure: int | None = None):
    """根清单固定返回 ``root_names``；具体命名空间的读取按 ``namespace_status`` 返回。

    ``root_calls_before_failure`` 用于模拟「根清单一并读不到」（前 N 次成功给 connect 用）。
    """
    state = {"root_calls": 0}

    async def handler(request: httpx.Request) -> httpx.Response:
        requested = request.url.params.get("id") or ""
        if requested == "/":
            state["root_calls"] += 1
            if (
                root_calls_before_failure is not None
                and state["root_calls"] > root_calls_before_failure
            ):
                return httpx.Response(500, json={"status": "error", "message": "root boom"})
            return httpx.Response(
                200,
                json={"status": "ok", "message": [{"name": name} for name in root_names]},
            )
        if namespace_status != 200:
            return httpx.Response(
                namespace_status,
                json={"status": "error", "message": f"class {requested} read failed"},
            )
        return httpx.Response(200, json={"status": "ok", "message": []})

    return handler


def test_m3_fetch_class_fields_raises_when_read_fails_but_namespace_exists():
    from app.targets.m3.client import M3Transport, M3TransportError

    async def execute():
        transport = await M3Transport.connect(
            _m3_target(),
            transport=httpx.MockTransport(_namespace_handler(["/sales"], namespace_status=500)),
        )
        try:
            await transport.fetch_class_fields("sales")
        finally:
            await transport.close()

    with pytest.raises(M3TransportError, match="sales"):
        asyncio.run(execute())


def test_m3_fetch_class_fields_returns_empty_only_when_root_list_confirms_absent():
    """根清单证明该命名空间不存在（本次新建）时，才允许按空处理。"""
    from app.targets.m3.client import M3Transport

    async def execute():
        transport = await M3Transport.connect(
            _m3_target(),
            transport=httpx.MockTransport(_namespace_handler(["/sales"], namespace_status=500)),
        )
        try:
            return await transport.fetch_class_fields("brand_new")
        finally:
            await transport.close()

    assert asyncio.run(execute()) == {}


def test_m3_fetch_class_fields_raises_when_root_list_also_unreadable():
    """根清单也读不到时不得降级成「没有」，否则又回到「读不到被当成空」。"""
    from app.targets.m3.client import M3Transport, M3TransportError

    async def execute():
        transport = await M3Transport.connect(
            _m3_target(),
            transport=httpx.MockTransport(
                _namespace_handler([], namespace_status=500, root_calls_before_failure=1)
            ),
        )
        try:
            await transport.fetch_class_fields("sales")
        finally:
            await transport.close()

    with pytest.raises(M3TransportError):
        asyncio.run(execute())


def test_m3_sink_records_field_reconcile_skip_when_target_has_no_classes():
    """唯一还会跳过补列的原因是「目标端没有可收敛的类字段」，必须留痕可见。"""

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"status": "ok", "message": None})
        return httpx.Response(200, json={"status": "ok"})

    async def execute():
        sink = M3Sink(
            _m3_target(),
            concurrency=2,
            transport_factory=lambda target, timeout: __import__(
                "app.targets.m3.client", fromlist=["M3Transport"]
            ).M3Transport.connect(target, timeout=timeout, transport=httpx.MockTransport(handler)),
        )
        context = PipelineRunContext("run", 42, None, "dsp-plan", "a" * 64, _plan())
        await sink.open(context)
        return list(sink.structure_skips)

    skips = asyncio.run(execute())
    assert [item["kind"] for item in skips] == ["field_reconcile_skipped"]
    assert skips[0]["namespace"] == "sales"

@pytest.mark.asyncio
async def test_m3_ambiguous_http_batch_and_duplicate_receipts():
    from app.targets.m3.client import M3Transport
    from app.targets.m3.sink import M3Sink, M3SinkBatchError
    from urllib.parse import parse_qs

    calls = []
    async def handler(request):
        statement = parse_qs(request.content.decode())["mql"][0]
        calls.append(statement)
        if statement.startswith("uncertain"):
            return httpx.Response(503, text="gateway busy")
        if statement.startswith("existing"):
            return httpx.Response(409, json={"message": "already exists"})
        return httpx.Response(200, json={"status": "ok"})

    sink = M3Sink({"id": 2, "target_type": "m3"}, concurrency=1, batch_rows=3)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        transport = M3Transport(endpoint="http://m3.test", auth_header="test", client=client)
        await sink._execute_records("object", ["existing", "fresh"], transport, count_attribute="object_count")
        assert calls[1:] == ["existing", "fresh"] and sink.object_count == 2
        calls.clear()
        with pytest.raises(M3SinkBatchError) as caught:
            await sink._execute_records("object", ["uncertain", "b", "c", "later"], transport)
        assert caught.value.commit_unknown and len(calls) == 1
