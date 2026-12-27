# Function files

Read and write Functions store `files` as a nonempty array of `{path, content}`
objects and declare their inputs in top-level `parameters`. Both use `main.py`
with `# ontomato-python:2` on the first line. Supporting Python and JSON files
are mounted in the same working directory. Paths use relative POSIX syntax.
Each path must be unique, with no empty, dot or parent segments, backslashes,
colons or control characters. The platform reserves `query_runtime.py`,
`parameters.json`, `identity.json` and `query-status.json` at the root, as well
as the `_uploads/` directory prefix used for runtime-staged Action file inputs.
The bundle can contain up to 64 files and 1 MiB of UTF-8 content in total.
Action write functions may declare `TYPE_FILE` parameters (disallowed on read
Functions and MetricViews); uploaded files default to 500 MiB per file
(configurable via `ACTION_FILE_MAX_MIB` / `ACTION_FILES_TOTAL_MAX_MIB`) and are
streamed to `_uploads/<paramName>/<sanitizedName>` for that execution only
(prefer chunked reads for large files to stay within sandbox memory limits).
Functions and Actions run inside a network-isolated sandbox: any external or
private-network HTTP/HTTPS call must honor the injected `HTTP_PROXY` /
`HTTPS_PROXY` environment variables (never disable proxies via
`urllib.request.ProxyHandler({})`, `requests` `trust_env=False`, or
`proxies={}`), and must be permitted by Sandbox egress policy (private IPs outside the
deployment's own container subnets require `allowPrivateNetworks` at deployment
level, while the deployment's own container subnets remain permanently blocked;
rules without HTTP method restrictions forward HTTPS verbatim over `CONNECT`,
preserving custom private CA verification).

For a parameterless DSL query, submit a single `.json` file with one DSL object
and a nonempty `answer.steps` array. Java stores it as `query.json` and adds
its standard `main.py`. Java recognizes the pure DSL case by the exact
standard entrypoint, derives its explanation and column sources directly, and
can run the DSL without starting Python.

## Python queries

Store DSL in JSON files when the program uses it as a template. Python may
fill in declared business parameter values, then run the DSL through
`query_runtime.query(dsl)`. Pass one nonempty DSL dictionary per call and use
the returned row array. Read Functions return one table as `{"answer": rows}`.

```python
# ontomato-python:2
import json
from pathlib import Path
from query_runtime import query

dsl = json.loads(Path("queries/employees.json").read_text(encoding="utf-8"))
print(json.dumps({"answer": query(dsl)}, ensure_ascii=False))
```

Use `from query_runtime import query, parameters` when the function has inputs.
The helper calls `POST /ontology/query/execute-dsl` with `{"dsl": dsl}`. Java
supplies the caller's authority and evaluates query input and row permissions.
Java uses the accepted column source graph to mask the final output and checks
that the output column keys match. Query truncation is recorded through the
runtime so the caller can report a partial result.

## Upload a document to the knowledge base

An Action with a `TYPE_FILE` parameter can use the host-managed helper to upload its staged
file under the current caller's identity. Do not send the file bytes to a direct HTTP endpoint
or read/forward caller credentials:

```python
from query_runtime import knowledge_upload, parameters

result = knowledge_upload(
    parameters["document_file"],
    {"space_id": parameters["space_id"], "title": parameters["title"]},
    idempotency_key=parameters["request_id"],
)
```

The helper accepts only a file staged under `_uploads/`, a metadata object, and a stable
idempotency key. Knowledge-space contribution permission and upload limits are checked by the
existing knowledge upload service. `wait=True` waits for ingestion; the default returns the
background processing result. Action trials receive a simulated upload receipt and never forward
the file to a live knowledge space. Trials validate sandboxed Action logic, not live upload
authorization.

## Bind and append to an object attribute's knowledge document

An Action can link an existing knowledge document to one object-instance attribute and
append new content to that linked document with two host-managed helpers:

```python
from query_runtime import knowledge_append_attribute, knowledge_bind_attribute, parameters

knowledge_bind_attribute(
    "Customer", parameters["customer_id"], "profile",
    document_id="doc-1", space_id="space-1",
)
receipt = knowledge_append_attribute(
    "Customer", parameters["customer_id"], "profile",
    section_title="Field history",
    content="- why_do: Before -> After",
    idempotency_key=parameters["request_id"],
)
```

`knowledge_bind_attribute(class_name, object_id, attribute_name, document_id, space_id)`
saves the existing generic attribute-document binding. The caller must be able to access
the object row and attribute and maintain the document in its knowledge space.

