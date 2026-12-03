import express from "express";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  opsDiagnosis: vi.fn(),
  session: vi.fn(),
  requireAgent: vi.fn(),
  create: vi.fn(),
  send: vi.fn(),
  snapshot: vi.fn(),
  resolveMcpCaller: vi.fn(),
}));
vi.mock("../../../services/assistant/store", () => ({
  assistantStore: {
    opsDiagnosis: mocks.opsDiagnosis,
    session: mocks.session,
  },
}));
vi.mock("../../../services/assistant/authorization", () => ({
  requireAgent: mocks.requireAgent,
}));
vi.mock("../../../services/assistant/service", () => ({
  assistantService: {
    create: mocks.create,
    send: mocks.send,
    snapshot: mocks.snapshot,
  },
}));
vi.mock("../../../identity", () => ({
  resolveMcpCaller: mocks.resolveMcpCaller,
}));
import { HttpError } from "../../../utils/errors";
import { createOpsAgentMcpRouter } from "../ops-agent-mcp";

let servers: http.Server[] = [];
let clients: Client[] = [];

const diagnosisAgentId = "33333333-3333-4333-8333-333333333333";
const otherAgentId = "44444444-4444-4444-8444-444444444444";

beforeEach(() => {
  Object.values(mocks).forEach((fn) => fn.mockReset());
  mocks.resolveMcpCaller.mockResolvedValue({ userId: "system", domainId: "default" });
  mocks.opsDiagnosis.mockResolvedValue({ id: diagnosisAgentId, domain_id: "default", kind: "ops-diagnosis", enabled: true });
  mocks.requireAgent.mockResolvedValue(undefined);
  mocks.session.mockImplementation(async (id: string) => ({
    id,
    domain_id: "default",
    owner_id: "system",
    agent_id: diagnosisAgentId,
    application_id: "operations",
  }));
});

afterEach(async () => {
  const activeClients = clients;
  clients = [];
  await Promise.all(activeClients.map((client) => client.close().catch(() => undefined)));

  const activeServers = servers;
  servers = [];
  await Promise.all(
    activeServers.map(
      (server) =>
        new Promise<void>((resolve, reject) => {
          server.close((error) => (error ? reject(error) : resolve()));
        })
    )
  );
  vi.restoreAllMocks();
});

async function startClient(router: express.Router): Promise<Client> {
  const app = express();
  app.use(express.json());
  app.use("/mcp", router);
  const server = await new Promise<http.Server>((resolve) => {
    const s = app.listen(0, "127.0.0.1", () => resolve(s));
  });
  servers.push(server);
  const address = server.address() as AddressInfo;
  const transport = new StreamableHTTPClientTransport(
    new URL(`http://127.0.0.1:${address.port}/mcp`)
  );
  const client = new Client({ name: "ops-mcp-test", version: "1.0.0" });
  await client.connect(transport);
  clients.push(client);
  return client;
}

function readToolPayload(result: unknown): any {
  const content = (result as { content?: Array<{ type: string; text?: string }> }).content || [];
  const text = content.find((item) => item.type === "text");
  return typeof text?.text === "string" ? JSON.parse(text.text) : result;
}

