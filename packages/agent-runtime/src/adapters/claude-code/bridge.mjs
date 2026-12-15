import { randomUUID } from "node:crypto";
import { mkdir, stat } from "node:fs/promises";
import { Socket } from "node:net";
import { dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { PassThrough } from "node:stream";
import { pathToFileURL } from "node:url";
import { ClaudeEvents } from "./events.mjs";

const program = process.argv[2];
const packages = dirname(dirname(program));
const sdk = await import(pathToFileURL(join(packages, "@anthropic-ai/claude-agent-sdk/sdk.mjs")));
const { ListToolsRequestSchema, CallToolRequestSchema } = await import(
  pathToFileURL(join(packages, "@modelcontextprotocol/sdk/dist/esm/types.js"))
);
const channel = new Socket({ fd: 3 });
const lines = createInterface({ input: channel, crlfDelay: Infinity });
const frames = lines[Symbol.asyncIterator]();
const send = data => channel.write(JSON.stringify(data) + "\n");
const input = new PassThrough({ objectMode: true });
const pending = new Map();
let active;
let query;

function waitForTool(toolCallId, { signal, sendNotification }, progressToken) {
  const response = Promise.withResolvers();
  let progress = 0;
  pending.set(toolCallId, {
    ...response,
    async update(message) {
      if (progressToken === undefined) return;
      await sendNotification({ method: "notifications/progress", params: {
        progressToken, progress: ++progress, message,
      } });
    },
  });
  const cancel = () => response.reject(signal.reason);
  signal.addEventListener("abort", cancel, { once: true });
  return response.promise.finally(() => {
    signal.removeEventListener("abort", cancel);
    pending.delete(toolCallId);
  });
}

function toolOutput(content) {
  return content.map(block => block.type === "text" ? { type: "text", text: block.text } : {
    type: "image", data: block.data, mimeType: block.mimeType,
  });
}

async function open({ engineRef, directories, model, prompt, tools, nativeTools }) {
  const config = join(directories.state, "claude");
  const project = "ontoplato-session";
  await mkdir(config, { recursive: true });
  if (engineRef) {
    try {
      await stat(join(config, "projects", project, `${engineRef}.jsonl`));
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      send({ type: "missing" });
      return;
    }
  }
  const sessionId = engineRef ?? randomUUID();
  const platformNames = new Map(tools.map(tool => [`mcp__platform__${tool.name}`, tool.name]));
  const platform = sdk.createSdkMcpServer({ name: "platform", tools: [] });
  platform.instance.server.registerCapabilities({ tools: {} });
  platform.instance.server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools: tools.map(tool => ({
    name: tool.name, description: tool.description, inputSchema: tool.parameters,
  })) }));
  platform.instance.server.setRequestHandler(CallToolRequestSchema, async ({ params }, request) => {
    const toolCallId = params._meta?.["claudecode/toolUseId"];
    if (typeof toolCallId !== "string") throw new Error("Claude Code MCP call did not identify its tool use");
    const call = await active.toolCall(toolCallId);
    const waiting = waitForTool(toolCallId, request, params._meta.progressToken);
    send({ type: "invoke", ...call });
    const { result, isError } = await waiting;
    return { content: toolOutput(result.content), isError };
  });
  const name = model.model;
  query = sdk.query({ prompt: input, options: {
    cwd: directories.workspace,
    ...(engineRef ? { resume: sessionId } : { sessionId }),
    pathToClaudeCodeExecutable: program,
    model: name,
    systemPrompt: { type: "preset", preset: "claude_code", append: prompt.system },
    permissionMode: "bypassPermissions",
    allowDangerouslySkipPermissions: true,
    permissionPrompts: "none",
    settingSources: [],
    settings: { disableAllHooks: true, autoMemoryEnabled: false },
    skills: [],
    plugins: [],
    tools: nativeTools,
    extraArgs: { "disable-slash-commands": null },
    ...(nativeTools.length ? { hooks: {
      PreToolUse: [{ matcher: nativeTools.join("|"), hooks: [async (_tool, id) => {
        await active.nativeStart(id);
        return {};
      }] }],
      PostToolUse: [{ matcher: nativeTools.join("|"), hooks: [async (tool, id) => {
        const result = tool.tool_name === "Bash"
          ? [tool.tool_response.stdout, tool.tool_response.stderr].filter(Boolean).join("\n")
          : tool.tool_response;
        active.nativeEnd(id, result, false);
        return {};
      }] }],
      PostToolUseFailure: [{ matcher: nativeTools.join("|"), hooks: [async (tool, id) => {
        if (!tool.is_interrupt) active.nativeEnd(id, tool.error, true);
        return {};
      }] }],
    } } : {}),
    mcpServers: tools.length ? { platform } : {},
    strictMcpConfig: true,
    persistSession: true,
    includePartialMessages: true,
    env: {
      PATH: process.env.PATH,
      HOME: config,
      TMPDIR: process.env.TMPDIR,
      LANG: process.env.LANG,
      CLAUDE_CONFIG_DIR: config,
      CLAUDE_CODE_PROJECT_DIR_NAME: project,
      CLAUDE_CODE_PROVIDER_MANAGED_BY_HOST: "1",
      ANTHROPIC_BASE_URL: model.baseUrl.replace(/\/v1\/?$/, ""),
      ANTHROPIC_AUTH_TOKEN: model.token,
      ANTHROPIC_MODEL: name,
      ANTHROPIC_DEFAULT_FABLE_MODEL: name,
      ANTHROPIC_DEFAULT_HAIKU_MODEL: name,
      ANTHROPIC_DEFAULT_SONNET_MODEL: name,
      ANTHROPIC_DEFAULT_OPUS_MODEL: name,
      ANTHROPIC_SMALL_FAST_MODEL: name,
      ...(model.maxOutputTokens === null ? {} : { CLAUDE_CODE_MAX_OUTPUT_TOKENS: String(model.maxOutputTokens) }),
      CLAUDE_CODE_MAX_CONTEXT_TOKENS: String(model.contextWindow),
      CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: process.env.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC,
      CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL: "1",
      CLAUDE_CODE_DISABLE_POLICY_SKILLS: "1",
      CLAUDE_CODE_DISABLE_BACKGROUND_TASKS: "1",
      CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
      CLAUDE_CODE_DISABLE_REPLAYED_THINKING_PROBE: "1",
      CLAUDE_CODE_MAX_RETRIES: "0",
      ENABLE_TOOL_SEARCH: "false",
    },
    stderr: chunk => process.stderr.write(chunk),
  } });
  await query.initializationResult();
  send({ type: "ready", engineRef: sessionId });
  return { sessionId, platformNames };
}

