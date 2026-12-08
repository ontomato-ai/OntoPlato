"""同一次样例试跑中，合批提交已准备好的 LLM 样本。"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

# 同步插件 sample-validation 单请求上限为 100。使用更小的批次控制单次请求的耗时和失败范围。
_MAX_REQUEST_SAMPLES = 100
DEFAULT_BATCH_SAMPLES = 24


async def dispatch_llm_dry_run_samples(
    *,
    project_id: int,
    sample_groups: Sequence[Sequence[dict[str, Any]]],
    validate: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    max_samples: int = DEFAULT_BATCH_SAMPLES,
) -> list[dict[str, Any] | Exception]:
    """输入每组对应一条规则，按原顺序返回其插件结果或请求异常。此层不访问数据库。"""
    if not 1 <= max_samples <= _MAX_REQUEST_SAMPLES:
        raise ValueError("LLM 结构化样本批次上限必须在 1 到 100 之间")

    results: list[dict[str, Any] | Exception] = [{"results": []} for _ in sample_groups]
    batch: list[dict[str, Any]] = []
    refs: dict[str, tuple[int, str]] = {}

    async def flush() -> None:
        try:
            response = await validate({"project_id": project_id, "samples": batch})
            response_results = response.get("results")
            if not isinstance(response_results, list):
                raise ValueError("数据同步插件缺少 LLM 结构化样本结果")
        except Exception as exc:
            # 保留规则级执行错误，只影响本请求包含的规则。取消信号直接向上传递。
            for group_index, _ in refs.values():
                results[group_index] = exc
            return

        returned = {
            item.get("sample_id"): item
            for item in response_results
            if isinstance(item, dict) and isinstance(item.get("sample_id"), str)
        }
        for wire_id, (group_index, local_id) in refs.items():
            group_result = results[group_index]
            if wire_id in returned and isinstance(group_result, dict):
                group_result["results"].append({**returned[wire_id], "sample_id": local_id})

    for group_index, group in enumerate(sample_groups):
        node_groups: dict[str, str] = {}
        for sample_index, sample in enumerate(group):
            if isinstance(results[group_index], Exception):
                break
            wire_id = f"{group_index}:{sample_index}"
            step = sample.get("execution_step") or {}
            node_key = str(step.get("node_key") or "")
            rate_limit_group = node_groups.setdefault(node_key, wire_id)
            refs[wire_id] = (group_index, sample["sample_id"])
            batch.append({**sample, "sample_id": wire_id, "rate_limit_group": rate_limit_group})
            if len(batch) == max_samples:
                await flush()
                batch, refs = [], {}
    if batch:
        await flush()
    return results
