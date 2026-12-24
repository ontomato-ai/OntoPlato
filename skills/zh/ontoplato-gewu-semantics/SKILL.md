---
name: ontoplato-gewu-semantics
description: 在格物工作台把业务问题、本体与来源证据转成可维护的问数语义（术语、规则），并校验和发布到 OntoPlato 问数知识索引。
compatibility: 格物工作台受管会话；复用 ontoplato-gewu-modeling 的 semantics/semantic-* 命令，不修改正式本体结构。
---

# 格物问数语义提取与发布

## 定位

问数语义服务于业务智能问数、查数和 Text-to-SQL 理解。它只承载**问数侧才会用、且本体对象/属性说明没有承载**的语义：

- `term`：问数中的业务别名、口语叫法、缩写或相邻概念边界；
- `rule`：统计口径、聚合方式、时间归属、去重与粒度、默认过滤、值域取值的问数用法、典型问法；

问数语义不是本体建模依据的替代品，不要搬运对象/属性的名称与说明复述，也不要把枚举值清单/编码映射重复抄进来——值域归本体属性说明与映射层，问数规则只写“问数时如何使用/过滤/分组”。

本预设同时加载 `ontoplato-gewu-modeling`。只使用随包 `scripts/modeling.mjs` 的 `semantics`、`semantic-context`、`semantic-validate`、`semantic-save`、`semantic-delete`、`semantic-publish` 等领域命令；不要调用 `write` 改本体结构。需要修改对象/属性/关系时交接格物建模助手。

## 命令

1. **先读上下文**：`semantic-context '{"limit":50}'` 返回当前问数语义、业务问题、受控 Schema 和建模依据摘要；可传 `include_modeling_evidence`、`include_schema`、`include_questions` 布尔值。也可用 `semantics '{"query":"订单","asset_type":"term","limit":50}'` 检索，或 `semantic-validate '{"question_id":"q_xxx"}'` / `{"question_text":"..."}` 查看问题命中的术语/规则缺口。
2. **保存**：`semantic-save` 从标准输入接收 JSON，可以是单条资产，也可以是 `{"assets":[...]}` 批量（每批 10–20 条）。每条至少包含 `asset_type`、`name` 和 `description`；有依据时附 `evidence_refs`、`question_refs`、`ontology_refs`、`field_refs`。`term` 需要业务别名或边界说明才有保存价值；`rule` 的 `description` 要写清触发条件、聚合/时间/去重口径和适用范围。`description`/`aliases`/`description`/`aliases`/`confidence`/`metadata` 等字段与 DataGov 语义资产契约一致。
3. **看回执**：成功必须 `status:"applied"`。平台会返回新增/更新数量、`savedAssets`、`unresolvedOntologyRefs`、`overlapCandidates` 和 `skipped`。`pending_confirmation` 时结束本轮等待确认，不要声称已保存。
4. **逐条裁决重复/悬空引用**：`unresolvedOntologyRefs` 必须改写为真实对象/属性业务键，或删除该引用；`overlapCandidates` 中与本体说明/已有语义重复的条目要改写或删除，不能原样留在项目里。删除用 `semantic-delete` 从标准输入提交 `{"asset_ids":[1,2]}`（必须有回执）。
5. **发布**：用户明确要求同步到 OntoPlato 问数知识索引时调用 `semantic-publish`（无需参数）。它在原生确认后只发布已确认的术语和规则，返回 `publishedCount`、`skippedCount`；未成功不得称已发布。外部旧 SmartQA 目标由数据同步模块负责，不在本技能直接写外部系统。

## 判断与质量门禁

- 依据优先级：已保存业务问题 → 知识资产与本体事实 → 来源 Schema/受控画像 → 文档。没有项目依据不得按行业常识编造口径。
- 先读本体对象、属性说明和值域，再判断落点；对象/属性名称复述不写，枚举值清单不重复，只写问数侧独有的别名、过滤、分组、计算口径。
- `description` 中的默认过滤必须写清触发条件；统计口径写清聚合、时间字段、去重口径和适用范围。
- 只有当问数语义确实属于已确认口径时才保存；保存后的资产由平台返回引用与重复报告，按报告修正后再回复完成。
- 不要在本技能修改正式本体，也不要调用 `write`；本体缺字段或关系时记录缺口并交接建模。

## 回复

列出新增/更新的问数术语、规则（含资产 ID 与类型），覆盖了哪些业务问题，仍有哪些悬空引用/重复候选/缺口未处理，以及是否已成功发布（没有 `applied` 回执时只报告未完成原因）。不要把内部表名、调试 ID 或 `project_id` 当作业务回复内容。
