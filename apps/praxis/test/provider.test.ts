import crypto from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadConfig, type DomainConfig } from "../src/config.js";
import { OntomatoProvider } from "../src/provider.js";
import type {
  PlatformCredential,
  RunRecord,
  StepRecord,
  RuleActorContext,
  WorkflowStepExecution,
} from "../src/types.js";

const context: RuleActorContext = {
  runId: "run-1",
  workflowId: "wf-1",
  version: 2,
  stepNo: 2,
  templateRef: "workflow:wf-1",
  requester: "dean01",
  stepId: "step-2",
  stepRef: "s2",
  roleCode: "ACADEMIC_COMMITTEE",
  businessRef: { className: "tech_gwdj", targetId: "grade-1" },
};

function provider(extraEnv: Record<string, string> = {}) {
  const config = loadConfig({
    DATABASE_URL: "postgresql://unused",
    DATA_QUERY_BASE_URL: "http://data-engine:18087",
    ONTOPRAXIS_ADMIN_TOKEN: "praxis-secret",
    ...extraEnv,
  });
  const domain: DomainConfig = {
    domainId: "domain-1",
    singleSubject: null,
    readerRole: null,
    readerPassword: null,
  };
  return new OntomatoProvider(config, domain);
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("actor policy execution credential", () => {
  it("uses step-credential API key when executionPrincipalId is configured", async () => {
    const ontology = provider();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      if (url === "http://data-engine:18087/internal/praxis/step-credential") {
        expect(headers["x-ontopraxis-admin-token"]).toBe("praxis-secret");
        expect(JSON.parse(String(init?.body))).toEqual({
          domainId: "domain-1",
          workflowId: "wf-1",
          version: 2,
          stepNo: 2,
        });
        return Response.json({
          executionUserId: "user-1",
          loginCode: "univadmin",
          apiKey: "sealed-internal-key",
        });
      }
      if (url === "http://127.0.0.1:8080/api/data-query/ontology/query/metrics/execute") {
        expect(headers["x-api-key"]).toBe("sealed-internal-key");
        expect(headers.tk).toBeUndefined();
        return Response.json({ success: true, data: { rows: [{ actor: "univadmin" }] } });
      }
      if (url === "http://data-engine:18087/internal/praxis/step-candidates") {
        expect(headers["x-ontopraxis-admin-token"]).toBe("praxis-secret");
        expect(headers["x-api-key"]).toBeUndefined();
        expect(headers.tk).toBeUndefined();
        expect(JSON.parse(String(init?.body))).toEqual({
          domainId: "domain-1",
          workflowId: "wf-1",
          version: 2,
          stepNo: 2,
        });
        return Response.json({
          workflowId: "wf-1",
          version: 2,
          stepNo: 2,
          eligibleKind: "role",
          roleCode: "ACADEMIC_COMMITTEE",
          degraded: false,
          candidates: [{ id: "user-1", loginCode: "univadmin", displayName: "Admin" }],
        });
      }
      throw new Error(`Unexpected request: ${url}`);
    });

    const resolved = await ontology.resolveRuleActor(
      {
        mode: "rule",
        metricViewId: "metric-1",
        metricRevision: "rev-1",
        principalField: "actor",
        executionPrincipalId: "user-1",
      },
      context,
    );

    expect(resolved.principal).toBe("univadmin");
    expect(fetchSpy).toHaveBeenCalledTimes(3);
  });

  it("uses the current caller credential when no executionPrincipalId is configured", async () => {
    const ontology = provider();
    const callerCredential: PlatformCredential = { kind: "token", value: "caller-tk" };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      if (url === "http://data-engine:18087/internal/praxis/step-candidates") {
        expect(headers["x-ontopraxis-admin-token"]).toBe("praxis-secret");
        expect(headers.tk).toBeUndefined();
        expect(headers["x-api-key"]).toBeUndefined();
        return Response.json({
          workflowId: "wf-1",
          version: 2,
          stepNo: 2,
          eligibleKind: "role",
          roleCode: "ACADEMIC_COMMITTEE",
          degraded: false,
          candidates: [{ id: "user-2", loginCode: "academic02", displayName: "Committee B" }],
        });
      }
      expect(headers.tk).toBe("caller-tk");
      expect(headers["x-api-key"]).toBeUndefined();
      if (url.endsWith("/ontology/query/execute-dsl")) {
        return Response.json({
          success: true,
          data: [{ answer: [{ id: "grade-1", main_dept: "外国语学院" }] }],
        });
      }
      if (url.endsWith("/ontology/query/metrics/execute")) {
        const body = JSON.parse(String(init?.body));
        expect(body.parameters).toMatchObject({
          department: "外国语学院",
          originatingStep: "step-2",
          staticValue: "kept",
        });
        return Response.json({ success: true, data: { rows: [{ actor: "academic02" }] } });
      }
      throw new Error(`Unexpected request: ${url}`);
    });

    const resolved = await ontology.resolveRuleActor(
      {
        mode: "rule",
        metricViewId: "metric-1",
        metricRevision: "rev-1",
        principalField: "actor",
        parameters: { staticValue: "kept" },
        parameterBindings: {
          department: "$business.main_dept",
          originatingStep: "$step.id",
        },
      },
      context,
      callerCredential,
    );

    expect(resolved.principal).toBe("academic02");
  });

  it("reuses the candidate set already loaded for the model node", async () => {
    const ontology = provider();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/ontology/query/metrics/execute")) {
        return Response.json({ success: true, data: { rows: [{ actor: "academic02" }] } });
      }
      throw new Error(`Unexpected request: ${url}`);
    });

    await expect(
      ontology.resolveRuleActor(
        {
          mode: "rule",
          metricViewId: "metric-1",
          metricRevision: "rev-1",
          principalField: "actor",
        },
        {
          ...context,
          candidateResult: {
            eligibleKind: "role",
            degraded: false,
            candidates: [{ id: "user-2", loginCode: "academic02", displayName: "Committee B" }],
          },
        },
        { kind: "token", value: "caller-tk" },
      ),
    ).resolves.toMatchObject({ principal: "academic02" });
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(String(fetchSpy.mock.calls[0]?.[0])).toContain("/ontology/query/metrics/execute");
  });

  it("resolves step candidates by nodeId under service authentication without caller credentials", async () => {
    const ontology = provider();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({
        workflowId: "wf-1",
        version: 3,
        stepNo: 2,
        nodeId: "principal-approve",
        eligibleKind: "principal",
        roleCode: null,
        principal: "u-bob",
        degraded: false,
        candidates: [{ id: "u-bob", loginCode: "bob", displayName: "Bob" }],
      }),
    );

    const result = await ontology.stepCandidates("wf-1", 3, "principal-approve");
    expect(result).toEqual({
      workflowId: "wf-1",
      version: 3,
      stepNo: 2,
      nodeId: "principal-approve",
      eligibleKind: "principal",
      roleCode: null,
      principal: "u-bob",
      degraded: false,
      candidates: [{ id: "u-bob", loginCode: "bob", displayName: "Bob" }],
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://data-engine:18087/internal/praxis/step-candidates",
      expect.objectContaining({
        headers: expect.objectContaining({
          "x-ontopraxis-admin-token": "praxis-secret",
        }),
        body: JSON.stringify({
          domainId: "domain-1",
          workflowId: "wf-1",
          version: 3,
          nodeId: "principal-approve",
        }),
      }),
    );
    const headers = (fetchSpy.mock.calls[0]?.[1] as { headers?: Record<string, string> }).headers ?? {};
    expect(headers.tk).toBeUndefined();
    expect(headers["x-api-key"]).toBeUndefined();
  });

  it("checks workflow start admission under service auth and preserves 403 localized message", async () => {
    const ontology = provider();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json(
        {
          allowed: false,
          error: {
            code: "workflow_start_forbidden",
            message: "当前角色无权发起该流程，需要「审批员」角色",
          },
        },
        { status: 403 },
      ),
    );

    await expect(
      ontology.authorizeStart("wf-1", 2, "u-bob", "zh-CN"),
    ).rejects.toMatchObject({
      name: "PlatformHttpError",
      status: 403,
      message: "当前角色无权发起该流程，需要「审批员」角色",
    });
  });

  it("refuses authorizeStart when platform returns HTTP 200 without allowed=true", async () => {
    const ontology = provider();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({ success: false, message: "Member is not active in domain" }, { status: 200 }),
    );

    await expect(
      ontology.authorizeStart("wf-1", 2, "u-disabled", "en"),
    ).rejects.toMatchObject({
      name: "PlatformHttpError",
      status: 403,
      message: "Member is not active in domain",
    });
  });

  it("validates rule selector against context.requester when step-candidates reports eligibleKind=requester", async () => {
    const ontology = provider();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/ontology/query/metrics/execute")) {
        return Response.json({ success: true, data: { rows: [{ actor: "dean01" }] } });
      }
      if (url === "http://data-engine:18087/internal/praxis/step-candidates") {
        return Response.json({
          workflowId: "wf-1",
          version: 2,
          stepNo: 2,
          eligibleKind: "requester",
          roleCode: null,
          principal: null,
          degraded: false,
          candidates: [],
        });
      }
      throw new Error(`Unexpected request: ${url}`);
    });

    await expect(
      ontology.resolveRuleActor(
        {
          mode: "rule",
          metricViewId: "metric-1",
          metricRevision: "rev-1",
          principalField: "actor",
        },
        context,
        { kind: "token", value: "caller-tk" },
      ),
    ).resolves.toMatchObject({ principal: "dean01" });
  });

  it("reads member directory from /platform/governance/members under caller credentials", async () => {
    const ontology = provider();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({
        members: [{ id: "u1", loginCode: "alice", displayName: "Alice", roleIds: ["r-member"] }],
      }),
    );

    await expect(
      ontology.subjects({ kind: "token", value: "admin-tk" }),
    ).resolves.toEqual([
      { id: "u1", loginCode: "alice", displayName: "Alice", roleIds: ["r-member"] },
    ]);
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:8080/api/data-query/platform/governance/members",
      expect.objectContaining({
        headers: expect.objectContaining({ tk: "admin-tk" }),
      }),
    );
  });
});

