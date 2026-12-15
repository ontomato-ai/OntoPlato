# 预览 / 抽样数据

传 `destination=workspace` 可把样本及其采样、键核验或文档证据存入当前会话 `outputs/modeling/samples/`。回执返回相对路径。相同请求优先复用观察文件；需要重新观察在线来源时传 `refresh=true`。

读取当前项目授权数据源的数据行，供 Agent 核对真实值形态。文件数据来自平台解析结果；关系型数据通过连接器受控读取，不保存源库全量数据。

文件型数据源在正式表和行就绪后可预览。收到 `structure_not_persisted` 时检查是否已逐表接入，并核对对应的回执。

跨来源取样可传 `requests` 数组，每项自选数据源、表、字段和采样条件。批次逐项返回路径或原因，同样选择跨轮复用；只需补取失败项。

## 两种模式

### 单表预览（`table_name`）
- `table_name` 指定单表；`limit`（默认取项目策略 `dataAccessDefaults.previewRows`，未配置时 100；最大 500）/ `offset` 分页。
- **定向取数（下推）**：
  - `filters`（AND 组合）每条 `{column, op, value}`，op ∈ `eq/ne/in/not_in/contains/starts_with/gt/gte/lt/lte/between/is_null/not_null`；`in/not_in` ≤200 项，`between` 传两项数组。关系型源转成受控 WHERE 下推（列名白名单 + 字面量转义）；不支持下推的连接器退化为当前页 Python 过滤，返回里 `pushdown.filters` 会写明。
  - `order_by`：`[{column, direction}]`，用于「取最近 / 取最大」这类定向样本（如按业务时间倒序取 50 行）。**护栏**：没有 `filters` 收窄且表行数超过阈值（默认 20 万行）时主动放弃排序，避免全表排序压源库，返回 `pushdown.order_by=requested_but_skipped` 与 `order_by_note`。
  - `columns`：列投影下推，只读需要的列（≤200，宽表取样本时显著减少 IO）。
  - 带 `filters` 时不启用代表性抽样（过滤后行序与全表 `row_index` 不再对应），按受控分页/排序读取。

### 单表续页与按键查询

- API 续页使用 `pagination.next_page_token` 原值，保持页大小、列及查询条件一致。`total_count=null` 表示筛选后总数未知。
- 指定 `key_lookup={column, values}` 查找最多 50 个键。只传单表及需要返回的 `columns`，不要混用条件查询或分页参数。默认仅返回键字段。
- `results` 逐键报告 `matched`、`multiple_matches`、`not_found` 或 `not_verified`。以 `coverage.complete` 和 `match_count_complete` 判断能否断言缺失或唯一。当前页零命中只代表本页没有匹配。`next_action` 指出可用的后续动作。

### 多表代表性抽样（`table_names`）
- `table_names` 可缩小表范围，省略时最多抽取 20 张已知表；`field_names` 只返回需要判断的字段（关系型源会按 schema 收敛后作为列投影下推）。
- `sample_size` 是每表返回上限（默认 30、最大 100）。
- `sampling_strategy`（两种模式都可用）：`spread` 均匀间隔/值域等距（默认）、`first_n` 顺序读取、`random` 无放回随机、`stratified` 按字段值分层（配 `stratify_fields`）、`reservoir` 水库抽样。
- `random_seed` 给定后，`random/stratified/reservoir`（以及数据库源的主键随机）可复现同一批样本。
- `offset` 只与 `first_n` 搭配（继续查看后续样本）；代表性策略下必须保持 `offset=0`。

## 各类型数据源的真实能力（返回里会如实标注）

- **文件型（Excel/CSV/JSON/Parquet 等已落库行）**：五种策略全部真正生效——按全表 `row_index` 精确取抽中的行，不把整表读进内存。
- **关系型数据库（MySQL/PostgreSQL/Oracle/SQL Server/PolarDB/DM）**：
  - **受控下推**：`filters`（比较/前缀/区间算子）、`order_by`、列投影都下推到源库（Oracle 也已补齐 WHERE/ORDER BY 下推）。
  - **主键区间随机（索引友好）**：`random`/`reservoir` → `effective_strategy=random_key`；`spread` → `spread_key_range`。实现是 `MIN/MAX(主键)` + 按 `random_seed` 生成 key + 逐个 `WHERE pk >= key ORDER BY pk LIMIT 1` 的**索引点查**（SQL Server 用 `TOP 1`、Oracle/DM 用 `FETCH FIRST 1 ROWS ONLY`），**不执行全表随机排序**（无 `ORDER BY RAND()`、无 `TABLESAMPLE`）。单次调用最多 seek `SOURCE_RANDOM_KEY_MAX_SEEKS`（默认 30）次。
  - **限制**：`spread` 是按**主键值域**等距，不等同于按行数等距（数据分布不均时有差异，返回里会说明）；表**没有单列整数主键**（无主键/复合主键/字符串主键）时无法做主键随机，会如实退化为 `live_page` 受控分页并给出原因；`stratified` 需要源端分组扫描，当前不支持下推，同样如实降级。
  - 每次源库查询有超时护栏（`SOURCE_SAMPLE_QUERY_TIMEOUT_SECONDS`，默认 15 秒），超时降级为受控分页。
- **API 接口源**走提供方分页游标。若 `sampling.filter_scope=current_page`，过滤只覆盖本次读取的页，`total_count` 仍是未过滤的来源总数。本页零命中时，关系覆盖率仍待核验。
- **文档型数据源**返回带出处的分块。工作区支持 `offset` 和 `sample_size` 选取连续分块，`has_more` 标明可否继续。
- **MongoDB** 工作区取指定集合的有界分页和列投影。**Redis** 取一个已登记键的类型和值样例，使用 `table_name` 指定键。

## 使用边界

- 若按需发现或调用返回 `tool_not_available_in_current_run`，表示本轮没有这项工具；没有读取行，也未判定目标资源的访问权限。只在 `next_actions` 明示 `fetch_schemas` 可用时用同项目、同范围的结构和约束辅助分析，不能据此声称行数据、真实值、唯一性或匹配率已核验。资源读取被明确拒绝时不要换接口、命令或文件路径绕过。
- 用于少量行核验；分布、覆盖率和建模结论由 Agent 结合 Schema、样本及校验结果判断。
- 本工具用于查看样本，不提供跨页精确聚合。不得让模型把多页原始行手工复制到脚本中计算唯一性、主键或冲突数量；身份规则用 `validate_ontology_modeling_completion(validation_scope="identity")`，六维质量统计用质量评估入口（`start_quality_run`）。
- 采样口径默认来自项目策略 `dataAccessDefaults`（`previewRows` / `samplingStrategy`）；显式入参优先于策略默认值。关系型源不套用项目策略里的代表性策略。

返回列、行、总数、分页状态与采样说明（`sampling.requested_strategy` / `effective_strategy` / `selection_reason` / `pushdown`（filters/order_by/columns 各自下推情况）/ `stratify_fields` / `random_seed` / `primary_key` / `key_count` / `key_range`）。
