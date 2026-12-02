---
name: ontoplato-adapter-builder
description: 按 OntoPlato 插件化架构开发、打包或修复数据适配器实现（Java SPI、接口版本声明、独立插件子目录、DSL 读写契约、向量属性与契约测试）。仅用于新增引擎类型或修复适配器实现；配置已支持的数据库连接不需要本技能。
compatibility: 需要 Java 21+、Maven、OntoPlato 源码工作区（或本地已安装的 io.ontomato:data-engine-core 与 io.ontomato:data-adapter-test-support 依赖）及可用的目标测试引擎。
---

# 适配器开发

本技能用于为 OntoPlato 开发或修复数据源适配器，使本体对象、关系与 DSL 读写契约在目标引擎上可靠运行。如果只是连接部署中已支持的数据库类型，直接通过数据适配器管理页面或配置接口登记连接，无需开发新适配器。

## 不可让步的规则

1. **绝不静默丢弃、忽略或截断任何 DSL 构造。** 要么忠实渲染，要么抛出带位置的 `DslContractViolationException`。漏掉条件的查询会返回看似正常的错误答案。
2. **规划器对适配器保持无感。** 不把适配器能力差异写进提示词；差异只在适配器内强制校验（抛异常）或通过测试能力声明体现。
3. **能编译不算完成。** 共享契约套件 `AbstractDataAdapterTest` 必须在真实引擎上跑通，并给出 Surefire 计数（`tests run / failures / errors / skipped`）及每条跳过的理由。
4. **交付独立插件子目录，不改产品仓模块清单。** 外部适配器打包为独立子目录 `<name>/`（内含插件 JAR 与所需 JDBC 驱动 JAR），部署到 `backend_data/adapters/<name>/`（容器内 `/deploy/adapters/<name>/`）并重启 `data-engine` 生效；不要修改产品仓 POM 或构建脚本，也不存在旧的独立 `backend_data/drivers/` 目录。
5. **只读适配器必须显式拒绝写操作。** 所有不支持的写方法统一抛 `UnsupportedDataAdapterOperationException`，绝不留返回成功的空实现。

## 1. 插件化架构、目录与边界

### 内置适配器与外部插件边界

OntoPlato 单仓内置开源通用适配器与 M3，全部与外部插件共用同一套标准 Java SPI 发现机制：

- **公开仓内置适配器**（`packages/data-adapters/`）：`postgresql`、`mysql`、`sqlserver`、`gaussdb`、`duckdb`、`neo4j`、`elasticsearch`（同时提供 `elasticsearch` 与 `opensearch`）、`mongodb`、`clickhouse`、`arangodb` 与 `m3`。
- **独立外部插件**（如官方公开插件仓 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) 中的达梦 DM、DB2、Oracle，或客户自定义数据源）：在产品仓之外独立维护与构建，交付插件子目录即可热插拔接入，不侵入产品仓。

### 独立插件工程与 Manifest 契约

外部插件应建成独立 Maven 工程（完整自包含契约、依赖版本、`DataAdapter` 必需/默认方法清单与 `DataAdapterPluginLoader` 签名见随包附带的 [插件契约与接口签名](references/plugin-contract.md)）。第三方插件建议使用供应商自有包名（例如 `com.example.adapter.<name>`），不必占用产品包名 `io.ontomato.dataengine.dataAdapter`，只要 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 写入对应实现类的全限定名即可：

```text
adapter-<name>/
├── pom.xml
└── src/
    ├── main/
    │   ├── java/<vendor-package>/
    │   │   ├── <Engine>Adapter.java
    │   │   └── <Engine>AdapterProvider.java
    │   └── resources/META-INF/services/
    │       └── io.ontomato.dataengine.dataAdapter.DataAdapterProvider
    └── test/java/<vendor-package>/
        ├── <Engine>AdapterTest.java
        └── <Engine>AdapterProviderTest.java
```

打包与依赖要点：

