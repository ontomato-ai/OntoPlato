# Data adapter plugins

Read this page when connecting OntoPlato to a data source that is not built in, or when maintaining and distributing custom data adapters outside the product.

Official external data adapters (Dameng `dm`, IBM DB2 `db2`, and Oracle `oracle`) and their build script are maintained in the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins).

## Directory layout

On startup, the data engine (`data-engine`) scans `adapters/` under its working directory (host path `backend_data/adapters/`, mounted at `/deploy/adapters/` inside the container). Override the directory path with the `ONTOMATO_ADAPTER_PLUGINS_DIR` environment variable if needed.

**Give each plugin its own subdirectory** containing the plugin JAR and its JDBC driver (plus any private third-party JARs not supplied by the engine):

```text
backend_data/adapters/
└── <plugin-name>/
    ├── ontoplato-adapter-<plugin-name>-api1.jar
    └── <vendor-jdbc-driver>.jar
```

- **Install**: place the plugin subdirectory under `backend_data/adapters/` and restart `data-engine`.
- **Uninstall**: delete the `<plugin-name>/` subdirectory and restart `data-engine`.
- Keep signed vendor JDBC drivers as separate JARs next to the adapter JAR — do not shade/repack them into the plugin JAR.
- Loose JARs placed directly at the root of `backend_data/adapters/` are ignored with a warning log.

## Discovery and isolation

Built-in adapters and external plugins use the **same standard Java SPI mechanism** (no Spring `@Component` scanning):

1. Include `META-INF/services/io.ontomato.dataengine.dataAdapter.DataAdapterProvider` in the plugin JAR with one fully qualified provider class name per line. Providers must have a public no-argument constructor and must not inject Spring beans.
2. For each subdirectory that passes the API version check, `data-engine` creates an **isolated `URLClassLoader`**. Any `java.sql.Driver` shipped inside that subdirectory is initialized automatically so the adapter can call standard `DriverManager.getConnection(...)` directly while staying isolated from other plugin subdirectories.
3. If a plugin fails version validation, throws while loading, or collides with an already installed `type()`, `data-engine` logs the directory name, JAR name, and exact reason, skips that plugin, and starts normally without affecting other adapters.

## Plugin API version and compatibility

Plugins target the **adapter plugin API version** rather than individual product patch releases. The single source of truth is `io.ontomato.dataengine.dataAdapter.DataAdapterPluginApi.VERSION` (currently **`1`**):

- Every plugin JAR must declare this manifest entry in `META-INF/MANIFEST.MF`:

```text
OntoPlato-Adapter-Api-Version: 1
```

- At startup, the engine inspects the manifest **before loading any class bytecode**:
  - Matching version: the plugin subdirectory is loaded and registered.
  - Missing or mismatched version: the subdirectory is skipped and a clear error is logged (plugin directory, JAR filename, declared version, expected API version). Any runtime request referencing that adapter type fails with an explicit message explaining that the adapter is not installed or its plugin API version does not match.
- As long as no breaking change is made to the public adapter contract, `VERSION` stays unchanged and existing plugins continue to work across product upgrades without rebuilding. A contract signature test guards the public surface so breaking changes require incrementing `VERSION`.

## Product classes available to plugins

Compile external adapter plugins against `io.ontomato:data-engine-core` with `<scope>provided</scope>` (do not bundle `data-engine-core`, `fastjson2`, or `slf4j` into the plugin directory; the engine provides them at runtime). Plugins may depend **only** on the declared public contract classes below, and must not depend on `service.*`, `controller.*`, `dao.*` (other than the `VectorResourceDao` signature parameter), private enterprise modules, or Spring container beans:

| Category | Allowed classes |
| --- | --- |
| Core extension points | `io.ontomato.dataengine.dataAdapter.DataAdapterProvider`, `DataAdapter`, `DataAdapterConnection`, `DataAdapterConnectionField`, `DataAdapterPluginApi` |
| DSL and validation helpers | `io.ontomato.dataengine.dataAdapter.DslExecutionMode`, `DslRowLimit`, `DslGrammarValidator`, `SqlDslChecks`, `LikePattern`, `DslContractViolationException`, `UnsupportedDataAdapterOperationException`, `ConfigurationProblem` |
| Write-action and sandbox contract (optional) | `io.ontomato.dataengine.dataAdapter.SandboxDataAdapter`, `SandboxTarget`, `SandboxCapability`, `JdbcSandboxArtifacts`, `KeyFieldGraphContract`, `OntologyRelation` |
| Signature parameters and utilities | `io.ontomato.dataengine.config.DataRagConfig`, `BusinessConfig`, `io.ontomato.dataengine.dao.VectorResourceDao`, `io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission`, `io.ontomato.dataengine.util.DslUtil` (`getPrimaryKey`, `parseVectorAttr`, `setConditionTimeColumnToCorrectFormat`) |
| Runtime-provided libraries | `com.alibaba.fastjson2.*`, `org.slf4j.*` |

For the full DSL implementation guide and contract test workflow, see the [`ontoplato-adapter-builder` skill](../../../skills/en/ontoplato-adapter-builder/SKILL.md).