describe("caller identity and credential forwarding", () => {
  it("accepts an interactive token only when it belongs to this domain", async () => {
    const ontology = provider();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({
        success: true,
        data: { id: "user-1", loginCode: "alice", domainId: "domain-1" },
      }),
    );

    await expect(
      ontology.whoami({ kind: "token", value: "token-a" }),
    ).resolves.toEqual({
      id: "user-1",
      loginCode: "alice",
      credential: { kind: "token", value: "token-a" },
    });
    expect(fetchSpy).toHaveBeenCalledWith(
      "http://127.0.0.1:8080/api/auth/verify",
      expect.objectContaining({ body: JSON.stringify({ tk: "token-a" }) }),
    );
  });

  it("verifies an API key with x-api-key and rejects another domain", async () => {
    const ontology = provider();
    const fetchSpy = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(
        Response.json({
          success: true,
          data: { id: "user-2", loginCode: "bob", domainId: "domain-2" },
        }),
      );

    await expect(
      ontology.whoami([
        { kind: "token", value: "api-key-b" },
        { kind: "apiKey", value: "api-key-b" },
      ]),
    ).resolves.toBeNull();
    expect(fetchSpy).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8080/api/auth/verifyByApiKey",
      expect.objectContaining({
        headers: expect.objectContaining({ "x-api-key": "api-key-b" }),
        body: "{}",
      }),
    );
  });

  it("forwards x-api-key (never tk) on action/execute when running with an API key", async () => {
    const ontology = provider({ ONTOMATO_CASE_SIGNING_KEY: "case-key" });
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      expect(headers["x-api-key"]).toBe("member-api-key");
      expect(headers.tk).toBeUndefined();
      if (url.endsWith("/workflow/query")) {
        return Response.json({
          success: true,
          data: {
            id: "wf-1",
            version: 1,
            executionActions: {
              "action-1": { approvalMode: "auto", function: { parameters: [] } },
            },
            steps: [],
          },
        });
      }
      if (url.endsWith("/action/execute")) {
        return Response.json({ success: true, data: { result: "{\"ok\":true}" } });
      }
      throw new Error(`Unexpected request: ${url}`);
    });

    const result = await ontology.execute(
      "action:action-1",
      {},
      "alice",
      { runId: "run-1", workflowId: "wf-1", version: 1, stepNo: 1, actor: "alice", targets: [] },
      { kind: "apiKey", value: "member-api-key" },
    );
    expect(result).toEqual({ ok: true });
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it("refuses action/execute without a credential rather than logging in", async () => {
    const ontology = provider();
    await expect(
      ontology.execute("action:action-1", {}, "alice"),
    ).rejects.toThrow(/No platform credential available for principal alice/);
  });

  it("sends only target on canAssign and empty body on canReassign", async () => {
    const ontology = provider();
    const seen: Array<{ url: string; body: unknown }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      seen.push({ url: String(input), body: JSON.parse(String(init?.body)) });
      return Response.json({ success: true, data: { allowed: true, reason: null } });
    });

    const cred: PlatformCredential = { kind: "token", value: "tk-1" };
    await expect(ontology.canAssign("bob", cred)).resolves.toEqual({ allowed: true, reason: null });
    await expect(ontology.canReassign(cred)).resolves.toEqual({ allowed: true, reason: null });
    expect(seen).toEqual([
      { url: "http://127.0.0.1:8080/api/data-query/workflow/can-assign", body: { to: "bob" } },
      { url: "http://127.0.0.1:8080/api/data-query/workflow/can-reassign", body: {} },
    ]);
  });
});