- **编译与测试依赖**：以 `<scope>provided</scope>` 依赖 `io.ontomato:data-engine-core`（运行期已提供 `com.alibaba.fastjson2:fastjson2:2.0.57` 与随 Spring Boot `3.5.0` 对齐的 `org.slf4j:slf4j-api`，编译期声明 `provided` 且绝不打入插件目录）；运行共享契约测试 `AbstractDataAdapterTest` 时，必须以 `<scope>test</scope>` 同时依赖 **`io.ontomato:data-adapter-test-support`**（该抽象基类不在 `data-engine-core` 中；若隔离环境暂未安装 `data-adapter-test-support`，可先按 [插件契约与接口签名](references/plugin-contract.md) 验证 SPI、Manifest 版本门控与 `DataAdapterPluginLoader`，并在交付说明中如实标注共享契约套件尚未运行）。
- **允许使用的产品类**：仅限 `DataAdapterProvider`、`DataAdapter`、`DataAdapterConnection`、`DataAdapterConnectionField`、`DataAdapterPluginApi`、`DslExecutionMode`、`DslRowLimit`、`DslGrammarValidator`、`SqlDslChecks`、`LikePattern`、`DslContractViolationException`、`UnsupportedDataAdapterOperationException`、`ConfigurationProblem`、`SandboxDataAdapter`、`SandboxTarget`、`SandboxCapability`、`JdbcSandboxArtifacts`、`KeyFieldGraphContract`、`OntologyRelation`、`DataRagConfig`、`BusinessConfig`、`VectorResourceDao`、`UserDataPermission`、`DslUtil`（`getPrimaryKey`、`parseVectorAttr`、`setConditionTimeColumnToCorrectFormat`），以及运行期已提供的 `com.alibaba.fastjson2.*`、`org.slf4j.*`。严禁依赖 `service.*`、`controller.*`、其他 `dao.*` 或 Spring 容器 Bean。
- **接口版本号 Manifest 头**：插件不绑定产品小版本，而是匹配 `io.ontomato.dataengine.dataAdapter.DataAdapterPluginApi.VERSION`（当前为 **`1`**）。在 `pom.xml` 中通过 `maven-jar-plugin` 写入 `META-INF/MANIFEST.MF`：

```xml
<plugin>
  <groupId>org.apache.maven.plugins</groupId>
  <artifactId>maven-jar-plugin</artifactId>
  <configuration>
    <archive>
      <manifestEntries>
        <OntoPlato-Adapter-Api-Version>1</OntoPlato-Adapter-Api-Version>
      </manifestEntries>
    </archive>
  </configuration>
</plugin>
```

### 运行期插件子目录与隔离加载

`data-engine` 启动时扫描工作目录下的 `adapters/`（部署路径 `backend_data/adapters/`，容器内 `/deploy/adapters/`，可通过环境变量 `ONTOMATO_ADAPTER_PLUGINS_DIR` 或系统属性 `-Dontomato.adapters.dir` 覆盖）：

```text
backend_data/adapters/
└── <name>/
    ├── ontoplato-adapter-<name>-api1.jar
    └── <vendor-jdbc-driver>.jar
```

- **同子目录共放驱动**：每个插件独占一个子目录，适配器插件 JAR、所需 JDBC 驱动 JAR 及私有第三方依赖一并放入同一子目录；不要重打包（shade）厂商签名的 JDBC 驱动，以免破坏签名。直接散落在 `adapters/` 根目录的 JAR 会被忽略并打告警日志。
- **先验版本再建独立类加载器**：`DataAdapterPluginLoader` 在加载任何字节码前先检查 Manifest 中的 `OntoPlato-Adapter-Api-Version`；通过后为该子目录创建独立 `URLClassLoader` 并自动触发同目录 `java.sql.Driver` 注册，适配器直接调用 `DriverManager.getConnection(...)` 即可连通且各插件驱动互不干扰。
- **故障隔离**：版本缺失/不匹配、加载异常或 `type()` 重名时仅跳过该插件并记录目录名、JAR 名与原因，不影响后端启动与其他适配器；运行期请求该数据源类型会返回明确的“适配器未安装或插件接口版本不匹配”提示。
- **安装 / 卸载**：放入或删除 `<name>/` 子目录后重启 `data-engine`。

## 2. Java SPI 提供者（`DataAdapterProvider`）与配置元数据

内置与外部适配器统一通过标准 Java SPI 注册：**严禁使用 Spring `@Component`**，也不要注入 Spring Bean；提供者必须具备 `public` 无参构造方法。

在 `src/main/resources/META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 中写入提供者全限定名（每行一个）：

```text
io.ontomato.dataengine.dataAdapter.FooAdapterProvider
```

```java
public class FooAdapterProvider implements DataAdapterProvider {
    @Override public String type() { return "foo"; }
    @Override public String label() { return "FooDB"; }
    @Override public boolean requiresJoinFields() { return true; }

    @Override public List<String> connectionFields() {
        return List.of("url", "user", "password");
    }

