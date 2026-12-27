# Materializing structures, writing business data and proposing custom changes

When the configured relational adapter supports it, a hosted session can call the ontology service without database credentials:

```sh
node <this-skill>/scripts/ontomato.mjs materialize '{"classNames":["public.paragraph"],"relationshipNames":[]}'
node <this-skill>/scripts/ontomato.mjs migrate '{"operations":[{"kind":"rename_column","className":"public.paragraph","attributeName":"title","newName":"paragraph_title"}]}'
node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json
node <this-skill>/scripts/ontomato.mjs db-import public.paragraph @paragraph.csv [--from <rows>] [--batch <rows>]
node <this-skill>/scripts/ontomato.mjs db-sql @data-fix.sql
```

`materialize` only creates missing tables, missing nullable columns and `n:n` bridge tables from the saved model; it never drops unknown tables/columns or changes existing column types. `migrate` executes only caller-named technical renames or type changes. Ordinary ontology saves remain metadata-only. Treat `createdTables`, `addedColumns`, `createdRelationshipTables`, and `applied` in the service receipt as the only evidence that DDL ran; never claim partial success when database permissions or value conversion fail.

1. **Save the model, then materialize explicitly**: inspect classes, enabled attributes and relationships with `get-ontomap`, then call `materialize` for the named classes/relationships. The shared JDBC base currently supports PostgreSQL, MySQL/MariaDB, SQL Server, DuckDB, GaussDB/openGauss, Oracle, Dameng DM8 and IBM DB2; another adapter returning `DATA_ADAPTER_CAPABILITY_UNSUPPORTED` must not be bypassed with a direct connection.
2. **Migrate names or types explicitly**: before a technical class/attribute rename or column type change, ensure no product reference blocks it, then call `migrate`. Renames update relationship fields and Interface mappings; conversion runs in the database and a value that cannot convert fails the migration while leaving the old column and data intact.
3. **Write synchronized objects in batches**: Gewu's sync engine and other internal ingestion callers use `/internal/ontology/data/objects/upsert`, `/objects/delete`, `/relations/upsert`, and `/relations/delete` with `domainId` and the platform service token. They never send raw SQL or target database credentials. A standalone CLI may still use `db-import` after an operator applies schema changes; it appends only and fails on primary-key conflicts.
4. **Propose unsupported or custom changes**: `propose-schema` takes required `title`, `rationale`, and `statements` plus optional `requestedBy`, `dialect`, and `ontomapChanges`. It writes `<id>.json` and `<id>.sql` under `proposals/` without connecting to the database. Hand the artifacts to a reviewer and state what remains unapplied.
5. **Verify**: query the objects and relationships through `ontoplato-query` or `ontoplato-analyst` after materialization/ingestion. To confirm Object browser and Q&A visibility, also check the caller's data permissions.

Standalone `db-import` and `db-sql` support PostgreSQL and MySQL only. Platform materialization and ingestion keep target credentials in the single data-adapter configuration and create no `_datagov_*` ledger tables, forced `object_id`, or relationship query views.

Convert `ddl.sql` against `ontomap.draft.json` from `ontoplato-book-modeling` into one of these paths. Evidence resources still use ingestion or a published Action, never raw SQL.
