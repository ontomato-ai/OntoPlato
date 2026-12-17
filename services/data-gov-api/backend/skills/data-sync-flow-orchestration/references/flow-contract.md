# 流程节点契约（摘要）

- `script`：`{id, kind:"script", script_id, depends_on}`，脚本必须 ready。
- `builtin_sync`：`{id, kind:"builtin_sync", run_id, depends_on}`，run 必须属于当前项目。
- `condition`：`{id, kind:"condition", condition:{source, path:[...], equals}, depends_on}`，source 必须在上游依赖。
- `summary`：`{id, kind:"summary", depends_on}`。
- 图必须无环，节点 1-100 个；发布后版本不可变。
