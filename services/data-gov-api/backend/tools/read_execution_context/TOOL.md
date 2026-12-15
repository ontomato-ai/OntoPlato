# Read Execution Context

Read the current execution context snapshot and structured packs.

## 何时使用
- 当用户目标需要 `read_execution_context` 对应的确定性平台能力时使用。
- 只在当前会话、项目和页面上下文允许的范围内调用。
- 项目、用户、会话等运行时上下文字段由平台自动注入，不要向用户索要这些内部参数。

## 输入
- 按 `schema.json` 声明的 JSON Schema 提供结构化参数。
- 只提交 schema 中声明的业务参数；没有把握时先读取上下文或依据工具结果。

## 输出
- 返回结构化工具结果，通常包含执行状态、摘要、数据、产物引用、刷新事件或可展示信息。
- 如果工具失败，根据错误信息调整参数或向用户说明缺少的业务前提。
