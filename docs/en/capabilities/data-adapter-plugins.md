# Data adapter plugins

Read this page when connecting OntoPlato to a data source that is not built in, or when maintaining and distributing custom data adapters outside the product.

OntoPlato includes built-in adapters for PostgreSQL, MySQL, SQL Server, GaussDB, ClickHouse, DuckDB, MongoDB, ArangoDB, Neo4j, Elasticsearch, OpenSearch, M3, and TDengine. TDengine connects through the official JDBC driver and recommends `jdbc:TAOS-WS://host:6041/db`; the built-in adapter currently supports read queries and Interface `UNION ALL`, filtering, aggregation, and pagination only. Ordinary `JOIN` queries used by Interface relationships require TDengine 3.4.3 or later, and the adapter does not provide object write-back or action sandboxes. Official external data adapters—Dameng (`ontoplato:data-adapter:dm`), IBM DB2 (`ontoplato:data-adapter:db2`), and Oracle (`ontoplato:data-adapter:oracle`)—each bundle their matching vendor JDBC driver and are formally published under official publisher `ontoplato` in the public plugin market; ordinary installations obtain and install them directly from **Super Admin Console → Market** without compiling from source. The public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) remains the official plugin source repository and reference for custom adapter development and builds (JDBC drivers are downloaded at build time and are not committed to source control).

## Obtain and install

- **Running 5.0 instances (recommended)**: sign in as `superAdmin` and open **Super Admin Console → Market** to install the target data adapter online from the public market source or a site-configured private source; for offline sites, download an offline package / offline bundle ZIP for the target platform version from the market first, then upload it on the target instance via **Install from file**. After files are written to disk, run `docker compose restart data-engine` as prompted to activate; upgrades and uninstallations also run in **Super Admin Console → Market → Installed** (restart `data-engine` after each change). See [Apps and workbench](apps-and-workbench.md).
- **Pre-startup offline directory placement (for fresh offline deployments or cross-major offline migrations before startup)**: when a plugin must be ready before `data-engine` starts for the first time, extract the corresponding original artifact ZIP downloaded from the market directly into `<deploy-dir>/backend_data/adapters/<plugin-name>/` (**preserving `ontoplato-market.json` and all JAR/driver files inside the package**) before starting `data-engine`. On startup, the service loads it automatically, and **Super Admin Console → Market** automatically recognizes it from `ontoplato-market.json` on disk without any extra adoption step.

## Directory layout

On startup, the backend (`data-engine`) scans `adapters/` under its working directory (host path `backend_data/adapters/`, mounted at `/deploy/adapters/` inside the container). Override the directory path with the `ONTOMATO_ADAPTER_PLUGINS_DIR` environment variable if needed.

**Give each plugin its own subdirectory** containing the adapter plugin JAR and its JDBC driver (plus any private third-party dependency JARs):

```text
backend_data/adapters/
└── <plugin-name>/
    ├── ontoplato-market.json                  # Unified market manifest (preserved when installed or staged from the market)
    ├── ontoplato-adapter-<plugin-name>-api1.jar
    └── <vendor-jdbc-driver>.jar
```

- **Managed through the market**: installing, upgrading, or uninstalling in **Super Admin Console → Market** updates the matching `<plugin-name>/` directory automatically; do not delete or edit `ontoplato-market.json`, and restart `data-engine` after each change.
- **Custom/manual directory placement**: during local development or when installing a custom adapter not yet packaged for the market, place the plugin subdirectory under `backend_data/adapters/` and restart `data-engine` (delete `<plugin-name>/` and restart `data-engine` to uninstall). Manual directories without `ontoplato-market.json` continue running normally without being listed as market-managed packages.
- Keep signed vendor JDBC drivers as separate JARs in the same subdirectory—do not shade/repack them into the adapter JAR, or you may break their signatures.
- Loose JARs placed directly at the root of `backend_data/adapters/` are ignored with a warning log.

## Discovery and isolation

Built-in adapters and external plugins use the **same standard Java SPI mechanism** (no Spring `@Component` scanning):

