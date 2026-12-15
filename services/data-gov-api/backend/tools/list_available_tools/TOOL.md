# 列出可用工具目录

只读目录查询：返回当前运行策略下已授权给 Harness 的完整平台工具清单。默认是紧凑版（tool_key、名称、一行说明、操作类型、是否写业务状态、`invokable_via_invoke_tool`）。

两段式发现（省上下文）：
1. **先看 system prompt 里的「可用平台工具」目录**——那是**全量**目录（按只读/草稿/写入/辅助分组，每工具一行，不截断）。要确认某个能力有没有，先在那里找。
2. 需要窄化时用 `query`（按词元 AND 匹配，键名/名称/说明/分类/Skill 归属都算命中面；中文多词如「创建 Skill」「导入技能包」可以直接搜）；已知 Skill 时优先用 `skill_key`。
3. 带 `tool_key` → 拿到该工具的完整契约（含 `input_schema`/`output_schema`），再据此给 `invoke_tool` 传 `arguments`。

按 Skill 精准发现（优先于猜关键词）：
- 当你已从当前 `SKILL.md` 读到某个 Skill（如 `data_quality_assessment`、`ontology_modeling`），要定位它引用的工具时，用 `skill_key=<skill_key>` 查询：返回结果会把该 Skill 引用的工具置顶并标 `skill_recommended=true`；system prompt 目录里同名的条目也带 `★Skill推荐` 标记。
- 不要用 `query="identity"/"ontology"` 这类语义关键词去猜工具名——很多治本工具（如「修复源数据」`manage_source_data`）不在这些关键词的命名字面里，猜关键词会漏掉它们。优先用 skill_key。

使用场景：
- 当你怀疑某个能力（如字段忽略、Schema 读取、覆盖检查、写入修复、Skill 创建）在系统里存在、但没在目录里一眼看到时，用它确认工具是否存在及其 tool_key。
- `invokable_via_invoke_tool=true` 的工具（含写入类）可以用 `invoke_tool` 按 key 调用；`false`（仅基础设施自转发或会挂起）不能经 `invoke_tool` 调用。
- 搜不到时可先不传 `query` 取本轮完整目录。缺少某项只代表它未出现在本轮可用范围，不表示平台不支持或用户无权访问具体资源。已知键名可精确查询；若返回 `tool_not_available_in_current_run`，参考结果的 `next_actions` 发现仍可用的替代证据。

这不是权限升级入口：目录是 Registry 授权和本轮已注册工具的交集，不会扩大范围；资源访问和写入仍按各自门禁校验。