describe("Agent WorkItem execution", () => {
  it("runs a configured Agent and parses its final JSON output", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json({ session: { id: "session-1" } }))
      .mockResolvedValueOnce(Response.json({ delivery: { runId: "agent-run-1" } }))
      .mockResolvedValueOnce(Response.json({
        run: { status: "stopped", errorMessage: null },
        pendingQuestions: [],
        messages: [{
          message: {
            role: "assistant",
            content: "Completed the requested WorkItem.\n{\"accepted\":true}",
          },
        }],
      }));

    const result = await ontology.runAgentTask({
      requestId: "request-1",
      agentId: "agent-1",
      instruction: "Review the record",
      outputMode: "json",
      timeoutMs: 2000,
      runId: "run-1",
      workflowId: "workflow-1",
      nodeId: "review",
      workItemId: "item-1",
      workItemKey: "review:item-1",
      requester: "alice",
      triggerRef: "trigger:review",
      input: { recordId: "record-1", decision: "approved" },
      executeAs: "univadmin",
    }, { kind: "token", value: "agent-token" });

    expect(result).toMatchObject({
      sessionId: "session-1",
      agentRunId: "agent-run-1",
      output: { accepted: true },
    });
    expect(fetch).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:8080/api/assistant/sessions",
      expect.objectContaining({
        headers: expect.objectContaining({
          "Idempotency-Key": expect.stringMatching(/^[0-9a-f-]{36}$/),
        }),
      }),
    );
    expect(fetch).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8080/api/assistant/sessions/session-1/runs",
      expect.objectContaining({
        headers: expect.objectContaining({
          "Idempotency-Key": expect.stringMatching(/^[0-9a-f-]{36}$/),
        }),
      }),
    );
    fetch.mockRestore();
  });

  it("returns waiting_input while the Agent Run is still active", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json({ session: { id: "session-question" } }))
      .mockResolvedValueOnce(Response.json({ delivery: { runId: "agent-run-question" } }))
      .mockResolvedValueOnce(Response.json({
        run: { status: "running", errorMessage: null },
        pendingQuestions: [{
          requestId: "question-1",
          message: "Provide the current address",
          defaultAssumption: "Use the registered address",
          options: [{ label: "Registered address", isDefault: true }],
        }],
        messages: [],
      }));

    await expect(ontology.runAgentTask({
      requestId: "request-question",
      agentId: "agent-1",
      instruction: "Complete the employee review",
      outputMode: "json",
      timeoutMs: 2000,
      runId: "run-1",
      workflowId: "workflow-1",
      nodeId: "agent-proxy",
      workItemId: "item-1",
      workItemKey: "agent-proxy:staff01",
      requester: "hr01",
      triggerRef: null,
      input: {},
      executeAs: "staff01",
      onBehalfOf: "staff01",
    }, { kind: "token", value: "agent-token" })).resolves.toEqual({
      status: "waiting_input",
      sessionId: "session-question",
      agentRunId: "agent-run-question",
      question: {
        requestId: "question-1",
        message: "Provide the current address",
        defaultAssumption: "Use the registered address",
        options: [{ label: "Registered address", isDefault: true }],
      },
    });
    fetch.mockRestore();
  });

  it("answers the active Agent Run through the same session", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json({ delivery: { runId: "agent-run-question" } }))
      .mockResolvedValueOnce(Response.json({
        run: { status: "running", errorMessage: null },
        pendingQuestions: [],
        messages: [],
      }))
      .mockResolvedValueOnce(Response.json({
        run: { status: "stopped", errorMessage: null },
        pendingQuestions: [],
        messages: [{
          message: {
            role: "assistant",
            content: "{\"address\":\"Local test address\",\"checked\":true}",
          },
        }],
      }));

    await expect(ontology.resumeAgentTask({
      requestId: "request-question",
      sessionId: "session-question",
      questionRequestId: "question-1",
      message: "Local test address",
      outputMode: "json",
      timeoutMs: 2000,
      executeAs: "staff01",
    }, { kind: "token", value: "agent-token" })).resolves.toMatchObject({
      status: "completed",
      output: { address: "Local test address", checked: true },
    });
    const post = fetch.mock.calls[0];
    expect(post?.[0]).toBe(
      "http://127.0.0.1:8080/api/assistant/sessions/session-question/runs",
    );
    expect(JSON.parse(String((post?.[1] as RequestInit).body))).toMatchObject({
      message: "Local test address",
      replyTo: "question-1",
    });
    fetch.mockRestore();
  });

  it("does not treat a stopped question turn as completed before the answer arrives", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json({
      pendingQuestions: [],
      messages: [{
        message: {
          role: "assistant",
          content: "Waiting for the employee's address.",
          timestamp: 100,
        },
      }],
      latestRun: {
        run: { id: "agent-run-question", status: "stopped", errorMessage: null },
        messages: [{
          message: {
            role: "assistant",
            content: "Waiting for the employee's address.",
            timestamp: 100,
          },
        }],
      },
    }));

    await expect(ontology.inspectAgentTask({
      sessionId: "session-question",
      agentRunId: "agent-run-question",
      questionRequestId: "question-1",
      outputMode: "json",
    }, { kind: "token", value: "agent-token" })).resolves.toEqual({
      status: "pending",
      sessionId: "session-question",
      agentRunId: "agent-run-question",
    });
    expect(fetch).toHaveBeenCalledWith(
      "http://127.0.0.1:8080/api/assistant/sessions/session-question",
      expect.objectContaining({
        headers: expect.objectContaining({ tk: "agent-token" }),
      }),
    );
    fetch.mockRestore();
  });

  it("completes a parked Agent task after its exact question was answered in the conversation", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json({
      pendingQuestions: [],
      messages: [{
        message: {
          role: "notification",
          kind: "agent-answer",
          replyTo: "question-1",
          content: "Local test address",
          timestamp: 200,
        },
      }],
      latestRun: {
        run: { id: "agent-run-answered", status: "stopped", errorMessage: null },
        messages: [{
          message: {
            role: "assistant",
            content: "{\"address\":\"Local test address\",\"checked\":true}",
            timestamp: 300,
          },
        }],
      },
    }));

    await expect(ontology.inspectAgentTask({
      sessionId: "session-question",
      agentRunId: "agent-run-question",
      questionRequestId: "question-1",
      outputMode: "json",
    }, { kind: "token", value: "agent-token" })).resolves.toMatchObject({
      status: "completed",
      sessionId: "session-question",
      agentRunId: "agent-run-answered",
      output: { address: "Local test address", checked: true },
    });
    fetch.mockRestore();
  });

  it("projects a follow-up question raised after the previous answer", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(Response.json({
      pendingQuestions: [{
        requestId: "question-2",
        message: "Confirm the department",
      }],
      messages: [{
        message: {
          role: "notification",
          kind: "agent-answer",
          replyTo: "question-1",
          content: "Local test address",
          timestamp: 200,
        },
      }],
      latestRun: {
        run: { id: "agent-run-follow-up", status: "running", errorMessage: null },
        messages: [],
      },
    }));

    await expect(ontology.inspectAgentTask({
      sessionId: "session-question",
      agentRunId: "agent-run-question",
      questionRequestId: "question-1",
      outputMode: "json",
    }, { kind: "token", value: "agent-token" })).resolves.toMatchObject({
      status: "waiting_input",
      agentRunId: "agent-run-follow-up",
      question: { requestId: "question-2", message: "Confirm the department" },
    });
    fetch.mockRestore();
  });
});

