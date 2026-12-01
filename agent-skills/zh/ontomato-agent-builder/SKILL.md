---
name: ontomato-agent-builder
description: "在本体管理器产品层的智能体设置页新建、修改智能体定义（提示词、模型、技能、可访问的类、外部 MCP 服务和默认执行身份）；平台外直接写入，平台内通过页面遥控工具填表与保存。"
compatibility: 目标为 Ontomato 5.0，运行需要 Node.js 18 或更高版本；套件版本与正式兼容范围在正式交付时确定。
---

# Ontomato 智能体设置

本体管理器产品层的智能体设置页：`/ontology/agents` 是列表，`/ontology/agents/<id>` 是某个智能体，`/ontology/agents/new` 新建。使用随包 `scripts/page.mjs`；命令、字段格式和常见做法见[页面与读命令](references/pages.md)、[表单与直接写入](references/forms.md)、[常见做法](references/tasks.md)。脚本和格式说明取自公共仓同一份，本包不另存副本。

默认执行身份 `executionUserId` 默认 `null`，仅用于无用户在场的自动化场景（如任务触发、流程自动节点）；有登录用户在页面或对话中使用智能体时，读写一律继承该登录用户的权限。只有域治理管理员能改：其他人编辑其他字段时保留已存值，任何增、删、改该引用的请求都返回 403。指定用户停用、删除或离开本域后，自动化运行明确失败。`execution-users` 列出可选用户；`canSetExecutionUser` 为 false 时如实说明不能设置。

平台外把部署地址设为 `ONTOMATO_URL`，并使用 `ONTOMATO_API_KEY` 或 `ONTOMATO_TK`；没有 `ONTOMATO_SKILL_SCENARIO=platform` 时，`create`、`update`、`delete` 直接调用智能体定义接口。平台内由运行时注入地址和身份，使用 `present` 打开智能体设置页、`fill_form` 填写实时表单、`page_action` 触发保存（默认对话确认、全自动直接保存）。不要把 Key 粘进对话或命令。

兼容说明见打包生成的 `COMPATIBILITY.md`（链接在标题后）；用中文向用户说明结果。
