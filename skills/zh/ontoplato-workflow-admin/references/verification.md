# 启用后的流程验证

仅在验证已激活版本时使用。草稿通过 `wf-query <workflowId>` 核对，不要为验证草稿激活流程。

## 已激活版本检查

```bash
node <this-skill>/scripts/client.mjs verify <workflowId>
```

检查项包括：`status=ACTIVE`、`version>=1`、canonical `definition` 存在且 schema 为 `ontomato.workflow.v2`、节点 ID 唯一、`startNode` 与 transition 端点有效、每个节点有合法 `capability/performer/completionPolicy`、human 节点有 `actor`、Agent 节点有 `agent.id/instruction`、`actor` 的 expansion/multiplicity/dispatch/selector 组合合法（含 `actors` 必须 `assign`）、声明 `timeout` 的节点必须是 `human` 且 `afterSeconds` 为正数且不超过一年并至少配置一条 `outcome="timed_out"` 迁移、`steps` 授权投影非空；声明 `runContract` 时当前生效版本对应的“我的待办（`pending`）”与“单据详情（`detail`）”两个已发布 MetricView 均已真实生成。投影层另核对每步 `roleCode` 有成员、`actionId` 非空、兼容 `invocationMode=manual`、`actorPolicy` 完整（`rule` 含 `metricViewId/metricRevision`，`agent` 含 `agentId` 与必填 `executionPrincipalId`）。任一项失败必须先修正定义。

## 实际办理验证

仅在要求验证真实办理且有获准的测试环境、身份和数据时，按本次流程涉及的场景选择下列步骤。使用 `ontoplato-workflow-operator` 办理，不能为跑通验收给自己加角色。

1. 发起人执行发起动作并验证返回 `targetClass` 与 `run_id` / `id`；
2. 用 `run-status` 核对 `nodes[]`、`workItems[]`、`transitions[]`；真人办理优先走 `POST /runs/:runId/work-items/:workItemId/decide`，Agent 等输入走 `answer-item`，固定服务节点由对应执行主体 `tick`；
3. **适用的反面用例**：非当前 WorkItem 重复执行、无授权人员执行（`notGranted`）、`caseScoped` 同角色非承办人直接执行（未授权）、驳回（对应 outcome 与状态正确且停止错误分支）；
4. 多主体场景至少覆盖 `all`、`any` 或 `quorum` 中与业务实际相同的一种，核对剩余 WorkItem 的取消/保持行为；
5. 配置 `timeout` 时，在测试环境让一个待办到期且不办理，核对旧 WorkItem 变为 `timed_out`、节点沿显式 `timed_out` 边继续，且提前提交的待办不被超时覆盖；
6. 任务触发用 `trigger-run` + `trigger-history`；HTTP/MQ 再核对 Trigger Run 的 `trigger`、Workflow Run ID 和 `variables.event` 载荷。
