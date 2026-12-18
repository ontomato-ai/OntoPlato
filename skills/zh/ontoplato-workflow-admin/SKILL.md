---
name: ontoplato-workflow-admin
description: 设置审批流程和自动提醒：设计、修改或启用请假、报销、采购等多步审批与办理流程，配置谁审批、驳回回到哪、会签或任一人通过、一次性临时流程，以及按时间定时或按数据变化自动触发的任务。查看或办理已有待办用 ontoplato-workflow-operator，只需一个单步业务操作用 ontoplato-capability-builder。
compatibility: Node.js 24+
---

# 流程编排

先看已有流程和当前任务。只需一个独立操作时使用 `ontoplato-capability-builder`。需要跨步骤保留状态、按角色交接或等待审批时才编排流程。只问无法从现有定义和上下文确定的业务选择，例如谁审批、驳回后回哪一步。

## 按要求做到哪一步

使用当前身份运行 `node <this-skill>/scripts/client.mjs <命令>`，`<this-skill>` 为本技能目录。保存需要流程保存权限，修改已有定义还要目标编辑权。按实际操作处理权限，不假设每项任务都需要域管理员。仅在首次接入或调整连接时查[连接与账本配置](references/environment.md)。

| 用户目的 | 办法与完成依据 |
| --- | --- |
| 看现状或讨论方案 | 用 `wf-query [id]` 查看定义，按需用 `subjects` 查角色。只读，不改配置。 |
| 新建或修改草稿 | 按[流程定义和步骤动作](references/workflow-definition.md)准备定义。执行 `wf-save @workflow.json`，按返回 ID 用 `wf-query <id>` 核对变更。草稿不激活、不发放步骤授权。 |
| 启用流程 | 执行 `wf-activate <id>`，核对版本及 `activationNotes`。用 `verify <id>` 检查已激活版本。未改定义不要重复激活，重复操作会产生新版本并重发授权。 |
| 配置或修改触发器 | 先查 `trigger-targets`，按[触发器参考](references/triggers.md)配置并回读。设置触发条件不等于要求立即执行。 |
| 验证实际流转 | 依据[启用后的流程验证](references/verification.md)选择测试身份和相关步骤。没有实测时只报告已查证的配置。 |
| 停用或删除 | 仅在明确要求时执行。停用 `wf-deactivate <id>` 回收该版本授权并保留记录。删除 `wf-delete <id>` 只接受草稿或已停用流程。 |

其他层与日常执行一律交由对应原子技能，不在本技能重复展开：

| 需要做什么 | 使用哪个技能 |
| --- | --- |
| 维护事实对象、属性、关系（含 `n:n`）与数据源映射 | `ontoplato-model-builder` |
| 编写、试跑并发布 Action、MetricView 与函数（`save -> trial -> publish`） | `ontoplato-capability-builder` |
| 配置组织树、成员、岗位、角色、三类策略、行列数据权限、API Key 与目录同步 | `ontoplato-permission` |
| 维护与查询业务知识 | `ontoplato-knowledge-governance` |
| 日常发起、待办审批、办理 WorkItem 与执行业务 Action | `ontoplato-workflow-operator` |

平台内从工作区根目录使用 `tmp/` 存放临时定义。

## 对用户说明与卡点

向用户讲流程有哪几步、每步由谁办、什么情况走哪条分支、驳回回到哪、什么时候自动触发，以及现在是草稿还是已启用、启用后谁会收到待办。不提 Praxis、Workflow、WorkItem、Case、`runContract`、`roleCode`、`scope` 取值、performer、`caseScoped` 或内部 ID，用户明确问技术细节时再给。

办不成时先交代已完成的步骤（如草稿已保存），再按报错中的 HTTP 状态、`code`、`message`、`params` 或 `activationNotes` 分流，不猜，也不转贴 `detail`、HTML 或堆栈：

- **缺数据、动作或人员配置**：运行单据缺字段或组织字段，转 `ontoplato-model-builder`；步骤要用的动作不存在或未发布，转 `ontoplato-capability-builder`；步骤角色没有成员或办理人不在对应组织中，转 `ontoplato-permission`。说明哪一步因此不能生效。
- **权限不足（403）**：按 `params` 里的操作或对象名称（如 `operationLabel`、`objectKindLabel`、`verbLabel`）说明缺哪项。缺流程保存、启用或触发器维护等管理操作（`MANAGEMENT_FORBIDDEN`），请本域管理员授权；要改他人流程而缺编辑权（`OBJECT_FORBIDDEN` 且 `verb` 为 `EDIT`），或流程是他人私有草稿（`PRIVATE_DRAFT`），请该流程作者或有编辑权的人添加协作者。
- **流程服务连不上或未开通**：命令报流程服务不可达，或 `domain-praxis-check` 显示本域尚未开通时，说明定义已保存到哪一步、启用或运行暂时做不了，请管理员核对服务状态；这不是平台不支持。
- **一次性故障或平台缺口**：5xx、超时、凭据过期或参数错误只说明本次没成功，修正后重试。核对本技能参考与 `ontoplato-product-guide` 后确认当前版本确实不支持所需的流转方式，才用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。

## 设计业务流程

1. **运行对象**：单次流转承载什么业务单据（如 `leave_request`）→ 事实层类 + 主键 + 业务字段。
2. **`runContract`**：单号 / 当前节点 / 状态 / 负责人在运行类上的字段映射。
3. **节点与迁移**：哪些节点、每个节点是 `service/human/agent` 哪一种 performer、允许的 outcome 与默认分支是什么。
4. **每步角色**：使用域内已有 `roleName` 作为步骤 `roleCode`。
5. **授权范围（`scope`）**：`all` / `self_organization` / `self_subtree` / `self_descendants` / `initiated_by_self` / `assigned_to_self`。
6. **参与者与完成策略**：单体、角色全员、任意一人、法定人数、按记录展开还是按上游产出展开；同时决定 `caseScoped` 是否收紧到当前承办人。
7. **提交要件**：发起必填项与由平台/脚本自动计算的字段。

