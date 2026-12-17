# 往业务库写数据与结构提案

在托管会话中交付建表提案和所需的 SQL 或 CSV，并注明还未执行的步骤。平台外按[连接说明](data-sources.md)配置已授权的业务库后，按需使用下列命令。

```sh
node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json
node <this-skill>/scripts/ontomato.mjs db-import public.paragraph @paragraph.csv [--from <rows>] [--batch <rows>]
node <this-skill>/scripts/ontomato.mjs db-sql @data-fix.sql
```

在平台外独立 CLI 中，本技能仅具备**数据写入**能力，**不拥有也不执行任何 DDL**；所有建表、改列等结构变更统一走提案流程，由人或 CI 审阅后应用：

1. **提结构变更**：`node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json`。载荷含必填 `title`、`rationale`、`statements`（按 `databaseType` 方言编写的 SQL 字符串数组），可选 `requestedBy`、`dialect`、`ontomapChanges`。命令在 `proposals/`（可通过 `application.yml` 的 `proposalDir` 自定义）下写出 `<id>.json` 与 `<id>.sql` 并打印路径，不连接数据库。到此停下并把工件交给审阅人；不要用 `db-sql` 或裸数据库客户端绕过 DDL 限制。
2. **导入业务数据（仅平台外独立 CLI）**：审阅人应用提案、确认表结构就绪后，用 `db-import <表> <文件>.csv` 导入。首行是列名，必须与目标表列名一致；未加引号的空字段导入为 `NULL`，`""` 导入为空字符串；值按字符串字面量写入，由数据库按列类型转换。只做插入，不清空、不覆盖；主键冲突会让当前批失败。需要修数时使用 `db-sql` 执行非 DDL 数据语句。
3. **对齐 ontomap**：表或列是新建的，就在 `get-ontomap` 的结果上补充类或属性，再调用 `set-ontomap`。每个类必须恰好有一个启用、`varchar` 类型的主键属性，且表内主键列非空、唯一。
4. **查询核对**：人在业务库侧完成建表与入库后，使用 `ontoplato-query` 或 `ontoplato-analyst` 对新导入的对象和关系做查询验证（平台外独立 CLI 也可先用只读数据库客户端核对行数和主键）。

直接脚本写入仅支持 PostgreSQL 和 MySQL。其他数据库照常产出提案和 CSV，由实施人员用该数据库自身工具应用后，再回到第 3、4 步。

把 `ontoplato-book-modeling` 产出的 `ddl.sql` 对照 `ontomap.draft.json` 转成 `propose-schema` 提案，由人或 CI 审阅执行；平台托管会话到此交付提案与 SQL/CSV 并按需 `set-ontomap`，平台外独立 CLI 随后执行 `db-import`、`set-ontomap`。证据资源另经业务数据接入或已发布 Action 写入。 提案已在本包之外审阅并应用；按 `import-map.md` 的核对项回读模型、记录和证据资源。
