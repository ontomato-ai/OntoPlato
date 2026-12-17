# 导入 SQL dump

把工作区里的一份 `.sql`（结构 + 数据）确定性导入到已登记的文件型数据源：解析 `CREATE TABLE`
与 `INSERT`，结构写入 `table_schemas`，数据行流式写入项目隔离的托管行表。

## 何时使用

- 用户上传 `.sql` dump 并希望它成为可建模、可映射、可发布的数据源时。
- 已经用「检查 SQL dump」看清内容、确认了主键声明之后（本工具会**再扫一遍**文件并落库，
  所以不要为了「随便看看」而调用它）。
- 需要把 dump 里的表级主键**改**成业务唯一键时：用 `primary_keys` 覆盖（例如 dump 表用自增
  `id`，但业务唯一键是 `order_no`）。

## 输入

- `file_path`：必填，工作区里的 `.sql` 路径（`uploads/...` 或 `outputs/...`）。
- `datasource_id`：可选，目标文件型数据源 ID。用户从页面上传 `.sql` 时平台已经登记了数据源，
  通常传它最准；不传则按文件名在当前项目里唯一匹配（匹配不到或匹配到多个会返回候选清单，
  不会猜）。
- `primary_keys`：可选，形如 `{"表名": ["列1", "列2"]}`；给的表用给的主键，没给的表用 dump
  里声明的主键。
- `batch_size`：可选，每批落库的行数，默认 500（内存与它同阶）。
- `dry_run`：可选，默认 `false`；`true` 时只扫描并回报将要写入的表/行数，不写任何结构和行。

## 输出

- `tables[]`：`table_name`、`column_count`、`primary_key`、`row_count`、`comment`。
- `imported_rows` / `skipped_rows` / `table_count`。
- `issues[]`：例如 `table_has_no_columns`（表的数据行没导入，因为 dump 里缺 `CREATE TABLE`）。
- `unsupported_constructs[]`：`COPY` / `INSERT … SELECT` / 超长语句等；**非空就必须转述给用户**，
  不能让用户以为全都导进来了。
- `business_refresh_events`：导入成功后平台据此刷新数据源列表与结构缓存。

## 约束

- 这是写入工具（commit 层），一次调用只能导一个数据源；导入成功后不要再用 `fetch_schemas`
  反复回读，需要核对时读一次结构 + 预览一张核心表即可。
- **导入前必须已有文件型数据源**：返回 `datasource_not_registered`（或提示「没有匹配的文件型数据源」）
  时，**不要**让用户去数据接入页面重新上传——文件通常已经上传了。按返回的
  `unregistered_uploaded_files[].file_id` 调「管理数据源」的 `register_file` 登记，
  再用返回的 `datasource_id` 重试本工具。
- **一次只导一个文件，不要并发调用本工具**：导入要重新全量扫一遍 dump（实测约 7 MiB/s），
  并发不会更快（GIL 限制）且容易触发数据库侧的空闲事务保护。多个 dump 逐个导入。
- 导入是分钟级作业（1.3GiB ≈ 3 分钟以上，含写库），期间平台会持续上报「已解析 N 条语句、
  M 张表」的进度；不要因为一时没有结果就让用户重发消息。
- 目标数据源如果**已经有托管行**，会直接返回 `managed_rows_exist` 并拒绝导入；不要清空数据重导，
  先把冲突交给用户确认（重导入对账）。
- 不解析 `COPY` 段：遇到 `pg_dump` 的默认格式，让用户用
  `pg_dump --inserts --no-owner --no-privileges` 重新导出，不要尝试自己转换。
- 导入前不要手工改 `table_schemas` 或托管行；结构与行都由本工具一次写入，手工补写会造成
  行身份（`row_key`）与结构不一致。