    @Override public Map<String, String> connectionExamples() {
        return Map.of("url", "jdbc:foo://db.example.com:5432/app", "user", "reader");
    }

    @Override public DataAdapter create(DataAdapterConnection connection,
            DataRagConfig config, Map<String, Object> jsonRule) {
        return new FooAdapter(connection, jsonRule);
    }
}
```

契约要点：

- `type()` 为持久化的稳定小写标识，发布后不可改名；多个 `type()` 可共用同一适配器实现（如 `elasticsearch` / `opensearch`）。
- `requiresJoinFields()`：关系依赖 `fromField`/`toField` 连接字段时返回 `true`（关系型、搜索引擎）；原生关系边引擎（如 Neo4j）返回 `false`。
- `connectionFields()` 与 `connectionFieldDefinitions()`：支持任意自定义字段键（不再局限于旧的四字段）。默认 `connectionFieldDefinitions()` 从 `connectionFields()` 与 `connectionExamples()` 派生 `DataAdapterConnectionField`，并通过 `DataAdapterConnectionField.isSecretName(name)` 自动识别密码/密钥字段做脱敏；需要自定义字段标签、必填标记或整行宽度（`fullWidth`）时覆盖 `connectionFieldDefinitions()`，绝不改前端面板分支代码。
- `connectionExamples()` 只放合法占位示例（遵循公开仓规范，使用 `*.example.com` 或 `192.0.2.x`，绝不含真实凭据或内网地址）。
- `create(...)` 必须透传真实 `jsonRule`，不得按连接缓存实例或用空规则替代。多数据源组合适配器才覆盖 `create(BusinessConfig, ...)`。

### 测试连接返回格式

管理端连接配置与测试面板完全由提供者元数据驱动（无需改前端代码）。`testConnection()`（JDBC 默认由 `DataAdapterConnectionTester` 实现；非 JDBC 自行覆盖）的返回体由 `dataAdapterTestResultSchema` 严格校验，必须二选一：

- **目录式数据源（JDBC、图引擎）**：`kind: "catalog"`，包含 `elapsedMs`、`databaseProduct`、`databaseVersion`、`driverName`、`driverVersion`、`catalog`、`schema`、`tables: [{name, type}]`。
- **搜索式数据源（Elasticsearch / OpenSearch）**：`kind: "search"`，包含 `elapsedMs`、`databaseProduct`、`databaseVersion`（可空）、`clusterName`（可空）、`indices: [...]`（不含 `driverName`/`catalog`/`schema`/`tables`）。

## 3. 读路径契约（DSL 执行与限制）

### 请求与响应信封

- `executeDsl(queryJson, sessionId, mode, generatedMqls)` 接收的 `queryJson` 是 DSL 文档的 JSON **数组**（取索引 `0`），核心结构在 `answer.steps` 下：
  - `objects[]` 含 `class`（读路径解析后的物理名）、`variable`（别名）、`idx`（供关系端点引用）、`conditions.properties`。
  - `relationship[]` 含 `from`/`to`（均为 `idx` 下标，不是类名）与 `type` 数组（首项为关系名，图引擎支持 `["*"]`）；省略 `relationship` 表示单对象查询。
  - 两步查询：`steps[0]` 负责过滤与投影，`steps[1]` 在步骤 0 的投影列上聚合/排序/分页（SQL 打包为子查询，Neo4j 用 `WITH` 衔接 `RETURN`，ES 物化后流式聚合）。
- **追加原生语句**：将生成的 SQL/Cypher/查询 JSON 追加到 `generatedMqls`。
- **响应格式**：JSON 数组 `[{ "answer": [...], "mqls": [...], "truncated"?: true, "rowLimit"?: 20000, "truncationHint"?: "..." }]`，序列化必须启用 `WriteMapNullValue` 保留空值列。
- **错误边界**：`executeDsl()` 遇错抛异常（`catch` 中必须先原样重抛 `DslContractViolationException`）；`query()` 捕获执行失败并在返回 map 中放入 `error` 而不抛异常，两者不得混并。

### 条件、投影与行上限

- **条件树**：支持 `and`/`or`/`not` 任意嵌套；操作符含 `=`、`!=`、`<`、`<=`、`>`、`>=`、`in`、`not_in`、`between`、`like`（读路径当值不含通配符时自动补 `%...%`；使用 `LikePattern` 处理转义）、`is_null`、`is_not_null`、`text`；不支持的构造或类型不匹配操作符必须抛出带 `Code` 与 `dslPath` 的 `DslContractViolationException`。
- **输出子句**：支持 `fields`（别名 `as`、聚合函数 `count`/`sum`/`avg`/`min`/`max`、`distinct`）、`group_by`（含 `having`）、`sort`、`limit`（`count`/`offset`）。
- **默认行上限（`DslRowLimit`）**：仅对终止步骤生效。未显式声明 `limit` 时按 `DslRowLimit.defaultRowLimit()`（默认 `20000`）以 `cap + 1` 探测；返回超过 `cap` 行时裁掉探测行并在响应中设置 `truncated: true`、`rowLimit` 与 `truncationHint`。显式 `limit` 不记为截断。
- **时间条件**：`timeConditionsAsEpochMillis()` 默认返回 `false`（按字面量透传并交由数据源原生比较）；仅当底层存储强制要求毫秒时间戳（如 M3）时覆盖为 `true` 并按需实现 `timeConditionZone()`。

## 4. 写路径、沙箱与向量属性契约

### `jsonRule` 与命名空间语义

- `jsonRule` 包含 `classDef`（`className` 为裸类名，`attrs[]` 含 `name`/`type`/`primaryKey`/`enable`）与 `relationship_rule`（`fromclass`/`toclass`，键字段引擎另含 `fromField`/`toField`）。读路径使用物理名，写路径必须按裸类名查 `classDef`。
- **命名空间是表/集合名前缀，不是数据库 Schema**：关系型、搜索型与图引擎中 `createNamespace` 通常为空操作；`truncateNamespace` / `dropNamespace` 仅枚举当前 schema 下以该前缀（小写比对）开头的表并清空或删除（注意 MySQL/SQL Server 的 `information_schema` 列标签大写 `TABLE_NAME`，须显式别名小写 `table_name`）。
- **类型映射**：按引擎方言准确映射 `varchar`、`text`、`int`、`long`、`double`、`date`、`timestamp`、`vector`（关系型引擎中 `vector` 一律存为文本列，如 PostgreSQL `text`、MySQL `longtext`、SQL Server `nvarchar(max)`、DuckDB `varchar`）。
- **对象与边 CRUD**：
  - `createClass` 跳过 `enable == false` 与不支持类型。
  - `insertObjects` 仅写已启用且受支持字段，强制校验主键非空并正确转义字符串单引号与日期/时间戳格式（`yyyy-MM-dd` / `yyyy-MM-dd HH:mm:ss`）。
  - `updateObjects` 拒绝修改主键或未知字段；`deleteObjects` 无条件时清空该类。
  - `createEdge` / `deleteEdge`：键字段引擎更新 `fromField` 侧外键；图引擎创建/删除真实边。
- **沙箱写动作（可选）**：支持 Action 沙箱试跑的适配器实现 `forSandbox(SandboxTarget)`、`supportsSandbox()`、`sandboxClassName`、`sandboxObjectId`；关系需要独立物理载体（如默认 `n:n` 中间表或 ArangoDB 原生边集合）时覆盖 `requiresSandboxEdgeResource`、`sandboxEdgeArtifact` 与 `dropRecordedResource`。

### 向量属性契约（含 `name` 字段）

- 向量属性在数据源文本列中存为 JSON 数组字符串：
  ```json
  [{"path": "...", "text": "...", "name": "original-filename.pdf"}]
  ```
  其中 `name` 保存原始文件名（无原始文件名时省略）。
- 适配器**不提供** `appendVector`/`updateVector`/`deleteVector` 方法（由服务层通过普通 `updateObjects`/`deleteObjects` 与向量库协调）。适配器只需实现 `queryVectorAttr(classDef, attrName, objectId)`：
  - 使用 `DslUtil.parseVectorAttr(value)` 解析为 `JSONArray`（列值为空或空白时返回空数组）；
  - 当目标 `objectId` 对应的对象不存在时，必须抛出 `IllegalArgumentException`。

## 5. 非 JDBC 引擎实现要点

- **Elasticsearch / OpenSearch**：共用适配器实现并通过 `EsDialect` 封装差异（PIT 开关路径、ID 键名、排序 tiebreaker）。深分页必须使用 PIT + `search_after`（绝不用受 `index.max_result_window` 限制的 `from`/`size`），按集群 URL + 方言缓存 `_shard_doc` 探测结果并在缺失时回退到 `keyword` 主键；Join 优先小侧 `terms` 下推，物化行数受 `ontomato.es.maxMaterialize`（默认 100000）限制并在 `finally` 中关闭 PIT；`testConnection()` 返回 `kind: "search"`。
- **Neo4j**：`openConnection()` 抛不支持；`testConnection()` 执行 `RETURN 1` 与 `CALL db.labels()` 并返回 `kind: "catalog"`。类映射为节点标签、关系映射为有向边；支持多类型 `-[:a|b]->`、通配 `["*"]` -> `-[]->`、`max_hops = -1` 上限 `10`；两步查询用 `WITH` 投影接 `RETURN` 聚合；物化受 `ontomato.neo4j.maxMaterialize` 限制。能力为 `FULL - JDBC_CONNECTION + RELATIONSHIP_EDGES`。
- **M3**：非 JDBC 时序/图引擎，`timeConditionsAsEpochMillis() = true`，能力为 `FULL - JDBC_CONNECTION - EDGE_CRUD`，测试中设置 `sourceRendersTimeseries() = true`。

## 6. 契约测试套件与编译命令

### 共享契约测试（`AbstractDataAdapterTest`）

每个适配器至少包含两类测试：
1. **`<Engine>AdapterProviderTest`**：钉住 `type()`、`label()`、`requiresJoinFields()`、`connectionFields()`/`connectionFieldDefinitions()` 与 `connectionExamples()`，以及 SPI 服务文件可被 `ServiceLoader` 加载。
2. **`<Engine>AdapterTest extends AbstractDataAdapterTest`**：对真实引擎运行共享契约套件，外加协议/方言/规模边界专属测试。

夹具与钩子规则：
- `namespace()` 必须按测试实例唯一（例如 `"it_" + System.nanoTime() + "_"`）；直接复用 `PostgreAdapterTest` 的 `classDef()`、`testObjects()` 与 `graphSeed()` 期望行结构。
- **按绿灯逐步开启能力**：在对应测试组真实跑通前不得声明该 `DataAdapterCapability`；缺少 Docker 或外部测试 URL 时应跳过（Assumption），而非报错。
- **只读关系型适配器**：因为 `READ_QUERY` 组默认调用写入式 `seedGraph()`，只读适配器须在适配器外预置测试表并覆盖 `seedGraph()` 与 `dropGraph()`。
- **非 JDBC 适配器**：覆盖 `selectAll()` 与 `countRows()` 使用引擎原生读 API。

### OntoPlato 单仓编译与测试命令

在单仓根目录使用 `./mvnw`，**切勿对 `-am` 运行未过滤的 `test`**（否则会触发上游数据库/模型集成测试）：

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

# 5. 针对独立外部插件工程构建与测试（打包含 OntoPlato-Adapter-Api-Version 的插件 JAR）
mvn -B -ntp test -Dtest=FooAdapterTest
mvn -B -ntp package -DskipTests
```

