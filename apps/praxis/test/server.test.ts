import { describe, expect, it, vi } from "vitest";
import http from "node:http";
import {
  EXECUTION_CONTEXT_HEADER,
  PREVIEW_WRITE_FORBIDDEN,
  PREVIEW_WRITE_MESSAGE,
  previewExecutionContextHeader,
} from "@ontomato/contracts/execution-context";
import { DomainRequiredError, type DomainLookup } from "../src/domains.js";
import { PlatformHttpError } from "../src/provider.js";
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
      singleSubject: null,
      provider: {},
      engine: {},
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

describe("credential enforcement across reads, writes, inbox and paused fixed steps", () => {
  it("requires credentials on all business read and write endpoints and accepts x-api-key", async () => {
    const pausedRun = {
      id: "run-1",
      templateRef: "workflow:wf-1",
      templateVersion: 1,
      status: "waiting",
      requester: "alice",
      updatedAt: "2026-12-02T00:00:00Z",
      actsOn: [],
      steps: [
        {
          id: "step-3",
          stepRef: "s3",
          decider: "fixed",
          status: "waiting",
          executor: "requester",
          assignee: null,
          assignedTo: "alice",
          capabilityRef: "action:a3",
          input: {},
        },
      ],
      events: [],
    };
    const tick = vi.fn().mockResolvedValue({ ...pausedRun, status: "completed" });
    const subjects = vi.fn().mockRejectedValue(new PlatformHttpError(403, "MEMBERS_READ required"));
    const grants = vi.fn().mockResolvedValue([]);
    const whoami = vi.fn(async (candidates: Array<{ kind: string; value: string }>) => {
      const first = candidates[0];
      if (first?.kind === "apiKey" && first.value === "alice-key") {
        return { id: "u-alice", loginCode: "alice", credential: first };
      }
      if (first?.kind === "token" && first.value === "bob-tk") {
        return { id: "u-bob", loginCode: "bob", credential: first };
      }
      return null;
    });
    const runtime = {
      domainId: "domain-a",
      singleSubject: null,
      provider: {
        whoami,
        subjects,
        grants,
        workflow: vi.fn().mockResolvedValue({
          id: "wf-1",
          version: 1,
          executionActions: { a1: { approvalMode: "auto" } },
          definition: {
            schema: "ontomato.workflow.v2",
            ref: "workflow:wf-1",
            version: 1,
            startNode: "s1",
            nodes: [{
              kind: "task",
              id: "s1",
              name: "Execute action",
              capability: "action:a1",
              performer: "service",
              actor: null,
              invocationMode: "manual",
              executionIdentity: "requester",
              startPolicy: "onEnter",
              completionPolicy: "singleImmediate",
              authorization: { roleCode: "EMP" },
              input: {},
            }],
            transitions: [],
          },
        }),
        describe: vi.fn().mockResolvedValue({ ref: "action:a1", approvalMode: "auto" }),
      },
      engine: {
        tick,
        executorOf: (run: { requester: string }, step: { executor?: string | null }) =>
          !step.executor || step.executor === "requester" ? run.requester : step.executor,
      },
      assignmentWorker: {},
      revision: 1,
    };
    const lookup: DomainLookup = {
      domainIds: ["domain-a"],
      defaultDomainId: "domain-a",
      get: () => runtime as never,
      forRun: async () => "domain-a",
      forStep: async () => "domain-a",
      resolve: async () => runtime as never,
    };
    const ledger = {
      listRuns: async () => [{ id: "run-1", templateRef: "workflow:wf-1", status: "waiting", requester: "alice" }],
      getRun: async () => pausedRun,
      getStep: async () => ({ ...pausedRun.steps[0], runRequester: "alice", runTemplateRef: "workflow:wf-1", runTemplateVersion: 1 }),
    };

    const server = createApp(ledger as never, lookup).listen(0, "127.0.0.1");
    await new Promise<void>((done) => server.once("listening", done));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("server did not listen");
    const base = `http://127.0.0.1:${address.port}`;
    try {
      // Unauthenticated business reads must return 401.
      for (const path of ["/runs", "/runs/run-1", "/inbox", "/subjects", "/steps/step-3/candidates", "/workflows/wf-1/template"]) {
        const res = await fetch(`${base}${path}`, { headers: { "x-ontomato-domain-id": "domain-a" } });
        expect(res.status, path).toBe(401);
      }
      // Health remains unauthenticated.
      expect((await fetch(`${base}/health`)).status).toBe(200);

      // API key works on template preview and inbox; paused fixed step shows up in alice's inbox.
      const templateRes = await fetch(`${base}/workflows/wf-1/template`, {
        headers: { "x-ontomato-domain-id": "domain-a", "x-api-key": "alice-key" },
      });
      expect(templateRes.status).toBe(200);

      const aliceInbox = await fetch(`${base}/inbox`, {
        headers: { "x-ontomato-domain-id": "domain-a", "x-api-key": "alice-key" },
      });
      expect(aliceInbox.status).toBe(200);
      await expect(aliceInbox.json()).resolves.toEqual([
        expect.objectContaining({
          runId: "run-1",
          stepId: "step-3",
          stepRef: "s3",
          decider: "fixed",
          assignedTo: "alice",
        }),
      ]);

      // Bob cannot read Alice's inbox.
      const crossInbox = await fetch(`${base}/inbox?assignee=alice`, {
        headers: { "x-ontomato-domain-id": "domain-a", tk: "bob-tk" },
      });
      expect(crossInbox.status).toBe(403);

      // Bob's own inbox does not include Alice's paused fixed step.
      const bobInbox = await fetch(`${base}/inbox`, {
        headers: { "x-ontomato-domain-id": "domain-a", tk: "bob-tk" },
      });
      expect(bobInbox.status).toBe(200);
      await expect(bobInbox.json()).resolves.toEqual([]);

      // Bob cannot tick Alice's paused fixed step; Alice can tick with her API key.
      const bobTick = await fetch(`${base}/runs/run-1/tick`, {
        method: "POST",
        headers: { "x-ontomato-domain-id": "domain-a", tk: "bob-tk" },
      });
      expect(bobTick.status).toBe(403);

      const aliceTick = await fetch(`${base}/runs/run-1/tick`, {
        method: "POST",
        headers: { "x-ontomato-domain-id": "domain-a", "x-api-key": "alice-key" },
      });
      expect(aliceTick.status).toBe(200);
      expect(tick).toHaveBeenCalledWith("run-1", {
        principal: "alice",
        userId: "u-alice",
        credential: { kind: "apiKey", value: "alice-key" },
      });

      // Ordinary member calling /subjects propagates 403 from data-engine.
      const subjectsRes = await fetch(`${base}/subjects`, {
        headers: { "x-ontomato-domain-id": "domain-a", tk: "bob-tk" },
      });
      expect(subjectsRes.status).toBe(403);
    } finally {
      await new Promise<void>((done, reject) => server.close((error) => (error ? reject(error) : done())));
      server.closeAllConnections?.();
    }
  });
});

