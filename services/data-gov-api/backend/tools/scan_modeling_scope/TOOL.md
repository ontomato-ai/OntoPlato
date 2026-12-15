# 扫描建模范围与结构异常

**开工先扫一遍，不要一上来就逐张表读结构。** 一次调用把项目里已识别结构的表元数据算成一份
「从哪下手」的清单——全部是确定性判据（零模型调用、不写库、不改建模范围）。

## 它给出什么

- `summary`：表数、排除候选数、**可机械直映**的表数与列数、**必须模型判断**的表数与列数、
  各类异常的条数、每类判断（拆分/合并/身份/内嵌/文本/关系/确认排除）命中多少张表。
- `structure_summary`：**全量结构汇总计数** `{table_count, column_count,
  tables_with_foreign_keys, foreign_key_count}`。外键计数来自已落库的声明外键（真机 760：
  100 表 / 8071 字段 / **79 张表、184 条外键**）；**不要**再用"逐表读到没看到外键"推断
  "全库没有关系"——那是真机误判的来源。逐表计划 `table_plans[].foreign_key_count` 是同一口径的逐表值。
- `scope_proposal.exclude_candidates`：**排除候选**（名字像技术表/日志表/备份表、没有表注释、
  列极少且无主键），每条带理由码。**它们只是提案**：范围是契约，要改范围得用户/主 Agent 确认后单独执行。
- `anomalies`：逐条结构异常，每条带 `code` + 人话理由 + 证据（列名清单、计数、阈值）：
  无主键 / 字段无注释 / 注释无语义增益 / 宽表 / 长文本列 / 字段重叠成簇 / 疑似码表 / 自引用层级 / 无外键依据。
- `overlap_clusters`：字段名大面积重叠的表簇（典型的「多表描述同一实体」**合并候选**），
  带共同字段与两两重叠率。
- `column_stats`：本数据源的列数分布（最小/中位/P90/最大）。**宽表判据是相对的**：
  取「绝对值 40」与「本数据源列数中位数 × 1.5」的较大者——项目 290 的中位列数是 83，
  用固定阈值 40 会把 89% 的表都标成宽表，等于没信号。
- `table_plans`：逐表处置建议 `mechanical_direct` / `needs_ai` / `exclude_candidate`，
  以及 `needs`（这张表要判断什么、为什么）。
- `hint_summary`：**紧凑确定性线索**——机械表名清单、needs_ai 表及判断类型、排除候选及理由码；
  体量较大时默认也会返回；它是证据不是决定，AI 仍要按业务判断边界/关系/是否回读样本。
- `overlap_clusters` 体量较大时默认只给表簇摘要；需要逐对 `pair_overlaps/shared_fields` 时传 `include_overlap_details=true`。

## 怎么用它（配合建模草稿）

> 扫描结果体量较大时（表多或字段多，例如一张表几万字段）默认只返回 summary + 表清单 + 计数；`table_plans` / `decisions` / `anomalies` 明细会按需省略，避免结果被 offload 成文件后反复 read_file/grep。需要明细时显式传 `include_table_plans=true` / `include_decisions=true` / `include_anomalies=true`，并按表/按域分批取。

1. **先看 summary 与 scope_proposal**：范围先收（排除候选交用户确认），别把技术表也建成本体对象。
2. **可机械直映的表直接进草稿**：这些表有主键、字段有注释、不宽、不与别的表重叠——
   1:1 直映即可，不需要逐字段"想"。**一次草稿写一批**，不要一张表一次调用。
3. **需要判断的表逐类处理**：拆分（宽表）→ 合并（重叠簇）→ 身份（无主键）→ 内嵌（码表）
   → 文本结构化（长文本列）→ 关系语义（无外键依据）。判断完把结论写回草稿，再编译预览、落库。
4. **异常就是提问清单**：`anomalies` 里那些"只有用户能决定"的（要不要拆、码表内嵌还是建对象、
   长文本抽哪些维度）该问用户；结构性的（身份规则用哪个键）有依据就自己判。

## 边界

- **本工具只给汇总与判断线索，不替结构明细**：上面回来的都是**汇总计数**（含外键计数）与处置建议；
  **结构明细请用 `fetch_schemas(mode=index)`** 拿全库紧凑索引（每张表的列数/主键/外键目标），
  再对要写属性的表用 `fetch_schemas(mode=columns)` 读列；不要用本工具的结果去逐表推结构。
- **只读**：不写本体、不改建模范围、不改任何范围快照。扫描结果只是"从哪下手"的建议。
- **不是完成门禁**：它不判"建完了没有"，那是模型完成校验的事。
- **判据可覆盖**：`thresholds` 可以覆盖，但一般不用改；改之前先想清楚"换了阈值，信号还分得开吗"。
- 扫描的是**已识别结构**的元数据；还没识别结构的数据源不在这里出现。

## 字段摘要 `field_digest`（**只给需要判断的表**）

实测（8 张表 A/B，2026-10-01）里模型跑完扫描后仍花了 **91 次 `read_file`** 去翻 `fetch_schemas`
被 offload 的大文件，就为了判断"哪些字段属于本对象、哪些是模板混入列"——那是真实会话里模型
**手写**的分组清单（审批域/成本域/质检域…）。这些分组与注释本来就是确定性的，所以扫描一次算完给它：

- `field_digest.primary_keys`：主键列（身份键依据）；
- `field_digest.comment_coverage` / `described_column_count`：注释覆盖（能不能只靠注释判断）；
- `field_digest.groups[]`：**前缀分组**（`{prefix, count, fields[]}`，如 `is`×14、`price`×6），
  判断"字段簇归属/该不该并入本对象"直接看它，不必逐字段翻；
- `field_digest.fields[]`：`{name, comment, pk, system}`，注释截断到 24 字、每表最多 60 个，
  截断时给 `truncated` 与 `remaining`（**不静默截断**）；
- `field_digest: null` 表示这张表是**机械可直映**：它由确定性生成直接出草稿，不需要摘要
  （真机实测：100 张表全带摘要 = 0.58MB，会被 offload 成文件、反而把模型推回 `read_file`；
  只给 44 张需判断的表 = 0.29MB）。

## 建模决策清单 `decisions`

报告里同时返回**建模决策清单**（契约见 `services/modeling_decisions.py`，与画布 AI 建议共用）：
每条 = `{target, boundary, actions, sources, evidence, state}`，`state` 默认 `proposed`（提案，不是自动执行）。
`boundary` 用的是**写门禁同一份词表**（core_object / event_or_fact_object / enum_dictionary_merge /
attribute_extension / relationship_evidence_only / technical_ignore），所以人把清单定稿（`accepted`）之后，
`accepted + core_object` 的条目就是写门禁要的 `object_decisions`——**不需要再翻译一次**。
真机（100 张表）：`core_object` 56 / `technical_ignore` 12 / `enum_dictionary_merge` 9，其余 23 张边界留空（判定不了，交人）。
