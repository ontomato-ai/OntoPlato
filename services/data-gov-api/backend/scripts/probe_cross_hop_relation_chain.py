# -*- coding: utf-8 -*-
"""真机探针（平台侧）：跨跳关系从「关系校验 → 发布计划关系门禁 → relation_fetch_spec 下发」全链。

为什么需要它：客户现场报「来源读取器未提供关系上下文解析能力」的形态是**驱动表是端点对象、
中间关联表承担第二跳**。执行层补齐后，上游还有门禁（关系校验的可生成性、发布计划的关系物化、
spec 下发文案）必须与执行层同口径，本探针逐段验证这条链：

1. 关系校验（真实读在线库受控样本）→ `passed=True` / `materialization_status=validated`；
2. 发布计划的关系物化门禁（`data_sync_publication_plan._relationship_materialization_blockers`）→ 无阻断；
3. 计划实际下发的 `relation_fetch_spec`（`attach_relation_fetch_specs` + 可读性判定）→ 两条跳、
   `issues=[]`、`requires_data_plane_context=True`。

用法（本机 Docker 栈，backend 容器内执行；平台库口令取自 backend 容器 `DATABASE_URL`）：

    docker cp backend/scripts/probe_cross_hop_relation_chain.py \\
        datagov-v313-local-backend-1:/tmp/probe_chain.py
    docker exec -e REL_CTX_DB_PASSWORD=<平台库口令> datagov-v313-local-backend-1 \\
        python /tmp/probe_chain.py

产出：`/tmp/rel_ctx_spec.json`（计划实际下发的 spec）。把它拷进 data-sync 容器后，用
`data-sync-service/backend/scripts/probe_external_relation_contexts.py` 的 `spec` 模式验证
「data-sync 用平台下发的 spec 跑出关系数据」。探针自带 fixture 清理，不留现场数据。

注意：脚本会创建/删除一次性项目 `__dsh_rel_ctx_probe__` 与隔离 schema `_dsh_rel_ctx`（只读业务无关）。
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid

from sqlalchemy import select, text

from app.database import AsyncSessionLocal
from app.models import DataSource, OntologyEntity, OntologyModel, OntologyRelationship, Project, TableSchema
from services.data_sync_publication_plan import _relationship_materialization_blockers
from services.ontology_repository import OntologyRepository
from services.relation_context_capability import (
    resolvable_relationship_rule_keys,
)
from services.relation_fetch_spec import attach_relation_fetch_specs

PASSWORD = os.environ.get("REL_CTX_DB_PASSWORD", "")
SCHEMA = "_dsh_rel_ctx"
SPEC_OUT = "/tmp/rel_ctx_spec.json"

FIXTURE_SQL = f"""
create schema if not exists {SCHEMA};
drop table if exists {SCHEMA}.rc_order_line;
drop table if exists {SCHEMA}.rc_order;
drop table if exists {SCHEMA}.rc_product;
create table {SCHEMA}.rc_product (code text primary key, name text not null);
create table {SCHEMA}.rc_order (order_no text primary key, customer text not null);
create table {SCHEMA}.rc_order_line (id int primary key, order_no text not null, product_code text not null);
insert into {SCHEMA}.rc_product values ('P-1','螺栓'),('P-2','垫片'),('P-3','螺母');
insert into {SCHEMA}.rc_order values ('SO-1','甲公司'),('SO-2','乙公司'),('SO-3','丙公司');
insert into {SCHEMA}.rc_order_line values (1,'SO-1','P-1'),(2,'SO-1','P-2'),(3,'SO-2','P-1');
delete from table_schemas where data_source_id in (select id from data_sources where name = '__dsh_rel_ctx_probe__');
delete from data_sources where name = '__dsh_rel_ctx_probe__';
delete from projects where name = '__dsh_rel_ctx_probe__';
"""


async def _setup_fixture(db):
    for statement in [item.strip() for item in FIXTURE_SQL.split(";") if item.strip()]:
        await db.execute(text(statement))
    suffix = uuid.uuid4().hex
    project = Project(name="__dsh_rel_ctx_probe__", work_dir=f"/tmp/rel-ctx-{suffix}")
    db.add(project)
    await db.flush()
    datasource = DataSource(
        project_id=project.id,
        name="__dsh_rel_ctx_probe__",
        type="postgresql",
        config={
            "host": "postgres",
            "port": 5432,
            "database": "datagov",
            "user": "datagov",
            "password": PASSWORD,
            "schema": SCHEMA,
        },
    )
    db.add(datasource)
    await db.flush()
    columns = {
        "rc_order": [{"name": "order_no", "type": "text"}, {"name": "customer", "type": "text"}],
        "rc_order_line": [
            {"name": "id", "type": "int4"},
            {"name": "order_no", "type": "text"},
            {"name": "product_code", "type": "text"},
        ],
        "rc_product": [{"name": "code", "type": "text"}, {"name": "name", "type": "text"}],
    }
    for table_name, table_columns in columns.items():
        db.add(
            TableSchema(
                data_source_id=datasource.id,
                schema_name=SCHEMA,
                table_name=table_name,
                table_ref=table_name,
                columns=table_columns,
                semantic_metadata={},
            )
        )
    ontology = OntologyModel(
        project_id=project.id,
        namespace=f"relctx_{suffix[:8]}",
        status="draft",
        model_json={},
    )
    db.add(ontology)
    await db.flush()
    db.add_all([
        OntologyEntity(
            project_id=project.id,
            ontology_id=ontology.id,
            entity_key="Order",
            name_zh="订单",
            name_en="Order",
            source_refs=[{
                "datasource_id": datasource.id,
                "table_name": "rc_order",
                "identity_rule": {
                    "primary_source_table": "rc_order",
                    "source_key_fields": ["order_no"],
                    "id_expression": "Order:{rc_order.order_no}",
                },
            }],
        ),
        OntologyEntity(
            project_id=project.id,
            ontology_id=ontology.id,
            entity_key="Product",
            name_zh="产品",
            name_en="Product",
            source_refs=[{
                "datasource_id": datasource.id,
                "table_name": "rc_product",
                "identity_rule": {
                    "primary_source_table": "rc_product",
                    "source_key_fields": ["code"],
                    "id_expression": "Product:{rc_product.code}",
                },
            }],
        ),
    ])
    await db.flush()
    relationship = {
        "relationship_key": "rel_order_product",
        "source_entity_key": "Order",
        "target_entity_key": "Product",
        "predicate_zh": "使用",
        "predicate_en": "uses",
        "materialization_mode": "source_backed",
        "relationship_rule": {
            # 驱动表是端点 rc_order：第二跳 rc_order_line → rc_product 不含驱动表
            "join_condition": (
                "rc_order.order_no = rc_order_line.order_no "
                "AND rc_order_line.product_code = rc_product.code"
            ),
            "from_id_expression": "Order:{rc_order.order_no}",
            "to_id_expression": "Product:{rc_product.code}",
            "materialization_driver": {
                "side": "from",
                "table": "rc_order",
                "datasource_id": datasource.id,
            },
            "orphan_handling": "skip",
        },
        "source_field_refs": [
            {"datasource_id": datasource.id, "table_name": "rc_order", "field_name": "order_no"},
            {"datasource_id": datasource.id, "table_name": "rc_order_line", "field_name": "order_no"},
            {"datasource_id": datasource.id, "table_name": "rc_order_line", "field_name": "product_code"},
            {"datasource_id": datasource.id, "table_name": "rc_product", "field_name": "code"},
        ],
    }
    await OntologyRepository(db).create_relationship(
        project_id=project.id, ontology_id=ontology.id, relationship=relationship
    )
    await db.commit()
    return project, datasource, ontology


async def main() -> int:
    failures: list[str] = []
    if not PASSWORD:
        print("FAIL: 需要 REL_CTX_DB_PASSWORD（平台库口令，取自 backend 容器 DATABASE_URL）")
        return 1
    async with AsyncSessionLocal() as db:
        project, datasource, ontology = await _setup_fixture(db)
        repo = OntologyRepository(db)

        # ① 关系校验（真机：真实读在线库样本）
        result = await repo.validate_relationship(
            project_id=project.id,
            ontology_id=ontology.id,
            relationship_key="rel_order_product",
        )
        print("validate:", {k: result.get(k) for k in ("passed", "materialization_status")})
        print("issues:", [item.get("code") for item in (result.get("issues") or [])])
        if result.get("passed") is not True:
            failures.append(f"关系校验未通过：{result.get('issues')}")

        row = await db.scalar(
            select(OntologyRelationship).where(
                OntologyRelationship.project_id == project.id,
                OntologyRelationship.ontology_id == ontology.id,
                OntologyRelationship.relationship_key == "rel_order_product",
            )
        )
        entity_keys = {
            int(entity.id): str(entity.entity_key)
            for entity in (
                await db.execute(
                    select(OntologyEntity).where(OntologyEntity.ontology_id == ontology.id)
                )
            ).scalars().all()
        }
        relationship_payload = {
            "relationship_key": row.relationship_key,
            "from_class": entity_keys.get(int(row.source_entity_id or 0), "Order"),
            "to_class": entity_keys.get(int(row.target_entity_id or 0), "Product"),
            "materialization_mode": row.materialization_mode or "source_backed",
            "materialization_status": row.materialization_status,
            "relationship_rule": row.relationship_rule or {},
        }
        snapshot = {
            "publish_namespace": ontology.namespace,
            "classes": [
                {"class_name": "Order", "identity_rule": {"primary_source_table": "rc_order"}},
                {"class_name": "Product", "identity_rule": {"primary_source_table": "rc_product"}},
            ],
            "relationships": [relationship_payload],
        }

        # ② 发布计划的关系物化门禁（真实函数）
        blockers = _relationship_materialization_blockers(snapshot)
        print("plan blockers:", [item.get("code") for item in blockers])
        if blockers:
            failures.append(f"发布计划仍被关系门禁拦住：{blockers}")

        # ③ relation_fetch_spec 下发（platform → data-sync）
        resolvable = await resolvable_relationship_rule_keys(
            db,
            project_id=project.id,
            rules={"rel_order_product": row.relationship_rule or {}},
        )
        print("context resolvable keys:", sorted(resolvable))
        if "rel_order_product" not in resolvable:
            failures.append("可解析性判定没把这条关系算作数据面可读")
        attached = attach_relation_fetch_specs(
            dict(snapshot),
            context_resolvable_relationship_keys=sorted(resolvable),
        )["relationships"][0]["relation_fetch_spec"]
        print("attached spec:", json.dumps({
            "hops": attached.get("hops"),
            "issues": [item.get("code") for item in attached.get("issues") or []],
            "requires_data_plane_context": attached.get("requires_data_plane_context"),
            "driver": attached.get("driver"),
        }, ensure_ascii=False))
        if attached.get("issues"):
            failures.append(f"平台下发的 spec 仍带规则问题：{attached.get('issues')}")
        if not attached.get("requires_data_plane_context"):
            failures.append("spec 没有标记需要数据面上下文")
        if len(attached.get("hops") or []) != 2:
            failures.append(f"spec hops 不是两条连接子句：{attached.get('hops')}")

        with open(SPEC_OUT, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    # 用**计划实际下发的** spec（attach 产物）喂给 data-sync 管道探针
                    "spec": attached,
                    "attached_spec": attached,
                    "project_id": project.id,
                    "datasource_id": datasource.id,
                    "namespace": ontology.namespace,
                },
                handle,
                ensure_ascii=False,
                indent=2,
            )
        print("wrote:", SPEC_OUT)

        # 自带清理：探针不留现场项目/数据源/本体与隔离 schema（spec 文件留着给 data-sync 侧用）
        await db.rollback()
        for statement in (
            "delete from ontology_relationships where ontology_id in "
            "(select id from ontology_models where project_id in "
            "(select id from projects where name = '__dsh_rel_ctx_probe__'))",
            "delete from ontology_entities where ontology_id in "
            "(select id from ontology_models where project_id in "
            "(select id from projects where name = '__dsh_rel_ctx_probe__'))",
            "delete from ontology_models where project_id in "
            "(select id from projects where name = '__dsh_rel_ctx_probe__')",
            "delete from table_schemas where data_source_id in "
            "(select id from data_sources where name = '__dsh_rel_ctx_probe__')",
            "delete from data_sources where name = '__dsh_rel_ctx_probe__'",
            "delete from projects where name = '__dsh_rel_ctx_probe__'",
            f"drop schema if exists {SCHEMA} cascade",
        ):
            await db.execute(text(statement))
        await db.commit()

    if failures:
        print("FAIL:")
        for item in failures:
            print(" -", item)
        return 1
    print("PASS: 跨跳关系在平台侧校验通过、发布计划不拦、spec 带两条跳且标记需要数据面上下文")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))