describe("preview", () => {
  it("refuses every write to a formal run before reading it or touching the ledger, and leaves reads and live writes alone", async () => {
    const touched: string[] = [];
    const record = (name: string) => (..._args: unknown[]) => {
      touched.push(name);
      return Promise.resolve(
        name === "listRuns" ? [] : name === "workflow" ? Promise.reject(new Error("Workflow not found")) : null,
      );
    };
    const ledger = new Proxy({}, { get: (_target, name) => record(`ledger.${String(name)}`) });
    const runtime = {
      domainId: "domain-a",
      singleSubject: null,
      provider: new Proxy({
        whoami: async ([credential]: Array<{ kind: string; value: string }>) => {
          touched.push("whoami");
          return { id: "u-alice", loginCode: "alice", credential };
        },
      }, { get: (target, name) => Reflect.get(target, name) ?? record(String(name)) }),
      engine: new Proxy({}, { get: (_target, name) => record(`engine.${String(name)}`) }),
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
      expect((await send("/runs", "POST", { tk: "alice-token" })).status).toBe(404);
      expect(touched).toEqual(["resolve", "whoami", "workflow"]);
    } finally {
      await new Promise<void>((done, reject) => server.close((error) => (error ? reject(error) : done())));
      server.closeAllConnections?.();
    }
  });
});

