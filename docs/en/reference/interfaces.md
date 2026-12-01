# Interfaces

Read this page to choose a call entry point for an in-platform agent, an external Agent, or a third-party application, and to find the corresponding interface contract.

## Choose an entry point by scenario

| Scenario | Entry point | Where the interface contract is |
| --- | --- | --- |
| An agent running inside the platform | The skills actually mounted for this run | The `SKILL.md` and reference files in the corresponding skill package, which describe the host context, input parameters, and output format |
| Inspect ontology structure, run DSL queries, or call published metrics | Ontology Query | The [command reference](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md#commands) lists all commands, underlying APIs, and response structures |
| Start a natural-language data question or run an authorized action from outside | Ontomato Analyst | [Skill configuration and commands](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-analyst/SKILL.md) explains how to discover capabilities, submit tasks, and retrieve results |
| Call platform agents from an external MCP client | The platform's published MCP services | [Analysis agents (MCP)](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-analyst/SKILL.md#analysis-agents-mcp) gives the service address, authentication method, available tools, and result entry point |

## Call the ontology HTTP API directly

If you need to send HTTP requests to the ontology service directly instead of going through skill scripts, open the [Ontology Query skill documentation](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md). Use **Commands** to find specific API paths and request bodies, and **Configuration** for the gateway address and credential header conventions. For other platform capabilities, prefer the entry points listed above. Every request must carry valid credentials for the target domain.

## Call and error-handling conventions

- **Check success before reading data**: check the HTTP status code and the success flag in the response before parsing business fields; do not pass error content on as a normal result.
- **Always keep the ID of an asynchronous task**: when starting an asynchronous query or write, save the run ID or task ID returned by the interface, and use that ID to check status and read results. Even if the network drops midway, keep querying with the existing ID instead of resubmitting.
