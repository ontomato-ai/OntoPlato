# 预览对象合并计划

只读预览中间表逻辑组合计划。UNION 最多观察 100 行。JOIN 在组合执行预算内返回输出样例、匹配统计和 `feedback.preview_plan_digest`。JOIN 每列可仅给 `projection: {table, field}`，也可按来源顺序给仅一个非空字段的 `inputs`。两者同时提供时必须一致。提交同一逻辑 JOIN 时把回执传给 `expected_preview_plan_digest`。

也可传 `canvas_composition` 运行画布数据集的完整有界预览。字段转换格式为 `rule: {target_type, steps: [{type, params}]}`。JOIN 在连接条件中使用 `left_rule` / `right_rule`，复合键使用 `additional_conditions`，连接类型可选 `inner`、`left`、`right`。预览返回样例、匹配统计和 `result_fingerprint`，不写入数据集。
