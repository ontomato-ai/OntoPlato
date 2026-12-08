# 内部质量报告兼容操作

本工具仅供独立 quality worker、迁移代码和受控内部兼容调用，不对 Harness Agent 开放。正式质量评估由 `start_quality_run` 创建 QualityRun，扫描、评分、问题事实和报告持久化由确定性 worker 负责。

本工具是原子业务 Tool 和内部兼容能力，不是流程执行器；扫描编排、依据收集和多步计划由确定性 worker 或 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。调用方必须已有经过验证的确定性画像或完整报告 payload；不得把它重新暴露为 Harness 写入工具，也不得由模型决定评分、问题状态或报告修订。

## 支持操作
- `assemble`：根据画像和 Agent 诊断组装质量报告。
- `persist`：保存完整质量报告。
- `assemble_and_persist`：组装后立即保存。

内部兼容调用可以携带经过治理的 `semantic_diagnosis`，但该内容只能作为解释性附加信息，不能覆盖确定性分数、覆盖范围、失败定位和阻断状态。QualityRun worker 不依赖模型诊断也必须能够生成报告。

为便于既有 Skill/Tool 调用迁移，本工具也接受以下等价 `op`：`assemble_quality_report` → `assemble`，`persist_quality_report` → `persist`。新调用优先使用规范 `op`。

不要保存缺少评分、维度分数或数据源信息的空心报告。
`issues` 和 `recommendations` 只保留有依据且需要用户处理的内容；业务合理空值、已通过检查、状态分布和引用完整性通过不属于问题。
Excel/CSV 中的“是/否”是合法布尔表示，不得仅因不是英文 `true/false` 就生成有效性问题。
建议应指向当前治理工作台中的字段语义、本体建模、映射规则或对象物化动作，不要要求用户修改源数据库约束或执行未提供的源端清洗。
不要让本工具承担扫描、依据收集、图编排或用户交互。
