# -*- coding: utf-8 -*-
"""真机回归：在线关系型数据源（external_source）的「多表关系」在发布管道里端到端跑通。

为什么需要它：客户现场 3.2.0.0-0915 报
「来源读取器未提供关系上下文解析能力，无法执行 ds-159-ODS_ERP_PMS_ORDER 的多表关系」——
根因是在线关系型数据源的读取器没有 `resolve_relation_contexts`（只有平台持久化来源的
`PostgresSourceReader` 有）。修复分两半：平台侧新增
`POST /api/v1/data-access/internal/source-rows/{id}/relation-contexts/stream`
（`backend/services/source_relation_contexts.py`），data-sync 侧
`ExternalDatabaseSourceReader.resolve_relation_contexts` 把本批驱动行交给平台，平台在源库
做有界只读 JOIN。本脚本用**同一个外部数据源、同一份三表链数据**跑两遍：

- `legacy` 模式：把读取器的关系上下文能力摘掉（模拟修复前）→ 必须复现上面那句报错；
- `fixed` 模式：正常跑 → 3 条关系数据全部物化（SO-1→P-1、SO-1→P-2、SO-2→P-1），失败数 0。

用法（本机 Docker 栈；先备 fixture，见下）：

    docker cp data-sync-service/backend/scripts/probe_external_relation_contexts.py \
        datagov-v313-local-data-sync-backend-1:/tmp/probe.py
    docker exec -e PYTHONPATH=/app datagov-v313-local-data-sync-backend-1 python /tmp/probe.py

前置 fixture（在平台库上执行，一次性；探针不写源库/不碰业务表）：

    create schema if not exists _dsh_rel_ctx;
    create table _dsh_rel_ctx.rc_product (code text primary key, name text not null);
    create table _dsh_rel_ctx.rc_order (order_no text primary key, customer text not null);
    create table _dsh_rel_ctx.rc_order_line (id int primary key, order_no text not null, product_code text not null);
    insert into _dsh_rel_ctx.rc_product values ('P-1','螺栓'),('P-2','垫片'),('P-3','螺母');
    insert into _dsh_rel_ctx.rc_order values ('SO-1','甲公司'),('SO-2','乙公司'),('SO-3','丙公司');
    insert into _dsh_rel_ctx.rc_order_line values (1,'SO-1','P-1'),(2,'SO-1','P-2'),(3,'SO-2','P-1');

    -- 一个普通 postgresql 数据源（指向平台库 + 上面的 schema），以及三张表的 Schema 缓存
    insert into projects (id, name, work_dir, config, created_at, updated_at)
    select coalesce(max(id),0)+100000, '__dsh_rel_ctx_probe__', '/tmp/rel_ctx_probe', '{}'::json, now(), now() from projects;
    insert into data_sources (project_id, name, type, config, status)
    select id, '__dsh_rel_ctx_probe__', 'postgresql',
           json_build_object('host','postgres','port',5432,'database','datagov','user','datagov',
                             'password','<平台库口令，见 backend 容器 DATABASE_URL>','schema','_dsh_rel_ctx')::json,
           'connected'
    from projects where name = '__dsh_rel_ctx_probe__';
    insert into table_schemas (data_source_id, schema_name, table_name, table_ref, columns, semantic_metadata)
    select ds.id, '_dsh_rel_ctx', t.table_name, t.table_name, t.columns::json, '{}'::json
    from data_sources ds
    cross join (values
      ('rc_order', '[{"name":"order_no","type":"text"},{"name":"customer","type":"text"}]'),
      ('rc_order_line', '[{"name":"id","type":"int4"},{"name":"order_no","type":"text"},{"name":"product_code","type":"text"}]'),
      ('rc_product', '[{"name":"code","type":"text"},{"name":"name","type":"text"}]')
    ) as t(table_name, columns)
    where ds.name = '__dsh_rel_ctx_probe__'
    on conflict (data_source_id, schema_name, table_name) do update set columns = excluded.columns;

再用 `select id from projects where name='__dsh_rel_ctx_probe__'` 与
`select id from data_sources where name='__dsh_rel_ctx_probe__'` 取两个 id，
用环境变量 `REL_CTX_PROJECT_ID` / `REL_CTX_DATASOURCE_ID` 传给探针（默认 100488 / 530）。
"""

