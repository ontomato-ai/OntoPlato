# 数据质量统一画像与定向调查

本工具是确定性画像与定向调查的底层能力，不是正式质量评估入口。首次评估和重跑必须调用 `start_quality_run`，由独立 quality worker 执行扫描、评分和报告持久化；Harness 不得通过省略参数调用本工具来替代 QualityRun。

Harness 只在已经回读 QualityRun/QualityReport，且用户明确要求深入调查某个身份、关系、粒度、值域或时间问题时调用本工具，并显式提交结构化 `investigations`。工具返回确定性统计依据，不接收数据源密码或模型生成的 SQL，也不自动改写已经保存的评分、问题状态或报告修订。

`dimensions` 控制完整性、准确性、一致性、唯一性、有效性和可识别性画像。`investigations` 是可选调查假设；Agent 根据完整 Schema、样本、已有统计事实和后续建模、映射、同步需求自行选择，不需要套用固定步骤。多个同类调查应放入一个 `investigations` 数组批量提交；平台会把文件行扫描限制到本批次实际涉及的表。

每条调查结果会保留本次请求中的表名、字段名、业务对象和关系端点等定位上下文，并与 `status`、`metrics` 一起返回。报告组装据此把通过的业务键调查合并回可识别性画像，也把同一位置的重复叙述合并为一条；不能只依据 `kind` 或维度名称判断调查对象。

画像口径必须按返回的 `basis` 解读：完整性只统计明确必填、主键或业务身份字段，普通可选属性为空不降低分数；唯一性只统计整行完全重复。可识别性画像只自动验证 Schema 真实主键和明确业务键，不根据 `ID` / `code` 后缀、字段名或说明猜测身份。没有身份声明不等于质量失败；Agent 依据本工具返回的确定性身份依据（可识别性维度的每列全量 `unique_rate`，以及 `dependency_candidates.field_roles` 与 `fetch_schemas` Schema 列里的 `field_role`/`is_identifier`/`is_foreign_key`）后，通过 `key_candidate` 定向调查验证该字段或组合字段。多个批次的定向调查依据会合并，已通过的业务键调查会更新可识别性结果；无效或未检查的调查只保留为内部覆盖依据，不生成用户问题。

身份冲突（`investigate_data_quality` 的 `functional_dependency` 调查产生 `identity_conflict` 阻断级问题）只针对「已确认主键」（DDL 声明的 primary_key 或用户通过 `configure_quality_identity` 确认的业务键）；样本高唯一但未确认的 id 命名字段（如全量非唯一的 grid_code、pid）冲突归「函数依赖不稳定」（`functional_dependency_violation`，非阻断），待业务确认主键后再升级。Agent 判断身份稳定性时优先参照本工具返回的 `unique_rate`（全量事实），不要仅凭 id/code 后缀、字段语义或少量样本值下结论。

需要检查已保存的本体关系时必须传入当前 `ontology_id`。平台只回读该本体已保存的关系规则，并对当前数据源能够完整覆盖的关系执行全量物化检查；没有传 `ontology_id` 时不会隐式加载项目中的其他本体关系。模型不需要也不能在参数中重复提交关系表达式。调查尚未建模的多态引用时，可在 `referential_integrity` 或 `join_cardinality` 中使用结构化 `from_filters` / `to_filters` 按类型、状态等字段限定分支；过滤字段仍必须来自当前 Schema，不接受 SQL 表达式。

调查类型覆盖候选键、函数依赖、业务粒度唯一性、引用完整性、Join 基数、枚举域分布、值格式、时间先后和文本画像。候选业务对象的身份稳定性使用 `functional_dependency`：`determinant_fields` 表示候选身份，`dependent_fields` 表示应由该身份稳定决定的名称、区域、地址、类型、状态等属性，`business_object` 用于标记其业务含义。

`referential_integrity` 和 `join_cardinality` 只有在 Agent 已采纳关系并提供稳定 `relationship_key`，或工具从当前 `ontology_id` 回读到已保存关系时，才会生成源数据质量问题。没有 `relationship_key` 的关系只表示待确认候选，工具会保留 `not_checked` 和依据缺口，不会把候选零命中写成孤儿引用或 Join 风险；候选应先由 `verify_relationship_candidates` 核验，再决定是否纳入质量调查。

`value_pattern` 与 `temporal_consistency` 必须提供 `expectation_evidence`，包含规则来源类型、可回读引用和明确预期。仅凭字段名、模型常识或样本分布猜测格式及时间先后关系的请求会被拒绝。

样本只用于发现调查假设，不足以证明全局唯一性、函数依赖、引用完整性或 Join 基数。文件型数据源从项目内已持久化的完整业务行执行全量扫描；纯枚举域调查会在一次调用中共用单次流式扫描，不会把全部业务行装入 Worker 内存。关系型在线数据源由平台根据结构化字段参数编译只读聚合查询并在源端执行。无法安全完成的调查返回 `status: not_checked`、`scan_scope: unknown` 和 `evidence_gap`，不得退回有限样本并声称全量通过。

在线数据源按已登记 Schema 读取样本时，工具会继续处理其余可访问表，并通过 `coverage_complete`、`schema_table_count`、`scanned_table_count` 和 `source_access_failures` 明确返回覆盖缺口。只要存在不可访问表，payload 的 `success` 为 false、`failures.source_access.status` 为 `partial`；这表示已取得的画像仍可使用，但不能宣称完成了全部表评估。应先刷新当前数据源 Schema 或核对源表权限，再决定是否重新评估。

大 Schema 的可识别性画像只在 `table_profiles` 中展开需要关注的表，`table_profile_scope=attention_only`；健康表通过 `healthy_table_count` 和总数聚合，不逐表重复返回。完整表名范围仍保留在 `tables` 中，需要精读时再用 `fetch_schemas` 限定表范围。

工具校验所有表和字段均来自当前数据源 Schema；不接受任意 SQL、连接串或凭据。Harness 发起的调查只返回当前调查依据，不自动写入或覆盖 QualityReport，也不会自动创建本体、修改映射或删除原始数据。用户选择忽略、过滤或修复问题时，应在对象物化或映射规则中形成明确规则，文件型原始数据仍完整保留。
