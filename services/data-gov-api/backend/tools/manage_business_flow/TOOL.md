# 管理业务流程

对项目内业务流程做定向增删改查。适合 AI 对话框里的「提取/更新某个流程」类请求，以及大流程的分页读取。

这是原子业务 Tool，不是流程执行器；依据读取、多步计划和上下文装配由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。

- `operation=get`：读取流程。`mode=summary` 只回元信息（名称、参与者数量、节点/流转总数）；`mode=detail` 按页回节点与流转（默认每页 40 节点 / 60 流转，可用 `node_page`/`node_limit`/`edge_page`/`edge_limit` 翻页）。**大流程不要一次全量回读**：先 summary 看规模，再用分页读所需片段，或用 update 直接提交要修改的部分。
- `operation=update`：部分更新。只提交要修改的字段（`name`/`description`/`participants` 按编辑契约覆盖，未提交字段保持不变）。节点/流转有两种提交方式：
  - 整图替换：`nodes` 为完整节点数组（每个节点 `{id, name, kind, actor, description}`，kind 取 activity/state/event/gateway/participant，state 命名成“对象+状态”），`edges` 为 `{source, target, label, type}`（type 取 sequence/decision/trigger，可选 `color` 线条颜色 hex）。历史写法（`from`/`to`、`branch` 等）会自动归一化。
  - 增量操作（大流程推荐，不用整图回读再重发）：`node_ops` 每项 `{op: add|update|delete, node: {...}}`（update/delete 用 `node.id` 定位，delete 自动剪除相连流转）；`edge_ops` 每项 `{op: add|update|delete, edge: {...}}`（以 `(source, target)` 为身份键）。
  **布局是画布确定性算法的职责**：不要给节点编造 position/x/y 坐标，提交后会被剥离，画布会自动分层布局。
  更新保存后自动按系统映射沉淀知识资产（对象/动作/状态属性/决策规则/关系），返回 `candidates_synced` 与 `applied`（本次实际变更摘要）。
- `operation=delete`：删除流程（同时清理其依据行）。删除前先回读确认流程 ID，避免按名称误删。

定位流程用 `flow_id`（来自 read_knowledge 或本工具 get 的返回）；没有 ID 时可用项目内唯一的 `name`。

## 输出

`success` + `data`；get 返回 summary/detail 载荷（detail 含 `nodes_truncated`/`edges_truncated` 与 `pagination` 信息），update 返回 summary + `candidates_synced`，delete 返回 `deleted_flow_id`。
