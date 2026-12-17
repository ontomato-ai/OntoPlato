# PI adapter capabilities

All rows target `@earendil-works/pi-coding-agent@1.4.0`. Tests in
`src/adapters/pi/__tests__/pi-plugin.test.ts` run the real npm CLI through a temporary
workspace, a spawn-based sandbox and a local Chat Completions gateway. They
exercise the adapter boundary. Linux nsjail, real gateway and platform tools,
and product acceptance belong to the assembled runtime.

| Item | State | Native behavior and evidence |
| --- | --- | --- |
| Engine facts | supported | The controlled extension relays PI's lifecycle on FD 3 in order with the awaited tool hooks. PI's `turn_start` is one model call, so it is reported as `model_call_start`; message updates become text and thinking items keyed by message and content index; `toolcall_end` is the tool request; the settled assistant message is `model_call_end` with its stop reason, usage and error. The tool test checks steps, deltas, the tool lifecycle and usage on the message. |
| Model-call boundary | supported | PI's turn is exactly one model call and the tools it asked for. |
| Input consumption | supported | Custom messages carry input ids through PI's queue; the `context` hook reports them in model-context order, the opening input included. |
| Steering | supported | RPC `steer` accepts only during a live turn and reports acceptance per input; a refused input is not queued. The tool test steers during a held tool with changed context; the cancellation test leaves a queued input unconsumed. |
| Interruption | supported | RPC `clear_queue` then `abort`; FD cancellation aborts the host invocation. Tests cancel a platform call and native bash and check for replay and remaining processes. |
| History import | supported | `import.mjs` writes `previousContext` into the new session file before PI starts. |
| Tool surface on resume | supported | `registerTool` uses the current run's declarations on first open and on resume. |
| Prompt | supported | `--system-prompt` makes the platform prompt PI's preamble; the extension adds back PI's own `tools` and `rules` sections and leaves out its documentation section. `--append-system-prompt` would keep PI's coding-assistant preamble and documentation, which the product does not want. |
| Built-in surface | supported | `--no-builtin-tools --no-mcp --no-skills --no-extensions`, no prompt templates, themes or context files; approvals off; PI has no subagents or background work. Only PI's `read`, `bash`, `edit`, `write` are registered, and only when `engineTools` is true. |
| Skills | supported | Only the explicit `--skill` paths; the skills test puts a competing skill in the project and checks it stays out. |
| Gateway | supported | The extension registers one `openai-completions` model with the lease, real context window and output limit; retries are off (the gateway retries). |
| Close and resume | supported | Closing stdin exits PI and keeps its session file; the open and import tests reopen it. |
| Tool display | supported | `bash` is a command with its command line; `write` and `edit` change their `path`; `read` and platform tools show as they are. |

## Private channel

FD 3 carries newline-delimited JSON. The plugin sends `init` with directories,
the gateway lease, and either the native reference or first-open state. The
engine reads it before entering PI's CLI. If the requested session file is absent, the launcher sends the `native_session_missing` frame on this channel. PI RPC stays on stdin and stdout.

The extension sends `request` with an integer `id`, `method`, and `data`.
`event` carries a step or message. `consume` reports input IDs in model-context
order. `steer` reports whether PI queued an input. `toolStart`, `toolUpdate`
and `toolEnd` report the tool lifecycle. `invoke` executes a started platform
tool in the host. A `response` with the same `id` acknowledges the event or
returns the tool result. An `invoke` response of `null` indicates that no
authoritative result arrived. While that request is pending, `progress` carries
host updates and `cancel` carries the native abort signal back to the host.
The extension awaits start and result acknowledgments before proceeding.

Model-directed platform tools use only FD 3. Skill commands continue to use
the sandbox's existing network callback.
