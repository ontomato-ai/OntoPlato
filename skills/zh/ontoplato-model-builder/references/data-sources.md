# 连接方式与前置条件

- 运行环境需具备 Node.js 24+（脚本只使用 Node 内置模块），且目标 OntoPlato 服务已部署、可访问前端基础地址（如 `http://host:3000`）。
- 平台访问按属主的管理操作和对象规则判权；导入测试数据包需要对应测试环境的更改权限。
- 所有本体接口请求均经前端地址转发：`<envUrl>/api/data-query/<后端路径>`。
- 脚本读取配置与凭据的优先级：
  1. 平台内托管回调（宿主注入 `ONTOMATO_EXECUTION_CALLBACK` 与 `ONTOMATO_ONTOLOGY_URL` 时自动优先使用）；
  2. 外部环境变量：`ONTOMATO_URL`（或 `ONTOMATO_ONTOLOGY_URL`）与 `ONTOMATO_API_KEY` / `ONTOMATO_TK`（`ONTOMATO_LANGUAGE` 可覆盖 `Accept-Language`，缺省跟随技能语言目录，无法识别时回退 `en`）；
  3. 当前工作目录或本技能目录下的 `application.yml`（可配置 `envUrl`、`ontologyUrl`、`apiKey`、`tk`，或配置 `user`/`password`/`domainId` 由脚本自动通过 SSO 公钥加密登录获取令牌；`user` 为空且无令牌时按匿名/免登录调用）。
- 本技能既可在平台托管会话中使用，也可在平台外独立运行。业务库直连写入（`db-sql`、`db-import`）**仅限平台外独立运行**，需在 `application.yml` 配置 `databaseType` 和 `databaseCommand`；平台托管会话中这两条命令会直接前置拒绝。

`application.yml` 采用简单的 `key: value` 行格式（值不加外围引号，注释独占一行），请保持含管理凭据的配置文件私密：

```yaml
# OntoPlato 前端基础地址，不要附带 /api/data-query 或浏览器 # 路由
envUrl: http://host:3000
# 登录账号、密码及多域账号的域 ID（使用 ONTOMATO_API_KEY / ONTOMATO_TK 时可留空）
user:
password:
domainId:
# 业务库配置（仅 db-sql / db-import 需要）：postgresql 或 mysql
databaseType: postgresql
# 从标准输入读 SQL 的客户端命令 JSON argv 数组；密码放在 PGPASSWORD 或 MYSQL_PWD，不写进本文件
databaseCommand: ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-U", "user", "-d", "business"]
```

以下 `databaseCommand` 说明仅适用于平台外独立 CLI，平台托管会话不能直连业务库。`databaseCommand` 由脚本原样执行、不经 shell 拼接；可以是本机 `psql`/`mysql`，也可以是 `ssh`、`docker exec -i` 或临时容器包装（宿主机未安装本机 `psql` 时）：

```yaml
databaseCommand: ["docker", "run", "--rm", "-i", "-e", "PGPASSWORD=change-me", "postgres:16-alpine", "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-p", "5432", "-U", "user", "-d", "business"]
```

`psql` 必须带 `-v ON_ERROR_STOP=1`，否则出错后仍会继续执行。这里连接的是业务库（本体映射的库），不是 OntoPlato 自己的元数据库。

## 连接数据源

1. `node <this-skill>/scripts/ontomato.mjs list-datasources` — `GET /api/data-query/businessConfig/dataAdapters`。返回 `currentType`（本域当前适配器）和 `adapters`（本部署已安装的适配器元数据，含 `type`、`label`、`requiresJoinFields`、`fields`、`examples`）；不返回已保存的凭据。
2. `node <this-skill>/scripts/ontomato.mjs test-datasource <type> '<json>'` — `POST /api/data-query/businessConfig/testDataAdapter`。参数与 `use-datasource` 相同，不保存配置、不切换数据源。成功时按 `kind` 输出报告：
   - 目录型数据源（`kind: "catalog"`：JDBC、Neo4j、M3）：打印 `elapsedMs`、`databaseProduct`、`databaseVersion`、`driverName`、`driverVersion`、`catalog`、`schema` 及 `tables`（表与视图清单，含 `name`、`type` 为 `TABLE` 或 `VIEW`）。表名即类 `name` 必须解析到的名字。对于支持沙箱能力探测的 JDBC 数据源，测试过程会在目标 schema 内创建并立即删除一张临时空探测表，以填充 `sandboxCapability` 字段（不保留持久对象）。
   - 搜索引擎（`kind: "search"`：`elasticsearch`、`opensearch`）：打印 `elapsedMs`、`databaseProduct`、`databaseVersion`、`clusterName` 及 `indices`（可见且可查的打开索引）。物理索引由类 `name` 推导（见下方规则）。
   - 连接未落到有效 schema（如 PostgreSQL 的 `currentSchema` 不存在）或 DuckDB 文件不存在均判失败，测试不会创建该文件。测试超时 15 秒。
3. `node <this-skill>/scripts/ontomato.mjs use-datasource <type> '{"url":"jdbc:postgresql://db.example:5432/my_database?currentSchema=public","user":"app","password":"change-me"}'` — `POST /api/data-query/businessConfig/useDataAdapter`。脚本将 `type` 合并进 JSON 后提交。字段按该适配器 `fields` 填写（通常为 `url`、`user`、`password`）。

实际可用类型以 `list-datasources` 为准。

已保存 PostgreSQL、MySQL/MariaDB、SQL Server、DuckDB、GaussDB/openGauss、Oracle、达梦 DM8 或 IBM DB2 连接后，可用 `materialize` 与 `migrate` 通过本体服务显式改动物理结构，命令只使用平台会话/API 凭据，不需要也不接受 `databaseCommand`。`db-import`、`db-sql` 仍是平台外独立 CLI 的直连通道，不用于托管会话，也不提供 `sync-engine` 所需的幂等批量 upsert。

### 各数据库连接要点

JDBC URL 不要带 `serverTimezone=Asia/Shanghai` 这类地区化参数。

| 类型 | 要点 |
| --- | --- |
| `mysql` | 可带 `useUnicode=true&characterEncoding=utf8&useSSL=false`，例如 `jdbc:mysql://db.example:3306/my_database?useUnicode=true&characterEncoding=utf8&useSSL=false`。 |
| `postgresql` | 用 `currentSchema` 指定 schema，例如 `jdbc:postgresql://db.example:5432/my_database?currentSchema=public`。 |
| `oracle` | thin 写法，例如 `jdbc:oracle:thin:@db.example:1521:orcl`。 |
| `sqlserver` | 用 `databaseName` 选库，例如 `jdbc:sqlserver://db.example:1433;databaseName=my_database`。 |
| `db2` | 例如 `jdbc:db2://db.example:50000/my_database`。 |
| `gaussdb` | 协议头为 `jdbc:opengauss://`，例如 `jdbc:opengauss://db.example:5432/my_database`。 |
| `duckdb` | 地址是后端可访问的文件路径，例如 `jdbc:duckdb:/data/warehouse.duckdb`；仅需 `url`。 |
| `neo4j` | Bolt 地址加 `user`、`password`，例如 `bolt://db.example:7687`；查询走默认数据库。 |
| `elasticsearch` | HTTP 地址加可选 Basic 认证 `user`、`password`，例如 `http://host:9200`。 |
| `opensearch` | HTTP 地址加可选 Basic 认证 `user`、`password`，例如 `https://host:9200`。时间点（PIT）要求 OpenSearch 2.4+；对象主键值须唯一，且映射到可排序的 `keyword` 字段或 `.keyword` 子字段。 |
