# 检查 SQL dump

一次调用看清一份 `.sql` dump（结构 + 数据）：表清单、每张表的字段与中文注释、表级主键/唯一键/
外键、行数、前几行样本，以及**无法解析的构造**（pg_dump 的 `COPY`、`INSERT … SELECT`、
`CREATE TABLE AS SELECT`、超长语句）。

## 何时使用

- 用户上传了 `.sql` 文件（MySQL `mysqldump`、`pg_dump --inserts`、Navicat/DataGrip 导出的
  「结构+数据」脚本），需要判断里面有什么表、多少行、主键是什么时。
- 需要在导入前确认「哪些 dump 能直接导、哪些需要先让用户重新导出」时（`COPY` 格式必须让用户
  加 `--inserts` 重导，平台不会猜）。
- 需要决定 `主键` 声明时：dump 里没有表级主键的表会列在 `tables_without_primary_key`，
  此时应看样本数据选业务唯一键，再交给导入工具显式声明。

## 输入

- `file_path`：必填，当前项目工作区路径，例如 `uploads/dump.sql`。只接受 `uploads/` 与
  `outputs/` 两个目录。
- `table_names`：可选，只回读指定表（表很多时用它能显著减小返回体积）。
- `sample_rows`：可选，每张表返回的样本行数，默认 5，最多 20；`0` 表示不要样本。
- `max_tables` / `max_columns_per_table`：可选，返回体积上限（默认 200 / 200），超出会被截断
  并在 `tables_truncated` / `columns_truncated` 里标注。
- `include_columns`：可选，默认 `true`；只要表级汇总时设 `false`。

## 输出

- `tables[]`：`table_name`、`comment`、`row_count`、`column_count`、`primary_key`、
  `unique_keys`、`foreign_keys`、`columns[]`（`name/type/comment/nullable/auto_increment/
  primary_key`）、`sample_rows[]`（按字段名对齐的字典）。
- `tables_without_primary_key`：没有表级主键的表名，导入前需要显式声明或接受平台按业务键推导。
- `total_rows`、`table_count`、`statement_count`、`bytes_scanned`。
- `unsupported_constructs[]`：`construct` / `table` / `count` / `hint`；非空表示这份 dump
  **不能完整导入**，要把 `hint` 直接转述给用户（例如让用户改用 `--inserts` 重新导出）。
- `datasource_candidates[]` / `suggested_datasource_id`：当前项目里文件名匹配的文件型数据源，
  供导入时确认目标；没有候选说明用户还没登记这个文件。
- `next_step`：下一步该做什么。

## 约束

- 本工具只读：不写结构、不登记数据源、不导入任何行。
- **一次只检查一个文件，不要并发调用本工具**：扫描是纯 CPU 的流式解析（实测约 7 MiB/s），
  同一进程里并发扫描**不会更快**（GIL 限制），只会让每个文件都变慢数倍，并且更容易触发
  数据库侧的空闲事务保护。多个 dump 请**按文件从小到大逐个**检查。
- 耗时量级（判断用户是否需要等待）：210MiB ≈ 0.5 分钟、600MiB ≈ 1.5 分钟、1.3GiB ≈ 3 分钟；
  扫描过程中平台会持续上报「已解析 N 条语句、M 张表」的进度，不需要用户反复催促或重发消息。
- 流式解析，内存与批大小同阶、不随 dump 行数增长；返回的样本是有界快照，不要据此声称已校验全量数据。
- `row_count` 是解析到的 `INSERT` 值行数，不是数据库统计值；`COPY` 段的行数会记在
  `unsupported_constructs[].count` 里，不混入 `row_count`。
