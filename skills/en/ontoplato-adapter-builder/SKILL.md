---
name: ontoplato-adapter-builder
description: Design, develop, package, or fix OntoPlato data adapter implementations under the plugin architecture (Java SPI, API version gating, isolated plugin subdirectories, DSL read/write contracts, Interface read expansion, vector attributes, and contract tests), and pack them as market packages for submission when needed. Use only when adding a new engine type or fixing an adapter; use ontoplato-model-builder or the Data Adapters settings page to connect an already supported database.
compatibility: Requires Java 21+, Maven, an OntoPlato source workspace (or locally installed io.ontomato:data-engine-core and io.ontomato:data-adapter-test-support artifacts), and access to a target test engine.
---

# Adapter Builder

Use this skill to design, develop, or fix a data source adapter for OntoPlato so ontology objects, relationships, and DSL read/write contracts run reliably on the target engine. If you only need to connect an already supported database type, use `ontoplato-model-builder` or the Data Adapters settings page instead of writing a new adapter.

## Choose the requested scope

| User goal | Action and completion basis |
| --- | --- |
| Connect an already supported database | Use `ontoplato-model-builder` or the Data Adapters settings page; do not write adapter code here. |
| Design a new adapter or diagnose an adapter defect | Check gaps against the architecture and read/write contracts below, plan SPI, read-only vs. read-write capabilities, and test coverage, and edit only the agreed scope. |
| Build, fix, and deliver an external plugin or built-in adapter | Implement the contract, pass `AbstractDataAdapterTest` against a real engine and isolated loading via `DataAdapterPluginLoader`, deliver the standalone plugin subdirectory or module change, and report Surefire counts with every skip reason. |
| Put an external plugin in the market or install it through the market | After development, pack it as a market package, validate it, and submit it to the source the user chose, following "Put it in the market" below. Done when `market-cli stage` passes and, after Install from file on a test instance and a restart, the type can be selected. |
| Build in an isolated workspace without product source or a live engine | Implement, package, and verify SPI and `DataAdapterPluginLoader` against [Plugin Contract and Interface Signatures](references/plugin-contract.md); explicitly report that the shared contract suite has not yet been run on a real engine rather than claiming real-engine acceptance. |

## Non-negotiable design rules

1. **Never silently drop, ignore, or truncate any DSL construct.** Render it faithfully or throw a `DslContractViolationException` with `Code` and `dslPath`. A query that drops an unsupported filter returns a plausible-looking wrong answer.
2. **Keep the planner adapter-agnostic.** Never encode adapter capability differences in prompts; enforce differences inside the adapter (by throwing) or declare them to the test suite via capabilities.
3. **Compiling is not real-engine acceptance.** Before declaring a production-ready adapter verified, `AbstractDataAdapterTest` must pass against a real engine, with Surefire counts (`tests run / failures / errors / skipped`) and an explanation for every skip.
4. **Ship external plugins as standalone subdirectories; never modify product module lists.** Package external adapters as an independent `<name>/` subdirectory (adapter plugin JAR plus unshaded JDBC driver JARs), deploy under `backend_data/adapters/<name>/` (`/deploy/adapters/<name>/` in containers), and restart `data-engine`. Do not edit product POMs or build scripts, and do not use the retired `backend_data/drivers/` directory.
5. **Read-only adapters must explicitly reject writes.** Every unsupported write method must throw `UnsupportedDataAdapterOperationException`; never leave a no-op that reports success.
6. **Writable JDBC adapters reuse the shared base first.** Extend `JdbcDataAdapter` instead of reimplementing schema inspection, DDL, or batch writes inside the plugin. Shared dialects currently cover PostgreSQL, MySQL/MariaDB, SQL Server, DuckDB, GaussDB/openGauss, Oracle, Dameng DM8, and IBM DB2; reject explicitly when a dialect is unsupported instead of guessing SQL.

## 1. Plugin architecture and boundaries

Built-in adapters and external plugins share the same standard Java SPI discovery mechanism:

- **Built-in adapters** (`packages/data-adapters/`): `postgresql`, `mysql`, `sqlserver`, `gaussdb`, `duckdb`, `neo4j`, `elasticsearch` (serves both `elasticsearch` and `opensearch`), `mongodb`, `clickhouse`, `arangodb`, `m3`, and `tdengine`.
- **External standalone plugins** (such as DM/Dameng, DB2, and Oracle in [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins), or customer-specific data sources): maintained as standalone Maven projects and dropped in as `<name>/` plugin subdirectories without modifying product code.

