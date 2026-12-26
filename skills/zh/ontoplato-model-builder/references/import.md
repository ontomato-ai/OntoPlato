# 物化表结构、写入数据与结构提案

平台已配置的关系型数据源支持显式物化时，托管会话可直接调用本体服务，不需要数据库密码：

```sh
node <this-skill>/scripts/ontomato.mjs materialize '{"classNames":["public.paragraph"],"relationshipNames":[]}'
node <this-skill>/scripts/ontomato.mjs migrate '{"operations":[{"kind":"rename_column","className":"public.paragraph","attributeName":"title","newName":"paragraph_title"}]}'
node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json
node <this-skill>/scripts/ontomato.mjs db-import public.paragraph @paragraph.csv [--from <rows>] [--batch <rows>]
node <this-skill>/scripts/ontomato.mjs db-sql @data-fix.sql
```

`materialize` 只按已保存模型创建缺失表、缺失可空列和多对多中间表，不删除未知表列，也不改已有列类型；`migrate` 只执行调用方显式点名的技术改名或改类型。普通本体保存仍然只改元数据。把回执中的 `createdTables`、`addedColumns`、`createdRelationshipTables`、`applied` 原样作为是否已执行 DDL 的依据；数据库权限或类型转换失败时不得声称部分成功。

1. **先保存模型，再显式物化**：用 `get-ontomap` 核对类、启用属性和关系；需要建表或补列时调用 `materialize`。当前平台共享 JDBC 底座支持 PostgreSQL、MySQL/MariaDB、SQL Server、DuckDB、GaussDB/openGauss、Oracle、达梦 DM8 和 IBM DB2；其他适配器不支持时返回 `DATA_ADAPTER_CAPABILITY_UNSUPPORTED`，不要绕过平台直连。
2. **显式迁移改名或类型**：技术类名、属性名或字段类型确实需要变更时，先确认平台内没有阻止迁移的产品引用，再调用 `migrate`。重命名会同步更新关系字段和 Interface 映射；类型转换由数据库执行，存量值无法转换时整次迁移失败并保留原列与数据。
3. **批量同步业务数据**：格物同步引擎或其他内部数据接入方走 `/internal/ontology/data/objects/upsert`、`/objects/delete`、`/relations/upsert`、`/relations/delete`，请求携带 `domainId` 并使用平台服务令牌；不接受裸 SQL 或数据库连接信息。平台外独立 CLI 仍可在审阅并执行结构变更后使用 `db-import`，该命令只做插入，主键冲突会让当前批失败。
4. **复杂或不支持的变更走提案**：`propose-schema` 载荷含必填 `title`、`rationale`、`statements`（按 `databaseType` 方言编写的 SQL 字符串数组），可选 `requestedBy`、`dialect`、`ontomapChanges`。命令在 `proposals/` 下写出 `<id>.json` 与 `<id>.sql`，不连接数据库。交付审阅人并明确尚未执行，不能把提案当作已落库。
5. **查询核对**：结构物化或数据接入成功后，使用 `ontoplato-query` 或 `ontoplato-analyst` 回读对象和关系；要确认对象浏览器和问数可见，还需核对当前调用者的数据权限。

平台外 `db-import` 和 `db-sql` 仅支持 PostgreSQL 和 MySQL；平台内显式物化与数据接入不保存第二份目标库凭据，也不生成 `_datagov_*` 账本表、强制 `object_id` 或关系查询视图。

把 `ontoplato-book-modeling` 产出的 `ddl.sql` 对照 `ontomap.draft.json` 转成上述任一路径。证据资源仍经数据接入或已发布 Action 写入，不走原始 SQL。
