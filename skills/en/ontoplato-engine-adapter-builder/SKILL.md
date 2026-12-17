---
name: ontoplato-engine-adapter-builder
description: Develop, test, and install an OntoPlato execution engine adapter (an `adapter.json` declaration plus an `index.mjs` factory under the execution engine plugin interface) to connect a coding Agent engine that has no adapter yet, pack it as a market package, install it into a deployment, select it in an agent, and run one turn, submitting it to a market source when needed. PI, Codex, DeepSeek Harness, and Claude Code are built in and OpenCode has an official market package, so install or mount those per the documentation instead of developing one; use ontoplato-agent-builder only to switch an agent's engine or change its configuration; use ontoplato-adapter-builder to add a new data source type; use ontoplato-identity-plugin-builder for external sign-in or directory sync.
compatibility: Requires Node.js 24+, pnpm 9, and the OntoPlato source at the target version (to read the interface source and run market-cli); installing into a deployment for verification requires a domainless superAdmin account and docker compose access to the deployment directory.
---

# Execution Engine Adapter Builder

Use this skill to connect a new coding Agent engine to OntoPlato: write an execution engine adapter, test it, pack it as a market package, install it into the deployment from **Super Admin Console → Market**, restart `agent-runtime`, select it in an agent, and run one turn. An adapter only translates: it turns the input, prompt, platform tools, and model lease the runtime hands over into the engine's native calls, and reports what the engine did, in order, as engine facts. Session records, platform tool execution and authorization, cancellation, and presentation belong to the runtime, and the adapter does not redo them.

Each fact has one owner. This skill covers only the development workflow, key decisions, common mistakes, and completion evidence:

- **Interface semantics, the sandbox, packing, and installation steps**: the documentation page *Execution engine adapter development and installation* ("the documentation" below). Read the relevant sections as needed. When `ontoplato-product-guide` is installed alongside this skill, read `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/execution-engine-adapters.md`; otherwise read `docs/en/capabilities/execution-engine-adapters.md` in the OntoPlato source at the target version.
- **Packing, validating, and submitting to the market**: the documentation page *Make and submit market packages* ("the market documentation" below), in the same place under the file name `capabilities/market-packages.md`.
- **Interface signatures**: the source at the target version. Before coding, read `packages/agent-runtime/src/adapters/contract.ts` in full (`HarnessPlugin`, the session, the facts `HarnessFact`, and the factory context); the validation rules for `adapter.json` are in `packages/contracts/src/execution-engine-plugins.ts`, and the delivery checklist is `packages/agent-runtime/src/adapters/CAPABILITIES.md`.
- **Real example**: `engines/opencode/` in the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins): `payload/index.mjs` (factory and session), `launch.mjs` (the in-sandbox launcher that talks to the adapter over file descriptor 3), `events.mjs` (native events to engine facts), `items.mjs` (inputs to native input), `assemble.sh` and `sources.lock` (downloading and verifying dual-arch binaries to assemble the payload), `test/` (native traffic replay tests), plus the "Execution Engine Adapters" section of that repository's README.

## Choose the requested scope