describe("ops agent MCP compatibility", () => {
  const sessionId = "a8c435e0-c139-43e7-b4b3-329b966504a8";
  const runId = "b8c435e0-c139-43e7-b4b3-329b966504a8";
  const previousRunId = "c8c435e0-c139-43e7-b4b3-329b966504a8";
  const snapshot = (status: string, stopReason: string | null, text = "diagnosed", id = runId) => ({
    latestRun: {
      run: {
        id,
        status,
        stopReason,
        errorMessage: stopReason === "aborted" ? "Cancelled" : null,
        answerMessageId: stopReason === "stop" ? "answer" : null,
      },
      messages: [{ id: "answer", message: { role: "assistant", content: [{ type: "text", text }] } }],
    },
  });

  it("creates a unified assistant session with the domain's ops-diagnosis agent and trimmed message", async () => {
    mocks.create.mockResolvedValue({ session: { id: sessionId } });
    mocks.send.mockResolvedValue({ delivery: { runId, delivery: "run", status: "running" } });
    mocks.snapshot.mockResolvedValue(snapshot("stopped", "stop"));
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 10 }));
    const value = readToolPayload(await client.callTool({ name: "send", arguments: { message: " diagnose " } }));
    expect(value).toEqual({ status: "completed", sessionId, answer: "diagnosed" });
    expect(mocks.create).toHaveBeenCalledWith(
      expect.any(String),
      { userId: "system", domainId: "default" },
      { agentId: diagnosisAgentId },
      { userId: "system", domainId: "default" },
    );
    expect(mocks.send).toHaveBeenCalledWith(
      sessionId,
      expect.any(String),
      { message: "diagnose" },
      { userId: "system", domainId: "default" },
      { userId: "system", domainId: "default" },
      "external",
    );
  });

  it("waits for the newly submitted run instead of returning a previous stopped run", async () => {
    mocks.send.mockResolvedValue({ delivery: { runId, delivery: "run", status: "starting" } });
    mocks.snapshot
      .mockResolvedValueOnce(snapshot("stopped", "stop", "old answer", previousRunId))
      .mockResolvedValueOnce(snapshot("stopped", "stop", "new answer", runId));
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 500 }));
    const value = readToolPayload(await client.callTool({ name: "send", arguments: { sessionId, message: "follow up" } }));
    expect(value).toEqual({ status: "completed", sessionId, answer: "new answer" });
    expect(mocks.snapshot).toHaveBeenCalledTimes(2);
  });

  it("polls running work without submitting another message", async () => {
    mocks.snapshot.mockResolvedValue(snapshot("running", null));
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 0 }));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId } }))).toEqual({ status: "running", sessionId });
    expect(mocks.send).not.toHaveBeenCalled();
  });

  it.each(["error", "aborted"])("preserves failed wire status for stopped %s", async (reason) => {
    mocks.snapshot.mockResolvedValue(snapshot("stopped", reason));
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 0 }));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId } }))).toMatchObject({ status: "failed", sessionId });
  });

  it("reports a length-limited run as unfinished rather than completing it without an answer", async () => {
    mocks.snapshot.mockResolvedValue(snapshot("stopped", "length", "Partial evidence"));
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 0 }));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId } }))).toEqual({ status: "failed", sessionId, error: "Diagnosis stopped" });
  });

  it("rejects sessions belonging to another agent or non-UUID session IDs as SESSION_NOT_FOUND", async () => {
    mocks.session.mockResolvedValueOnce({
      id: sessionId,
      domain_id: "default",
      owner_id: "system",
      agent_id: otherAgentId,
      application_id: "agents",
    });
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 0 }));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId } })))
      .toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
    expect(mocks.snapshot).not.toHaveBeenCalled();
    expect(mocks.send).not.toHaveBeenCalled();

    mocks.session.mockResolvedValueOnce({
      id: sessionId,
      domain_id: "default",
      owner_id: "system",
      agent_id: otherAgentId,
      application_id: "agents",
    });
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId, message: "hijack" } })))
      .toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
    expect(mocks.send).not.toHaveBeenCalled();

    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId: "not-a-uuid" } })))
      .toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
  });

  it("retains invalid, missing and busy error shapes", async () => {
    const client = await startClient(createOpsAgentMcpRouter({ timeoutMs: 0 }));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: {} }))).toMatchObject({ success: false, code: "INVALID_CHAT_INPUT" });
    mocks.session.mockRejectedValueOnce(new HttpError(404, "Not found"));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId } }))).toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
    mocks.send.mockRejectedValueOnce(new HttpError(409, "Busy", "SESSION_BUSY"));
    expect(readToolPayload(await client.callTool({ name: "send", arguments: { sessionId, message: "next" } }))).toMatchObject({ success: false, code: "RESPONSE_BUSY" });
  });
});
