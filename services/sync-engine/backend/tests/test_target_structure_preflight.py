"""目标结构预检的分级判据（2026-11-25 项目 52 故障后新增）。

这些用例锁的是「什么能自动、什么必须人工」这条线：改动前先跑一遍，
避免以后有人图省事把 review 项放进 auto 里。
"""

import asyncio
from unittest.mock import AsyncMock

import pytest

from app.targets.structure_preflight import analyze_structure


def _analyze(tables, snapshot, primary_keys=None):
    return analyze_structure(
        tables=tables,
        attribute_columns={},
        primary_keys=primary_keys or {},
        snapshot=snapshot,
        row_count=snapshot.get("row_count"),
    )


def test_ready_when_target_matches_model():
    report = _analyze(
        {"room": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["room"],
            "columns": {"room": {"object_id": {"data_type": "text", "length": None,
                                               "nullable": False, "default": None}}},
            "primary_keys": {"room": ["object_id"]},
            "foreign_keys": [],
        },
        primary_keys={"room": ["object_id"]},
    )
    assert report["status"] == "ready"
    assert report["counts"] == {"auto": 0, "review": 0, "info": 0, "pending_sync": 0}
    assert report["hint"] == "目标结构已就绪"


def test_legacy_business_column_fk_is_auto_migratable():
    report = _analyze(
        {"alarm": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["alarm"],
            "columns": {"alarm": {"object_id": {"data_type": "text", "length": None,
                                                "nullable": False, "default": None}}},
            "primary_keys": {"alarm": ["object_id"]},
            "foreign_keys": [
                {"name": "fk_alarm_alarm_based_on_alarm_config", "table": "alarm",
                 "column": "alarm_config_id", "ref_table": "alarm_config"},
            ],
        },
        primary_keys={"alarm": ["object_id"]},
    )
    assert report["status"] == "upgrade_required"
    assert [item["code"] for item in report["auto"]] == ["legacy_relation_fk"]
    assert "旧版关系外键" in report["hint"]


def test_v2_rid_foreign_keys_are_not_treated_as_legacy():
    report = _analyze(
        {"alarm": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["alarm"],
            "columns": {"alarm": {"object_id": {"data_type": "text", "length": None,
                                                "nullable": False, "default": None}}},
            "primary_keys": {"alarm": ["object_id"]},
            "foreign_keys": [
                {"name": "fk_rid_1234", "table": "alarm",
                 "column": "rid_1234", "ref_table": "alarm_config"},
            ],
        },
        primary_keys={"alarm": ["object_id"]},
    )
    assert report["status"] == "ready"


def test_extra_not_null_column_blocks_insert_and_is_auto_fixable():
    """52 的 alarm_config.id：模型里已经没有这一列，目标却 NOT NULL 无默认。"""

    report = _analyze(
        {"alarm_config": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["alarm_config"],
            "columns": {"alarm_config": {
                "object_id": {"data_type": "text", "length": None,
                              "nullable": False, "default": None},
                "id": {"data_type": "text", "length": None,
                       "nullable": False, "default": None},
            }},
            "primary_keys": {"alarm_config": ["object_id"]},
            "foreign_keys": [],
        },
        primary_keys={"alarm_config": ["object_id"]},
    )
    assert report["status"] == "upgrade_required"
    assert [item["code"] for item in report["auto"]] == ["extra_not_null_column"]
    assert report["auto"][0]["column"] == "id"


def test_historical_nullable_column_is_info_only():
    report = _analyze(
        {"room": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["room"],
            "columns": {"room": {
                "object_id": {"data_type": "text", "length": None,
                              "nullable": False, "default": None},
                "room_id": {"data_type": "text", "length": None,
                            "nullable": True, "default": None},
            }},
            "primary_keys": {"room": ["object_id"]},
            "foreign_keys": [],
        },
        primary_keys={"room": ["object_id"]},
    )
    assert report["status"] == "ready"
    assert [item["code"] for item in report["info"] if item["code"] == "extra_column"]
    assert report["counts"]["auto"] == 0


def test_pk_mismatch_requires_manual_review():
    report = _analyze(
        {"room": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["room"],
            "columns": {"room": {
                "object_id": {"data_type": "text", "length": None,
                              "nullable": False, "default": None},
                "id": {"data_type": "text", "length": None,
                       "nullable": True, "default": None},
            }},
            "primary_keys": {"room": ["id"]},
            "foreign_keys": [],
        },
        primary_keys={"room": ["object_id"]},
    )
    assert report["status"] == "manual_review"
    assert any(item["code"] == "pk_mismatch" for item in report["review"])


def test_missing_table_is_left_to_the_sync_not_to_the_migrator():
    """新类第一次同步时目标没有表是正常状态，不该让用户先点一次「升级」。"""

    report = _analyze(
        {"new_table": {"object_id": {"type": "text", "nullable": False}}},
        {"tables": [], "columns": {}, "primary_keys": {}, "foreign_keys": []},
    )
    assert report["status"] == "ready"
    assert report["counts"]["auto"] == 0
    assert report["pending_sync"][0]["code"] == "missing_table"


