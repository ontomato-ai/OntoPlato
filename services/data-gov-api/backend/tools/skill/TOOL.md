# 加载 Skill

加载一个可用 Skill 的完整指令（SKILL.md 正文）。当用户请求或当前任务明确匹配某个 Skill 的用途时，调用本工具加载其完整指令。

## 使用边界

- `name` 必须是 system prompt「可用 Skill 目录」里列出的 Skill 名。
- 加载后遵循该 Skill 的完整指令执行任务；可多次调用加载多个 Skill。
- 本工具只加载指令，不执行业务动作；业务执行走业务工具。

返回 SKILL.md 的完整指令正文。
