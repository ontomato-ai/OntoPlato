"""M3/ONN 目标「增删改」能力矩阵契约测试。

本测试锁死 M3 目标对四个维度的增删改支持矩阵，防止后续改动悄悄放宽或收窄：
- 对象（类/结构）：class / class 字段
- 对象数据（实例）
- 关系（类型）
- 关系数据（边）

能力矩阵的唯一事实源是 ``M3Sink.capabilities`` 与 ``schema.py`` / ``m3_incremental.py``
里实际生成/接入的 MQL。测试直接断言这些行为，任何改动若改变矩阵，测试会红。

矩阵速览（详见 test_m3_change_matrix，均经真实 M3 回读验证）：
- 对象类新增 / 对象字段新增：支持（create class / alter class add column）
- 对象字段删除：支持（alter class drop column，回读字段消失）
- 对象字段重命名：支持（alter class rename old new，数据保留，2026-09-07 实测）；类型变更：不支持（modify column 语法未开放）
- 对象类删除：支持（drop class，需先清空类数据）
- 关系类型新增 / 删除：支持（create edge type / drop edge type）
- 关系类型修改：不支持
- 对象数据新增 / 更新 / 删除：支持（insert into 幂等 upsert；delete from where id 真正删除，回读 count 减少）
- 关系数据新增：支持（create edge）；关系数据删除 / 更新：M3 无独立删边语法（边随端点对象删除）
"""
from __future__ import annotations

from typing import Any

import pytest


def _plan() -> dict[str, Any]:
    return {
        "ontology": {
            "publish_namespace": "sales",
            "classes": [{
                "class_name": "Customer",
                "attributes": [
                    {"attr_key": "name", "field_name": "name", "data_type": "string"},
                    {"attr_key": "level", "field_name": "level", "data_type": "int"},
                ],
            }],
            "relationships": [{
                "relationship_key": "customer_belongs_to_region",
                "edge_name": "belongsTo",
                "from_class": "Customer",
                "to_class": "Region",
                # 关系发布契约要求 materialization_status=validated，否则 is_publishable_relationship
                # 抛「物化状态为 <empty>」；夹具补全字段与当前契约对齐（见 test_m3_change_matrix）。
                "materialization_mode": "source_backed",
                "materialization_status": "validated",
            }],
        },
    }


# ── 1. 能力声明（sink + 内置能力表必须一致） ──────────────────────────────

def test_m3_sink_declares_incremental_upsert_and_delete_without_tombstone_or_ddl():
    from app.targets.m3.sink import M3Sink

    sink = M3Sink({"id": 1})
    assert sink.capabilities["incremental"] is True
    assert sink.capabilities["upsert"] is True
    assert sink.capabilities["delete"] is True
    assert sink.capabilities["tombstone"] is False
    assert sink.capabilities["ddl"] == "review"
    assert sink.capabilities["idempotency"] is True
    assert sink.capabilities["checkpoint"] is True


def test_builtin_target_capabilities_agree_with_sink_for_m3():
    from app.main import _BUILTIN_TARGET_SYNC_CAPABILITIES
    from app.targets.m3.sink import M3Sink

    declared = _BUILTIN_TARGET_SYNC_CAPABILITIES["m3"]
    sink = M3Sink({"id": 1}).capabilities
    for key in ("incremental", "upsert", "delete", "tombstone", "idempotency", "checkpoint", "transactions"):
        assert declared[key] == sink[key], key
    assert declared["ddl"] == sink["ddl"] == "review"


def test_m3_sink_has_delete_writer_but_no_tombstone_writer():
    from app.targets.m3.sink import M3Sink

    sink = M3Sink({"id": 1})
    # TargetSink 协议的软删除契约：M3 实现 delete_objects（delete from where id），
    # 但无墓碑语义，tombstone 仍关闭。
    assert callable(getattr(sink, "delete_objects", None))
    assert not callable(getattr(sink, "tombstone_objects", None))


# ── 2. 对象类（结构）增删改 ────────────────────────────────────────────────

