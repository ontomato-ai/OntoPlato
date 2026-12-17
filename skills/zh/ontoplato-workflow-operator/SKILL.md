---
name: ontoplato-workflow-operator
description: 查询本人待办和流程进度，按明确要求审批、指派、答复、发起流程或执行独立动作，办理一次性 Case 并按实际状态反馈。
compatibility: Node.js 24+
---

# 业务办理

用当前登录身份办用户指定的事。目标、决定和必要参数已明确就直接调用。多个候选无法区分、缺少必要业务信息或用户还没作出决定时，才问缺的部分。

从本技能目录运行 `node scripts/client.mjs <命令>`。平台内使用宿主注入的身份。外部连接、命令示例和故障处理见[办理参考](references/operations.md)。`--dry-run` 只在本地展示请求，不能证明有权限或已完成办理。

## 按用户要求选操作

| 用户要做什么 | 用什么命令，何时结束 |
| --- | --- |
| 看看我有哪些待办 | 只查本人要处理的 `inbox`。返回 `[]` 就答“当前没有待办”并结束，无需查发起记录。非空时按流程和当前节点列出，缺少详情才用 `item <runId> <workItemId>` |
| 查我发起的申请进度 | 用 `runs --mine` 查本人发起的实例。对指定申请用 `run-status <runId>` 查当前节点、承办人和等待或终止原因。只概括实际查到的范围，不能从部分记录推断全部申请的状态 |
| 同意、驳回或转交某一项 | 在 `inbox` 中按流程、申请人、业务对象和节点定位当前项。按用户决定用 `decide-item <runId> <workItemId> approve\|reject [comment]` 或 `assign-item <runId> <workItemId> <principal>` |
| 回复流程中的问题 | 对 `agentQuestion` 读取 `interaction`，用已有答复或询问缺失内容，再用 `answer-item <runId> <workItemId> <message>` 送回原会话 |
| 提交新申请 | 用 `workflows "<原话>"` 找匹配的 ACTIVE 流程，按 `template <workflowId>` 的开始节点组织输入，调用一次 `start <workflowId> '<inputsJson>'`。只要求发起时，报告返回的实例进度，保留后续审批 |
| 执行独立动作 | 已明确是独立动作或无匹配流程时，用 `my-actions` 或 `find <关键词> [className]` 查候选。按返回的参数或 `action <actionId>` 调用一次 `run <actionId> <json\|@file>` |
| 办理一次性 Case | 先看[临时流程与清理](references/case.md)。`temp-save` 默认激活，只存草稿要用 `--draft`，明确要求发起才加 `--run` |

## 以实际办理结果作答

- **区分流程和动作**。已在流程中的同一步只走 WorkItem，不能再直接 `run`。流程内的 `caseScoped` 动作只由当前承办人办理，未出现在独立动作列表不能说明无法办理待办。独立动作的授权、范围与前置条件由服务端判断。
- **区分标识**。用当前项的 `runId`、`workItemId` 办理。审批动作参数中的 `run_id` 是业务对象 ID。只在没有 WorkItem 的旧固定步骤中使用 `decide` 或 `assign`。
- **只推进用户指定的事项**。一次决定后按回执说明该项结果。需要确认整个流程的进度时读取 `run-status`。自动节点由引擎推进，等待下一位承办人、等待用户答复和流程完成分别说明。不得代办下一项、改角色或直接修改账本。
- **按拒绝原因处理**。缺参时先查动作定义，只有无法补齐的业务值才询问。被拒绝时说明具体限制，不换身份重试。需要找承办人时才查 `org-graph`。

设计固定流程用 `ontoplato-workflow-admin`，管理组织与权限用 `ontoplato-permission`。
