---
name: ontoplato-knowledge-submit
description: 将用户在对话中确认的业务口径提交为待审业务知识（status=0），供管理员审核后生效。
compatibility: 仅用于 OntoPlato 平台托管对话（需 Node.js 24 及宿主注入回调）；平台外提交待审知识请改用 ontoplato-knowledge-governance。
---

# 知识提交

> 本技能仅用于 OntoPlato 平台托管对话；平台外提交待审业务知识请改用 `ontoplato-knowledge-governance`。

从工作区根目录执行 `node <this-skill>/scripts/submit.mjs <command>`，其中 `<this-skill>` 指本 `SKILL.md` 所在目录，`@file` 路径相对于工作区根目录。平台托管运行时自动注入 `ONTOMATO_KNOWLEDGE_SUBMIT_URL` 与 `ONTOMATO_EXECUTION_CALLBACK`。

仅提交用户明确同意保存的口径，每条知识只记录一条规则：

- `title`：简洁命名该术语或口径，例如“学院（单位层级）”。
- `text`：以业务知识页读者能直接复用的业务语言写清规则，不写数据库字段名、编码或本轮临时数值。
- `quote`：原样摘录用户自己的原话。

若当前可用 `ontoplato-query` 技能，先用其 `knowledge` 命令查重：已有已审批条目表述相同则不要重复提交；若与已有条目冲突，向用户说明而非强行提交。提交与已有条目规范化文本完全一致的内容时，服务端会返回已有条目而非重复创建。

## 命令

| 命令 | 输入与输出 |
| --- | --- |
| `submit <json\|@file>` | 提交一条待审业务知识。输入为含非空字符串 `title`、`text`、`quote` 的 JSON 对象。输出 `{id,status,created}`：`status` 为 `0` 表示新建待审；当服务端命中同规范化内容的已有条目时 `created` 为 `false`。 |