def test_m3_class_add_and_field_add_are_supported():
    from app.targets.m3.schema import build_add_class_field_mql, build_schema_ddl

    ddl = build_schema_ddl(
        "sales",
        _plan()["ontology"]["classes"],
        _plan()["ontology"]["relationships"],
    )
    assert any("create class if not exists /sales/customer(" in stmt for stmt in ddl["class_ddls"])
    # 字段新增有独立的 alter class add column 语句生成器（sink 回读补列也用它）
    assert "alter class /sales/customer add column level int" in build_add_class_field_mql(
        "sales", "Customer", {"name": "level", "type": "int", "comment": "等级"}
    )


def test_m3_field_drop_renders_drop_column_from_removed_fields():
    from app.targets.m3.schema import build_drop_class_field_mql, build_schema_ddl

    # 字段删除生成 alter class drop column 语句（实测回读字段消失）。
    assert build_drop_class_field_mql("sales", "Customer", "legacy") == "alter class /sales/customer drop column legacy"
    ddl = build_schema_ddl(
        "sales",
        _plan()["ontology"]["classes"],
        _plan()["ontology"]["relationships"],
        class_modifications=[{"local": "Customer", "removed_fields": [{"name": "legacy"}], "added_fields": []}],
    )
    assert "alter class /sales/customer drop column legacy" in ddl["class_drop_field_ddls"]
    # 未传 removed_fields 时无 drop column 输出（无字段删除的发布保持幂等）。
    empty = build_schema_ddl("sales", _plan()["ontology"]["classes"], _plan()["ontology"]["relationships"])
    assert empty["class_drop_field_ddls"] == []


def test_compare_m3_class_fields_detects_removed_fields():
    from app.main import compare_m3_class_fields

    local = {"class_name": "Customer", "attributes": [{"field_name": "name", "data_type": "string"}]}
    remote = {
        "fields_available": True,
        "fields": [
            {"name": "id", "type": "varchar"},
            {"name": "name", "type": "varchar"},
            {"name": "legacy", "type": "varchar"},
            {"name": "class", "type": "varchar"},
            {"name": "day", "type": "timestamp"},
            {"name": "tags", "type": "varchar"},
        ],
    }
    diff = compare_m3_class_fields(local, remote, reserved_field_names=set())
    # 目标端有、本体没有的 legacy 被识别为需删除字段；系统列(id/class/day/tags)排除。
    assert diff["removed_fields"] == [{"name": "legacy", "type": "varchar"}]
    assert diff["added_fields"] == []
    assert diff["type_mismatches"] == []


def test_compare_m3_class_fields_treats_varchar_and_text_as_compatible():
    # 本体 text 属性 vs M3 回读 string（m3_type 归一为 varchar）不应误判为类型不一致。
    # M3 schema 回读对 varchar/text 统一返回 string，无法区分二者。
    from app.main import compare_m3_class_fields

    local = {"class_name": "Customer", "attributes": [{"field_name": "remark", "data_type": "text"}]}
    remote = {
        "fields_available": True,
        "fields": [{"name": "remark", "ftype": "string"}],
    }
    diff = compare_m3_class_fields(local, remote, reserved_field_names=set())
    assert diff["type_mismatches"] == []


def test_compare_m3_class_fields_still_blocks_non_string_type_change():
    # 非字符串类型变更（int vs varchar）仍必须被识别为 type_mismatch，不能因兼容逻辑放宽。
    from app.main import compare_m3_class_fields

    local = {"class_name": "Customer", "attributes": [{"field_name": "level", "data_type": "int"}]}
    remote = {
        "fields_available": True,
        "fields": [{"name": "level", "type": "varchar"}],
    }
    diff = compare_m3_class_fields(local, remote, reserved_field_names=set())
    assert diff["type_mismatches"] == [
        {"name": "level", "local_type": "int", "remote_type": "varchar"}
    ]


