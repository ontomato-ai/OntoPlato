import { createHash } from "node:crypto";
import { logHeaders } from "@ontomato/service-logging";
import { runtimeLogger } from "./logging";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import {
  StreamableHTTPClientTransport,
  StreamableHTTPError,
} from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { SSEClientTransport } from "@modelcontextprotocol/sdk/client/sse.js";
import type { RuntimeToolDeclaration } from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { PlatformTool } from "./platform-tools";

/** Builds an engine-neutral tool declaration from a discovered MCP tool descriptor. */
export function mcpToolDeclaration(tool: {
  name: string;
  description?: string;
  inputSchema: unknown;
}): RuntimeToolDeclaration {
  return {
    name: tool.name,
    description: tool.description ?? tool.name,
    parameters: tool.inputSchema as RuntimeJsonObject,
  };
}
export interface McpConnection {
  id: string;
  name: string;
  url: string;
  headers: Record<string, string>;
  fixedToolNames?: boolean;
}
async function openMcp(
  config: McpConnection,
  correlationId: string,
  signal: AbortSignal,
) {
  signal.throwIfAborted();
  const client = new Client({ name: "ontomato-agent-runtime", version: "1" });
  const fetchWithHeaders: typeof fetch = async (url, init) => {
    const headers = new Headers(logHeaders());
    new Headers(init?.headers).forEach((value, name) => headers.set(name, value));
    for (const [name, value] of Object.entries(config.headers))
      headers.set(name, value);
    headers.set("X-Correlation-Id", correlationId);
    const started = performance.now();
    let outcome: "success" | "failure" = "failure";
    try {
    const response = await fetch(url, {
      ...init,
      headers,
      signal: init?.signal ? AbortSignal.any([signal, init.signal]) : signal,
    });
    outcome = response.ok ? "success" : "failure";
    return response;
    } finally {
      runtimeLogger.downstream({ message: "MCP call completed", target: `mcp:${config.id}`, durationMs: Math.floor(performance.now() - started), outcome: signal.aborted ? "cancelled" : outcome });
    }
  };
  try {
    try {
      await client.connect(
        new StreamableHTTPClientTransport(new URL(config.url), {
          fetch: fetchWithHeaders,
        }),
      );
    } catch (error) {
      if (
        signal.aborted ||
        !(error instanceof StreamableHTTPError) ||
        ![400, 404, 405].includes(error.code ?? 0)
      )
        throw error;
      // Transport negotiation happens only during initialization, before any tool action.
      await client.close();
      signal.throwIfAborted();
      await client.connect(
        new SSEClientTransport(new URL(config.url), {
          fetch: fetchWithHeaders,
        }),
      );
    }
    const tools: Awaited<ReturnType<Client["listTools"]>>["tools"] = [];
    let cursor: string | undefined;
    do {
      signal.throwIfAborted();
      const page = await client.listTools({ cursor }, { signal });
      tools.push(...page.tools);
      cursor = page.nextCursor;
    } while (cursor);
    return { client, tools };
  } catch (error) {
    await client.close().catch(() => {});
    throw error;
  }
}
export async function discoverMcp(
  config: McpConnection,
  correlationId: string,
  signal: AbortSignal,
) {
  const { client, tools } = await openMcp(config, correlationId, signal);
  try {
    return tools;
  } finally {
    await client.close();
  }
}

type DiscoveredTool = Awaited<ReturnType<Client["listTools"]>>["tools"][number];
type ToolBinding = { client: Client; config: McpConnection; tool: DiscoveredTool };

function sourcePrefix(serviceId: string) {
  return `mcp_${createHash("sha256").update(serviceId).digest("hex").slice(0, 12)}__`;
}

function toolAliases(bindings: readonly ToolBinding[], reservedNames: readonly string[]) {
  const groups = new Map<string, ToolBinding[]>();
  for (const binding of bindings) {
    const { name } = binding.tool;
    const group = groups.get(name) ?? [];
    group.push(binding);
    groups.set(name, group);
  }

  const occupied = new Set([...reservedNames, ...groups.keys()]);
  const aliases = new Map<ToolBinding, string>();
  const collisions = [...groups.entries()].filter(([, group]) => group.length > 1);
  collisions.sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0);
  for (const [name, group] of collisions) {
    if (new Set(group.map(({ config }) => config.id)).size !== group.length ||
      group.some(({ config }) => config.fixedToolNames) || reservedNames.includes(name)) {
      throw new Error("Exposed tool names must be unique");
    }
    group.sort((a, b) => a.config.id < b.config.id ? -1 : a.config.id > b.config.id ? 1 : 0);
    for (const binding of group) {
      const prefix = sourcePrefix(binding.config.id);
      const stem = name.replace(/[^a-zA-Z0-9_-]/g, "_");
      let alias: string;
      let suffix = "";
      let attempt = 1;
      do {
        alias = prefix + stem.slice(0, 64 - prefix.length - suffix.length) + suffix;
        suffix = `_${++attempt}`;
      } while (occupied.has(alias));
      occupied.add(alias);
      aliases.set(binding, alias);
    }
  }
  return aliases;
}

/** Connections are already resolved within the run's host/domain scope. */
export async function connectMcp(
  configs: McpConnection[],
  correlationId: string,
  signal: AbortSignal,
  reservedNames: readonly string[] = [],
) {
  const clients: Client[] = [];
  const bindings: ToolBinding[] = [];
  try {
    for (const config of configs) {
      const { client, tools: discovered } = await openMcp(
        config,
        correlationId,
        signal,
      );
      clients.push(client);
      for (const tool of discovered) bindings.push({ client, config, tool });
    }
    const aliases = toolAliases(bindings, reservedNames);
    const tools: PlatformTool[] = bindings.map((binding) => {
      const { client, config, tool } = binding;
      const alias = aliases.get(binding);
      const declaration = mcpToolDeclaration(tool);
      return {
        declaration: alias ? { ...declaration, name: alias, description: `[${config.name}] ${declaration.description}` } : declaration,
        label: alias ? `${config.name}: ${tool.title ?? tool.name}` : tool.title ?? tool.name,
        async execute(call) {
          const response = await client.callTool(
            { name: tool.name, arguments: call.args as Record<string, unknown> },
            undefined,
            {
              signal: call.signal,
              ...(call.onUpdate
                ? {
                    onprogress: (progress) => {
                      const text =
                        progress.message ??
                        (progress.total !== undefined
                          ? `${progress.progress}/${progress.total}`
                          : String(progress.progress));
                      call.onUpdate?.({ text });
                    },
                  }
                : {}),
            },
          );
          const parts = (
            "content" in response ? response.content : []
          ) as Array<Record<string, unknown>>;
          return {
            result: {
              content: parts.map((p) =>
                p.type === "image"
                  ? {
                      type: "image" as const,
                      data: String(p.data),
                      mimeType: String(p.mimeType),
                    }
                  : {
                      type: "text" as const,
                      text:
                        p.type === "text" ? String(p.text) : JSON.stringify(p),
                    },
              ),
              details: {},
            },
            isError: Boolean(response.isError),
          };
        },
      };
    });
    return {
      tools,
      close: async () => {
        await Promise.allSettled(clients.map((c) => c.close()));
      },
    };
  } catch (error) {
    await Promise.allSettled(clients.map((c) => c.close()));
    throw error;
  }
}
