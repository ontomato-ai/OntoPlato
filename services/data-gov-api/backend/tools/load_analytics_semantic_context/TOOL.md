# 读取问数语义上下文

读取项目内已沉淀的问数语义、业务问题、源结构摘要和建模依据清单。

## 边界
- 本工具只读取事实，不生成新语义。
- 问数语义用于问数/查数时解释术语和查询规则，不是本体建模依据本身。统计口径、默认过滤和值域用法应作为问数规则内容处理。
- 当需要抽取或补全问数语义时，Agent 应先读取本工具，再结合业务问题、建模依据和源结构生成草稿。
- **本工具不返回本体结构**：对象/属性的业务名、属性说明与值域由本体读取能力单独回读（判断「这条语义该不该由问数语义承载」时必须回读）。

## 输入
- `project_id`：项目 ID。
- `limit`：最多返回的问数语义资产数量。
- `include_modeling_evidence` / `include_schema` / `include_questions`：按需关掉对应段落（默认全开）。

## 输出
返回结构化 `analytics_semantics`、`business_questions`、`schema_tables`、`modeling_evidence` 和 `modeling_evidence_counts`。

`modeling_evidence` 是**有界可读清单**（不是计数）：`objects` / `terms` / `rules` / `relations` / `flows`，每条带名称与正文摘要（超长截断）。只给计数会迫使模型把同一条口径在知识层和问数语义里各写一遍，所以正文必须可读。
