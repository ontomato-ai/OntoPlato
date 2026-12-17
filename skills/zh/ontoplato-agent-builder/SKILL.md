---
name: ontoplato-agent-builder
description: 按用户的业务目标创建或修改 OntoPlato 智能体，配置提示词、开场问题、执行引擎、模型、技能、数据范围、外部 MCP 服务及自动化执行身份。
compatibility: 需要 Node.js 24+。平台内自动使用宿主注入地址与凭据；平台外设置 ONTOMATO_URL 与 ONTOMATO_TK 或 ONTOMATO_API_KEY。
---

# 智能体配置

先看现有智能体能否完成任务。用户想改原助手的说法、开场问题或能力时，只改对应配置。需要单独的职责、受众或数据范围时再新建。根据用户目的拟好提示词和能力组合，只澄清影响结果且无法查明的业务选择。

## 连接方式与 CLI

从工作区根目录运行 `node <this-skill>/scripts/page.mjs <command>`（`<this-skill>` 指本 `SKILL.md` 所在目录）。脚本自动适配连接：平台内使用宿主注入的服务地址与凭据，平台外读取 `ONTOMATO_URL`（工作台根地址）与 `ONTOMATO_TK` 或 `ONTOMATO_API_KEY`（二选一）。

```sh
node <this-skill>/scripts/page.mjs list
node <this-skill>/scripts/page.mjs get <id>
node <this-skill>/scripts/page.mjs skills '<id or draft>'
node <this-skill>/scripts/page.mjs models
node <this-skill>/scripts/page.mjs execution-users [keyword]
```

读命令与页面地址见[页面与读命令](references/pages.md)，表单字段、校验与直接写入命令见[表单与直接写入](references/forms.md)，常见步骤见[常见做法](references/tasks.md)。

## 按任务选择操作

- 明确要求创建或修改时，使用本次身份执行[直接写入命令](references/forms.md#直接写入)。无须先打开页面或再问是否保存。只要建议时给出方案，不写入。
- 用户要求在当前表单中填写、查看草稿，或已有相关未保存编辑时，按 `ontoplato-page-operator` 使用[实时表单](references/forms.md#平台内实时页面入口与操作)。要求保存时发起保存，由平台处理确认。不要另发请求覆盖草稿或绕过待确认操作。
- 选择模型或技能时查相应目录。未指定模型时新建可跟随域默认，修改时保留原配置。名称、描述、开场问题和提示词用用户的语言。
- 创建和修改需要对应保存权限，修改还需要目标的编辑权。权限配置见 `ontoplato-permission`。服务拒绝时说清未完成项和原因，不自行提权。

## 创建和修改时分清三件事

- **谁能用**。首次创建默认仅本人使用。用户没有要求共享就保留默认值。启用只说明智能体可用，不表示已向全域开放。
- **能读哪些数据**。`classNames: []` 表示没有额外的对象类限制。用户原有权限仍然有效。不能据此声称数据访问已被禁止。
- **会用什么工具**。提示词说明任务边界，技能选择决定装入哪些技能。两者都不能代替访问控制。

### 受保护技能与执行身份规则

- **受保护技能**：部分技能（如 `selectionScope: "system-only"`）对无权查看的调用方隐藏；页面、`get` 与目录只返回当前调用方可见的技能。若目标智能体持有不可见技能，任何携带 `skills` 字段的更新请求都会整体被拒（同请求其他字段也不会写入，且报错不透露技能名）。除非用户明确要求调整技能，更新时务必省略 `skills`；若明确改技能被拒，应按属主提示告知需由能查看完整技能清单的人操作，绝不要把 `get` 返回的子集回传绕过。
- **默认自动化执行身份（`executionUserId`）**：仅域治理管理员可增、删、改该字段（以 `execution-users` 返回的 `canSetExecutionUser` 为准）；其他编辑者尝试改动会被 403 拒绝，省略该字段或保留原值则正常通过，新建默认写 `null`。若配置的成员后续停用、删除或离开本域，自动化运行会明确失败，绝不回退到当前读者。

## 定位与交付

使用[页面上下文或列表](references/pages.md)定位目标。只有用户明确要求删除且已确定对象时才删除。按用户要求只说实际变化和未完成项。未被问及时省略内部 ID 和字段名。保存定义不能证明实际运行效果。
