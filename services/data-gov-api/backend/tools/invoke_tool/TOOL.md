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
- 本工具不会扩大权限：目标工具必须已经在 Registry 的授权候选池内；真正的写入门禁、用户授权边界、质检只读边界仍由 Gateway 统一把关。

写入类工具（`manage_source_data`、`configure_quality_identity`、`save_*`、`upsert_*` 等）也可以经本工具调用：本工具只是「按 key 转发」基础设施，不重复拦截业务写入。如果写入被拒绝，原因来自 Gateway 的授权/门禁，而不是本工具。
