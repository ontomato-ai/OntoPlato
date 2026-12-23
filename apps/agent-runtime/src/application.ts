import { discoverHarnessesWithPlugins } from "@ontomato/agent-runtime/adapters/installed";
import type { HarnessRegistry } from "@ontomato/agent-runtime/adapters/registry";
import type { SessionEngineSandboxFactory } from "@ontomato/agent-runtime/session-engines";
import { runtimeLogger } from "@ontomato/agent-runtime/logging";
import "dotenv/config";
import path from "node:path";
import { databaseUrl } from "./database.js";
import { z } from "zod";
import {
  AgentRuntime,
  RuntimeStore,
  createRuntimeHttp,
  parseDeploymentEgressPolicy,
} from "@ontomato/agent-runtime";
import { ModelGatewayProcess } from "@ontomato/agent-runtime/gateway-process";
import { ModelGatewayClient } from "@ontomato/agent-runtime/gateway-client";

function jsonSetting(name: "AGENT_RUNTIME_HOSTS" | "AGENT_CHANNEL_PROVIDERS") {
  try {
    return JSON.parse(process.env[name] || "[]") as unknown;
  } catch {
    // JSON.parse errors quote input; these settings can contain service credentials.
    throw new Error(`Invalid JSON in ${name}`);
  }
}

const hostSchema = z
  .array(
    z.object({
      id: z.string().min(1),
      token: z.string().min(1),
      providers: z.array(z.string()),
      publishProviders: z.array(z.string()).optional(),
      domainSkills: z.boolean().optional(),
      domainLifecycle: z.boolean().optional(),
      domainHistory: z.boolean().optional(),
      channelGateway: z.boolean().optional(),
      enginePlugins: z.boolean().optional(),
    }),
  )
  .min(1);
