# DeepSeek Harness adapter capabilities

The DSH release and distribution notice are pinned in [assembly.json](assembly.json).
The adapter uses the official `sdk-minimal` profile, its JSON-RPC stdio protocol,
and a Cordis plugin carried in the adapter payload. The sandbox owns the process tree.

| Capability | Status | Native behavior and evidence |
| --- | --- | --- |
| Start and reopen | Supported | SDK `initialize` selects the leased route and workspace. `session/working-directory/get` creates a new native session without running a prompt. `session/resume` restores one persisted session and reapplies the initialized route. The adapter maps the JSONL store's specific missing-session error to `NativeSessionMissing`. |
| Model-call boundaries | Supported | The native loop emits `step/start` before its model output and the associated tool batch. `assistant/message` settles the call's message before any tools execute. |
| Text and reasoning | Supported | Cordis `agent/assistant-stream` supplies real deltas keyed by attempt ID and block index. The ordered `assistant/message` event supplies complete blocks. The adapter reads the native finish record for length truncation. |
| Input and acknowledgement | Supported | SDK `session/prompt` carries text, encoded raster images, and the platform's attachment descriptions and notifications. Its receipt supplies a message ID. The adapter reports consumption only when that ID is committed in native `user/message` context. The SDK's supported raster types are PNG, JPEG, WebP and GIF. |
| Platform tools | Supported | Cordis `ctx.tools.register` registers each platform declaration with its original name and schema. The `tools/execute` hook calls the runtime on FD 3 and receives the result. The profile uses the current declarations on each launch, including resume. Platform results and native cancellation stay correlated to the original call ID. |
| Tool progress | Limited | Platform partial results appear in runtime events while a tool runs. The native `ToolExecutionResult` interface settles once and has no pending-progress input, so the model receives the completed result. |
| Steering | Unsupported | SDK `session/prompt` queues ordinary input and offers no steer operation or per-input acceptance boundary. The runtime sends the input on the next turn. |
| Interruption | Unsupported | The SDK request map has no session abort operation. The runtime stops the sandbox process tree. A tool without a platform result stays unresolved in runtime events. The real-engine test reopens the same native reference after cancellation. |
| Import history | Unsupported | The SDK restores its own JSONL sessions with `session/resume` and has no import operation for external messages. The runtime supplies the recorded context as a text handoff. |
| Close and resume | Supported | SDK `shutdown` disposes the profile and flushes the native session. The real-gateway test reopens its ID, verifies the old result in the next model request, and checks that the tool did not execute again. Compatibility with a future DSH release is verified when that release is pinned. |
| Usage and details | Supported | `assistant/message.usage` reports the last native model call's tokens. DSH exposes no cumulative counters in that event. `compaction/start` and `compaction/end` show the engine's own context compaction. |
| System prompt and skills | Supported | The `system-prompt` plugin retains native instructions and tool guidance. `personaSuffix` adds the platform prompt, including the selected skill catalog. The isolated SDK profile mounts no native skill discovery. Skill paths and reads follow the runtime's mounts. |
| Built-in feature surface | Supported | The standalone profile excludes the base subagent, web search, planner, question, skill and plugin management surfaces. The adapter removes the persistent terminals, jobs and DeepSeek account routes. The approval policy is `never`. The native Bash tool uses foreground mode. |
| Native tool display | Supported | When enabled, the profile exposes only `bash`, `read`, `write` and `edit` in addition to platform tools. The adapter classifies the Bash command, and the `file_path` of writes and edits. Read and platform tool names stay visible. |
| Model gateway | Supported | The `dsh-llm-pi-ai` plugin mounts a single OpenAI Chat Completions route using the leased address, model, context window and output cap. SDK initialization selects that route for every turn, and the compactor uses the same session route. Native model retries are disabled. |

## Recorded protocol

The replay fixtures came from the actual fixed DSH npm release on Node.js
24.24.0 using the common LiteLLM conformance suite and the scripted upstream.
They retain the relevant SDK replies and bridge events in wire order. Redundant
SDK notifications and unrelated context events were omitted, and workspace paths
were normalized to `/workspace`. The fixture includes native shutdown, subsequent
resume and native cancellation during a pending platform call.

The native protocol uses stdin and stdout. The controlled plugin relays native
session events and assistant stream notifications over FD 3 in the same order as
tool dispatch. Runtime platform results return over FD 3. Native session logs
remain under the runtime's state directory.
