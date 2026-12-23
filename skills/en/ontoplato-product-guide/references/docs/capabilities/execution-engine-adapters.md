# Execution Engine Adapter Development and Installation

This page is for developers and delivery engineers who want to connect a new coding Agent engine to OntoPlato: it explains how to write an execution engine adapter against the execution engine plugin interface, test it and pack it as a market package, install it from the market into a deployment, select it in an agent, and upgrade or uninstall it.

An execution engine runs the model-and-tool loop and keeps the model context in its own native session; the Agent runtime (`agent-runtime`) still owns session records, platform tool execution and authorization, artifacts, delegation, cancellation, and what the interface shows. An execution engine adapter translates between the two: it turns the input, prompt, platform tools, and model lease the runtime hands over into the engine's native calls, and reports what the engine did, in order, as "engine facts" that the runtime turns into public events. External adapters are installed as market packages and loaded when `agent-runtime` starts; the platform's built-in engines use the same interface.

When an Agent develops an execution engine adapter, it reads the `ontoplato-engine-adapter-builder` skill: `skills/en/ontoplato-engine-adapter-builder/SKILL.md` in the OntoPlato source repository, or `ontoplato-engine-adapter-builder/SKILL.md` at the root of a downloaded external Agent skill bundle.

## Prerequisites

