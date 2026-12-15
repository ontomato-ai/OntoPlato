# 查询映射能力、上下文和抽取结果

查询所选目标的正式同步工作量时，使用同步上下文的 `work_estimate` 视图。能力查询回执提供具体的只读查询参数。

在建模对话中查询当前平台如何映射、联合抽取、按业务键汇总或建立关系，检查来源和同步目标的执行条件，读取试跑的实际输出与证据。可以在本体创建前使用。

## 使用方式

- 平台能怎么做时用 `view=capabilities`。不传场景即可发现全部路径。比如金额分级传 `scenario={"operator":"classify","semantic":false,"output_shape":"attributes"}`；汇集某个商机的多次拜访抽出行动项传 `scenario={"input_grain":"business_key","output_shape":"instances","semantic":true}`。路径标明运行前提、缺少的证据和工作量依据。需要估算真实全量请求时看所选目标的正式计划预检。
- 核对一次抽取时用 `view=trial_results` 和试跑回执内的 `run_id`，或提供一个映射定义 ID 读取最近一次结果。来源样本、实际值、证据和目标属性以该运行保留的明细为准。历史运行未保留成功明细时可重新试跑，重新运行会产生新的编号。
- 需要用脚本核对样本时，加 `workspace=true`。按回执的 `workspace.workspace_path` 读取同一份 JSONL；相同内容使用相同路径与摘要，文件只包含本次有权查看的样本投影。

- 全本体增量检查使用 `needs_rule_generation_only=true` 和 `detail_level=summary`，依据返回的 `rule_readiness` 确定待处理映射。
- summary 会额外返回 `rule_readiness_summary.mapping_type_counts`、`simple_mapping_type_counts`、`complex_mapping_type_counts` 和 `simple_mapping_types`；这些是范围级计数，不是字段明细，适合直接决定批量编译策略。
- 对选定的 `mapping_definition_ids` 使用 `detail_level=full` 获取设计详情。共享语义画像和输出契约通过顶层引用去重。
- 只读完成度复核使用 `detail_level=summary` 和 `limit=1`，只读取 `current_validation_facts`、`commit_blockers` 和摘要。`current_validation_facts` 包含当前规则版本数、样例试跑必需数/通过数/阻断数及阻断映射 ID，历史分析不得覆盖这些当前事实。
- 结果分页返回 `pagination.has_more` 和 `pagination.next_offset`；分页只用于生成/优化任务中的缺失、复杂或阻断规则。只读完成度复核不得分页遍历已就绪规则。
- 默认不重复返回 evidence items；知识全文、完整 Schema 和完整样本应按需读取，不要一次拼装全本体规则。
- 需要值分布时读取真实样本或画像产物；本工具不会返回空指标占位结果。
- 判断 `direct`、`type_cast`、`date_format` 等规则类型时，必须结合返回的源 Schema 字段类型依据、目标属性类型和真实样本。字段类型依据未闭环时，应报告上游缺口，不要把它包装成 ready 规则。
