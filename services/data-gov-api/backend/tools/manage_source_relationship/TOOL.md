# 管理源关系

对项目内已核验的源关系做增删改。源关系是同一数据源内或跨数据源的表间字段关联事实，不修改上游数据库。

## 操作
- `save`：保存已验证的源关系，每项需 `source`/`target` 两端 `datasource_id`、`table_name`、`field_name`；会经受控样本核验，不通过不落库。
- `delete`：按 `source` / `target` 删除指定源关系。
- `update`：修改关系说明（`semantic_reason`）或端点（`new_source` / `new_target`）。

## 约束
- 只操作项目级源关系事实（`SourceRelationshipFact`），不修改 DDL 外键声明。

原子业务 Tool，不是流程执行器；多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。