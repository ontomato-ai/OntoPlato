# Ontology Service Data Ingestion and Explicit Materialization API

This API is for internal ingestion callers such as Metron `sync-engine`. Target database connections, dialect DDL, bound parameters, and transactions stay in the saved business-domain data adapter; callers never send raw SQL or target credentials.

## Authentication and conventions

- Base URL: `http://data-engine:18087` on the Compose network, or the corresponding `/api/data-query` path through `workbench`.
- Header: `X-Ontomato-Query-Service-Token: <ONTOMATO_QUERY_SERVICE_TOKEN>`.
- Every request carries an explicit `domainId`; the platform resolves the data source and model from that domain's `business_config` and `json_rule`.
- Requests and responses are JSON. `CREATE`, `ALTER`, and other raw SQL strings are never accepted.
- The shared JDBC base currently supports PostgreSQL, MySQL/MariaDB, SQL Server, DuckDB, GaussDB/openGauss, Oracle, Dameng DM8, and IBM DB2. Other adapters return `422 / DATA_ADAPTER_CAPABILITY_UNSUPPORTED`; missing database DDL/DML permission or a failed value conversion returns `409 / DATA_SOURCE_OPERATION_FAILED`.

## Explicit materialization

`POST /internal/ontology/data/materialize`

```json
{
  "domainId": "crm",
  "classNames": ["customer", "sales_order"],
  "relationshipNames": ["customer_owns_sales_order"]
}
```

Routine materialization is idempotent and additive: it creates missing class tables, adds missing nullable attribute columns, and creates missing `n:n` bridge tables. It never drops unknown tables/columns, changes existing column types, or creates ledger tables or relationship query views. The response fields `createdTables`, `existingTables`, `addedColumns`, `createdRelationshipTables`, and `existingRelationshipTables` are the execution receipt. Repeating the call creates nothing new.

## Explicit rename and type migration

`POST /internal/ontology/data/migrate`

Each request accepts exactly one explicit migration operation. Call repeatedly for multiple changes so a database DDL failure cannot leave an earlier statement partially applied.

```json
{
  "domainId": "crm",
  "operations": [
    {
      "kind": "rename_column",
      "className": "customer",
      "attributeName": "name",
      "newName": "customer_name"
    }
  ]
}
```

Supported `kind` values:

- `rename_table`: `className`, `newName`
- `rename_column`: `className`, `attributeName`, `newName`
- `change_column_type`: `className`, `attributeName`, `newType`

The service validates model references and updates relationship fields/Interface mappings before the adapter runs physical DDL. `newType` is an ontology attribute type (`varchar`, `text`, `int`, `long`, `float`, `double`, `boolean`, `date`, `timestamp`, `datetime`, `vector`). If stored values cannot convert, the database reports an error and the old column/data remain intact.

Oracle uses a shadow column and `CAST` for type changes on populated columns; a failed conversion drops the shadow column and preserves the original column and data. DB2 runs `REORG TABLE` after `SET DATA TYPE` so the table does not remain in REORG PENDING state.

## Batch object ingestion

`POST /internal/ontology/data/objects/upsert`

```json
{
  "domainId": "crm",
  "className": "customer",
  "objects": [
    {"id": "C001", "name": "Acme", "level": "A"},
    {"id": "C002", "name": "Globex", "level": "B"}
  ]
}
```

Upserts idempotently by the class's declared primary key. Each row may carry a subset of enabled attributes: an existing object updates only the non-key attributes present in that row, and a new object inserts the supplied fields. Unknown or disabled attributes are refused.

`POST /internal/ontology/data/objects/delete`

```json
{
  "domainId": "crm",
  "className": "customer",
  "keys": [{"id": "C002"}]
}
```

Deletes only by explicit primary-key values; condition expressions and empty key lists are not accepted.

## Batch relationship synchronization

`POST /internal/ontology/data/relations/upsert`

`POST /internal/ontology/data/relations/delete`

```json
{
  "domainId": "crm",
  "relations": [
    {
      "relationName": "customer_owns_sales_order",
      "sourceClassName": "customer",
      "sourceId": "C001",
      "targetClassName": "sales_order",
      "targetId": "SO-1001"
    }
  ]
}
```

Relationships follow the ontomap declaration: `n:n` writes an idempotent bridge row, `fk` updates the end that actually holds the foreign key, and `graph` relationships are explicitly refused on relational adapters. Deleting an edge either removes that bridge row or clears the mutable foreign key; endpoint objects remain.

## Receipts and errors

Object/relationship batch responses look like:

```json
{"adapterType":"postgresql","operation":"upsert","requested":2,"affected":2}
```

Errors use the standard shape:

```json
{
  "error": {"code": "DATA_SOURCE_OPERATION_FAILED", "message": "..."},
  "correlationId": "..."
}
```

Callers should use the HTTP status and receipt to decide retries. The platform provides transactional batch writes within one request, idempotent materialization, and a model/DDL failure path that does not silently claim success.
