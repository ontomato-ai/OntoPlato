# 建模前置扫描：信号与判据

零模型调用的一次扫描，把项目里**已识别结构**的表元数据算成一份「从哪下手」的清单。
事实源：`docs/architecture/2026-10-01-建模范围与结构预扫口径.md`；
实现：`backend/services/modeling_prescan.py`。

## 为什么先扫

把 100 张表整个交给模型逐表读、逐字段想，代价是工具往返与上下文（项目 290 实测：
287 次模型请求、34 次结构读取、5 次压缩，最后被空闲超时杀掉）；而**这些判断大部分 SQL 就能算**。
扫描只做一件事：**把"要花模型的地方"缩小到真正需要判断的那些表**。

## 输出怎么看

| 字段 | 含义 | 怎么用 |
|---|---|---|
| `summary` | 表数、排除候选数、可机械直映的表/列数、必须判断的表/列数、各类异常条数、每类判断命中多少表 | **先看它**，决定这一轮读多少、写多少 |
| `column_stats` | 本数据源列数分布（最小/中位/P90/最大） | 宽表判据的分母；也是"这个源形态如何"的一句话 |
| `scope_proposal.exclude_candidates` | 排除候选 + 理由码 | **提案**：交用户确认后单独改范围，扫描不改范围 |
| `anomalies` | 逐条结构异常（码 + 人话理由 + 证据） | 异常就是提问清单与重点阅读清单 |
| `overlap_clusters` | 字段重叠簇 + 共同核心 + 两两加权重叠率 + `identity_fields_in_core` | 「多表描述同一实体」的**合并候选**；共同核心里有标识型字段（`*_code/*_no/*_id`）才更像同一个实体的键 |
| `table_plans` | 逐表：`mechanical_direct` / `needs_ai` / `exclude_candidate` + `needs[]` | 机械的直接进草稿；`needs_ai` 的按判断类型处理 |

## 信号码

**排除候选（`X_*`，只提案）**

| 码 | 判据 |
|---|---|
| `X_TECHNICAL_NAME` | 表名命中技术模式（log/logs/bak/backup/tmp/temp/history/his/test/demo/sample/copy/old/trash）|
| `X_NO_TABLE_COMMENT` | 没有表注释 |
| `X_FEW_COLUMNS_NO_KEY` | 列数 ≤ 8 且没有主键（像配置/中间表）|

> 名字像日志的表**也可能真是业务事件对象**（例如 `log_shipment`）——所以只提候选，不自动排除。

**结构异常（`A_*`）**

| 码 | 判据 | 触发的判断 |
|---|---|---|
| `A_NO_PRIMARY_KEY` | 没有任何主键列 | `identity_rule` |
| `A_COLUMNS_WITHOUT_COMMENT` | 存在无注释字段 | `semantic_backfill` |
| `A_COMMENT_NO_SEMANTIC_GAIN` | 注释与字段名同义 | `semantic_backfill` |
| `A_WIDE_TABLE` | 列数 ≥ max(40, 本数据源列数中位数 × 1.5) | `split_wide_table` |
| `A_LONG_TEXT_COLUMN` | text/longtext/… 或声明长度 ≥ 2000 | `text_structuring` |
| `A_FIELD_OVERLAP_CLUSTER` | 与其它表字段重叠成簇（只用业务字段；按字段稀有度加权，`Σ共同字段 w / min(Σ_A w, Σ_B w) ≥ 0.5` 且共同字段 ≥ 3，`w = 1/字段出现表数`）| `merge_cluster` |
| `A_CODE_TABLE` | 列少 + `<x>_code`/`<x>_name` 成对或名字像字典 + 行数不大 | `embed_code_table` |
| `A_SELF_REFERENCE` | 外键指向自己 | （层级判断，随分域/对象边界一起定）|
| `A_NO_RELATION_EVIDENCE` | 与该源内其它表没有外键关系（带 `candidate_relation_columns`）| 仅当存在非主键的 `*_id` 列时才触发 `relationship_semantics` |

**判断类型（`needs[].judgment`）**：`split_wide_table` / `merge_cluster` / `identity_rule` /
`embed_code_table` / `text_structuring` / `relationship_semantics` / `semantic_backfill` / `confirm_exclusion`。

## 判据是可解释的，也是可覆盖的

- 阈值集中在 `DEFAULT_THRESHOLDS`（宽表、重叠、码表、孤立表），调用时可覆盖；
- **改阈值前先问"信号还分得开吗"**：项目 290 的中位列数是 83，用固定阈值 40 会把 89% 的表标成宽表；
- **重叠必须按字段稀有度加权**：真实库有大量通用列池（审批/审计/价格/评分字段出现在几十张表里），
  不加权时项目 290 的 100 张表会被连成一个"重叠簇"，合并候选直接变噪声；
- 每条信号都带证据（列名清单、计数、阈值），报告里能直接追到"为什么这张表被标出来"。

## 边界

- **只读**：不写本体、不改建模范围、不动范围快照；
- **不是完成门禁**：它不判"建完了没有"；完成校验是另一回事；
- 只覆盖**已识别结构**的数据源；没识别结构的源不出现。

## 字段摘要（`field_digest`）：别再逐表翻 schema

扫描对**需要判断的表**（`needs_ai` / `exclude_candidate`）附带 `field_digest`：主键、注释覆盖、
**前缀分组**（`{prefix, count, fields[]}`）与逐字段 `{name, comment, pk, system}`（截断会标出）。
判断"字段簇归属 / 该不该并入本对象 / 哪些是模板混入列"用它，**不要再去逐表拉结构、反复回读 Schema**
逐张翻结构——实测那一块花掉了 91/111 次工具调用。`field_digest: null` 的表是机械可直映，
由确定性生成直接出草稿，无需摘要。
