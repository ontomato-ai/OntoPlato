# 保存建模分析报告

把 Agent 已完成的建模报告或专项更新保存为可追溯产物。本工具会按 `report_scope` 重新执行确定性完成校验，并用当前阻断项、警告和事实统计校正报告结论。

## 调用条件

- `full_modeling_report` 仅用于完整建模、大规模重构或用户明确要求的完整报告。
- 局部任务使用对应专项 scope：`domain_update`、`relationship_update`、`question_validation_update`、`mapping_update` 或 `incremental_change`。
- 每个结论应引用对象、属性、关系、业务域、字段映射、问题或依据；不要提交空泛报告。
- 使用行业知识时提供 `industry_knowledge_trace`，区分项目依据和候选行业素材；仅由行业素材支持的结论不能声称依据完整。
- 报告中的孤立对象闭环会参与本次确定性校验并原样保存。保留独立主数据时必须提交 `closure_decision=keep_as_independent_master`、`closure_target`、`independence_basis`、`evidence_sources_checked`、`evidence`、`expected_relationships` 和 `missing_evidence`；一句“暂时保留”不能通过。

报告不是最终回复，也不是结构化本体事实的替代品。实际 `validation_scope`、风险、依据缺口和健康结论以工具回读的当前事实为准。报告只展示结果，用户可继续通过自然语言或页面编辑调整；本工具不创建审批状态。
