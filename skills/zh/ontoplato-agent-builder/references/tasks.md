# 常见操作步骤

选择模型或技能前先读 `skills` 与 `models`，修改既有智能体前先执行 `get <id>`。具体表单字段、页面操作名与直接写入命令见[表单与直接写入](forms.md)，实时页面通用规则遵循 `ontoplato-page-operator`。无页面工具的平台后台/委派运行请返回结构化提案。

## 新建智能体

1. 读取 `skills` 与 `models`，向用户补齐未定项（职责定位、提示词、技能、模型与可访问对象类）。
2. 平台内实时页面：打开 `/agents/settings/new`，填写 `form` 并留待审阅；用户要求保存时触发 `form.save`。除非用户要求设置自动化默认执行身份，`executionUserId` 保持 `null`。
3. 平台外 CLI：在 `work/agent.json` 写入完整定义（不含 `id`），执行 `create @work/agent.json`，回复中给出智能体名称及 `/agents/settings/<id>` 链接。

## 修改提示词、技能或模型

1. 执行 `get <id>`；涉及模型或技能变更时先查询 `models` / `skills` 目录。
2. 平台内实时页面：打开 `/agents/settings/<id>`，仅填写要求变动的字段；需要保存时触发 `form.save`。
3. 平台外 CLI：将定义复制到 `work/agent.json` 并去掉 `id`，保持 `executionUserId` 原值，未要求改动技能时务必省略 `skills`，执行 `update <id> @work/agent.json`。

### 调整技能选择

- 传入完整目标技能数组（传 `[]` 清空）；不改技能时省略 `skills`。
- 受保护技能限制见 [SKILL.md](../SKILL.md#受保护技能与执行身份规则)；若更新被拒，如实转述属主报错，切勿回传 `get` 返回的可见子集绕过。

## 修改默认自动化执行身份

1. 运行 `execution-users [keyword]`；若 `canSetExecutionUser` 为 `false`，如实说明仅域治理管理员可修改，保持原样。
2. 否则按返回用户 `id` 设置 `executionUserId`（或设为 `null`），按上述编辑流程提交。
3. 列表只展示所存用户 ID；切勿在未以该用户实际运行前臆断其数据访问范围。

## 删除智能体

平台内实时页面按[表单与直接写入](forms.md#平台内实时页面入口与操作)传入目标 ID 并核对快照选中项一致后调用 `remove.delete`；平台外执行 `delete <id>`。

## 核对结果

保存后执行 `get <id>` 复核各字段（含 `executionUserId`）。`get` 仅展示当前调用方可见的技能，无法验证受保护技能是否保持生效；智能体是否按预期使用技能，须通过 `/agents/settings/<id>` 进入真实对话验证。