def test_model_allows_null_but_target_not_null_is_auto():
    report = _analyze(
        {"room": {"name": {"type": "text", "nullable": True}}},
        {
            "tables": ["room"],
            "columns": {"room": {"name": {"data_type": "text", "length": None,
                                          "nullable": False, "default": None}}},
            "primary_keys": {},
            "foreign_keys": [],
        },
    )
    assert report["status"] == "upgrade_required"
    assert report["auto"][0]["code"] == "nullable_tighten"

def test_missing_primary_key_on_existing_table_requires_review():
    """目标表在、但没主键：关系外键建不起来（本机 mig_demo 实测踩到）。"""

    report = _analyze(
        {"tag": {"object_id": {"type": "text", "nullable": False}}},
        {
            "tables": ["tag"],
            "columns": {"tag": {"object_id": {"data_type": "text", "length": None,
                                              "nullable": False, "default": None}}},
            "primary_keys": {},
            "foreign_keys": [],
        },
        primary_keys={"tag": ["object_id"]},
    )
    assert report["status"] == "manual_review"
    assert report["review"][0]["code"] == "pk_mismatch"
    assert "缺少主键" in report["review"][0]["detail"]


def test_plan_error_classification_does_not_send_users_to_republish_for_code_bugs():
    """154 的真实现场：列名冲突被误标成「计划过旧，重新发布」。"""

    from app.targets.structure_preflight import classify_plan_error

    republish = classify_plan_error("sql_relation_projection_upgrade_required: create a new release")
    assert republish["code"] == "plan_outdated"

    code_issue = classify_plan_error("sql_attribute_column_collision: alarm_knowledge_match.object_id -> object_id")
    assert code_issue["code"] == "plan_compile_failed"
    assert "重新发布" not in code_issue["hint"]


@pytest.mark.parametrize(
    "class_specs, code, attribute, column, conflicting_name",
    [
        ([("PurchaseOrder", ["OBJECT_ID"])], "sql_reserved_column_name", "OBJECT_ID", "object_id", ""),
        ([("PurchaseOrder", ["OrderCode", "order_code"])],
         "sql_attribute_column_collision", "order_code", "order_code", "OrderCode"),
        ([("PurchaseOrder", []), ("purchase_order", [])],
         "sql_class_table_collision", "", "", "PurchaseOrder"),
    ],
)
def test_preflight_identifies_conflicting_sql_names_before_connecting(
    monkeypatch, class_specs, code, attribute, column, conflicting_name,
):
    from app import main

    plan = {"plan_checksum": "conflict", "ontology": {"classes": [
        {"entity_key": entity, "attributes": [{"field_name": name} for name in attributes]}
        for entity, attributes in class_specs
    ]}}
    monkeypatch.setattr(main, "get_target_detail", lambda *_: {"target_type": "postgresql"})

    def must_not_connect(*_):
        pytest.fail("preflight connected to the database despite the plan conflict")

    monkeypatch.setattr(main, "_postgresql_structure_snapshot", must_not_connect)
    report = asyncio.run(main._target_structure_report(52, 88, plan=plan, refresh=True)).data
    assert report["status"] == "manual_review"
    assert report["code"] == code
    assert report["auto"] == []
    (finding,) = report["review"]
    assert finding["table"] == "purchase_order"
    assert finding["column"] == column
    assert finding["attribute"] == attribute
    assert finding["physical_name"] == (column or "purchase_order")
    assert "技术键" in finding["action"] and "重新发布" in finding["action"]
    assert (attribute or "purchase_order") in finding["detail"]
    if conflicting_name:
        assert conflicting_name in finding["detail"]


def test_preflight_reports_attribute_using_generated_relation_column(monkeypatch):
    from app import main
    from app.targets.sql.model import SQL_RELATION_PROJECTION_CONTRACT, relation_rid_column

    relation_key = "order_customer"
    physical = relation_rid_column(relation_key)
    attribute = f"_{physical}_"
    plan = {"plan_checksum": "conflict", "ontology": {
        "sql_relation_projection_contract": SQL_RELATION_PROJECTION_CONTRACT,
        "classes": [{"entity_key": "Order", "attributes": [{"attr_key": attribute}]},
                    {"entity_key": "Customer"}],
        "relationships": [{"relationship_key": relation_key, "from_class": "Order",
                           "to_class": "Customer", "cardinality": "many_to_one"}],
    }}
    monkeypatch.setattr(main, "get_target_detail", lambda *_: {"target_type": "mysql"})
    report = asyncio.run(main._target_structure_report(52, 88, plan=plan, refresh=True)).data
    (finding,) = report["review"]
    assert finding["code"] == "sql_reserved_column_name"
    assert finding["table"] == "order"
    assert finding["attribute"] == attribute
    assert finding["column"] == physical
    assert relation_key in finding["detail"]


