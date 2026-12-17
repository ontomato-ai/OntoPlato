from types import SimpleNamespace

from app.targets.sql.index_policy import build_index_intent
from app.targets.sql.model import SQLColumn, SQLForeignKey, SQLTable, SQLTargetModel


def _sink(model, *, target_type="postgresql", config=None):
    return SimpleNamespace(
        target_type=target_type,
        schema="public",
        model=model,
        target={"id": 3, "endpoint": "postgresql://localhost/db",
                "auth_config": {"password": "private"}, "config": config or {}},
    )


def test_plan_only_covers_foreign_keys_and_skips_primary_prefix():
    """主键左前缀已经能支撑反查；另一个方向才需要补单列索引。"""
    link = SQLTable(
        "orders_items_link",
        {"orders_id": SQLColumn("orders_id", "string"), "items_id": SQLColumn("items_id", "string")},
        primary_key=("orders_id", "items_id"),
        foreign_keys=[
            SQLForeignKey("fk_source", "orders_id", ("orders", "object_id")),
            SQLForeignKey("fk_target", "items_id", ("items", "object_id")),
        ],
        kind="many_to_many_link",
    )
    sink = _sink(SQLTargetModel({"orders_items_link": link}))
    intent = build_index_intent(sink, authoritative=True)
    assert [entry["columns"] for entry in intent["indexes"]] == [["items_id"]]
    assert intent["warnings"] == []
    assert intent["authoritative"] is True
    assert "private" not in str(intent)


def test_plan_skips_unique_columns_and_reports_missing_fk_column():
    """唯一列自带唯一索引，不再重复建；外键列不在表里要显式告警。"""
    table = SQLTable(
        "accounts",
        {"object_id": SQLColumn("object_id", "string"),
         "owner_id": SQLColumn("owner_id", "string", False, unique=True),
         "parent_id": SQLColumn("parent_id", "string")},
        primary_key=("object_id",),
        foreign_keys=[
            SQLForeignKey("fk_owner", "owner_id", ("people", "object_id")),
            SQLForeignKey("fk_parent", "parent_id", ("accounts", "object_id")),
            SQLForeignKey("fk_ghost", "ghost_id", ("accounts", "object_id")),
        ],
    )
    sink = _sink(SQLTargetModel({"accounts": table}))
    intent = build_index_intent(sink, authoritative=True)
    assert [entry["columns"] for entry in intent["indexes"]] == [["parent_id"]]
    assert intent["warnings"] == [{"table": "accounts", "column": "ghost_id", "code": "foreign_key_column_missing"}]
    # 有告警时不允许清理：计划不完整就不能 prune。
    assert intent["authoritative"] is False


def test_plan_ignores_custom_index_declarations():
    """自定义索引的声明点在本体层，目标配置里写了也不生效，但仍可保存旧配置。"""
    table = SQLTable(
        "orders",
        {"object_id": SQLColumn("object_id", "string"), "customer_id": SQLColumn("customer_id", "string"),
         "amount": SQLColumn("amount", "numeric(18,2)")},
        primary_key=("object_id",),
        foreign_keys=[SQLForeignKey("fk_customer", "customer_id", ("customers", "object_id"))],
    )
    sink = _sink(SQLTargetModel({"orders": table}),
                 config={"index_maintenance": {"indexes": {"orders": [["amount"]]}}})
    intent = build_index_intent(sink, authoritative=True)
    assert [entry["columns"] for entry in intent["indexes"]] == [["customer_id"]]


def test_plan_stops_at_global_budget_and_reports_it(monkeypatch):
    """计划随同步结果持久化，必须封顶；超限时必须同时放弃清理资格。"""
    from app.targets.sql import index_policy

    tables = {
        f"t{index}": SQLTable(
            f"t{index}",
            {"object_id": SQLColumn("object_id", "string"), "ref": SQLColumn("ref", "string")},
            primary_key=("object_id",),
            foreign_keys=[SQLForeignKey(f"fk{index}", "ref", ("objects", "object_id"))],
        )
        for index in range(4)
    }
    monkeypatch.setattr(index_policy, "_MAX_INDEXES_TOTAL", 2)
    intent = index_policy.build_index_intent(_sink(SQLTargetModel(tables)), authoritative=True)
    assert len(intent["indexes"]) == 2
    assert [entry["table"] for entry in intent["indexes"]] == ["t0", "t1"]
    assert {"code": "index_budget_exceeded_total"} in intent["warnings"]
    assert intent["authoritative"] is False


def test_index_policy_validation_rejects_custom_indexes_and_bad_times():
    from app.targets.sql.index_policy import validate_index_maintenance_policy

    assert validate_index_maintenance_policy(None) == []
    assert validate_index_maintenance_policy(False) == []
    assert validate_index_maintenance_policy({"enabled": True, "prune": False}) == []
    assert validate_index_maintenance_policy({"enabled": True, "prune": False, "indexes": {}}) == []
    assert validate_index_maintenance_policy({"enabled": "yes"})
    assert validate_index_maintenance_policy({"lock_timeout_seconds": 0})
    assert validate_index_maintenance_policy({"statement_timeout_seconds": True})
    assert validate_index_maintenance_policy({"allow_offline_drop": "yes"})
    # 非空自定义索引一律拒绝：这一版只自动维护主键与外键方向索引。
    assert validate_index_maintenance_policy({"indexes": {"orders": [["customer_id"]]}})


def test_target_failure_messages_are_actionable_and_redacted():
    """错误要能落地成动作，且不能把 DSN 里的密码带出去。"""
    from app.target_index_planning import describe_target_failure

    schema = describe_target_failure(ValueError("PostgreSQL schema 名称不能为空或包含控制字符"))
    assert schema["code"] == "schema_invalid"
    assert schema["action"] == "edit"
    assert "ValueError" not in schema["message"]

    auth = describe_target_failure(
        RuntimeError('password authentication failed for user "demo" password=secret123')
    )
    assert auth["code"] == "auth_failed"
    assert "secret123" not in str(auth)

    net = describe_target_failure(RuntimeError("could not connect to server: Connection refused"))
    assert net["code"] == "unreachable"

    unknown = describe_target_failure(RuntimeError(""))
    assert unknown["code"] == "unknown"
    assert unknown["message"] == "读取目标库失败"
