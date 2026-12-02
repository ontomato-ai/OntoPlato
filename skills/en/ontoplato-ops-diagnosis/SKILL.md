---
name: ontoplato-ops-diagnosis
description: Diagnose an OntoPlato Q&A or service fault using authorized read-only observation evidence (service logs, runtime sessions and artifacts, configuration, health, metadata, read-only DSL previews, and operations knowledge).
compatibility: Requires Node.js 24+ and credentials with read-only operations evidence access.
---

# Ops Diagnosis

Start with the user's reported symptom and expected result. Resolve a supplied assistant run (`assistant-run`), turn key (`turn`), or automated test case (`autotest-case`) before selecting logs. A successful answer is not evidence of business correctness; ask for the expected definition or result whenever it is missing.

## Connection and read-only evidence CLI

Both in-platform runs and external direct connections use the same CLI (where `<this-skill>` is the directory containing this `SKILL.md`):

- **In-platform callback**: the host points `ONTOMATO_WORKBENCH_URL` directly to the `/api/observe/evidence` callback prefix and injects `ONTOMATO_EXECUTION_CALLBACK` (forwarded as `X-Ontomato-Callback-Credential`) along with session trace headers.
- **External direct connection**: set `ONTOMATO_WORKBENCH_URL` (or `ONTOMATO_URL`) to the workbench base URL before `/api`, and set `ONTOMATO_API_KEY` (`X-API-Key` header, takes precedence) or `ONTOMATO_TK` (`tk` header), falling back to `application.yml` in the current working directory or skill directory; `ONTOMATO_RUN_ID`, `ONTOMATO_SESSION_ID`, `ONTOMATO_CORRELATION_ID`, and `ONTOMATO_LANGUAGE` are optional. Pass credentials only via environment variables or a private config file, never as CLI arguments.

All read-only observation evidence commands (the second argument is a JSON object string, defaulting to `{}`):

| Command | Example input | Purpose |
| --- | --- | --- |
| `resolve` | `{"kind":"assistant-run","sessionId":"...","runId":"..."}` | Resolve a target identity; also accepts `{"kind":"turn","turnKey":"..."}` and `{"kind":"autotest-case","testRunId":"...","caseId":"..."}`. |
| `logs` | `{"service":"workbench","correlationId":"...","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}` | Query logs for one service (`workbench`, `ontology`, or `agent-runtime`); `limit` defaults to 20. |
| `session` | `{"owner":"workbench","sessionId":"..."}` | Read runtime session metadata (`owner` is `workbench` or `ontology`). |
| `run` | `{"owner":"workbench","sessionId":"...","runId":"..."}` | Read a single runtime execution trace and tool facts. |
| `artifact` | `{"owner":"ontology","sessionId":"...","artifactId":"...","content":true,"out":"work/source.ext"}` | Read artifact metadata by default; set `content:true` for immutable bytes and optional `out:"work/..."` to save to a relative workspace path (never reads host paths). |
| `config` | `{}` | Read the current service and business configuration snapshot. |
| `health` | `{}` | Read component health status. |
| `metadata` | `{"format":"json"}` | Read ontology metadata to verify class and field names. |
| `query` | `{"query":{"answer":{"steps":[...]}},"limit":1}` | Run a single read-only DSL preview query to verify a specific hypothesis. |
| `knowledge` | `{}` or `{"path":"index.md"}` | `{}` lists the operations knowledge tree; specifying `path` reads a knowledge document. |

```sh
node <this-skill>/scripts/ops.mjs resolve '{"kind":"assistant-run","sessionId":"SESSION_UUID","runId":"RUN_UUID"}'
node <this-skill>/scripts/ops.mjs logs '{"service":"workbench","correlationId":"CORRELATION","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}'
node <this-skill>/scripts/ops.mjs session '{"owner":"workbench","sessionId":"SESSION_UUID"}'
node <this-skill>/scripts/ops.mjs run '{"owner":"workbench","sessionId":"SESSION_UUID","runId":"RUN_UUID"}'
node <this-skill>/scripts/ops.mjs artifact '{"owner":"ontology","sessionId":"SESSION_UUID","artifactId":"ARTIFACT_UUID","content":true}'
node <this-skill>/scripts/ops.mjs query '{"query":{"answer":{"steps":[{"graph":{"pattern_logic":"and","patterns":[{"objects":[{"idx":0,"variable":"item","class":"CLASS"}],"relationship":[]}]},"output":{"to_user":true,"fields":[{"variable":"item","field":"FIELD","as":"value"}],"limit":{"count":1,"offset":0}}}]}},"limit":1}'
node <this-skill>/scripts/ops.mjs config '{}'
node <this-skill>/scripts/ops.mjs health '{}'
node <this-skill>/scripts/ops.mjs metadata '{"format":"json"}'
node <this-skill>/scripts/ops.mjs knowledge '{"path":"index.md"}'
```

When a single response exceeds 30,000 characters, the CLI explicitly returns `abbreviated: true` with a preview slice; narrow your filters or time window instead of treating an abbreviated preview as complete evidence.

## Read-only DSL preview rules

- `query` accepts a single read-only DSL object (with a non-empty `answer.steps` array). Take class and field names from `metadata`, and follow `ontoplato-query` for DSL grammar and two-step temporary-table aggregation.
- Use DSL `output.limit` to bound the query and the outer `limit` to bound the returned preview rows.
- Use `query` only to verify a specific hypothesis under the caller's current data permissions. Preserve `receivedRowCount` and `upstreamTruncation`, and never calculate full totals from sampled preview rows.
- No raw SQL, Action, scheduled function execution, Python execution, or environment mutation is exposed.

## Investigation rules and evidence boundaries

1. **Inspect each service independently**: query `workbench`, `ontology`, and `agent-runtime` separately, reusing the exact filters, time window, and `nextCursor` when paging.
2. **Respect identity and retention semantics**: never guess identities from prefixes, overwrite a target's `correlationId`, or infer non-execution from empty logs. PostgreSQL log persistence is best-effort and subject to retention; runtime messages/artifacts and service logs belong to different owners and permission boundaries.
3. **Report evidence gaps honestly**: an unavailable ontology source or inaccessible evidence stream is an evidence gap; never switch identities or probe privileged endpoints.
4. **Cross-check multiple sources**: compare the user-visible outcome, runtime tool/artifact facts, relevant service errors, and current authorized data to locate the earliest point of deviation.

## Diagnosis report and prohibitions

Every final report must state:

- **The earliest evidence-backed point of deviation**;
- Cited run IDs, artifact IDs, event/correlation IDs, and query time windows;
- Evidence coverage gaps (such as retention cutoffs, permission boundaries, or abbreviated output);
- Recommended next user action (**a suggested fix is not an executed fix**).

For longer reports, you may write a diagnosis report under `outputs/` using normal workspace tools and reference it in Markdown. **Never** bulk-dump logs, reconstruct prompts from logs, run host commands, scan host files, or start tests/queries to reproduce an incident without an explicit user-operated product action.
