import { Router } from "express";
import { McpServer, ResourceTemplate } from "@modelcontextprotocol/sdk/server/mcp.js";
import { ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { resolveMcpCaller } from "../../identity";
import { createStreamableMcpRouter, textJson } from "../utils/mcp-route";
import { asyncHandler } from "../utils/http";
import { createLogger } from "../../logging/logger";
import { configuration, epistemePost, type EpistemeCaller } from "../../services/episteme/service";
import { knowledgeCapabilities } from "../../services/episteme/capabilities";

export const epistemeMcpRouter = Router();
epistemeMcpRouter.post("/", asyncHandler(async (req, res, next) => {
  const identity = await resolveMcpCaller(req);
  const caller: EpistemeCaller = { domainId: identity.domainId, userId: identity.userId,
    credentials: { token: identity.token, apiKey: identity.apiKey } };
  const installed = await configuration(caller);
  const visible = await epistemePost(caller, "read-capabilities", {});
  const capabilities = knowledgeCapabilities(caller, visible, installed.actions);
  const create = () => {
    const server = new McpServer({ name: "ontoplato-episteme", version: "1.0.0" });
    if (!capabilities.length) {
      server.server.registerCapabilities({ tools: {} });
      server.server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools: [] }));
    }
    for (const capability of capabilities) server.registerTool(capability.name,
      { title: capability.title, inputSchema: capability.input.shape }, async (input: Record<string, unknown>) => textJson(await capability.execute(capability.input.parse(input))));
    for (const kind of ["document", "passage"] as const) {
      const capability = capabilities.find(item => item.name === `get_${kind}`);
      if (!capability) continue;
      server.registerResource(kind, new ResourceTemplate(`episteme://${kind}/{id}`, { list: undefined }), { mimeType: "application/json" }, async uri => {
        const rows = await capability.execute({ id: uri.pathname.split("/").filter(Boolean).at(-1)! });
        return { contents: [{ uri: uri.href, mimeType: "application/json", text: JSON.stringify(rows) }] };
      });
    }
    return server;
  };
  createStreamableMcpRouter(create, createLogger("episteme-mcp"))(req, res, next);
}));
