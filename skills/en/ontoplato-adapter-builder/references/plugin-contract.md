# Data Adapter Plugin Contract and Interface Signatures

This reference is bundled inside `ontoplato-adapter-builder` so developers working in an isolated workspace without a full product source checkout still have the complete plugin directory contract, dependency versions, `DataAdapterProvider` / `DataAdapter` interface signatures, and `DataAdapterPluginLoader` test API.

## 1. Directory Layout, SPI Discovery, and Manifest Version Gating

On startup, `data-engine` scans `adapters/` under its working directory (host path `backend_data/adapters/`, container mount `/deploy/adapters/`; overridable via environment variable `ONTOMATO_ADAPTER_PLUGINS_DIR` or JVM system property `ontomato.adapters.dir`, with the system property taking precedence):

```text
backend_data/adapters/
└── <plugin-name>/
    ├── ontoplato-adapter-<plugin-name>-api1.jar
    └── <vendor-jdbc-driver>.jar
```

Recommended standalone Maven project layout for an external plugin:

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

- Each plugin owns one immediate subdirectory; JARs dropped directly under `adapters/` are ignored with a warning log.
- Keep vendor-signed JDBC drivers as separate JARs in the same plugin subdirectory—never shade them into the adapter JAR.
- Discovery uses standard Java SPI: include `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` containing the provider FQCN (one per line, public no-arg constructor, no Spring `@Component`).
- Third-party plugins should use their own vendor package (e.g. `com.example.adapter.<name>`) rather than occupying `io.ontomato.dataengine.dataAdapter`.
- Every plugin JAR must declare the adapter API version header in `META-INF/MANIFEST.MF` (single source of truth: `DataAdapterPluginApi.VERSION`, currently `1`) via `maven-jar-plugin` in `pom.xml`:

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

- Before loading any bytecode, the loader inspects the JAR manifest: only matching versions receive an isolated `URLClassLoader` (auto-registering `java.sql.Driver` inside that subdirectory). Missing, malformed, incompatible versions or duplicate `type()` values are skipped safely with an explicit reason without breaking startup. Add or remove the `<name>/` subdirectory and restart `data-engine` to install or uninstall.

## 2. Compile and Test Dependency Versions

Declare runtime-supplied dependencies with `<scope>provided</scope>` and **never** bundle product JARs, `fastjson2`, or `slf4j` into the plugin directory. Take exact versions from the target OntoPlato root `pom.xml` and locally installed `io.ontomato:data-engine-core` POM (current reference baseline below):

| Dependency | Alignment (governed by target `pom.xml`) | Scope | Purpose |
| --- | --- | --- | --- |
| `io.ontomato:data-engine-core` | Match target OntoPlato version | `provided` | Public contracts (`DataAdapter`, `DataAdapterProvider`, `DataAdapterPluginLoader`, etc.) |
| `com.alibaba.fastjson2:fastjson2` | Aligned with root `pom.xml` (currently `2.0.57`) | `provided` | `JSONObject` / `JSONArray` method parameters and return values |
| `org.slf4j:slf4j-api` | Aligned with root `pom.xml` Spring Boot BOM | `provided` | Logging API |
| `io.ontomato:data-adapter-test-support` | Match target OntoPlato version | `test` | Shared contract suite `AbstractDataAdapterTest`, `JdbcDataMaterializationContract`, and `DataAdapterCapability` |

Allowed product contract classes (never depend on `service.*`, `controller.*`, other `dao.*`, private product modules, or Spring Beans):

- **Core extension points**: `DataAdapterProvider`, `DataAdapter`, `DataAdapterConnection`, `DataAdapterConnectionField`, `DataAdapterPluginApi`, `DataAdapterPluginLoader`
- **DSL & validation helpers**: `DslExecutionMode`, `DslRowLimit`, `DslGrammarValidator`, `SqlDslChecks`, `SqlInterfaceReadCompiler`, `LikePattern`, `DslContractViolationException`, `UnsupportedDataAdapterOperationException` (constructor `new UnsupportedDataAdapterOperationException(String adapterType, String operation)`), `ConfigurationProblem`
- **Shared Interface tests**: `InterfaceReadContract`, `SqlInterfaceCompileContract` (both in `data-adapter-test-support`)
- **Write actions & sandbox (optional)**: `SandboxDataAdapter`, `SandboxTarget`, `SandboxCapability`, `JdbcSandboxArtifacts`, `KeyFieldGraphContract`, `OntologyRelation`
- **Explicit materialization & data ingestion (optional)**: `JdbcDataAdapter`, `JdbcDataAdapterSupport`, `SchemaMaterializationResult`, `SchemaMigration`, `DataBatchResult`, `DataRelationEdge`
- **Signature parameters & utilities**: `io.ontomato.dataengine.config.DataRagConfig`, `io.ontomato.dataengine.config.BusinessConfig`, `io.ontomato.dataengine.dao.VectorResourceDao`, `UserDataPermission`, `DslUtil` (`getPrimaryKey`, `parseVectorAttr`, `setConditionTimeColumnToCorrectFormat`)

