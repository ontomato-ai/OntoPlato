# 管理会话目标

用于在建模等长期目标驱动的任务开始时建立、以及在推进过程中更新当前会话的持久目标（Goal）。目标由 Harness Agent 主动创建和维护，objective 是用户请求的建模目标（用业务语言概括），不是轻量模型派生。创建/更新后会触发 `goal_updated` 刷新事件，前端 GoalBar 随之展示。

输入要求：
- `action`：`get`（读取当前目标）/ `set`（创建或替换目标，必须带 `objective`）/ `pause` / `resume` / `complete` / `blocked`（可带 `blocked_reason`）/ `clear`。
- `objective`：`action=set` 时必填，面向用户的中文目标文本。
- `max_goal_rounds`：可选，目标续跑轮次上限（默认 30）。
- `blocked_reason`：`action=blocked` 时的受阻原因。

使用原则：
- 当用户请求是一个长期、分阶段、需要跨多轮推进的目标（如「生成本体模型」「一键建模」「引导式建模」）时，先调用本工具用 `set` 建立目标；目标文本是对用户请求目标的业务概括。
- **目标随用户新消息变、随生随灭**：当用户新消息改变了意图时，用 `set` 替换 objective（结合新语境 + 旧状态综合概括，不要无条件沿用旧目标）；意图未变则保持当前目标继续，不要在建模中途随意重设目标。
- 目标阶段随推进用 `pause`/`resume`/`complete`/`blocked` 更新；用户暂停或清除目标时同步 `pause`/`clear`。
- **目标变化（set/pause/resume/complete/blocked/clear）需要本轮用户消息直接触发**；无人值守运行或自动续跑里不得改目标（get 只读不受限）。
- 本工具只维护目标事实，不替代 `write_todos`（回合内任务计划）也不替代 `ask`（向用户提问）。目标由 Agent 创建；用户侧编辑/暂停/恢复/清除走页面 GoalBar（REST API）。

输出为当前目标的 `{goal_id, objective, phase, blocked_reason, max_goal_rounds, rounds_started, revision}`。