describe("execution credential kind", () => {
  it("requests an offline execution key by Run coordinate", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({ apiKey: "offline-key", loginCode: "member", executionUserId: "member-id" }),
    );

    await expect(ontology.runCredential({ runId: "run-1", purpose: "requester" })).resolves.toEqual({
      credential: { kind: "apiKey", value: "offline-key" },
      principal: "member",
      userId: "member-id",
    });
    expect(fetch).toHaveBeenCalledWith(
      "http://data-engine:18087/internal/praxis/run-credential",
      expect.objectContaining({
        headers: expect.objectContaining({
          "x-ontopraxis-admin-token": "praxis-secret",
        }),
        body: JSON.stringify({ domainId: "domain-1", runId: "run-1", purpose: "requester" }),
      }),
    );
    fetch.mockRestore();
  });

  it("sends an API key as x-api-key instead of tk", async () => {
    const ontology = provider();
    vi.spyOn(
      ontology as unknown as {
        describe(ref: string): Promise<{ parameterNames?: string[] }>;
      },
      "describe",
    ).mockResolvedValue({ parameterNames: [] });
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({ success: true, data: { result: "{\"ok\":true}" } }),
    );

    await expect(
      ontology.execute("action:a1", {}, "univadmin", undefined, { kind: "apiKey", value: "api-key" }),
    ).resolves.toEqual({ ok: true });
    expect(fetch).toHaveBeenCalledWith(
      "http://data-engine:18087/action/execute",
      expect.objectContaining({
        headers: expect.objectContaining({ "x-api-key": "api-key" }),
      }),
    );
    const headers = (fetch.mock.calls[0]?.[1] as {
      headers?: Record<string, string>;
    }).headers ?? {};
    expect(headers.tk).toBeUndefined();
    fetch.mockRestore();
  });
});

