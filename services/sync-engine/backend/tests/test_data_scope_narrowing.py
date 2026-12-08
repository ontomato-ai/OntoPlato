"""数据范围收窄（结构变更全是删除 → 数据步骤无需执行）的判定测试。

两条不变量最容易写错，务必锁住：
1. **只减不增**才算"数据侧无需写"；只要有一个新增/类型变更，就必须写数据；
2. **读不到变更信息**不能当成"不需要写"——那会把用户要的数据整体漏掉。
"""
import pytest

from app.main import resolve_data_scope_narrowing, structure_change_impact


@pytest.fixture(autouse=True)
def _default_target_has_not_synced_this_version(monkeypatch):
    """默认"目标端没有同步过本次这个版本"。

    真实实现要查 `release_batches`（单测里会去连库/超时），而且它只影响"是否放宽收窄"，
    所以单测统一钉成 False（= 保持原有收窄行为），需要验证重复同步的用例自行覆盖。
    """
    monkeypatch.setattr("app.main.onn_target_synced_version", lambda *a, **k: False)


def _plan(**changes):
    return {"ontology": {"structure_changes": changes}}


def test_pure_removal_means_data_write_not_required():
    impact = structure_change_impact(_plan(
        object_removed=[{"entity_key": "operation_log"}],
        attribute_removed=[{"entity_key": "operation_log", "attr_key": "id"}],
        relationship_removed=[{"relationship_key": "service_order_records_log"}],
    ))

    assert impact["readable"] is True
    assert impact["has_changes"] is True
    assert impact["requires_data_write"] is False
    assert "全部是删除" in impact["reason"]


def test_any_addition_still_requires_data_write():
    for change in (
        {"object_added": [{"entity_key": "new_class"}]},
        {"attribute_added": [{"entity_key": "work_order", "attr_key": "wo_no"}]},
        {"attribute_type_changed": [{"entity_key": "work_order", "attr_key": "qty"}]},
        {"relationship_added": [{"relationship_key": "a_to_b"}]},
    ):
        impact = structure_change_impact(_plan(**change))
        assert impact["requires_data_write"] is True, change


def test_unreadable_changes_fall_back_to_full_scope():
    # 没有 structure_changes（旧计划/读取失败）→ 不可信，必须按用户选择全量写。
    assert structure_change_impact({"ontology": {}})["readable"] is False
    assert structure_change_impact(None)["readable"] is False
    assert structure_change_impact({"ontology": {}})["requires_data_write"] is True


def test_no_structural_change_does_not_skip_data():
    # 结构没变不代表数据没变（映射规则可能改过）：不能据此跳过数据步骤。
    impact = structure_change_impact(_plan(object_added=[], attribute_removed=[]))

    assert impact["readable"] is True
    assert impact["has_changes"] is False
    assert impact["requires_data_write"] is True


def test_additive_change_narrows_to_affected_classes(monkeypatch):
    """只在 1 个类上加字段 → 只写这个类，其余类不必重写。"""
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    monkeypatch.setattr("app.main.onn_target_synced_version", lambda *a, **k: False)
    plan = _plan(
        attribute_added=[{"entity_key": "work_order", "attr_key": "wo_no"}],
        object_removed=[{"entity_key": "operation_log"}],
    )
    decision = resolve_data_scope_narrowing(
        project_id=1,
        target_kind="m3",
        target_id=9,
        plan=plan,
        selected_classes=[],
        available_classes=["work_order", "personnel", "production_schedule"],
    )

    assert decision["skip_data"] is False
    assert decision["effective_classes"] == ["work_order"]
    assert "只有 1 个对象类受结构变更影响" in decision["reason"]


def test_repeat_sync_of_same_version_does_not_skip_data(monkeypatch):
    """真机缺口（2026-09-20，项目 226）：同一版本被反复同步时，"纯删除 → 不写数据"的收窄会让
    对象数据永远不重写，目标端真漂移也点不动。目标端已同步过本次这个版本 → 一律不收窄。
    """
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    monkeypatch.setattr("app.main.onn_target_synced_version", lambda *a, **k: True)
    plan = _plan(
        object_removed=[{"entity_key": "agent"}],
        attribute_removed=[{"entity_key": "agent", "attr_key": "AgentID"}],
        relationship_removed=[{"relationship_key": "agent_handles_dialogue"}],
    )

    decision = resolve_data_scope_narrowing(
        project_id=226,
        target_kind="m3",
        target_id=65,
        plan=plan,
        selected_classes=[],
        available_classes=["order", "product", "dialogue"],
        plan_id="dsp-abc",
        release_candidate_id=153,
    )

    assert decision["skip_data"] is False
    assert decision["structure_only"] is False
    assert decision["effective_classes"] is None
    assert "已同步过本次这个版本" in decision["reason"]