from __future__ import annotations

import asyncio
import os
import uuid

from app.config import settings
from app.database import PostgresRuntime
from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.staging import PipelineStageRepository
from app.publication.contracts import recompute_publication_plan_checksum
from app.sources.external_db import ExternalDatabaseSourceReader
from app.sources.postgres import PostgresSourcePool, PostgresSourceReader
from app.sources.reader_factory import build_source_reader_registry

PROJECT_ID = int(os.environ.get("REL_CTX_PROJECT_ID", "100488"))
DATASOURCE_ID = int(os.environ.get("REL_CTX_DATASOURCE_ID", "530"))
# 可选：平台探针（backend/scripts/probe_cross_hop_relation_chain.py）产出的 spec 文件。
# 给了就走「消费平台下发 spec」模式（并把 join_condition 换成诱饵，证明走的是 spec）。
SPEC_FILE = os.environ.get("REL_CTX_SPEC_FILE", "")
SCANS = [
    ("ds-530-rc_order", "rc_order"),
    ("ds-530-rc_order_line", "rc_order_line"),
    ("ds-530-rc_product", "rc_product"),
]


class RecordingSink:
    """收集写入记录的最小 sink（与 tests/test_pipeline_orchestrator.py 同形）。"""

    target_key = "recording"
    durable_across_process_restarts = True

    def __init__(self) -> None:
        self.object_batches: list = []
        self.relation_batches: list = []

    async def open(self, _context):
        return None

    async def write_objects(self, records):
        self.object_batches.append(list(records))

    async def write_relations(self, records):
        self.relation_batches.append(list(records))

    async def finish(self):
        return {"verified": True}

    async def abort(self, error):
        return None


