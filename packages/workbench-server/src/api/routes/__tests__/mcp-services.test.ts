import express from "express";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { RuntimeClient } from "../../../infrastructure/agent-runtime/client";
import { backendPost, BackendResponseError } from "../../../utils/backend-client";
import mcpServicesRouter from "../mcp-services";

vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: vi.fn() }));
vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendPost: vi.fn(),
}));

let server: Server;
let base: string;

beforeEach(async () => {
  vi.resetAllMocks();
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "service-fixture");
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req, { userId: "reader", domainId: "domain-a", token: "synthetic" });
    next();
  });
  app.use("/api/mcp/services", mcpServicesRouter);
  server = createServer(app);
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterEach(async () => {
  vi.unstubAllEnvs();
  await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
});

it("returns the management owner's 403 problem before calling Runtime", async () => {
  const problem = {
    code: "MANAGEMENT_FORBIDDEN",
    message: "请向域管理员申请权限",
    params: { operation: workbenchManagement.mcpServicesRead.id, operationLabel: "读取 MCP 服务" },
    correlationId: "mcp-permission-fixture",
    detail: "Missing management grant",
  };
  vi.mocked(backendPost).mockRejectedValue(new BackendResponseError(403, JSON.stringify({ success: false, error: problem })));

  const response = await fetch(`${base}/api/mcp/services`);
  expect(response.status).toBe(403);
  expect(await response.json()).toEqual({ success: false, error: problem });
  expect(RuntimeClient).not.toHaveBeenCalled();
});

it.each([[401, 401, "UNAUTHORIZED"], [503, 502, "DEPENDENCY_UNAVAILABLE"]] as const)(
  "maps management owner HTTP %i to HTTP %i with its existing meaning",
  async (upstreamStatus, status, code) => {
    vi.mocked(backendPost).mockRejectedValue(new BackendResponseError(upstreamStatus, ""));
    const response = await fetch(`${base}/api/mcp/services`);
    expect(response.status).toBe(status);
    expect(await response.json()).toMatchObject({ success: false, error: { code } });
    expect(RuntimeClient).not.toHaveBeenCalled();
  },
);