`knowledge_append_attribute(..., section_title, content, idempotency_key, wait=False)` resolves
that binding, reads the active Markdown or text version, appends a `## section_title` section,
and uploads a new version with the prior document metadata and revision checks. The content is
not interpreted as a fixed schema: the Action decides what section title and body to write.
Keep `idempotency_key` stable across retries. The helper returns the background ingestion receipt
by default; pass `wait=True` to wait for publication. The target document must already be active;
trial Actions receive simulated bind and append receipts and never write to a live knowledge space.

The host calls both services with the current caller's identity and never exposes that credential
to Action code. Knowledge document writes are separate from ontology writes and have no shared
database transaction; handle a later failure in Action logic and make retries idempotent.

## Interface action dispatch

An Interface declares Action contracts in `actionDefs`; each implementing class
maps those contracts to concrete Action IDs in its `actions` mapping. An Action
calls the contract with `query_runtime.callInterface` only from an Action
execution context (not from a MetricView or read Function):

```python
from query_runtime import callInterface, parameters

result = callInterface(
    "Facility",
    "ensureAlert",
    "airport",
    object_key=None,
    arguments={"severity": parameters["severity"]},
)
answer = result.get("answer")
```

- `interface_key`, `action_key`, and `class_name` are required nonempty names.
  `object_key` is either a string or `None`; whether a null key is valid is
  decided by the mapped Action's Python logic.
- `arguments` is a dict containing every remaining contract parameter except
  `objectKey`. Parameter names, types, and order must match the mapped Action's
  signature exactly. Values may be `None` when the mapped Action accepts null.
  Never put `objectKey` inside `arguments`.
- The mapped Action must be a write Action in the same domain with automatic
  approval mode, no `TYPE_FILE` parameter, and exact parameter compatibility.
  Live dispatch requires the mapped Action to be published.
- The platform resolves `interface_key + action_key + class_name` to the mapped
  Action and runs it through the normal Action execution path. The nested Action
  keeps its own execution permission, publication state, preconditions, frozen
  write scope, sandbox/trial target, timeout, and audit; the outer Action cannot
  inherit its write permission.
- The runtime callback bridge preserves the host-bound caller credential
  (interactive login token or background API key) for the nested Action's
  Praxis calls without exposing the credential to Action Python code. Do not
  read, print, or forward `ONTOMATO_CALLER_TK` or caller credential headers
  manually; `callInterface` handles this on the host side.
- Interface Action calls do not share a database transaction. If a later step
  fails, the whole Action returns failure, but external writes already committed
  by an earlier step or nested Action are not rolled back. Make creation flows
  idempotent in the concrete Action.
- Direct recursion is rejected and nested Interface Action depth is capped at
  8 calls. Generated code explanations use segment kind `CALL_INTERFACE` with
  `interfaceKey`, `actionKey`, and optional `className`. Do not attribute the
  nested Action's concrete write classes to the outer Action's write scope.

The helper returns the nested Action's execution data: `result` (the original
JSON string), `affects`, and `spendTime`; when `result` is a JSON object with an
`answer`, that parsed value is also exposed as `answer`.

## Read an existing attachment

Use `query_runtime.readVectorFile(className, attrName, objectId, fileId)` in a
Python Function or Action to get the original bytes of an attached file. Choose
the entry from the object's vector attribute and pass its stored path's last
segment, including the original suffix. All four arguments are required.

```python
from query_runtime import readVectorFile

file_id = selected["path"].rsplit("/", 1)[-1]
data = readVectorFile("Document", "files", document_id, file_id)
```

The execution must be able to read the row and the attribute in detail. The file
must still belong to that object in the current domain or trial sandbox. The
helper uses an internal callback, so it needs no site address, browser token or
sandbox egress rule. The bytes must fit in the execution's memory.

## Testing, delivery and explanation

Authoring tests and draft explanations take `files`, optionally `parameters`
(or `parameterDefs`) and `columnLabels`. Draft explanations also accept
`operation`. For generation, place the source files under `outputs/`, test
the exact files and parameter values, then list them with their `outputs/` prefix
as `filePaths` in `outputs/result.json` (for example
`["outputs/main.py", "outputs/queries/employees.json"]`) alongside the top-level
`parameters`.

Java orders the files by path and computes a SHA-256 over the canonical file
array. Editing any file changes the hash. An accepted explanation identifies
the exact files through this hash and explanation version. Each code segment
names its file and line range. A read Function's accepted output lineage is
stored in `returnDef.sourceAnalysis`. A published Function requires an
explanation for the current files, either the deterministic pure DSL explanation
or one accepted by the Function owner.
