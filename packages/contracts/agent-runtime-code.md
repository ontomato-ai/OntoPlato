# Standalone code execution contract

Implemented contract, 2026-10-28. This supersedes the former Python built-in
binding contract; schemas and Java consumers use this shape together.
[Runtime contract](agent-runtime.md) owns authentication, admission, file storage
and agent state. This endpoint remains for published Functions and authorized
formal-output reruns. An agent uses PI bash to run Python; it does not call this
endpoint as a special model tool.

## HTTP shape

All operations require runtime host/domain/correlation headers. A UUID
Idempotency-Key is also execution ID. Same semantic input replays that execution;
changed input conflicts; an intent tombstone rejects late admission. Cross-host
or cross-domain access returns 404. The ontology host retains its own principal.

```ts
type ExecuteCode = {
  language: "python"; locale?: string; // defaults to en
  files: {path:string; content:string}[]; // UTF-8 text files
  uploadedFiles?: {path:string; size:number}[]; // binary _uploads/... files streamed via multipart/form-data
  entry: string; arguments: string[]; outputPaths: string[];
  libraries: {skill: SkillRef; digest:string; path:string}[];
  environment: {values:Record<string,string>; secrets:Record<string,string>};
  limits: CodeLimits;
};
type Execution = {
  id: UUID; status: "running" | "stopped";
  entry: string; sourceSha256: string;
  createdAt: string; finishedAt: string | null;
  exitCode: number | null; errorMessage: string | null;
  outputs: {name:string; sha256:string; size:number; mediaType:string}[];
};
```

Host-managed callbacks may also provide `ontology`, `praxis`, and `knowledge` URLs. For
knowledge uploads, the runtime exposes only `POST /upload` through a per-execution local
callback token and forwards the original caller credential plus the trusted execution domain;
Action code never receives that credential. Action-trial requests set `knowledgeTrial: true`;
the runtime consumes the staged multipart body and returns a simulated receipt without forwarding
it to the knowledge service. This lets the Action write-path pass against its database sandbox,
but does not verify live caller authorization. Only non-trial Action executions forward the upload
to the knowledge service under the original caller identity.

Ordinary `application/json` calls to `POST /v1/code-executions` retain their 64 MiB body limit
and carry text `files` only. When a write Action supplies `TYPE_FILE` inputs, the caller sends
`multipart/form-data` with a `metadata` JSON part (`ExecuteCode` declaring `uploadedFiles`)
followed by binary `file` parts named with their declared `_uploads/...` relative paths.
The runtime authenticates the request first, streams each binary part into an exclusive
per-request incoming directory while computing its SHA-256 into the admission fingerprint, and
moves `_uploads/` into the execution workspace only on first admission (`replayed === false`);
replays, conflicts, and aborted uploads clean only their own incoming directory.

Library entries use the digest returned by skill publication. Execution reads that
version and the digest participates in the admission fingerprint.

| Route | Result |
| --- | --- |
| POST /v1/code-executions | 202 `{execution,replayed}` |
| GET /v1/code-executions/:id | Execution metadata |
| GET /v1/code-executions/:id/outputs/:name | Raw authorized stdout, stderr or requested file bytes |
| POST /v1/code-executions/:id/cancel | Execution after process-tree termination |
| POST /v1/code-execution-intents/:id/cancel | 204 even before admission |

A standalone process has no PI assistant message, so it has no invented
stopReason. running/stopped is process lifecycle; exitCode + errorMessage records
its actual result. Successful execution requires stopped, exitCode 0, no execution
error and successfully collected outputs. Java retains its business rule that
nonempty stderr rejects a program result. Cancellation, startup recovery, timeout
or collection failure set errorMessage; when no exit was observed exitCode is
null. None re-executes a previous request. Delete the agent-only
`GET /v1/runs/:id/code-executions`, python_execute and Python receipt requirement:
bash is the agent's execution path, with file snapshots as its evidence.

## Files and process ownership