def test_first_sync_of_new_version_still_narrows_pure_deletion(monkeypatch):
    """同一版本首次同步（目标端还没同步过它）→ 保留原有收窄：纯删除不写数据。"""
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    monkeypatch.setattr("app.main.onn_target_synced_version", lambda *a, **k: False)
    plan = _plan(object_removed=[{"entity_key": "agent"}])

    decision = resolve_data_scope_narrowing(
        project_id=226,
        target_kind="m3",
        target_id=65,
        plan=plan,
        selected_classes=[],
        available_classes=["order", "product"],
        plan_id="dsp-new",
    )

    assert decision["skip_data"] is True
    assert decision["applied"] is True


def test_pure_deletion_does_not_narrow_when_target_structure_already_matches(monkeypatch):
    """目标端结构与本次本体一致（要删的都没了）→ 纯删除收窄的前提不成立，必须照常写数据。

    真机缺口（2026-09-20，项目 226）：重复同步同一版本时一直 skip_data，目标端漂移修不回来。
    """
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    plan = _plan(
        object_removed=[{"entity_key": "agent"}],
        attribute_removed=[{"entity_key": "agent", "attr_key": "AgentID"}],
    )

    decision = resolve_data_scope_narrowing(
        project_id=226,
        target_kind="m3",
        target_id=65,
        plan=plan,
        selected_classes=[],
        available_classes=["order", "product"],
        target_has_pending_structure_removal=False,
    )

    assert decision["skip_data"] is False
    assert decision["structure_only"] is False
    assert "目标端结构已经与本次本体一致" in decision["reason"]


def test_pure_deletion_still_narrows_when_target_still_has_the_removed_structure(monkeypatch):
    """目标端确实还留着本次要删的类 → 维持原有收窄（这是 P0-2/P1-5 验证过的行为）。"""
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    plan = _plan(object_removed=[{"entity_key": "agent"}])

    decision = resolve_data_scope_narrowing(
        project_id=226,
        target_kind="m3",
        target_id=65,
        plan=plan,
        selected_classes=[],
        available_classes=["order", "product"],
        target_has_pending_structure_removal=True,
    )

    assert decision["skip_data"] is True


def test_pending_structure_removal_detector_reads_m3_and_sql_shapes():
    from app.main import _target_has_pending_structure_removal

    # M3：远端还有待删的类 / 字段 / 关系类型
    assert _target_has_pending_structure_removal(
        target_kind="m3",
        m3_diff={"classes": {"removed": [{"class_name": "agent"}]}},
        sql_convergence=None,
    ) is True
    assert _target_has_pending_structure_removal(
        target_kind="onn",
        m3_diff={"classes": {"modified": [{"removed_fields": [{"name": "AgentID"}]}]}},
        sql_convergence=None,
    ) is True
    assert _target_has_pending_structure_removal(
        target_kind="m3",
        m3_diff={"classes": {"added": [{"class_name": "order"}]}, "relations": {}},
        sql_convergence=None,
    ) is False
    # SQL：目标库还有待删表 / 待删列
    assert _target_has_pending_structure_removal(
        target_kind="mysql",
        m3_diff=None,
        sql_convergence={"drop_tables": [{"table": "agent"}]},
    ) is True
    assert _target_has_pending_structure_removal(
        target_kind="postgresql",
        m3_diff=None,
        sql_convergence={"drop_columns": []},
    ) is False
    # 读不到目标结构 → None（维持原判，不额外放宽）
    assert _target_has_pending_structure_removal(
        target_kind="m3", m3_diff=None, sql_convergence=None
    ) is None
    assert _target_has_pending_structure_removal(
        target_kind="mysql", m3_diff=None, sql_convergence=None
    ) is None


def test_new_relationship_carries_both_endpoints(monkeypatch):
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    plan = _plan(relationship_added=[
        {"relationship_key": "a_to_b", "from_class": "work_order", "to_class": "product"}
    ])
    decision = resolve_data_scope_narrowing(
        project_id=1, target_kind="m3", target_id=9, plan=plan,
        selected_classes=[], available_classes=["work_order", "product", "personnel"],
    )

    # 新关系要有边/关联行，两端对象都必须在本次范围内
    assert decision["effective_classes"] == ["work_order", "product"]


