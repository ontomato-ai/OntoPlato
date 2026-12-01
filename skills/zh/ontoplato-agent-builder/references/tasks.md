# 常见操作步骤

选模型或技能前先读 `skills` 与 `models`，改动前先 `get <id>`。具体表单字段见[表单与直接写入](forms.md)。

## 新建智能体

1. 读 `skills` 与 `models`，向用户补齐未定项（职责、提示词、技能、模型）。
2. 平台内实时页面：`present` 打开 `/agents/settings/new`，`fill_form` 填写 `form` 并留待审阅；用户要求保存时调 `page_action({ operation: "form.save" })`。默认 `executionUserId` 为 `null`。
3. 平台外 CLI：在 `work/agent.json` 写完整定义（不含 `id`），执行 `create @work/agent.json`，回复中给出 `/agents/settings/<id>` 链接。

## 修改提示词、技能或模型

1. 执行 `get <id>`；涉及模型或技能时先查对应目录。
2. 平台内实时页面：`present` 打开 `/agents/settings/<id>`，`fill_form` 只填变动项，需保存时调 `form.save`。
3. 平台外 CLI：复制定义至 `work/agent.json` 去掉 `id`，不改技能时省略 `skills`，执行 `update <id> @work/agent.json`。

## 修改默认自动化执行身份

1. 执行 `execution-users [keyword]`；若 `canSetExecutionUser` 为 `false`，如实说明仅域治理管理员可改。
2. 否则按返回用户 `id` 设置 `executionUserId`（或 `null`）并按上述流程更新。

## 删除智能体

平台内实时页面按[表单参考](forms.md)将目标 ID 传入 `present` 的 `state.selected.primaryKey`，核对快照一致后调用 `page_action({ operation: "remove.delete" })`；平台外执行 `delete <id>`。

## 核对结果

保存后执行 `get <id>` 复核各字段（含 `executionUserId`）。受保护技能的实际效果与对话表现须在真实会话中验证。
