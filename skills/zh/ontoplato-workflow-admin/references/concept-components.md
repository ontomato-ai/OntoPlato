# 概念组件维护

域管理员维护的是本体的概念资产，不是应用交付物。范围包括事实层、能力层和治理层；应用、面板、投影以及产品层的智能体定义不在这里维护。

| 层级 | 概念组件 | 页面 | 本客户端 |
| --- | --- | --- | --- |
| 事实层 | 对象类型、属性、关系 | `/ontology/objects`、`/ontology/attributes`、`/ontology/relations` | `object-type-*`、`attribute-*`、`relationship-*` |
| 事实层 | 业务知识 | `/ontology/knowledge` | `knowledge-search`；写入走 `ontoplato-knowledge-governance` |
| 事实层 | 可视化建模 | `/ontology/visual-modeling` | 同一组模型命令，不在页面外另造模型 |
| 能力层 | 指标视图 | `/ontology/assets/metrics` | `metric-*` |
| 能力层 | 函数 | `/ontology/assets/functions` | `function-*` |
| 能力层 | 动作 | `/ontology/assets/actions` | `action-*` |
| 能力层 | 工作流 | `/ontology/assets/workflows` | `wf-*` |
| 能力层 | 任务触发 | `/ontology/assets/triggers` | `trigger-*` |
| 能力层 | 技能 | `/ontology/skills` | `skills`、`skill-files`、`skill-import`、`skill-export`、`skill-delete` |
| 跨层 | 能力图谱 | `/ontology/assets/capability-map` | `capability-map`，只读核对 |
| 治理层 | 角色、策略、组织授权 | `/permissions/*` | 详见 `ontoplato-permission` |

## 先读整体

```bash
node <this-skill>/scripts/client.mjs schema-overview
node <this-skill>/scripts/client.mjs capability-map
```

`schema-overview` 检查当前主体实际可读的对象类型与关系；`capability-map` 读取平台概念图谱，用来核对对象、指标、函数、动作、工作流、触发器和技能之间的引用。两者都不替代保存后的回读。

## 对象类型、属性和关系

读取：

```bash
node <this-skill>/scripts/client.mjs object-types
node <this-skill>/scripts/client.mjs object-type <className>
node <this-skill>/scripts/client.mjs attributes [className]
node <this-skill>/scripts/client.mjs relationships [className]
node <this-skill>/scripts/client.mjs relationship <relationship>
```

对象类型：

```bash
node <this-skill>/scripts/client.mjs object-type-create '{
  "className":"leave_request",
  "primaryKeyName":"id",
  "showName":"请假申请",
  "classDesc":"员工请假申请"
}'
node <this-skill>/scripts/client.mjs object-type-update '{
  "className":"leave_request",
  "showName":"请假申请",
  "classDesc":"员工请假与审批申请"
}'
node <this-skill>/scripts/client.mjs object-type-delete leave_request
```

属性：

```bash
node <this-skill>/scripts/client.mjs attribute-create '{
  "className":"leave_request",
  "name":"status",
  "showName":"状态",
  "type":"varchar",
  "attrDesc":"待审批/已完成/已驳回",
  "enable":true,
  "businessKey":false,
  "primaryKey":false
}'
node <this-skill>/scripts/client.mjs attribute-update '{
  "className":"leave_request",
  "name":"status",
  "showName":"申请状态",
  "attrDesc":"待审批/已完成/已驳回",
  "enable":true,
  "businessKey":false
}'
node <this-skill>/scripts/client.mjs attribute-primary-key '{"className":"leave_request","name":"id"}'
node <this-skill>/scripts/client.mjs attribute-delete '{"className":"leave_request","name":"legacy_note"}'
```

`attribute-update` 不改 `type`。属性 `type` 须使用数据引擎支持的物理/本体类型名（如 `varchar`、`text`、`int`、`bigint`、`double`、`boolean`、`date`、`timestamp` 等，不要写 `"string"`）。需要改类型时按模型迁移处理，不要用更新命令伪装成同名字段升级。

关系：

