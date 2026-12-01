---
name: ontoplato-capability-builder
description: Build, sandbox-test, explain, and quality-check OntoPlato capability function packages (Actions and MetricViews) using ontology-owned validation.
compatibility: Requires Node.js 24 or newer. Generation sandbox commands require host-injected ONTOMATO_GENERATION_URL and callback credentials; outside the platform, use public Action/MetricView APIs.
---

# OntoPlato Capability Builder

> Sandbox generation commands (`source`, `explain`, `test`, `prepare`, `reset`, `query`, `helpers`) require an active platform generation session (`ONTOMATO_GENERATION_URL` and session callback credentials). Outside the platform, use the public `action` / `metric-view` commands in `ontoplato-app-builder`.

Run `node <this-skill>/scripts/generation.mjs <command> [arguments]` from the workspace root (where `<this-skill>` is the directory this SKILL.md is in). Follow the bundled [Function files](references/function-package.md) and [Query subgraph](references/query-subgraph.md) contracts. Use `ontoplato-query` to explore permitted schema, relationships, and distinct values, and follow its DSL section when writing read queries. Java paths are never workspace paths.

## Commands

| Command | Use |
| --- | --- |
| `source [filePath]` | List the source files and their line counts. Supply a path from the list to read that file for explanation. |
| `explain` | Refresh the structured explanation of the current conversation's newest draft, when the user asks for it (do not edit the action). |
| `test outputs/main.py [supporting files...] --parameters @parameters.json [--column-labels @labels.json]` | Test the exact files and parameter definitions. For a read test (MetricView), also pass `--column-labels @labels.json`. A single parameterless DSL JSON file is accepted for a read test. |
| `prepare data.json` | Validate Action sandbox fixture `{objDatas,relDatas,vectorDatas}`; object groups contain `className` and `rows`, relationships contain `relationName`/`sourceObjId`/`targetObjId`. |
| `reset` | Clear the Action sandbox and import the prepared fixture. Repeat before independent Action tests. |
| `query dsl.json` | Query the Action sandbox to verify side effects. |
| `helpers` | Return the exact Python helper signatures and parameter rules for the current gate, generated from the single `python/query_runtime.py` source. |

## Authoring function packages

- Follow [Function files](references/function-package.md) and write final files under `outputs/`.
- **DSL only (preferred for parameterless MetricViews):** submit one DSL JSON file (for example `outputs/query.json`) whenever DSL expresses the entire calculation.
- **Python packages (Actions or parameterized/computed MetricViews):** write `outputs/main.py` starting with `# ontomato-python:2` and list every supporting file. Run `helpers` before writing an Action to get exact runtime signatures. Use `query_runtime.query(dsl)` with one nonempty DSL dictionary for reads, read business inputs from `query_runtime.parameters`, and remember only `update` and `delete` take a `where` argument.
- Always retest after changing execution inputs.

```sh
# Parameterless DSL MetricView test
node <this-skill>/scripts/generation.mjs test outputs/query.json --column-labels @labels.json

# Parameterized Python MetricView test
node <this-skill>/scripts/generation.mjs test outputs/main.py outputs/queries/sales.json --parameters @parameters.json --column-labels @labels.json

# Action test
node <this-skill>/scripts/generation.mjs test outputs/main.py --parameters @parameters.json
```

`parameters.json` is an array of typed definitions with test values. `labels.json` maps each final output key to a label in the reader's language.

## Delivery (`outputs/result.json`)

Write one JSON object to `outputs/result.json`. For Actions and MetricViews, `filePaths` lists every tested file with its `outputs/` prefix (for example `["outputs/main.py", "outputs/queries/sales.json"]`), and `parameters` is the exact tested array (or `[]` when parameterless).

| Kind | Result fields |
| --- | --- |
| `action` | `filePaths`, `parameters` (array), `classNames` (nonempty array), `name`, `logic`, optional `target` (`{className, keyParameter}`), optional `submissionCriteria` (`operator`, `conditions`, `unrepresentable`) |
| `metricview` | `filePaths`, `parameters`, `columnLabels`, `name`, `logic` |
| `explain` | `segs`, `operations`, `negativeEffect`, and read-function `outputColumns` (read source first) |
| `describe` | `meaning` (the complete program logic), `summary` |
| `quality` | `conclusion`, numeric `score`, `fittedQuestion` (preserve scoring rules in the task definition) |

## Dataset settlement (MetricView reuse)

Only when the host explicitly identifies a **dataset-settlement** task: first search published metrics with `ontoplato-query`. Compare the complete requested logic (grain, scope, filters, time semantics, denominators, and null handling — matching preview numbers do not establish equivalence). Read a matching metric's current revision and parameter definitions. If equivalent, write `{"kind":"reuse","metricId":"...","revision":"...","parameters":{...}}` to `outputs/result.json` and do not create a new package.

Otherwise generate and business-test the final package as above, and write `kind: "create"` alongside `filePaths`, `parameters`, `columnLabels`, `name`, and `logic`. Include grouping, aggregation, pivot, and chart statistics inside the package; a card only selects output fields and renders them. Do not call another metric from a Function, and do not substitute row counts for zero, missing, or nonnumeric results. Java alone owns saving, adoption, publication, bindings, quality records, and permissions; never publish an asset or fabricate a receipt yourself.