def test_m3_field_type_change_is_blocked_by_preflight():
    from app.main import raise_m3_schema_type_mismatches

    # 字段类型变更 → 结构发布预检 409 阻断（M3 无法 alter column type，需换命名空间）。
    with pytest.raises(Exception) as excinfo:
        raise_m3_schema_type_mismatches(
            namespace="sales",
            mismatches=[{"class_name": "Customer", "class_alias": "客户", "field_name": "level", "local_type": "int", "remote_type": "varchar"}],
            stage="m3_structure_publish",
        )
    assert getattr(excinfo.value, "status_code", None) == 409
    detail = excinfo.value.detail
    assert detail["code"] == "m3_schema_type_mismatch"
    # 2026-10-10 用户口径：这是**目标侧**问题，修复动作是「新建命名空间 + 全量同步」，
    # 不是改本体内容。响应必须显式标出目标侧身份（主服务据此不把它写成本体治理待办的阻断项），
    # 并给出可执行出路（一键同步弹框直接用这些字段渲染"去新建命名空间"）。
    assert detail["target_side"] is True
    assert detail["responsibility"] == "target"
    blocker = detail["blockers"][0]
    assert blocker["target_side"] is True
    assert blocker["responsibility"] == "target"
    assert blocker["sync_handling"] == "target_capability"
    assert "M3 不支持原地修改字段类型" in blocker["reason"]
    assert blocker["recommendation"].startswith("为当前模型新建命名空间")
    assert blocker["resolution_options"][0]["action"] == "create_blue_green_namespace"
    assert "命名空间管理" in detail["next_required_actions"][0]


def test_m3_class_removal_renders_clear_then_drop_class():
    from app.targets.m3.schema import build_schema_ddl

    # removed 类生成「清空类数据 + drop class」语句序列（M3 有数据的类不能直接 drop）。
    ddl = build_schema_ddl(
        "sales",
        _plan()["ontology"]["classes"],
        _plan()["ontology"]["relationships"],
        removed_classes=[{"name": "/sales/legacy", "class_name": "legacy"}],
    )
    assert ddl["class_drop_ddls"] == [
        "delete from /sales/legacy with version",
        "drop class if exists /sales/legacy",
    ]
    # 未传 removed_classes 时无 drop class 输出（无结构删除的发布保持幂等）。
    empty = build_schema_ddl("sales", _plan()["ontology"]["classes"], _plan()["ontology"]["relationships"])
    assert empty["class_drop_ddls"] == []


# ── 3. 关系类型（结构）增删改 ──────────────────────────────────────────────

def test_m3_edge_type_add_and_drop_are_supported():
    from app.targets.m3.schema import build_schema_ddl

    ddl = build_schema_ddl("sales", _plan()["ontology"]["classes"], _plan()["ontology"]["relationships"])
    assert any("create edge type sales.belongsto" in stmt for stmt in ddl["edge_ddls"])

    drop_ddl = build_schema_ddl(
        "sales",
        _plan()["ontology"]["classes"],
        [],
        removed_relationships=[{"edge_name": "belongsTo", "name": "belongsTo"}],
    )
    assert any("drop edge type sales.belongsto" in stmt for stmt in drop_ddl["edge_drop_ddls"])


def test_m3_relation_type_modification_is_not_modeled():
    # build_ontology_diff 里 relations.modified 恒为空：关系类型没有“改”语义。
    from app.targets.m3.schema import build_schema_ddl

    ddl = build_schema_ddl("sales", _plan()["ontology"]["classes"], _plan()["ontology"]["relationships"])
    assert "modified" not in ddl or ddl.get("modified") in (None, [])


# ── 4. 对象数据（实例）增删改 ──────────────────────────────────────────────

def test_m3_object_upsert_is_insert_into():
    from app.m3_incremental import build_object_upsert_mql

    stmt = build_object_upsert_mql(
        "sales", "customer",
        {"id": "sales_customer:C-1", "name": "Ada"},
        {"id": "varchar", "name": "varchar"},
    )
    assert stmt == "insert into /sales/customer(id,name) values('sales_customer:C-1','Ada')"
    # M3 的 insert 对相同 id 是幂等 upsert：新增与更新走同一语句。