describe("background run admission", () => {
  it("returns a persisted pending run without waiting for execution", async () => {
    const { openJson } = await import("../src/secret-box.js");
    const secret = "test-background-secret-key";
    const caller = { id: "user-1", loginCode: "reader", credential: { kind: "token", value: "test-session" } };
    const ledger = {
      createRun: vi.fn(async (_domain: string, _input: unknown, _template: unknown, id: string) => id),
      getRun: vi.fn(async (id: string) => ({ id, status: "pending" })),
      scheduleBackground: vi.fn().mockResolvedValue(undefined),
    };
    const runtime = {
      domainId: "domain-1",
      provider: {
        whoami: vi.fn().mockResolvedValue(caller),
        authorizeStart: vi.fn().mockResolvedValue(undefined),
        registerCaller: vi.fn().mockResolvedValue(undefined),
        describe: vi.fn().mockResolvedValue({ approvalMode: "auto", deterministic: true }),
        workflow: vi.fn().mockResolvedValue({
          id: "wf",
          version: 1,
          definition: {
            schema: "ontomato.workflow.v2",
            ref: "workflow:wf",
            version: 1,
            startNode: "s1",
            nodes: [{
              kind: "task",
              id: "s1",
              name: "Execute action",
              capability: "action:action1",
              performer: "service",
              actor: null,
              invocationMode: "manual",
              executionIdentity: "requester",
              startPolicy: "onEnter",
              completionPolicy: "singleImmediate",
              authorization: { roleCode: "EMP" },
              input: {},
            }],
            transitions: [],
          },
        }),
      },
      engine: { tick: vi.fn() },
      backgroundWorker: { drain: vi.fn().mockResolvedValue(undefined) },
    };
    const domains = { resolve: vi.fn().mockResolvedValue(runtime) };
    const server = createApp(ledger as never, domains as never, { backgroundSecret: secret }).listen(0, "127.0.0.1");
    await new Promise<void>(resolve => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("missing server address");
    try {
      const response = await fetch(`http://127.0.0.1:${address.port}/runs`, { method: "POST", headers: { tk: "test-session", "Content-Type": "application/json" }, body: JSON.stringify({ workflowId: "wf", requester: "reader", background: true }) });
      expect(response.status, await response.clone().text()).toBe(202);
      const run = (await response.json()) as { id: string; status: string };
      expect(run).toMatchObject({ id: expect.any(String), status: "pending" });
      expect(runtime.provider.authorizeStart).toHaveBeenCalledWith("wf", 1, "user-1", undefined);
      expect(runtime.provider.registerCaller).toHaveBeenCalledWith({ runId: run.id }, caller.credential);
      expect(ledger.scheduleBackground.mock.calls[0]?.[0]).toBe(run.id);
      expect(runtime.engine.tick).not.toHaveBeenCalled();
      const sealed = ledger.scheduleBackground.mock.calls[0]?.[1];
      expect(sealed).not.toContain("test-session");
      expect(openJson(sealed, secret)).toEqual({ credential: caller.credential, principal: "reader", userId: caller.id });
    } finally { await new Promise<void>(resolve => server.close(() => resolve())); }
  });

  it("refuses POST /runs with 403 and creates no run when authorizeStart rejects the caller", async () => {
    const caller = { id: "user-2", loginCode: "outsider", credential: { kind: "token", value: "outsider-session" } };
    const ledger = {
      createRun: vi.fn(),
      getRun: vi.fn(),
    };
    const runtime = {
      domainId: "domain-1",
      singleSubject: null,
      provider: {
        whoami: vi.fn().mockResolvedValue(caller),
        authorizeStart: vi.fn().mockRejectedValue(
          new PlatformHttpError(403, "当前角色无权发起该流程，需要「提交人」角色"),
        ),
        registerCaller: vi.fn(),
        describe: vi.fn(),
        workflow: vi.fn().mockResolvedValue({
          id: "wf",
          version: 2,
          definition: {
            schema: "ontomato.workflow.v2",
            ref: "workflow:wf",
            version: 2,
            startNode: "s1",
            nodes: [{
              kind: "task",
              id: "s1",
              name: "Submit",
              capability: "action:a1",
              performer: "human",
              actor: null,
              invocationMode: "manual",
              executionIdentity: "actor",
              startPolicy: "onEnter",
              completionPolicy: "singleImmediate",
              authorization: { roleCode: "SUBMITTER" },
              input: {},
            }],
            transitions: [],
          },
        }),
      },
      engine: { tick: vi.fn() },
    };
    const domains = { resolve: vi.fn().mockResolvedValue(runtime) };
    const server = createApp(ledger as never, domains as never).listen(0, "127.0.0.1");
    await new Promise<void>(resolve => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("missing server address");
    try {
      const response = await fetch(`http://127.0.0.1:${address.port}/runs`, {
        method: "POST",
        headers: {
          tk: "outsider-session",
          "Content-Type": "application/json",
          "Accept-Language": "zh-CN",
        },
        body: JSON.stringify({ workflowId: "wf", requester: "outsider" }),
      });
      expect(response.status).toBe(403);
      await expect(response.json()).resolves.toEqual({
        error: "当前角色无权发起该流程，需要「提交人」角色",
      });
      expect(runtime.provider.authorizeStart).toHaveBeenCalledWith("wf", 2, "user-2", "zh-CN");
      expect(runtime.provider.registerCaller).not.toHaveBeenCalled();
      expect(ledger.createRun).not.toHaveBeenCalled();
    } finally {
      await new Promise<void>(resolve => server.close(() => resolve()));
    }
  });
});

describe("business-target Run admission", () => {
  const caller = {
    id: "user-1",
    loginCode: "reader",
    credential: { kind: "token", value: "test-session" },
  };
  const workflow = {
    id: "wf",
    version: 1,
    definition: {
      schema: "ontomato.workflow.v2",
      ref: "workflow:wf",
      version: 1,
      startNode: "s1",
      nodes: [{
        kind: "task",
        id: "s1",
        name: "Execute action",
        capability: "action:action1",
        performer: "service",
        actor: null,
        invocationMode: "manual",
        executionIdentity: "requester",
        startPolicy: "onEnter",
        completionPolicy: "singleImmediate",
        authorization: { roleCode: "EMP" },
        input: {},
      }],
      transitions: [],
    },
  };

  it("reuses the single existing Run for the same workflow and business target", async () => {
    const existing = { id: "run-existing", status: "waiting" };
    const ledger = {
      withRunStartLock: vi.fn(
        async (
          _domainId: string,
          _workflowId: string,
          _target: { targetClass: string; targetId: string },
          work: () => Promise<unknown>,
        ) => work(),
      ),
      listRuns: vi.fn().mockResolvedValue([{ id: existing.id }]),
      getRun: vi.fn().mockResolvedValue(existing),
      createRun: vi.fn(),
    };
    const runtime = {
      domainId: "domain-1",
      backgroundWorker: { drain: vi.fn() },
      provider: {
        whoami: vi.fn().mockResolvedValue(caller),
        workflow: vi.fn().mockResolvedValue(workflow),
        authorizeStart: vi.fn().mockResolvedValue(undefined),
        registerCaller: vi.fn(),
      },
      engine: { tick: vi.fn() },
    };
    const server = createApp(
      ledger as never,
      { resolve: vi.fn().mockResolvedValue(runtime) } as never,
    ).listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("missing server address");
    try {
      const response = await fetch(`http://127.0.0.1:${address.port}/runs`, {
        method: "POST",
        headers: { tk: "test-session", "content-type": "application/json" },
        body: JSON.stringify({
          workflowId: "wf",
          requester: "reader",
          actsOn: [{ targetClass: "stage_task", targetId: "package-1" }],
          auto: false,
        }),
      });
      expect(response.status).toBe(200);
      await expect(response.json()).resolves.toEqual(existing);
      expect(ledger.withRunStartLock).toHaveBeenCalledWith(
        "domain-1",
        "wf",
        { targetClass: "stage_task", targetId: "package-1" },
        expect.any(Function),
      );
      expect(ledger.listRuns).toHaveBeenCalledWith("domain-1", {
        workflowId: "wf",
        targetClass: "stage_task",
        targetId: "package-1",
        limit: 2,
      });
      expect(ledger.createRun).not.toHaveBeenCalled();
      expect(runtime.provider.registerCaller).not.toHaveBeenCalled();
      expect(runtime.engine.tick).not.toHaveBeenCalled();
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  });

  it("returns 409 when more than one Run already binds the business target", async () => {
    const ledger = {
      withRunStartLock: vi.fn(
        async (
          _domainId: string,
          _workflowId: string,
          _target: { targetClass: string; targetId: string },
          work: () => Promise<unknown>,
        ) => work(),
      ),
      listRuns: vi.fn().mockResolvedValue([{ id: "run-1" }, { id: "run-2" }]),
      getRun: vi.fn(),
      createRun: vi.fn(),
    };
    const runtime = {
      domainId: "domain-1",
      provider: {
        whoami: vi.fn().mockResolvedValue(caller),
        workflow: vi.fn().mockResolvedValue(workflow),
        authorizeStart: vi.fn().mockResolvedValue(undefined),
        registerCaller: vi.fn(),
      },
      engine: { tick: vi.fn() },
    };
    const server = createApp(
      ledger as never,
      { resolve: vi.fn().mockResolvedValue(runtime) } as never,
    ).listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("missing server address");
    try {
      const response = await fetch(`http://127.0.0.1:${address.port}/runs`, {
        method: "POST",
        headers: { tk: "test-session", "content-type": "application/json" },
        body: JSON.stringify({
          workflowId: "wf",
          requester: "reader",
          actsOn: [{ targetClass: "stage_task", targetId: "package-1" }],
          auto: false,
        }),
      });
      expect(response.status).toBe(409);
      await expect(response.json()).resolves.toEqual({
        error: "Multiple runs already exist for this workflow and business target; resolve them before retrying",
      });
      expect(ledger.getRun).not.toHaveBeenCalled();
      expect(ledger.createRun).not.toHaveBeenCalled();
      expect(runtime.provider.registerCaller).not.toHaveBeenCalled();
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  });
});

describe("Case continuation admission", () => {
  const secret = "test-background-secret-key";
  const caller = {
    id: "user-1",
    loginCode: "reader",
    credential: { kind: "token", value: "test-session" },
  };

  it.each(["submit", "fill"] as const)(
    "persists a %s Case and queues background continuation without waiting for the Worker",
    async (mode) => {
      const { openJson } = await import("../src/secret-box.js");
      const payload = { request_id: "request-1" };
      const saved = {
        id: "run-1",
        workflowId: "wf",
        payload,
        status: "open",
      };
      const ledger = {
        withRunLock: vi.fn(async (_runId: string, work: () => Promise<unknown>) => work()),
        writeCase: vi.fn().mockResolvedValue(saved),
        scheduleBackground: vi.fn().mockResolvedValue(undefined),
      };
      const drain = vi.fn(() => new Promise<never>(() => {}));
      const runtime = {
        domainId: "domain-1",
        provider: { whoami: vi.fn().mockResolvedValue(caller) },
        engine: { tick: vi.fn() },
        backgroundWorker: { drain },
      };
      const server = createApp(
        ledger as never,
        { resolve: vi.fn().mockResolvedValue(runtime) } as never,
        { backgroundSecret: secret },
      ).listen(0, "127.0.0.1");
      await new Promise<void>((resolve) => server.once("listening", resolve));
      const address = server.address();
      if (!address || typeof address === "string") throw new Error("missing server address");
      try {
        const response = await fetch(
          `http://127.0.0.1:${address.port}/runs/run-1/case/${mode}`,
          {
            method: "POST",
            headers: { tk: "test-session", "content-type": "application/json" },
            body: JSON.stringify({ payload }),
          },
        );
        expect(response.status).toBe(200);
        await expect(response.json()).resolves.toEqual(saved);
        expect(ledger.withRunLock).toHaveBeenCalledWith("run-1", expect.any(Function));
        expect(ledger.writeCase).toHaveBeenCalledWith("run-1", "reader", payload, mode);
        expect(ledger.scheduleBackground).toHaveBeenCalledTimes(1);
        expect(drain).toHaveBeenCalledTimes(1);
        expect(runtime.engine.tick).not.toHaveBeenCalled();
        const sealed = ledger.scheduleBackground.mock.calls[0]?.[1];
        expect(sealed).not.toContain("test-session");
        expect(openJson(sealed, secret)).toEqual({
          credential: caller.credential,
          principal: "reader",
          userId: caller.id,
        });
      } finally {
        await new Promise<void>((resolve) => server.close(() => resolve()));
      }
    },
  );
});
