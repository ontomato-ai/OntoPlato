import crypto from "node:crypto";
import { describe, expect, it, vi } from "vitest";
import { loadConfig, type DomainConfig } from "../src/config.js";
import { OntomatoProvider } from "../src/provider.js";
import type { RuleActorContext, WorkflowStepExecution } from "../src/types.js";

const context: RuleActorContext = {
  runId: "run-1",
  templateRef: "workflow:wf-1",
  requester: "dean01",
  stepId: "step-2",
  stepRef: "s2",
  roleCode: "ACADEMIC_COMMITTEE",
  businessRef: { className: "tech_gwdj", targetId: "grade-1" },
};

function provider() {
  const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOMATO_LOGIN_CODE: "service",
      ONTOMATO_PASSWORD: "service-password",
      ONTOPRAXIS_SYSTEM_PRINCIPAL: "ontopraxis-system",
    });
  const domain: DomainConfig = {
    domainId: "domain-1",
    loginCode: "service",
    password: "service-password",
    principalCredentials: JSON.stringify({
      univadmin: { loginCode: "univadmin", password: "admin" },
    }),
    executorFallback: "deny",
    singleSubject: null,
    readerRole: null,
    readerPassword: null,
  };
  return new OntomatoProvider(config, domain);
}

describe("actor policy execution principal", () => {
  it("resolves a user id and runs the MetricView as that principal", async () => {
    const ontology = provider();
    const post = vi.spyOn(
      ontology as unknown as {
        post(path: string, body: unknown, as?: string): Promise<unknown>;
      },
      "post",
    ).mockImplementation(async (path) => {
      if (path === "/workflow/subjects") {
        return [
          {
            id: "user-1",
            loginCode: "univadmin",
            displayName: "University Administrator",
            roleIds: [],
          },
        ];
      }
      if (path === "/ontology/query/metrics/execute") {
        return { rows: [{ actor: "univadmin" }] };
      }
      throw new Error(`Unexpected request: ${path}`);
    });

    const resolved = await ontology.resolveRuleActor(
      {
        mode: "rule",
        metricViewId: "metric-1",
        metricRevision: "rev-1",
        principalField: "actor",
        executionPrincipalId: "user-1",
      },
      null,
      context,
    );

    expect(resolved.principal).toBe("univadmin");
    expect(post).toHaveBeenCalledWith(
      "/ontology/query/metrics/execute",
      expect.objectContaining({ id: "metric-1", revision: "rev-1" }),
      "univadmin",
    );
  });

  it("keeps the Praxis system principal when no policy principal is configured", async () => {
    const ontology = provider();
    const resolve = (
      ontology as unknown as {
        policyExecutionPrincipal(policy: object): Promise<string | undefined>;
      }
    ).policyExecutionPrincipal.bind(ontology);

    await expect(resolve({ mode: "rule" })).resolves.toBeUndefined();
  });

  it("binds Run, Step and business fields into MetricView parameters", async () => {
    const ontology = provider();
    const post = vi.spyOn(
      ontology as unknown as {
        post(path: string, body: unknown, as?: string): Promise<unknown>;
      },
      "post",
    ).mockImplementation(async (path, body) => {
      if (path === "/ontology/query/execute-dsl") {
        return [
          {
            answer: [
              { id: "grade-1", main_dept: "外国语学院", hj_dj: "管理岗位七级" },
            ],
          },
        ];
      }
      if (path === "/ontology/query/metrics/execute") {
        const parameters = (body as { parameters?: Record<string, unknown> }).parameters;
        expect(parameters).toMatchObject({
          department: "外国语学院",
          originatingStep: "step-2",
          staticValue: "kept",
        });
        return { rows: [{ actor: "academic02" }] };
      }
      if (path === "/workflow/subjects") {
        return [
          {
            id: "user-2",
            loginCode: "academic02",
            displayName: "Academic Committee B",
            roleIds: ["role-1"],
          },
        ];
      }
      if (path === "/workflow/grants") {
        return [{ roleId: "role-1", roleCode: "ACADEMIC_COMMITTEE" }];
      }
      throw new Error(`Unexpected request: ${path}`);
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
        executionPrincipalId: "univadmin",
      },
      "role:ACADEMIC_COMMITTEE",
      context,
    );

    expect(resolved.principal).toBe("academic02");
    expect(post).toHaveBeenCalledWith(
      "/ontology/query/execute-dsl",
      expect.objectContaining({
        dsl: expect.objectContaining({
          problem: "read tech_gwdj grade-1",
        }),
      }),
      "univadmin",
    );
  });
});

