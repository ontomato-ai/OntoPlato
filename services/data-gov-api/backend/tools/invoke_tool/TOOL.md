# 按需调用平台工具

用于在本轮未被直接绑定的平台工具中，按 key 调用一个工具。这是「节省上下文、按需加载能力」的唯一入口。

推荐流程（两段式，先看契约再传参）：
1. 用 `list_available_tools` 确认工具存在；
2. 用 `list_available_tools(tool_key=...)` 取该工具的 `input_schema`，按其字段名/类型准备 `arguments`；
3. 再调用 `invoke_tool(tool_key=..., arguments={...})`。

输入要求：
- `tool_key`：目标工具 key。
- `arguments`：目标工具的入参对象，字段名必须对齐其 `input_schema`。

硬边界（确定性、不可绕过）：
- 只允许 `enabled_for_harness=true`、非 `suspends_run`、且已在 Registry 授权候选池内的工具。
- `invoke_tool` / `list_available_tools` 本身是原生全局工具，经 invoke_tool 转发只会造成无意义递归，必须确定性拦截。
- 本工具不会扩大权限：目标工具也必须在本轮已注册范围内。`tool_not_available_in_current_run` 表示没有执行目标工具，未检查资源访问权限，当前轮无需重试。`next_actions` 仅列出仍可用的替代证据工具，不会自动执行；资源访问与写入仍按各自门禁校验。

写入类工具（`manage_source_data`、`configure_quality_identity`、`save_*`、`upsert_*` 等）也可以经本工具调用：本工具只是「按 key 转发」基础设施，不重复拦截业务写入。如果写入被拒绝，原因来自 Gateway 的授权/门禁，而不是本工具。
