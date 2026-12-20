from types import SimpleNamespace

from services.ai_runtime.deepagents_kernel_mixins import (
    _business_question_execution_guidance,
)


def test_business_question_guidance_avoids_redundant_schema_and_script_roundtrips():
    guidance = _business_question_execution_guidance(
        SimpleNamespace(module=" DATA_GOVERNANCE ", stage=" business_question ")
    )

    assert "目标物理表名和本次统计所需的全部实际字段名" in guidance
    assert "此时跳过 `fetch_schemas`" in guidance
    assert "有歧义或导出明确报字段错误时才查 Schema" in guidance
    assert "不要重复调用 `fetch_schemas`" in guidance
    assert "一次 `execute` 的 Python heredoc 直接读取" in guidance
    assert "输出校验过的结果" in guidance
    assert "不要先用 `write_file`" in guidance
    assert "不要为寻找工作区路径反复调用 `ls`" in guidance
    assert "只有首次执行明确返回路径或脚本错误时才修正并重试" in guidance


def test_business_question_guidance_does_not_change_other_runtime_stages():
    guidance = _business_question_execution_guidance(
        SimpleNamespace(module="data_governance", stage="knowledge_question")
    )

    assert guidance == ""
