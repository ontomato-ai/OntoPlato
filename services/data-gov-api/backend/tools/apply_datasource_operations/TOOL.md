# 执行数据源接入操作

联合抽取沿用预检和试抽的同一份计划。可在 `extraction` 内引用已有规则版本，或用 `input_fields`、`fields` 和 `outputs` 定义多个有类型的结果列。整列数组可作为对象属性；需要创建独立成员或关系时，以冻结结果表为来源，使用 `instance_derivation.kind=expand`、`array_field`、`member_key`、`member_field`。用 `member_columns` 将成员属性分配到独立列，如 `{"product_title":"title"}`。按父键与业务成员键定位结果行，预览确认后可供多个对象映射或用作关系驱动表。

启动可续跑的多表分组联合抽取，也支持数据源接入、结构识别、语义修正和行准入。多表合并中间表可生成快照，供已有或新建对象映射。

## 逻辑血缘语义
- `materialize_object_composition` 使用 `composition_plan` 或已保存草稿时，只保存逻辑血缘。逻辑 JOIN 先只读预览，提交时将 `feedback.preview_plan_digest` 原样传为 `expected_preview_plan_digest`。覆盖已有草稿仍需提供原草稿的 `expected_composition_digest`。
- 它只保存可复用的合并计划、对象身份规则和分支字段映射。数据同步时直接读取实际来源表行，按来源分支生成对象；实例血缘指向真实来源表和源行。
- 传 `replace_existing_mappings=true` 时，逻辑中间表接管目标属性的旧直连映射；仍须先说明影响并回读确认。

## 操作
- 联合抽取可先用只读工具 `inspect_joint_extraction` 预检来源和范围，或有限试抽查看字段值、原文和证据覆盖。已有调用 `create_sql_dataset, dry_run=true` 为完整范围的确认预览，可能遍历所有来源。
- `start_joint_preparation` 正式提交后台作业，额外提供本次提交的 `idempotency_key`。同一次提交重试复用此键，按返回的 `status_query` 查询。处理中可使用 `deliveries` 里已完成的独立范围；整个范围的最终冻结结果取完成回执 `final_delivery`。启动或重试时若误传 `dry_run=true`，本次请求不提交作业，可按回执中的 `next_action` 试跑或查询。
- `retry_joint_preparation` 使用同一 `joint_preparation_id` 续跑失败分组；回执会提供已完成范围和新结果引用。切换属性映射或发布仍使用原有的显式工作稿流程。
- `materialize_object_composition`：把手动画布或对话新建的多表计划保存为**逻辑合并血缘**。两张表各自代表完整任务、编号相同也要分别保留时，使用按行合并（不是按编号连接）；身份由稳定来源分支标识与业务键共同生成。传 `ontology_id`、目标对象英文名 `composition_target`、中间表业务键 `key_fields`；已有草稿不要传 `composition_plan`。只有用户确认由中间表接管已有原表映射时才传 `replace_existing_mappings=true`：平台会保留旧映射留痕并标记失效，再生成每个来源分支的可执行字段映射。按行合并使用来源分支身份；关联连接（join）在主表行同步时读取关联表上下文并合并字段，不能用持久化数据集代替。来源显示值用 `constants: {"source_code":["A","B"]}` 或分支 `fixed_value` 规则。计划修正先核对已有草稿和计划指纹；不得调用 `create_sql_dataset` 替换它。
- `test_connection`：只测试连接或文件可读性，不解析 Schema、不创建 API 资源绑定或表目录。`connected=true` 不能证明已完成接入或表已在页面可见；目录为空时不能仅靠此操作宣称修复。
- `analyze_structure` 用于数据库和 API 的结构识别。对话文件按表导入，复杂布局可在工作区先整理。
- `update_semantics`：**定点修正已有结构的中文语义**——只改表中文释义与字段中文名/业务说明，不动物理结构、不动业务数据行；要改的项放进 `updates`。用于「只补/只改语义、不重做布局识别」的场景。
- `materialize_file_rows`：为已完成布局识别的文件提交全量行物化；发现异常停在用户决策。
- `create_sql_dataset`：把一条**受控只读查询**物化成项目内的可建模来源。用于源库**不给建视图权限**、
  跨表/跨库 join、按时间或地域**分片的同构表 union all**、需要**先 distinct 再建对象**等形态。
  执行后该来源与表/视图**完全一样**（可建模、可写身份规则、可映射、可发布同步）；
  同一个 `name` 再调一次即**整表刷新**（旧行替换、生成新数据修订）。