## 3. `DataAdapterProvider` Interface Signatures

```java
public interface DataAdapterProvider {
    // Required abstract methods
    String type();                                     // Saved and API type key, e.g. "postgresql"
    String label();                                    // Display name, e.g. "PostgreSQL"
    boolean requiresJoinFields();                      // Whether relationships need fromField/toField
    List<String> connectionFields();                   // Connection configuration field names
    Map<String, String> connectionExamples();          // Example hint per field
    DataAdapter create(DataAdapterConnection connection, DataRagConfig dataRagConfig, Map<String, Object> jsonRule);

    // Optional overrides (with defaults)
    default boolean supportsInterfaceReads();         // false by default; return true only after complete source-local Interface reads
    default List<DataAdapterConnectionField> connectionFieldDefinitions();
    default DataAdapter create(BusinessConfig businessConfig, DataRagConfig dataRagConfig, Map<String, Object> jsonRule);
}
```

## 4. `DataAdapter` Required vs. Default Methods

When implementing `io.ontomato.dataengine.dataAdapter.DataAdapter`, distinguish **required abstract methods** from **optional `default` methods** (read-only adapters must throw `UnsupportedDataAdapterOperationException` on every unsupported write method):

### Required Abstract Methods

| Area | Method Signature | Notes |
| --- | --- | --- |
| Connection | `Connection openConnection() throws SQLException` | Open JDBC connection; non-JDBC adapters throw `UnsupportedDataAdapterOperationException` |
| Core read | `String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) throws Exception` | Render and execute DSL, append generated statement(s) to `generatedMqls`, throw `DslContractViolationException` for unsupported constructs |
| Sample & validation | `String getSampleDataFileName(String sampleDataDirName, String className)` | Return sample data filename |
| Sample & validation | `String querySampleDataByClassName(String className, List<String> attrs)` | Read sample rows for one class |
| Sample & validation | `void validatePrimaryKeyName(String attrName) throws Exception` | Validate primary key column identifier |
| Namespace & DDL | `void createNamespace(String namespace)` / `truncateNamespace(String namespace)` / `dropNamespace(String namespace)` | Throw `UnsupportedDataAdapterOperationException` on read-only adapters |
| Namespace & DDL | `void createClass(String namespace, Map<String, Object> classDef)` / `createEdgeType(String namespace, String edgeName)` | Same as above |
| Data writes | `void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception` | Same as above |
| Data writes | `void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where) throws Exception` | Same as above |
| Data writes | `void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception` | Same as above |
| Edge writes | `void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId, String targetClassName, String targetObjId) throws Exception` / `deleteEdge(...)` | Same as above |
| Sandbox & vectors | `Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig) throws Exception` | Execute DSL in sandbox context |
| Sandbox & vectors | `JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception` | Read vector attribute (including `name` parsing; throw `IllegalArgumentException` if object is missing) |
| Sandbox identity | `String sandboxClassName(String namespace, String className)` / `String sandboxObjectId(String namespace, String objectId)` | Map physical sandbox class name and object ID |

### Optional Default Methods (`default`)