def test_m3_object_delete_mql_and_sink_dispatch():
    from app.m3_incremental import build_delete_object_mql
    from app.targets.m3.mql import M3MQLContract
    from app.targets.m3.sink import M3Sink

    stmt = build_delete_object_mql("sales", "customer", "sales_customer:C-1")
    assert stmt == "delete from /sales/customer where id='sales_customer:C-1'"

    # M3MQLContract 为每条删除记录生成按 RID 删除的语句，sink 已实现 delete_objects。
    plan = _plan()
    plan["ontology"]["classes"].append({"class_name": "Region", "attributes": []})
    contract = M3MQLContract(plan)
    delete_stmt = contract.delete_object_statement({
        "class_name": "Customer",
        "object_id": "C-1",
    })
    assert delete_stmt == "delete from /sales/customer where id='sales_customer:C-1'"
    assert callable(getattr(M3Sink({"id": 1}), "delete_objects", None))


# ── 5. 关系数据（边）增删改 ────────────────────────────────────────────────

def test_m3_relation_data_add_is_create_edge_statement():
    from app.targets.m3.mql import M3MQLContract

    plan = _plan()
    plan["ontology"]["classes"].append({"class_name": "Region", "attributes": []})
    contract = M3MQLContract(plan)
    stmt = contract.relation_statement({
        "relationship_key": "customer_belongs_to_region",
        "from_class": "Customer",
        "to_class": "Region",
        "from_id": "C-1",
        "to_id": "R-1",
    })
    assert stmt == "create ('sales_customer:C-1')-[:belongsto]->('sales_region:R-1')"


def test_m3_relation_data_has_no_delete_or_update_statement():
    import app.targets.m3.sink as sink_module
    import app.targets.m3.mql as mql_module
    import inspect

    # 关系数据（边）只有 create 语句，没有 remove edge / 更新边的 MQL 生成器。
    mql_source = inspect.getsource(mql_module)
    assert "remove edge" not in mql_source.lower()
    # sink 的 relation 写入只调用 relation_statement（create），无删除/更新边方法。
    sink_source = inspect.getsource(sink_module)
    assert "remove edge" not in sink_source.lower()


# ── 6. 删除策略校验：M3 支持软删除（真删），不支持墓碑 ─────────────────────

def test_m3_delete_policy_allows_soft_delete_but_rejects_tombstone():
    from app.target_sync_execution_policy import validate_target_sync_execution_policy

    caps = {"delete": True, "tombstone": False, "ddl": "none"}

    # 对象数据删除已支持：soft_delete 通过校验。
    result = validate_target_sync_execution_policy(
        {"enabled": True, "delete_mode": "soft_delete"}, caps,
    )
    assert "delete" not in result["missing_capabilities"]

    # 墓碑语义 M3 无对应能力：tombstone 仍被拒。
    result = validate_target_sync_execution_policy(
        {"enabled": True, "delete_mode": "tombstone"}, caps,
    )
    assert "delete" in result["missing_capabilities"]

    result = validate_target_sync_execution_policy(
        {"enabled": True, "delete_mode": "block"}, caps,
    )
    assert "delete" not in result["missing_capabilities"]


def test_m3_ddl_policy_rejects_auto():
    from app.target_sync_execution_policy import validate_target_sync_execution_policy

    result = validate_target_sync_execution_policy(
        {"enabled": True, "ddl_mode": "auto"},
        {"delete": False, "tombstone": False, "ddl": "review"},
    )
    assert "ddl_auto" in result["missing_capabilities"]


def test_m3_sink_has_destructive_ddl_plan_field():
    from app.targets.m3.sink import M3Sink

    sink = M3Sink({"id": 1})
    assert isinstance(getattr(sink, "destructive_ddl_plan", None), list)


def test_m3_sink_ddl_mode_reads_target_config_with_review_default():
    from app.targets.m3.sink import M3Sink

    assert M3Sink({"id": 1})._ddl_mode() == "review"
    assert M3Sink({"id": 1, "config": {"sync_execution_policy": {"ddl_mode": "auto"}}})._ddl_mode() == "auto"
    assert M3Sink({"id": 1, "config": {"sync_execution_policy": {"ddl_mode": "block"}}})._ddl_mode() == "block"


