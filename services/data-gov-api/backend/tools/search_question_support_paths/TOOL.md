# 查询业务问题支撑路径（确定性）

读取当前本体的有向图结构和属性归属，返回对象之间确定性的多跳支撑路径。本工具由代码执行 BFS 路径闭包和属性校验，不调用大模型，同一本体同一输入永远返回同一路径集合。

## 何时使用

- 验证业务问题可回答性前，先查询问题涉及的实体之间是否存在有向路径。
- 发现 evidence_path 的关系链断开时，用它查找缺失的桥接关系。
- 确认属性的真实归属实体（避免 Agent 凭记忆猜测）。
- 构造验证用的 evidence_path 时，用它获取正确的 source → target 方向链。

## 路径方向

- 权威方向始终为 source_entity_id → target_entity_id。
- `direction == "bidirectional"` 的关系允许双向遍历；其他关系只单向 source → target。
- 路径节点按 source → target 方向有序排列，确保 evidence_path 方向一致。

## 返回字段

- `source` / `target`：解析后的规范 entity_key。
- `paths`：确定性的有向路径列表（按跳数升序），每条路径含 `nodes`（有序实体列表）和 `edges`（有序关系边）。
- `path_count`：找到的路径总数。
- `component_entities`：包含 source 和 target 的弱连通分量中的全体实体。