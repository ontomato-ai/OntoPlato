---
name: ontoplato-agent-builder
description: 用户想要一个专门负责某类业务的助手，或想改现有助手的说法、开场问题、可用技能、模型、执行引擎、能查的数据范围、接入的外部工具（MCP）或自动运行身份时使用，按业务目标创建或修改 OntoPlato 智能体。开发新的执行引擎适配器用 ontoplato-engine-adapter-builder；配置成员与角色权限用 ontoplato-permission。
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
- 创建和修改需要对应保存权限，修改还需要目标的编辑权。被拒时按下方[办不成时](#办不成时)指路，不自行提权。
- 智能体要用的数据还没建模时转 `ontoplato-model-builder`，要用的指标或动作还没有时转 `ontoplato-capability-builder`，要换成平台尚未接入的执行引擎时转 `ontoplato-engine-adapter-builder`。

## 创建和修改时分清三件事

- **谁能用**。首次创建默认仅本人使用。用户没有要求共享就保留默认值。启用只说明智能体可用，不表示已向全域开放。
- **能读哪些数据**。`classNames: []` 表示没有额外的对象类限制。用户原有权限仍然有效。不能据此声称数据访问已被禁止。
- **会用什么工具**。提示词说明任务边界，技能选择决定装入哪些技能。两者都不能代替访问控制。

### 受保护技能与执行身份规则

- **受保护技能**：部分技能（如 `selectionScope: "system-only"`）对无权查看的调用方隐藏；页面、`get` 与目录只返回当前调用方可见的技能。若目标智能体持有不可见技能，任何携带 `skills` 字段的更新请求都会整体被拒（同请求其他字段也不会写入，且报错不透露技能名）。除非用户明确要求调整技能，更新时务必省略 `skills`；若明确改技能被拒，应按属主提示告知需由能查看完整技能清单的人操作，绝不要把 `get` 返回的子集回传绕过。
- **默认自动化执行身份（`executionUserId`）**：仅域治理管理员可增、删、改该字段（以 `execution-users` 返回的 `canSetExecutionUser` 为准）；其他编辑者尝试改动会被 403 拒绝，省略该字段或保留原值则正常通过，新建默认写 `null`。若配置的成员后续停用、删除或离开本域，自动化运行会明确失败，绝不回退到当前读者。

- **系统智能体**：平台内置的系统智能体不能删除或停用，提示词和自带技能由平台管理，只能在其上增加技能或修改其他可编辑项。改动这些项会被拒（`SYSTEM_AGENT_FIELD_LOCKED`），这是平台的固定规则，不是权限不足也不是缺陷；向用户说明后，按目标改为调整可编辑项，或新建一个自定义智能体承担不同的职责。

## 办不成时

- **权限不足（403）**：说清已完成的步骤和卡在哪一步。缺智能体保存这类管理操作（`MANAGEMENT_FORBIDDEN`）找本域管理员；缺目标智能体的编辑权（`OBJECT_FORBIDDEN` 编辑或 `PRIVATE_DRAFT`）找该智能体的作者或协作者把用户加为协作者；改自动化执行身份只能由域治理管理员办理。报出返回中的具体权限名称，不猜测，不透露因无权而隐藏的技能、成员或数据名称。详见 `ontoplato-permission`「看懂被拒并指路」。
- 参数或字段校验失败时按提示修正后再保存；确认需要的能力当前平台确实没有时，按 `ontoplato-feedback` 征询用户后提交反馈。

## 定位与交付

使用[页面上下文或列表](references/pages.md)定位目标。只有用户明确要求删除且已确定对象时才删除。用业务语言说明建好或改了哪个助手、谁能用、能做什么、在哪里打开，以及未完成项。未被问及时省略内部 ID 和字段名（如 `classNames`、`executionUserId`、`selectionScope`）。保存定义不能证明实际运行效果。