- **Applies to**: Write an adapter only for an engine that does not have one yet. The `agent-runtime` image already includes adapters for PI (the default engine), Codex, and DeepSeek Harness; the Claude Code adapter is built in as well, with the program mounted by the site as described in [Configure OntoPlato](../deployment/configuration.md#site-provided-execution-engines); OpenCode is published as the official market package `ontoplato:execution-engine-adapter:opencode` in the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) and is installed from **Super Admin Console → Market**. These engines need no new adapter.
- **OntoPlato source at the target version**: The interface is defined by the target version's source. It lives in `packages/agent-runtime/src/adapters/contract.ts`; the package format constants and the validation rules for `adapter.json` are in `packages/contracts/src/execution-engine-plugins.ts`; and the checklist every adapter answers on delivery is `packages/agent-runtime/src/adapters/CAPABILITIES.md`. Check out the release tag of the target instance; for a development build without a release tag, check out the `revision` of the `ontoplato` item in `build.sources` returned by that instance's `GET /api/health`.
- **Tools**: Node.js 24 or later (`agent-runtime` loads adapters with Node.js 24) and pnpm 9 (to run `market-cli`).
- **Permissions**: Installing, upgrading, and uninstalling execution engine adapters from the market requires the domainless `superAdmin`; making an installation take effect requires running `docker compose restart agent-runtime` in the deployment directory; selecting the engine in an agent requires edit permission on that agent.
- **Security boundary**: Installing an adapter lets its `payload/index.mjs` run with the privileges of the `agent-runtime` process; only the engine program it starts in a session sandbox is sandboxed. Deployments should install adapters only from trusted sources.

## Procedure

### 1. Create the adapter directory

An adapter is a payload directory, `payload/`, that is installed unchanged from the market package and mounted read-only into every session sandbox that uses the engine. Recommended project layout (as in `engines/opencode/` of the public plugin repository):

```text
<engine>/
├── payload/
│   ├── adapter.json     # static declaration, required
│   ├── index.mjs        # fixed entry point that default-exports the factory, required
│   ├── ...              # other modules, programs run in the sandbox, engine binaries, licenses
└── test/                # unit tests, not part of the payload
```

- `agent-runtime` imports `payload/index.mjs` directly by file path, so it may import only Node.js built-in modules and relative paths inside the payload. Do not import OntoPlato packages; put any third-party code you need into the payload.
- The payload may contain only regular files and directories, no symbolic links. Executable bits are kept in the market package; after installation the platform sets executable files to `0755` and other files to `0644`.
- Capacity limits: a single market package ZIP may be at most 512 MiB, its expanded content at most 768 MiB, and `payload/adapter.json` at most 1 MiB.

### 2. Write the `adapter.json` declaration

`payload/adapter.json` is the static declaration the runtime and the market read without executing any code. It may contain only the four fields below; any other field is rejected.

| Field | Required | Meaning |
| --- | --- | --- |
| `apiVersion` | Yes | Execution engine plugin interface version, a positive integer that must equal the target version's `HARNESS_PLUGIN_API_VERSION` (from `EXECUTION_ENGINE_ADAPTER_API_VERSION`, currently `1`). |
| `engineId` | Yes | Engine ID matching `^[a-z0-9][a-z0-9-]{0,62}$`. A session records it on its first run and never changes it, so do not change it after publishing; it may not equal a built-in engine `pi`, `codex`, `dsh`, or `claude-code`. |
| `displayName` | Yes | Engine name, at most 120 characters, with no leading or trailing whitespace. Market preflight and the runtime state show it before the adapter is loaded. |
| `architectures` | No | Runtime architectures the payload supports, `amd64` and/or `arm64`, at least one and without duplicates. When omitted, the architecture is not restricted. |

Example:

```json
{
  "apiVersion": 1,
  "engineId": "echo",
  "displayName": "Echo",
  "architectures": ["amd64", "arm64"]
}
```

**API version and compatibility**: Whether a plugin loads depends only on whether `apiVersion` equals the runtime's interface version, not on the platform patch number. While the interface version is unchanged, a published adapter keeps working after platform upgrades; when the versions differ, market preflight reports an incompatible API version and refuses the installation, and an installed adapter fails to load when `agent-runtime` starts. The market manifest's `platformRange` is only a coarse filter.

### 3. Implement the `index.mjs` factory

`payload/index.mjs` default-exports a factory function. `agent-runtime` calls it once at startup with the context below, and the factory returns (or resolves to) a plugin object.

| Context field | Meaning |
| --- | --- |
| `apiVersion` | The runtime's interface version. The factory should throw when it differs from the version the adapter implements. |
| `hostDir` | Absolute path, inside the `agent-runtime` container, of the payload directory loaded at this startup; read-only, used to probe the engine program. |
| `sandboxDir` | Fixed read-only path of the same payload inside the session sandbox, `/opt/ontoplato-engine`, used to start the engine program. |
| `errors` | The runtime's own error classes `NativeSessionMissing` and `NativeSessionRebuildRequired`. Session errors must be constructed from these classes, because the runtime recognizes them with `instanceof`; same-named classes defined by the adapter are not recognized. |
| `helpers` | `sortToolDeclarations` (stable sort of platform tool declarations by name) and `toolSurfaceSignature` (a deterministic signature of the platform tool declarations plus `engineTools`, used to tell whether the tool surface changed). |

The plugin object has the following members; the full types and semantics are defined by `HarnessPlugin` in `contract.ts`:

| Member | Requirement |
| --- | --- |
| `id` | Must equal `engineId` in `adapter.json`. |
| `displayName` | Non-empty string; the name shown when choosing the engine in an agent. |
| `installed()` | Whether this deployment can start the engine. Called once at startup and must return `true`; any other value or a thrown exception counts as a load failure. It usually checks that the engine program under `hostDir` exists and is executable (for a script-only engine, see step 4). When something is missing, throw an `Error` whose message says what is missing; the runtime state shows that message verbatim as the failure reason. Returning `false` only shows the generic reason `installed() check must return boolean true (received boolean)`, which does not say what is missing. |
| `importsHistory` | Boolean. When `true`, the runtime hands existing history to `open` through `previousContext` when it creates a new native session; when `false`, the runtime turns the history into text and hands it to the engine with the first turn. |
| `nativeTools` | Array of the model-visible names of the engine's own tools; no platform tool may take one of these names. |
| `describeTool(name, args)` | Pure function that classifies one call of an engine's own tool: `{ kind: "command", command }` (command line), `{ kind: "file_change", paths }` (every changed path), or `{ kind: "other" }`. Platform tools do not go through it. |
| `skillCatalogDirectory` | Optional. Provide it when the engine's skill catalog presents a skill at a location other than its mount. |
| `open(request)` | Creates or resumes a native session and returns a session object; see step 5. |

Load failures are isolated per plugin: when the factory throws, the returned object lacks a member or has a different `id`, or `installed()` does not return `true`, only this adapter shows as failed in the runtime state with the reason recorded; `agent-runtime` starts normally and other engines are unaffected. `agent-runtime` does not reload adapters while it runs, so payload changes take effect only after a restart.

### 4. Start the engine program in the sandbox

The engine program can run only in the session sandbox. `request.sandbox.spawn(command, args, env)`, received by `open`, starts one program in this session's sandbox; each sandbox can start only once. The returned process object has `stdin`, `stdout`, `stderr`, `channel`, `exited`, and `kill()`:

- `channel` is a private two-way channel between the adapter and the program, file descriptor 3 inside the sandbox; the adapter decides what travels on it.
- `exited` settles with the exit code once the process tree has ended, or with `null` when it was ended by a signal.
- `command` is a path inside the sandbox, such as `/usr/local/bin/node` with `/opt/ontoplato-engine/<program>`.

What the program can see inside the sandbox:

| Path in the sandbox | Content |
| --- | --- |
| `/opt/ontoplato-engine` | This adapter's payload, read-only. |
| `request.directories.workspace` (`/workspace`) | The session workspace, writable. Files written under `outputs/` become artifacts; `work/` is the project source directory; `home/` and `tmp/` are `HOME` and `TMPDIR`. |
| `request.directories.state` (`/native`) | The session's native session directory, writable and kept across turns. Native session files go here. The runtime empties it before a new native session is created (`engineRef` is `null`). |
| `request.directories.skills` | The skill directories selected for this run, read-only, mounted by skill name at `/skills/<name>`. |
| `/usr`, `/bin`, `/lib`, and similar | System directories of the `agent-runtime` image, read-only, including `/usr/local/bin/node` (Node.js 24) and `/usr/local/bin/python3`. |

- **Environment variables**: The sandbox sets `PATH=/usr/local/bin:/usr/bin:/bin`, `HOME=/workspace/home`, `TMPDIR=/workspace/tmp`, and `LANG=C.UTF-8` by default. Variables passed to `spawn` are merged with these; the `ONTOMATO_*` and other variables the platform sets for skill scripts keep the platform's values.
- **Network**: The sandbox has only a loopback network and cannot see host credentials. Models are reachable only through this session's gateway lease: the address is `request.model.baseUrl` (such as `http://127.0.0.1:<port>/v1`), requests carry the header `Authorization: Bearer <request.model.token>`, and the model name in requests is `request.model.model`. The gateway serves three protocols, OpenAI Chat Completions (`/chat/completions`), OpenAI Responses (`/responses`), and Anthropic Messages (`/messages`), and every model request of the engine (including auxiliary calls such as compaction and title generation) must go there. When the deployment allows external access under the [sandbox egress policy](../deployment/configuration.md), outbound traffic goes through the proxy given in the `HTTP_PROXY` and `HTTPS_PROXY` environment variables.
- **Script-only engine**: When the engine is a script run by `/usr/local/bin/node` in the sandbox and the payload carries no binary, `spawn` uses `/usr/local/bin/node` as `command` and the script path under `sandboxDir` as the argument. `installed()` only needs to check that the script under `hostDir` is a regular file; node reads the script, so it needs no executable bit, and node comes from the `agent-runtime` image, so there is nothing to probe for it. Omit `architectures` from `adapter.json`, which means any architecture: neither market preflight nor loading at `agent-runtime` startup checks the architecture, and deployments on any architecture can install it.
- **Dual architecture**: The runtime does not pass the architecture to the factory. When the payload carries engine binaries for several architectures (such as `bin/linux-amd64/` and `bin/linux-arm64/`), choose in the factory by `process.arch` (`x64` means `amd64`, `arm64` means `arm64`): `installed()` probes the path under `hostDir`, and `spawn` starts the same path under `sandboxDir`. List in `architectures` only the architectures the payload really carries; when the runtime architecture is not among them, market preflight reports an incompatible architecture and refuses the installation.

### 5. Open, resume, and close sessions

Whenever the runtime needs the engine it calls `open(request)`; the adapter starts the program, creates or resumes a native session, and returns a session object. The runtime saves the session object's `engineRef` before it starts a turn.

- **New session**: When `request.engineRef` is `null`, create a new native session with its native files in `request.directories.state`; the returned `engineRef` is the engine's own session ID. When `importsHistory` is `true` and there is history, `request.previousContext` carries the history messages, and the adapter writes them into the new session before returning, without running the model or executing the tools in them.
- **Resume**: When `request.engineRef` is not `null`, resume that native session, including after close, after cancellation, and after an adapter upgrade. When the native session does not exist, throw `new context.errors.NativeSessionMissing()`; when the platform tool declarations or `engineTools` changed and the engine cannot update them in place, throw `new context.errors.NativeSessionRebuildRequired("tools-changed")`. On either error the runtime creates a new native session instead and hands back the history according to `importsHistory`. Throw any other failure as it is; the run then ends with an error. Do not use these two errors to cover other failures.
- **Platform prompt and tools**: `request.prompt.system` is the platform's system prompt; append it after the engine's own instructions in the way the engine supports, never replacing them. `request.tools` declares this run's platform tools; when `request.engineTools` is `false` (product sessions), the engine's own file and command tools must be off.
- **One turn**: The session object's `startTurn(turn)` is called once per run and never concurrently. The adapter hands `turn.context` (this turn's host context) and `turn.input` to the engine, reports engine facts in the order they happen with `await turn.host.emit(fact)`, and finally returns `{ stopReason, errorMessage }`. The opening input must also be reported with `input_consumed`; otherwise the run ends with an error and the message `The engine did not confirm receipt of the opening input. You can send it again.`. A failure the engine cannot recover from (including the engine process ending) returns `stopReason: "error"` with a readable message instead of throwing; no fact of this turn is reported after it returns.
- **Engine facts**: The start and end of a model call (`model_call_start`, `model_call_end`), text and thinking (`text_delta`, `text_end`, `thinking_delta`, `thinking_end`), a tool's request, start, progress, and result (`tool_call`, `tool_start`, `tool_update`, `tool_end`), the position where an input entered the model context (`input_consumed`), usage (`usage`), and other process details (`detail`). The fields and reporting order of each fact are described in the comments of `HarnessFact` in `contract.ts`; the runtime builds messages, logical steps, and tool records from them, and the adapter reports no message IDs, step numbers, or tool outcomes of its own.
- **The facts a minimal engine must report**: A minimal engine that calls no model and has no tools only has to report `input_consumed` for the opening input and then the answer as `text_end` (any `item`, with the full answer as `text`; a streaming engine reports `text_delta` first), and return `{ stopReason: "stop", errorMessage: null }`. The runtime takes the last assistant message that has non-empty text and no tool call as the turn's answer; without text the turn has no answer. Every other fact may be left out:
  - `model_call_start` and `model_call_end` may both be left out; the runtime then starts the message at the first output, ends it when the turn ends, and infers the logical steps itself.
  - When `model_call_end` is reported, its `meta` may be `{}`: `provider` becomes the engine ID, `model` the session's model name, `api` and `usage` are `null`, and `stopReason` is `toolUse` or `stop` depending on whether the message contains a tool call.
  - Without usage, do not report `usage`. Usage is only recorded and shown; it does not affect the run's result. `thinking_*` and `detail` are likewise reported only when there is something to report.
