# Interfaces

Read this page to choose a call entry point for an in-platform agent, an external Agent, or a third-party application, and to find the corresponding interface contract.

## Choose an entry point by scenario

| Scenario | Entry point | Where the interface contract is |
| --- | --- | --- |
| An agent running inside the platform | The skills actually mounted for this run | The `SKILL.md` and reference files in the corresponding skill package, which describe the host context, input parameters, and output format |
| Inspect ontology structure, run DSL queries, or call published metrics | `ontoplato-query` | The [`ontoplato-query` skill documentation](../../../skills/en/ontoplato-query/SKILL.md) lists all commands, underlying APIs, and response structures |
| Start a natural-language data question or run an authorized action from outside | `ontoplato-analyst` / `ontoplato-workflow-operator` | [`ontoplato-analyst`](../../../skills/en/ontoplato-analyst/SKILL.md) explains natural-language Q&A, task delegation, and result retrieval; [`ontoplato-workflow-operator`](../../../skills/en/ontoplato-workflow-operator/SKILL.md) explains pending work and running authorized actions |
| Call platform agents from an external MCP client | The platform's published MCP services | The [`ontoplato-analyst` skill documentation](../../../skills/en/ontoplato-analyst/SKILL.md) gives the published MCP service address, authentication method, available tools, and result entry point |

## Call the ontology HTTP API directly

If you need to send HTTP requests to the ontology service directly instead of going through skill scripts, open the [`ontoplato-query` skill documentation](../../../skills/en/ontoplato-query/SKILL.md) for specific API paths, request bodies, gateway address conventions, and credential headers. For other platform capabilities, prefer the entry points listed above. Every request must carry valid credentials for the target domain.

## Call and error-handling conventions

- **Check success before reading data**: check the HTTP status code and the success flag in the response before parsing business fields; do not pass error content on as a normal result.
- **Always keep the ID of an asynchronous task**: when starting an asynchronous query or write, save the run ID or task ID returned by the interface, and use that ID to check status and read results. Even if the network drops midway, keep querying with the existing ID instead of resubmitting.
