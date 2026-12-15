# 保存知识候选

保存 Harness Agent 已从当前任务依据中识别出的一个有界知识批次。工具只做确定性校验、规范名幂等合并和持久化，不调用模型，也不决定业务语义。

知识任务状态只描述最近一次执行结果。新的 Harness 执行仍可在同一会话和依据范围内追加、修正或删除知识；成功保存时工具自动把任务恢复为进行中，不受上一次已完成、失败、停止或取消状态阻断。

## 输入

- `extracted_knowledge` 可包含 `candidate_entities`、`candidate_relations`、`candidate_terms`、`candidate_rules`、`candidate_flows`。
- 同一来源可以支撑一个或多个业务概念；多个来源也可以共同支撑同一概念。候选通过 `source_table` / `source_tables` 和属性的真实字段绑定表达来源，不要求宽表专用结构。
- 每个候选必须带可定位的 `evidence_refs`。新依据对象至少提供 `evidence_type`、`source_name`、`locator`、`inference_basis`、`support_explanation`；不要用“AI 抽取”代替来源。
- **文档来源的依据必须能落到分片，而落点由平台算**：`evidence_refs` 只需给 `knowledge_source_id`（或 `source_id`）+ `snippet`（或 `quote`，**分片里的原文逐字片段，12–120 字最好**）。分片锚点由平台按引文做确定性定位：
  - **引文唯一命中某个分片 → 以引文为准**（你给的 `chunk_index`/`chunk_key` 只是可选提示，与引文冲突时以引文为准并在 `evidence_anchor_summary` 里如实回报）。**不要为了锚定去回读/枚举分片号，更不要用 0 占位**——实测有会话把 68 条依据全填 `chunk_index=0`，覆盖率直接失真。
  - **引文是概述/改写（不是原文逐字）** → 平台无法定位，这条依据会记为“没有分片定位”（`link_source=none`）。写概述、改写或自己的话都拿不到分片定位，知识也就追溯不回原文。
  - 一次调用的结果里 `evidence_anchor_summary` 给出各类锚定结果计数与最多 3 条示例；如果 `unanchored` 偏多，**把这几条的 snippet 换成分片里的原文片段重发一次即可**，不要为此重跑整轮提取、也不要只写解释。
  - **会话附件/上传文件也照这条来**：直接给 `file_id`（写在 `source_id` 或 `file_id` 都认）+ 逐字引文即可。若这份资料还没登记为知识来源，平台会**自动解析并登记**（切出分片）后再锚定，结果里用 `evidence_anchor_summary.auto_registered_sources` 如实回报；**你不需要先做登记、也不需要绕道去建数据源**。
  - 结构化来源改用 `datasource_id` + `table_name` + `field_name`。
  - 追溯位置用 `locator` 说明章节/页码（字符串或对象都收）：`"第一回"`、`{"section": "5.4"}`。
- 对象必须有业务定义和带名称的属性。关系端点必须能解析到项目对象；流程必须有至少两个节点。
- 业务流程按可图形化契约保存：节点用 `{id, name, kind, actor, description}`（kind 取 activity/state/event/gateway/participant，state 命名成“对象+状态”），流转用 `{source, target, label, type}`（source/target 引用节点 id，type 取 sequence/decision/trigger），并给出 `participants` 参与者名称。状态属于对象的状态，不是独立业务对象；不要为了图形完整补造节点或流转。
- 对象属性必须按属性契约补齐结构信息：`name`、`display_name`、`type`/`data_type`（string/integer/decimal/boolean/date/datetime/text/json）、`required`/`is_required`、`is_pk`/`is_identifier`、`description`/`definition`。类型、必填、主键以 Schema 声明与约束为事实源；依据不足时如实填写推断值并在定义中说明推断依据，不得虚构约束。
- 新增关系统一使用 `subject`、`predicate`、`object`、`evidence_refs`。`predicate` 必须是主动方向的简短纯谓词，能读成“来源对象 + 谓词 + 目标对象”；不得为空，不得使用“关联/相关/relatesTo”等泛化兜底，不得以“由/被/...By”表达被动方向，不得重复任一端点，也不得带“关系/信息/记录/明细/数据”等名词尾巴。工具只拒绝违规名称，不调用模型改名。
- 默认按规范名增量合并对象属性。只有在 `read_knowledge(mode=detail)` 回读了已有对象，且本次 `attributes` 是完整权威集合时，才同时传该对象的 `knowledge_id` 与 `attribute_mode=replace`；工具会删除该对象未在本次集合中的旧属性，并返回 `removed_counts.attributes`。局部补充不要使用 replace。
- 对已有知识进行人工纠正或清理时，统一先用 `read_knowledge(mode=detail)` 回读精确 `knowledge_id`，再在对应候选中传 `operation=update` 或 `operation=delete` 和可定位的 `evidence_refs`。支持对象、对象属性、关系、术语、规则和流程；更新按 ID 精确定位，提交的字段按编辑契约覆盖，未提交字段保留不变；删除只作用于当前项目。
- 术语的 `related_object`、规则的 `applicable_object` 若提交非空名称，必须能解析到当前项目对象；解析失败或指向其他项目时整条更新被拒绝并保留原关联。未提供或提交空值不会清空已有关联，当前契约没有隐式清空操作。
- 对象删除会级联删除对象属性和以该对象为端点的关系，并显式清理这些知识的依据；结果中的 `removed_counts` 返回各类型删除数量。不要用 `attribute_mode=replace` 加空 `attributes` 模拟删除，对象仍必须保留有效属性。
- 对象详情回读会返回与 `attributes` 行顺序对齐的 `attribute_ids`。对象属性可在对象的 `attributes` 中传 `knowledge_id`（属性 ID）和 `operation=update/delete`；删除单个属性不需要提交完整属性全集，但仍需依据。关系更新可按 ID 修改谓词、端点、描述等；关系删除只按 ID 执行。不要按端点名称猜测删除对象，也不要为删除引入审核状态。
- 流程更新可只提交 `edges`/`transitions` 而不提交节点；此时保留原节点并替换关系边。提交空数组表示清空边，非数组边数据会被拒绝。
- 工具只按“起点 + 规范谓词 + 终点”完全一致合并并保证幂等；相同端点上的近义谓词、上下位和同名异义由 Agent 在保存前结合 `read_knowledge(mode=search/detail)` 判断，真实不同业务动作不得强行合并。
- 结果里的 `suspected_duplicates` 是**平台算出来的疑似重复候选**（名称高度相似或互相包含、别名冲突、同一对端点上谓词近义或方向相反），`auto_merged` 是同键会被幂等合并的条数。它**不是拒绝理由、也不会自动合并**：逐条确认是"合并成一条"还是"确为两个实体并写明依据"，依据写进回复或账本；确为两个实体时用不同名称或不同英文标识区分，否则会被规范名合并。

## 输出

`completion_kind=batch_persisted` 只表示本批已保存。以 `persisted_counts`、`removed_counts`、`rejected_counts`、`validation_issues`、`suspected_duplicates` 和 `evidence_refs` 判断实际结果；全部批次完成后调用 `finalize_knowledge_extraction`。