| User goal | Approach and completion evidence |
| --- | --- |
| Use PI, Codex, DeepSeek Harness, Claude Code, or OpenCode | No code. The first four are built in (the site mounts the Claude Code program via the link in the documentation's "Prerequisites"); for OpenCode, install the official package from the market and restart `agent-runtime`. Done when the engine can be chosen in an agent's execution engine list. |
| Only switch an agent's engine | No code. Use `ontoplato-agent-builder`, or follow the documentation's "Select the engine in an agent and run one turn". |
| New engine: develop an adapter | Complete steps 1 to 4 below and deliver the adapter project, passing unit tests, and a market package that passes `market-cli stage`. |
| New engine: run it on a site | On top of the previous row, install, restart, and select it as in step 5. Done when the runtime state is **Loaded** and a new conversation completes one answer; a real engine must also pass the scenarios in item 3 of the documentation's "Test". Without `superAdmin` or deployment directory access, deliver the market package and installation steps and state that the site verification has not been done. |
| Submit to a public or private market | On top of a finished adapter, submit as in step 6. Done when the pull request is merged and, after the source publishes, the package can be found in the market catalog. |

## Non-negotiable rules

1. **`index.mjs` runs inside the `agent-runtime` process; the engine runs only in the sandbox.** The factory and session objects only start the engine and translate; the engine program, model requests, file changes, and commands all run in the sandbox through `request.sandbox.spawn`. `index.mjs` imports only Node.js built-in modules and relative paths inside the payload, never OntoPlato packages: the runtime imports it by path from the installation directory, where platform packages do not resolve.
2. **Session errors use only the classes from the context, without mixing their meanings.** Throw `context.errors.NativeSessionMissing` only when the native session does not exist, and `context.errors.NativeSessionRebuildRequired("tools-changed")` only when the tool surface changed and the engine cannot update it in place; throw every other failure as it is. Same-named classes of your own are not recognized by the runtime, and wrapping other failures in these two makes the runtime drop and rebuild the native session, losing the user's context.
3. **Report `input_consumed` for every input from the engine's own confirmation, the opening input included.** Without it for the opening input the run ends with an error, and guessing the position by matching text records steered inputs in the wrong place. When the engine has no such confirmation, use the native event in which the engine actually handed this input to the model.
4. **A failed turn is a return value, and cancelled tools do not end.** A failure the engine cannot recover from (including its process exiting) returns `stopReason: "error"` with a readable message instead of throwing, and no fact of the turn follows the return. Only a tool that started running reports `tool_end`, and only with a real result; one left without a result by cancellation stays open and the runtime records its outcome as unknown, so never report it as failed. The runtime decides and records cancellation: once it cancels, the turn is always recorded as cancelled and the value `startTurn` returns is ignored, so the adapter only has to return promptly (see "Cancellation" in the documentation's "Open, resume, and close sessions").
5. **Models are reached only through this session's gateway lease.** Every model request (including auxiliary calls such as compaction and titles) goes to `request.model.baseUrl` with the lease token and `request.model.model`. Read no host credentials and configure no upstream address or key. Turn off the engine's built-in subagents, web search, user questions, plugin marketplaces, and the rest per `CAPABILITIES.md`, and configure approvals to never ask instead of having the adapter approve on the user's behalf.
6. **`engineId` never changes once published.** A session records the engine ID on its first run, and the market package ID is bound to it; a new ID is a different engine, and sessions that used the old ID can no longer run.

## Development workflow

### 1. Decide how to connect the engine

Confirm the following with the user and ask only for what is missing; look up everything else yourself:

- **Target version**: The release tag of the site's OntoPlato. It decides which interface and documentation to read and the `apiVersion` in `adapter.json` (equal to that version's `HARNESS_PLUGIN_API_VERSION`). For a development build without a release tag, use the `revision` of `ontoplato` in `build.sources` returned by the instance's `GET /api/health`.
- **The engine's programmatic interface**: Read the engine's official documentation and source and choose an interface it officially supports, such as a JSON protocol over standard input and output, a local `serve` with SSE, or an official SDK. When a launcher is needed (OpenCode's `launch.mjs`), start it with the engine in the sandbox and talk to the adapter over file descriptor 3; never open a port from the engine to outside the sandbox. When the public interface lacks a capability and the engine supports in-process plugins, a bridge plugin shipped in the payload may fill it (OpenCode's `bridge-plugin/` uses one to bring platform tools into the engine).
- **Model protocol**: Which of the gateway's protocols the engine can use (OpenAI Chat Completions, OpenAI Responses, Anthropic Messages). An engine that supports none of them cannot be connected; tell the user so instead of converting protocols yourself.
- **Capability choices**: Provide steering (`steer`), interruption (`interrupt`), and history import (`importsHistory`) only when the engine natively supports them; leave out what it cannot do, since the runtime stands in, and do not invent another route to fill the gap. Write the conclusion and evidence for each into the adapter README.
- **Distribution and source**: The engine program ships in the payload, so first check that its license allows redistribution and collect the license files. An adapter that serves only one customer, or whose license does not allow public distribution, goes only to a private source; ask the user when unsure.

### 2. Create the directory, declaration, and factory

Write them following the documentation's "Create the adapter directory", "Write the `adapter.json` declaration", and "Implement the `index.mjs` factory". Key decisions:

- **Check the version first in the factory**: Throw when `context.apiVersion` differs from the version the adapter implements; that surfaces the problem earlier than loading against a mismatched interface.
- **`installed()` only probes, and fails by throwing**: Check under `context.hostDir` that the engine program exists and is executable. When something is missing, throw an error that says what is missing; the market's runtime state shows that message verbatim. Returning `false` only yields a generic reason, and the site cannot tell what is missing. For an engine that ships only a script run by node in the sandbox, what to probe and how to write `architectures` are in "Script-only engine" of the documentation's "Start the engine program in the sandbox".
- **Choose the architecture by `process.arch`**: The runtime does not pass the architecture. When the payload carries `bin/linux-amd64/` and `bin/linux-arm64/`, the factory picks the same relative path by `process.arch`, probing under `hostDir` and starting under `sandboxDir`. List in `architectures` of `adapter.json` only the architectures the payload really carries.
- **`describeTool` classifies only the engine's own command and file-change tools**; reading files, searching, and everything else is `other`, and platform tools never go through it.

### 3. Implement the session

Write it following the documentation's "Start the engine program in the sandbox" and "Open, resume, and close sessions"; the fields and order of facts follow the comments of `HarnessFact` in `contract.ts`. Key decisions:

- **Native session files go only in `request.directories.state`**, and the engine's configuration and bridge plugin directories are generated at every start, never kept in a location that tools can write and that persists across turns.
- **Verify resumption all the way**: The same `engineRef` must resume after close, after cancellation, and after an adapter upgrade, without replaying tools from history. To tell whether the tool surface changed, compute `context.helpers.toolSurfaceSignature(request.tools, request.engineTools)` and compare it with the signature stored in the native state.
- **`await` each fact in the order it happened**: When engine events arrive concurrently, report them through one queue (OpenCode's session does it with one Promise chain) so later facts never overtake earlier ones.
- **A tool's request, start, and result are separate facts**: `tool_start` ends the current assistant message. When the engine starts or finishes a tool before the model output has ended, hold that call's `tool_start` and `tool_end` and report them in order once the model output ends; otherwise later text is split into another message.
- **No child process outlives a turn**; `close()` only ends the process and leaves the native files on disk.
- **Get the minimal facts working first**: Which facts must be reported and which may be left out (`model_call_*`, `meta`, `usage`) is in the documentation's "The facts a minimal engine must report"; do not invent data to fill them in.

### 4. Test

Follow the documentation's "Test". At minimum, write a stand-in context and a stand-in sandbox with `node:test` (starting the program locally with a pipe for file descriptor 3) and cover every item listed there. For a real engine, record native traffic of the pinned engine for a plain answer, a platform tool, steering during a tool, cancellation during a tool, and resuming after close, and replay it, as in OpenCode's `test/`. Local tests prove the translation; sandbox paths, read-only mounts, and network restrictions count as verified only after installation in `agent-runtime`.

### 5. Pack, install, and select

1. **Assemble the payload**: Engine binaries stay out of git. Like OpenCode's `assemble.sh` and `sources.lock`, record each architecture's download URL and SHA-256; at assembly time download, verify, and check the ELF architecture, then put the binaries into the payload with the adapter files. The payload may not contain symbolic links; the capacity limits are in the documentation's "Create the adapter directory".
2. **Pack the market package**: Create the package directory and write `market.json` as in the documentation's "Pack and validate the market package", then run `market-cli stage` as in the market documentation; continue only when it exits with `0`. When the package is only installed from a file, choose `--source private` as the market documentation says.
3. **Install**: Install from file and run `docker compose restart agent-runtime` as in the documentation's "Install into the deployment and restart", then confirm in **Super Admin Console → Market → Installed** that **Runtime this startup** is **Loaded**. When it shows **Failed**, match the reason against the documentation's "Rollback and troubleshooting", fix it, and pack and install again under a new version number.
4. **Select and run**: Choose this **Execution engine** in the agent's **Model** section as in the documentation's "Select the engine in an agent and run one turn", then start a new conversation and send a message. Existing conversations do not switch engines, so verify only in a new conversation.

### 6. Publish to the market

Do this only when the user wants the adapter in a public or private market, or wants other deployments to install it from a source catalog; for a single site, installing from file in step 5 is enough. Follow the market documentation for packing, validating, and submitting; only the decisions specific to execution engine adapters are listed here:

- **Choose the source**: The engine binaries in the payload are distributed with the market package, so decide on the public source from the license checked in step 1; an adapter that serves only one customer goes only to a private source. Ask the user when unsure; never default to public.
- **Package ID and version**: Use `<publisher>:execution-engine-adapter:<name>`, preferably with the `engineId` as the name segment; `provides` is exactly `[engineId]` and `inputs` is `[]`. The same package ID can never switch to another `engineId`. Publish changes under a new version number, since published versions cannot be overwritten; a new version must resume native sessions created by the old one, or report the errors in rule 2 so the runtime rebuilds them.
- **Submission shape for the public source**: The public plugin repository accepts static package directories as well as packages assembled on demand by an assembly script (OpenCode uses the latter, registered in that repository's `market/assemblies.json`); the "Public Market" section of that repository's README is authoritative.
- **Completion evidence**: `market-cli stage` exits with `0` and lists the package; on a test instance, the generated package installed with **Install from file** shows **Loaded** after the restart, and a new conversation completes one turn. When submitting to a source, deliver the pull request link and state that the package is not visible in market catalogs until it is merged and published.

## Common mistakes

| Symptom | Cause and fix |
| --- | --- |
| `market-cli stage` reports `Missing required payload/adapter.json` or `Missing required payload/index.mjs` | These files are missing from the root of the package directory's `payload/`, or wrapped in an extra directory. `adapter.json` and `index.mjs` go directly under `payload/`. |
| `market-cli stage` reports `Incompatible execution engine API version` | `apiVersion` in `adapter.json` differs from the version of the source running `market-cli`; check that the target version is checked out. |
| `market-cli stage` reports `Manifest provides [...] must strictly equal [...]` | `provides` in `market.json` is not exactly one item equal to `engineId`. |
| Runtime state **Failed** with a reason containing `Cannot find package` or `Cannot find module` | `index.mjs` imports a package outside the payload. Use Node.js built-in modules, or put the dependency in the payload and import it by relative path. |
| Runtime state **Failed** with a reason containing `installed() check must return boolean true` | `installed()` did not return `true`. Usually it probed a path under `sandboxDir`, the binary lacks its executable bit, or the architecture directory does not match `process.arch`. Change it to throw an error that says what is missing, so the reason shows directly. |
| A conversation reports `The engine did not confirm receipt of the opening input` | The opening input was not reported with `input_consumed`; see rule 3. |
| Every resume creates a new native session and the context is lost | `open` wraps other failures in `NativeSessionMissing`, or the native files are not written to `request.directories.state`. |
| Tools show as failed after cancellation | The adapter reported `tool_end` for a tool without a result; see rule 4. |
| The new engine is missing from an agent's execution engine list | `agent-runtime` has not been restarted since installation, or the runtime state is **Failed**. |

## Before delivery

- [ ] The engine interface, model protocol, choices for the three optional capabilities, and the license conclusion are confirmed with the user and written into the adapter README.
- [ ] Unit tests cover every item in item 1 of the documentation's "Test" and all pass; for a real engine, the native traffic replay tests pass too.
- [ ] Every item of the `CAPABILITIES.md` delivery checklist is met, and anything that cannot be met is stated as such.
- [ ] `market-cli stage` exits with `0`; the payload has no symbolic links, and `architectures` matches the binaries in the payload.
- [ ] Code, tests, README, and examples use only placeholder addresses such as `*.example.com` or `192.0.2.x` and dummy credentials such as `change-me`, with no real addresses, customer names, or credentials.
- [ ] When installed on a site, the runtime state is **Loaded**, a new conversation completes one turn, and a real engine passes the scenarios in item 3 of the documentation's "Test"; when not installed, state clearly that site verification has not been done.
- [ ] When publishing, the source is confirmed with the user and the pull request link is delivered.
