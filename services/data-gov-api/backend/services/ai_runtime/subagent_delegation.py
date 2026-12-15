"""当前正在执行的委派（`task` 工具调用）身份，供子代理 span 精确归属。

背景：子代理自己的 span 要归到它那一次委派对应的子 Run，才能进右侧子 Agent tab。

- **工具 span** 有 LangGraph 命名空间（`tools:<委派命名空间>|tools:<...>`），可以按前缀
  精确归属（见 `collector._subagent_scope` 与 `execution_chain_query._agent_transcripts`）。
- **模型 span** 没有命名空间，只能按角色找子 Run；同角色并行派发时角色不唯一，只能放弃
  归属（模型的推理文本就丢在主 Agent 名下）。

`task` 工具开始执行时把它的 run id 放进 ContextVar；子代理的模型回调与它**在同一个
async 上下文里**执行（并行工具调用各自持有上下文副本），因此能在 metadata 里带上
`data_gov_subagent_key`，采集器据此精确定位子 Run——并行派发同角色也能分开。
"""

from __future__ import annotations

from contextvars import ContextVar, Token

# 采集器写入的 metadata 键：值为子 Run 的 agent_key（`subagent:<task 工具 run id>`）。
SUBAGENT_METADATA_KEY = "data_gov_subagent_key"

_CURRENT_DELEGATION_TASK_RUN_ID: ContextVar[str] = ContextVar(
    "data_gov_subagent_task_run_id",
    default="",
)


def bind_subagent_delegation(task_run_id: str) -> Token:
    """进入某次委派：返回用于还原的 token。"""

    return _CURRENT_DELEGATION_TASK_RUN_ID.set(str(task_run_id or "").strip())


def reset_subagent_delegation(token: Token) -> None:
    try:
        _CURRENT_DELEGATION_TASK_RUN_ID.reset(token)
    except (ValueError, LookupError):
        # 跨上下文还原（并行分支/线程切换）时退化为清空，避免抛出中断整轮执行
        _CURRENT_DELEGATION_TASK_RUN_ID.set("")


def current_subagent_delegation() -> str:
    return str(_CURRENT_DELEGATION_TASK_RUN_ID.get() or "").strip()


def current_subagent_agent_key() -> str:
    """当前委派对应的子 Run agent_key；不在委派内时返回空串。"""

    task_run_id = current_subagent_delegation()
    return f"subagent:{task_run_id}" if task_run_id else ""


def subagent_metadata_keys() -> dict[str, str]:
    """给回调 metadata 补的键值（不在委派内时为空字典）。"""

    agent_key = current_subagent_agent_key()
    return {SUBAGENT_METADATA_KEY: agent_key} if agent_key else {}


__all__ = [
    "SUBAGENT_METADATA_KEY",
    "bind_subagent_delegation",
    "current_subagent_agent_key",
    "current_subagent_delegation",
    "reset_subagent_delegation",
    "subagent_metadata_keys",
]
