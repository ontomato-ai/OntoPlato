# 动作命令速查

已进入流程的事项由 `ontoplato-workflow-operator` 处理。查询待办只读 `inbox`，审批按用户的明确决定办理。

`node <this-skill>/scripts/ontomato.mjs <command>`

| 命令 | 用途 |
| --- | --- |
| `actions` | 列出当前身份可执行的独立动作候选，检查 `agentAvailable` 和 `agentUnavailableReason` |
| `run <actionId> [<json\|@file>]` | 明确要求执行独立动作时调用一次。成功返回 `{ok,actionId,result,spendTimeMs}`。按实际结果说明变更，若回执只说明执行结束，按需用 `ontoplato-query` 核对目标记录 |

授权不足、目标不可读或超出范围、业务前置条件不满足会分别返回原因。说明实际原因，不要将失败当成空结果，不换身份或反复换参数试跑。
