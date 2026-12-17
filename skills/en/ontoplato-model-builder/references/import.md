# Writing business data and proposing schema changes

In a hosted session, deliver the proposal and necessary SQL or CSV files, identifying what remains unapplied. For a standalone import configure an authorized business database using [Connection setup](data-sources.md) and choose the relevant command.

```sh
node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json
node <this-skill>/scripts/ontomato.mjs db-import public.paragraph @paragraph.csv [--from <rows>] [--batch <rows>]
node <this-skill>/scripts/ontomato.mjs db-sql @data-fix.sql
```

In standalone CLI runs, this skill writes **business data** only and **holds no DDL authority**; all table creation and schema alterations must be proposed for human or CI review and execution:

1. **Propose schema changes**: run `node <this-skill>/scripts/ontomato.mjs propose-schema @proposal.json`. The payload requires `title`, `rationale`, and `statements` (array of non-empty SQL strings in the `databaseType` dialect), with optional `requestedBy`, `dialect`, and `ontomapChanges`. The command writes `<id>.json` and `<id>.sql` under `proposals/` (or `proposalDir` from `application.yml`) and prints their paths without connecting to the database. Stop here and hand the artifacts to a reviewer; never bypass DDL refusal with `db-sql` or a raw database client.
2. **Import business data (standalone CLI only)**: once the reviewer applies the proposal and tables exist, run `db-import <table> <file>.csv`. The header row must match the table's column names. An unquoted empty field imports as `NULL`; `""` imports as an empty string. Values are written as string literals and cast by the database per column type. Imports append only (no truncate or upsert); primary-key conflicts fail the batch. Use `db-sql` only for non-DDL data fixes.
3. **Align the ontomap**: for newly added tables or columns, extend the current `get-ontomap` output and save with `set-ontomap`. Every class must have exactly one enabled `varchar` primary-key attribute, backed by a non-null unique column.
4. **Verify**: once operators apply the schema and load data on the database side, verify objects and relationships using `ontoplato-query` or `ontoplato-analyst` (in standalone CLI, you can also check row counts and primary keys with a read-only database client first).

Direct script writes support PostgreSQL and MySQL only. For other databases, still generate proposals and CSVs, have operators apply them with native tools, and return to steps 3 and 4.

Convert `ddl.sql` against `ontomap.draft.json` from `ontoplato-book-modeling` into a `propose-schema` proposal for human/CI review and execution; in a platform-hosted session, hand off the proposal and SQL/CSV and apply `set-ontomap` as appropriate (in standalone CLI, follow with `db-import` and `set-ontomap`). Load evidence resources via ingestion or a published Action. Proposal reviewed and applied outside this skill; model, records, and evidence resources verified against `import-map.md`.