OntoPlato 负责定义、发布和授权能力；Ontopraxis（Praxis）把生效的 Workflow 编译成冻结的 RunTemplate，维护 `Run → NodeInstance → WorkItem → NodeTransition` 状态并驱动工作项流转。两边需同时成立：

| 要素 | 作用 | 不是 |
| --- | --- | --- |
| `Workflow` + `definition` | **运行图与发布单元**：Praxis 用生效版本编译 RunTemplate；节点、迁移、参与者展开和完成策略都在这里 | 不是业务事实类，也不是 Action 本身 |
| `steps` 授权投影 | 当前平台激活时生成 `role × action` 授权、校验角色成员并保持管理页兼容 | 不是第二套运行图 |
| 节点 `capability` / `Action` | 真正干活的写函数；谁能跑、何时能跑的业务条件写在 Action 自己身上 | 不是流程节点 |
| `authorization.roleCode` / 兼容 `roleCode` | 授权主体：激活时按 `roleName` 解析为域内角色 | 不是最终承办人 |
| `runContract` | 业务运行对象上的字段投影：单号 / 当前节点 / 状态 / 负责人 | 不是表结构 |

核心运行时规则：

- **节点 performer 决定谁执行**：`service` 由服务身份自动执行，`human` 必须由真人 WorkItem 完成，`agent` 由 Agent 完成 WorkItem。
- **参与者展开决定有多少工作项**：`actor.expansion` + `multiplicity` 生成一个人、多个人、多条记录或多条上游产出的 WorkItem；`completionPolicy` 再决定 `singleImmediate / all / any / quorum / percentage / manual` 何时完成。
- **规则或 Agent selector 只选人**：`performer:"human"` 的节点即使 selector 是 `agent`，Agent 也只返回 `assignedTo`，实际办理仍是真人。Agent 真正执行时节点必须是 `performer:"agent"` 并配置 `agent.id/instruction`。
- **按节点类型选择执行身份。** 人工节点使用 `actor`，服务和 Agent 节点使用 `requester / triggerExecutor / system / {kind:"principal",id}`。以审批人身份回写时，把写入动作配置在审批节点。
- **人工 WorkItem 办理**：Praxis 创建 NodeInstance 和 WorkItem 后等待办理。`available/assigned` 工作项由 eligible 主体领取或指派。`waiting_input` 表示 Agent 正在等待执行主体补充信息。
- **人工任务超时**：`performer:"human"` 的节点可声明 `timeout: {"afterSeconds": N}`；到期仍未办理的 WorkItem 由 Praxis 系统记为 `timed_out`，关闭同节点其余未结束项，并沿该节点显式声明的 `outcome:"timed_out"` 迁移继续。超时不执行该人工节点的 Action；需要后续补偿时放在超时边后的节点。
- **承办人改钉**：Praxis 提供 WorkItem assignment 接口；已钉住的工作项仅当前承办人、Run `requester` 或管理角色可改钉，同角色成员不可抢单。
- **业务前置条件仍在 Action**：Praxis 管理运行账本和承办人，Action 的 `submissionCriteria` 继续判定业务对象是否处于可办理状态。

## 角色、范围与激活

- 用 `subjects` 核对 `roleCode` 对应的域内角色和实际成员。角色与成员配置见 `ontoplato-permission`。
- **步骤 `scope` 与组织授权协同**：当步骤使用 `self_organization` / `self_subtree` / `self_descendants` 范围时，要求运行对象声明 `runContract.orgField`，且办理人处于对应的组织树结构中。
- 激活会冻结版本、写入步骤授权并生成待办和详情查询。若返回 `activationNotes`，区分已激活的流程和未生成的查询，说明实际影响。

## 命令速查

| 命令 | 作用 |
| --- | --- |
| `login / me / me-full / ping` | 认证检查与环境探活 |
| `domains / domain-create / domain-praxis-check [domainId]` | 域管理（建域须显式传 `adminPassword`）与 Praxis 开通核对 |
| `subjects` | 域内主体及有效角色（核对步骤角色成员） |
| `business-config / datasource-multi / praxis-multisource-save / praxis-multisource-check` | 业务配置与双源账本配置核对 |
| `wf-save / wf-query / wf-activate / wf-deactivate / wf-delete / wf-grants / wf-access` | Workflow 编排、激活与授权查看 |
| `trigger-list / trigger-get / trigger-targets / trigger-create / trigger-update / trigger-status / trigger-run / trigger-history / trigger-delete` | 任务触发维护与运行记录 |
| `verify <workflowId>` | 已激活版本的静态检查 |

所有写命令均支持 `--dry-run`。管理员客户端不提供 `run`，日常执行请使用 `ontoplato-workflow-operator`。

## 关键约束与安全红线

- **不要把真实密码、token 或 API Key 写进技能文件、日志或对话**；一律通过环境变量注入。`datasource-multi` / `praxis-multisource-save` 的 dry-run 会遮蔽常见密码字段，生产回执仍按敏感信息处理。
- 组织、角色、授权与流程均为**真实域数据**。只按用户明确要求删除、停用或临时赋权，验收后及时恢复临时改动。
- `Action` 发布后代码冻结；`Workflow` 保存为草稿不授权，激活后生效；生效中流程须先 `wf-deactivate` 才能删除。
- `caseScoped` 节点与 Case 专属 Action 绝不通过补角色级直接授权“放行”；只能由当前承办人对当前 WorkItem 通过 `decide-item` 执行。
