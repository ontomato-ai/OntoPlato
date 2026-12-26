# 数据适配器插件契约与接口签名

本参考随 `ontoplato-adapter-builder` 技能包一并分发，让开发者在无产品源码仓的隔离环境中也能掌握插件目录规范、编译依赖版本、`DataAdapterProvider` / `DataAdapter` 完整接口签名与 `DataAdapterPluginLoader` 校验用法。

## 1. 目录结构、SPI 发现与 Manifest 版本门控

`data-engine` 启动时扫描工作目录下的 `adapters/`（部署目录 `backend_data/adapters/`，容器内挂载 `/deploy/adapters/`；可通过环境变量 `ONTOMATO_ADAPTER_PLUGINS_DIR` 或 JVM 系统属性 `ontomato.adapters.dir` 覆盖，系统属性优先）：

```text
backend_data/adapters/
└── <plugin-name>/
    ├── ontoplato-adapter-<plugin-name>-api1.jar
    └── <vendor-jdbc-driver>.jar
```

外部插件推荐的 Maven 工程结构：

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

- 每个插件独占一个一级子目录；直接散落在 `adapters/` 根目录下的 JAR 会被忽略并记录告警日志。
- 厂商签名的 JDBC 驱动保持独立 JAR 放在同一子目录内，禁止重打包（shade）进适配器 JAR。
- 发现机制采用标准 Java SPI：在插件 JAR 中提供 `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider`，写入实现类全限定名（每行一个，须提供无参构造方法，不使用 Spring `@Component`）。
- 第三方插件推荐使用供应商自有包名（如 `com.example.adapter.<name>`），不必占用 `io.ontomato.dataengine.dataAdapter`。
- 插件 JAR 必须在 `META-INF/MANIFEST.MF` 声明接口版本号（单源常量为 `DataAdapterPluginApi.VERSION`，当前为 `1`），在 `pom.xml` 中通过 `maven-jar-plugin` 写入：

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

- 启动时先在**不加载任何类字节码的前提下**检查 Manifest 版本号：版本一致才创建独立 `URLClassLoader` 并自动注册同目录 `java.sql.Driver`；版本缺失、非整数、与期望版本不匹配或 `type()` 冲突时，仅跳过该插件目录并记录明确原因，后端照常启动。放入或删除 `<name>/` 子目录后重启 `data-engine` 即完成安装或卸载。

## 2. 编译与测试依赖版本参考

外部插件应以 `<scope>provided</scope>` 声明运行期由 `data-engine` 提供的依赖，**切勿**将产品 JAR、`fastjson2` 或 `slf4j` 打入插件目录。实际版本以目标 OntoPlato 版本的根 `pom.xml` 与本地安装的 `io.ontomato:data-engine-core` POM 为准（下表为当前参考基线）：

| 依赖 | 对齐基准（以目标 `pom.xml` 为准） | Scope | 用途 |
| --- | --- | --- | --- |
| `io.ontomato:data-engine-core` | 与目标 OntoPlato 版本一致 | `provided` | `DataAdapter`、`DataAdapterProvider`、`DataAdapterPluginLoader` 等公开契约 |
| `com.alibaba.fastjson2:fastjson2` | 与根 `pom.xml` 对齐（当前 `2.0.57`） | `provided` | `JSONObject` / `JSONArray` 接口参数与返回值 |
| `org.slf4j:slf4j-api` | 与根 `pom.xml` 的 Spring Boot BOM 对齐 | `provided` | 日志接口 |
| `io.ontomato:data-adapter-test-support` | 与目标 OntoPlato 版本一致 | `test` | 共享契约测试基类 `AbstractDataAdapterTest`、`JdbcDataMaterializationContract` 与 `DataAdapterCapability` |

允许使用的产品公开契约类（严禁依赖 `service.*`、`controller.*`、其他 `dao.*`、产品私有模块或 Spring Bean）：

- **核心扩展点**：`DataAdapterProvider`、`DataAdapter`、`DataAdapterConnection`、`DataAdapterConnectionField`、`DataAdapterPluginApi`、`DataAdapterPluginLoader`
- **DSL 与校验辅助**：`DslExecutionMode`、`DslRowLimit`、`DslGrammarValidator`、`SqlDslChecks`、`SqlInterfaceReadCompiler`、`LikePattern`、`DslContractViolationException`、`UnsupportedDataAdapterOperationException`（构造方法 `new UnsupportedDataAdapterOperationException(String adapterType, String operation)`）、`ConfigurationProblem`
- **Interface 共享测试**：`InterfaceReadContract`、`SqlInterfaceCompileContract`（均位于 `data-adapter-test-support`）
- **写动作与沙箱（可选）**：`SandboxDataAdapter`、`SandboxTarget`、`SandboxCapability`、`JdbcSandboxArtifacts`、`KeyFieldGraphContract`、`OntologyRelation`
- **显式物化与数据接入（可选）**：`JdbcDataAdapter`、`JdbcDataAdapterSupport`、`SchemaMaterializationResult`、`SchemaMigration`、`DataBatchResult`、`DataRelationEdge`
- **签名参数与工具**：`io.ontomato.dataengine.config.DataRagConfig`、`io.ontomato.dataengine.config.BusinessConfig`、`io.ontomato.dataengine.dao.VectorResourceDao`、`UserDataPermission`、`DslUtil`（`getPrimaryKey`、`parseVectorAttr`、`setConditionTimeColumnToCorrectFormat`）