- `materialize_object_composition` 传 `canvas_composition` 时，使用与画布相同的规则生成版本化数据集。先预览，再提交同一计划和 `expected_result`。可对 JOIN 键及 UNION 或 JOIN 输出配置多步处理和表级查找。
- `create_sql_dataset` 的 `instance_derivation` 支持逐行处理、拆行和归组。声明输入稳定键、输出列、可选 `column_rules` 和结果稳定键。先用 `dry_run=true` 核对完整行数，再用返回的 `result_fingerprint` 作为 `expected_result` 生成数据集。
- 逐行派生可用 `extraction: {rule_version_id, outputs: {结果列: 抽取属性键}}` 引用同一来源表的已保存文本抽取版本。确认预览后，结果按规则、模型运行时及输出指纹保存为独立数据表，可用于连接和同步。
- 同一业务事项有多条文本或多个来源时，使用 `kind=joint_extract`。主表的 `source_key_fields` 唯一定位每条证据，`joint_extraction.group_fields` 指定业务组（默认主表行键）。`columns` 直接投影业务组键。同一业务组只抽取一次，可同时生成多个字段。用 `extraction` 指定主表已保存的抽取规则及输出别名，`joint_extraction.instructions` 说明角色、冲突取舍和归属。
- `joint_extraction.sources` 按关联顺序声明每个角色：`role,datasource_id,table_name,row_key_fields,fields,driver_fields,match_fields`。默认按主表 anchor 的 driver_fields 匹配该角色 match_fields；中间表可作为后续角色的 `parent_role`。可用带时区的 `time_window={field,start,end}` 限定左闭右开的区间，`required=true` 要求每组有该角色，`expected_rows` 核对已准入的全表行数。文件与托管数据读取项目持久化行，受支持的在线库使用投影游标，已登记 API 按源端能力筛选和分页；文档可先生成带原文的分块数据集。
- `cardinality=one` 每组零到一行；`cardinality=many` 需声明 `member_key_fields`（输出列名），`key_fields` 取分组键输出列和成员键。预览返回各角色覆盖、业务组数、字段引文和缓存命中数。提交相同计划和预览指纹得到独立版本；以回执中的 datasource_id、table_name 和稳定键为依据，按需绑定到已有映射。
- 可用 `evidence_roles` 按结果列限定允许举证的角色。问题组按业务键列在 `group_issues`，可用 `issue_offset` 继续读取。已完成组可复用模型缓存，全部通过后才有可提交的指纹。刷新已冻结结果时，传托管源的 `source_datasource_id`、`refresh_from_table` 及 `dry_run=true`；平台重放保存的规则和来源范围。确认新指纹后再次提交，返回新旧版本和是否变化。
- 按业务键独立交付时，`joint_extraction.group_keys` 写明该范围的全部键，如 `[["C-101"],["C-102"]]`。每个声明键都须来自主表，所有组通过后可冻结本范围。回执的 `materialization_scope` 会保留完整的键范围；其它键不参与此版本。
- `materialize_merge_dataset`：把**跨表身份**（`multi_table_merge`）一键物化成可建模数据集。
  用于对象身份声明了 `source_key_mappings`（主表 + 扩展表）却**执行不了**的形态。
  传 `entity_key` + `ontology_id`（平台自动读出该对象的身份规则）或直接传 `identity_rule`；
  路线自动判定：**同源** → 在源库直接 join；**跨源**（真机里 24 条多表规则有 9 条如此，典型"库表 + 文件表"）
  → 平台读多源、按各表本地键相等匹配后合并。执行完把对象身份改成单表规则即可走已验证的行键路径。

## 约束
- 数据源登记/改名/删除用 `manage_datasource`；表操作用 `manage_source_table`；字段操作用 `manage_source_field`；源关系用 `manage_source_relationship`；读取用 `fetch_datasources` / `fetch_schemas` / `preview_data`。
- 文件接入需核对业务表、字段名与业务行起点，然后逐表提交。
- **「只补语义」必须用 `update_semantics`，不要用 `analyze_structure` 重跑**：后者是结构写入，不带 `layout_plan` 时会走「复用现有结果」分支，语义不会被修改，也不会报错——看起来成功但什么都没改。
- **行准入不需要问用户（2026-10-14 起已退役）**：`analyze_structure` / `materialize_file_rows` 返回
  `rows_pending=true` 或 `admission` 时，那只是**预检报告**（问题行数、阻断问题行数、问题样本）——
  合格行照常入库、问题行由平台**自动排除**，你要做的是**如实转述**（多少问题行、平台怎么处理的、
  要不要修源文件后重导）。**不要调 `ask`、不要再提交任何准入选择**；没有"等用户确认"这个状态。
- **`create_sql_dataset` 只允许只读**：单条 `SELECT`/`WITH`，禁分号多语句、禁注释、禁一切写操作/DDL 关键字；
  行数上限由平台强制（默认 2 万 / 上限 20 万），不要靠 SQL 自带的 LIMIT 控制规模。
  源库账号要求只读；建好的数据集是**项目内托管来源**，不要把它当成源库里真实存在的表去回读 Schema 之外的东西。
- **`materialize_merge_dataset` 的两条硬口径**：① 扩展表在本地键上**必须唯一**，重复会直接报错
  （多行主表 ↔ 多行扩展表是身份歧义，**不许猜、不许丢行**）；② 主表键在结果里不唯一时要显式给
  `key_fields`（例如订单按 `customer_id` 合并时一个客户多张单 → 给 `["customer_id","order_code"]`）。
  物化后**记得把对象身份改成单表规则**指向该数据集，否则对象仍是跨表身份、依旧执行不了。
- **`materialize_merge_dataset` 最容易被误用的一点：`join` 键 ≠ 数据集行键**。
  身份规则里 `source_key_mappings` 的本地键是**join 键**（各表用来"配对"的值，必须语义相同，
  如 `session.DialogueID ↔ af.dialogue_id`、订单的 `customer_id ↔ 客户的 id`）；
  而合并结果的**行键**是另一回事——若主表一个键对应多行（一个客户多张订单），
  必须用 `key_fields` 显式指定主表自己**能唯一标识一行**的列（如 `["order_code"]`），
  **不要**为了让键唯一而往 `source_key_mappings` 里塞扩展表没有的列（那样 join 会全不匹配，
  表现为 `unmatched_primary_rows == 行数` 且扩展表列全空）。


原子业务 Tool，不是流程执行器；多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。

对象合并可先做只读计划预览。实际完整快照若发现不同来源使用相同编号，或换绑活动映射，返回 not_applied 和 effect_hash，保持原数据；再带 expected_effect_hash 继续，平台请求用户选择。合并表生成、属性换绑、正式发布互不等同。