describe("caller identity", () => {
  it("accepts an interactive token only when it belongs to this domain", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json({
        success: true,
        data: { id: "user-1", loginCode: "alice", domainId: "domain-1" },
      }),
    );

    await expect(ontology.whoami("token-a")).resolves.toEqual({
      id: "user-1",
      loginCode: "alice",
      credentialKind: "token",
    });
    expect(fetch).toHaveBeenCalledWith(
      "http://127.0.0.1:8080/api/auth/verify",
      expect.objectContaining({ body: JSON.stringify({ tk: "token-a" }) }),
    );
    fetch.mockRestore();
  });

  it("verifies an API key with the canonical header and rejects another domain", async () => {
    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockResolvedValueOnce(
        Response.json({
          success: true,
          data: { id: "user-2", loginCode: "bob", domainId: "domain-2" },
        }),
      );

    await expect(ontology.whoami("api-key-b")).resolves.toBeNull();
    expect(fetch).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8080/api/auth/verifyByApiKey",
      expect.objectContaining({
        headers: expect.objectContaining({ "x-api-key": "api-key-b" }),
        body: "{}",
      }),
    );
    fetch.mockRestore();
  });
});

describe("Agent WorkItem execution", () => {
  it("runs a configured Agent and parses its final JSON output", async () => {
    const ontology = provider();
    vi.spyOn(
      ontology as unknown as { login(as?: string): Promise<string> },
      "login",
    ).mockResolvedValue("agent-token");
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json({ session: { id: "session-1" } }))
      .mockResolvedValueOnce(Response.json({ delivery: { runId: "agent-run-1" } }))
      .mockResolvedValueOnce(Response.json({
        run: { status: "stopped", errorMessage: null },
        pendingQuestions: [],
        messages: [{
          message: {
            role: "assistant",
            content: "```json\n{\"accepted\":true}\n```",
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
    });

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
});

describe("execution credential kind", () => {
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
      ontology.execute("action:a1", {}, "univadmin", undefined, "api-key", "apiKey"),
    ).resolves.toEqual({ ok: true });
    expect(fetch).toHaveBeenCalledWith(
      "http://127.0.0.1:8080/api/data-query/action/execute",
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
  it("signs the Case assertion with the runtime domain, not the legacy single-domain config", () => {
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOMATO_DOMAIN_ID: "legacy-domain",
      ONTOMATO_CASE_SIGNING_KEY: "shared-case-key",
    });
    const domain: DomainConfig = {
      domainId: "runtime-domain",
      loginCode: "service",
      password: "service-password",
      executorFallback: "deny",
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

    const signed = (domainId: string) => crypto.createHmac("sha256", "shared-case-key")
      .update([headers["X-Ontomato-Case-Run"], domainId, "xingongV2", "action-1", parameters].join("\n"))
      .digest("base64url");

    expect(headers["X-Ontomato-Case-Signature"]).toBe(signed("runtime-domain"));
    expect(headers["X-Ontomato-Case-Signature"]).not.toBe(signed("legacy-domain"));
  });
});

describe("dynamic RSA public key login", () => {
  it("fetches /api/auth/publicKey and retries once after AUTH_KEY_EXPIRED", async () => {
    const crypto = await import("node:crypto");
    const firstPair = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
    const secondPair = crypto.generateKeyPairSync("rsa", { modulusLength: 2048 });
    const firstPubB64 = firstPair.publicKey.export({ type: "spki", format: "der" }).toString("base64");
    const secondPubB64 = secondPair.publicKey.export({ type: "spki", format: "der" }).toString("base64");

    const ontology = provider();
    const fetch = vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(Response.json({ success: true, data: { publicKey: firstPubB64 } }))
      .mockResolvedValueOnce(Response.json({ success: false, code: 409, data: "AUTH_KEY_EXPIRED", message: "rotated" }))
      .mockResolvedValueOnce(Response.json({ success: true, data: { publicKey: secondPubB64 } }))
      .mockResolvedValueOnce(Response.json({ success: true, data: { tk: "fresh-token" } }));

    const token = await (ontology as unknown as { login(as?: string): Promise<string> }).login();
    expect(token).toBe("fresh-token");
    expect(fetch).toHaveBeenNthCalledWith(1, "http://127.0.0.1:8080/api/auth/publicKey");
    expect(fetch).toHaveBeenNthCalledWith(2, "http://127.0.0.1:8080/api/auth/doLogin", expect.any(Object));
    expect(fetch).toHaveBeenNthCalledWith(3, "http://127.0.0.1:8080/api/auth/publicKey");
    expect(fetch).toHaveBeenNthCalledWith(4, "http://127.0.0.1:8080/api/auth/doLogin", expect.any(Object));

    const retriedBody = JSON.parse(String((fetch.mock.calls[3]?.[1] as RequestInit).body));
    const decryptedCode = crypto.privateDecrypt(
      { key: secondPair.privateKey, padding: crypto.constants.RSA_PKCS1_PADDING },
      Buffer.from(retriedBody.loginCode, "base64"),
    ).toString("utf8");
    expect(decryptedCode).toBe("service");
    fetch.mockRestore();
  });
});
