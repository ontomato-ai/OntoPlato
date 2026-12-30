# Non-JDBC Engines and Contract Tests

Read this reference when implementing or maintaining non-JDBC adapters (Elasticsearch/OpenSearch, Neo4j, M3), writing `AbstractDataAdapterTest` contract tests, or running monorepo and standalone plugin Maven build/test commands.

## 1. Non-JDBC engine notes

- **Elasticsearch / OpenSearch**: share one adapter implementation with dialect differences encapsulated in `EsDialect` (PIT open/close paths, ID key, tiebreaker). Deep pagination must use PIT + `search_after` (never `from`/`size`, which hits `index.max_result_window`). Cache `_shard_doc` capability per cluster URL + dialect and fall back to a `keyword` primary key when `_shard_doc` is missing. Push small-side `terms` into joins first, cap materialization with `ontomato.es.maxMaterialize` (default 100000), always close PITs in `finally`, and return `kind: "search"` from `testConnection()`.
- **Neo4j**: `openConnection()` throws unsupported; `testConnection()` runs `RETURN 1` and `CALL db.labels()` and returns `kind: "catalog"`. Classes map to node labels and relations map to directed edges; support multi-type `-[:a|b]->`, wildcard `["*"]` -> `-[]->`, `max_hops = -1` capped at `10`, two-step `WITH` -> `RETURN` pipelines, and `ontomato.neo4j.maxMaterialize`. Capabilities: `FULL - JDBC_CONNECTION + RELATIONSHIP_EDGES`.
- **M3**: non-JDBC timeseries/graph engine with `timeConditionsAsEpochMillis() = true`, capabilities `FULL - JDBC_CONNECTION - EDGE_CRUD`, and `sourceRendersTimeseries() = true` in tests.
- **Interface capability boundary**: M3, Elasticsearch, and OpenSearch currently do not support Interface reads and keep `supportsInterfaceReads()` false on both provider and adapter; Neo4j supports it using native graph relationships.

## 2. Shared contract suite (`AbstractDataAdapterTest`)

Every adapter needs at least two test classes:

1. **`<Engine>AdapterProviderTest`**: pins `type()`, `label()`, `requiresJoinFields()`, `connectionFields()`/`connectionFieldDefinitions()`, `connectionExamples()`, and verifies SPI loading via `ServiceLoader`.
2. **`<Engine>AdapterTest extends AbstractDataAdapterTest`**: runs the shared contract suite against a real engine, supplemented with protocol, dialect, and scale-boundary tests.
3. **Adapters declaring Interface read support**: also add `<Engine>InterfaceDbTest`, reusing `InterfaceReadContract.fixture(...)` (`graphFixture(...)` for graph engines) to cover source-side unions, sorting/pagination, relationship mappings, aggregation, and branch permissions against a real engine; SQL adapters additionally use `SqlInterfaceCompileContract.verify(...)` to validate generated SQL. M3, Elasticsearch, and OpenSearch do not claim this capability.
4. **JDBC adapters supporting explicit materialization and data ingestion**: also add `<Engine>DataMaterializationContractTest`, calling `JdbcDataMaterializationContract.verify(...)` against an isolated schema/database to cover idempotent create/add-column, batch upsert/delete, `n:n` bridge tables, explicit rename/type migration, and failed conversion preserving old data.

Fixture and hook rules:

- `namespace()` must be unique per test instance (e.g. `"it_" + System.nanoTime() + "_"`); mirror `PostgreAdapterTest`'s `classDef()`, `testObjects()`, and `graphSeed()` fixture values.
- **Enable capabilities only after tests turn green**: never declare a `DataAdapterCapability` whose test group has not passed on a real engine. Missing Docker or external test URLs must skip via assumptions rather than fail.
- **Read-only relational adapters**: because `READ_QUERY` calls write-based `seedGraph()` by default, pre-seed tables outside the adapter and override `seedGraph()` and `dropGraph()`.
- **Non-JDBC adapters**: override `selectAll()` and `countRows()` using the engine's native read API.

## 3. Build and test commands

Use `./mvnw` from the OntoPlato monorepo root, and **never run unfiltered `-am test`** (which would execute upstream database/model integration tests):

```bash
# 1. Install core contract and test-support artifacts locally (once before external plugin builds)
./mvnw -B -ntp -pl packages/data-engine-core,packages/data-adapter-test-support -am -DskipTests install

# 2. Build the data-engine reactor (includes built-in adapters and m3)
./mvnw -B -ntp -pl apps/data-engine -am -DskipTests package

# 3. Run a targeted built-in adapter test class or method
./mvnw -B -ntp -pl packages/data-adapters/postgresql -am test \
  -Dtest=PostgreAdapterTest -Dsurefire.failIfNoSpecifiedTests=false

# 4. Run targeted m3 adapter tests
./mvnw -B -ntp -pl packages/data-adapters/m3 -am test \
  -Dtest=M3AdapterTest -Dsurefire.failIfNoSpecifiedTests=false

# 5. Run PostgreSQL Interface read contract tests against a real database
./mvnw -B -ntp -pl packages/data-adapters/postgresql -am test \
  -Dtest=PostgreInterfaceDbTest -Dsurefire.failIfNoSpecifiedTests=false

# 5b. Run the explicit materialization and batch ingestion contract (Testcontainers or external test databases)
./mvnw -B -ntp -pl packages/data-adapters/postgresql,packages/data-adapters/mysql,packages/data-adapters/sqlserver,packages/data-adapters/duckdb -am test \
  -Dtest=PostgreDataMaterializationContractTest,MysqlDataMaterializationContractTest,DuckDBDataMaterializationContractTest,SqlServerDataMaterializationContractTest \
  -Dsurefire.failIfNoSpecifiedTests=false

# 6. Test and package an external standalone plugin project (producing a JAR with OntoPlato-Adapter-Api-Version)
mvn -B -ntp test -Dtest=FooAdapterTest
mvn -B -ntp package -DskipTests
```

The POMs installed into the local Maven repository in step 1 keep the `${revision}` placeholder, so a standalone external plugin project fails to resolve dependencies with `io.ontomato:ontomato:pom:${revision}`. After installing, replace the placeholder as in step 1 of "How to build an identity plugin" in the target version's documentation page *Identity plugin development and installation* (`docs/en/identity-plugins/development-and-install.md`); this step also installs `data-adapter-test-support`, so replace the placeholder in its POM as well. Keep the product version referenced in the plugin `pom.xml` equal to the `<revision>` actually installed in step 1.

External test engine overrides use `ONTOMATO_TEST_<ENGINE>_URL`, `_USER`, and `_PASSWORD` (`PG`, `MYSQL`, `MSSQL`, `NEO4J`, `ES`, plus `ONTOMATO_TEST_ES_DIALECT=opensearch` for OpenSearch). Run `rm -rf target` after deleting or moving test classes so stale `.class` files are removed.
