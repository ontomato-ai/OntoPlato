---
name: ontoplato-capability-builder
description: "Authoritative guide to OntoPlato capability function packages (Actions and MetricViews): # ontomato-python:2 and pure-DSL authoring, sandbox testing, code explanation, query quality checks, dataset-settlement reuse criteria, and the platform-wide Action 3-step loop (save -> trial -> publish)."
compatibility: Node.js 24+
---

# Capability Builder

This skill is the single authoritative specification for OntoPlato capability function packages (Actions and MetricViews), covering package structure, sandbox testing and delivery inside platform generation sessions, code explanation (`explain`), query quality checks (`quality`), dataset-settlement reuse criteria, and the platform-wide Action 3-step lifecycle (`save -> trial -> publish`).

## Runtime modes and connection

- **Platform generation session (sandbox mode)**: the bundled script `node <this-skill>/scripts/generation.mjs <command>` (where `<this-skill>` is the directory containing this `SKILL.md`) relies on host-injected `ONTOMATO_GENERATION_URL` and callback credential `ONTOMATO_EXECUTION_CALLBACK`, and is only available inside an active platform generation session.
- **Outside generation sessions / general administration (including regular page assistants)**: when `ONTOMATO_GENERATION_URL` is not injected (outside a system generation session), do not invoke `generation.mjs`; use the live management page form or call public platform APIs via `ontoplato-app-builder` (`action` / `metric-view` commands) or `ontoplato-workflow-admin` (`action-save`, `action-trial`, `action-reexplain`, `action-publish`, `action-retire`), following the "Action 3-step release lifecycle" below. For MetricViews, follow [Saving and publishing MetricViews outside generation sessions](#saving-and-publishing-metricviews-outside-generation-sessions).
- **Ontology exploration and DSL**: use `ontoplato-query` to explore permitted schema, relationships, and distinct values, and follow its DSL specification when writing read queries.
- **Bundled contracts**: read [Function files](references/function-package.md) and [Query subgraph](references/query-subgraph.md) before authoring any package (both files are mirrored verbatim from the single-source English contracts in `@ontomato/contracts`). Java server paths are never workspace paths.

## Sandbox generation commands

Run `node <this-skill>/scripts/generation.mjs <command> [arguments]` from the workspace root:

| Command | Arguments and purpose |
| --- | --- |
| `source [filePath]` | List draft source files when omitted; pass `filePath` to read that file's full source (e.g., for `explain`). |
| `explain` | Call `explainDraft` to refresh the structured explanation of the current conversation's newest draft when explicitly requested (do not edit source). |
| `helpers` | Return exact Python helper signatures and parameter rules for the current gate, generated from the single `python/query_runtime.py` source. Always run before authoring an Action. |
| `prepare <data.json>` | Validate and stage an Action sandbox fixture `{objDatas, relDatas, vectorDatas}` (`objDatas` items contain `className` and `rows`; `relDatas` items contain `relationName`, `sourceObjId`, `targetObjId`). Stages data only—does not import it into the sandbox yet. |
| `reset` | Clear the Action sandbox and import the fixture staged by `prepare`. Re-run before every independent Action test. |
| `query <dsl.json>` | Execute a DSL query against the Action sandbox to verify write side effects. |
| `test <files...> [--parameters @parameters.json] [--column-labels @labels.json]` | Run a business test with exact file bytes and parameter definitions. MetricView read tests must supply `--column-labels @labels.json`; a parameterless pure-DSL read test accepts a single DSL JSON file. |

## Authoring function packages

Follow [Function files](references/function-package.md) and place all final files under `outputs/` (relative POSIX paths, up to 64 files and 1 MiB total UTF-8; root names `query_runtime.py`, `parameters.json`, `identity.json`, `query-status.json` and the `_uploads/` prefix are reserved):

- **Pure DSL (preferred for parameterless MetricViews)**: submit a single `.json` file (e.g., `outputs/query.json`) containing one DSL object with a nonempty `answer.steps` array whenever DSL expresses the entire calculation. The platform recognizes the pure-DSL entrypoint, derives explanation and column lineage (`returnDef.sourceAnalysis`) deterministically, and executes without starting Python.
- **Python packages (Actions, or MetricViews needing parameters, multi-query merges, or post-processing)**:
  - Entrypoint is `outputs/main.py`, whose **first line must be `# ontomato-python:2`**. Mount supporting `.py` and `.json` templates in the same package directory and read them by relative path.
  - Always run `helpers` before writing an Action to get live runtime signatures; never guess helper names or argument order.
  - Run read queries via `query_runtime.query(dsl)` with one nonempty DSL dictionary; for multi-period trends, fetch the full time range in one query and bucket in the function rather than querying period by period in a loop. Read business inputs from `query_runtime.parameters`; core write helpers are `insert(className, [rowDict, ...])` (the second argument must be a list of object dicts), `update(className, setValues, where)`, and `delete(className, where)` (only `update` and `delete` accept `where`, which must be a condition object such as `{"field":"...","operator":"=","value":...}` or nested `{"operator":"logic","and":[...]}` / `"or"`—never a list or unconditional full-table write).
  - Read functions print one result table as JSON to stdout: `{"answer": rows}`. Output column keys must match `columnLabels` and output lineage. Give every output column a user-language label, using the ontology display name for columns taken directly from an attribute; panels read column headers from here and do not define separate header messages.
  - Only Action write functions may declare `TYPE_FILE` parameters (forbidden on read functions and MetricViews); uploaded files are staged under `_uploads/<paramName>/<sanitizedName>` for that execution only.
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

## Action 3-step release lifecycle (platform-wide authoritative contract)

Whether creating and publishing Actions from the UI, `ontoplato-app-builder`, or `ontoplato-workflow-admin`, always follow the three-step loop (**save draft → sandbox trial → gated publish**):

1. **Save draft (`POST /action/save`)**:
   - Saves the Action as `PENDING_REVIEW`. **Never invent `id` (or `function.id`) on create**—omit `id` so the server generates and returns it, and pass `id` only when editing an existing draft.
   - **Never set `status=PUBLISHED` directly through `/action/save`.**
   - **No manual return classes (`returnDef.classNames`)**: an Action's write scope is derived exclusively from the structured write segments produced by code explanation (parameter `classNames` no longer grant write access), and validated against domain `classDef` (any class absent from the schema fails explanation validation).
   - `/action/save` returns immediately while code explanation is generated asynchronously on `Function` and projected to the Action; an existing ready explanation in the same domain with the same `codeHash` is reused automatically without calling the model again.
2. **Sandbox trial (`POST /action/trial` — sole external trial entry point)**:
   - Targets a saved Action (including `PENDING_REVIEW`) with payload `{ "id": "<actionId>", "sample": { "objDatas": [...], "relDatas": [], "vectorDatas": [] }, "parameters": { ... } }`. Trial and publish prepare the code explanation automatically; if it cannot be generated, that step fails with the reason (rejected with `FUNCTION_EXPLANATION_FAILED`).
   - In one call, the server creates an ephemeral business-database sandbox, loads `sample`, evaluates `submissionCriteria`, executes with `parameters` (**reads follow the caller's own permissions within the sample; writes strictly enforce the explained write classes—matching live authorization identically**), persists a receipt keyed by canonical digest, and tears down the sandbox (**never mutates production data**).
   - Omitting `sample` defaults to an empty sample (pure-computation Python only—no data reads or writes permitted). Actions that read or write classes must provide sample rows under `sample.objDatas` using technical class names (format timestamp samples as `yyyy-MM-dd HH:mm:ss`) along with matching `parameters`. Declare `target` (`{className, keyParameter}`) only for Actions operating on an existing object (it enforces pre-execution existence and readability checks); Actions creating new objects should omit `target` while still supplying a `sample.objDatas` row for the target class so the sandbox table is initialized.
   - A failed trial (`passed=false`) fails the command. If code attempts to write a class omitted from the explanation, both trial and live runs reject it with `"Code explanation did not list this write: <className>"`—there is no manual scope override; run `POST /action/re-explain` to refresh the explanation, or make dynamic write classes explicit in code if repeated explanations still miss them. Common rejection codes: `ACTION_NOT_FOUND`, `FUNCTION_EXPLANATION_FAILED`, `ACTION_TRIAL_INVALID`, `ACTION_TRIAL_FORBIDDEN`, and `ACTION_TRIAL_SANDBOX_UNAVAILABLE`.
   - **Canonical digest and re-trial rule**: trial receipts bind to `(domainId, codeHash, target {className, keyParameter}, parameters [{name, type, classNames}], writeClasses)`, where `codeHash` is the canonical SHA-256 over sorted `function.files` and `writeClasses` is the explained write class set. **Editing any file, target class/key parameter, parameter declaration, or re-explaining to a different write class list invalidates the previous trial** and requires re-running `POST /action/trial`; changing only runtime trial argument values does not invalidate it. `generation.mjs test` inside an authoring session is an independent pre-explanation self-test and does not satisfy `POST /action/trial`.
3. **Publish and retire (`POST /action/setStatus`)**:
   - Publishing (`status: "PUBLISHED"`) enforces two sequential gates:
     1. **Explanation gate**: the explanation must match the current files and pass domain schema write-scope validation; publish prepares it automatically (if it cannot be generated, rejected with `FUNCTION_EXPLANATION_FAILED` and the reason);
     2. **Trial gate**: the latest trial for the current canonical digest passed (untested or stale → `ACTION_TRIAL_REQUIRED`; latest trial failed → `ACTION_TRIAL_FAILED`).
   - **Publish confirmation and write-scope freeze**: both the publish confirmation dialog and action detail display `"This action will only write: …"`. Publishing freezes both the code and that write list for live execution; re-explaining a published action later only flags drift in the UI and **never alters the frozen runtime write scope** (to adopt a new scope, create, trial, and publish a new action).
   - Reading an Action returns `effectiveWriteClasses`, `frozenWriteClasses`, `explainedWriteClasses`, `writeScopeDrift`, `writeScopeDriftDetail`, `trialStatus` (`passed` | `failed` | `notRun`), `trialStatusLabel`, `lastTrialAt`, `lastTrialError`, `publishBlockedCode`, `publishBlockedReason`, `explanationStatus`, and `explanationError` for diagnosing publish blocks.
   - To retire a published Action, transition it to `UNUSED` via `POST /action/setStatus` (retire rather than delete).

## Saving and publishing MetricViews outside generation sessions

Use the `ontoplato-app-builder` script `node <app-builder>/scripts/ontomato.mjs metric-view <command>` (where `<app-builder>` is the directory containing that skill's `SKILL.md`):

1. **Test and save**: `metric-view generate --save @metric.json` first runs the package on live data with each parameter's `value`, and only when every run passes saves it as a draft and prints the definition with its `id`; without `--save` it only tests. To change a saved metric, keep its `id` and `function.id` in the definition (without `id` a second metric is created), then publish it again after saving.
2. **Publish**: `metric-view publish <id> --access <audience>`. The first publication must choose who may use the metric, and the user decides: `domain` grants every member of the domain; `policy:<policyId>` grants only that authorization policy (when the caller may not change authorization policies, the grant waits for an administrator's approval). Later publications keep the existing grants and take no `--access`.
3. **Verify**: `metric-view execute <id> '{"customer_id":"C001"}'`.

Definition rules:

- At the top level write `name`, `description`, and `function`. Do not write `status`, `publicationAccess`, or `sourceObjectTypes`: `publish` decides status and audience, and the platform derives source object types from the code explanation.
- `function.operation` is always `OPERATION_READ`; write `function.files` as described in "Authoring function packages" above, with paths lacking the `outputs/` prefix; each `function.parameters` item has `name`, `type`, `description`, and `value` (the test value).
- **Column labels go in `function.returnDef.columnLabels`**: `{outputKey: label}`, with exactly the function's output column keys, no more and no fewer. Write a user-language label for every output column (using the ontology display name for columns taken directly from an attribute); saving and publishing preserve these labels and sync them into `returnDef.sourceAnalysis`, which panels read directly without defining separate header messages. When omitted, headers fall back to the keys.

Complete example (one parameter; replace class and field names with the real names returned by `schema`):

```json
{
  "name": "Customer order summary",
  "description": "Order count and total order amount of one customer.",
  "function": {
    "name": "customer_order_summary",
    "operation": "OPERATION_READ",
    "parameters": [{"name": "customer_id", "type": "TYPE_STRING", "description": "Customer ID", "value": "C001"}],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nimport json\nfrom query_runtime import query, parameters\n\norder = {\"idx\": 0, \"variable\": \"o\", \"class\": \"sales_order\", \"conditions\": {\"properties\": {\"operator\": \"logic\", \"and\": [\n    {\"field\": \"customer_id\", \"operator\": \"=\", \"value\": parameters[\"customer_id\"]}]}}}\nfields = [{\"variable\": \"o\", \"field\": \"id\", \"function\": \"count\", \"as\": \"order_count\"},\n          {\"variable\": \"o\", \"field\": \"amount\", \"function\": \"sum\", \"as\": \"total_amount\"}]\ndsl = {\"problem\": \"Order count and amount of one customer\", \"answer\": {\"steps\": [\n    {\"graph\": {\"patterns\": [{\"objects\": [order]}], \"pattern_logic\": \"and\"}, \"output\": {\"to_user\": True, \"fields\": fields}}]}}\nprint(json.dumps({\"answer\": query(dsl)}, ensure_ascii=False))\n"
      }
    ],
    "returnDef": {"columnLabels": {"order_count": "Orders", "total_amount": "Total order amount"}}
  }
}
```

## Saving, trialing, and publishing Actions outside generation sessions

Use the `ontoplato-app-builder` script `node <app-builder>/scripts/ontomato.mjs action <command>` and follow the three-step lifecycle above:

1. **Save the draft**: `action save @action.json`. Omit `id` to create; pass `id` to change an existing draft. Check the exact write helper signatures with `action context` first.
2. **Sandbox trial**: `action trial <id> --sample @sample.json --parameters '{"org_id":"e2e-org-1","name":"New name"}'`; the command exits non-zero when `passed` is `false`.
3. **Publish**: `action publish <id>`. A published Action has no role that may execute it until its execute right is granted to the roles that need it in a permission policy (`ontoplato-permission`).

Definition: write `name`, `description`, and an embedded `function` at the top level. An Action that changes an existing object writes `target: {className, keyParameter}` (`keyParameter` names a `TYPE_STRING` parameter declared in `function.parameters`); an Action that creates objects omits `target`. `function.operation` is `OPERATION_WRITE`; write the package as in "Authoring function packages" above, with paths without the `outputs/` prefix, reading inputs from `query_runtime.parameters`. For an Action that drives a Praxis workflow, read `references/praxis-helpers.md` in the `ontoplato-workflow-admin` skill first; never put the platform-injected `ONTOMATO_CALLER_TK` into parameters, logs, ontology objects, or return values.

Complete example (replace class and field names with the real names `schema` returns):

```json
{
  "name": "update_org_name",
  "description": "Rename an organization by key",
  "target": {
    "className": "org",
    "keyParameter": "org_id"
  },
  "function": {
    "name": "update_org_name_fn",
    "description": "Update the organization name",
    "operation": "OPERATION_WRITE",
    "parameters": [
      {
        "name": "org_id",
        "type": "TYPE_STRING",
        "description": "Organization key"
      },
      {
        "name": "name",
        "type": "TYPE_STRING",
        "description": "New organization name"
      }
    ],
    "files": [
      {
        "path": "main.py",
        "content": "# ontomato-python:2\nfrom query_runtime import parameters, update\n\nupdate(\"org\", {\"name\": parameters[\"name\"]}, {\"field\": \"id\", \"operator\": \"=\", \"value\": parameters[\"org_id\"]})\nprint(\"updated\", parameters[\"org_id\"])\n"
      }
    ]
  }
}
```

The trial sample (`--sample`) holds sample rows per class for the sandbox; a vector sample item is `{className, objectId, attrName, text}`:

```json
{
  "objDatas": [
    {
      "className": "org",
      "rows": [
        {
          "id": "e2e-org-1",
          "name": "Sample org"
        }
      ]
    }
  ],
  "relDatas": [],
  "vectorDatas": []
}
```

## Code explanation (`explain`) and query quality (`quality`)

- **Code explanation (`explain`)**: call `source` first to list and read every source file in full, then produce a package-wide structured explanation (`segs` citing file path and line ranges, `operations`, `negativeEffect`, plus `outputColumns` for read functions and optional `joins` when Python associates multiple queries on matching fields). When the user only asks to refresh the current draft's explanation, invoke the `explain` command without modifying source.
- **Program description (`describe`)**: summarize the full program logic (`meaning`) and concise `summary` strictly from the source files without prompt hints.
- **Query quality (`quality`)**: evaluate the result against the user's original wording and execution evidence according to the task's scoring rubric, outputting `conclusion`, numeric `score`, and `fittedQuestion`.

## Delivery (`outputs/result.json`)

At the end of a platform generation session, write a single JSON object to `outputs/result.json`. For Actions and MetricViews, `filePaths` must list every tested file with its `outputs/` prefix (e.g., `["outputs/main.py", "outputs/queries/sales.json"]`), and `parameters` must match the tested array (`[]` when parameterless).

| Task kind | Required `outputs/result.json` fields |
| --- | --- |
| `action` | `filePaths`, `parameters` (array), `name`, `logic`, optional `target` (`{className, keyParameter}`), optional `submissionCriteria` (`operator`, `conditions`, `unrepresentable`) (write scope is derived from code explanation; no manual `classNames` required) |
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
- Backend services exclusively own saving, adoption, publication, bindings, quality records, and permission enforcement; never publish an asset or fabricate receipts inside a generation session.