def test_narrowing_respects_user_selection_and_no_ops_when_equal(monkeypatch):
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    plan = _plan(attribute_added=[{"entity_key": "work_order", "attr_key": "wo_no"}])

    # 用户只选了受影响的类 → 收窄后与用户选择等价 → 不标 applied
    same = resolve_data_scope_narrowing(
        project_id=1, target_kind="m3", target_id=9, plan=plan,
        selected_classes=["work_order"], available_classes=["work_order", "personnel"],
    )
    assert same["effective_classes"] is None

    # 受影响的类不在用户选择里 → 不擅自替换用户选择（宁可多写不可漏写）
    outside = resolve_data_scope_narrowing(
        project_id=1, target_kind="m3", target_id=9, plan=plan,
        selected_classes=["personnel"], available_classes=["work_order", "personnel"],
    )
    assert outside["effective_classes"] is None
    assert outside["skip_data"] is False


def test_rename_only_does_not_narrow_attribute_side(monkeypatch):
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    # 属性重命名保留数据（M3 alter class rename / SQL RENAME COLUMN）→ 数据侧无需重写
    impact = structure_change_impact(_plan(
        attribute_renamed=[{"entity_key": "work_order", "attr_key": "old"}]
    ))

    assert impact["requires_data_write"] is True  # 不是"纯删除"，仍走正常流程
    assert impact["affected_classes"] == set()


def test_narrowing_requires_m3_target_and_prior_sync(monkeypatch):
    plan = _plan(object_removed=[{"entity_key": "operation_log"}])

    # 数据库目标的结构收敛发生在数据批次里：不能剔除数据步骤，
    # 但纯删除变更应当"保留步骤、一行不写"（structure_only）。
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    sql_decision = resolve_data_scope_narrowing(
        project_id=1, target_kind="mysql", target_id=9, plan=plan
    )
    assert sql_decision["skip_data"] is False
    assert sql_decision["structure_only"] is True
    assert sql_decision["reason_code"] == "structure_only"
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: False)

    # M3 但没有此前同步记录 → 不收窄（目标为空却跳过数据会整体漏数据）
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: False)
    decision = resolve_data_scope_narrowing(
        project_id=1, target_kind="m3", target_id=9, plan=plan
    )
    assert decision["skip_data"] is False
    assert "没有此前的同步记录" in decision["reason"]

    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    decision = resolve_data_scope_narrowing(
        project_id=1, target_kind="m3", target_id=9, plan=plan
    )
    assert decision["skip_data"] is True
    assert decision["applied"] is True

def test_incremental_scope_disables_structure_narrowing(monkeypatch):
    """增量变更集已定义写入范围时，结构收窄必须让路。

    真实缺陷（项目 217 真机测出）：本体变更恰好是纯删除，于是 structure_only 把
    已批准的"某表 1 行更新"整批挡掉——增量行被静默跳过。
    """
    monkeypatch.setattr("app.main.onn_target_has_prior_sync", lambda *a, **k: True)
    plan = _plan(object_removed=[{"entity_key": "operation_log"}])

    for target_kind in ("m3", "mysql"):
        decision = resolve_data_scope_narrowing(
            project_id=1, target_kind=target_kind, target_id=9, plan=plan,
            incremental_scope=True,
        )
        assert decision["skip_data"] is False, target_kind
        assert decision["structure_only"] is False, target_kind
        assert decision["effective_classes"] is None, target_kind
        assert "增量变更集" in decision["reason"]

# ---------------------------------------------------------------- 管线零行写契约

def _minimal_plan():
    return {
        "ontology": {
            "classes": [
                {"class_name": "customer", "entity_key": "customer",
                 "attributes": [{"attr_key": "id", "field_name": "id", "canonical_type": "string"}]},
            ],
        },
        "mapping": {"rules": []},
        "sources": [
            {"scan_id": "scan-1", "table_name": "customer", "row_count": 10,
             "entity_key": "customer", "class_name": "customer"},
        ],
    }


