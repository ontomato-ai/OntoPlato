import express from "express";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { expect, it, vi } from "vitest";
import { environment } from "../../../config/environment";
import { callbackCredential } from "../../../services/agent-runtime/callback-credential";
import { errorHandler } from "../../middleware/error-handler";
import { platformService } from "../../middleware/platform-service";

it("rejects a single-run callback credential attempting to call platformService channel routes with delegationGrant", async () => {
  const agentRuntimeSpy = vi.spyOn(environment, "agentRuntime").mockReturnValue({
    ...environment.agentRuntime(),
    token: "runtime-service-token",
    queryServiceToken: "internal-service-secret",
  });
  const app = express();
  app.use(express.json());
  app.post("/internal/agent-channel/prepare", platformService, (_req, res) => {
    res.json({ ok: true });
  });
  app.use(errorHandler);
  const server = createServer(app);
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  try {
    const port = (server.address() as AddressInfo).port;
    const sealed = callbackCredential({
      scope: { purpose: "execution", capability: "workbench" },
      runId: "33333333-3333-4333-8333-333333333333",
      expiresAt: Date.now() + 60_000,
      token: "user-token",
      apiKey: "",
    }).value;
    const response = await fetch(`http://127.0.0.1:${port}/internal/agent-channel/prepare`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Domain-Id": "a",
        "X-Ontomato-Callback-Credential": sealed,
      },
      body: JSON.stringify({ delegationGrant: "target-list" }),
    });
    expect(response.status).toBe(403);
  } finally {
    agentRuntimeSpy.mockRestore();
    await new Promise<void>(resolve => server.close(() => resolve()));
  }
});
