"""「本次变更」预览装配（change_preview）单元测试。"""
from app.change_preview import (
    _TARGET_CAPABILITY_NOTES,
    build_change_preview,
    data_impact_preview,
    m3_structure_preview,
    ontology_change_preview,
    source_change_window_preview,
    sql_structure_preview,
    sync_effect_preview,
)


def _plan_with_changes():
    return {
        "release_scope": {"scope_type": "full"},
        "ontology": {
            "structure_changes": {
                "object_added": [{"entity_key": "new_obj", "name_zh": "新对象"}],
                "object_removed": [],
                "object_renamed": [],
                "attribute_added": [
                    {"entity_key": "production_schedule", "attr_key": "plan_no", "data_type": "varchar"},
                    {"entity_key": "production_schedule", "attr_key": "shift", "data_type": "varchar"},
                ],
                "attribute_removed": [],
                "attribute_renamed": [],
                "attribute_type_changed": [
                    {"entity_key": "work_order", "attr_key": "order_qty", "data_type": "int"},
                ],
                "relationship_added": [{"relationship_key": "schedule_uses_shift"}],
                "relationship_removed": [],
                "relationship_renamed": [],
            },
            "object_renames": {},
            "attribute_renames": {"production_schedule": {"schedule_id": "plan_id"}},
        },
    }


def test_ontology_change_preview_counts_added_attributes():
    preview = ontology_change_preview(_plan_with_changes())

    # 「读了但没有变更」与「根本没有发布计划」必须可区分：前端靠 available 判决，
    # 不能把 has_changes 兼作可得性判断（否则无变更会被误报成读不到）。
    assert preview["available"] is True
    assert preview["has_changes"] is True
    assert preview["counts"]["attribute_added"] == 2
    assert ontology_change_preview(None)["available"] is False
    assert "无法比对本体变更" in ontology_change_preview(None)["reason"]

    assert preview["has_changes"] is True
    assert preview["counts"]["object_added"] == 1
    assert preview["counts"]["attribute_added"] == 2
    assert preview["counts"]["attribute_type_changed"] == 1
    assert preview["counts"]["relationship_added"] == 1
    assert {item["name"] for item in preview["attributes"]["added"]} == {"plan_no", "shift"}
    assert preview["attributes"]["renamed"] == [
        {"entity_key": "production_schedule", "from": "schedule_id", "to": "plan_id"}
    ]


def test_ontology_change_preview_is_empty_when_no_changes():
    preview = ontology_change_preview({"ontology": {"structure_changes": {}}})

    assert preview["has_changes"] is False
    assert preview["counts"]["attribute_added"] == 0


def test_ontology_change_preview_prefers_draft_baseline_over_execution_changes():
    """真机缺陷（2026-09-20，项目 226）：本体已无新改动，TAB 却显示 30 项。

    `structure_changes` 是**执行口径**（本次同步版本 vs 它的上一版），会在之后每次同步里重复出现；
    展示必须用 `draft_structure_changes`（工作稿 vs 本次同步版本）。
    """
    plan = {
        "ontology": {
            "structure_changes": {
                "object_removed": [{"entity_key": "agent"}],
                "attribute_removed": [{"entity_key": "agent", "attr_key": f"col_{i}"} for i in range(27)],
                "relationship_removed": [{"relationship_key": "agent_handles_dialogue"}],
                "object_renamed": {"product": "order"},
            },
            "object_renames": {"product": "order"},
            "draft_structure_changes": {},
            "draft_changes_baseline": "v0.3",
        }
    }

    preview = ontology_change_preview(plan)

    assert preview["has_changes"] is False
    assert sum(preview["counts"].values()) == 0
    assert preview["objects"]["renamed"] == []
    assert "v0.3" in preview["baseline"]
    assert "未发布的改动不会进入本次同步" in preview["baseline"]


