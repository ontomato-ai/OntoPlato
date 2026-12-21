import express from "express";
import http from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createHmac } from "node:crypto";
import { createDatagovSessionRouter, type DatagovSessionRouterDeps } from "../datagov-session";
import { backendPost, BackendResponseError } from "../../../utils/backend-client";

vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendPost: vi.fn(),
}));

const servers: http.Server[] = [];
const originalSecret = process.env.DATAGOV_ASSERTION_SECRET;
const originalApiUrl = process.env.DATAGOV_API_URL;

beforeEach(() => {
  process.env.DATAGOV_ASSERTION_SECRET = "test-assertion-secret-123456";
  process.env.DATAGOV_API_URL = "http://datagov.test";
});

afterEach(async () => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
  process.env.DATAGOV_ASSERTION_SECRET = originalSecret;
  process.env.DATAGOV_API_URL = originalApiUrl;
  const current = servers.splice(0, servers.length);
  await Promise.all(
    current.map(
      (server) =>
        new Promise<void>((resolve, reject) => {
          server.close((error) => (error ? reject(error) : resolve()));
        }),
    ),
  );
});

function decodeAndVerifyAssertion(assertion: string, secret: string): Record<string, unknown> {
  const [payloadB64, expiresAt, signature] = assertion.split(".");
  const expected = createHmac("sha256", secret)
    .update(`${payloadB64}.${expiresAt}`)
    .digest("hex");
  expect(signature).toBe(expected);
  return JSON.parse(Buffer.from(payloadB64!, "base64url").toString("utf8"));
}

async function mountRouter(
  session: Record<string, unknown>,
  deps: DatagovSessionRouterDeps,
): Promise<string> {
  const app = express();
  app.use(express.json());
  app.use((req, _res, next) => {
    Object.assign(req as unknown as Record<string, unknown>, {
      userId: session.userId,
      domainId: session.domainId,
      userName: session.username,
      userRoles: session.roles,
      authToken: session.token,
    });
    req.headers.tk = String(session.token);
    next();
  });
  app.use("/datagov-session", createDatagovSessionRouter(deps));
  const server = http.createServer(app);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  servers.push(server);
  const { port } = server.address() as AddressInfo;
  return `http://127.0.0.1:${port}`;
}

describe("datagovSessionRouter effective permission claims", () => {
  it.each([
    ["FORBIDDEN", 200],
    ["MANAGEMENT_FORBIDDEN", 200],
    ["WORKBENCH_SERVICE_REQUIRED", 502],
  ])("handles the management owner's %s without changing session admission", async (code, status) => {
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "service-fixture");
    vi.mocked(backendPost).mockRejectedValue(new BackendResponseError(403, JSON.stringify({
      success: false, error: { code, message: "Management request refused" },
    })));
    const exchange = vi.fn<Parameters<typeof fetch>, ReturnType<typeof fetch>>().mockImplementation(async (_input, init) => {
      const { assertion } = JSON.parse(String(init?.body));
      expect(decodeAndVerifyAssertion(assertion, "test-assertion-secret-123456")).toMatchObject({
        platformAdmin: false, canManageModels: false,
      });
      return Response.json({ access_token: "dg-jwt-token", role_code: "system_viewer", username: "viewer" });
    });
    const base = await mountRouter({ userId: "viewer", domainId: "domain-1", token: "fixture" }, { exchange });
    const response = await fetch(`${base}/datagov-session`, { method: "POST" });
    expect(response.status).toBe(status);
    if (status === 200) {
      expect(await response.json()).toMatchObject({ roleCode: "system_viewer" });
    } else {
      expect(exchange).not.toHaveBeenCalled();
      expect(await response.json()).toMatchObject({ error: { code: "DEPENDENCY_UNAVAILABLE" } });
    }
  });

  it("computes platformAdmin and canManageModels from effective permissions rather than role names", async () => {
    const capturedAssertions: string[] = [];
    const fakeExchange: typeof fetch = async (_input, init) => {
      const body = JSON.parse(String(init?.body ?? "{}")) as { assertion: string };
      capturedAssertions.push(body.assertion);
      return new Response(
        JSON.stringify({
          access_token: "dg-jwt-token",
          role_code: "system_viewer",
          username: "plat_1234",
          project_id: 7,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    };

    // Case 1: Custom role name with settings.models.change + model-config navigation, but NOT roles.save
    const delegatedUrl = await mountRouter(
      {
        userId: "u-model-mgr",
        domainId: "domain-1",
        username: "alice",
        roles: ["custom-operator"],
        token: "platform-token",
      },
      {
        exchange: fakeExchange,
        hasManagement: async (op) => op.id === "settings.models.change",
        canOpenModelConfig: async () => true,
      },
    );
    const resp1 = await fetch(`${delegatedUrl}/datagov-session`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({}),
    });
    expect(resp1.status).toBe(200);
    const claims1 = decodeAndVerifyAssertion(capturedAssertions[0]!, "test-assertion-secret-123456");
    expect(claims1).toMatchObject({
      sub: "domain-1:u-model-mgr",
      domainId: "domain-1",
      platformAdmin: false,
      canManageModels: true,
    });

    // Case 2: User whose role name says "admin" but lacks both effective permissions
    const fakeAdminNameUrl = await mountRouter(
      {
        userId: "u-plain",
        domainId: "domain-1",
        username: "bob",
        roles: ["admin"],
        token: "platform-token",
      },
      {
        exchange: fakeExchange,
        hasManagement: async () => false,
        canOpenModelConfig: async () => false,
      },
    );
    const resp2 = await fetch(`${fakeAdminNameUrl}/datagov-session`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({}),
    });
    expect(resp2.status).toBe(200);
    const claims2 = decodeAndVerifyAssertion(capturedAssertions[1]!, "test-assertion-secret-123456");
    expect(claims2).toMatchObject({
      platformAdmin: false,
      canManageModels: false,
    });

    // Case 3: User has settings.models.change operation but cannot open model-config page
    const noEntryUrl = await mountRouter(
      {
        userId: "u-no-entry",
        domainId: "domain-1",
        username: "carol",
        roles: ["operator"],
        token: "platform-token",
      },
      {
        exchange: fakeExchange,
        hasManagement: async (op) => op.id === "settings.models.change",
        canOpenModelConfig: async () => false,
      },
    );
    const resp3 = await fetch(`${noEntryUrl}/datagov-session`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({}),
    });
    expect(resp3.status).toBe(200);
    const claims3 = decodeAndVerifyAssertion(capturedAssertions[2]!, "test-assertion-secret-123456");
    expect(claims3).toMatchObject({
      platformAdmin: false,
      canManageModels: false,
    });

    // Case 4: Full domain admin with both roles.save and model config access
    const fullAdminUrl = await mountRouter(
      {
        userId: "u-admin",
        domainId: "domain-2",
        username: "diana",
        roles: ["custom-domain-owner"],
        token: "platform-token",
      },
      {
        exchange: fakeExchange,
        hasManagement: async () => true,
        canOpenModelConfig: async () => true,
      },
    );
    const resp4 = await fetch(`${fullAdminUrl}/datagov-session`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({}),
    });
    expect(resp4.status).toBe(200);
    const claims4 = decodeAndVerifyAssertion(capturedAssertions[3]!, "test-assertion-secret-123456");
    expect(claims4).toMatchObject({
      sub: "domain-2:u-admin",
      domainId: "domain-2",
      platformAdmin: true,
      canManageModels: true,
    });
  });
});
