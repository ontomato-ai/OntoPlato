---
name: ontoplato-knowledge-governance
description: 审查已有本体与业务知识、从非结构化资料抽取带溯源的知识、导入待审知识，并以可追溯证据维护治理工作记录。
compatibility: 需要 Node.js 24 或更高版本、OntoPlato 本体服务地址及具备治理权限的凭据。
---

# 知识治理

从工作区根目录执行 `node <this-skill>/scripts/governance.mjs <command> @work/arguments.json`（`<this-skill>` 指本 `SKILL.md` 所在目录）。命令参数见[命令参考](references/commands.md)，抽取与导入业务知识见[知识抽取流程](references/extraction.md)。始终保留来源 ID、原始证据与不确定性，不编造业务规则。持续将治理进展写入服务端工作记录（`read-work-record`、`update-work-record`），以便跨轮或压缩后恢复并对问题去重（同一分歧始终更新同一问题 ID）。仅确认含义本身不会自动保存知识资产。

撰写面向人的治理报告时遵循 `ontoplato-report` 技能，将常规分析报告写入 `outputs/reports/<name>/report.md` 并在最终回复中链接，包含：
- 撰稿时的摘要与审查进度（已知总数时注明 `已审查 N / 总计 M`）；
- 每条发现的分类、状态、问题、当前表述/状态、修改建议及依据；
- 以简短摘录引用来源：业务知识条目链接至 `#/ontology/knowledge`，历史运行链接至对应对话（`#/agents/chat?sessionId=<sessionId>`）。
报告是撰稿时刻的快照；后续轮次有变化时写出新版报告。

需要人工拍板（如采纳哪条建议、如何修订定义）时，通过待确认提问发起（`agent` 工具 `op: "send"`、`session: "parent"`、`needsInput: true`，带说明选项、唯一 `isDefault: true` 与 `defaultAssumption`）；问题过多时按优先级分轮提出，读者也可直接在对话中回复。

平台内运行时，宿主注入 `ONTOMATO_SKILL_SCENARIO=platform`、治理窗口回调地址及会话凭据；每条涉及治理记录的命令自动经回调解析当前写入窗口，工作区跨轮保留记录 ID，回合结束由宿主关闭写入窗口。平台内运行切勿调用 `close` 或切换到外部 `begin`。

平台外运行时，配置 `ONTOMATO_ONTOLOGY_URL`、`ONTOMATO_TK` 或 `ONTOMATO_API_KEY`（可选 `ONTOMATO_LANGUAGE` / `ONTOMATO_CORRELATION_ID`）。执行 `begin`（`{"message":"待治理资料"}`，可带已有 `id` 续接）开启外部窗口，完成后调用 `close`。窗口过期或关闭后写操作返回 HTTP 409，须显式开启新一轮。

当要求新增或修订业务知识时，按[知识抽取流程](references/extraction.md)执行：
- 具备 `present`、`fill_form`、`page_action` 实时页面工具时，使用业务知识实时表单：先跑 `import-knowledge` 准备字段；修订只填改动字段，仅新建条目传 `status: 0`；一次只展示和填写一条，等用户审阅保存后再处理下一条，仅在用户要求时调用 `page_action` 请求保存。
- 无页面工具的后台/委派运行中，经明确要求导入新待审条目时可通过当前治理窗口执行 `import-pending`（仅支持新增待审，不能更新/批准/删除已有知识）。涉及修改、审批、删除或需保存前复核的建议，返回结构化提案给用户或委派方。
- 平台外运行时，`import-knowledge` 使用调用人凭据经外部窗口导入待审条目。

平台回复中的 `outputs/reports/<name>/report.md` 与 `#/ontology/knowledge` 链接须保持站内相对路径（`#/...`），不要拼接 `ONTOMATO_*_URL` 宿主域名，也不要对页面链接使用图片语法。对话中由用户确认的单条业务口径提交待审请使用 `ontoplato-knowledge-submit` 技能。