def test_sql_change_preview_explains_model_conflicts_and_preserves_connection_fallback(monkeypatch):
    from app import main
    from app.targets.plugins.postgresql.sink import PostgreSQLSink

    target = {"id": 88, "target_type": "postgresql"}
    sink = PostgreSQLSink(target)
    connect = AsyncMock(side_effect=OSError("connection fixture"))
    monkeypatch.setattr(sink, "_connect", connect)
    monkeypatch.setattr(main.target_plugin_registry, "build_sink", lambda _: sink)
    plan = {"ontology": {"classes": [{"entity_key": "PurchaseOrder", "attributes": [
        {"attr_key": "ObjectId"},
    ]}]}}

    convergence, counts, reason = asyncio.run(main.build_sql_target_change_preview(target, plan))
    assert (convergence, counts) == (None, {})
    assert all(value in reason for value in ("ObjectId", "purchase_order", "object_id", "技术键"))
    connect.assert_not_awaited()

    plan["ontology"]["classes"][0]["attributes"] = []
    assert asyncio.run(main.build_sql_target_change_preview(target, plan)) == (
        None, {}, "无法连接目标数据库读取结构：connection fixture",
    )
    connect.assert_awaited_once()


def test_preflight_uses_current_published_plan_and_invalidates_cache(monkeypatch):
    from types import SimpleNamespace

    from app import main
    from app.targets.sql import model

    request = object()
    context = AsyncMock(side_effect=[{"checksum": "old"}, {"checksum": "new"}])
    monkeypatch.setattr(main, "hydrate_runtime_context", context)
    monkeypatch.setattr(main, "get_target_detail", lambda *_: {"target_type": "postgresql"})
    monkeypatch.setattr(main, "_postgresql_structure_snapshot", lambda *_: {})
    from app.targets import preflight_profiles as profiles
    cache = {}
    monkeypatch.setattr(profiles, 'read_report', lambda _, p, t, k: cache.get((p,t,k)))
    monkeypatch.setattr(profiles, 'save_report', lambda _, p, t, k, conn, r, tables: cache.update({(p,t,k):r}))

    def published_plan(value, *, require_published_candidate):
        assert require_published_candidate is True
        return {"plan_checksum": value["checksum"]}

    monkeypatch.setattr(main, "publication_plan_from_runtime_context", published_plan)
    observed = []

    def compile_plan(plan, *, target_type):
        assert target_type == "postgresql"
        observed.append(plan["plan_checksum"])
        if plan["plan_checksum"] == "old":
            raise ValueError("sql_relation_projection_upgrade_required")
        return SimpleNamespace(tables={})

    monkeypatch.setattr(model, "compile_sql_target_model", compile_plan)

    async def check():
        old = await main.target_structure_preflight(52, 88, request)
        assert old.data["code"] == "plan_outdated"
        new = await main.target_structure_preflight(52, 88, request)
        assert new.data["status"] == "ready"
        await main.guard_target_structure(52, 88, {"plan_checksum": "new"})

    asyncio.run(check())
    assert observed == ["old", "new"]
    assert context.await_count == 2


def test_new_table_will_create_its_primary_key_at_sync():
    report = _analyze({"room": {"object_id": {"nullable": False}}},
                      {"tables": [], "columns": {}, "primary_keys": {}},
                      primary_keys={"room": ["object_id"]})
    assert report["review"] == []
    assert report["pending_sync"][0]["table"] == "room"


def test_profile_outage_preserves_missing_primary_key_review(monkeypatch):
    from types import SimpleNamespace

    import pytest
    from fastapi import HTTPException
    from app import main
    from app.targets import preflight_profiles
    from app.targets.sql import model

    def unavailable(*_):
        raise OSError("QA profile storage unavailable")

    for method in ("read_report", "save_report", "read_profile"):
        monkeypatch.setattr(preflight_profiles, method, unavailable)
    monkeypatch.setattr(main, "get_target_detail", lambda *_: {"target_type": "postgresql"})
    column = SimpleNamespace(name="object_id", data_type="text", nullable=False)
    table = SimpleNamespace(name="room", columns={"object_id": column}, primary_key=["object_id"])
    monkeypatch.setattr(model, "compile_sql_target_model", lambda _, **kwargs: SimpleNamespace(tables={"room": table}))
    monkeypatch.setattr(main, "_postgresql_structure_snapshot", lambda *_: {
        "tables": ["room"], "columns": {"room": {"object_id": {"type": "text", "nullable": False}}},
        "primary_keys": {},
    })
    with pytest.raises(HTTPException) as denied:
        asyncio.run(main.guard_target_structure(52, 88, {"plan_checksum": "qa"}))
    assert denied.value.status_code == 409
    report = denied.value.detail["report"]
    assert report["review"][0]["code"] == "pk_mismatch"
    assert report["data_profile"]["status"] == "unavailable"


def test_preflight_service_error_stops_target_write(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app import main

    monkeypatch.setattr(main, "_target_structure_report", AsyncMock(side_effect=RuntimeError("QA detector unavailable")))
    with pytest.raises(HTTPException) as denied:
        asyncio.run(main.guard_target_structure(52, 88, {"plan_checksum": "qa"}))
    assert denied.value.status_code == 503
    assert denied.value.detail["code"] == "target_preflight_unavailable"
