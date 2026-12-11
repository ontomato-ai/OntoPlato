import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import express, { type NextFunction, type Request, type Response } from "express";
import { afterEach, describe, expect, it } from "vitest";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import { createPraxisRouter } from "../praxis";

const servers: Server[] = [];

afterEach(async () => {
  await Promise.all(
    servers.splice(0).map(
      (server) =>
        new Promise<void>((resolve) => {
          server.closeAllConnections?.();
          server.close(() => resolve());
        }),
    ),
  );
});

describe("product Praxis route", () => {
  it("uses the authenticated domain and preserves product query parameters", async () => {
    const seen: Array<{ url?: string; domain?: string }> = [];
    const upstream = express();
    upstream.get("/runs", (request, response) => {
      seen.push({
        url: request.originalUrl,
        domain: request.header("x-ontomato-domain-id"),
      });
      response.json([]);
    });
    const upstreamBase = await listen(upstream);
    const app = express();
    app.use((request: Request, _response: Response, next: NextFunction) => {
      Object.assign(request, {
        userId: "user-a",
        domainId: "domain-a",
        roles: ["user"],
        token: "token-a",
        apiKey: "",
        locale: "zh-CN",
      });
      next();
    });
    app.use("/api/praxis", createPraxisRouter(upstreamBase));
    const base = await listen(app);

    const response = await fetch(
      `${base}/api/praxis/runs?domainId=domain-a&status=waiting`,
      { headers: { tk: "token-a" } },
    );

    expect(response.status).toBe(200);
    expect(seen).toEqual([
      { url: "/runs?status=waiting", domain: "domain-a" },
    ]);
  });

  it("rejects a forged domain and hides unsupported Praxis routes", async () => {
    let upstreamCalls = 0;
    const upstream = express();
    upstream.use((_request, response) => {
      upstreamCalls += 1;
      response.json([]);
    });
    const upstreamBase = await listen(upstream);
    const app = express();
    app.use((request: Request, _response: Response, next: NextFunction) => {
      Object.assign(request, {
        userId: "user-a",
        domainId: "domain-a",
        roles: ["user"],
        token: "token-a",
        apiKey: "",
        locale: "zh-CN",
      });
      next();
    });
    app.use("/api/praxis", createPraxisRouter(upstreamBase));
    const base = await listen(app);

    const forged = await fetch(
      `${base}/api/praxis/runs?domainId=domain-b`,
      { headers: { tk: "token-a" } },
    );
    expect(forged.status).toBe(403);

    const hidden = await fetch(`${base}/api/praxis/health`);
    expect(hidden.status).toBe(404);
    expect(upstreamCalls).toBe(0);
  });

  it("passes an incoming preview identity through to Praxis on every request", async () => {
    const seen: string[] = [];
    const upstream = express();
    upstream.use((request, response) => {
      seen.push(`${request.method} ${request.path} ${request.header(EXECUTION_CONTEXT_HEADER) ?? "-"}`);
      response.json({});
    });
    const upstreamBase = await listen(upstream);
    const app = express();
    app.use(express.json());
    app.use((request: Request, _response: Response, next: NextFunction) => {
      Object.assign(request, { userId: "user-a", domainId: "domain-a", roles: ["user"], token: "token-a", apiKey: "", locale: "en" });
      next();
    });
    app.use("/api/praxis", createPraxisRouter(upstreamBase));
    const base = await listen(app);
    const send = (path: string, method: string, marker: string) => fetch(`${base}/api/praxis/${path}`, {
      method, headers: { tk: "token-a", "Content-Type": "application/json", [EXECUTION_CONTEXT_HEADER]: marker },
      ...(method === "GET" ? {} : { body: "{}" }),
    });

    await send("runs", "POST", previewExecutionContextHeader);
    await send("runs/r-1/work-items/w-1/answer", "POST", previewExecutionContextHeader);
    await send("steps/s-1/decide", "POST", previewExecutionContextHeader);
    await send("runs", "POST", '{"kind":"live"}');
    await send("runs", "GET", previewExecutionContextHeader);
    await send("runs/r-1/case", "GET", previewExecutionContextHeader);
    expect(seen).toEqual([
      `POST /runs ${previewExecutionContextHeader}`,
      `POST /runs/r-1/work-items/w-1/answer ${previewExecutionContextHeader}`,
      `POST /steps/s-1/decide ${previewExecutionContextHeader}`,
      "POST /runs -", `GET /runs ${previewExecutionContextHeader}`, `GET /runs/r-1/case ${previewExecutionContextHeader}`,
    ]);
  });

  it("forwards x-api-key credentials on both read and write Praxis routes", async () => {
    const seen: Array<{ method: string; path: string; apiKey?: string; tk?: string; domain?: string }> = [];
    const upstream = express();
    upstream.use(express.json());
    upstream.use((request, response) => {
      seen.push({
        method: request.method,
        path: request.path,
        apiKey: request.header("x-api-key"),
        tk: request.header("tk"),
        domain: request.header("x-ontomato-domain-id"),
      });
      response.json({ ok: true });
    });
    const upstreamBase = await listen(upstream);
    const app = express();
    app.use(express.json());
    app.use((request: Request, _response: Response, next: NextFunction) => {
      Object.assign(request, {
        userId: "user-api",
        domainId: "domain-a",
        roles: ["user"],
        token: "",
        apiKey: "ak-live-123",
        locale: "en",
      });
      next();
    });
    app.use("/api/praxis", createPraxisRouter(upstreamBase));
    const base = await listen(app);

    const read = await fetch(`${base}/api/praxis/inbox`, { headers: { "x-api-key": "ak-live-123" } });
    const write = await fetch(`${base}/api/praxis/runs`, {
      method: "POST",
      headers: { "x-api-key": "ak-live-123", "content-type": "application/json" },
      body: JSON.stringify({ workflowId: "wf-1" }),
    });

    expect(read.status).toBe(200);
    expect(write.status).toBe(200);
    expect(seen).toEqual([
      { method: "GET", path: "/inbox", apiKey: "ak-live-123", tk: undefined, domain: "domain-a" },
      { method: "POST", path: "/runs", apiKey: "ak-live-123", tk: undefined, domain: "domain-a" },
    ]);
  });

  it("normalizes non-2xx Praxis error responses into the unified error body contract", async () => {
    const upstream = express();
    upstream.get("/runs/missing", (_request, response) => {
      response.status(502).json({ error: "ECONNREFUSED 127.0.0.1:18600" });
    });
    const upstreamBase = await listen(upstream);
    const app = express();
    app.use((request: Request, _response: Response, next: NextFunction) => {
      Object.assign(request, {
        userId: "user-a",
        domainId: "domain-a",
        roles: ["user"],
        token: "token-a",
        apiKey: "",
        locale: "zh-CN",
      });
      next();
    });
    app.use("/api/praxis", createPraxisRouter(upstreamBase));
    const base = await listen(app);

    const res = await fetch(`${base}/api/praxis/runs/missing`, { headers: { tk: "token-a" } });
    expect(res.status).toBe(502);
    const body = await res.json();
    expect(body.success).toBe(false);
    expect(body.problem).toEqual({
      code: "PRAXIS_UNAVAILABLE",
      detail: "ECONNREFUSED 127.0.0.1:18600",
    });
    expect(body.problem.message).toBeUndefined();
  });
});

async function listen(app: express.Express): Promise<string> {
  const server = createServer(app);
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
}
