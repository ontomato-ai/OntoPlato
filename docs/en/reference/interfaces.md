# Interfaces

Read this page to choose a call entry point for an in-platform agent, an external Agent, or a third-party application, and to locate the corresponding interface contract.

## Choose an entry point by scenario

| Scenario | Entry point | Where to find the interface contract |
| --- | --- | --- |
| An agent running inside the platform | The skills mounted for this run | The `SKILL.md` and reference files in the corresponding skill package, which describe the host context, input parameters, and output format |
| Inspect ontology structure, run DSL queries, or call published metrics | `ontoplato-query` | `skills/en/ontoplato-query/SKILL.md` in this repository lists all commands, underlying APIs, and response structures |
| Start a natural-language data question or run an authorized action from outside | `ontoplato-analyst` / `ontoplato-workflow-operator` | `skills/en/ontoplato-analyst/SKILL.md` explains natural-language Q&A, task delegation, and result retrieval; `skills/en/ontoplato-workflow-operator/SKILL.md` explains checking pending work and running authorized actions |
| Call platform agents from an external MCP client | Published MCP services | View the instance's endpoint URLs and tool schemas under **System settings → Connections → Published MCP services**; see the section below and `skills/en/ontoplato-analyst/SKILL.md` |

## Published MCP services

The platform publishes two fixed MCP services, both using **stateless Streamable HTTP** transport (accepting `POST` only; `GET` and `DELETE` return `405`, with transport-level heartbeats to prevent idle disconnects on long requests):

| Service | Endpoint path | Capabilities |
| --- | --- | --- |
| Analysis agents service | `/mcp/analysis-agents` | Lists **enabled business agents in the current domain for which the caller holds `USE` permission**, submits a question and immediately returns a task ID, and polls status and the final answer by task ID; if a report is generated, returns a PDF link that must be downloaded with the same credentials |
| Operations agent service | `/mcp/ops-agent` | Sends a message to start diagnosis, continues a conversation with a session ID, or retrieves the latest turn result using only the session ID; each call waits at most 50 seconds and returns `running` for follow-up polling if unfinished. Provides read-only evidence collection only, and requires `USE` permission on the domain's `ops-diagnosis` agent |

- **Authentication**: pass a target-domain **API Key** (issued by a domain administrator under **Permissions → Members**) or a valid sign-in token (`tk`); when both are provided, the API Key takes precedence. On authentication or authorization failure, the error is returned as a JSON string `{success: false, error}` inside the tool result's `content[].text` (callers must parse that JSON string) without terminating the MCP connection.
- **Shared sessions and history**: sessions created via published MCP share storage with the platform UI and can be viewed and continued under "Recent conversations" in the workbench or Operations diagnosis page.

## Call the ontology HTTP API directly

If you need to send HTTP requests to the ontology service directly instead of going through skill scripts, open `skills/en/ontoplato-query/SKILL.md` in this repository for specific API paths, request bodies, gateway URL conventions (`<ONTOMATO_URL>/api/data-query`), and credential headers (`X-API-Key` or `tk`).

- Every external request must carry valid credentials for the target domain; pass them via request headers rather than URL query strings to avoid leaking secrets into browser history or proxy logs.
- Distinguish HTTP error codes: `401` means missing or invalid credentials; `502` must be interpreted using the route, response origin, and error code—for `/api/data-query/*` (proxied directly by the gateway to the ontology service), it may mean either that the gateway cannot reach the upstream ontology service or that the ontology service itself returned a `502` passed through by the gateway (for example, when an external identity plugin returns an invalid redirect URL, the ontology service returns HTTP `502` with numeric `code` `502` and message `External authentication service is unavailable`); for the workbench `/api/*` authentication middleware, it may mean the upstream identity service is unreachable (do not mistake an upstream or downstream outage for invalid credentials).

## Call and error-handling conventions

- **Check success before reading data**: verify the HTTP status code and the success flag in the response before parsing business fields; do not pass error content on as a normal result.
- **Always keep the ID of an asynchronous task**: when starting an asynchronous query, analysis task, or write operation, save the run ID, task ID, or session ID returned by the API and use it consistently to poll status and read results. Even if the network drops midway, an already started run is not automatically canceled—keep polling with the existing ID instead of resubmitting. If a run stops due to output-length truncation (`length`), that run has **no final answer text** (any text already generated remains only in the process log) and must be treated as incomplete rather than delivered as a finished final answer.
