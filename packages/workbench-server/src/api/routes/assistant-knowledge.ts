import type { Request, Response } from "express";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { context } from "../utils/agent-host";
import { createStreamableMcpRouter, textJson } from "../utils/mcp-route";
import { createLogger } from "../../logging/logger";
import { credentialsForRun } from "../../services/assistant/execution";
import { agentKnowledgeTools } from "../../services/episteme/agent-tools";
import { HttpError } from "../../utils/errors";
import type { RuntimeCallback } from "../../services/agent-runtime/callback-credential";

export async function assistantKnowledge(req: Request, res: Response) {
  const callback = res.locals.runtimeCallback as RuntimeCallback | undefined;
  if (!callback || callback.runId !== req.params.runId) throw new HttpError(403, "Active run callback required", "FORBIDDEN");
  const { owner, credentials } = context(req);
  const executor = await credentialsForRun(owner, callback.runId, credentials, undefined, callback.run);
  const tools = await agentKnowledgeTools({ domainId: owner.domainId, userId: executor.executionUserId ?? owner.userId, credentials: executor.credentials });
  const router = createStreamableMcpRouter(() => {
    const server = new McpServer({ name: "ontoplato-agent-knowledge", version: "1.0.0" });
    if (!tools.length) {
      server.server.registerCapabilities({ tools: {} });
      server.server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools: [] }));
    }
    for (const tool of tools) server.registerTool(tool.name, {
      title: tool.title, description: tool.title, inputSchema: tool.input.shape,
    }, async (input: Record<string, unknown>) => textJson(await tool.execute(tool.input.parse(input))));
    return server;
  }, createLogger("assistant-knowledge"));
  // The active callback is exact-path scoped; normalize only for the inner MCP router.
  const original = req.url;
  req.url = "/";
  try { await new Promise<void>((resolve, reject) => {
    res.once("finish", resolve); res.once("close", resolve);
    router(req, res, error => error ? reject(error) : resolve());
  }); } finally { req.url = original; }
}
