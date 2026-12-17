# 导出源数据行到工作区

会话默认将自动命名的导出放到 `outputs/modeling/rows/`。同一取数条件和登记版本优先复用，回执包含路径、实际列、取得时间和 reused。在线来源的旧文件代表取得时的观察；需要当前数据用 `refresh=true`。显式文件路径和续导按指定请求执行。

把绑定表的实际数据流式写入当前会话的 `outputs/`（JSONL 或 CSV），供脚本聚合、转换或校验。工具只回文件路径、计数和少量样例。可用 `preview_data` 检查字段和值，脚本取数用本工具。

## 参数

- `datasource_id`、`table_name` 用于开始或续导。可传 `table_ref`、`schema_name` 精确定位已登记表。
- `columns` 可选，显式投影最多 200 个字段。API 来源在提供方支持且行范围允许时按字段请求上游。回执 `projection_scope` 区分源端请求投影和平台裁剪。默认 JSONL 保留行字段，CSV 按表结构或首行确定表头。
- `filters` 最多 20 条，全部用 AND 组合。关系型源须支持条件下推。API 源支持对已登记字段执行 `eq`、`in` 精确文本值筛选，按提供方顺序扫描，不接受 `offset` 或 `order_by`。文件型按落库行顺序导出，`order_by` 适用于可在源库执行排序的关系型源。
- `limit` 和 `max_rows` 控制本次文件行数，默认 `max_rows=1000000`。`max_scanned_rows` 默认 500 万，包含 API 扫描中未命中的行。`max_pages` 默认 1000，`max_bytes` 默认 67108864（64 MiB），`timeout_seconds` 默认 60。`batch_size` 默认 2000。
- `format` 默认 `jsonl`，可选 `csv`。`file_path` 必须在当前工作区 `outputs/` 下。省略时自动生成不同路径。
- `execution=background` 提交到工作队列并返回 `job_token`。用同一会话调用本工具并仅传 `job_token` 查询。任务状态为 `queued`、`running`，或可读取的最终状态 `complete`、`partial`、`failed`。

## 如何判断完整性

每个文件都有 `row_count`、`byte_size`、`pages_read`、`status` 和 `stop_reason`。`complete=true` 表示已观察到本次读取范围的来源终点；从非零 `offset` 开始的读取只覆盖该起点之后的行。`source_snapshot_verified` 单独报告是否验证过一致性快照。数据源发生并发变更时，页终点、行数或原生游标不代表固定时点的一致数据。

`partial` 文件只覆盖已成功写入的前缀。达到预算、源端游标丢失或重复、总数变化或无法证明终点时，按 `stop_reason` 解释，不能继续当全量文件使用。文件型或关系型 `offset` 是显式片段起点。源端不提供可验证版本时，工具不会返回 offset 续导位置。

只有 `resumable=true` 时才使用 `resume_token`。用同一会话、数据源、表、列、过滤条件、页大小和文件格式继续，输出到新文件。接口续导使用提供方原生游标，停在页中间时重新读取并校验该页。已落库文件与托管表在相同已接纳修订及行指纹下可以续导。在线数据库缺少跨任务快照时返回 `resume_unavailable_reason=snapshot_not_supported`。CSV 分片各有表头。到达终点后按文件顺序汇总，并如实说明来源一致性。

导出只读取业务数据。转换结果仍写入 `outputs/`，如需发布则使用现有发布管道。
