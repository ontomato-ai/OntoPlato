import { describe, expect, it, vi } from "vitest";
import http from "node:http";
import {
  EXECUTION_CONTEXT_HEADER,
  PREVIEW_WRITE_FORBIDDEN,
  PREVIEW_WRITE_MESSAGE,
  previewExecutionContextHeader,
} from "@ontomato/contracts/execution-context";
import { DomainRequiredError, type DomainLookup } from "../src/domains.js";
import { createApp, inferRunTarget } from "../src/server.js";

describe("inferRunTarget", () => {
  it("binds the Run from the business key already present in step inputs", () => {
    expect(
      inferRunTarget(
        { runClassName: "tech_gwdj", runContract: { idField: "id" } },
        {
          s1: {
            run_id: "tg-rule-academic-a",
            comment: "同意推荐",
          },
        },
      ),
    ).toEqual([{ targetClass: "tech_gwdj", targetId: "tg-rule-academic-a" }]);
  });

  it("uses the run contract's id field", () => {
    expect(
      inferRunTarget(
        { runClassName: "leave_request", runContract: { idField: "requestId" } },
        { s1: { requestId: "leave-1" } },
      ),
    ).toEqual([{ targetClass: "leave_request", targetId: "leave-1" }]);
  });

  it("does not guess when multiple business keys are present", () => {
    expect(
      inferRunTarget(
        { runClassName: "tech_gwdj", runContract: { idField: "id" } },
        {
          s1: { run_id: "grade-1" },
          s2: { run_id: "grade-2" },
        },
      ),
    ).toEqual([]);
  });
});

describe("domain routing", () => {
  it("uses the request domain header for collection reads", async () => {
    const runtime = {
      domainId: "domain-a",
      provider: {},
      engine: {},
      directory: { load: async () => ({ subjects: [], roleIdsByCode: new Map(), singleSubject: null }) },
      assignmentWorker: {},
      revision: 1,
    };
    const lookup: DomainLookup = {
      domainIds: ["domain-a"],
      defaultDomainId: null,
      get: (domainId) => {
        if (domainId === "domain-a") return runtime as never;
        throw new Error("unexpected domain");
      },
      forRun: async () => "domain-a",
      forStep: async () => "domain-a",
      resolve: async (header) => {
        if (!header) throw new DomainRequiredError("domain required");
        return lookup.get(header);
      },
    };
    const listRuns = async () => [];
    const server = createApp(
      { listRuns } as never,
      lookup,
      { requireCredential: false },
    ).listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("server did not listen");
    try {
      const missing = await fetch(`http://127.0.0.1:${address.port}/runs`);
      expect(missing.status).toBe(400);
      const accepted = await fetch(`http://127.0.0.1:${address.port}/runs`, {
        headers: { "x-ontomato-domain-id": "domain-a" },
      });
      expect(accepted.status).toBe(200);
      await expect(accepted.json()).resolves.toEqual([]);
    } finally {
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
      if (server instanceof http.Server) server.closeAllConnections?.();
    }
  });
});

describe("preview", () => {
  it("refuses every write to a formal run before reading it or touching the ledger, and leaves reads and live writes alone", async () => {
    const touched: string[] = [];
    const record = (name: string) => (...args: unknown[]) => {
      touched.push(name);
      return Promise.resolve(name === "listRuns" ? [] : name === "workflow" ? Promise.reject(new Error("Workflow not found")) : null);
    };
    const ledger = new Proxy({}, { get: (_target, name) => record(`ledger.${String(name)}`) });
    const runtime = {
      domainId: "domain-a",
      provider: new Proxy({}, { get: (_target, name) => record(String(name)) }),
      engine: new Proxy({}, { get: (_target, name) => record(`engine.${String(name)}`) }),
      directory: null,
      assignmentWorker: {},
      revision: 1,
    };
    const lookup: DomainLookup = {
      domainIds: ["domain-a"],
      defaultDomainId: null,
      get: () => runtime as never,
      forRun: async () => { touched.push("forRun"); return "domain-a"; },
      forStep: async () => { touched.push("forStep"); return "domain-a"; },
      resolve: async () => { touched.push("resolve"); return runtime as never; },
    };
    const server = createApp(ledger as never, lookup, { requireCredential: false }).listen(0, "127.0.0.1");
    await new Promise<void>((done) => server.once("listening", done));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("server did not listen");
    const base = `http://127.0.0.1:${address.port}`;
    const send = (path: string, method: string, headers: Record<string, string> = {}) => fetch(`${base}${path}`, {
      method,
      headers: { "content-type": "application/json", "x-ontomato-domain-id": "domain-a", ...headers },
      ...(method === "GET" ? {} : { body: JSON.stringify({ workflowId: "wf-review", requester: "alice", decider: "alice", verdict: "approve" }) }),
    });
    const preview = { [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader };
    try {
      for (const path of ["/runs", "/runs/r-1/tick", "/runs/r-1/acts-on", "/runs/r-1/case/submit", "/runs/r-1/case/fill",
        "/runs/r-1/case/close", "/steps/s-1/decide", "/steps/s-1/assign", "/RUNS/r-1/tick/"]) {
        const refused = await send(path, "POST", preview);
        expect(refused.status, path).toBe(422);
        await expect(refused.json()).resolves.toEqual({ error: PREVIEW_WRITE_MESSAGE, code: PREVIEW_WRITE_FORBIDDEN });
      }
      expect(touched).toEqual([]);

      // A read under the preview identity is the caller's, as it is live.
      const read = await send("/runs", "GET", preview);
      expect(read.status).toBe(200);
      expect(touched).toEqual(["resolve", "ledger.listRuns"]);

      // A live start goes on to resolve its workflow.
      touched.length = 0;
      expect((await send("/runs", "POST")).status).toBe(404);
      expect(touched).toEqual(["resolve", "workflow"]);
    } finally {
      await new Promise<void>((done, reject) => server.close((error) => (error ? reject(error) : done())));
      server.closeAllConnections?.();
    }
  });
});
