# 管理源表

对数据源的表做移除或语义修正。关系型数据源只允许改注释。

## 操作
- `remove_table`：移除识别错误的表，删结构/行/关系事实，不动原始文件。仅文件型/staging。
- `set_comment`：修改表的中文业务名（短名，建议 ≤ 30 字）。`table_comment`/`table_display_name` 同义；**不要写长段语义说明**，详细说明应落到字段注释或知识/建模依据里。

## 约束
- `table_name` 必须是 `fetch_schemas` 返回的物理 `table_name`，不要用中文业务名、Sheet 名或 ID；传错会返回 `available_table_names` 和 `did_you_mean`。
- `remove_table` 是破坏性操作，删除该表全部持久化行与关联关系事实。

原子业务 Tool，不是流程执行器；多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。