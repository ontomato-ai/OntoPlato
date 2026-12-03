import express from "express";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  diagnosisAgent: vi.fn(),
  session: vi.fn(),
  create: vi.fn(),
  start: vi.fn(),
  snapshot: vi.fn(),
}));

// The send tool reads and writes diagnosis sessions through the unified assistant service.
vi.mock("@ontomato/workbench-server/services/assistant/service", async importOriginal => {
  const original = await importOriginal<typeof import("@ontomato/workbench-server/services/assistant/service")>();
  return {
    ...original,
    assistantService: {
      ...original.assistantService,
      create: mocks.create,
      send: mocks.start,
      snapshot: mocks.snapshot,
    },
  };
});

vi.mock("@ontomato/workbench-server/services/assistant/store", async importOriginal => {
  const original = await importOriginal<typeof import("@ontomato/workbench-server/services/assistant/store")>();
  return {
    ...original,
    assistantStore: {
      ...original.assistantStore,
      opsDiagnosis: mocks.diagnosisAgent,
      session: mocks.session,
    },
  };
});

import { HttpError } from "@ontomato/workbench-server/utils/errors";
import opsAgentMcpRouter from "@ontomato/workbench-server/api/routes/ops-agent-mcp";

const originalFetch = globalThis.fetch;
const diagnosisAgent = { id: "33333333-3333-4333-8333-333333333333", domain_id: "domain-a", owner_id: null };
const otherAgentId = "44444444-4444-4444-8444-444444444444";
const useDenied = "Diagnosis agent USE denied";
let server: http.Server | null = null;
let client: Client | null = null;

beforeEach(() => {
  Object.values(mocks).forEach((fn) => fn.mockReset());
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "fixture-service");
  mocks.diagnosisAgent.mockImplementation(async domainId =>
    domainId === diagnosisAgent.domain_id ? diagnosisAgent : undefined,
  );
  mocks.session.mockImplementation(async (id: string) => ({
    id,
    domain_id: "domain-a",
    owner_id: "user-a",
    agent_id: diagnosisAgent.id,
    application_id: "operations",
  }));
});

afterEach(async () => {
  await client?.close().catch(() => undefined);
  client = null;
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  if (server) {
    await new Promise<void>((resolve, reject) =>
      server!.close((error) => (error ? reject(error) : resolve()))
    );
    server = null;
  }
});

