# 发布同步流程版本

把 DAG 节点编排提交为新的不可变流程版本。

## 节点契约
- script：`{id, kind:"script", script_id, depends_on}`
- builtin_sync：`{id, kind:"builtin_sync", run_id, depends_on}`，run_id 必须是本项目已完成的内置同步运行。
- condition：`{id, kind:"condition", condition:{source, path, equals}, depends_on}`，source 必须在上游依赖中。
- summary：`{id, kind:"summary", depends_on}`。

## 边界
- 发布只生成流程版本，不自动运行；建议先 dry_run_sync_flow 校验连接。
- 节点 ID 必须唯一，依赖必须无环。