## 3. `DataAdapterProvider` 接口签名

```java
public interface DataAdapterProvider {
    // 必须实现
    String type();                                     // 保存与 API 类型名，如 "postgresql"
    String label();                                    // 展示名，如 "PostgreSQL"
    boolean requiresJoinFields();                      // 关系是否需要 fromField/toField
    List<String> connectionFields();                   // 连接配置字段名列表
    Map<String, String> connectionExamples();          // 字段示例值提示
    DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig, Map<String, Object> jsonRule);

    // 可选覆写（带默认实现）
    default boolean supportsInterfaceReads();         // 默认 false；完整支持源侧 Interface 读后再返回 true
    default List<DataAdapterConnectionField> connectionFieldDefinitions();
    default DataAdapter create(BusinessConfig businessConfig, DataRagConfig dataRagConfig, Map<String, Object> jsonRule);
}
```

## 4. `DataAdapter` 必需方法与默认方法清单

实现 `io.ontomato.dataengine.dataAdapter.DataAdapter` 时，区分**必须实现的抽象方法**与**按需覆写的 `default` 方法**（只读适配器对不支持的写方法统一抛 `UnsupportedDataAdapterOperationException`）：

### 必须实现的抽象方法

| 分类 | 方法签名 | 说明 |
| --- | --- | --- |
| 连接 | `Connection openConnection() throws SQLException` | JDBC 适配器打开连接；非 JDBC 适配器抛 `UnsupportedDataAdapterOperationException` |
| 核心读 | `String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) throws Exception` | 渲染并执行 DSL 查询，记录生成语句到 `generatedMqls`，不支持的构造抛 `DslContractViolationException` |
| 样例与命名校验 | `String getSampleDataFileName(String sampleDataDirName, String className)` | 返回样例数据文件名 |
| 样例与命名校验 | `String querySampleDataByClassName(String className, List<String> attrs)` | 读取单类样例数据 |
| 样例与命名校验 | `void validatePrimaryKeyName(String attrName) throws Exception` | 校验主键字段名合法性 |
| 命名空间与 DDL | `void createNamespace(String namespace)` / `truncateNamespace(String namespace)` / `dropNamespace(String namespace)` | 只读适配器抛 `UnsupportedDataAdapterOperationException` |
| 命名空间与 DDL | `void createClass(String namespace, Map<String, Object> classDef)` / `createEdgeType(String namespace, String edgeName)` | 同上 |
| 数据写 | `void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception` | 同上 |
| 数据写 | `void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where) throws Exception` | 同上 |
| 数据写 | `void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception` | 同上 |
| 边写 | `void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId, String targetClassName, String targetObjId) throws Exception` / `deleteEdge(...)` | 同上 |
| 沙箱查询与向量 | `Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig) throws Exception` | 沙箱上下文下的 DSL 查询 |
| 沙箱查询与向量 | `JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception` | 读取对象向量属性（含 `name` 解析；对象不存在抛 `IllegalArgumentException`） |
| 沙箱标识 | `String sandboxClassName(String namespace, String className)` / `String sandboxObjectId(String namespace, String objectId)` | 生成沙箱内物理类名与对象 ID |

### 可按需覆写的默认方法（`default`）

