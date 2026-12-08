# 询问用户

缺少用户才能提供的信息、选择或授权时必须调用本工具：调用后本轮进入等待用户输入，用户回复后从原任务 checkpoint 继续；禁止只在助手正文里提出问题或「请你确认…」后就自然结束——正文问题不构成暂停，也不会进入等待态，属于违规。

适用：缺少关键信息、存在多个合理选项，或继续执行前需要用户判断时，暂停并询问用户。

输入要求：
- `question`：单问题兼容入口，面向用户的中文问题。
- `questions`：推荐入口，问题数组；每题必须有稳定 `id` 和 `question`，可带 `header`、`detail`、`input_kind`、`options`、`multi_select`、`required`、`is_secret`、`accept_files`。
- `reason`：可选，说明为什么需要这个信息。
- `input_kind`：可选，`text`、`number`、`single_choice`、`multiple_choice`、`file`。
- `accept_files`：可选，允许用户在这道题里直接上传文件；`input_kind: "file"` 本身就等价于打开它。
- `options`：可选，候选项对象 `{value,label,description}`；候选项永远只是结构化回答的一部分，不替代自由文本。

缺的是文件本身（要用户补传数据文件、文档、导出脚本）时：
- 用 `input_kind: "file"`（或 `accept_files: true`）提问：ASK 卡片会显示上传区，用户可以直接在卡片里把文件传上来，不必离开对话去别的页面。
- 用户上传的文件会作为**本轮附件**进入上下文（`file_context.readable_files` 里有 `read_path`），恢复执行后直接读它们；不要再让用户「去数据接入页面上传」。
- 文件只是补充说明时，用文本类 `input_kind` + `accept_files: true`：用户仍以文字回答，也可以附带文件。

使用原则：
- 这是跨轮等待用户回复的唯一合法入口。只要当前任务必须等用户补充信息、选择方案或授权后才能继续，就必须调用本工具；禁止只在助手正文中提出问题后自然结束。
- 调用本工具后本轮进入 `waiting_user_input`，不要继续输出完成总结，也不要自行启动后续检查。用户回复后从原任务 checkpoint 继续。
- 能通过已有上下文和安全工具确定的信息，不要询问用户。
- 询问应具体、简短。用 `header` 概括待决定的事，用 `question` 提出需要回答的问题。需要交代已知事实、涉及范围或确认后的影响时，用 `detail` 补充。选项标题写清动作，必要时用 `description` 说明结果。
- 新 UI 会提交 `{answers:[{id,selected,custom,skipped,files}]}`；`files` 是用户在这道题里上传的文件名/大小（文件内容作为本轮附件单独上传），服务端按问题 id 和选项 value 严格校验。

输出为用户恢复会话时提供的回答。
