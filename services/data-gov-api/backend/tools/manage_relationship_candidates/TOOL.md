# 管理关系候选

关系候选的统一入口，用 `op` 走一条候选通道，替代分散的 profile/verify/list/resolve。这是原子业务 Tool，不是流程执行器；文件读取、搜索、脚本探索和多步计划由 Harness Agent 使用 DeepAgents 原生工作区/shell 能力完成。

- `profile`：值重叠候选池分析（只提名候选，不写库）。用 `datasource_ids/table_names/sample_size/max_candidates/max_pairs/profile_run_id/limit/offset`。
- `verify`：受控样本候选核验。检查候选端点是否完整、是否命中 Schema 已声明外键，并在未命中声明外键时检查两端样本的值交集和目标样本内唯一性。声明外键按源/目标数据源及归一化后的表列匹配，避免跨源同名表误放行。它不校验业务谓词、对象身份表达式、声明基数或全库唯一性。必须传 `candidates`，每项 `source/target` 都要有 `datasource_id/table_name/field_name`。
- `list`：复核队列（验证未通过但端点完整的候选）。用 `status=pending|confirmed|rejected`、`limit/offset`。
- `resolve`：确认/拒绝候选（确认项写为人工来源事实）。必须传 `decisions`，每项 `review_id` 或 `source/target` + `action=confirm|reject`。

显式传 `cardinality=one_to_many` 时，核验的是成员端外键 → 一端键，成员端重复是正常的。返回的 `source/target` 表示物理方向，`semantic_endpoints` 保留业务方向。未声明时不靠重复值自动翻转。