| 方法签名 | 默认行为 |
| --- | --- |
| `default JSONObject testConnection() throws Exception` | 调用 `DataAdapterConnectionTester` 探活并返回标准 `catalog` 结构（非 JDBC 须覆写为 `catalog` 或 `search` 结构） |
| `default boolean timeConditionsAsEpochMillis()` / `default TimeZone timeConditionZone()` | 默认 `false` / `null` |
| `default boolean handlesTextCondition()` | 默认 `false`（引擎在调用 `executeDsl` 前校验 `conditions.text` 并改写为已解析字段上的 `like` 组合；引擎自处理全文条件时覆写为 `true`） |
| `default boolean supportsTimeseriesCondition()` | 默认 `false`（引擎在调用 `executeDsl` 前以 `UNSUPPORTED_CONSTRUCT` 拒绝 `conditions.timeseries`；支持时序条件时覆写为 `true`） |
| `default Optional<ClassNameRejection> rejectClassName(String className)` | 新建对象类名的唯一判定：不是普通标识符（`[A-Za-z_][A-Za-z0-9_]*`）就返回 `ClassNameRejection.IDENTIFIER`。只有类名写法不同的数据源才覆写（M3 覆写为 `/命名空间/类名`）；拒绝原因是语言包键加 `%s` 取值，文案要写明这个数据源要的格式 |
| `default boolean supportsInterfaceReads()` | 默认 `false`；完整实现源侧 Interface 展开、关系映射、身份字段和分支权限后覆写为 `true`，且与 provider 的同名方法保持一致 |
| `default boolean supportsSandbox()` / `default boolean supportsWriteActions()` | 默认 `false`（`supportsWriteActions()` 委托给 `supportsSandbox()`） |
| `default boolean supportsSandbox(List<String> classes)` | 委托给 `supportsSandbox()` |
| `default SandboxCapability probeSandboxPermission(String deployTag)` | 支持沙箱时经 `JdbcSandboxArtifacts.probe(...)` 探测，否则返回 `SandboxCapability.unsupported()` |
| `default List<JSONObject> listSandboxArtifacts(String deploymentPrefix)` | 支持沙箱时经 `JdbcSandboxArtifacts.list(...)` 枚举，否则返回空列表 |
| `default DataAdapter forSandbox(SandboxTarget target)` | 默认抛 `UnsupportedOperationException` |
| `default Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig, UserDataPermission userDataPermission) throws Exception` | 默认抛 `UnsupportedOperationException`（支持带权限沙箱查询时覆写） |
| `default List<ConfigurationProblem> validateOntoMap(Map<String, Object> jsonRule)` | 返回空列表（需要校验方言/路由限制时覆写） |
| `default SchemaMaterializationResult materialize(Map<String, Object> jsonRule, List<String> classNames, List<String> relationshipNames)` | 默认抛 `UnsupportedDataAdapterOperationException`；JDBC 适配器继承 `JdbcDataAdapter` 即复用只增不删的共享实现 |
| `default SchemaMigration.Result migrate(Map<String, Object> jsonRule, List<SchemaMigration.Operation> operations)` | 默认拒绝；显式改名/改类型由 JDBC 共享底座在事务中执行 |
| `default DataBatchResult batchUpsertObjects(...)` / `batchDeleteObjects(...)` / `batchUpsertRelations(...)` / `batchDeleteRelations(...)` | 默认拒绝；共享底座按声明主键/关系做参数绑定、幂等 upsert 与批量删除 |
| `default String sandboxVectorTable(...)` / `sandboxObjectId(namespace, className, objectId)` / `createRecordedClass(...)` / `validateSandboxClasses(...)` / `createRecordedNamespaces(...)` / `sandboxClassArtifact(...)` / `supportsSandboxRelationship(...)` / `requiresSandboxEdgeResource(...)` / `sandboxEdgeArtifact(...)` / `dropRecordedResource(...)` / `createNamespace(namespace, classes)` / `dropNamespace(namespace, classes)` | 沙箱写动作扩展钩子，只读适配器保持默认即可 |

## 5. `DataAdapterPluginLoader` 测试验证签名

在独立插件工程的单元测试中，直接调用 `DataAdapterPluginLoader` 验证真实目录打包、SPI 加载与错版本拒绝行为：

```java
package io.ontomato.dataengine.dataAdapter;

public final class DataAdapterPluginLoader {
    public record SkippedPlugin(
        String pluginDir,
        String jarName,
        String declaredApiVersion,
        int expectedApiVersion,
        String reason
    ) {}

    public record LoadResult(
        List<DataAdapterProvider> providers,
        List<SkippedPlugin> skipped,
        List<URLClassLoader> classLoaders
    ) implements Closeable {
        public static LoadResult empty();
        @Override public void close();
    }

    public static Path resolvePluginsDir();
    public static LoadResult load(
        Path pluginsDir,
        Set<String> alreadyInstalledTypes,
        ClassLoader parentClassLoader
    );
}
```

典型验证要点：
1. 将打包出的插件 JAR（含 `OntoPlato-Adapter-Api-Version: 1` 与 `META-INF/services/...DataAdapterProvider`）和 JDBC 驱动 JAR 放入临时目录 `<tmp>/<name>/`，调用 `try (var result = DataAdapterPluginLoader.load(tmp, Set.of(), getClass().getClassLoader()))` 验证 `result.providers()` 加载到目标 `type()` 且 `result.skipped()` 为空。
2. 构造一个 Manifest 头改为 `OntoPlato-Adapter-Api-Version: 999` 的测试 JAR 放入独立子目录，再次调用 `load(...)`，验证 `result.providers()` 不包含它、`result.skipped()` 含 1 条记录且 `declaredApiVersion == "999"`、`expectedApiVersion == DataAdapterPluginApi.VERSION`、`reason` 清晰说明版本不兼容。
3. **同模块类路径隔离提示**：在插件自身 Maven 模块内运行 `DataAdapterPluginLoader` 测试时，Surefire 默认会把 `target/classes` 放进测试父类路径，导致 `DataAdapterProvider` 实现被父类加载器优先加载并被加载器以“未由插件目录定义”拒绝。在 `maven-surefire-plugin` 中配置 `<classesDirectory>${project.build.directory}/surefire-empty-classes</classesDirectory>`（并在 `test` 阶段前先执行 `package` 产出插件 JAR），即可真实模拟外部插件目录隔离加载。
