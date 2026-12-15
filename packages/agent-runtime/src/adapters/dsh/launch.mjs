import { once } from "node:events";
import { Context } from "@deepseek-ai/cordis";
import { HarnessSdkJsonRpcServer } from "@deepseek-ai/dsh-sdk-jsonrpc-server";
import { JsonRpcLineTransport } from "@deepseek-ai/dsh-sdk-protocol";
import { registerGateway } from "./gateway.mjs";
import { openBridge } from "./bridge.mjs";
import { profile } from "./profile.mjs";

// Cordis publishes FiberState.ACTIVE as an inlined const enum.
const activeFiber = 2;

const config = JSON.parse(process.env.ONTO_DSH_CONFIG);
const lease = process.env.ONTO_DSH_LEASE;
delete process.env.ONTO_DSH_CONFIG;
delete process.env.ONTO_DSH_LEASE;

const plugins = profile(config);
if (process.argv[2] === "--dump-config") {
  process.stdout.write(JSON.stringify(plugins.map(([name, config]) => ({ name, config })), null, 2) + "\n");
} else {
  await serve();
}

async function serve() {
  const bridge = openBridge();
  const transport = new JsonRpcLineTransport(process.stdin, process.stdout);
  const modules = await Promise.all(plugins.map(async ([name, config]) => {
    const plugin = await import(name);
    return [name, plugin.default ?? plugin, config ?? {}];
  }));

  let instance;
  async function start() {
    const ctx = new Context();
    try {
      for (const [name, plugin, config] of modules) {
        const fiber = await ctx.plugin(plugin, config);
        if (fiber.state !== activeFiber) throw new Error(`DSH plugin did not activate: ${name}`);
      }
      registerGateway(ctx, config.model, lease);
      bridge.attach(ctx, config.tools);
      return { ctx, sdk: new HarnessSdkJsonRpcServer(ctx, transport) };
    } catch (error) {
      await ctx.fiber.dispose();
      throw error;
    }
  }

  async function shutdown() {
    const { ctx, sdk } = instance;
    try {
      await sdk.shutdown();
    } finally {
      await ctx.fiber.dispose();
      instance = undefined;
    }
    return {};
  }

  transport.onRequest(async (method, params) => {
    if (method === "initialize") instance = await start();
    if (method === "shutdown") return shutdown();
    return instance.sdk.handleRequest(method, params);
  });
  const terminate = () => {
    process.exitCode = 143;
    process.stdin.destroy();
  };
  process.once("SIGTERM", terminate);
  transport.start();
  try {
    await once(process.stdin, "close");
  } finally {
    process.removeListener("SIGTERM", terminate);
    if (instance) await shutdown();
    transport.close();
    bridge.close();
  }
}