function mockFetch(allowUse: boolean, credential: { apiKey: string } | { token: string }) {
  return vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
    const url = String(input);
    if (url.startsWith("https://datarag.test/sso/verify")) {
      return Promise.resolve(
        new Response(
          JSON.stringify({
            success: true,
            data: { id: "user-a", loginCode: "admin", domainId: "domain-a" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
    }
    if (url === "https://datarag.test/authorization/objects/decide-batch") {
      const headers = new Headers(init?.headers);
      expect(init?.method).toBe("POST");
      expect(headers.get("x-ontomato-query-service-token")).toBe("fixture-service");
      expect(headers.get("x-api-key")).toBe("apiKey" in credential ? credential.apiKey : null);
      expect(headers.get("tk")).toBe("token" in credential ? credential.token : null);
      expect(JSON.parse(String(init?.body))).toEqual({
        requests: [{
          target: { domainId: "domain-a", kind: "AGENT", id: diagnosisAgent.id },
          ownerFacts: { ownerId: null, state: "PUBLISHED" },
          verb: "USE",
        }],
      });
      return Promise.resolve(Response.json({
        decisions: [allowUse
          ? { allowed: true }
          : { allowed: false, code: "FORBIDDEN", reason: useDenied }],
      }));
    }
    if (url.startsWith("https://datarag.test/")) throw new Error(`Unexpected DataRAG request: ${url}`);
    return originalFetch(input, init);
  });
}

async function startClient(
  apiKey: string,
  headers: Record<string, string> = { "x-api-key": apiKey }
): Promise<Client> {
  const app = express();
  app.use(express.json());
  app.use("/mcp/ops-agent", opsAgentMcpRouter);
  server = await new Promise<http.Server>((resolve) => {
    const instance = app.listen(0, "127.0.0.1", () => resolve(instance));
  });
  const address = server.address() as AddressInfo;
  const transport = new StreamableHTTPClientTransport(
    new URL(`http://127.0.0.1:${address.port}/mcp/ops-agent`),
    {
      fetch: (url, init) => {
        const requestHeaders = new Headers(init?.headers);
        for (const [name, value] of Object.entries(headers)) requestHeaders.set(name, value);
        return originalFetch(url, { ...init, headers: requestHeaders });
      },
    }
  );
  const connectedClient = new Client({ name: "ops-mcp-access-test", version: "1.0.0" });
  await connectedClient.connect(transport);
  return connectedClient;
}

function readToolPayload(result: unknown): any {
  const content = (result as { content?: Array<{ type: string; text?: string }> }).content || [];
  const text = content.find((item) => item.type === "text");
  return typeof text?.text === "string" ? JSON.parse(text.text) : result;
}

describe("ops agent MCP access control", () => {
  it("asks for a credential when neither x-api-key nor tk is sent", async () => {
    client = await startClient("", {});
    const result = readToolPayload(
      await client.callTool({ name: "send", arguments: { message: "hi" } })
    );
    expect(result).toMatchObject({ success: false, error: expect.any(String) });
    expect(mocks.diagnosisAgent).not.toHaveBeenCalled();
  });

  it("rejects an authenticated caller when diagnosis USE is denied", async () => {
    mockFetch(false, { apiKey: "api-key-a" });
    client = await startClient("api-key-a");
    const result = readToolPayload(
      await client.callTool({ name: "send", arguments: { message: "hi" } })
    );
    expect(result).toEqual({ success: false, error: useDenied });
    expect(mocks.create).not.toHaveBeenCalled();
    expect(mocks.start).not.toHaveBeenCalled();
    expect(mocks.snapshot).not.toHaveBeenCalled();
  });

  it("allows an API key caller with diagnosis USE alone and runs as that caller", async () => {
    const fetchMock = mockFetch(true, { apiKey: "api-key-a" });
    mocks.create.mockResolvedValue({ session: { id: "11111111-1111-4111-8111-111111111111" } });
    mocks.start.mockResolvedValue({ delivery: { runId: "22222222-2222-4222-8222-222222222222", delivery: "run", status: "running" } });
    mocks.snapshot.mockResolvedValue({
      latestRun: {
        run: { id: "22222222-2222-4222-8222-222222222222", status: "stopped", stopReason: "stop", errorMessage: null, answerMessageId: "answer" },
        messages: [{ id: "answer", message: { role: "assistant", content: [{ type: "text", text: "Diagnosis complete" }] } }],
      },
    });

    client = await startClient("api-key-a");
    const result = readToolPayload(
      await client.callTool({ name: "send", arguments: { message: "check system" } })
    );

    expect(result).toEqual({
      status: "completed",
      sessionId: "11111111-1111-4111-8111-111111111111",
      answer: "Diagnosis complete",
    });
    expect(new Set(fetchMock.mock.calls.map(([url]) => new URL(String(url)).pathname))).toEqual(
      new Set(["/sso/verifyByApiKey", "/authorization/objects/decide-batch"]),
    );
    expect(mocks.create).toHaveBeenCalledWith(
      expect.any(String),
      { domainId: "domain-a", userId: "user-a", apiKey: "api-key-a" },
      { agentId: diagnosisAgent.id },
      { domainId: "domain-a", userId: "user-a", apiKey: "api-key-a" },
    );
    const callArgs = mocks.start.mock.calls[0] as unknown[];
    const owner = callArgs.find(
      (arg) => typeof arg === "object" && arg !== null && "userId" in arg
    );
    expect(owner).toMatchObject({ domainId: "domain-a", userId: "user-a", apiKey: "api-key-a" });
    expect((owner as { token?: string }).token).toBeUndefined();
    expect(callArgs).toEqual(
      expect.arrayContaining([expect.objectContaining({ domainId: "domain-a", apiKey: "api-key-a" })])
    );
  });

  it("passes tk token when authenticated via tk", async () => {
    mockFetch(true, { token: "tk-token-123" });
    mocks.create.mockResolvedValue({ session: { id: "11111111-1111-4111-8111-111111111112" } });
    mocks.start.mockResolvedValue({});
    mocks.snapshot.mockResolvedValue({
      latestRun: {
        run: { id: "22222222-2222-4222-8222-222222222223", status: "stopped", stopReason: "stop", errorMessage: null, answerMessageId: "answer" },
        messages: [{ id: "answer", message: { role: "assistant", content: [{ type: "text", text: "Diagnosis with tk" }] } }],
      },
    });

    client = await startClient("", { tk: "tk-token-123" });
    const result = readToolPayload(
      await client.callTool({ name: "send", arguments: { message: "check system" } })
    );

    expect(result).toEqual({
      status: "completed",
      sessionId: "11111111-1111-4111-8111-111111111112",
      answer: "Diagnosis with tk",
    });
    const callArgs = mocks.start.mock.calls[0] as unknown[];
    const owner = callArgs.find(
      (arg) => typeof arg === "object" && arg !== null && "userId" in arg
    );
    expect(owner).toMatchObject({ domainId: "domain-a", userId: "user-a", token: "tk-token-123" });
    expect(callArgs).toEqual(
      expect.arrayContaining([expect.objectContaining({ domainId: "domain-a", token: "tk-token-123" })])
    );
  });

  it("keeps a foreign session or non-diagnosis agent session hidden from a caller with diagnosis USE", async () => {
    const foreignSessionId = "55555555-5555-4555-8555-555555555555";
    const otherAgentSessionId = "66666666-6666-4666-8666-666666666666";
    mockFetch(true, { apiKey: "api-key-a" });
    mocks.session.mockRejectedValueOnce(new HttpError(404, "Conversation not found", "NOT_FOUND"));
    client = await startClient("api-key-a");
    const foreignResult = readToolPayload(
      await client.callTool({ name: "send", arguments: { sessionId: foreignSessionId } })
    );

    expect(foreignResult).toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
    expect(mocks.session).toHaveBeenCalledWith(foreignSessionId, {
      domainId: "domain-a", userId: "user-a", apiKey: "api-key-a",
    });
    expect(mocks.snapshot).not.toHaveBeenCalled();

    mocks.session.mockResolvedValueOnce({
      id: otherAgentSessionId,
      domain_id: "domain-a",
      owner_id: "user-a",
      agent_id: otherAgentId,
      application_id: "agents",
    });
    const nonDiagnosisResult = readToolPayload(
      await client.callTool({ name: "send", arguments: { sessionId: otherAgentSessionId } })
    );
    expect(nonDiagnosisResult).toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
    expect(mocks.create).not.toHaveBeenCalled();
    expect(mocks.start).not.toHaveBeenCalled();
    expect(mocks.snapshot).not.toHaveBeenCalled();
  });
});
