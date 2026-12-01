import express from "express";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import feedbackRouter from "@ontomato/workbench-server/api/routes/feedback";
import { listFeedback } from "@ontomato/workbench-server/services/admin/feedback-store";
import { backendPost, BackendResponseError } from "@ontomato/workbench-server/utils/backend-client";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";

vi.mock("@ontomato/workbench-server/services/admin/feedback-store", () => ({ listFeedback: vi.fn() }));
vi.mock("@ontomato/workbench-server/utils/backend-client", async (original) => ({
  ...await original<typeof import("@ontomato/workbench-server/utils/backend-client")>(),
  backendPost: vi.fn(),
}));

let server: Server;
let base: string;
beforeEach(async () => {
  vi.resetAllMocks();
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "service-fixture");
  vi.mocked(listFeedback).mockResolvedValue({
    records: [],
    total: 0,
    limit: 20,
    offset: 0,
    filters: { sourceType: { label: "", options: [] }, rating: { label: "", options: [] } },
  });
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req, { userId: "reader", domainId: "domain-a", token: "synthetic" });
    next();
  });
  app.use("/api/feedback", feedbackRouter);
  server = createServer(app);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
});

describe("feedback HTTP permission", () => {
  it.each([200, 403])("enforces management admission before reading feedback (%i)", async status => {
    const upstream = vi.mocked(backendPost);
    if (status === 200) {
      upstream.mockResolvedValue({ status: 204, text: "", headers: new Headers(), statusText: "" });
    } else {
      upstream.mockRejectedValue(new BackendResponseError(403, JSON.stringify({ message: "Permission denied" })));
    }
    const response = await fetch(`${base}/api/feedback`);
    expect(response.status).toBe(status);
    expect(upstream).toHaveBeenCalledWith(
      "/internal/workbench-management/require",
      expect.stringContaining("/internal/workbench-management/require"),
      { operationId: workbenchManagement.feedbackRead.id, domainId: "domain-a" },
      expect.objectContaining({ headers: expect.objectContaining({
        tk: "synthetic",
        "X-Ontomato-Query-Service-Token": "service-fixture",
      }) }),
    );
    if (status === 200) expect(listFeedback).toHaveBeenCalledWith(expect.objectContaining({ domainId: "domain-a" }));
    else expect(listFeedback).not.toHaveBeenCalled();
  });

  it("keeps a user's own state available and ignores a forged userId", async () => {
    const response = await fetch(`${base}/api/feedback/state?userId=another-user`);
    expect(response.status).toBe(200);
    expect(backendPost).not.toHaveBeenCalled();
    expect(listFeedback).toHaveBeenCalledWith(expect.objectContaining({ userId: "reader", domainId: "domain-a" }));
  });
});