```bash
node <this-skill>/scripts/client.mjs relationship-create '{
  "relationship":"leave_request_belongs_to_employee",
  "fromclass":"leave_request",
  "toclass":"employee",
  "desc":"申请属于员工",
  "fromField":"applicant_id",
  "toField":"id"
}'
node <this-skill>/scripts/client.mjs relationship-update '{
  "relationship":"leave_request_belongs_to_employee",
  "desc":"请假申请所属员工",
  "fromField":"applicant_id",
  "toField":"id"
}'
node <this-skill>/scripts/client.mjs relationship-delete leave_request_belongs_to_employee
```

`relationship-create/update` 只写入描述和两端连接列，类型化 `relationship` 读取也不返回存储实现。它们不接受或返回 `type`、`linkTable`、`linkTableFromField`、`linkTableToField`；省略连接列时，图数据源可推断为 `graph`。需要创建、修改或核对 `n:n` 时，使用 `ontoplato-model-builder` 的 `get-ontomap` / `set-ontomap`，不要在类型化关系接口里伪造中间表字段。`datasource-multi` / `praxis-multisource-save` 里的 `relationships` 只是物理边名路由，也不是 ontomap 关系定义。

删除对象类型前先用 `object-type` 和 `relationship` 读引用。当前关系、动作目标、指标和流程可能引用它；页面会拒绝有引用的删除，客户端如实返回拒绝原因。

可视化建模只是这些模型读取和保存操作的另一张页面。不要把画布状态当作独立定义，也不要在页面之外另建一套图模型。

## 业务知识

先查已有语义：

```bash
node <this-skill>/scripts/client.mjs knowledge-search '{"query":"部门负责人审批范围"}'
```

业务知识的增加、修订和证据核对走 `ontoplato-knowledge-governance`；它负责实时表单、来源引用、待审条目和治理记录。不要用普通对象写入或直接 SQL 伪造知识条目。

## 指标与函数

指标视图：

```bash
node <this-skill>/scripts/client.mjs metric-list [status] [className]
node <this-skill>/scripts/client.mjs metric-get <metricId>
node <this-skill>/scripts/client.mjs metric-save @metric.json
node <this-skill>/scripts/client.mjs metric-set-status <metricId> PUBLISHED
node <this-skill>/scripts/client.mjs metric-delete <metricId>
```

函数：

```bash
node <this-skill>/scripts/client.mjs function-list [OPERATION_READ|OPERATION_WRITE] [className]
node <this-skill>/scripts/client.mjs function-get <functionId>
node <this-skill>/scripts/client.mjs function-save @function.json
node <this-skill>/scripts/client.mjs function-delete <functionId>
```

指标和函数在保存、试跑和发布前，优先按 `ontoplato-capability-builder` 的完整规范编写与验证；本客户端提供域管理员所需的读取、保存、删除和带引用检查的维护入口。MetricView 保存后还要回读实际绑定和状态。

## 技能

```bash
node <this-skill>/scripts/client.mjs skills
node <this-skill>/scripts/client.mjs skill-files <skillId>
node <this-skill>/scripts/client.mjs skill-import ./agent-skill.zip
node <this-skill>/scripts/client.mjs skill-import ./agent-skill.zip --overwrite
node <this-skill>/scripts/client.mjs skill-export <skillId> ./agent-skill.zip
node <this-skill>/scripts/client.mjs skill-delete <skillId>
```

产品内置技能和由 provider 提供的技能只读。导入同名域技能时必须显式加 `--overwrite`；删除前先看 `skill-files`，并在能力图谱中核对是否仍被智能体引用。

## 任务触发

Trigger 的顶层结构固定为 `title / description / executorId / content.source / content.activation / frequency / timeZone / notifyEmail`；`targetKind/targetId` 是旧控制面字段，不属于 Trigger v2 请求体。定时入口使用 `source.kind=schedule`，手动、事件入口分别是 `manual`、`event`，事件入口还必须使用 `frequency.kind=event`。

完整 HTTP、CloudEvent、Kafka、RabbitMQ、ActiveMQ、Workflow 和 AgentMailbox 示例见[Trigger 与 HTTP/MQ 示例](examples/trigger-ingress.md)。

## 保存后的核对

1. 用对应的 `*-get` 或列表命令回读定义。
2. 用 `capability-map` 核对新对象或能力已经被图谱引用。
3. 修改动作或流程时，继续执行本技能的动作试跑、流程激活和 `verify`。
4. 修改技能时，重新读取 `skill-files`，再按技能自己的 `SKILL.md` 验收其入口。

