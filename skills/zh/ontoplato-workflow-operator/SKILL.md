---
name: ontoplato-workflow-operator
description: 查看和办理我的待办与申请：看有哪些待办、我发起的申请走到哪一步，按明确要求同意、驳回、转交或答复，发起请假、报销等申请，执行单项业务操作，办理一次性临时事项，并按实际结果反馈。设计或修改流程用 ontoplato-workflow-admin。
compatibility: Node.js 24+
---

# 业务办理

用当前登录身份办用户指定的事。目标、决定和必要参数已明确就直接调用。多个候选无法区分、缺少必要业务信息或用户还没作出决定时，才问缺的部分。

从工作区根目录运行 `node <this-skill>/scripts/client.mjs <命令>`，`<this-skill>` 为本技能目录，`@file` 相对于工作区根目录。平台内使用宿主注入的身份。外部连接、命令示例和故障处理见[办理参考](references/operations.md)。`--dry-run` 只在本地展示请求，不能证明有权限或已完成办理。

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

## 对用户说明与卡点

用流程名、步骤名、申请人和业务对象名称讲办了什么、结果如何、下一步等谁。不提 `runId`、`workItemId`、`actionId`、WorkItem、Praxis、Case、`caseScoped` 或 JSON 字段名，用户明确问技术细节时再给。

办不成时先交代已办成的事项，再按回执的 HTTP 状态、`code` 和说明分流，不猜，也不转贴 `detail`、HTML 或堆栈。完整对照见[办理参考](references/operations.md#错误与处理)：

- **条件还不满足**：前置条件不满足表示业务状态还没轮到或不符合办理条件，用 `run-status` 或 `dsl` 查明当前状态后告诉用户，不是权限问题。缺参数先补齐。
- **权限不足或超出范围（403）**：原任务是流程待办时，先按 `inbox` 核对是否轮到本人；不是本人可办的待办（如非当前承办人、已被指派给他人）交由当前承办人或发起人处理。其余按结构化 403 报出缺失的权限名称，并按 `ontoplato-permission`「看懂被拒并指路」区分找对象作者还是本域管理员。
- **超出智能体能办的范围**：动作需要上传文件时，请用户在应用页面上传后办理；当前处于应用或对话预览中被拒（`PREVIEW_WRITE_FORBIDDEN`），说明预览不做真实办理，请到正式页面或正式对话中办理；动作未发布或已停用，请动作维护人处理。
- **流程服务连不上**：待办、发起和审批暂时做不了，独立动作仍可办理；用 `praxis-health` 确认后请管理员排查，不说成平台不支持。
- **一次性故障或平台缺口**：5xx、超时、凭据过期只说明本次没成功，稍后重试或重新登录。核对 `ontoplato-product-guide` 确认当前版本确实不支持所需办理方式后，才用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。

设计固定流程用 `ontoplato-workflow-admin`，管理组织与权限用 `ontoplato-permission`。