def _plan(
    *,
    project_id: int = PROJECT_ID,
    datasource_id: int = DATASOURCE_ID,
    relation_fetch_spec: dict | None = None,
    decoy_join_condition: bool = False,
    namespace_prefix: bool = True,
) -> dict:
    """构造探针计划；`relation_fetch_spec` 非空时走「消费平台下发 spec」模式。"""

    prefix = "{namespace}_" if namespace_prefix else ""
    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": project_id,
        "ontology": {
            "publish_namespace": "relctx",
            "classes": [
                {
                    "class_name": "Order",
                    "identity_rule": {
                        "primary_source_table": "rc_order",
                        "id_expression": f"{prefix}Order:{{rc_order.order_no}}",
                    },
                },
                {
                    "class_name": "Product",
                    "identity_rule": {
                        "primary_source_table": "rc_product",
                        "id_expression": f"{prefix}Product:{{rc_product.code}}",
                    },
                },
            ],
            "relationships": [
                {
                    "relationship_key": "rel_order_product",
                    "edge_name": "relctx_order_product",
                    "from_class": "Order",
                    "to_class": "Product",
                    "materialization_status": "validated",
                    "materialization_mode": "source_backed",
                    **(
                        {"relation_fetch_spec": relation_fetch_spec}
                        if relation_fetch_spec
                        else {}
                    ),
                    "relationship_rule": {
                        # 桥接表 rc_order_line：两张非驱动表之间的边 ⇒ 需要数据面关系上下文
                        "join_condition": (
                            # 诱饵：忽略平台 spec 时这里连不到任何表 → 关系数据为 0
                            "rc_order.order_no=rc_decoy.missing"
                            if decoy_join_condition
                            else (
                                "rc_order.order_no=rc_order_line.order_no "
                                "and rc_order_line.product_code=rc_product.code"
                            )
                        ),
                        "from_id_expression": f"{prefix}Order:{{rc_order.order_no}}",
                        "to_id_expression": f"{prefix}Product:{{rc_product.code}}",
                        "materialization_driver": {
                            "side": "from",
                            "table": "rc_order",
                            "datasource_id": datasource_id,
                        },
                        "null_handling": "skip",
                        "orphan_handling": "skip",
                        "required": False,
                    },
                }
            ],
        },
        "mapping": {
            "contract": "mapping-ir-bundle/v1",
            "rules": [
                {
                    "mapping_definition_id": "map-order-customer",
                    "status": "ready",
                    "mapping_ir": {
                        "source_refs": [
                            {"datasource_id": datasource_id, "table_name": "rc_order", "field_name": "customer"}
                        ],
                        "target_ref": {"entity_key": "Order", "field_name": "customer"},
                        "execution_plan": [{"type": "clean", "params": {"trim": True}}],
                        "validation_policy": {"required_before_publish": False},
                        "error_policy": {"on_failure": "quarantine"},
                    },
                },
                {
                    "mapping_definition_id": "map-product-name",
                    "status": "ready",
                    "mapping_ir": {
                        "source_refs": [
                            {"datasource_id": datasource_id, "table_name": "rc_product", "field_name": "name"}
                        ],
                        "target_ref": {"entity_key": "Product", "field_name": "name"},
                        "execution_plan": [{"type": "clean", "params": {"trim": True}}],
                        "validation_policy": {"required_before_publish": False},
                        "error_policy": {"on_failure": "quarantine"},
                    },
                },
            ],
        },
        "sources": [
            {
                "scan_id": f"ds-{datasource_id}-{table_name}",
                "datasource_id": datasource_id,
                "table_name": table_name,
                "storage": "external_source",
            }
            for _scan_id, table_name in SCANS
        ],
        "quality_policy": {},
    }
    version_binding = {
        "ontology_id": 9,
        "ontology_version": "v2",
        "semantic_revision_id": 17,
        "mapping_bundle_id": 23,
        "semantic_revision_hash": "revision-17",
        "mapping_bundle_hash": "bundle-23",
        "release_candidate_id": 31,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "release_content_hash": "release-31",
        "release_validation_snapshot_id": 82,
        "validation_snapshot_hash": "snapshot-82",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
    }
    plan["ontology"].update(
        {
            key: version_binding[key]
            for key in (
                "ontology_id",
                "ontology_version",
                "semantic_revision_id",
                "mapping_bundle_id",
                "semantic_revision_hash",
                "mapping_bundle_hash",
                "release_candidate_id",
                "release_candidate_status",
                "release_candidate_hash",
            )
        }
    )
    plan.update(version_binding)
    plan["version_binding"] = version_binding
    return recompute_publication_plan_checksum(plan)


def _legacy_factory(real_factory):
    """模拟修复前的读取器：只有 iter_rows，没有 resolve_relation_contexts。"""

    def factory(scan):
        reader = real_factory(scan)
        if not isinstance(reader, ExternalDatabaseSourceReader):
            return reader

        class LegacyExternalReader:
            def iter_rows(self, **kwargs):
                return reader.iter_rows(**kwargs)

        return LegacyExternalReader()

    return factory