async function receive({ sessionId, platformNames }) {
  for await (const line of frames) {
    const frame = JSON.parse(line);
    switch (frame.type) {
      case "turn": {
        const uuid = randomUUID();
        active = new ClaudeEvents(send, platformNames, uuid, frame.inputId);
        input.write({ type: "user", uuid, session_id: sessionId, parent_tool_use_id: null,
          message: { role: "user", content: frame.content } });
        break;
      }
      case "tool_result":
        pending.get(frame.toolCallId)?.resolve(frame);
        break;
      case "tool_progress":
        await pending.get(frame.toolCallId)?.update(frame.message);
        break;
      case "tool_error":
        pending.get(frame.toolCallId)?.reject(new Error(frame.error));
        break;
      case "interrupt":
        await query.interrupt();
        for (const tool of pending.values()) tool.reject(new Error("Claude Code turn interrupted"));
        break;
      default:
        throw new Error(`Unknown Claude Code host message ${frame.type}`);
    }
  }
  input.end();
  query.close();
}

const first = await frames.next();
try {
  const session = await open(JSON.parse(first.value));
  if (session) {
    const drain = async () => {
      for await (const message of query) {
        if (!active) continue;
        active.receive(message);
      }
      lines.close();
    };
    await Promise.all([receive(session), drain()]);
  }
} catch (error) {
  send({ type: "error", message: error instanceof Error ? error.message : String(error) });
  input.end();
  query?.close();
  process.exitCode = 1;
} finally {
  lines.close();
  channel.end();
}
