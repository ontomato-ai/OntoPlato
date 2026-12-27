# 非 JDBC 引擎实现要点与契约测试

实现或维护非 JDBC 引擎适配器（Elasticsearch / OpenSearch、Neo4j、M3），编写 `AbstractDataAdapterTest` 共享契约测试，或运行单仓与独立插件工程的 Maven 编译/测试命令时阅读本参考。

## 1. 非 JDBC 引擎实现要点

- **Elasticsearch / OpenSearch**：共用适配器实现并通过 `EsDialect` 封装差异（PIT 开关路径、ID 键名、排序 tiebreaker）。深分页必须使用 PIT + `search_after`（绝不用受 `index.max_result_window` 限制的 `from`/`size`），按集群 URL + 方言缓存 `_shard_doc` 探测结果并在缺失时回退到 `keyword` 主键；Join 优先小侧 `terms` 下推，物化行数受 `ontomato.es.maxMaterialize`（默认 100000）限制并在 `finally` 中关闭 PIT；`testConnection()` 返回 `kind: "search"`。
- **Neo4j**：`openConnection()` 抛不支持；`testConnection()` 执行 `RETURN 1` 与 `CALL db.labels()` 并返回 `kind: "catalog"`。类映射为节点标签、关系映射为有向边；支持多类型 `-[:a|b]->`、通配 `["*"]` -> `-[]->`、`max_hops = -1` 上限 `10`；两步查询用 `WITH` 投影接 `RETURN` 聚合；物化受 `ontomato.neo4j.maxMaterialize` 限制。能力为 `FULL - JDBC_CONNECTION + RELATIONSHIP_EDGES`。
- **M3**：非 JDBC 时序/图引擎，`timeConditionsAsEpochMillis() = true`，能力为 `FULL - JDBC_CONNECTION - EDGE_CRUD`，测试中设置 `sourceRendersTimeseries() = true`。
- **Interface 能力边界**：M3、Elasticsearch、OpenSearch 当前不支持 Interface 读，provider 与 adapter 的 `supportsInterfaceReads()` 保持 `false`；Neo4j 使用图原生关系并启用该能力。

## 2. 共享契约测试（`AbstractDataAdapterTest`）

每个适配器至少包含两类测试：

1. **`<Engine>AdapterProviderTest`**：钉住 `type()`、`label()`、`requiresJoinFields()`、`connectionFields()`/`connectionFieldDefinitions()` 与 `connectionExamples()`，以及 SPI 服务文件可被 `ServiceLoader` 加载。
2. **`<Engine>AdapterTest extends AbstractDataAdapterTest`**：对真实引擎运行共享契约套件，外加协议/方言/规模边界专属测试。
3. **声明支持 Interface 读的适配器**：再增加 `<Engine>InterfaceDbTest`，复用 `InterfaceReadContract.fixture(...)`（图引擎用 `graphFixture(...)`）在真实引擎上覆盖源侧 union、排序分页、关系映射、聚合与分支权限；SQL 适配器另用 `SqlInterfaceCompileContract.verify(...)` 校验生成的 SQL。M3、Elasticsearch、OpenSearch 不要求此测试。
4. **支持显式物化和数据接入的 JDBC 适配器**：再增加 `<Engine>DataMaterializationContractTest`，调用 `JdbcDataMaterializationContract.verify(...)` 在隔离 schema/数据库中覆盖幂等建表、补可空列、批量 upsert/delete、`n:n` 中间表、显式改名/改类型及失败转换保留原数据。

夹具与钩子规则：

- `namespace()` 必须按测试实例唯一（例如 `"it_" + System.nanoTime() + "_"`）；直接复用 `PostgreAdapterTest` 的 `classDef()`、`testObjects()` 与 `graphSeed()` 期望行结构。
- **按绿灯逐步开启能力**：在对应测试组真实跑通前不得声明该 `DataAdapterCapability`；缺少 Docker 或外部测试 URL 时应跳过（Assumption），而非报错。
- **只读关系型适配器**：因为 `READ_QUERY` 组默认调用写入式 `seedGraph()`，只读适配器须在适配器外预置测试表并覆盖 `seedGraph()` 与 `dropGraph()`。
- **非 JDBC 适配器**：覆盖 `selectAll()` 与 `countRows()` 使用引擎原生读 API。

## 3. 编译与测试命令

在 OntoPlato 单仓根目录使用 `./mvnw`，**切勿对 `-am` 运行未过滤的 `test`**（否则会触发上游数据库/模型集成测试）：

```bash
# 1. 安装核心契约与测试支撑到本地 Maven 仓（开发外部插件前执行一次）
./mvnw -B -ntp -pl packages/data-engine-core,packages/data-adapter-test-support -am -DskipTests install

# 2. 编译 data-engine reactor（含内置适配器与 m3）
./mvnw -B -ntp -pl apps/data-engine -am -DskipTests package

# 3. 针对单个内置适配器运行指定测试类或方法
./mvnw -B -ntp -pl packages/data-adapters/postgresql -am test \
  -Dtest=PostgreAdapterTest -Dsurefire.failIfNoSpecifiedTests=false

# 4. 针对 m3 运行指定测试
./mvnw -B -ntp -pl packages/data-adapters/m3 -am test \
  -Dtest=M3AdapterTest -Dsurefire.failIfNoSpecifiedTests=false

# 5. 运行支持 Interface 读的 PostgreSQL 真实库契约测试
./mvnw -B -ntp -pl packages/data-adapters/postgresql -am test \
  -Dtest=PostgreInterfaceDbTest -Dsurefire.failIfNoSpecifiedTests=false

# 5b. 运行显式物化与批量数据接入契约（使用 Testcontainers 或外部测试库）
./mvnw -B -ntp -pl packages/data-adapters/postgresql,packages/data-adapters/mysql,packages/data-adapters/sqlserver,packages/data-adapters/duckdb -am test \
  -Dtest=PostgreDataMaterializationContractTest,MysqlDataMaterializationContractTest,DuckDBDataMaterializationContractTest,SqlServerDataMaterializationContractTest \
  -Dsurefire.failIfNoSpecifiedTests=false

# 6. 针对独立外部插件工程构建与测试（打包含 OntoPlato-Adapter-Api-Version 的插件 JAR）
mvn -B -ntp test -Dtest=FooAdapterTest
mvn -B -ntp package -DskipTests
```

第 1 步装进本地 Maven 仓的 POM 保留了 `${revision}` 占位符，独立外部插件工程解析依赖时会报 `io.ontomato:ontomato:pom:${revision}`。装好后按目标版本源码文档《身份插件开发与安装》（`docs/zh/identity-plugins/development-and-install.md`）“怎样构建一个身份插件”第 1 步的做法替换占位符；本步还装了 `data-adapter-test-support`，它的 POM 也要一并替换。插件 `pom.xml` 里引用的产品版本与第 1 步实际安装的 `<revision>` 保持一致。

常用外部测试引擎环境变量覆盖：`ONTOMATO_TEST_<ENGINE>_URL`、`_USER`、`_PASSWORD`（如 `PG`、`MYSQL`、`MSSQL`、`NEO4J`、`ES`，OpenSearch 附加 `ONTOMATO_TEST_ES_DIALECT=opensearch`）。删除或移动测试类后，执行 `rm -rf target` 避免残留旧 `.class`。
