# 生成本体能力候选

根据用户提供的业务目标和当前本体对象上下文，提交一个 Action 或 Function 候选草稿生成任务。任务由独立的固定契约能力草稿 Agent 使用通用大模型完成；本 Tool 不直接写入 Action/Function，也不猜测 Provider、权限、凭据、URL 或代码。

调用前必须读取真实 `ontology_id`、对象技术标识和对象详情。返回的是可审查任务，必须使用 `read_ontology_capability_draft` 读取结果；用户确认前不得保存。