1. Include `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` in the adapter plugin JAR with one fully qualified implementation class name per line (must have a public no-argument constructor and must not inject Spring beans).
2. For each subdirectory that passes the API version check, `data-engine` creates an **isolated `URLClassLoader`**. The loader initializes `java.sql.Driver` implementations declared inside that subdirectory via standard JDBC SPI (`ServiceLoader<Driver>`, i.e., `META-INF/services/java.sql.Driver` inside the driver JAR), allowing the adapter to call standard `DriverManager.getConnection(...)` directly while keeping drivers isolated across plugin subdirectories. Note: driver JARs without a valid `META-INF/services/java.sql.Driver` declaration are not registered automatically; if driver SPI initialization fails, the loader logs a warning while the adapter may still register and only fail when establishing a connection, so always check startup logs when troubleshooting.
3. If any plugin subdirectory fails during API version validation, `DataAdapterProvider` loading/instantiation, or `type()` registration (such as returning an empty type or colliding with an already installed type), `data-engine` skips only that plugin, logs the exact reason at startup, and starts normally without affecting other built-in or external adapters.

## Plugin API version and compatibility

Adapter plugins target the **adapter plugin API version** rather than product patch versions. The single source of truth is `io.ontomato.dataengine.dataAdapter.DataAdapterPluginApi.VERSION` (currently **`1`**):

- Every plugin JAR must declare this manifest entry in `META-INF/MANIFEST.MF`:

```text
OntoPlato-Adapter-Api-Version: 1
```

- At startup, the backend reads this manifest header **without loading any class bytecode** and compares the API version:
  - Matching version: proceeds to create the classloader and register the adapter.
  - Mismatched or missing header: skips the entire plugin subdirectory and logs the directory name, JAR filename, declared plugin version, and expected product API version. At runtime, if a business domain requests that data source type, the API returns an explicit error stating that the adapter is not installed or its plugin API version does not match.
- As long as no breaking change is made to the public adapter contract, `VERSION` stays unchanged and existing plugins require no rebuild after product upgrades; once a breaking change occurs, `VERSION` is incremented (guarded by a contract signature test).
- `DataAdapter` provides capability methods for text search conditions (`handlesTextCondition()`) and time-series conditions (`supportsTimeseriesCondition()`) that return `false` by default, preserving API version `1` compatibility: relational adapters need no changes for the platform to uniformly rewrite `conditions.text` (`operator: "match"`, `boost: 1.0`) into `like` queries over authorized text columns; unsupported text options or time-series conditions return HTTP 422 (`UNSUPPORTED_CONSTRUCT`) explicitly rather than being silently ignored.
- `DataAdapter` also provides additive, API version `1`–compatible read execution context methods: `executeDsl(..., DataAdapterExecutionContext)` (defaults to the 4-argument `executeDsl`), `upstreamCredentialRequest()` (defaults to `Optional.empty()`), and `resultsDependOnCaller()` (defaults to `upstreamCredentialRequest().isPresent()`). Plugins that rely on these additions must document their minimum supported OntoPlato host version rather than relying on `api1` alone.
- `DataAdapter` also adds default methods for explicit `materialize(...)`, explicit `migrate(...)`, batch object `batchUpsertObjects` / `batchDeleteObjects`, and relationship-edge `batchUpsertRelations` / `batchDeleteRelations`. Existing plugins need no changes because every default throws `UnsupportedDataAdapterOperationException`; the API version therefore remains `1`, while capability is reported explicitly at call time.
- A JDBC plugin can extend `JdbcDataAdapter` to reuse `JdbcDataAdapterSupport` for schema inspection, dialect DDL, transactions, and prepared batch writes. The shared dialects currently cover PostgreSQL, MySQL/MariaDB, SQL Server, DuckDB, GaussDB/openGauss, Oracle, Dameng DM8, and IBM DB2; use `JdbcDataMaterializationContract` for real-engine verification. A read-only adapter must not extend the base class, or must explicitly override and reject every write method.

## Caller identity and upstream user credentials (optional)

When an external data source enforces per-user authorization or requires a user-scoped upstream API token obtained during redirect SSO, a data adapter can override:

