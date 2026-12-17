import type { AddressInfo } from "node:net";
import express from "express";
import { describe, expect, it } from "vitest";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import { MARKET_PATH, MARKET_ROUTES } from "@ontomato/contracts/market";
import { HttpError } from "../../../utils/errors";
import { createMarketRouter } from "../market";

describe("POST /api/market/platform-upgrade-preflight", () => {
  it("rejects bare channel targets, preview contexts, and agent executions", async () => {
    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, { userId: "admin", domainId: "domain-a", token: "tok-1" });
      next();
    });
    app.use(MARKET_PATH, createMarketRouter());
    app.use((error: unknown, _req: express.Request, res: express.Response, _next: express.NextFunction) => {
      const status = error instanceof HttpError ? error.status : 500;
      const code = error instanceof HttpError ? error.code : "INTERNAL_ERROR";
      const message = error instanceof Error ? error.message : String(error);
      res.status(status).json({ success: false, error: { code, message } });
    });

    const server = await new Promise<ReturnType<typeof app.listen>>(resolve => {
      const listening = app.listen(0, "127.0.0.1", () => resolve(listening));
    });
    try {
      const { port } = server.address() as AddressInfo;
      const endpoint = `http://127.0.0.1:${port}${MARKET_PATH}${MARKET_ROUTES.platformUpgradePreflight}`;

      const badRelease = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ targetRelease: "latest", targetVersion: "5.1.0", targetBuiltins: { builtins: [] } }),
      });
      expect(badRelease.status).toBe(400);
      expect((await badRelease.json() as { error: { code: string } }).error.code).toBe("MARKET_TARGET_RELEASE_INVALID");

      const form = new FormData();
      form.append("request", JSON.stringify({ targetRelease: "dev", targetVersion: "5.1.0", targetBuiltins: { builtins: [] } }));
      const badMultipart = await fetch(endpoint, { method: "POST", body: form });
      expect(badMultipart.status).toBe(400);
      expect((await badMultipart.json() as { error: { code: string } }).error.code).toBe("MARKET_TARGET_RELEASE_INVALID");

      const previewRefused = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json", [EXECUTION_CONTEXT_HEADER]: "preview" },
        body: JSON.stringify({ targetRelease: "v5.1.0", targetVersion: "5.1.0", targetBuiltins: { builtins: [] } }),
      });
      expect(previewRefused.status).toBe(422);
      expect((await previewRefused.json() as { error: { code: string } }).error.code).toBe("BUILD_TEST_UNSUPPORTED");

      const agentRefused = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json", [AGENT_EXECUTION_HEADER]: "1" },
        body: JSON.stringify({ targetRelease: "v5.1.0", targetVersion: "5.1.0", targetBuiltins: { builtins: [] } }),
      });
      expect(agentRefused.status).toBe(403);
    } finally {
      await new Promise<void>(resolve => server.close(() => resolve()));
    }
  });
});