export async function startAgentRuntime(
  sandboxFactory: (store: RuntimeStore, root: string) => SessionEngineSandboxFactory,
  engineRegistry?: HarnessRegistry,
) {
  const hosts = hostSchema.parse(jsonSetting("AGENT_RUNTIME_HOSTS"));
  const egressPolicy = parseDeploymentEgressPolicy(process.env.SANDBOX_EGRESS_POLICY);
  const root = path.resolve(process.env.AGENT_RUNTIME_ROOT || "data/agent-runtime");
  const store = new RuntimeStore(
    databaseUrl(process.env),
    process.env.AGENT_RUNTIME_SCHEMA || "agent_runtime",
  );
  let modelGateway: ModelGatewayProcess | undefined;
  let runtime: AgentRuntime | undefined;
  try {
    // Claim the exclusive PostgreSQL runtime-owner advisory lock before touching `<root>/engine-plugins/`.
    await store.initialize();
    const discovered = engineRegistry
      ? { registry: engineRegistry, startupSnapshots: undefined }
      : await discoverHarnessesWithPlugins({ root });
    const listenHost = process.env.AGENT_RUNTIME_HOST || "127.0.0.1";
    const port = Number(process.env.AGENT_RUNTIME_PORT || 3001);
    const python = process.env.AGENT_RUNTIME_PYTHON || "python3";
    // The gateway runs the LiteLLM SDK in the skills environment's interpreter; every model call goes through it.
    modelGateway = await ModelGatewayProcess.start(python);
    runtime = new AgentRuntime({
      gateway: new ModelGatewayClient(modelGateway.addresses.controlUrl, modelGateway.addresses.dataUrl),
      worker: {
        development:
          process.env.NODE_ENV === "development" || process.env.NODE_ENV === "test",
        python,
      },
      store,
      hosts,
      root,
      engineRegistry: discovered.registry,
      enginePluginStartupSnapshots: discovered.startupSnapshots,
      openEngineSandbox: sandboxFactory(store, root),
      egressPolicy,
      modelRuntimeToken: process.env.ONTOMATO_MODEL_RUNTIME_TOKEN,
      modelInferenceToken: process.env.AGENT_RUNTIME_MODEL_INFERENCE_TOKEN,
      modelSeed: { baseUrl: process.env.LLM_BASE_URL, apiKey: process.env.LLM_API_KEY, modelName: process.env.LLM_MODEL },
      agentProviders: z.array(z.object({ id: z.string().min(1), hostId: z.string().min(1), url: z.string().url(), token: z.string().min(1) }).strict()).parse(jsonSetting("AGENT_CHANNEL_PROVIDERS")),
      executionConcurrency: process.env.AGENT_RUNTIME_EXECUTION_CONCURRENCY
        ? z.coerce.number().int().positive().parse(process.env.AGENT_RUNTIME_EXECUTION_CONCURRENCY) : undefined,
      preparationConcurrency: process.env.AGENT_RUNTIME_PREPARATION_CONCURRENCY
        ? z.coerce.number().int().positive().parse(process.env.AGENT_RUNTIME_PREPARATION_CONCURRENCY) : undefined,
      startupConcurrency: process.env.AGENT_RUNTIME_STARTUP_CONCURRENCY
        ? z.coerce.number().int().positive().parse(process.env.AGENT_RUNTIME_STARTUP_CONCURRENCY) : undefined,
      startupQueueCapacity: process.env.AGENT_RUNTIME_STARTUP_QUEUE_CAPACITY
        ? z.coerce.number().int().nonnegative().parse(process.env.AGENT_RUNTIME_STARTUP_QUEUE_CAPACITY) : undefined,
      eventBufferSize: process.env.AGENT_RUNTIME_EVENT_BUFFER_SIZE
        ? z.coerce
            .number()
            .int()
            .positive()
            .parse(process.env.AGENT_RUNTIME_EVENT_BUFFER_SIZE)
        : undefined,
    });
    await runtime.initialize();
    if (runtime.egressProxy.protectedSubnets.length > 0) {
      runtimeLogger.info(
        `Sandbox egress permanently blocks deployment container subnets: ${runtime.egressProxy.protectedSubnets.join(", ")}\n`,
      );
      if (
        runtime.egressProxy.protectedSubnets.every(
          (cidr) =>
            (!cidr.includes(":") && cidr.endsWith("/32")) ||
            (cidr.includes(":") && cidr.endsWith("/128")),
        )
      ) {
        runtimeLogger.warn(
          "Sandbox egress only detected host-scoped (/32 or /128) container interfaces; peer container subnets in point-to-point networks could not be inferred automatically.\n",
        );
      }
    } else if (!runtime.worker.development) {
      runtimeLogger.warn(
        "Sandbox egress detected no deployment container subnets (not running inside a recognized container network); container-subnet protection is inactive.\n",
      );
    }
    if (runtime.worker.development)
      runtimeLogger.warn(
        "Agent runtime development mode: worker UID isolation and per-worker process-count limits are disabled; Darwin lacks address-space rlimits and Windows lacks POSIX rlimits. This is not production isolation.\n",
      );
    const activeRuntime = runtime;
    const activeModelGateway = modelGateway;
    const server = createRuntimeHttp(activeRuntime).listen(
      port,
      listenHost,
      () => {
        runtimeLogger.info(
          `Agent runtime listening on ${JSON.stringify(server.address())}\n`,
        );
      },
    );
    // Model timeouts and retries are owned solely by the model gateway; do not cut off requests here.
    server.requestTimeout = 0;
    let stopping = false;
    const stop = async () => {
      if (stopping) return;
      stopping = true;
      server.close();
      await activeRuntime.close();
      await activeModelGateway.stop();
      server.closeAllConnections();
    };
    process.once("SIGTERM", () => {
      void stop();
    });
    process.once("SIGINT", () => {
      void stop();
    });
  } catch (error) {
    if (runtime) {
      await runtime.close().catch(() => {});
    } else {
      await store.close().catch(() => {});
    }
    if (modelGateway) {
      await modelGateway.stop().catch(() => {});
    }
    throw error;
  }
}

