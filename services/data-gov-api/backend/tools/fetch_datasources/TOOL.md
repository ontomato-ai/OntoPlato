# 查找数据源

列出项目数据源。传 `joint_preparation_id` 可查询后台联合抽取作业的分组进度、问题和产物引用。回执分页参数为 `group_offset` 和 `group_limit`。

作业查询成功时以数据中的 `status` 判断作业结果。失败原因和后续操作在 `failure` 及分组回执中；已交付结果可按 `result_query` 读取字段值和引文。作业的 `phase` 区分冻结输入、分组准备和合并结果。已验证分组的产物在 `deliveries`，处理中的其余范围仍可能失败。整个来源范围完成后，`final_delivery` 给出可绑定的最终表、行数、指纹和数据修订，`preparation_complete=true`。将字段输出及 `__field_evidence`、`__source_lineage` 一并投影，可按当前权限查询引证与来源行。

## 何时使用
- 当用户目标需要 `fetch_datasources` 对应的确定性平台能力时使用。
- 只在当前会话、项目和页面上下文允许的范围内调用。
- 项目、用户、会话等运行时上下文字段由平台自动注入，不要向用户索要这些内部参数。

## 输入
- 按 `schema.json` 声明的 JSON Schema 提供结构化参数。
- 只提交 schema 中声明的业务参数；没有把握时先读取上下文或依据工具结果。

## 输出
- 返回结构化工具结果，通常包含执行状态、摘要、数据、产物引用、刷新事件或可展示信息。
- 如果工具失败，根据错误信息调整参数或向用户说明缺少的业务前提。
- **文件型数据源默认附带「导入结果体检」`import_health`**（2026-10-15 起）。核对"有没有丢行"只能看它的三方对账：
  `source_rows`（来源事实）↔ `normalized_rows`（归一化产物）↔ `persisted_rows`（活跃落库）。
  **报数必须用 `row_consistency_status` 分级**，不要只看 `rows_consistent`（布尔会把几种完全不同的情况混在一起）：
  - `shortfall` **真实少行** → `rows_missing` 就是缺的行数，必须如实报给用户并说明 `excluded_rows` / 原因；
  - `surplus` **多出**（重复导入/记录偏差）→ 不是丢行，说清多多少；
  - `stale_exclusion_record` **记录过期** → 落库已达来源行数、只是记录里那条"排除 N 行"是补齐前的旧值；
    **数据没丢**，别读成"丢了 N 行"（真机 ds 494 就是这个形态），重导一次即可刷新记录；
  - `unknown` **缺来源依据** → 老实说"无法判断"，别当成"没问题"；
  - `consistent` 一致 → 再看 `issues` 有没有"表没有中文业务名""表没有业务键"这类下游会卡住的问题。
  `source_rows_basis` 告诉你来源行数是从哪取的，便于对账追溯。
  **判断"现状"只看体检字段**（`tables_without_identity_count` / `tables_without_chinese_name_count` /
  `columns_without_chinese_name_count` 都是**实时**算的）。数据源 config 里的
  `file_import_report.table_issues` 是**导入那一刻的快照**，身份/中文名可能后来已经补上——
  真机出现过"报告说 `identity_not_declared`、体检已是 0"的漂移：**别拿快照否定现状，也别拿现状否定快照**，
  说清"当时缺、现在已补"即可。
  **不要**用平台的 `row_count` / `persisted_row_count` 互相印证来宣称"无缺口"——它们同源。
  排查单个数据源时可传 `datasource_ids` 只看它，传 `include_import_health=false` 可关掉体检。
