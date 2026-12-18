---
name: ontoplato-ops-diagnosis
description: "Use when the user says \"this answer is wrong\" or \"the numbers don't match\", \"why did that run fail\", \"the page or API shows an error\", or \"is the service down\": find the root cause of an OntoPlato Q&A discrepancy or service fault from read-only evidence the current identity may see (service logs, run records and artifacts, configuration, health, data structure descriptions, read-only query previews, and operations knowledge) and recommend the next step. Diagnoses only and never fixes; actual changes go to the owning skill or operators."
compatibility: Requires Node.js 24+ and credentials with read-only operations evidence access.
---

# Quality Diagnosis

This skill performs **read-only evidence gathering and root-cause attribution only**—it never changes configuration, data, permissions, or runtime state. Match the investigation to what the user actually asked for:

| User goal | Action and completion basis |
| --- | --- |
| Check service health, config, metadata, or ops knowledge | Call `health`, `config`, `metadata`, or `knowledge` directly and give a concise answer without asking for business definitions. |
| Diagnose a specific Q&A run, turn, or autotest case | Call `resolve` first for `assistant-run`, `turn`, or `autotest-case`, then inspect `session`, `run`, `artifact`, `logs`, and read-only `query` as needed to find the earliest deviation. A successful answer is not proof of business correctness; ask for the expected business definition or result only when diagnosing an answer discrepancy that cannot be determined from run evidence, knowledge, or definitions. |
| Diagnose a service or API error | Inspect `health`, `config`, and per-service `logs` directly alongside operations knowledge without asking unrelated business questions. |
| Apply a fix or change configuration | Out of scope for this skill. Report the evidence-backed root cause and recommended next step; hand off actual model, capability, permission, or workflow edits to their owning skills or operators only when requested and authorized. |

## Read-only evidence CLI

