# 读取表结构

大库先用 `mode=index` 看结构与外键，再用 `mode=columns` 读列明细。`mode=extraction_dependencies` 查联合抽取依赖与发布引用。

`mode=extraction_dependencies` 配合单个 `table_name` 查询依赖该表的已冻结联合抽取版本。对冻结结果表查询会给出来源角色、字段、范围、工作稿直接映射与正式发布计划引用。默认查看数据源修订信号；`verify_inputs=true` 按原分组与来源范围核对字段指纹，可区分所选业务组内外的变化。核对不触发模型调用。需要重跑时用回执的 `refresh_preview`，再根据已确认的预览指纹生成新版本。映射和发布版本的切换由工作稿局部重映射与发布流程完成。

## 结构证据与平台登记的区别

这是只读工具，不会写表目录或 API 资源绑定。`schemas_persisted=false` 表示本次字段来自远端实时读取，不能声称「表已写入平台」或「页面应当可见」；`catalog_status=not_registered` 时须明确告知尚未登记。连接测试也只验证可达性，不能修复空表目录。正式 API 接入应以提交结果的已登记资源、绑定及表目录为完成依据。

## 表结构读法

- **`mode="index"`（全库概览，新）**：一次调用返回整个数据源的紧凑结构索引——每张表只给
  `table_name` / `name_zh` / `column_count` / `primary_key` / `fk_count` / `fk_targets`，
  **不含列明细**；`summary` 给 `{table_count, column_count, tables_with_foreign_keys, foreign_key_count}`。
  100 表的大库约 15KB（真机 project 654 / MySQL ds 760 实测：100 表 / 8071 字段 / 184 外键，
  默认分隔符 15,568 字符、紧凑序列化 14,291 字符；列明细绝不进索引）。
  **`foreign_key_count` 是已落库的声明外键事实**：看到它 >0 就不要再断言「全库没有关系」——
  真机里正是因为只逐表读、摘要里又没有外键计数，模型误判「全库没有任何已声明外键」。
- **`mode="columns"`（默认，逐字段明细）**：与加 `mode` 之前**完全一致**；`detail`、`table_names`、
  `max_tables`、`field_offset/field_limit`、`scope_filter` 都按下面「调用方式」生效。
- **选择口径**：大库（几十~上百表）先 `mode="index"` 看清全库规模、主键与外键分布 → 按业务域分批
  （`table_names` 限定本批）用 `mode="columns"` 读列明细 → 写属性。**不要**逐表反复调 `mode="columns"`
  去拼全库概览：真机 100 表库上那样做了 118 次、只覆盖 66/100 表，还把上下文顶满。
- `mode="index"` 支持的参数：`datasource_id`、`table_names`（可选，收缩到指定表）、
  `scope_filter`（`included` 时与 columns 一样按建模范围过滤）。`max_tables`、
  `field_offset`、`field_limit`、`detail` 对 index 不生效（分页是 columns 模式的预算切批）。
- 非法 `mode` 直接报错（不会静默当 columns），按错误里的两个合法值重试。

index 返回示例（字段名稳定、可直接引用）：

```json
{"mode":"index","datasource_id":760,
 "summary":{"table_count":100,"column_count":8071,"tables_with_foreign_keys":79,"foreign_key_count":184},
 "tables":[{"table_name":"eng_bom_header","name_zh":"BOM 表头","column_count":111,"primary_key":"id","fk_count":2,
            "fk_targets":["md_plant","md_vehicle_model"]}],
 "notes":["大库建模：先用本 mode 拿全库概览，再对要写属性的表用 mode=columns 取列明细；不要逐表重复读结构。"]}
```

字段约定：`primary_key` 是表级声明主键（复合主键用 `+` 连接，如 `order_id+line_no`；没有就不带该字段）；
`name_zh` 取自表注释的中文名（没有就不带，不编造）；`fk_count` 始终给出（0 = 该表没有声明外键）；
`fk_targets` 是外键目标表名（去重、按出现顺序、最多 5 个，超出时带 `fk_targets_truncated=true`）。
`table_names` 没匹配到的表名会写进 `notes`，不静默丢弃。

## 调用方式

