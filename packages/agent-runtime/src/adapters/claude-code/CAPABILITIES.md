# Claude Code execution engine

The supported pair is Claude Code 2.1.347 with Claude Agent SDK for TypeScript 0.3.347. [assembly.json](assembly.json) supplies both pins to CI.

<a name="site-installation"></a>
## Site installation · 现场安装

Install on a machine or in a build environment that matches the agent-runtime container's Linux architecture and libc. Use the host directory from [Mount site-provided execution engines](../../../../../docs/en/deployment/configuration.md#site-provided-execution-engines); create its `claude-code` subdirectory. The command below assumes the default example host directory.

在与 agent-runtime 容器 Linux 架构和 libc 匹配的环境中安装。下例以[挂载现场自备执行引擎](../../../../../docs/zh/deployment/configuration.md#site-provided-execution-engines)中的宿主目录为例。

```sh
npm install --prefix ./agent_runtime_engines/claude-code --registry https://registry.npmjs.org \
  @anthropic-ai/claude-agent-sdk@0.3.347 @anthropic-ai/claude-code@2.1.347
./agent_runtime_engines/claude-code/node_modules/.bin/claude --version
```

Mount the parent directory as shown in the deployment guide. Both the availability probe and the sandbox start use `/usr/local/lib/ontoplato-engines/claude-code/node_modules/.bin/claude`. Keep the whole npm installation together, including its relative links. The bridge loads the SDK and its MCP dependency from the same installation.

按部署文档挂载父目录，保留完整 npm 安装树和相对链接。探测和沙箱启动均使用 `/usr/local/lib/ontoplato-engines/claude-code/node_modules/.bin/claude`，桥接程序从同一安装树加载 SDK 及 MCP 依赖。

## Capability matrix

| Capability | Result | Native evidence |
| --- | --- | --- |
| Availability | Supported | Probe the CLI and SDK entrypoint used by the bridge. An absent path means uninstalled. |
| Open and resume | Supported | The SDK accepts a caller-assigned `sessionId` and resumes a particular UUID with `resume`. The CLI writes its transcript to the configured project directory under the runtime's native state mount. Closing releases the query and bridge. Resuming applies the current MCP server and tool list. |
| Import platform history | Unsupported | The public query API resumes Claude transcripts. SDK user-message append accepts Anthropic user messages and does not import the platform's mixed roles and tool records as a transcript. The runtime supplies the history as handoff text. |
| Text, images and host context | Supported | SDK streaming input takes Anthropic Messages user content blocks. Host context and platform notifications become text blocks, and image blocks retain their MIME type and base64 data. The runtime prepares attachment references. |
| Input receipt | Supported | The fixed CLI reports `command_lifecycle` with the submitted UUID at `started`. The bridge reports the corresponding platform input ID. |
| Mid-turn input | Limited | The CLI supports streamed priority `next` inputs, whose timing depends on the active tool and the command queue. This adapter leaves insertion to the runtime's next turn; it never queues a refused message in the CLI. |
| Cancel | Supported | SDK `interrupt()` interrupts the running query. The adapter closes the CLI before acknowledging cancellation because its result can precede shell cleanup. The bridge disposes of pending MCP calls and the runtime tool receives an abort signal. The result is authoritative only when the SDK reports the MCP result and the runtime supplied it. |
| Streamed and committed output | Supported | `stream_event` carries Messages boundaries and deltas. When Claude Code falls back to a non-streaming request, the SDK commits one assistant frame per content block with a shared message ID. The first execution callback closes the committed tool batch. |
| Results and token counts | Supported | Call usage supplies `last` and the SDK's per-model `result.modelUsage` supplies its running `total`. The SDK's `result.usage` covers the turn's main loop. Provider cost comes from the gateway. |
| Output length recovery | Limited | The real gateway receives a second Messages request after the fixture's initial `max_tokens` stop; the native turn ends normally after the continuation. The adapter reports `length` only when the SDK declares it in the terminal result. |
| Provider rejection | Limited | The real gateway receives three Messages requests after a scripted HTTP 400, including the first attempt. The SDK returns the same upstream error after the repeated rejection. |
| Platform tools | Supported | SDK in-process MCP exposes the platform declarations. The CLI prefixes names with `mcp__platform__` and supplies `claudecode/toolUseId` on the MCP request. The bridge uses the actual registration to report platform names. Progress reaches the runtime and uses MCP progress notifications when the CLI supplies a progress token. |
| Native commands and file changes | Limited | SDK `tools` admits Bash and file/search tools only when enabled. Bash command lines and Edit/Write/NotebookEdit paths use their native input fields. The SDK-internal `PreToolUse`, `PostToolUse` and `PostToolUseFailure` callbacks report native execution and results. Cancelled tools are recorded by the runtime as outcome unknown. |
| Built-in prompt and feature surface | Supported | The `claude_code` preset appends platform instructions. The SDK built-in tool list excludes agents, web tools, planning, questions and skills. The bridge supplies empty setting sources, plugins and skills, disables settings-file hooks, official marketplace registration and background tasks, and uses the SDK's bypass permission mode with prompts disabled. Selected platform skill files come from the runtime's read-only skill mounts. |
| Model routing | Supported | Claude Code uses the lease bearer with `ANTHROPIC_BASE_URL` and `ANTHROPIC_AUTH_TOKEN`. The fixed SDK and CLI integration exercises native compaction and `getContextUsage({ detail: "full" })` against the real gateway and a scripted upstream. Both the compaction calls to `/v1/messages` and the token counts at `/v1/messages/count_tokens` use the same leased model and bearer. The gateway handles counting locally. |
| Context compaction | Limited | The SDK emits `compact_boundary` for native context compaction. The adapter sets `CLAUDE_CODE_MAX_CONTEXT_TOKENS` from the lease. The CLI applies it to unrecognized gateway aliases and retains its own compaction window for recognized Claude models. |
| Supported-version resume | Limited | Fresh and reopened transcripts use the pinned CLI format. Compatibility with transcripts written by other CLI versions has not been verified. |

Native reference: [TypeScript SDK](https://code.claude.com/docs/en/agent-sdk/typescript) and [Claude Code environment variables](https://code.claude.com/docs/en/env-vars).

## License and use scope · 许可与使用范围

The [TypeScript SDK license](https://github.com/anthropics/claude-agent-sdk-typescript/blob/main/LICENSE.md) applies Anthropic's Commercial Terms. The [Claude Code product use terms](https://code.claude.com/docs/en/legal-and-compliance#can-customers-offer-claude-code-in-their-products) describe the conditions for running the official binary in a product, including credential ownership and billing. Anthropic also documents [customer-managed gateways](https://code.claude.com/docs/en/llm-gateway). OntoPlato does not ship, resell, broker or bill Claude Code or its usage. A site that enables this engine obtains the Claude Code CLI and the Agent SDK itself under Anthropic's terms, and manages and pays for the model connections the engine uses. Which upstream models a site routes this engine to through its own gateway is that site's responsibility; the product does not restrict model connections by engine.

The OntoPlato image contains the adapter's own bridge code. CI installs the pinned official npm packages in the runner's temporary directory for conformance only. The tests send a fixture lease through the local gateway to a scripted loopback upstream and use no Anthropic account credential or billable inference. The install is excluded from the image, published artifacts, and shared dependency caches. See [Anthropic's official CI runner example](https://github.com/anthropics/claude-code-action).