Admission persists before spawning. Each standalone execution gets a temporary
workspace and a distinct UID; it never borrows an agent session's UID/workspace.
Resolve provider library names to immutable digests at admission, then copy them
read-only. Reject path traversal/links and missing files. The environment follows
the run contract and documents the same helper variables used in external agents.
The generic runtime does not interpret grants, source metadata or business JSON.

Collect source, stdout, stderr and requested output bytes through the runtime's
ArtifactFiles interface into content-addressed blobs. PG stores source/output
references, digests, sizes and execution metadata, not file contents. Keep raw
output GET behavior for Java while changing its storage underneath. Complete
collection before committing stopped, and remove scratch only after persistence.
History reads do not rerun a program. A lost response reconciles the original ID.

Retain the existing worker-launch.py privilege drop, rlimits, lifetime pipe and
process-tree termination. Production requires Linux/root supervision and a
non-root worker UID; otherwise fail closed. Kill escaped descendants by owned UID
as well as process group. UID allocations survive restart and are not recycled
in this batch. Native developer mode explicitly skips UID isolation and logs that
fact; Darwin/Windows retain their existing reduced resource-limit behavior.
Production Python workers run in an isolated namespace. Ontology callbacks use
the local relay. External HTTP traffic goes through the sandbox egress proxy.

Limits retain per-process CPU/address space, per-UID process count, per-file
size, wall time and output collection size. They are not aggregate memory/CPU or
total workspace quotas. Network reachability is deployment-owned. Production
image proof and native developer proof must be reported separately.

## Ontology helper and retained consumers

`packages/data-engine-core/src/main/resources/python/query_runtime.py` is the
single ontology HTTP helper. Java injects it as a private execution file; ordinary
agent workspaces and external skills do not include it. It reads
`ONTOMATO_ONTOLOGY_URL`, `ONTOMATO_TK`, `ONTOMATO_RUN_ID`, correlation and language.
Java issues an execution-bound credential for each run, including nested work.
The runtime retains the ontology grant outside the worker and replaces
`ONTOMATO_TK` in its environment with a local token scoped to the run.
The ontology relay requires this token, strips caller identity headers and
forwards the host's grant and run ID. Without a grant there is no ontology
callback. Java authorizes every request. The helper retains parameters.json
and query-status.json.

```python
# ontomato-python:2
import json
from pathlib import Path
from query_runtime import query, parameters
dsl = json.loads(Path("query.json").read_text(encoding="utf-8"))
rows = query(dsl)
print(json.dumps({"answer": rows}, ensure_ascii=False))
```

[Function files](function-package.md) are mounted together and Java starts
`main.py`. The helper's `query(dsl)` takes one nonempty DSL object and returns
the rows from the single result table. It queries `POST /ontology/query/execute-dsl`
using the current execution credential. Read Functions receive query,
distinct-value and attachment read permissions with delegation disabled.

`readVectorFile` uses `POST /internal/ontology/query/vector-attachment` through that
relay. It requires a Python read or write execution grant, including Action
trials. The body contains `className`, `attrName`, `objectId` and `fileId`.
Java checks row visibility, detail access and current attachment ownership.
The response is binary. `X-Ontomato-File-Bytes` declares the original length
across the relay so the helper can check the execution memory limit before
reading it. Browser sessions and generic exploration or generation tokens
cannot use this callback.

Action knowledge callbacks use a separate local relay configured by Java. The
bridge accepts only `POST /upload`, `POST /attribute-documents/bind` and
`POST /attribute-documents/append`; the Action receives a per-execution local
token while the host injects the original caller credential upstream. Trial
Actions receive simulated upload, bind and append receipts without contacting
the live knowledge space.

Final execution starts with a fresh query-status marker and authorized queries;
it does not inherit exploration outputs/completeness. Preserve zero-row partial
results, null/false/zero and parameters. Write Functions keep their separately
authorized sandbox-write grants and current handlers; retrieval cannot grant
itself write permission. Protocol-2 generators, published Functions, dashboards,
traditional after-calculation and Java skill Python callers all continue through
this endpoint. Their adapters change wire shape together. The traditional MCP
calculator/startup Python exception remains until its own cleanup batch.
Old saved Function protocols still require the release migration; no fallback
executor or guessed source conversion is added.