- **`executeDsl(queryJson, sessionId, mode, generatedMqls, context)`**: receives an explicit `DataAdapterExecutionContext` carrying `domainId()`, `invocationKind()` (`INTERACTIVE_USER`, `DELEGATED_USER`, `NON_INTERACTIVE_USER`, `SYSTEM`), an optional `caller()` (`DataAdapterCaller(domainId, userId, loginCode)`—deliberately excluding `userName`), and at most one matched `upstreamCredential()` (`DataAdapterUpstreamCredential(pluginId, target, token, expiresAt)`). Never store the context or token in adapter fields, connections, or `ThreadLocal`s.
- **`upstreamCredentialRequest()`**: declares the single `UpstreamCredentialRequest(target, destination)` needed by this leaf adapter. The platform evaluates it against the operator-configured `upstreamCredentialTargets` allowlist in `identity-plugins.yaml` only at the matched leaf adapter after multi-source and Episteme routing; unmatched calls receive `Optional.empty()`.
- **`resultsDependOnCaller()`**: must return `true` whenever query results can differ by caller identity (already `true` by default when `upstreamCredentialRequest()` is present; adapters using a service credential plus `caller` identity must override this to return `true`) so the platform bypasses shared cross-request read caches, graph sample reuse, and cross-caller single-flight coalescing.
- **No silent service-credential fallback and structured error classification**: connections requiring a user's upstream credential must **never** retry with a service credential when the user credential is missing, expired, unavailable on non-interactive paths (API Key, independent execution account, scheduled task, `SYSTEM`), or rejected upstream. Throw `DataAdapterUpstreamAuthException` distinguishing `CREDENTIAL_REQUIRED`, `CREDENTIAL_EXPIRED`, `AUTHENTICATION_REJECTED`, `ACCESS_DENIED`, and `SERVICE_UNAVAILABLE` (without ever placing raw tokens in messages or logs). The platform returns non-`401` HTTP statuses (`422`/`403`/`503`) with structured error codes so a still-valid local login session is never forcibly cleared.

## Product classes available to plugins

When developing an external adapter plugin, compile against `io.ontomato:data-engine-core` with `<scope>provided</scope>` (do not package product JARs, `fastjson2`, or `slf4j` into the plugin directory; the backend provides them at runtime). Plugins may depend **only** on the public contract classes below and must not depend on `service.*`, `controller.*`, `dao.*` (other than the `VectorResourceDao` signature parameter), private product modules, or Spring container beans:

| Category | Allowed classes |
| --- | --- |
| Core extension points | `io.ontomato.dataengine.dataAdapter.DataAdapterProvider`, `DataAdapter`, `DataAdapterConnection`, `DataAdapterConnectionField`, `DataAdapterPluginApi` |
| Caller & upstream credential context (optional) | `io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext`, `DataAdapterCaller`, `DataAdapterUpstreamCredential`, `UpstreamCredentialRequest`, `DataAdapterUpstreamAuthException` |
| DSL and validation helpers | `io.ontomato.dataengine.dataAdapter.DslExecutionMode`, `DslRowLimit`, `DslGrammarValidator`, `SqlDslChecks`, `LikePattern`, `DslContractViolationException`, `UnsupportedDataAdapterOperationException`, `ConfigurationProblem` |
| Write-action and sandbox contract (optional) | `io.ontomato.dataengine.dataAdapter.SandboxDataAdapter`, `SandboxTarget`, `SandboxCapability`, `JdbcSandboxArtifacts`, `KeyFieldGraphContract`, `OntologyRelation` |
| Explicit materialization and data ingestion (optional) | `JdbcDataAdapter`, `JdbcDataAdapterSupport`, `SchemaMaterializationResult`, `SchemaMigration`, `DataBatchResult`, `DataRelationEdge` |
| Signature parameters and utilities | `io.ontomato.dataengine.config.DataRagConfig`, `BusinessConfig`, `io.ontomato.dataengine.dao.VectorResourceDao`, `io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission`, `io.ontomato.dataengine.util.DslUtil` (`getPrimaryKey`, `parseVectorAttr`, `setConditionTimeColumnToCorrectFormat`) |
| Runtime-provided libraries | `com.alibaba.fastjson2.*`, `org.slf4j.*` |

For the full implementation guide, DSL semantics, and test workflow, see `skills/en/ontoplato-adapter-builder/SKILL.md` in this repository.