External plugins should use their own vendor package (for example `com.example.adapter.<name>`), expose their provider via `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider`, and declare `OntoPlato-Adapter-Api-Version` in `META-INF/MANIFEST.MF` aligned with the target `DataAdapterPluginApi.VERSION`. `DataAdapterPluginLoader` checks the manifest version before loading bytecode, then creates an isolated `URLClassLoader` per plugin subdirectory and registers any co-located `java.sql.Driver`; version mismatches, load errors, or colliding `type()` values skip only that plugin without breaking startup.

See [Plugin Contract and Interface Signatures](references/plugin-contract.md) for the standalone project layout, `<scope>provided</scope>` dependency rules, allowed public contract classes, Maven manifest configuration, required vs. default `DataAdapter` methods, and `DataAdapterPluginLoader` verification API. Take exact dependency versions and API version constants from the target OntoPlato root `pom.xml` and `DataAdapterPluginApi.VERSION`.

## 2. Java SPI provider (`DataAdapterProvider`) and connection test

Register built-in and external adapters via standard Java SPI: **never annotate with Spring `@Component`** or inject Spring beans; providers must have a `public` no-argument constructor.

```java
public class FooAdapterProvider implements DataAdapterProvider {
    @Override public String type() { return "foo"; }
    @Override public String label() { return "FooDB"; }
    @Override public boolean requiresJoinFields() { return true; }
    @Override public boolean supportsInterfaceReads() { return false; }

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

Key design points:

- `type()` is a stable lowercase persisted identifier; never rename it after release. Multiple `type()` values may share one adapter implementation (such as `elasticsearch` and `opensearch`).
- `requiresJoinFields()` returns `true` when relations join via `fromField`/`toField` (relational and search engines) and `false` for native relationship-edge graph engines (such as Neo4j).
- `supportsInterfaceReads()` defaults to `false` for plugin source compatibility and gates model saves and data-source switches. Override both provider and adapter methods to `true` only after implementing source-side Interface union expansion, relationship mapping, identity fields, and per-branch permissions. M3, Elasticsearch, and OpenSearch intentionally remain `false`.
- `connectionFields()` and `connectionFieldDefinitions()` accept any custom field keys; defaults derive `DataAdapterConnectionField` descriptors from `connectionFields()` and `connectionExamples()` and automatically mask secret names via `DataAdapterConnectionField.isSecretName(name)`. Override `connectionFieldDefinitions()` for custom labels, `required` flags, or `fullWidth` layout—never add adapter-specific frontend branches.
- `connectionExamples()` must contain public placeholders only (`*.example.com` or `192.0.2.x`; never real credentials or internal hostnames).
- `create(...)` must pass the caller's real `jsonRule`; never cache instances by connection or substitute an empty rule. Override `create(BusinessConfig, ...)` only for multi-source composite adapters.
- `testConnection()` (defaulting to `DataAdapterConnectionTester` for JDBC; overridden by non-JDBC adapters) is validated strictly by `dataAdapterTestResultSchema` and must return one of two shapes:
  - **Catalog sources (JDBC, graph)**: `kind: "catalog"` with `elapsedMs`, `databaseProduct`, `databaseVersion`, `driverName`, `driverVersion`, `catalog`, `schema`, and `tables: [{name, type}]`.
  - **Search sources (Elasticsearch / OpenSearch)**: `kind: "search"` with `elapsedMs`, `databaseProduct`, `databaseVersion` (nullable), `clusterName` (nullable), and `indices: [...]` (omitting `driverName`, `catalog`, `schema`, and `tables`).

## 3. Read path contract (DSL execution and limits)

- **Request and response envelopes**: `executeDsl(queryJson, sessionId, mode, generatedMqls)` receives `queryJson` as a JSON **array** of DSL documents (use index `0`) rooted at `answer.steps`: `objects[]` carries `class` (resolved physical name on the read path), `variable`, `idx`, and `conditions.properties`; `relationship[]` carries `from`/`to` (`idx` indices, not class names) and a `type` array (graph engines support `["*"]`); two-step queries filter and project in `steps[0]` and aggregate/sort/limit in `steps[1]`. Append every generated native statement to `generatedMqls`. Return JSON array `[{ "answer": [...], "mqls": [...], "truncated"?: true, "rowLimit"?: 20000, "truncationHint"?: "..." }]`, serialized with `WriteMapNullValue` so null columns are preserved.
- **Error boundary**: `executeDsl()` throws on failure (always rethrow `DslContractViolationException` before any generic `catch`); `query()` catches execution failure and returns `{ error }` in the map instead of throwing. Keep these two paths distinct.
- **Interface read expansion**: when Interface reads are enabled, `executeDsl()` must expand Interface nodes into source-local `UNION ALL` branches using `interfaceImplementations`, emit `__ontomato_interface`, `__ontomato_class`, and `__ontomato_key`, map declared Interface attributes and relationship contracts through each implementation, and apply row/column permissions inside each branch before merging. A relationship contract's `direction` defaults to `outgoing` and may be `incoming`; for `incoming`, the concrete relationship has `toclass = implementingClass` and `fromclass = counterpart targetClass`, while emitted edge identities must follow the DSL's `from`/`to` orientation. Built-in SQL adapters reuse the core `SqlInterfaceReadCompiler` so semantics stay identical. Interface and concrete-class nodes may share one pattern; concrete relationship names apply only to concrete-class edges, while Interface relationship edges use contract names.
- **Conditions, projections, and default row limit**:
  - Support arbitrary `and`/`or`/`not` nesting and operators `=`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not_in`, `between`, `like` (on the read path, wrap values without wildcards in `%...%` and escape via `LikePattern`), `is_null`, `is_not_null`, and `text` (rewritten by the engine into `like` conditions by default; override `handlesTextCondition()` if evaluated natively). Unsupported constructs or type-mismatched operators must throw `DslContractViolationException`.
  - Support `fields` (`as`, aggregates `count`/`sum`/`avg`/`min`/`max`, `distinct`), `group_by` (with `having`), `sort`, and `limit` (`count`/`offset`).
  - When `limit` is omitted on the terminal step, probe with `cap + 1` using `DslRowLimit.defaultRowLimit()` (default `20000`); if more than `cap` rows arrive, trim the probe row and set `truncated: true`, `rowLimit`, and `truncationHint`. An explicit `limit` is not truncation.
  - `timeConditionsAsEpochMillis()` defaults to `false` (pass literal values verbatim for native column comparison); override to `true` (and `timeConditionZone()` if needed) only when the backing store requires epoch milliseconds (such as M3).