常用外部测试引擎环境变量覆盖：`ONTOMATO_TEST_<ENGINE>_URL`、`_USER`、`_PASSWORD`（如 `PG`、`MYSQL`、`MSSQL`、`NEO4J`、`ES`，OpenSearch 附加 `ONTOMATO_TEST_ES_DIALECT=opensearch`）。删除或移动测试类后，执行 `rm -rf target` 避免残留旧 `.class`。

## 7. 交付前评审门禁

提交或交付适配器插件前，逐项核对：

- [ ] **SPI 与清单完整**：存在 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` 且无 Spring `@Component`；JAR 的 `META-INF/MANIFEST.MF` 含 `OntoPlato-Adapter-Api-Version: 1`。
- [ ] **插件目录规范**：交付独立子目录 `<name>/`（插件 JAR + 未重打包的 JDBC 驱动 JAR），未将 `data-engine-core` / `fastjson2` / `slf4j` 打入目录，未修改产品仓 POM。
- [ ] **无静默降级**：所有不支持的 DSL 构造、操作符与只读写操作均显式抛 `DslContractViolationException` 或 `UnsupportedDataAdapterOperationException`。
- [ ] **关键边界覆盖**：`DslRowLimit` `cap+1` 截断探测、向量属性 `queryVectorAttr`（含 `name` 字段解析与对象不存在抛异常）、`testConnection()` 严格匹配 `catalog` / `search` 结构。
- [ ] **真实引擎验证留痕**：附上测试引擎版本、Surefire XML 统计（`run / failures / errors / skipped` 及跳过原因），并在本地测试结束后清理临时命名空间与容器。
- [ ] **公开仓卫生**：无真实凭据、内网 IP/域名或客户专有标识进入代码、示例或测试。