- `datasource_id` 必填；`table_name` / `table_names` 可限定表。`max_tables` 只在调用方确实要显式限制范围时使用，正常读取由工具按实际序列化响应大小自动切批。
- `scope_filter` 控制建模范围过滤：默认 `all` 返回全部表/字段；`included` 只返回参与建模的表/字段，并附带 `scope_revision`、`scope_hash`、`scope_summary`（含排除字段数）。`scope_hash` 仅作参考/诊断：写入时平台会自行解析**当前**范围并逐条校验来源引用，不需要原样携带，也不会因为范围变化而拒绝写入。
- 默认 `detail=auto`。工具根据真实响应体大小决定返回表级目录还是完整字段依据，不用固定表数或字段数猜测数据规模。需要精读时使用 `table_names + detail=full`；**单页预算按模型窗口自适应（约窗口 5% tokens，下限 18K、上限 60K 字符，低于 DeepAgents 默认 offload 阈值）**，超预算按表/按列分页。每次结果带 `pagination`：`pagination.next_call.arguments` 就是下一批应传的参数；宽表看 `next_field_offset`，多表看 `remaining_tables`，**不要再从长说明推断，也禁止用 shell/Python 解析 /large_tool_results 大文件**。`detail=fields` 返回字段名/类型/主键目录（无语义注释），同样受页预算切表。
- 宽表按列分批：单表字段过多（几百列）或字段注释很长、整张表超过响应预算时，工具返回 `single_table_exceeds_response_budget=true` 并按列切片，表记录带 `column_count` / `returned_column_count` / `columns_truncated=true` / `next_field_offset`。必须继续调用 `fetch_schemas(table_name=..., detail=full, field_offset=next_field_offset)` 逐页读完剩余列；**完成判据**：返回记录不再带 `columns_truncated` / `next_field_offset`，最后一页带 `column_page_complete=true`。以该判据为准，不要只凭第一批列或任何中间页对整张表下结论。调用方也可以主动传 `field_offset`（从 0 开始）与 `field_limit`（≤800）按列精读。
- `schema_relationships` 是最终 Schema 的紧凑关系回读，包含本次请求范围的已检查表数、外键总数和关系端点，不随字段详情分页。`request_complete=false` 只表示当前 `schemas` 字段页未覆盖完；判断关系是否完整落库时读取 `schema_relationships`，不要逐表回读字段详情。
- `source_relationship_facts` 返回当前项目范围内的规范源关系事实，端点携带各自的 `datasource_id`、表和字段；跨数据源关系以此为准，不要求出现在单一数据源的 `foreign_keys`。
- `total_field_count` 表示本次范围的真实字段总数；`schema_detail=summary` 的完整性只表示表范围完整，字段内容需按 `table_names + detail=full` 精读，表范围由 `schema_scope` / `is_complete` 判断。
- **`detail=full` 默认是精简视图**（2026-10-15）：每列只给能支撑判断的依据（`name` / `type` / `display_name` / `comment` + `type_evidence` 的裁决字段与数值边界 + 少量样本 + 紧凑值域标签），单表约 8–20 KB。需要**完整治理追溯元数据**（每列 `source_ref` 全量定位键、`type_evidence` 全量盘点字段、完整枚举）时显式传 `include_governance_evidence=true`——只有结构识别溯源、结构变更融入、跨源列级追溯需要它；**建模 / 映射 / 日常精读不要开**，否则结果会重新膨胀到单表 80 KB 量级并被迫 offload。
- 读取部分表时结果不是完整数据源依据。根据 `schema_scope`、`is_complete`、`request_complete` 和剩余表名决定是否继续读取。结果只返回一份表目录，不重复回传 available/fetched/unfetched 三组同源表名数组。
- 文件型数据源已有识别结果时返回已持久化 Schema。尚未识别的 Excel 使用统一的逐 Sheet 布局检测结果返回只读源依据：每个 Sheet 可有不同的 `source_layout.header_row` / `data_start_row`，字段保留真实来源表头和物理列引用，并提供最多 3 行正确数据区样本。工具明确返回 `schemas_persisted=false`、`requires_structure_plan=true`；检测结果是可核对依据，不是写死第一行/第二行，也不替 Agent 判断业务表边界和最终语义命名。
- `shared_fields` 只列出跨 Sheet 重复出现的源字段，供 `profile_relationship_candidates` 组装值重叠画像范围；它不是关系结论，也不会自动生成外键。
- 已完成文件结构识别时，`relationship_evidence` 返回有界的全量值域核验事实。`accepted_relations` 是已落库关系；关系候选必须先由 Agent/轻量模型选择，再通过结构写入和确定性核验。目标字段不唯一或值域零命中的提交关系不会出现在最终 `foreign_keys` 中。部分未命中保留具体数量，供质量评估定位，不阻断读取 Schema。
- 数据库源已有完整治理 Schema 时直接读取该结果，不再连接源库；尚未识别时从在线连接器读取只读结构依据，但不写入 `TableSchema`，只有 `analyze_structure`（**仅数据库/API 源**）可以生成并保存完整治理 Schema。
- 读取新文件时先核对表头、数据区与接入范围。获准接入的规整表格可按原文件和选定工作表导入；用户明确选择模板导入时沿用模板约定。正式表目录返回已登记的表名、字段和行键，未选入的工作表只出现在原文件检查中。

运行时项目、用户和会话字段由平台注入。没有完整覆盖时不要声称已检查全部表。
