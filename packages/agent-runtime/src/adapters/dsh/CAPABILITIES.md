# DeepSeek Harness adapter capabilities

The release and its distribution notice are pinned in [assembly.json](assembly.json).
The persistent bridge embeds the official JSON-RPC SDK server, with the needed
Cordis plugins mounted from an in-memory profile. The sandbox owns the process tree.

| Capability | Status | Native behavior and evidence |
| --- | --- | --- |
| Start and reopen | Supported | SDK `initialize` selects the leased route and workspace. `session/working-directory/get` creates a session without a prompt. `session/resume` restores its persisted reference. An absent native log raises `NativeSessionMissing`. |
| Startup configuration | Supported | Each context mounts the complete adapter-owned profile directly. The writable state holds native sessions and attachments. The cold-resume test plants extra home and profile patches and verifies that the injected plugin does not activate. |
| Model-call boundaries | Supported | The native loop emits `step/start` before model output and the associated tool batch. `assistant/message` settles successful output before dispatch. `assistant/attempt` settles a failed call. |
| Text and reasoning | Supported | Cordis `agent/assistant-stream` supplies real deltas keyed by attempt ID and block index. `assistant/message` supplies the complete blocks and its finish record distinguishes length truncation. |
| Input and acknowledgement | Supported | SDK `session/prompt` accepts text, attachment descriptions, notifications and PNG, JPEG, WebP or GIF blocks. Consumption is tied to the receipt ID in committed `user/message` context. The gateway integration test verifies an inline PNG reaches the upstream request. |
| Platform tools | Supported | Cordis `ctx.tools.register` keeps the platform names and schemas. The `tools/execute` hook dispatches on FD 3 and receives the final result. A platform result and its cancellation stay correlated to the original call ID. |
| Tool progress | Limited | Platform partial results reach runtime events during execution. DSH's native `ToolExecutionResult` has one terminal value, so the model receives the final result. |
| Steering | Unsupported | SDK `session/prompt` only provides ordinary queued input. The runtime sends intervening input on the next turn. |
| Interruption | Unsupported | The native SDK has no interrupt request. The runtime cancels via the sandbox. An unexpected process exit is an engine error. The SIGKILL replay leaves the pending tool unresolved. The Linux integration fixture kills PID 1 in a private namespace and resumes the native reference without tool replay. |
| Import history | Unsupported | The SDK resumes its own JSONL sessions. The runtime supplies external history as a text handoff. |
| Close and resume | Supported | Each turn awaits SDK shutdown and Cordis disposal. The next turn creates a fresh context and opens the same native reference. Reopening a closed bridge uses the same SDK resume path. |
| Foreground process cleanup | Limited | Native Bash settles when its direct command and output settle. The adapter awaits subprocess-service disposal at the end of each turn, which terminates and waits for the ranges DSH owns. The integration test leaves a sleeping child from a foreground tool and verifies it exited before the next turn, with no tool replay. Linux DSH falls back to a process-group owner when its user-systemd scope is unavailable. Descendants that leave that group are outside its cleanup scope until the sandbox exits. |
| Usage and details | Supported | Successful messages carry the last call's usage. Failed attempts preserve usage present in their recorded stream. Compaction start and successful end share the native compaction ID. A failed end publishes an error diagnostic under that ID. |
| System prompt and skills | Supported | The pinned SDK's persona prefix and identity and runtime-context settings are retained. `personaSuffix` adds the platform prompt and its selected skill catalog. The launcher mounts no native skill or user plugin discovery. |
| Built-in feature surface | Supported | The profile mounts no subagents, web search, planner, question, jobs, persistent terminal, native skills or plugin marketplace. Approval is `never`. Native file tools and foreground Bash are mounted only when the runtime enables them. |
| Native tool display | Supported | Bash reports the command line. Write and edit report `file_path`. Read and platform tools retain their names. |
| Model gateway | Supported | The native Messages adapter uses the lease address and Bearer token for the selected model, context window and output cap. The gateway accepts inline images. This profile supplies no Files API transport, model discovery, or native retry plugin. |
| Image assembly | Supported | The SDK and mounted plugins replace the CLI metapackage. Assembly collects real license and notice files from the production closure. The binary libvips package's upstream license and published library notice are included. |

## Per-turn cost

On macOS arm64 with Node.js 24.24.0, seven warm turns in the same bridge
took a median **8.2 ms** to initialize and resume the native reference
(range 7.9–11.3 ms). The timing is from the `initialize` request to the
`session/resume` reply. It excludes model execution and disposal.

## Evidence

The replay fixtures came from the fixed SDK on the real LiteLLM gateway
with scripted upstream replies. They retain the relevant SDK replies and
bridge events. Unrelated context and duplicate notifications were omitted.
Workspace paths were normalized to `/workspace`. The killed-turn fixture
ends with signal exit. A separate case verifies a failed attempt with usage.

For the prompt composition, the upstream CLI `--profile sdk-minimal --dump-config`
shows the software engineer persona prefix and disabled identity and runtime-context
flags. The adapter's `launch.mjs --dump-config` shows the same values and the
platform suffix together. The common conformance suite matches the original
persona prefix on the request that reaches the model.
