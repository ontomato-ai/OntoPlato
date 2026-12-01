# 抽取与导入非结构化业务知识

当用户要求把原始文本整理为可复用的业务知识，或起草、新增、修订业务定义时遵循本流程：

1. **确认来源并登记**：用治理来源命令（`read-input` 读当前消息，或 `read-history`/`read-evidence` 读历史对话与文本产物）完整读取相关材料，保留宿主返回的来源 ID，严禁自造来源 ID。
2. **对照本体与现有知识**：读取本体与已有知识，提炼离散、有依据的术语、事实与归属声明；保留范围、时间、不确定性与原始证据，不编造规则、指标、对象类或关系。
3. **准备 `items`**：为每条知识准备稳定 ID、简洁标题、完整可读正文（内含来源说明）、标签与已登记的 `sourceIds`。避免重复导入，仅相同内容复用同一 ID。
4. **按当前运行环境选择交付路径**：

### 实时页面模式

运行 `import-knowledge`，使用返回项中的 `page`（`/ontology/knowledge`）和 `form`：

- `mode: "create"`：调用 `present({ target: item.page, state: { mode: "create", selected: null, formTarget: null } })`，填入 `item.form`（含 `status: 0` 待审）。
- `mode: "update"`：设 `target = { className: "platform:BusinessKnowledge", primaryKey: item.id }`，调用 `present({ target: item.page, state: { mode: "edit", selected: target, formTarget: target } })`，向 `fill_form` 只传发生变动的字段（如 `knowledgeTitle`、`knowledgeText`、`knowledgeTags`），**省略 `status`** 以保留现有审批状态。
- 调用 `fill_form({ member: "form", values })` 前先核对页面快照中挂载表单的目标，填写后保持打开供用户审阅；仅当用户明确要求保存时调用 `page_action({ operation: "form.save" })`。

`form` 成员一次只能展示一张表单。有多条时逐条打开并填写、等用户审阅保存成功后再处理下一条；收到 `awaiting_confirmation` 回执时表单尚未保存，余项留待下一轮。

### 无页面工具模式

在平台后台或委派运行中，若明确要求导入新建待审条目，登记来源后使用 [`import-pending`](commands.md)。涉及更新、审批、删除或需保存前复核的建议，返回结构化条目与 `sourceIds` 并说明尚未落库。平台外运行使用 `import-knowledge` 经外部治理窗口导入待审记录，如实报告 `imported`（新导入待审）与 `skipped`（已存在未变更）。

本操作仅用于导入业务知识，不用于写入业务对象实例或数据库表；结构化业务数据应使用已授权 Action 或外部数据接入流程。