Both in-platform runs and external direct connections use the same command: `node <this-skill>/scripts/ops.mjs <command> '<json>'` (where `<this-skill>` is this skill's directory and the second argument is a JSON object string defaulting to `{}`). The script resolves connection and auth automatically: in-platform runs use the host-injected `diagnosis-evidence` callback, while external runs read `ONTOMATO_URL` / `ONTOMATO_WORKBENCH_URL` and `ONTOMATO_API_KEY` / `ONTOMATO_TK` (or `application.yml`). Pass credentials only via environment variables or a private config file, never as CLI arguments.

| Command | Example input | Purpose |
| --- | --- | --- |
| `resolve` | `{"kind":"assistant-run","sessionId":"...","runId":"..."}` | Resolve a target identity; also accepts `{"kind":"turn","turnKey":"..."}` and `{"kind":"autotest-case","testRunId":"...","caseId":"..."}`. |
| `logs` | `{"service":"workbench","correlationId":"...","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}` | Query logs for one service. **`service` is required** (`workbench`, `ontology`, or `agent-runtime`; omitting it fails with `Unknown service`); `limit` defaults to 20. |
| `session` | `{"owner":"workbench","sessionId":"..."}` | Read runtime session metadata (`owner` is `workbench` or `ontology`). |
| `run` | `{"owner":"workbench","sessionId":"...","runId":"..."}` | Read a single runtime execution trace and tool facts. |
| `artifact` | `{"owner":"ontology","sessionId":"...","artifactId":"...","content":true,"out":"work/source.ext"}` | Read artifact metadata by default; set `content:true` for immutable bytes and optional `out:"work/..."` to save to a relative workspace path (never reads host paths). |
| `config` | `{}` | Read the current service and business configuration snapshot. |
| `health` | `{}` | Read component health status. |
| `metadata` | `{"format":"json"}` | Read ontology metadata (`json` or `markdown`, default `json`) to verify class and field names. |
| `query` | `{"query":{"answer":{"steps":[...]}},"limit":1}` | Run a single read-only DSL preview query to verify a specific hypothesis (outer `limit` is 1–25, default 25). |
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

When a single response exceeds 30,000 characters (common on large `metadata`, `session`, or `run` payloads), the CLI explicitly returns `abbreviated: true` with the first 30,000 characters; obtain concrete `artifactId` values from `resolve` and fetch artifacts individually with `artifact`, or narrow your log filters and time window instead of treating an abbreviated preview as complete evidence.

### Allowed `logs` filter keys and pagination

The `logs` endpoint enforces strict schema validation—passing undeclared keys (such as `q`, `search`, `path`, `kind`, `level`, `after`, or `nextCursor`) fails with `400 INVALID_LOG_QUERY`. Only these keys are accepted:

- **Required**: `service` (`workbench` | `ontology` | `agent-runtime`).
- **Optional filters**: `correlationId`, `runId`, `sessionId`, `domainId`, `userId`, `instanceId`, `module` (e.g. `http`), `minLevel`, `from`, `to` (ISO-8601 timestamps), `limit` (positive integer, default 20).
- **Pagination input**: the response returns the cursor under `nextCursor`, and the next request must pass that token in the **`cursor`** key (not `nextCursor`) while keeping the exact same filters and `from`/`to` time window.

## Read-only DSL preview rules

- `query` accepts a single read-only DSL object (with a non-empty `answer.steps` array). Take class and field names from `metadata`, and follow `ontoplato-query` for DSL grammar and two-step temporary-table aggregation.
- Use DSL `output.limit` to bound the query and the outer `limit` (1–25) to bound the returned preview rows.
- Use `query` only to verify a specific hypothesis under the caller's current data permissions. Preserve `receivedRowCount` and `upstreamTruncation`, and never calculate full totals from sampled preview rows.
- No raw SQL, Action, scheduled function execution, Python execution, or environment mutation is exposed.

## Investigation rules and evidence boundaries

1. **Inspect each service independently**: query `workbench`, `ontology`, and `agent-runtime` separately, passing the previous page's `nextCursor` in the `cursor` input key while reusing the exact filters and time window.
2. **Respect identity and retention semantics**: never guess identities from prefixes, overwrite a target's `correlationId`, or infer non-execution from empty logs. PostgreSQL log persistence is best-effort and subject to retention; runtime messages/artifacts and service logs belong to different owners and permission boundaries.
3. **Gather evidence item by item as the current identity**: the platform authorizes each evidence type separately against the current user and its owner, so an ordinary workbench member may receive only part of it. Record a refused (403) or inaccessible item as an evidence gap; never switch identities, ask a higher-privileged account to fetch it, or probe privileged endpoints, and never relay restricted evidence (other people's sessions, service logs, configuration details) to a member who may not see it. When deeper evidence is needed, suggest that the domain administrator or an operator take over.
4. **Cross-check multiple sources**: compare the user-visible outcome, runtime tool/artifact facts, relevant service errors, and current authorized data to locate the earliest point of deviation.

## Diagnosis report and prohibitions

When diagnosing a fault or answer discrepancy, every final reply must state:

- **The earliest evidence-backed point of deviation**;
- Cited run IDs, artifact IDs, event/correlation IDs, and query time windows;
- Evidence coverage gaps (such as retention cutoffs, permission boundaries, or abbreviated output);
- Recommended next action (**a suggested fix is not an executed fix**).

For business users, explain the root cause and its effect in business language first (for example, "this answer counted by order date rather than shipping date, so it is lower than the report"); give run IDs, logs, and technical details only when asked or when the reader is an administrator or operator.

Name the next owner by root cause: missing data or a wrong business model goes to `ontoplato-model-builder`; a wrong metric or action definition to `ontoplato-capability-builder`; assistant configuration to `ontoplato-agent-builder`; a permission refusal follows "Read a refusal and point to the right person" in `ontoplato-permission` to decide between the object's author and the domain administrator; check `ontoplato-product-guide` when unsure whether the product supports something. Offer feedback through `ontoplato-feedback` only when evidence shows a reproducible platform defect or a verified missing capability; a single 5xx, timeout, gateway error page, expired credential, or sandbox egress limit does not qualify.

For simple health, config, or metadata lookups, answer directly without forcing a long report template. For longer diagnosis reports, you may write under `outputs/` using normal workspace tools and reference it in Markdown. **Never** bulk-dump logs, reconstruct prompts from logs, run host commands, scan host files, or start tests/queries to reproduce an incident without an explicit user-operated product action.