## 4. Write path, sandbox, and vector attribute contracts

- **`jsonRule` and namespace semantics**: `jsonRule` holds `classDef` (`className` is the bare class name; `attrs[]` holds `name`, `type`, `primaryKey`, `enable`) and `relationship_rule` (`fromclass`, `toclass`, plus `fromField`/`toField` for key-field engines). Read paths use physical names; write paths must look up `classDef` by bare class name. Namespace is a table/collection name prefix, not a database schema: `truncateNamespace` and `dropNamespace` clear or drop only tables in the current schema whose lowercase name starts with the lowercase prefix (alias `TABLE_NAME` to lowercase `table_name` for MySQL/SQL Server `information_schema` queries).
- **Type mapping and CRUD**: map `varchar`, `text`, `int`, `long`, `double`, `date`, `timestamp`, and `vector` according to the engine dialect (relational engines store `vector` as a text column: PostgreSQL `text`, MySQL `longtext`, SQL Server `nvarchar(max)`, DuckDB `varchar`). `createClass` skips attributes with `enable == false` or unsupported types; `insertObjects` rejects missing/null primary keys, escapes single quotes, and formats dates/timestamps as `yyyy-MM-dd` / `yyyy-MM-dd HH:mm:ss`; `updateObjects` rejects primary key updates and unknown fields; `deleteObjects` with an empty condition clears the class; `createEdge`/`deleteEdge` update `fromField` on key-field engines and manage native edges on graph engines.
- **Sandbox write actions (optional)**: adapters supporting Action sandbox trials implement `forSandbox(SandboxTarget)`, `supportsSandbox()`, `sandboxClassName`, and `sandboxObjectId`; override `requiresSandboxEdgeResource`, `sandboxEdgeArtifact`, and `dropRecordedResource` when a relationship requires its own physical resource.
- **Explicit materialization and data ingestion (optional)**: `materialize` only adds missing tables, nullable columns, and `n:n` bridge tables; `migrate` executes only explicit technical renames/type changes; `batchUpsertObjects`, `batchDeleteObjects`, `batchUpsertRelations`, and `batchDeleteRelations` write bounded batches by declared keys and return structured receipts. JDBC adapters inherit these through `JdbcDataAdapter`; they must still preserve primary-key idempotency, bound parameters, and transactional rollback, and never accept raw SQL or target-database credentials.
- **Vector attribute contract (including `name`)**: stored in a text column as a JSON array string `[{"path": "...", "text": "...", "name": "original-filename.pdf"}]` (`name` omitted when absent). `DataAdapter` has no `appendVector`/`updateVector`/`deleteVector` methods; adapters implement only `queryVectorAttr(classDef, attrName, objectId)`: parse with `DslUtil.parseVectorAttr(value)` into a `JSONArray` (empty array when null/blank) and throw `IllegalArgumentException` when `objectId` does not exist.