def _run(
    *,
    legacy: bool,
    plan: dict | None = None,
    project_id: int = PROJECT_ID,
) -> tuple[dict, RecordingSink]:
    plan = plan or _plan()
    schema = f"rel_ctx_probe_{uuid.uuid4().hex[:8]}"
    runtime = PostgresRuntime(settings.DATA_SYNC_DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    source_pool = PostgresSourcePool(settings.DATA_SYNC_SOURCE_DATABASE_URL, max_size=1)
    try:
        registry = build_source_reader_registry(
            postgres_reader=PostgresSourceReader(source_pool.connection),
            project_id=project_id,
            plan=plan,
            release_batch_id=None,
        )
        factory = _legacy_factory(registry.create) if legacy else registry.create
        sink = RecordingSink()
        result = asyncio.run(
            PipelineOrchestrator(
                repository=PipelineStageRepository(runtime.connection),
                source_reader_factory=factory,
                source_batch_size=100,
                sink_batch_size=100,
            ).execute(
                plan=plan,
                run_id=f"rel-ctx-probe-{'legacy' if legacy else 'fixed'}",
                release_batch_id=None,
                sink=sink,
            )
        )
        return result, sink
    finally:
        source_pool.close()
        runtime.drop_schema()
        runtime.close()


def _pair(record) -> tuple[str, str]:
    if isinstance(record, dict):
        return (str(record.get("from_id") or ""), str(record.get("to_id") or ""))
    return (str(getattr(record, "from_id", "")), str(getattr(record, "to_id", "")))


def _run_spec_mode() -> int:
    """消费平台下发的 relation_fetch_spec：诱饵 join_condition 必须被忽略，关系数据照常产出。"""

    import json

    with open(SPEC_FILE, encoding="utf-8") as handle:
        payload = json.load(handle)
    spec = payload.get("spec") or {}
    project_id = int(payload.get("project_id") or PROJECT_ID)
    datasource_id = int(payload.get("datasource_id") or DATASOURCE_ID)
    print(
        "spec 模式：",
        f"hops={len(spec.get('hops') or [])}",
        f"requires_context={spec.get('requires_data_plane_context')}",
        f"issues={[item.get('code') for item in spec.get('issues') or []]}",
    )
    plan = _plan(
        project_id=project_id,
        datasource_id=datasource_id,
        relation_fetch_spec=spec,
        decoy_join_condition=True,
        # 平台持久化的端点表达式不带 {namespace} 前缀，计划也要一致
        namespace_prefix=False,
    )
    result, sink = _run(legacy=False, plan=plan, project_id=project_id)
    pairs = sorted(_pair(record) for batch in sink.relation_batches for record in batch)
    print("spec 模式结果：", {key: result.get(key) for key in ("objects_written", "relations_written", "failure_count")})
    print("关系端点：", pairs)

    failures: list[str] = []
    if result["relations_written"] != 3:
        failures.append(f"关系数据应为 3 条，实际 {result['relations_written']}")
    if pairs != [
        ("Order:SO-1", "Product:P-1"),
        ("Order:SO-1", "Product:P-2"),
        ("Order:SO-2", "Product:P-1"),
    ]:
        failures.append(f"关系端点对不上（诱饵规则没被 spec 覆盖？）：{pairs}")
    if result["failure_count"] != 0:
        failures.append(f"失败数应为 0，实际 {result['failure_count']}: {result.get('failures')}")
    if failures:
        print("FAIL:")
        for item in failures:
            print(" -", item)
        return 1
    print("PASS: data-sync 用平台下发的 relation_fetch_spec 跑通跨跳关系（诱饵 join_condition 被忽略）")
    return 0


def main() -> int:
    if SPEC_FILE:
        return _run_spec_mode()

    failures: list[str] = []

    try:
        _run(legacy=True)
        failures.append("legacy 模式本应报「来源读取器未提供关系上下文解析能力」，却跑通了")
    except Exception as exc:  # noqa: BLE001 - 就是要复现现场那句报错
        message = str(exc)
        print("legacy 报错：", message)
        if "关系上下文解析能力" not in message:
            failures.append(f"legacy 模式报错不是预期那句：{message}")

    result, sink = _run(legacy=False)
    print("fixed 结果：", {key: result.get(key) for key in ("objects_written", "relations_written", "failure_count")})
    pairs = sorted(_pair(record) for batch in sink.relation_batches for record in batch)
    print("关系端点：", pairs)
    if result["relations_written"] != 3:
        failures.append(f"关系数据应为 3 条，实际 {result['relations_written']}")
    if pairs != [
        ("relctx_Order:SO-1", "relctx_Product:P-1"),
        ("relctx_Order:SO-1", "relctx_Product:P-2"),
        ("relctx_Order:SO-2", "relctx_Product:P-1"),
    ]:
        failures.append(f"关系端点对不上：{pairs}")
    if result["failure_count"] != 0:
        failures.append(f"失败数应为 0，实际 {result['failure_count']}: {result.get('failures')}")

    if failures:
        print("FAIL:")
        for item in failures:
            print(" -", item)
        return 1
    print("PASS: 在线关系型数据源的多表关系在发布管道里端到端物化成功（修复前报错、修复后 3 条关系）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