def test_pipeline_sync_scope_forwards_write_data():
    """`write_data=False` 必须一路透传到管线作用域，否则空选择会被当成全量。

    真机缺陷：196 的纯删除批次 scope_config 带 `write_data=false`，但 `execute_publication_target`
    重建 scope 时只带 selected_classes/class_row_limits → 管线写了全部 9 个类（写入计数 1686）。
    """
    from app.pipeline.orchestrator import resolve_pipeline_scope
    from app.release_pipeline import build_pipeline_sync_scope

    plan = _minimal_plan()
    structure_only = build_pipeline_sync_scope(
        selected_classes=[], class_row_limits={}, write_data=False
    )
    assert structure_only["write_data"] is False
    assert resolve_pipeline_scope(plan, structure_only)["enabled_classes"] == set()

    # 未显式给 write_data 时不添加该键：仍是全量语义
    full = build_pipeline_sync_scope(selected_classes=[], class_row_limits={})
    assert "write_data" not in full
    assert resolve_pipeline_scope(plan, full)["enabled_classes"] is None

    # 显式 True 也不应被误当成"零写"
    explicit_full = build_pipeline_sync_scope(
        selected_classes=[], class_row_limits={}, write_data=True
    )
    assert resolve_pipeline_scope(plan, explicit_full)["enabled_classes"] is None


def test_write_data_false_yields_zero_class_scope():
    """`write_data=False`（数据库目标纯删除型结构变更）必须得到"一个类都不启用"的作用域。

    `enabled_classes` 在下游用 `is not None` 判定（mapping_ir），所以**空集合 = 不写任何行**；
    传 `None` 会被当成"全量"。这条契约没有测试保护时，一次误改成 `None` 就会静默全量重写。
    """
    from app.pipeline.orchestrator import resolve_pipeline_scope

    plan = _minimal_plan()
    zero = resolve_pipeline_scope(plan, {"write_data": False, "selected_classes": []})
    assert zero["enabled_classes"] == set()
    assert zero["relation_scope_classes"] == set()
    assert zero["enabled_classes"] is not None  # None 会被下游读成"全量"

    # 没带该标志时仍是全量（None），确认标志是唯一开关
    full = resolve_pipeline_scope(plan, {"selected_classes": []})
    assert full["enabled_classes"] is None

    # 即使同时给了 selected_classes，零行写也必须赢（结构收敛专用批次）
    still_zero = resolve_pipeline_scope(
        plan, {"write_data": False, "selected_classes": ["customer"]}
    )
    assert still_zero["enabled_classes"] == set()


def test_batch_predating_namespace_is_not_prior_sync_evidence():
    """蓝绿切换后，早于新命名空间创建的批次不能作为"已写入该命名空间"的证据。

    本轮真实缺陷：换了命名空间但 target 没变，收窄判定把新建的空命名空间当成"已同步过"，
    纯删除的结构变更于是把 `data` 步整步剔除，全量重推变成只推结构。
    """
    from app.main import batch_can_cover_namespace

    assert batch_can_cover_namespace("2026-09-20T10:00:00+08:00", "2026-09-20T17:00:00+08:00") is False
    assert batch_can_cover_namespace("2026-09-20T17:01:00+08:00", "2026-09-20T17:00:00+08:00") is True
    # 任一时间缺失都不能"算作已同步"（保守＝全量写）
    assert batch_can_cover_namespace("", "2026-09-20T17:00:00+08:00") is False
    assert batch_can_cover_namespace("2026-09-20T17:01:00+08:00", "") is False


def test_new_namespace_disables_data_scope_narrowing(monkeypatch):
    """新命名空间下，即使本体侧结构变更全是删除，也必须保留数据写入。"""
    seen = {}

    def fake_prior_sync(project_id, target_id, *, namespace_id=None):
        seen["namespace_id"] = namespace_id
        return False  # 该命名空间没有此前同步

    monkeypatch.setattr("app.main.onn_target_has_prior_sync", fake_prior_sync)
    decision = resolve_data_scope_narrowing(
        project_id=217,
        target_kind="m3",
        target_id=59,
        namespace_id=39,
        plan=_plan(
            object_removed=[{"entity_key": "operation_log"}],
            relationship_removed=[{"relationship_key": "service_order_records_log"}],
        ),
        available_classes=["service_order", "customer"],
    )

    assert seen["namespace_id"] == 39, "命名空间必须传给此前同步证据判定，否则蓝绿切换会被误判"
    assert decision["skip_data"] is False
    assert decision["structure_only"] is False
    assert decision["applied"] is False
    assert "命名空间" in decision["reason"]
