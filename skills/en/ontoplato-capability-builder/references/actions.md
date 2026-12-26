# Saving, trialing, and publishing Actions outside generation sessions

Use this skill's script `node <this-skill>/scripts/capability.mjs action <command>` and stop at the requested stage:

1. **Save a draft**. Check the current write helper signatures with `action context`, then save with `action save @action.json`. Use the current status to choose the ID.

   - For a new Action or a code change to a published Action, omit `id` and `function.id`. Use the newly returned Action ID for the trial. Publication freezes the source files even if the affected classes stay the same.
   - When editing a draft, keep its ID. For supported metadata changes such as renaming a published Action, keep the original ID and report the status returned by the service. This does not create a draft.
2. **Sandbox trial**: `action trial <id> --sample @sample.json --parameters '{"org_id":"e2e-org-1","name":"New name"}'`; the command exits non-zero when `passed` is `false`.
3. **Publish**. Use `action publish <id>` for a requested release. Use `action retire <id>` only for a requested retirement, preserving history.

## Choose the trial data

Include every class read or written in `sample.objDatas` using its technical name. Supply matching inputs in `parameters`. For an existing object include the target key, relevant preconditions and records expected to change. For creation omit `target` but include sample rows for the destination class to establish its sandbox table. Format timestamps as `yyyy-MM-dd HH:mm:ss`. Omit the sample only for pure computation without reads or writes.

Use `action get <id>` for explanation, trial and publication status. The platform derives the write scope. If it misses a write, check the code and `explanationError` and use `action re-explain --id <id>` as needed.

## Run file Actions in Agent conversations

Files the user attaches to the current conversation are stored under `inputs/`; the attachment note provides the exact path. From the `work/` directory, prefix that path with `../`. To run a published Action the current user may execute, pass the path with `--file`. Bind multiple files in the declared `TYPE_FILE` parameter order. The host still checks Action grants, file limits and parameters, and executes under the current conversation caller. Do not guess paths, use files from another conversation, or read or forward caller credentials.

```bash
node <this-skill>/scripts/capability.mjs action execute <actionId> '{"space_id":"space-1","title":"Uploaded guide","idempotency_key":"upload-1"}' --file ../inputs/guide.md
```

Definition: write `name`, `description`, and an embedded `function` at the top level. An Action that changes an existing object writes `target: {className, keyParameter}` (`keyParameter` names a `TYPE_STRING` parameter declared in `function.parameters`); an Action that creates objects omits `target`. `function.operation` is `OPERATION_WRITE`; write the package as in "Authoring function packages" above, with paths without the `outputs/` prefix, reading inputs from `query_runtime.parameters`. For an Action that drives a Praxis workflow, read `references/praxis-helpers.md` in the `ontoplato-workflow-admin` skill first. The host binds either an interactive login token or a background API key and injects a per-execution `ONTOMATO_CALLER_TK` callback token; never put that token or any original caller credential into parameters, logs, ontology objects, or return values. When an Action calls external or private-network HTTP/HTTPS services, it must honor the runtime-injected `HTTP_PROXY`/`HTTPS_PROXY` environment variables—never disable proxies explicitly (for example `urllib.request.ProxyHandler({})`, `requests` `trust_env=False`, or `proxies={}`), because isolated sandboxes have no direct network route and the platform does not perform transparent interception; rules without HTTP method restrictions pass HTTPS verbatim via `CONNECT`, so custom private CA verification (`cafile` / `verify`) works unmodified.

## Writing to the knowledge base

A write Action can call `query_runtime.knowledge_upload(...)` for a staged `TYPE_FILE`, `query_runtime.knowledge_bind_attribute(...)` to link an existing document to one object-instance attribute, or `query_runtime.knowledge_append_attribute(...)` to append one Markdown section to that linked active document. The host preserves the caller's identity and checks object, attribute, knowledge-space and document permissions; Action code must not read or forward credentials. Knowledge document writes have no shared transaction with ontology writes, so keep retries idempotent. Action trials return simulated knowledge receipts and never write to a live knowledge space. See [Function files](function-package.md#bind-and-append-to-an-object-attributes-knowledge-document) for signatures and return behavior.

## Implementing an Interface Action contract

Interface Action contracts and concrete Actions are maintained separately:

- `interfaceDefs[].actionDefs` on the Interface declares the Action name, required flag, and parameter contract.
- `interfaceImplementations[].actions` on each implementing class maps an `actionDef` name to a concrete Action ID.
- The Action JSON contains no "implements Interface method" field. The mapping belongs to ontomap and is saved through modeling workflow or the Interface maintenance UI.

To be mapped as an Interface Action implementation, an Action must satisfy all of these conditions:

1. `function.operation` is `OPERATION_WRITE`, and it is published for live dispatch.
2. Its approval mode is automatic; human approval or two-key approval Actions cannot be mapped.
3. It declares no `TYPE_FILE` parameters.
4. The first entry in `function.parameters` is exactly `{"name":"objectKey","type":"TYPE_STRING"}`. `objectKey` may be `null` / `None`; the concrete Action's Python logic decides whether a null key is valid, such as during object creation.
5. All remaining parameter names, types, and order exactly match the corresponding `actionDef.parameters`. Explicit parameter remapping is not supported in this iteration.

An outer Action dispatches through the Interface contract by calling the helper from Python:

```python
from query_runtime import callInterface, parameters

result = callInterface(
    "Facility",
    "ensureAlert",
    "airport",
    object_key=None,
    arguments={"severity": parameters["severity"]},
)
created = result.get("answer")
```

- `interface_key`, `action_key`, and `class_name` are required nonempty names for the Interface, `actionDefs` entry, and concrete implementing class.
- Pass `object_key` separately as a string or `None`. `arguments` contains only the remaining contract parameters, must include every argument name, and must not contain `objectKey`.
- The platform resolves the mapped concrete Action and runs it through the normal Action execution path. The nested Action retains its own execution permission, publication state, preconditions, frozen write scope, sandbox/trial target, timeout, and audit; the outer Action never inherits inner write permission.
- The host callback bridge preserves the original caller credential (interactive login token or background API key) for the nested Action's Praxis calls without exposing the credential to Action code. Never read, print, or manually forward `ONTOMATO_CALLER_TK` or caller credential headers.
- The helper is allowed only inside an Action execution context; MetricViews and read Functions cannot call `callInterface`.
- Recursive cycles are rejected and maximum nested depth is 8.
- There is no shared transaction across Actions. A failed later step fails the whole Action, but earlier committed outer or nested writes are not rolled back; creation flows must be idempotent in business logic.
- Code explanations use a `CALL_INTERFACE` segment with `interfaceKey`, `actionKey`, and optional `className`. Derived definitions do not merge the nested Action's concrete write classes into the outer Action's `affects` / `objects` write scope.

For low-level source operation debugging, the HTTP body is:

```json
{
  "interfaceKey": "Facility",
  "actionKey": "ensureAlert",
  "className": "airport",
  "objectKey": null,
  "arguments": {
    "severity": "high"
  }
}
```

The endpoint is `POST /writeFunctionOperation/callInterface`. `query_runtime.callInterface` returns the nested execution data containing `result` (the original JSON string), `affects`, and `spendTime`; when `result` is a JSON object containing `answer`, the parsed value is also returned under `answer`, for example to read a newly created `objectKey`.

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
