"""回归：关系外键列在对象写入时必须跳过，由关系写入物化成对象 RID。

真实缺陷（项目 50）：customer_service_session.customer_id 既是 direct 属性列，
又是 customer_initiates_customer_service_session 关系的外键（引用 customer.object_id）。
对象写入时把源字段原始值（CU005320）直接写进外键列，违反外键约束
（object_id 是 project_50_ontology_Customer:CU005320 而非 CU005320）。
修复：_write_object 排除「关系外键列」，这些列由 _write_relation 更新为 RID。
"""
import pytest

from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import relation_rid_column


class RecordingConnection:
    def __init__(self):
        self.sql = []
        self.params = []
        self.commit_called = False
        self.rollback_called = False
        self.closed = False

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
        self.params.append(params)

    def fetchall(self):
        # 生产契约要求元数据回读失败必须上抛（见 `targets/sql/base.py`），
        # 所以替身必须实现 `fetchall`；不认识的回读按"目标库暂无表"返回空。
        return []

    def close(self):
        self.closed = True

    def commit(self):
        self.commit_called = True

    def rollback(self):
        self.rollback_called = True


def target(target_type):
    return {
        "id": 9,
        "target_type": target_type,
        "endpoint": "db.example.com:5432",
        "auth_config": {"username": "writer", "password": "secret"},
        "config": {"database": "analytics"},
    }


def plan_with_fk_attribute():
    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "Customer", "class_name": "Customer", "name_zh": "客户",
                 "attributes": [{"field_name": "name", "data_type": "string"}]},
                # Order 同时拥有 customer_id 属性列（direct 映射），且被关系外键复用
                {"entity_key": "Order", "class_name": "Order", "name_zh": "订单",
                 "attributes": [
                     {"field_name": "amount", "data_type": "decimal"},
                     {"field_name": "customer_id", "data_type": "string"},
                 ]},
            ],
            "relationships": [{"relationship_key": "customer_places_order", "from_class": "Customer",
                               "to_class": "Order", "cardinality": "one_to_many", "predicate_zh": "下单",
                               "edge_name": "places",
                               # 平台只物化「已验证」的关系：`publication/context.py` 会对未带
                               # materialization_status 的 source_backed 关系直接报错
                               # （该字段后来成为必需项，本 fixture 补齐后回归才真正跑得起来）。
                               "materialization_mode": "source_backed",
                               "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}]}],
        },
    }


@pytest.mark.parametrize("sink_cls,target_type", [(MySQLSink, "mysql"), (PostgreSQLSink, "postgresql")])
@pytest.mark.asyncio
async def test_write_object_preserves_business_key_and_relation_updates_only_its_rid(sink_cls, target_type):
    from app.targets.base import PipelineRunContext

    connection = RecordingConnection()
    sink = sink_cls(target(target_type), connection_factory=lambda _target: connection)
    context = PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan_with_fk_attribute())

    await sink.open(context)
    await sink.write_objects([
        {"class_name": "Order", "object_id": "sales_Order:O-1",
         "values": {"amount": "99.5", "customer_id": "CU001"}},
    ])
    await sink.write_relations([
        {"relationship_key": "customer_places_order", "from_class": "Customer", "to_class": "Order",
         "from_id": "sales_Customer:CU001", "to_id": "sales_Order:O-1"},
    ])
    await sink.finish()

    # 业务字段原样写入；关系 RID 由关系阶段单独写入。
    insert_statements = [s for s in connection.sql if "INSERT INTO" in s and "order" in s.lower()]
    assert insert_statements, f"缺少 order 对象 INSERT：{connection.sql}"
    for statement in insert_statements:
        assert "customer_id" in statement
        assert relation_rid_column("customer_places_order") not in statement

    # 关系 UPDATE 必须把外键列更新为对象 RID（不是原始值）
    update_statements = [s for s in connection.sql if "UPDATE" in s]
    assert update_statements, f"缺少关系 UPDATE：{connection.sql}"
    relation_update = [s for s in update_statements if relation_rid_column("customer_places_order") in s]
    assert relation_update, f"关系 UPDATE 未更新 customer_id：{connection.sql}"
