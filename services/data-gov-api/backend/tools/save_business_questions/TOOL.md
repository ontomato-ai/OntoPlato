# 保存业务问题

保存 Agent 已从文档、Schema、样本或项目知识中抽取的结构化业务问题。本工具只负责确定性写入，不生成问题。

## 使用边界

- 修改已有问题时先调用 list_business_questions，并把返回的原 question_id 带回；不要因为改写正文而创建重复问题。
- 删除问题时也必须先调用 `list_business_questions`，把待删问题的公开 `question_id` 放入 `delete_question_ids`；系统会拒绝不属于当前项目的编号。
- 可以在一次调用中增改其他问题并删除指定问题，但同一 `question_id` 不能同时出现在 `questions` 和 `delete_question_ids` 中。仅删除时可省略 `questions` 或传空数组。
- 只有在明确重写整个问题集时才传 replace_question_set=true，并同时传完整问题列表；局部补充或修改保持默认 false。
- 清理错误问题集时，传原 `question_set_ref`、`replace_question_set=true` 和 `questions=[]`；系统会删除该问题集，不保留空问题集或新增状态。
- 用户要求提取或保存问题，或建模依据中存在明确业务问题且用户授权保存时使用。
- 每个问题至少提供 `question_text`；尽量提供预期对象、关系和属性。
- 必须提供可核验的 `evidence_refs` 或 `evidence_summary`，不得把常识问题包装成项目事实。
- `priority` 反映问题对当前业务目标的重要性；核心问题使用 `core`。

返回问题集引用、公开问题 ID、新增/更新/删除数量、删除后的剩余问题回读和刷新事件。后续引用或验证使用返回的公开 ID。
