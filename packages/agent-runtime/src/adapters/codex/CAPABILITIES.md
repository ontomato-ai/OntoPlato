# Codex CLI 0.171.0

The adapter uses experimental stdio app-server JSON-RPC. The R14 fixture is a
reduced recording of the pinned program with IDs and timestamps normalized.
The native compatibility test runs in CI with a real program, PostgreSQL and
the LiteLLM gateway and a deterministic local Responses upstream. Deployment acceptance runs separately.

| Item | State | Evidence and boundary |
| --- | --- | --- |
| Engine facts | supported | Items become facts: `agentMessage` and `reasoning` with their deltas, `dynamicToolCall`, `commandExecution` (`exec_command`) and `fileChange` (`apply_patch`) as tool starts, ends and output deltas; token-usage notices as `usage`; file changes, compaction, hooks, reviews and warnings as details. |
| Model-call boundary | limited | Codex reports items without a model-call boundary; the runtime infers steps, so tools of one model call that run one after another can be split into separate steps. A message item's phase is known when it starts and travels with its first delta, so commentary and the final answer stay in separate messages. |
| Input consumption | supported | The completed `userMessage` item carries the `clientId` set by `turn/start` and `turn/steer`, the opening input included. |
| Steering | supported | `turn/steer` with `expectedTurnId` and `clientUserMessageId`; Codex refuses with `-32600` once the turn has ended. |
| Interruption | supported | `turn/interrupt`, then `thread/backgroundTerminals/clean`. A dynamic call cancelled without the host's result stays open even when Codex completes its item as failed. |
| History import | supported | `thread/inject_items` writes database context before the first turn; provider-native reasoning is not portable and is left out. |
| Tool surface on resume | limited | Dynamic tools are fixed at `thread/start`; a changed surface reports `NativeSessionRebuildRequired("tools-changed")` and the runtime rebuilds the thread from the database. |
| Stop reason | limited | Normal final output, tool-only completion, interruption and failure; the observed terminal fields carry no reliable length stop. |
| Prompt | supported | `developerInstructions` adds the platform prompt; the bundled model's base instructions stay. |
| Built-in surface | supported | See below. |
| Skills | unverified | The managed home exposes the selected read-only mounts as skill roots; version-isolated script execution needs the assembled sandbox. |
| Gateway | supported | The configured OpenAI Responses endpoint and model come from the lease; the native catalog takes the context window; the output cap is enforced by the gateway. |
| Close and resume | supported | Stops the sandbox process; `thread/resume` with the stored ID, `NativeSessionMissing` when the rollout is absent. |
| Native tools | supported | With engine tools on, the generated catalog uses the `unified_exec` shell type every bundled 0.171.0 model uses, and Codex declares `exec_command`, `write_stdin` and `apply_patch` to the model (seen in the gateway's received request); these are the names no platform tool may take. |
| Tool display | supported | `exec_command` is a command with its command line; `apply_patch` changes every path in its changes; dynamic tools show as they are. |

Production uses the isolated fixed configuration and a generated single-model
catalog. The product tool surface disables shell tools and omits the native
patch tool from that catalog. Built-in skills, agents, update_plan, web search,
plugins, and native MCP are disabled. The adapter leaves collaboration in Default.
