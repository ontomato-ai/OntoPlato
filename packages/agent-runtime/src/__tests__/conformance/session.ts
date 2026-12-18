import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Duplex } from "node:stream";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
import { runtimeAgentEventSchema } from "@ontomato/contracts/agent-runtime-events";
import type { RuntimeMessage } from "@ontomato/contracts/agent-runtime-messages";
import type { HarnessPlugin, HarnessSession, HarnessTurnHost, HarnessTurnInput } from "../../adapters/contract";
import { HarnessRegistry } from "../../adapters/registry";
import { EngineTurn, type TurnEvent } from "../../engine-turn";
import type { ModelGatewayClient } from "../../gateway-client";
import { resolvedModel } from "../../model";
import { SessionEngines } from "../../session-engines";
import type { RuntimeStore } from "../../store";
import type { ConformanceAdapter } from "./adapter";

export const leaseModel = "conformance-lease";
export const providerModel = "gpt-5.5";
export const providerKey = "conformance-upstream-key";
export const platformPrompt = "Platform fixture instructions.";
export const tool = {
  name: "platform_probe",
  description: "Read a fixture value.",
  parameters: { type: "object", properties: { value: { type: "string" } }, required: ["value"], additionalProperties: false },
};

export const text = (value: string) => ({ type: "text" as const, text: value });
export const input = (id: string, content: string, context: string | null = null): HarnessTurnInput =>
  ({ id, message: { role: "user", content, timestamp: Date.now() }, context });

/** Run through the session owner and the real gateway, with only persistence and the sandbox supplied by the test. */
export async function sessionFixture(
  adapter: ConformanceAdapter,
  plugin: HarnessPlugin,
  gateway: ModelGatewayClient,
  upstream: string,
) {
  const root = await mkdtemp(join(tmpdir(), "engine-conformance-"));
  const scope = { hostId: "fixture", domainId: "fixture" };
  const id = randomUUID();
  const workspace = join(root, "workspace");
  const state = join(root, "native");
  let engineRef: string | null = null;
  let contextDigest: string | null = null;
  const stderr: string[] = [];
  const store = {
    session: async () => ({ workspaceId: null }),
    sessionEngine: async () => ({ engineRef, contextDigest }),
    async saveEngineRef(_scope: unknown, _id: string, ref: string | null, digest: string | null) {
      engineRef = ref;
      contextDigest = digest;
    },
  } as unknown as RuntimeStore;
  const unexpected = () => { throw new Error("Unexpected skill callback"); };
  const owner = new SessionEngines(store, root, gateway, new HarnessRegistry([plugin]), async ({ gatewayUrl, callback }) => {
    await Promise.all([mkdir(join(workspace, "outputs"), { recursive: true }), mkdir(state, { recursive: true })]);
    const directories = { workspace, state, skills: [] };
    const processes: { kill(): void; exited: Promise<number | null> }[] = [];
    return {
      directories, hostWorkspace: workspace, hostState: state,
      gatewayBaseUrl: gatewayUrl + "/v1", callbackBaseUrl: `http://${callback.host}:${callback.port}`,
      spawn(command, args, env) {
        const [program, ...parameters] = adapter.launch(command, args);
        const child = spawn(program, parameters, {
          cwd: workspace, env: { PATH: process.env.PATH, HOME: root, TMPDIR: root, ...env },
          stdio: ["pipe", "pipe", "pipe", "pipe"],
        });
        child.stderr.setEncoding("utf8").on("data", (data: string) => stderr.push(data));
        const processHandle = {
          stdin: child.stdin, stdout: child.stdout, stderr: child.stderr, channel: child.stdio[3] as Duplex,
          exited: new Promise<number | null>((resolve, reject) => {
            child.once("error", reject);
            child.once("close", resolve);
          }),
          kill() { child.kill(); },
        };
        processes.push(processHandle);
        return processHandle;
      },
      async stop() {
        for (const process of processes) process.kill();
        await Promise.all(processes.map(process => process.exited));
      },
    };
  }, (_scope, _id, operation) => operation(), {
    sessionChannelCommand: unexpected, withBusinessCallback: unexpected,
  }, error => { throw error; });

  const config = resolvedModel(leaseModel, "conformance",
    { provider: "openai", apiBase: upstream, apiKey: providerKey },
    { type: "chat", model: providerModel, connection: "conformance", maxRetries: 0, maxOutputTokens: 4096 });
  return {
    workspace,
    stderr,
    open: (engineTools = false, history: RuntimeMessage[] | null = null) => owner.open(scope, id, {
      plugin, config, engineTools, tools: [tool], previousContext: async () => history, skills: [],
      language: "en", limits: codeLimitsSchema.parse({}), signal: new AbortController().signal,
      prompt: () => ({ system: platformPrompt }),
    }),
    release: () => owner.release(scope, id),
    handoffTaken: () => owner.handoffTaken(scope, id),
    async close() {
      try {
        await owner.close();
      } finally {
        await rm(root, { recursive: true });
      }
    },
  };
}

