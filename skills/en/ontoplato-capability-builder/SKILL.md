---
name: ontoplato-capability-builder
description: "Turn a business counting rule into a reusable metric, or turn a business operation such as creating, updating, submitting, or writing back an approval into an executable action: find existing metrics and actions, then write, trial, save, publish, and verify them. Also handles host-assigned generation, code explanation, quality review, and dataset reuse decisions. Use ontoplato-query only to look up existing metrics, ontoplato-workflow-operator to run existing actions or to-do items, and ontoplato-workflow-admin for multi-step approval processes."
compatibility: Node.js 24+
---

# Capability Builder

Identify the question, business change and requested stage. Look for a reusable metric with the right grain, population, time window and calculation. Use `ontoplato-query` to answer with an existing metric. For a business write, design an Action around the target, preconditions, expected changes and records that should remain unchanged. Use `ontoplato-workflow-admin` for multi-step approvals. Interfaces define no read or write methods: MetricViews query an Interface directly in Functions/DSL, while Actions connect through Interface `actionDefs` and per-implementation `actions` mappings.

## Two paths; do not mix them

`<this-skill>` is this skill’s directory. Follow the host task and actual tool receipts. A callback URL in the sandbox does not establish access for this run. In hosted sessions, use Node.js to process command output as JSON and `$TMPDIR` for temporary files.

- **Day-to-day maintenance: `capability.mjs`**. Application building, ordinary configuration in workbench conversations, and standalone development all use `node <this-skill>/scripts/capability.mjs <command>`. Write the package into the definition's `function.files`, with paths that have no `outputs/` prefix.
  - Lookup: for an exact published name, use `action get --name "Action name"` or `metric-view get --name "Metric name"` without guessing a class. Use `get <id>` for known IDs or duplicate names. Use `find <class> [question]` only when you know just the business object.
  - Actions follow `save -> trial -> publish`; see [Action commands and example](references/actions.md). Check `action context` for current helper signatures before writing. Published Action code is frozen: to change code, omit the ID to save a new draft, then trial it and publish.
  - When a user attaches a file in an Agent conversation and asks to run a file Action, check its parameters and file permissions first. The runtime shows the exact attachment path, such as `inputs/guide.md`. From the `work/` directory, pass it as `../inputs/guide.md`: `action execute <id> '<parameter JSON>' --file ../inputs/guide.md`. Bind multiple files in the Action's declared `TYPE_FILE` parameter order. Do not forward files from another conversation or guess paths.
  - MetricViews follow `generate [--save] -> publish -> execute`; see [MetricView commands and example](references/metrics.md). `generate` first trials on live data and saves a draft only with `--save`. To change a published metric, keep its ID, save, and publish again.
  - Stop at the draft for a draft-only request.
