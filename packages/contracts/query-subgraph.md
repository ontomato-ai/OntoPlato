# Query source subgraph

`DatasetPayload.sourceAnalysis` is one `QuerySubgraph`, exported from
`@ontomato/contracts/query-subgraph`. Java owns the accepted analysis, bound to the
dataset execution receipt and exact recipe. The same graph supplies permission
dependencies and the renderer; there is no second display graph or permission verdict from an agent.

Current dataset outputs carry this graph. Historical snapshots may omit it.
Initial class scope remains `classNames`.

## Rendering and identity

- `queries` identifies DSL query occurrences when the graph is derived from DSL.
  For a Python [Function](function-package.md), Java merges each executed (or
  statically parsed) DSL query's classes, fields, ontology `relation` edges and
  `filters` into the graph without copying internal DSL operations or outputs,
  attaches validated cross-query `join` edges, and converts accepted output column
  sources and transformations into operations and final output nodes.
- `nodes` contains class occurrences (query, class and variable), extracted fields,
  operations and final output columns. Repeated classes/self joins have different
  IDs. Node/edge/filter/query IDs are unique within the graph, not ontology IDs.
- `contains` edges attach each field to exactly one class occurrence.
- `relation` edges carry ontology relationship name/type, label (relationship
  description from domain metadata, falling back to internal `name`), direction
  and hop bounds. Null maximum means unbounded; direction is relative to
  source/target. Both endpoints must be `class` nodes in the same `queryId`.
- `join` edges connect two `class` nodes (typically across different queries)
  associated in Python code rather than via an ontology relationship. Each `join`
  edge carries canonical `sourceAttr` and `targetAttr` plus a display `label`
  derived from schema attribute labels (`<sourceAttr label> = <targetAttr label>`).
  `join` edges are display-only and never alter column permission masking.
- `dependency` edges connect fields/operations to operations/outputs. `value` is
  a value dependency; `group`, `filter`, `join` identify other contributions.
  Grouping and aggregation are explicit operation nodes, not inferred by the UI.
- `filters` supplies ready-to-display labels/expressions and target IDs. It includes
  predicates even when their fields are not final output values.
- Output node `key` matches a dataset column key; each output has exactly one value
  predecessor. A multi-source output points to an operation with multiple inputs.
- Cross-query Python operations have `queryId: null`. Constants have no inputs;
  `unknown` denotes unresolved lineage and is not permission evidence.

The frontend lays out and renders these nodes, edges and labels directly. It does
not parse Python/DSL, infer relationships, compute hop counts, or reconstruct
output lineage. It may group graph elements visually but cannot change meaning.
No raw rows, credentials or unrestricted diagnostic output belong in this object.

## Validation boundary

The Zod structural shape generates `src/query-subgraph.schema.json` using
`pnpm --filter @ontomato/contracts generate:query-subgraph`. Java packages that
same generated schema and validates it using existing Fastjson2. Reference,
ownership, hop-range, unique-output and dependency-cycle checks run in both
`querySubgraphIssues` and `QuerySubgraphContract`; shared fixtures keep them aligned.
Java reads the graph only through that structural and reference validation: it does not
resolve ontology references, derive execution provenance or apply user permissions from it.

New saved read Functions keep the accepted subgraph in
`returnDef.sourceAnalysis`. Java uses it to mask final columns and verify their
keys against the actual rows.

`examples/query-subgraphs.json` contains `singleDsl` (relation, filter, grouping,
aggregation) and `pythonMerge` (two queries, join and derived output). Both are
invented examples; labels are already prepared for display.

Historical v1 datasets can retain their declared output keys and omit source
analysis. For current outputs Java derives pure DSL sources directly. For
one-shot Python deliveries it validates output sources using the files, the
DSL queries actually executed and the returned column keys. Delivery authors
supply column labels in the reader's language.