def test_m3_sink_reconcile_class_fields_contains_drop_branch():
    import inspect

    from app.targets.m3.sink import M3Sink

    source = inspect.getsource(M3Sink._reconcile_class_fields)
    # 结构收敛现在同时覆盖补列与删列，删列按 ddl_mode 门禁（auto 执行 / review 记录 / block 阻断）。
    assert "build_drop_class_field_mql" in source
    assert "destructive_ddl_plan" in source
    assert "_M3_SYSTEM_COLUMNS" in source


def test_m3_class_fields_exclude_builtin_name_column_from_removed():
    from app.main import compare_m3_class_fields

    # local 无任何属性，remote 只有 M3 内置字段：name/class/day/tags/vtime/id 都不应被当成需删除字段。
    local = {"class_name": "Customer", "attributes": []}
    remote = {
        "fields_available": True,
        "fields": [
            {"name": "id", "type": "varchar"},
            {"name": "name", "type": "varchar"},
            {"name": "class", "type": "varchar"},
            {"name": "day", "type": "timestamp"},
            {"name": "tags", "type": "varchar"},
            {"name": "vtime", "type": "timestamp"},
        ],
    }
    diff = compare_m3_class_fields(local, remote, reserved_field_names=set())
    assert diff["removed_fields"] == []


def test_m3_sink_system_columns_include_builtin_name():
    from app.targets.m3.sink import _M3_SYSTEM_COLUMNS

    assert "name" in _M3_SYSTEM_COLUMNS


def test_m3_sink_reconcile_consumes_attribute_renames():
    import inspect

    from app.targets.m3.sink import M3Sink

    source = inspect.getsource(M3Sink._reconcile_class_fields)
    # 字段重命名由发布计划 attribute_renames 驱动，执行 alter class rename 保留数据。
    assert "attribute_renames" in source
    assert "build_rename_field_mql" in source


def test_m3_schema_ddl_renders_rename_from_attribute_renames():
    from app.targets.m3.schema import build_schema_ddl

    ddl = build_schema_ddl(
        "sales",
        [{"class_name": "Customer", "attributes": [{"attr_key": "name", "field_name": "name", "data_type": "string"}]}],
        [],
        attribute_renames={"Customer": {"old_name": "name"}},
    )
    assert any("rename old_name name" in stmt for stmt in ddl["class_rename_field_ddls"])


def test_m3_schema_ddl_rename_empty_without_attribute_renames():
    from app.targets.m3.schema import build_schema_ddl

    ddl = build_schema_ddl(
        "sales",
        [{"class_name": "Customer", "attributes": [{"attr_key": "name", "field_name": "name", "data_type": "string"}]}],
        [],
    )
    assert ddl["class_rename_field_ddls"] == []


def test_m3_schema_ddl_skips_attribute_renames_for_new_classes():
    from app.targets.m3.schema import build_schema_ddl

    ddl = build_schema_ddl(
        "sales",
        [{"class_name": "Customer", "attributes": [{"attr_key": "name", "field_name": "name", "data_type": "string"}]}],
        [],
        attribute_renames={"Customer": {"record_id": "id"}},
        new_class_names={"Customer"},
    )
    assert ddl["class_rename_field_ddls"] == []


def test_render_schema_mql_creates_classes_before_field_renames():
    from app.targets.m3.schema import render_schema_mql

    rendered = render_schema_mql(
        {
            "namespace_ddl": "create namespace",
            "class_ddls": ["create class"],
            "class_rename_field_ddls": ["rename field"],
            "class_alter_ddls": ["add field"],
            "edge_ddls": ["create edge"],
        }
    )
    assert rendered.index("create class") < rendered.index("rename field")
    assert rendered.index("rename field") < rendered.index("create edge")


def test_blue_green_namespace_route_exists_and_marks_candidate():
    import inspect
    from app.main import blue_green_namespace

    source = inspect.getsource(blue_green_namespace)
    assert "blue_green_from_namespace_id" in source
    assert "sync_namespace_to_m3" in source
    assert "switch_action" in source