- **Host-assigned generation sessions: `generation.mjs`**. Only when the host explicitly assigns generation, explanation, quality review, or dataset settlement to this run, use the sandbox commands in [Dedicated generation sessions](#dedicated-generation-sessions) below, keep source files under `outputs/`, and write `outputs/result.json` for the host to process. Do not save or publish with `capability.mjs` inside a generation session. Generation tests do not replace the formal trial of a saved Action.
- **Performing real business work**. Follow `ontoplato-workflow-operator` to distinguish standalone Actions from current work items. Never execute live business work to verify a definition.
- **Ontology exploration and DSL**: use `ontoplato-query` to explore permitted schema, relationships, and distinct values, and follow its DSL specification when writing read queries.
- **Bundled contracts**: read [Function files](references/function-package.md) and [Query subgraph](references/query-subgraph.md) before authoring any package (both files are mirrored verbatim from the single-source English contracts in `@ontomato/contracts`). Java server paths are never workspace paths.

### Permissions and limits

- `action context`, `metric-view context`, and `metric-view generate` (including the trial part of `--save`) only read data and trial under the current identity. In platform conversations they run through the application-building channel; a conversation without the App Builder skill mounted gets 403 "The App Builder skill is required". That is a limit of the current conversation entry, not a missing account permission: ask the user to do this in application building.
- The service decides writes such as `save`, `publish`, `retire`, and `delete` under the current identity: they need the matching management operation permission, and changing someone else's existing definition also needs edit rights on it. For a metric's first-publication audience see [MetricView commands](references/metrics.md); grant an Action's execution right to the roles that use it with `ontoplato-permission`.

## Check the requested outcome

For definition lookups, answer from the fields returned by `get`. Treat explanation notes as advisory unless checked against the current schema. Before changing Action code, distinguish drafts from published definitions and choose the trial target using [Action commands](references/actions.md). For publication, use the service’s `trialStatus`, `publishBlockedReason` and `effectiveWriteClasses` for trial status and write scope. Verify audience access separately with `ontoplato-permission`.

## Explaining Results and Blockers

Explain in business language: what counting rule a metric applies to which business objects and by which dimensions; which business records an action changes, how, and under what conditions it can run; whether it is a draft, trialed, or published, and who can use it where. Leave out MetricView, Action, function package, DSL, `callInterface`, `# ontomato-python:2`, `trialStatus`, technical class names, and internal IDs unless the user explicitly asks for technical details.

When something cannot be done, first report the completed steps (such as a saved draft or trial result), then classify the failure by the HTTP status, `code`, `message`, and `params` in the error. Do not guess, and do not pass along `detail`, HTML, or stack traces:

- **Trial failed or publication blocked**: The definition, sample, or business condition needs fixing; correct it from `publishBlockedReason` or the error and rerun. This is not a platform limitation.
- **Missing business object, field, or link**: Say what is missing. A user who can model continues with `ontoplato-model-builder`; otherwise ask them to contact the domain's data modeling owner.
- **Insufficient permission (403, apart from the application-building channel limit above)**: Name the missing permission from the structured 403 and follow "Read a refusal and point to the right person" in `ontoplato-permission` to tell whether to ask the object's author or the domain administrator.
- **One-off failure or runtime limit**: For a 5xx, timeout, expired credential, bad argument, or restricted sandbox network access, say plainly that this attempt failed and what limited it; do not call it a platform limitation. Only after this skill and `ontoplato-product-guide` confirm the current version truly lacks the capability (for example, a transaction shared across actions) use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.

## Authoring function packages

Follow [Function files](references/function-package.md). A package uses relative POSIX paths, up to 64 files and 1 MiB total UTF-8; root names `query_runtime.py`, `parameters.json`, `identity.json`, `query-status.json` and the `_uploads/` prefix are reserved. Paths below use the generation session's `outputs/`; drop the `outputs/` prefix when writing `function.files` for day-to-day maintenance:

- **Pure DSL (preferred for parameterless MetricViews)**: submit a single `.json` file (e.g., `outputs/query.json`) containing one DSL object with a nonempty `answer.steps` array whenever DSL expresses the entire calculation. The platform recognizes the pure-DSL entrypoint, derives explanation and column lineage (`returnDef.sourceAnalysis`) deterministically, and executes without starting Python.
- **Python packages (Actions, or MetricViews needing parameters, multi-query merges, or post-processing)**:
  - Entrypoint is `outputs/main.py`, whose **first line must be `# ontomato-python:2`**. Mount supporting `.py` and `.json` templates in the same package directory and read them by relative path.
  - Check current Action helper signatures before writing: `action context` for day-to-day maintenance, `generation.mjs helpers` in a generation session.
  - Run read queries via `query_runtime.query(dsl)` with one nonempty DSL dictionary; for multi-period trends, fetch the full time range in one query and bucket in the function rather than querying period by period in a loop. Read business inputs from `query_runtime.parameters`; core write helpers are `insert(className, [rowDict, ...])` (the second argument must be a list of object dicts), `update(className, setValues, where)`, and `delete(className, where)` (only `update` and `delete` accept `where`, which must be a condition object such as `{"field":"...","operator":"=","value":...}` or nested `{"operator":"logic","and":[...]}` / `"or"`—never a list or unconditional full-table write).
  - When a write Action maintains a knowledge document for an object attribute, use `query_runtime.knowledge_bind_attribute(...)` to link an existing document and `query_runtime.knowledge_append_attribute(...)` to append one Markdown section and publish a new version. See [Function files](references/function-package.md) for signatures, permissions, idempotency and trial behavior. Knowledge-base and ontology writes do not share a transaction.
  - Read functions print one result table as JSON to stdout: `{"answer": rows}`. Output column keys must match `columnLabels` and output lineage. Give every output column a user-language label, using the ontology display name for columns taken directly from an attribute; panels read column headers from here and do not define separate header messages.
  - Only Action write functions may declare `TYPE_FILE` parameters (forbidden on read functions and MetricViews); uploaded files are staged under `_uploads/<paramName>/<sanitizedName>` for that execution only.
- **Interface queries and dispatch**:
  - A MetricView does not bind to Interface methods. Pure DSL or parameterized Python Functions may put an Interface name in an object node's `class`; queries expand over same-source implementations. Project `__ontomato_interface`, `__ontomato_class`, and `__ontomato_key` when concrete object identity is needed. See `ontoplato-query` for the complete DSL rules.
  - An Action dispatches an Interface action with `query_runtime.callInterface(interface_key, action_key, class_name, object_key=None, arguments=None)` inside an Action execution context only. See [Function files](references/function-package.md#interface-action-dispatch) for signature, permissions, recursion limits, and the no-shared-transaction rule; see [Action commands](references/actions.md#implementing-an-interface-action-contract) for mappings.
  - `callInterface` preserves the interactive login token or background API key inside the host callback bridge for the nested Action's Praxis calls. Never read, print, or manually forward `ONTOMATO_CALLER_TK` or caller credential headers from Action code.
  - An Action intended for an Interface implementation mapping must declare `objectKey` first with type `TYPE_STRING` (nullable), be a write Action with automatic approval mode, declare no `TYPE_FILE` parameter, and match the Interface `actionDefs` parameter names, types, and order exactly. The implementation map is stored in ontomap `interfaceImplementations[].actions`, not inside the Action JSON.

## Dedicated generation sessions

Use the following commands only for host-assigned generation sandbox tasks.

### Sandbox generation commands

Run `node <this-skill>/scripts/generation.mjs <command> [arguments]` from the workspace root:

| Command | Arguments and purpose |
| --- | --- |
| `source [filePath]` | List draft source files when omitted; pass `filePath` to read that file's full source (e.g., for `explain`). |
| `helpers` | Return exact Python helper signatures and parameter rules for the current gate, generated from the single `python/query_runtime.py` source. Always run before authoring an Action. |
| `prepare <data.json>` | Validate and stage an Action sandbox fixture `{objDatas, relDatas, vectorDatas}` (`objDatas` items contain `className` and `rows`; `relDatas` items contain `relationName`, `sourceObjId`, `targetObjId`). Stages data only—does not import it into the sandbox yet. |
| `reset` | Clear the Action sandbox and import the fixture staged by `prepare`. Re-run before every independent Action test. |
| `query <dsl.json>` | Execute a DSL query against the Action sandbox to verify write side effects. |
| `test <files...> [--parameters @parameters.json] [--column-labels @labels.json]` | Run a business test with exact file bytes and parameter definitions. MetricView read tests must supply `--column-labels @labels.json`; a parameterless pure-DSL read test accepts a single DSL JSON file. |

- **Retest after every change**: whenever any source file, parameter definition, or column label changes, re-run `test` with the exact final files and inputs.

```bash
# Parameterless pure-DSL MetricView sandbox test
node <this-skill>/scripts/generation.mjs test outputs/query.json --column-labels @labels.json

# Parameterized Python MetricView sandbox test
node <this-skill>/scripts/generation.mjs test outputs/main.py outputs/queries/sales.json --parameters @parameters.json --column-labels @labels.json

# Action sandbox test (prepare + reset, then test + query to verify side effects)
node <this-skill>/scripts/generation.mjs prepare sample.json
node <this-skill>/scripts/generation.mjs reset
node <this-skill>/scripts/generation.mjs test outputs/main.py --parameters @parameters.json
node <this-skill>/scripts/generation.mjs query verify-dsl.json
```

`parameters.json` is an array of typed parameter definitions with test values (e.g., `[{"name":"limit","type":"TYPE_NUMBER","value":10}]`); `labels.json` maps each final output column key to a label in the reader's language.

## Code explanation (`explain`) and query quality (`quality`)

- **Code explanation (`explain`)**: call `source` first to list and read every source file in full, then produce a package-wide structured explanation (`segs` citing file path and line ranges, `operations`, `negativeEffect`, plus `outputColumns` for read functions and optional `joins` when Python associates multiple queries on matching fields).
- **Program description (`describe`)**: summarize the full program logic (`meaning`) and concise `summary` strictly from the source files without prompt hints.
- **Query quality (`quality`)**: evaluate the result against the user's original wording and execution evidence according to the task's scoring rubric, outputting `conclusion`, numeric `score`, and `fittedQuestion`.

## Delivery (`outputs/result.json`)

At the end of a platform generation session, write a single JSON object to `outputs/result.json`. For Actions and MetricViews, `filePaths` must list every tested file with its `outputs/` prefix (e.g., `["outputs/main.py", "outputs/queries/sales.json"]`), and `parameters` must match the tested array (`[]` when parameterless).

| Task kind | Required `outputs/result.json` fields |
| --- | --- |
| `action` | `filePaths`, `parameters` (array), `name`, `logic`, optional `target` (`{className, keyParameter}`), optional `submissionCriteria` (`operator`, `conditions`, `unrepresentable`) (write scope is derived from code explanation; no manual `classNames` required; `CALL_INTERFACE` does not merge nested Action write classes into the outer Action) |
| `metricview` | `filePaths`, `parameters`, `columnLabels`, `name`, `logic` |
| `explain` | `segs`, `operations`, `negativeEffect`, `outputColumns` for read functions (and optional `joins` when Python associates queries) |
| `describe` | `meaning` (complete program logic), `summary` |
| `quality` | `conclusion`, numeric `score`, `fittedQuestion` |

## Dataset settlement (MetricView reuse criteria)

Apply these criteria only when the host explicitly designates a **dataset-settlement** task:

1. Search published MetricViews via `ontoplato-query` and inspect candidate definitions, current `revision`, and parameter schemas.
2. Compare the complete requested business logic: **grain, population/object scope, filter predicates, time semantics, denominators, and null handling**—coincidentally matching preview numbers do not prove equivalence.
3. **Reuse when fully equivalent**: write `{"kind":"reuse","metricId":"...","revision":"...","parameters":{...}}` to `outputs/result.json` and do not author a new package.
4. **Create otherwise**: author and business-test the final package as above, writing `"kind": "create"` alongside `filePaths`, `parameters`, `columnLabels`, `name`, and `logic` in `outputs/result.json`.

Hard constraints:

- Perform all business grouping, aggregation, pivoting, and statistical computation inside the MetricView package (chart cards only select columns and apply display sorting/formatting).
- Never call another metric from inside a Function; never substitute row counts for zero, missing, or non-numeric values.
- Never call `callInterface` from a MetricView or read Function. Actions have no shared transaction, so never assume a failed call rolls back writes already committed.
- Backend services exclusively own saving, adoption, publication, bindings, quality records, and permission enforcement; never publish an asset or fabricate receipts inside a generation session.
