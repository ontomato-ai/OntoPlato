# Connection and prerequisites

- Node.js 24+ (the script uses Node built-ins only) and a deployed OntoPlato instance reachable via its frontend base URL (for example `http://host:3000`).
- Platform access follows the owner's management operations and object rules; importing a test-data package requires change permission on the target test environment.
- All ontology API requests route through the frontend base URL: `<envUrl>/api/data-query/<backend path>`.
- Connection and credential resolution priority:
  1. In-platform execution callback (automatically preferred when the host injects `ONTOMATO_EXECUTION_CALLBACK` and `ONTOMATO_ONTOLOGY_URL`);
  2. External environment variables: `ONTOMATO_URL` (or `ONTOMATO_ONTOLOGY_URL`) plus `ONTOMATO_API_KEY` or `ONTOMATO_TK` (`ONTOMATO_LANGUAGE` overrides `Accept-Language`, which otherwise follows the skill's language directory and falls back to `en`);
  3. `application.yml` in the current working directory or this skill directory (supports `envUrl`, `ontologyUrl`, `apiKey`, `tk`, or `user`/`password`/`domainId` for automatic RSA SSO login; if `user` and tokens are omitted, calls run without authentication).
- This skill works both inside platform-hosted runs and standalone outside the platform. Direct business database writes (`db-sql`, `db-import`) are **standalone-CLI only** and require `databaseType` and `databaseCommand` in `application.yml`; inside platform-hosted sessions, both commands are rejected up front.

`application.yml` uses simple `key: value` lines (unquoted values, full-line comments). Keep any file containing administrative credentials private:

```yaml
# Frontend base URL of OntoPlato, without /api/data-query or a browser # route
envUrl: http://host:3000
# Login credentials and optional domainId (leave blank when using ONTOMATO_API_KEY / ONTOMATO_TK)
user:
password:
domainId:
# Business database settings (only for db-sql / db-import): postgresql or mysql
databaseType: postgresql
# JSON argv array of a client that reads SQL from stdin; store passwords in PGPASSWORD or MYSQL_PWD, not here
databaseCommand: ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-U", "user", "-d", "business"]
```

The `databaseCommand` notes below apply to standalone CLI runs outside the platform only; platform-hosted sessions cannot connect directly to the business database. `databaseCommand` is executed directly without shell interpolation; it may invoke local `psql`/`mysql` or wrap them with `ssh`, `docker exec -i`, or a disposable container when local `psql` is unavailable:

```yaml
databaseCommand: ["docker", "run", "--rm", "-i", "-e", "PGPASSWORD=change-me", "postgres:16-alpine", "psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", "db-host", "-p", "5432", "-U", "user", "-d", "business"]
```

Always pass `-v ON_ERROR_STOP=1` to `psql` so execution halts on error. This connects to the **business database** mapped by the ontology, not OntoPlato's own metadata database.

## Connecting a data source

1. `node <this-skill>/scripts/ontomato.mjs list-datasources` — `GET /api/data-query/businessConfig/dataAdapters`. Prints `currentType` (active adapter for the domain) and `adapters` (installed adapters with `type`, `label`, `requiresJoinFields`, `fields`, and `examples`); never exposes saved credentials.
2. `node <this-skill>/scripts/ontomato.mjs test-datasource <type> '<json>'` — `POST /api/data-query/businessConfig/testDataAdapter`. Takes the same arguments as `use-datasource` without saving configuration or switching sources. Prints a report keyed by `kind`:
   - Catalog sources (`kind: "catalog"`: JDBC, Neo4j, M3): prints `elapsedMs`, `databaseProduct`, `databaseVersion`, `driverName`, `driverVersion`, `catalog`, `schema`, and `tables` (tables/views with `name` and `type` as `TABLE` or `VIEW`). Table names are what class `name` must resolve to. For JDBC sources that support sandbox probing, the test may create and immediately drop a temporary empty probe table in the target schema to populate `sandboxCapability` (leaving no persistent table behind).
   - Search engines (`kind: "search"`: `elasticsearch`, `opensearch`): prints `elapsedMs`, `databaseProduct`, `databaseVersion`, `clusterName`, and `indices` (visible open indices). Physical indices are derived from class `name` (see rules below).
   - Fails if the connection resolves to no schema (e.g., nonexistent PostgreSQL `currentSchema`) or if a DuckDB file does not exist (testing never creates it). Timeout is 15 seconds.
3. `node <this-skill>/scripts/ontomato.mjs use-datasource <type> '{"url":"jdbc:postgresql://db.example:5432/my_database?currentSchema=public","user":"app","password":"change-me"}'` — `POST /api/data-query/businessConfig/useDataAdapter`. Merges `type` into the JSON payload. Provide the fields listed in `fields` (typically `url`, `user`, `password`).

Available adapter types depend on the deployment; treat `list-datasources` as authoritative.

After saving a PostgreSQL, MySQL/MariaDB, SQL Server, DuckDB, GaussDB/openGauss, Oracle, Dameng DM8, or IBM DB2 connection, `materialize` and `migrate` change physical structures explicitly through the ontology service. They use only platform session/API credentials and neither need nor accept `databaseCommand`. `db-import` and `db-sql` remain standalone direct-connection commands; they are not for hosted sessions and do not provide the idempotent batch upsert required by `sync-engine`.

### Database connection notes

Do not put locale-specific parameters such as `serverTimezone=Asia/Shanghai` in JDBC URLs.

| Type | Notes |
| --- | --- |
| `mysql` | May include `useUnicode=true&characterEncoding=utf8&useSSL=false`, e.g., `jdbc:mysql://db.example:3306/my_database?useUnicode=true&characterEncoding=utf8&useSSL=false`. |
| `postgresql` | Specify schema via `currentSchema`, e.g., `jdbc:postgresql://db.example:5432/my_database?currentSchema=public`. |
| `oracle` | Thin format, e.g., `jdbc:oracle:thin:@db.example:1521:orcl`. |
| `sqlserver` | Select database via `databaseName`, e.g., `jdbc:sqlserver://db.example:1433;databaseName=my_database`. |
| `db2` | E.g., `jdbc:db2://db.example:50000/my_database`. |
| `gaussdb` | Uses `jdbc:opengauss://`, e.g., `jdbc:opengauss://db.example:5432/my_database`. |
| `duckdb` | Backend-accessible file path, e.g., `jdbc:duckdb:/data/warehouse.duckdb`; `url` only. |
| `neo4j` | Bolt URL with `user` and `password`, e.g., `bolt://db.example:7687`; queries the server's default database. |
| `elasticsearch` | HTTP URL with optional Basic auth `user` and `password`, e.g., `http://host:9200`. |
| `opensearch` | HTTP URL with optional Basic auth `user` and `password`, e.g., `https://host:9200`. Point-in-time (PIT) requires OpenSearch 2.4+; declared primary keys must be unique and mapped to a sortable `keyword` field or `.keyword` subfield. |