- **Platform tools**: When the model calls a platform tool, the adapter calls `turn.host.invokeTool({ toolCallId, toolName, args, signal, onUpdate })`; the runtime checks the current definition and permissions, runs the tool, and the adapter hands the result back to the engine. Report tools by their platform names; when the engine renamed them, map the names back from the adapter's own registration. When `invokeTool` rejects because the turn was cancelled, report no `tool_end` for that call.
- **Optional capabilities**: `steer(input)` (input during a run, each input accepted or refused on its own) and `interrupt()` (stop the current turn the engine's own way). Without steering, later inputs wait for the next turn; without interruption, the runtime cancels by ending the engine process, and the next turn resumes the native session.
- **Cancellation**: The runtime decides when to cancel. Once it cancels, the turn is always recorded as `aborted` (or the stop reason the runtime gives when it stops the run for its own reasons) with the runtime's own message; the `stopReason` and `errorMessage` that `startTurn` returns are ignored. The adapter only has to stop promptly and return without reporting further facts; a tool that had started but got no result reports no `tool_end`.
- **Close**: `close()` only releases the process and communication resources; the native session files stay in `request.directories.state`.

Meet the delivery requirements item by item from the `CAPABILITIES.md` checklist, such as turning off the engine's built-in subagents, web search, user questions, and plugin marketplaces, keeping no background work across turns, and setting approvals to never ask.

### 6. Test

First prove the interface translation with unit tests, then install on a test instance and run real conversations.

1. **Unit tests**: With Node.js's built-in `node:test`, import `payload/index.mjs` directly on your machine and pass a context you build yourself (`apiVersion: 1`, `hostDir` pointing at the source `payload/`, `sandboxDir: "/opt/ontoplato-engine"`, the two error classes and two helpers as test doubles), plus a stand-in `sandbox.spawn` that starts the program locally (replace sandbox paths with local paths and use a pipe for file descriptor 3). Cover at least: the factory throws for another `apiVersion`; `installed()` returns `true`; after one turn in a new session the facts come in the right order and the opening input was reported with `input_consumed`; the same `engineRef` resumes after close; an unknown `engineRef` throws `NativeSessionMissing`; the turn returns `stopReason: "error"` when the engine process ends; after a cancellation during a turn (the stand-in program holds back its answer and the test calls `interrupt()`, or ends the stand-in process when the adapter has no interruption), `startTurn` returns promptly and reports no further facts. Have the stand-in `sandbox.spawn` record every child process it starts and `kill()` them all in `afterEach`: when an assertion fails the test ends early, and a child process still running with its pipes keeps `node --test` hanging.
2. **Record native traffic**: For a real engine, record the native protocol traffic of the pinned engine program for a plain answer, a platform tool call, steering during a tool, cancellation during a tool, and resuming after close, and replay it in unit tests. `engines/opencode/test/` in the public plugin repository is a complete example.
3. **Verify on a test instance**: After installing and selecting the engine as described in steps 8 and 9, run a plain answer, a platform tool, steering during a run, cancellation during a tool, resuming after a stop, and image input. Verify optional capabilities the adapter does not provide against the runtime stand-in behavior described in step 5. The on-site cancellation scenario applies only to real engines: a minimal engine without tools answers within a few hundred milliseconds, so a cancellation from the page arrives after the turn has ended, and the unit test in item 1 covers cancellation.

Local tests do not go through the real sandbox; sandbox paths, read-only mounts, and network restrictions can be verified only after installation in `agent-runtime`.

### 7. Pack and validate the market package

Execution engine adapters are submitted as `market.json` plus payload; the general steps for packing, validating, and submitting to a source are in [Make and submit market packages](market-packages.md).

1. **Create the package directory**: Use one directory per version, such as `execution-engine-adapter/<publisher>/<name>/<version>/`, containing only `market.json` and `payload/` (or `payload.zip`). `payload/` is the payload directory from step 1, with `adapter.json` and `index.mjs` at its root.
2. **Write `market.json`**: `kind` is `execution-engine-adapter`; `provides` has exactly one item equal to `engineId`; `inputs` is `[]`; `platformRange` covers only platform versions that have the execution engine plugin interface (it exists from 5.1.0 on, so the range must not include 5.0), written as in the market package guide. Using the `engineId` as the name segment of the package ID is recommended (the official OpenCode package does so). Example:

   ```json
   {
     "id": "example:execution-engine-adapter:echo",
     "kind": "execution-engine-adapter",
     "version": "1.0.0",
     "platformRange": "~5.1.0",
     "title": "Echo",
     "description": "Minimal execution engine adapter that echoes each input.",
     "provides": ["echo"],
     "inputs": [],
     "maintainer": { "name": "Example Maintainer", "contact": "https://example.com/contact" }
   }
   ```

3. **Run `market-cli stage`**: The command is in "Pack and validate with `market-cli`" of [Make and submit market packages](market-packages.md), which also says which `--source` to use when the package is only installed from a file. When it exits with `0`, `artifacts/<artifact path>` is the installable market package, containing `ontoplato-market.json` and `payload/`.

### 8. Install into the deployment and restart

Execution engine adapters are deployment-level plugins installed in **Super Admin Console → Market** and take effect after `agent-runtime` restarts.

1. **Install**: As the domainless `superAdmin`, open **Super Admin Console → Market** and install a published version from a source catalog, or click **Install from file** and upload the `package.zip` generated in step 7. Preflight lists the problems that block installation, such as an incompatible API version or architecture, a name clash with a built-in engine, the engine ID already being taken by another market package, an existing installation (use upgrade instead), or a pending removal.
2. **Confirm the pending change**: After installation the payload is written to `agent_runtime_data/engine-plugins/` in the deployment directory (`/data/engine-plugins/` in the container), and the package's **Pending disk changes** in the **Installed** list shows **Pending enable**. Do not edit this directory by hand.
3. **Restart**: Run in the deployment directory:

   ```bash
   docker compose restart agent-runtime
   ```

4. **Check the runtime state**: Return to **Super Admin Console → Market → Installed**; the package's **Runtime this startup** should be **Loaded** with the version just installed. When it shows **Failed**, the reason is on the same row; you can also search the `agent-runtime` log for `External execution engine plugin`.

### 9. Select the engine in an agent and run one turn

1. In the target domain, open **Agent Builder** from the sidebar, open the agent that should use the engine, choose **Execution engine** in the **Model** section first and then the model, and save. The list shows only the engines loaded at this startup; when the engine an agent selected earlier is not loaded, that option is shown as unavailable.
2. A session records the engine it uses on its first run and never changes it. After changing an agent's execution engine, start a new conversation with that agent to use the new engine; existing conversations keep their engine.
3. Send a message in the new conversation and confirm that the engine replies.

## Verify

1. `market-cli stage` exits with `0`, and `artifacts` in standard output lists the package's `id` and `version`.
2. After `agent-runtime` restarts, the package's **Runtime this startup** in **Super Admin Console → Market → Installed** is **Loaded**, and the loaded version equals the installed version.
3. The engine appears in the agent's **Execution engine** list, and a new conversation with it completes one answer; for a real engine, also run the remaining scenarios from item 3 of step 6.

## Rollback and troubleshooting

- **Upgrade**: Install a newer version of the same package ID in **Super Admin Console → Market**; **Pending disk changes** shows **Pending replacement**. Until the restart, the running `agent-runtime` keeps using the loaded version; after the restart, existing sessions resume with their `engineRef` on the new version, so the new version must resume native sessions created by the old one, or report `NativeSessionMissing` or `NativeSessionRebuildRequired` as described in step 5. A market package ID cannot switch to another `engineId`.
- **Uninstall**: Uninstall in **Super Admin Console → Market → Installed**. Uninstallation is refused while any agent still selects the engine, so first switch those agents to another engine in **Agent Builder**; it is also refused while the engine has running or queued runs, so wait for them to finish or cancel them. An engine that is loaded is hidden from the catalog immediately, marked **Pending removal**, and deleted at the next `agent-runtime` restart; a version that was only staged and never loaded is deleted immediately without a restart. Historical sessions that used the engine stay readable but cannot start new runs, and they do not switch to PI.
- **Troubleshooting**:
  - **Runtime state Failed with a reason containing `Incompatible execution engine SPI apiVersion`**: `apiVersion` in `adapter.json` differs from the runtime's interface version; update it against the target version's interface and publish a new version.
  - **Runtime state Failed with a reason containing `Incompatible runtime architecture`**: `architectures` does not include the deployment's runtime architecture.
  - **Runtime state Failed with a reason containing `must default-export a plugin factory function`, `Engine plugin returned id`, or starting with `Engine plugin must`**: `index.mjs` does not default-export a factory function, or the object the factory returns has an `id` other than `engineId` or lacks a member from the table in step 3.
  - **Runtime state Failed with a reason containing `installed() check must return boolean true`**: `installed()` returned something other than `true`. Check the engine program's path and executable bit under `hostDir` inside the `agent-runtime` container, and change `installed()` to throw an error that says what is missing, so the next failure shows the reason directly.
  - **Runtime state Failed with a reason containing `conflicts with a built-in execution engine`**: `engineId` equals a built-in engine; choose another engine ID.
  - **A conversation reports `The engine did not confirm receipt of the opening input`**: The turn did not report `input_consumed` for the opening input.
  - **A conversation reports `Execution engine <engineId> is not installed in this deployment`**: The engine the agent selected was not loaded at this startup or has been uninstalled. Check its runtime state in **Super Admin Console → Market**, or select another engine for the agent.
  - **`market-cli stage` fails**: See "Withdrawal and troubleshooting" in [Make and submit market packages](market-packages.md).

## Related documentation

- [Make and submit market packages](market-packages.md) — Packing, validating, and submitting to a public or private source.
- [Apps and workbench](apps-and-workbench.md) — Installing, upgrading, and uninstalling deployment-level plugins in the market, and how their runtime state is shown.
- [Configure OntoPlato](../deployment/configuration.md) — Sandbox egress policy and mounting site-provided execution engines.
- [Agents and skills](agents-and-skills.md) — Configuring agents, skills, and MCP.
