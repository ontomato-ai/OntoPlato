# 调查质量问题

对已经生成的 QualityRun/QualityReport 发起一批明确、结构化、确定性的定向调查。

必须提供非空 `investigations`；仅复核当前本体已保存关系时可以提供 `ontology_id`，由平台回读关系规则生成有界调查。本工具不会执行默认六维画像，不会自动排队正式质量评估，也不会写入或覆盖 QualityReport。首次评估和重跑必须使用 `start_quality_run`。

关系型来源由平台根据 Schema 白名单编译只读聚合查询并在源端执行；固化文件使用已持久化的完整业务行。参数只接受表、字段、过滤条件、关系标识和可回读规则依据，不接受 SQL、连接串或凭据。

关系完整性和 Join 基数调查必须提供已采纳的 `relationship_key`；值格式和时间先后调查必须提供 `expectation_evidence`。无法安全执行时返回 `not_checked` 和依据缺口，不得用样本冒充全量结论。