def test_ontology_change_preview_exposes_release_notes_alongside_draft_changes():
    """发布说明口径（本版 vs 上一版）也要能在同步页看到：单独一块、单独标基线，不参与本次判定。"""
    plan = {
        "ontology": {
            "structure_changes": {
                "object_removed": [{"entity_key": "agent", "class_name": "agent"}],
                "attribute_removed": [{"entity_key": "agent", "attr_key": "AgentID"}],
                "relationship_removed": [{"relationship_key": "agent_handles_dialogue"}],
            },
            "structure_changes_baseline": "v0.2 → v0.3",
            "object_renames": {},
            "draft_structure_changes": {},
            "draft_changes_baseline": "v0.3",
        }
    }

    preview = ontology_change_preview(plan)

    assert preview["has_changes"] is False
    version = preview["version_changes"]
    assert version["has_changes"] is True
    assert version["counts"]["object_removed"] == 1
    assert version["counts"]["attribute_removed"] == 1
    assert version["counts"]["relationship_removed"] == 1
    assert "v0.2 → v0.3" in version["baseline"]
    assert "不代表本次还有改动" in version["baseline"]


def test_ontology_change_preview_has_no_release_notes_block_for_legacy_plan():
    preview = ontology_change_preview({
        "ontology": {"structure_changes": {"object_added": [{"entity_key": "new_obj"}]}},
    })

    assert preview["counts"]["object_added"] == 1
    assert "version_changes" not in preview


def test_ontology_change_preview_falls_back_to_execution_changes_for_legacy_plan():
    plan = {
        "ontology": {
            "structure_changes": {"object_added": [{"entity_key": "new_obj"}]},
            "object_renames": {},
        }
    }

    preview = ontology_change_preview(plan)

    assert preview["counts"]["object_added"] == 1
    assert "上一个已发布版本" in preview["baseline"]


def test_sql_structure_preview_summarizes_convergence():
    convergence = {
        "target_kind": "mysql",
        "existing_table_count": 10,
        "model_table_count": 11,
        "create_tables": [{"table": "shift", "columns": []}],
        "drop_tables": [{"table": "legacy"}],
        "add_columns": [{"table": "production_schedule", "column": "plan_no"}],
        "drop_columns": [{"table": "production_schedule", "column": "old_col"}],
        "rename_columns": [{"table": "personnel", "from": "personnel_id", "to": "id"}],
        "type_changes": [{"table": "work_order", "column": "order_qty", "from": "text", "to": "BIGINT"}],
        "add_foreign_keys": [{"name": "fk_x", "table": "shift", "column": "work_order_id"}],
        "rename_tables": [],
    }

    preview = sql_structure_preview(convergence, "mysql")

    assert preview["available"] is True
    assert preview["has_actions"] is True
    assert preview["summary"] == {
        "create_table": 1,
        "drop_table": 1,
        "rename_table": 0,
        "add_column": 1,
        "drop_column": 1,
        "rename_column": 1,
        "type_change": 1,
        "add_foreign_key": 1,
    }
    assert preview["capability_notes"], "数据库目标应带能力说明"


def test_m3_structure_preview_reports_unsupported_capabilities():
    diff = {
        "classes": {
            "added": [{"class_name": "shift", "properties": [{"name": "a"}]}],
            "removed": [],
            "modified": [{"local": {"class_name": "production_schedule"}, "added_fields": [{"name": "plan_no"}], "removed_fields": []}],
            "type_mismatches": [],
        },
        "relations": {"added": [{"name": "uses_shift"}], "removed": []},
    }

    preview = m3_structure_preview(diff)

    assert preview["summary"]["create_class"] == 1
    assert preview["summary"]["add_column"] == 1
    assert preview["summary"]["create_relation"] == 1
    assert any("不支持修改字段类型" in note for note in preview["capability_notes"])


