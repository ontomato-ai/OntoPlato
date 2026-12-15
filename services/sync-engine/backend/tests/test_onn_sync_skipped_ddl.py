"""运行级「未执行的破坏性结构变更」汇总测试。

背景（真机 196 v0.17，见 docs/lessons/bugs.md）：SQL 目标的结构收敛在数据批次内，
``review``/``ddl_only`` 策略下破坏性 DDL（删列/删表/**改列类型**）只记入 sink 的
``destructive_ddl_plan`` 不执行。该清单此前**没有任何读方**，运行显示「已完成」而
目标结构其实没收敛。这里锁住三条：
1. 步骤载荷顶层有 ``skipped_ddl`` 时能被汇总（并带 step_key）；
2. 步骤载荷是批次详情时能从 ``tasks[].runtime_summary.skipped_ddl`` 兜底汇总；
3. 没有该字段时返回空列表，绝不抛异常（旧运行记录仍然可读）。
"""
from app.main import collect_onn_sync_skipped_ddl


def test_collects_from_step_result_payload():
    steps = [
        {
            "step_key": "data",
            "result_payload": {
                "skipped_ddl": [
                    {"kind": "type_change", "table": "process_route", "column": "process_seq",
                     "from": "bigint", "to": "double"},
                ],
            },
        },
    ]

    collected = collect_onn_sync_skipped_ddl(steps)

    assert len(collected) == 1
    assert collected[0]["kind"] == "type_change"
    assert collected[0]["table"] == "process_route"
    assert collected[0]["step_key"] == "data"


def test_collects_from_batch_payload_tasks_runtime_summary():
    steps = [
        {
            "step_key": "data",
            "result_payload": {
                "id": 176,
                "tasks": [
                    {"id": 169, "target_id": 56, "runtime_summary": {
                        "stage": "complete",
                        "skipped_ddl": [{"kind": "drop_column", "table": "equipment", "column": "legacy"}],
                    }},
                    {"id": 170, "target_id": 54, "runtime_summary": {"stage": "complete"}},
                ],
            },
        },
    ]

    collected = collect_onn_sync_skipped_ddl(steps)

    assert len(collected) == 1
    assert collected[0]["kind"] == "drop_column"
    assert collected[0]["target_id"] == 56
    assert collected[0]["step_key"] == "data"


def test_supports_json_string_step_payload_and_absent_field():
    steps = [
        {"step_key": "data", "result_payload": '{"skipped_ddl": [{"kind": "drop_table", "table": "t"}]}'},
        {"step_key": "jsonrule", "result_payload": {"summary": {"skipped_ddl": [{"kind": "drop_table", "table": "u"}]}}},
        {"step_key": "term", "result_payload": {}},
        {"step_key": "knowledge"},
        "not-a-step",
    ]

    collected = collect_onn_sync_skipped_ddl(steps)

    assert [item["table"] for item in collected] == ["t", "u"]
    assert collect_onn_sync_skipped_ddl(None) == []
    assert collect_onn_sync_skipped_ddl([]) == []