/** Provide the publication metadata supplied by the real runtime after EngineTurn. */
function validatePublishedEvents(events: readonly TurnEvent[], inputs: ReadonlyMap<string, RuntimeMessage>) {
  const messageIds = new Map<string, string>();
  let turnIndex = -1;
  let message: TurnEvent & { type: "message_end" } | undefined;
  let toolResults: RuntimeMessage[] = [];
  for (const event of events) {
    switch (event.type) {
      case "turn_start":
        message = undefined;
        toolResults = [];
        runtimeAgentEventSchema.parse({ type: event.type, turnIndex: ++turnIndex });
        break;
      case "turn_end":
        if (message) runtimeAgentEventSchema.parse({ type: event.type, turnIndex, message: message.message, toolResults });
        break;
      case "input_consumed":
        runtimeAgentEventSchema.parse({
          type: "message_end", messageId: randomUUID(), messageSeq: 0, contextSeq: null, message: inputs.get(event.inputId),
        });
        break;
      case "message_start": {
        const messageId = randomUUID();
        messageIds.set(event.key, messageId);
        runtimeAgentEventSchema.parse({ type: event.type, messageId, message: event.message });
        break;
      }
      case "message_update":
        runtimeAgentEventSchema.parse({
          type: event.type, messageId: messageIds.get(event.key), assistantMessageEvent: event.update,
        });
        break;
      case "message_end":
        runtimeAgentEventSchema.parse({
          type: event.type, messageId: messageIds.get(event.key), messageSeq: 0, contextSeq: null, message: event.message,
        });
        if (event.message.role === "assistant") message = event;
        else toolResults.push(event.message);
        break;
      case "tool_execution_end":
        runtimeAgentEventSchema.parse({
          ...event, result: { ...event.result, details: { ...event.result.details, artifactIds: [] } },
        });
        break;
      case "usage_updated":
        runtimeAgentEventSchema.parse({ ...event, usage: { ...event.usage, messageId: null } });
        break;
      default:
        runtimeAgentEventSchema.parse(event);
    }
  }
}

export function startTurn(
  plugin: HarnessPlugin,
  handle: HarnessSession,
  opening: HarnessTurnInput,
  options: {
    context?: string;
    invokeTool?: HarnessTurnHost["invokeTool"];
    onEvent?: (event: TurnEvent) => void;
  } = {},
) {
  const events: TurnEvent[] = [];
  const inputs = new Map([[opening.id, opening.message]]);
  const assembly = new EngineTurn(async event => {
    events.push(event);
    options.onEvent?.(event);
  }, plugin, leaseModel);
  const done = handle.startTurn({
    runId: randomUUID(), input: opening, context: options.context ?? null,
    host: {
      emit: fact => assembly.fact(fact),
      invokeTool: options.invokeTool ?? (call => { throw new Error(`Unexpected call to ${call.toolName}`); }),
    },
  }).then(async result => {
    await assembly.finish(result.stopReason);
    validatePublishedEvents(events, inputs);
    return result;
  });
  return { events, done, steer: (value: HarnessTurnInput) => {
    inputs.set(value.id, value.message);
    return handle.steer!(value);
  } };
}