describe("Case execution assertion", () => {
  it("signs the Case assertion with the runtime domain, not the single-domain env fallback", () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOMATO_DOMAIN_ID: "legacy-domain",
      ONTOMATO_CASE_SIGNING_KEY: "shared-case-key",
    });
    const domain: DomainConfig = {
      domainId: "runtime-domain",
      singleSubject: null,
      readerRole: null,
      readerPassword: null,
    };
    const ontology = new OntomatoProvider(config, domain);
    const execution: WorkflowStepExecution = {
      runId: "run-1",
      workflowId: "workflow:wf-1",
      version: 1,
      stepNo: 1,
      actor: "xingongV2",
      targets: [],
    };
    const parameters = JSON.stringify({ value: "praxis-case-signing-ok" });
    const headers = (
      ontology as unknown as {
        caseHeaders(
          actionId: string,
          parameters: string,
          execution: WorkflowStepExecution,
          target: null,
        ): Record<string, string>;
      }
    ).caseHeaders("action-1", parameters, execution, null);

    const signed = (domainId: string) =>
      crypto
        .createHmac("sha256", "shared-case-key")
        .update([headers["X-Ontomato-Case-Run"], domainId, "xingongV2", "action-1", parameters].join("\n"))
        .digest("base64url");

    expect(headers["X-Ontomato-Case-Signature"]).toBe(signed("runtime-domain"));
    expect(headers["X-Ontomato-Case-Signature"]).not.toBe(signed("legacy-domain"));
  });
});