def test_data_impact_preview_reports_totals_and_target_rows():
    data_scope = {
        "available": True,
        "classes": [
            {
                "class_name": "production_schedule",
                "class_alias": "排产计划",
                "table_name": "production_schedule",
                "row_count": 272,
                "relations": [
                    {"relationship_key": "schedule_occupies_equipment", "edge_name": "occupies", "row_count": 272},
                ],
            },
            {"class_name": "work_order", "row_count": 48, "relations": []},
        ],
    }

    preview = data_impact_preview(
        data_scope,
        target_row_counts={"production_schedule": 200, "work_order": 48},
        delete_mode="block",
        scope_type="full",
    )

    assert preview["totals"] == {
        "class_count": 2,
        "planned_rows": 320,
        "relation_count": 1,
        "relation_row_count": 272,
    }
    first = preview["classes"][0]
    assert first["planned_rows"] == 272
    assert first["target_rows"] == 200
    assert first["relations"][0]["row_count"] == 272
    # 不得编造「新增/更新」拆分数字：预检不读源数据。
    assert "insert_rows" not in first and "update_rows" not in first
    assert any("全量口径" in note for note in preview["notes"])
    assert any("不删除" in note for note in preview["notes"])


def test_sync_effect_is_target_aware_for_m3():
    plan = _plan_with_changes()
    plan["ontology"]["object_renames"] = {"old_class": "new_class"}
    scope = {"classes": [{"class_name": "work_order", "row_count": 7, "relations": []}]}
    preview = build_change_preview(
        publication_plan=plan,
        data_scope=scope,
        target_kind="m3",
        m3_diff={
            "classes": {
                "added": [{"class_name": "shift_calendar"}],
                "removed": [{"class_name": "legacy_thing"}],
                "modified": [{"local": {"class_name": "work_order"}, "added_fields": [{"name": "wo_no"}], "removed_fields": []}],
                "type_mismatches": [],
            },
            "relations": {"added": [], "removed": []},
        },
    )
    effect = preview["sync_effect"]

    assert effect["target_label"] == "ONN/M3"
    assert effect["available"] is True
    labels = {item["label"]: item["count"] for item in effect["structure"]["actions"]}
    assert labels["建类"] == 1
    assert "删类（先清空该类数据）" in labels
    assert labels["补字段"] == 1
    # M3 不支持的变更必须显式说出来，否则用户以为已经同步了
    assert effect["structure"]["has_unsupported"] is True
    unsupported = {item["key"]: item for item in effect["structure"]["unsupported"]}
    assert "改字段类型" in unsupported["attr_type"]["label"]
    assert "M3 不支持修改字段类型" in unsupported["attr_type"]["reason"]
    assert "类重命名" in unsupported["object_rename"]["label"]
    # 对象数据按全量口径、关系以 M3 边承载
    assert effect["object_data"]["mode"] == "full_rewrite"
    assert effect["relation_data"]["carrier"] == "m3_edge"
    assert any("先清空该类全部对象数据再 drop class" in note for note in effect["notes"])


def test_sync_effect_uses_sql_vocabulary_and_ddl_gate():
    plan = _plan_with_changes()
    scope = {"classes": [{"class_name": "work_order", "row_count": 7, "relations": []}]}
    preview = build_change_preview(
        publication_plan=plan,
        data_scope=scope,
        target_kind="mysql",
        sql_convergence={
            "create_tables": [{"table": "shift_calendar", "columns": []}],
            "drop_tables": [{"table": "legacy_thing"}],
            "add_columns": [{"table": "work_order", "column": "wo_no", "data_type": "varchar"}],
            "drop_columns": [],
            "rename_columns": [],
            "rename_tables": [],
            "type_changes": [{"table": "work_order", "column": "order_qty", "from": "varchar", "to": "int"}],
            "add_foreign_keys": [],
        },
    )
    effect = preview["sync_effect"]

    assert effect["target_label"] == "MySQL"
    labels = {item["label"] for item in effect["structure"]["actions"]}
    # 数据库目标用表/列词汇，且改列类型是支持项（不进入 unsupported）
    assert {"建表", "删表", "补列", "改列类型"} <= labels
    assert effect["structure"]["has_unsupported"] is False
    assert effect["relation_data"]["carrier"] == "link_table"
    assert any("DDL 策略" in note for note in effect["notes"])
    assert any("不会触碰库里其他系统的表" in note for note in effect["notes"])


