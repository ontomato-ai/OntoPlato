"""数据库目标（MySQL/PostgreSQL）参与一键同步的目标解析与步骤守卫契约。"""

import importlib

import pytest
from fastapi import HTTPException

main = importlib.import_module("app.main")
from postgres_test_support import drop_main_database, reset_main_database


def setup_function():
    reset_main_database(main, "data_sync_test_onn_db_targets")


def teardown_function():
    drop_main_database(main)


def _insert_target(target_id, target_key, target_type, endpoint, project_id=960):
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                target_id,
                project_id,
                target_key,
                target_key,
                target_type,
                endpoint,
                "basic",
                "{}",
                "{}",
                0,
                1,
                main.now_iso(),
                main.now_iso(),
            ),
        )


def test_resolve_onn_sync_target_id_accepts_mysql_and_postgresql_targets():
    _insert_target(961, "mysql", "mysql", "127.0.0.1:3306")
    _insert_target(962, "postgres", "postgresql", "127.0.0.1:5432")

    assert main.resolve_onn_sync_target_id(960, None, 961) == 961
    assert main.resolve_onn_sync_target_id(960, None, 962) == 962


def test_resolve_onn_sync_target_id_rejects_smartqa_target():
    _insert_target(963, "primary_smart_qa", "smart_qa", "https://qa.example.com")

    with pytest.raises(HTTPException) as excinfo:
        main.resolve_onn_sync_target_id(960, None, 963)
    assert excinfo.value.detail["code"] == "invalid_onn_target"


def test_jsonrule_format_is_physical_for_database_backed_smartqa():
    """问数目标本身是 smart_qa，但项目已有 PostgreSQL 数据目标时必须用物理表口径。"""
    _insert_target(968, "postgres", "postgresql", "127.0.0.1:5432")
    _insert_target(969, "primary_smart_qa", "smart_qa", "https://qa.example.com")
    _insert_target(970, "onn", "m3", "https://m3.example.com")

    assert main.resolve_onn_jsonrule_format(960, 968) == "passthrough"
    assert main.resolve_onn_jsonrule_format(960, 970) == "standard"
    # 语义向导选中的是 SmartQA 目标，但问数实际查询项目中的 PostgreSQL 目标。
    assert main.resolve_onn_jsonrule_format(960, 969) == "passthrough"
    # 显式选择优先，便于用户在同一个项目中显式切回 M3 图谱口径。
    assert main.resolve_onn_jsonrule_format(960, 969, "standard") == "standard"


def test_structure_steps_only_allowed_for_m3_targets():
    _insert_target(964, "mysql", "mysql", "127.0.0.1:3306")
    _insert_target(965, "onn", "m3", "https://m3.example.com")

    # 数据库目标：数据与问数类步骤放行，本体结构/命名空间步骤阻断。
    main.assert_structure_steps_target_compatible(960, 964, {"data", "jsonrule", "term", "knowledge"})
    with pytest.raises(HTTPException) as excinfo:
        main.assert_structure_steps_target_compatible(960, 964, {"data", "ontology"})
    assert excinfo.value.detail["code"] == "structure_steps_require_m3_target"
    with pytest.raises(HTTPException) as excinfo:
        main.assert_structure_steps_target_compatible(960, 964, {"namespace"})
    assert excinfo.value.detail["code"] == "structure_steps_require_m3_target"

    # ONN/M3 目标：结构步骤正常放行。
    main.assert_structure_steps_target_compatible(960, 965, {"ontology", "data"})


def test_structure_step_guard_ignores_unresolved_targets():
    main.assert_structure_steps_target_compatible(960, None, {"ontology", "data"})


def test_database_target_namespace_falls_back_to_project_scope():
    """数据库目标不写 M3 命名空间：项目还没有命名空间时按项目兜底解析运行作用域。

    真机（2026-09-23）：只有 PostgreSQL 目标的项目没有命名空间也推断不出名字，
    一键同步连预检都起不来（`未找到可同步的命名空间`），而数据库目标根本不需要它。
    """
    _insert_target(966, "postgres", "postgresql", "127.0.0.1:5432")
    namespace_id, namespace = main.resolve_onn_sync_namespace(960, None, ["data", "jsonrule"])

    assert namespace_id
    assert namespace["name"] == "project_960"
    assert namespace["is_default"] in (1, True)
    assert (namespace.get("config") or {}).get("source") == "sync_scope"
    # 兜底命名空间必须落到库里，后续运行/并发锁按它作用域化。
    assert main.default_namespace_id_for_project(960) == namespace_id


def test_onn_target_still_requires_a_real_namespace():
    """ONN/M3 目标把内容写进命名空间：解析不出来时仍要拦下并提示先建命名空间。"""
    _insert_target(967, "onn", "m3", "https://m3.example.com")

    with pytest.raises(HTTPException) as excinfo:
        main.resolve_onn_sync_namespace(960, None, ["ontology", "data"])
    assert "命名空间" in str(excinfo.value.detail)
    # 兜底只对数据库目标生效：不能因为这次调用就凭空建出命名空间。
    assert main.get_namespace_row(960) in ({}, None)

