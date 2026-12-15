# 创建 Skill

根据用户需求或本轮对话上下文，把 AI 设计好的能力说明书落盘为标准 Skill 包（`SKILL.md` + `.data-gov/manifest.yaml`）。

## 何时使用

- 用户明确要求"创建/生成一个 skill"、"把这段流程沉淀成 skill"、"按刚才说的做一个技能"。
- 用户描述了一个可复用的能力需求，要求固化成可被后续对话选中的 Skill。

## 输入

- `name`：Skill 展示名（中文友好名）。
- `skill_id`：Skill 标识，**必须是英文小写 kebab-case**（如 `data-governance-skill`）；缺省时程序会用 name+description 的稳定哈希自动生成。
- `description`：一句话能力说明，进入 frontmatter 的 `description`，供路由检索与目录展示。
- `when_to_use`：**建议填写**。「什么时候该用这个 Skill」的路由提示（2–4 条，以用户会怎么说为准）。平台会把它注入模型的 Skill 目录（渲染成「（适用：…）」）；不填技能仍可用，但模型只看到 `description`，可发现性弱于内置技能。
- `not_when_to_use`：可选。排除提示，避免被误触发。
- `body`：主 `SKILL.md` 正文，必须自包含"何时使用/何时不用"、执行原则、边界、输出契约。

## 关键约束

- `body` 是 Skill 的完整正文，必须自包含本轮执行所需的不变量，不能只写一句占位。
- 标准卡片只承载可迁移身份与路由提示（`name`/`description`/`compatibility`/`metadata`/`when_to_use`/`not_when_to_use`/`version`/`status`）；平台治理字段由平台写进 `.data-gov/manifest.yaml`，不要自己塞进卡片。
- 不写死内部执行链路；工具只声明策略与引用。
- 创建成功后会在后续轮次被 `SkillPackageResolver` 发现并可选。

## 输出

返回 `skill_id`、`path`、`source_scope`、`scan_status`。