def test_sync_effect_without_target_kind_degrades():
    effect = sync_effect_preview(target_kind="", ontology=None, structure=None)

    assert effect["available"] is False
    assert effect["structure"]["actions"] == []
    assert effect["structure"]["has_unsupported"] is False


def test_sync_effect_marks_object_data_as_skipped():
    """数据步骤整步跳过时，object_data.mode 必须是 skipped——叙事与分组据此改口，
    不能一边说"跳过"一边说"按全量口径写入"。"""
    plan = _plan_with_changes()
    preview = build_change_preview(
        publication_plan=plan,
        data_scope={"classes": [{"class_name": "work_order", "row_count": 7, "relations": []}]},
        target_kind="m3",
        m3_diff={"classes": {"added": [], "removed": [{"class_name": "operation_log"}], "modified": [], "type_mismatches": []}, "relations": {"added": [], "removed": []}},
        data_scope_decision={"skip_data": True, "reason": "本次结构变更全部是删除。"},
    )

    assert preview["sync_effect"]["object_data"]["mode"] == "skipped"
    assert preview["sync_effect"]["object_data"]["skipped"] is True
    assert preview["sync_effect"]["object_data"]["note"] == ""


def test_sql_structure_preview_marks_destructive_actions_by_ddl_mode():
    """删表/删列/改类型在 review（默认）下不会执行：预览必须标注，否则会被读成"已经删了"。"""
    convergence = {
        "create_tables": [{"table": "new_table", "columns": []}],
        "drop_tables": [{"table": "legacy_thing"}],
        "add_columns": [{"table": "work_order", "column": "wo_no", "data_type": "varchar"}],
        "drop_columns": [{"table": "work_order", "column": "legacy_code"}],
        "rename_columns": [],
        "rename_tables": [],
        "type_changes": [{"table": "work_order", "column": "order_qty", "from": "varchar", "to": "int"}],
        "add_foreign_keys": [],
    }
    review = sql_structure_preview(convergence, "mysql")
    assert review["ddl_mode"] == "review"
    assert review["destructive_applies"] is False
    assert any("本次不会执行" in note for note in review["capability_notes"])
    assert not any("会直接执行" in note for note in review["capability_notes"])

    auto = sql_structure_preview(convergence, "mysql", ddl_mode="auto")
    assert auto["destructive_applies"] is True
    assert any("会直接执行且不可逆" in note for note in auto["capability_notes"])

    blocked = sql_structure_preview(convergence, "mysql", ddl_mode="block")
    assert any("本次发布会被阻断" in note for note in blocked["capability_notes"])

    # 没有破坏性动作时不该出现门禁提示
    clean = sql_structure_preview({"create_tables": [{"table": "t", "columns": []}]}, "mysql")
    assert clean["capability_notes"] == list(_TARGET_CAPABILITY_NOTES["mysql"])


def test_build_change_preview_dispatches_by_target_kind():
    plan = _plan_with_changes()
    scope = {"classes": [{"class_name": "production_schedule", "row_count": 10, "relations": []}]}

    sql = build_change_preview(
        publication_plan=plan,
        data_scope=scope,
        target_kind="mysql",
        sql_convergence={"create_tables": [{"table": "shift"}], "add_columns": []},
    )
    assert sql["target_structure"]["target_kind"] == "mysql"
    assert sql["target_structure"]["summary"]["create_table"] == 1
    assert sql["ontology"]["counts"]["attribute_added"] == 2

    m3 = build_change_preview(
        publication_plan=plan,
        data_scope=scope,
        target_kind="m3",
        m3_diff={"classes": {"added": [], "removed": [], "modified": [], "type_mismatches": []}, "relations": {"added": [], "removed": []}},
    )
    assert m3["target_structure"]["target_kind"] == "m3"
    assert m3["target_structure"]["has_actions"] is False