## 5. Pre-delivery checks

Before submitting or shipping an adapter implementation, check every item applicable to the requested scope:

- [ ] **SPI & manifest complete**: `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` is present with no Spring `@Component`; `META-INF/MANIFEST.MF` declares `OntoPlato-Adapter-Api-Version` matching target `DataAdapterPluginApi.VERSION`.
- [ ] **Plugin subdirectory layout**: external plugins ship as `<name>/` (adapter JAR + unshaded JDBC driver JAR), with no bundled `data-engine-core`, `fastjson2`, or `slf4j`, and no edits to product POMs.
- [ ] **No silent degradation**: every unsupported DSL construct, operator, and read-only write method explicitly throws `DslContractViolationException` or `UnsupportedDataAdapterOperationException`.
- [ ] **Interface capability consistent**: if `supportsInterfaceReads() = true`, both provider and adapter return true and the shared Interface contract test runs against a real engine; otherwise keep the default `false` rather than advertising unsupported behavior.
- [ ] **Critical boundaries verified**: `DslRowLimit` `cap+1` truncation probe, `queryVectorAttr` (including `name` field parsing and `IllegalArgumentException` on missing object), and strict `catalog` / `search` `testConnection()` schema.
- [ ] **Materialization and batch writes verified**: when advertising the capability, run `JdbcDataMaterializationContract` against a real engine, covering idempotent create/add-column, batch upsert/delete, `n:n` bridge tables, rename, type migration, and failed conversion preserving old data.
- [ ] **Real-engine evidence recorded**: for real-engine deliveries, attach engine version and Surefire XML counts (`run / failures / errors / skipped` with skip reasons), and clean up temporary namespaces and containers; when no live engine is available, explicitly note that the shared contract suite was not run.
- [ ] **Public repository hygiene**: no real credentials, private/RFC1918 IPs, internal hostnames, or customer identifiers in code, examples, or tests.

## 6. Put it in the market

Do this only when the user wants an external plugin in a public or private market, or wants to install it through **Super Admin Console → Market**; built-in adapters ship with the product and are not listed separately. Follow the documentation page *Make and submit market packages* for packing, validation, and submission: when `ontoplato-product-guide` is installed alongside this skill (the in-platform App builder agent always carries it), read `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/market-packages.md`; otherwise read `docs/en/capabilities/market-packages.md` in the OntoPlato source at the target version. This section covers only the decisions specific to data adapters:

- **Choose the source and check driver licenses**: the JDBC driver JARs in the payload are distributed with the market package. When the driver license does not allow redistribution, or the plugin serves only one customer, use a private source only; when unsure, ask the user instead of defaulting to public.
- **Package ID and version**: the name segment of the package ID is the plugin subdirectory name, which becomes `backend_data/adapters/<name>/` after installation. Publish a new version number after a change, and never overwrite a published version.
- **`provides`**: list every `type()` the plugin provides; when the JAR manifest declares `OntoPlato-Adapter-Types`, the two must match exactly. A `type()` cannot be renamed after release; renaming it creates a different data source type.
- **Completion evidence**: `market-cli stage` exits with 0 and lists the package; on a test instance, **Install from file** in **Super Admin Console → Market** with the generated package, restart `data-engine`, and the type can be selected on the Data Adapters settings page. When submitting to a source, deliver the pull request link and state that the market catalog will not show the package until it is merged and published.

## On-demand references

- Read [Plugin Contract and Interface Signatures](references/plugin-contract.md) for the standalone plugin directory layout, `provided` dependency rules, allowed public contract classes, Maven manifest setup, complete `DataAdapterProvider`/`DataAdapter` method signatures, and `DataAdapterPluginLoader` verification usage.
- Read [Non-JDBC Engines and Contract Tests](references/testing-and-engines.md) when implementing non-JDBC engines (Elasticsearch/OpenSearch, Neo4j, M3), writing `AbstractDataAdapterTest` / `JdbcDataMaterializationContract` contract tests, or running monorepo/standalone Maven build and test commands.