| Method Signature | Default Behavior |
| --- | --- |
| `default JSONObject testConnection() throws Exception` | Runs `DataAdapterConnectionTester` and returns a standard `catalog` structure (non-JDBC must override with `catalog` or `search` shape) |
| `default boolean timeConditionsAsEpochMillis()` / `default TimeZone timeConditionZone()` | Defaults to `false` / `null` |
| `default boolean handlesTextCondition()` | Defaults to `false` (the engine validates `conditions.text` and rewrites it into an `or` of `like` conditions over resolved fields before `executeDsl`; override to `true` when evaluated natively) |
| `default boolean supportsTimeseriesCondition()` | Defaults to `false` (the engine rejects `conditions.timeseries` with `UNSUPPORTED_CONSTRUCT` before `executeDsl`; override to `true` when timeseries conditions are supported) |
| `default Optional<ClassNameRejection> rejectClassName(String className)` | The only check on a new object class name: refuses anything but a plain identifier (`[A-Za-z_][A-Za-z0-9_]*`) with `ClassNameRejection.IDENTIFIER`. Override only when the source names classes another way (M3 overrides it for `/namespace/name`); the rejection carries a language-pack key and its `%s` values, and the message must say which form the source expects |
| `default boolean supportsInterfaceReads()` | Defaults to `false`; override to `true` only after implementing source-side Interface expansion, relationship mapping, identity fields, and branch permissions, and keep it consistent with the provider method |
| `default boolean supportsSandbox()` / `default boolean supportsWriteActions()` | Defaults to `false` (`supportsWriteActions()` delegates to `supportsSandbox()`) |
| `default boolean supportsSandbox(List<String> classes)` | Delegates to `supportsSandbox()` |
| `default SandboxCapability probeSandboxPermission(String deployTag)` | Probes via `JdbcSandboxArtifacts.probe(...)` when sandbox is supported, else `SandboxCapability.unsupported()` |
| `default List<JSONObject> listSandboxArtifacts(String deploymentPrefix)` | Lists via `JdbcSandboxArtifacts.list(...)` when sandbox is supported, else empty list |
| `default DataAdapter forSandbox(SandboxTarget target)` | Throws `UnsupportedOperationException` |
| `default Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig, UserDataPermission userDataPermission) throws Exception` | Throws `UnsupportedOperationException` (override when supporting permission-scoped sandbox queries) |
| `default List<ConfigurationProblem> validateOntoMap(Map<String, Object> jsonRule)` | Returns empty list (override to validate dialect/routing constraints) |
| `default SchemaMaterializationResult materialize(Map<String, Object> jsonRule, List<String> classNames, List<String> relationshipNames)` | Throws `UnsupportedDataAdapterOperationException` by default; extending `JdbcDataAdapter` reuses the additive shared implementation |
| `default SchemaMigration.Result migrate(Map<String, Object> jsonRule, List<SchemaMigration.Operation> operations)` | Refuses by default; explicit renames/type changes run transactionally in the shared JDBC base |
| `default DataBatchResult batchUpsertObjects(...)` / `batchDeleteObjects(...)` / `batchUpsertRelations(...)` / `batchDeleteRelations(...)` | Refuse by default; the shared base binds parameters by declared primary/relationship keys for idempotent upsert and batch delete |
| `default String sandboxVectorTable(...)` / `sandboxObjectId(namespace, className, objectId)` / `createRecordedClass(...)` / `validateSandboxClasses(...)` / `createRecordedNamespaces(...)` / `sandboxClassArtifact(...)` / `supportsSandboxRelationship(...)` / `requiresSandboxEdgeResource(...)` / `sandboxEdgeArtifact(...)` / `dropRecordedResource(...)` / `createNamespace(namespace, classes)` / `dropNamespace(namespace, classes)` | Sandbox write-action hooks; read-only adapters can inherit defaults |

## 5. `DataAdapterPluginLoader` Verification Signatures

In a standalone plugin's unit tests, call `DataAdapterPluginLoader` directly to verify plugin directory packaging, SPI loading, and manifest version rejection:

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

Recommended loader assertions:
1. Place the packaged plugin JAR (with `OntoPlato-Adapter-Api-Version: 1` and `META-INF/services/...DataAdapterProvider`) plus its JDBC driver JAR into a temp subdirectory `<tmp>/<name>/`, invoke `try (var result = DataAdapterPluginLoader.load(tmp, Set.of(), getClass().getClassLoader()))`, and assert `result.providers()` loads the expected `type()` with `result.skipped()` empty.
2. Package a second JAR with `OntoPlato-Adapter-Api-Version: 999` in a separate subdirectory, run `load(...)`, and assert it is excluded from `providers()`, recorded in `skipped()` with `declaredApiVersion == "999"`, `expectedApiVersion == DataAdapterPluginApi.VERSION`, and an explicit incompatibility `reason`.
3. **Same-module classpath isolation tip**: when running `DataAdapterPluginLoader` tests inside the plugin's own Maven module, Surefire puts `target/classes` on the parent test classpath by default, so the provider class loads from the parent classloader and is rejected as not defined by the plugin directory. Configure `<classesDirectory>${project.build.directory}/surefire-empty-classes</classesDirectory>` on `maven-surefire-plugin` (packaging the plugin JAR before the test runs) to verify true isolated directory loading.
