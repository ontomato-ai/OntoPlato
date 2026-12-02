# 业务知识管理

本页是业务知识的列表/详情/编辑管理页。页面状态里有当前的搜索词（`search`）、状态筛选（`status`：`all` / `pending` / `approved`，分别对应全部、待审核、已通过）、选中的条目（`selected`）、勾选的条目（`checked`）和当前模式（`mode`：`view` / `edit` / `create`），这些都在页面上下文里，可以直接看到。页头的「添加知识」按钮会把 `mode` 设为 `create` 打开新建表单。

## 读取

- 选中条目的字段（标题、内容、标签、状态）通过本页 `record` 读数拿到；需要看整条时先确认 `selected`，再读它。
- 列表行由共享的 `search` 与 `status` 共同决定；状态计数（全部/待审核/已通过）只随 `search` 变化、不随 `status` 筛选变化，解释筛选结果时以它们为准。

## 填写新增或修改表单

- 新增时，用 `present` 打开本页，设置 `{ mode: "create", selected: null, formTarget: null }`。修改时，在同一次 `present` 中设置 `{ mode: "edit", selected: item, formTarget: item }`，其中 `item = { className: "platform:BusinessKnowledge", primaryKey: "<条目ID>" }`。填表前从页面快照确认表单目标。
- 用 `fill_form({ member: "form", values })` 填入要修改的字段（`knowledgeTitle`、`knowledgeText`、`knowledgeTags`、`status`），页面会标出改动的字段并保持未保存。新建条目填 `status: 0`（待审核），修改条目保留原 `status`；知识提审与治理规则见 `ontoplato-knowledge-submit` / `ontoplato-knowledge-governance`。
- 需要保存时调用 `page_action({ operation: "form.save" })`；仅需预览时留在页面供用户核对。

## 审核通过与删除

- 单条审核（`approve.approve`）和单条删除（`remove.delete`）仅在查看态（`mode === "view"`）且 `selected` 详情就绪时可用；先用 `present` 切到查看态并选中条目再调用 `page_action`。
- 批量审核（`approveAll.approve`）和批量删除（`deleteAll.delete`）作用于 `checked` 数组；批量审核会自动跳过已通过条目并在回执中通过 `skipped` 说明原因，全部已通过时按钮不可用。
