import { Request } from "express";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { createLogger } from "../../logging/logger";
import { OPS_MCP_SERVER_NAME } from "../../services/mcp/catalog";
import { runOutcome } from "../../platform/agent-runtime/projection";
import { tApp } from "../../i18n";
import { randomUUID } from "node:crypto";
import type { AgentHostOwner } from "../../services/agent-host/types";
import { requireAgent } from "../../services/assistant/authorization";
import { assistantService } from "../../services/assistant/service";
import { assistantStore, type AgentRow } from "../../services/assistant/store";
import { answerText, type AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import {
  catalogRequest,
  createStreamableMcpRouter,
  listMcpServerTools,
  textJson,
  withMcpIdentity,
} from "../utils/mcp-route";

export const OPS_AGENT_MCP_TIMEOUT_MS = 50_000;
const logger = createLogger("api:ops-agent-mcp");
const uuidSchema = z.string().uuid();

async function requireDiagnosisAgent(owner: AgentHostOwner, credentials: AssistantCredentials): Promise<AgentRow> {
  const agent = await assistantStore.opsDiagnosis(owner.domainId);
  if (!agent) throw new HttpError(404, "Operations diagnosis unavailable", "NOT_FOUND");
  if (agent.enabled === false) throw new HttpError(409, "Agent disabled", "AGENT_DISABLED");
  await requireAgent(agent, "USE", credentials);
  return agent;
}

async function requireDiagnosisSession(sessionId: string, owner: AgentHostOwner, diagnosisAgentId: string) {
  if (!uuidSchema.safeParse(sessionId).success) {
    throw new HttpError(404, "Conversation not found", "NOT_FOUND");
  }
  const session = await assistantStore.session(sessionId, owner);
  if (session.agent_id !== diagnosisAgentId) {
    throw new HttpError(404, "Conversation not found", "NOT_FOUND");
  }
  return session;
}

async function waitForTurnResult(sessionId: string, owner: AgentHostOwner, timeoutMs: number, expectedRunId?: string) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const history = await assistantService.snapshot(sessionId, owner), run = history.latestRun;
    if (expectedRunId && run?.run.id !== expectedRunId) {
      if (Date.now() >= deadline) return { status: "running" as const, sessionId };
      await new Promise((resolve) => setTimeout(resolve, Math.min(250, Math.max(0, deadline - Date.now()))));
      continue;
    }
    if (!run) return { status: "completed" as const, sessionId, answer: "" };
    if (run.run.status === "stopped") {
      const outcome = runOutcome(run.run);
      if (outcome === "failed" || outcome === "cancelled") return { status: "failed" as const, sessionId, error: run.run.errorMessage || "Diagnosis stopped" };
      return { status: "completed" as const, sessionId, answer: answerText(run) };
    }
    if (Date.now() >= deadline) return { status: "running" as const, sessionId };
    await new Promise((resolve) => setTimeout(resolve, Math.min(250, Math.max(0, deadline - Date.now()))));
  }
}

export function createOpsAgentMcpServer(
  req: Request,
  timeoutMs: number = OPS_AGENT_MCP_TIMEOUT_MS
) {
  const server = new McpServer({ name: OPS_MCP_SERVER_NAME, version: "1.0.0" });

  server.registerTool(
    "send",
    {
      title: tApp("diag.observe.agent.mcp.send.title"),
      description: tApp("diag.observe.agent.mcp.send.description"),
      inputSchema: {
        message: z.string().optional().describe(tApp("diag.observe.agent.mcp.send.message")),
        sessionId: z.string().optional().describe(tApp("diag.observe.agent.mcp.send.sessionId")),
      },
    },
    async ({ message, sessionId }) => {
      let diagnosisAgent: AgentRow | undefined;
      return withMcpIdentity(
        req,
        async (identity) => {
          const trimmedSessionId = sessionId?.trim();
          const trimmedMessage = message?.trim();

          try {
            let targetSessionId = trimmedSessionId;
            let expectedRunId: string | undefined;
            if (targetSessionId) {
              await requireDiagnosisSession(targetSessionId, identity, diagnosisAgent!.id);
            }
            if (trimmedMessage) {
              if (!targetSessionId) {
                targetSessionId = (await assistantService.create(randomUUID(), identity, { agentId: diagnosisAgent!.id }, identity)).session.id;
              }
              const sent = await assistantService.send(targetSessionId, randomUUID(), { message: trimmedMessage }, identity, identity, "external");
              expectedRunId = sent?.delivery?.runId;
            }
            if (!targetSessionId) return textJson({ success: false, code: "INVALID_CHAT_INPUT", error: tApp("diag.observe.agent.mcp.error.messageRequired") });
            return textJson(await waitForTurnResult(targetSessionId, identity, timeoutMs, expectedRunId));
          } catch (error) {
            const code = error instanceof HttpError ? error.status === 404 ? "SESSION_NOT_FOUND" : error.code === "SESSION_BUSY" ? "RESPONSE_BUSY" : error.code ?? "DEPENDENCY_UNAVAILABLE" : "DEPENDENCY_UNAVAILABLE";
            return textJson({ success: false, code, error: error instanceof HttpError ? error.message : "Diagnosis service is unavailable" });
          }
        },
        {
          authorize: async (caller) => {
            diagnosisAgent = await requireDiagnosisAgent(caller, caller);
          },
        }
      );
    }
  );

  return server;
}

export async function getOpsAgentMcpToolCatalog() {
  return listMcpServerTools(createOpsAgentMcpServer(catalogRequest()), "ops-agent-catalog");
}

export function createOpsAgentMcpRouter(options?: { timeoutMs?: number }) {
  return createStreamableMcpRouter(
    (req) => createOpsAgentMcpServer(req, options?.timeoutMs),
    logger
  );
}

export default createOpsAgentMcpRouter();
