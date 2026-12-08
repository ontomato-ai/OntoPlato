# 校验本体属性契约候选

校验 AI 为一个现有本体属性提出的 `constraint_spec` 与 `generation_spec` 候选。该工具只做类型、范围、空值、枚举和生成策略的一致性校验，不修改属性或本体事实。

调用时必须原样携带页面给出的 `ontology_id`、`entity_key`、`attribute_key` 和 `data_type`，并提供支持建议的依据引用与待确认原因。工具返回 `valid=true` 后，候选仍只是待用户审查的表单差异；只有用户点击“应用建议”并再次保存属性，建议才可进入工作稿。