describe("two-key business execution", () => {
  it("refuses the business call until two different principals have approved", async () => {
    const ontology = provider();
    vi.spyOn(ontology, "describe").mockResolvedValue({ ref: "action:business", approvalMode: "twoKeys", deterministic: true });
    const step = { id: "second", ordinal: 2, decider: "human", decision: { verdict: "approve", decider: "reviewer-a" } } as StepRecord;
    const prior = { ...step, id: "first", ordinal: 1, status: "done" } as StepRecord;
    const run = { steps: [prior, step] } as RunRecord;
    await expect(ontology.requireApproval("action:business", run, step, { kind: "token", value: "caller" } as PlatformCredential)).rejects.toThrow();
    prior.decision = { verdict: "approve", decider: "reviewer-b", comment: null };
    await expect(ontology.requireApproval("action:business", run, step, { kind: "token", value: "caller" } as PlatformCredential)).resolves.toBe(true);
  });

  it("records a rejection without calling the execute step's business capability", async () => {
    const ontology = provider();
    vi.spyOn(ontology, "workflow").mockResolvedValue({ id: "workflow", steps: [{ stepNo: 1, actionId: "business", actionType: "execute" }] });
    const step = { stepRef: "s1", decision: { verdict: "reject", decider: "reviewer" } } as StepRecord;
    const run = { templateRef: "workflow:workflow" } as RunRecord;
    await expect(ontology.requireApproval("action:business", run, step, { kind: "token", value: "caller" })).resolves.toBe(false);
  });
});