def _window(**overrides):
    window = {
        "available": True,
        "scope_type": "incremental",
        "data_mode": "cdc",
        "policy_revision": "rev-1",
        "watermark_field": "updated_at",
        "watermark_value": "2026-09-17T10:00:00",
        "window_start": "2026-09-17T09:00:00",
        "overlap_seconds": 300,
        "safety_delay_seconds": 60,
        "delete_mode": "tombstone",
        "delete_capability": True,
        "batch_id": "cdc:abc",
        "batch_status": "committed",
        "approval_status": "approved",
        "batch_created_at": "2026-09-17T10:01:00",
        "tables": [
            {"table_name": "personnel_schedule", "insert": 4, "update": 6, "delete": 2},
            {"table_name": "work_order", "insert": 1, "update": 0, "delete": 0},
        ],
        "totals": {"insert": 5, "update": 6, "delete": 2, "events": 13},
        "notes": ["增量写入范围 = 变更集内的 11 行（新增 5 / 更新 6），不是整表重写。"],
    }
    window.update(overrides)
    return window


def test_source_change_window_preview_derives_cutoff_at_render_time():
    from datetime import datetime

    preview = source_change_window_preview(
        _window(),
        now=datetime(2026, 9, 17, 10, 30, 0),
    )

    assert preview["available"] is True
    assert preview["scope_type"] == "incremental"
    assert preview["watermark_field"] == "updated_at"
    assert preview["window_start"] == "2026-09-17T09:00:00"
    assert preview["watermark_value"] == "2026-09-17T10:00:00"
    # 截止时刻 = 当前时间 − 安全延迟：只在渲染时推导，计划里没有这个时刻。
    assert preview["cutoff"] == "2026-09-17T10:29:00"
    assert preview["delete_capability"] is True
    assert [item["table_name"] for item in preview["tables"]] == ["personnel_schedule", "work_order"]
    assert preview["tables"][0]["delete"] == 2
    assert preview["totals"]["events"] == 13


def test_source_change_window_preview_flags_unsent_real_deletes():
    preview = source_change_window_preview(
        _window(delete_mode="block", delete_capability=False),
    )

    # block 删除策略下必须明确「源侧真实删除不会下发」，不能只说策略名。
    assert any("真实删除" in note and "不会下发" in note for note in preview["notes"])
    assert any("只处理变更集覆盖到的行" in note for note in preview["notes"])


def test_source_change_window_preview_without_facts_is_explicit():
    preview = source_change_window_preview(None)

    assert preview["available"] is False
    assert "没有携带源侧变更窗口" in preview["reason"]
    assert preview["tables"] == []


def test_build_change_preview_carries_source_change_window():
    plan = _plan_with_changes()
    plan["release_scope"] = {"scope_type": "incremental", "source_change_window": _window()}
    scope = {"classes": [{"class_name": "work_order", "row_count": 7, "relations": []}]}

    preview = build_change_preview(
        publication_plan=plan,
        data_scope=scope,
        target_kind="mysql",
        sql_convergence={"create_tables": [], "add_columns": []},
    )

    assert preview["source_change"]["available"] is True
    assert preview["source_change"]["batch_id"] == "cdc:abc"
    assert preview["source_change"]["totals"]["insert"] == 5
    # 没有窗口事实时同样要给出可读原因，而不是静默缺失。
    plan["release_scope"] = {"scope_type": "full"}
    assert (
        build_change_preview(
            publication_plan=plan,
            data_scope=scope,
            target_kind="mysql",
            sql_convergence={"create_tables": [], "add_columns": []},
        )["source_change"]["available"]
        is False
    )
