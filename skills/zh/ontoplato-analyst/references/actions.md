# 动作命令速查

涉及流程路由、Praxis 账本待办（`inbox`/`decide`）、临时流程编排或完整业务办理规范时，请直接遵循 `ontoplato-workflow-operator` 技能。

本技能随包 CLI（`node <this-skill>/scripts/ontomato.mjs`）保留了三个直连动作/待办的轻量封装命令，均严格以当前已认证主体与生效角色授权为边界：

| 命令 | 用途 |
| --- | --- |
| `pending [--flow <流程ID或名称>] [--limit n]` | 按已记录来源执行生效流程的已发布待办指标（`--limit` 默认 20）；0 行为合法空结果，缺少待办指标定义会报错 |
| `actions` | 调用 `POST /action/queryList`（`purpose: "execute"`），列出当前有效角色有权执行的候选动作及 `agentAvailable` 状态 |
| `run <actionId> [<json\|@file>]` | 调用 `POST /action/execute` 执行一次已授权动作；写动作返回 `{"completed":true}`，实际变更须通过 `pending` 或 `ontoplato-query` 回读确认 |

## 拒绝分层与边界

执行器按顺序校验三层，拒绝时退出码为 1 并输出对应原因，切勿绕过或伪装成空结果：

1. **动作执行授权**（`No role grants this action`）：当前角色没有有效的直接授权或激活流程授权（草稿或未激活流程不授任何权限）。
2. **声明目标对象**（`outside the scope granted`）：目标对象不可读或超出角色行权限与授权范围。
3. **业务前置条件**（`Action preconditions are not met`）：单据当前状态不满足前置条件；不要反复换参重试，不要在业务参数中传身份字段，也不要用 `run` 试探步骤是否存在。

如果该步骤已经在 Praxis 流程运行账本中，请务必使用 `ontoplato-workflow-operator` 的 `inbox` → `decide`，不要再对同一步直接 `run`。
