import { createServer } from "node:http";
import { once } from "node:events";
import { it, expect } from "vitest";
import { randomUUID } from "node:crypto";
import pg from "pg";
import { migrate, domainNames, runtimePool } from "../src/database.js";
import {
  manageResources,
  parseProfiles,
  projectResources,
  resolveProfile,
  verifyTarget,
} from "../src/resources.js";
import { execute } from "../src/engine.js";
import { httpAdapters, Worker, type Job } from "../src/worker.js";
import { TriggerReader } from "../src/triggers.js";
import { read } from "../src/read.js";
import { finalDecision, runSchema } from "../src/platform.js";

const binding = { workflowId: "quote", decisionNode: "sign", version: 3 };
const approval = {
  id: randomUUID(),
  status: "completed",
  templateRef: "workflow:quote",
  templateVersion: 3,
  requester: "lia",
  triggerRef: null,
  triggerKey: null,
  executor: null,
  actsOn: [],
  runtimeInputs: {},
  nodes: [
    { id: "n1", nodeId: "sign", performer: "human", status: "completed", round: 1, outcome: "approved" },
  ],
  workItems: [
    {
      id: "w1",
      nodeInstanceId: "n1",
      performer: "human",
      status: "completed",
      decision: { verdict: "approve", decider: "rebecca" },
    },
  ],
};
async function platform(handler: (url: string, data: Record<string, any>, preview: boolean) => object) {
  const token = randomUUID();
  const server = createServer(async (req, res) => {
    if (req.headers["x-api-key"] !== token) {
      res.writeHead(403).end();
      return;
    }
    let raw = "";
    for await (const part of req) raw += part;
    const target = new URL(req.url!, "http://localhost");
    if (target.pathname.startsWith("/api/praxis/") && target.searchParams.get("domainId") !== "site") {
      res.writeHead(403).end();
      return;
    }
    if (!target.pathname.startsWith("/api/") && req.headers["x-ontomato-domain-id"] !== "site") {
      res.writeHead(403).end();
      return;
    }
    const response =
      target.pathname === "/api/data-query/user/getCur"
        ? { success: true, data: { id: "user1", loginCode: "lia", domainId: "site" } }
        : handler(
            target.pathname,
            raw ? JSON.parse(raw) : {},
            req.headers["x-ontomato-execution-context"] === "preview",
          );
    res.end(JSON.stringify(response));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("Missing address");
  return {
    close: () => server.close(),
    profile: { url: "http://127.0.0.1:" + address.port, actor: "user1", platformDomain: "site", token },
  };
}

it("starts a draft in preview and treats even a work-shaped reply as plain text", async () => {
  const starts: unknown[] = [];
  const taskId = randomUUID();
  const content = JSON.stringify({ kind: "work", content: "Not submitted" });
  const app = await platform((_url, body, preview) => {
    if (body.op === "start") {
      starts.push({ preview, message: body.message });
      return { taskId, status: "starting" };
    }
    return { taskId, status: "completed", settled: true, content };
  });
  try {
    const projectId = randomUUID();
    const channel = {
      ...app.profile,
      projectIds: [projectId],
      protocol: "ontoplato",
      agents: { writer: { providerId: "ontology", agentId: "writer" } },
    };
    const adapter = httpAdapters(JSON.stringify({ channel })).get("channel")!;
    const job: Job = {
      kind: "draft",
      operationKey: randomUUID(),
      executionId: randomUUID(),
      projectId,
      domain: "local",
      actor: "user1",
      agentRef: "writer",
      context: { title: "Write conclusions" },
    };
    await adapter.submit(job);
    expect(starts).toEqual([{ preview: true, message: expect.stringContaining("Write conclusions") }]);
    expect(JSON.stringify(starts)).not.toContain(projectId);
    expect(await adapter.status(taskId, job)).toEqual({
      state: "succeeded",
      result: { kind: "draft", content },
    });
  } finally {
    app.close();
  }
});

it("[ontoplato] uses verified member identity and waits for settled Agent Channel output", async () => {
  const operations: string[] = [];
  const taskId = randomUUID();
  let ready = false;
  const app = await platform((url, body) => {
    operations.push(url + " " + body.op);
    if (body.op === "start") return { taskId, status: "starting" };
    if (body.op === "cancel") return { taskId, accepted: true };
    return {
      taskId,
      status: "completed",
      settled: ready,
      content: JSON.stringify({ kind: "work", content: "report" }),
    };
  });
  try {
    const projectId = randomUUID();
    const profile = {
      ...app.profile,
      projectIds: [projectId],
      protocol: "ontoplato",
      agents: { research: { providerId: "ontology", agentId: "researcher" } },
    };
    const adapter = httpAdapters(JSON.stringify({ channel: profile })).get("channel")!;
    const job: Job = {
      kind: "work",
      operationKey: randomUUID(),
      executionId: randomUUID(),
      projectId,
      domain: "local",
      actor: "user1",
      agentRef: "research",
      context: {},
    };
    await expect(adapter.submit({ ...job, actor: "other" })).rejects.toMatchObject({
      code: "EXECUTOR_MISMATCH",
    });
    await expect(adapter.submit({ ...job, projectId: randomUUID() })).rejects.toMatchObject({
      code: "PROJECT_NOT_GRANTED",
    });
    const wrong = httpAdapters(JSON.stringify({ channel: { ...profile, platformDomain: "other" } })).get(
      "channel",
    )!;
    await expect(wrong.submit(job)).rejects.toMatchObject({ code: "PLATFORM_IDENTITY_MISMATCH" });
    expect(await adapter.submit(job)).toMatchObject({ state: "running", ref: taskId });
    expect(await adapter.status(taskId, job)).toMatchObject({ state: "running" });
    ready = true;
    expect(await adapter.status(taskId, job)).toMatchObject({
      state: "succeeded",
      result: { content: "report" },
    });
    expect(operations).toEqual(
      ["start", "read", "read"].map((op) => "/api/data-query/platform/agent-channel/commands " + op),
    );
  } finally {
    app.close();
  }
});

it("[praxis] correlates task, business target and latest human decision, then consumes a verified event once", async () => {
  const domain = "platform_" + randomUUID().replaceAll("-", "").slice(0, 14);
  const admin = new pg.Pool();
  await migrate(domain, admin);
  const pool = runtimePool(domain);
  const externalId = randomUUID(),
    eventId = randomUUID();
  let projectId: string | undefined;
  const actor = "user1";
  async function send(commandName: string, payload: object) {
    const current = projectId
      ? (await read(pool, { domain, actor }, projectId, "GoalProgress")).revision
      : undefined;
    const result = await execute(
      pool,
      { domain, actor },
      {
        schemaVersion: 1,
        commandId: randomUUID(),
        commandName,
        payload,
        projectId,
        expectedRevision: current,
      },
    );
    projectId = result.projectId;
    return result;
  }
  const starts: Record<string, any>[] = [];
  const app = await platform((url, data) => {
    if (url === "/api/data-query/workflow/query" && data.status === "ACTIVE")
      return { success: true, data: [{ id: "quote", name: "Quote", version: 3 }] };
    if (url === "/api/data-query/platform/agent-channel/commands" && data.op === "list")
      return {
        agents: [{ ref: { providerId: "ontology", agentId: "sales" }, name: "Sales", description: "Review" }],
      };
    if (url === "/api/praxis/workflows/quote/template")
      return { version: 3, ref: "workflow:quote", model: { nodes: [{ id: "sign", performer: "human" }] } };
    if (url === "/api/praxis/runs") {
      starts.push(data);
    }
    if (url === "/api/praxis/runs" || url === "/api/praxis/runs/" + approval.id) {
      const start = starts[0]!;
      return {
        ...approval,
        actsOn: start.actsOn,
        runtimeInputs: {
          nodeInputs: start.inputs,
          startRequestId: start.requestId,
          variables: start.variables,
        },
      };
    }
    if (url === "/api/data-query/platform/triggers/approval/runs")
      return {
        runs: [
          null,
          { status: "failed" },
          {
            taskId: "approval",
            id: eventId,
            trigger: "http",
            status: "completed",
            executionDetails: { workflowRunId: externalId },
            snapshot: {
              domainId: "site",
              executorId: actor,
              targetKind: "workflow",
              targetId: "quote",
              version: 1,
            },
          },
        ],
        nextCursor: null,
      };
    if (url === "/api/praxis/runs/" + externalId)
      return {
        ...approval,
        id: externalId,
        executor: "lia",
        triggerRef: "trigger:approval",
        triggerKey: "approval:" + eventId,
        runtimeInputs: {
          variables: {
            event: {
              id: eventId,
              source: "crm",
              type: "sales.signed",
              specversion: "1.0",
              subject: "order1",
              data: { projectId, version: 1, verdict: "satisfied", occurredAt: "2026-01-01T00:00:00Z" },
            },
          },
        },
      };
    return {};
  });
  try {
    await send("CreateProject", {
      projectKey: randomUUID(),
      title: "Quote",
      goal: { objective: "Signed", evidenceKey: "signature" },
      members: [{ actor: "review", role: "reviewer" }],
    });
    const platformProfile = { ...app.profile, projectIds: [projectId] };
    const directory = parseProfiles(
      JSON.stringify({
        approvals: { ...platformProfile, protocol: "praxis", workflows: {} },
        native: { ...platformProfile, protocol: "ontoplato", agents: {} },
      }),
    );
    const manage = (data: object) => manageResources(pool, directory, "admin", data);
    const inventory = await manage({ op: "list" });
    expect(
      "connections" in inventory && inventory.connections.filter((item) => item.protocol === "ontoplato"),
    ).toHaveLength(1);
    expect(
      "connections" in inventory && inventory.connections.filter((item) => item.protocol === "praxis"),
    ).toHaveLength(1);
    const registration = {
      op: "save",
      label: "Quote",
      description: "Sign a quote",
      enabled: true,
      revision: 0,
      projectIds: [projectId],
    };
    const target = { adapter: "approvals", agentRef: "legal" };
    const save = { ...registration, ...target, definition: { ...binding, targetClass: "order" } };
    await expect(
      manage({ ...save, definition: { ...save.definition, decisionNode: "absent" } }),
    ).rejects.toMatchObject({ code: "MISSING_APPROVAL_NODE" });
    await manage(save);
    const native = { adapter: "native", agentRef: "sales" };
    await manage({
      ...registration,
      ...native,
      label: "Sales",
      definition: { providerId: "ontology", agentId: "sales" },
    });
    const db = await pool.connect();
    try {
      await expect(verifyTarget(db, directory, target, projectId!, actor)).rejects.toMatchObject({
        code: "WORKFLOW_NODE_ONLY",
      });
      await expect(verifyTarget(db, directory, native, projectId!, "review")).rejects.toMatchObject({
        code: "RESOURCE_NOT_GRANTED",
      });
      await verifyTarget(db, directory, native, projectId!, actor);
    } finally {
      db.release();
    }
    expect(
      (await projectResources(pool, directory, { domain, actor }, { projectId })).resources,
    ).toMatchObject([{ label: "Quote", workflow: { version: 3, decisionNode: "sign" } }, { label: "Sales" }]);
    const site = { domain, platformDomain: "site", platformUrl: app.profile.url, bridgeKey: randomUUID() };
    const integrated = parseProfiles("", site);
    const authority = { domain: "site", token: app.profile.token };
    const builtIn = { adapter: "builtin:praxis", agentRef: "quote" };
    const builtInAgent = { adapter: "builtin:ontoplato", agentRef: "writer" };
    const register = { ...save, ...builtIn, executionActor: actor };
    await expect(manageResources(pool, integrated, "admin", register)).rejects.toMatchObject({
      code: "PLATFORM_GRANT_REQUIRED",
    });
    await expect(
      manageResources(pool, integrated, "admin", register, { ...authority, domain: "outside" }),
    ).rejects.toMatchObject({ code: "DOMAIN_MISMATCH" });
    await manageResources(pool, integrated, "admin", register, authority);
    await manageResources(
      pool,
      integrated,
      "admin",
      {
        ...registration,
        ...builtInAgent,
        executionActor: actor,
        definition: { providerId: "ontology", agentId: "sales" },
      },
      authority,
    );
    const disable = { ...registration, ...builtIn, executionActor: actor, enabled: false, revision: 1 };
    await manageResources(pool, integrated, "admin", disable);
    await expect(resolveProfile(pool, integrated, builtIn, projectId!, actor)).rejects.toMatchObject({
      code: "RESOURCE_NOT_GRANTED",
    });
    await manageResources(pool, integrated, "admin", { ...disable, enabled: true, revision: 2 }, authority);
    const offered = await projectResources(pool, integrated, { domain, actor }, { projectId });
    expect(offered.resources).toHaveLength(2);
    expect(JSON.stringify(offered)).not.toContain(authority.token);
    expect(JSON.stringify((await pool.query("SELECT * FROM execution_resource")).rows)).not.toContain(
      authority.token,
    );
    await expect(resolveProfile(pool, integrated, builtInAgent, projectId!, "review")).rejects.toMatchObject({
      code: "EXECUTOR_MISMATCH",
    });
    expect(await resolveProfile(pool, integrated, builtInAgent, projectId!, actor)).toMatchObject({
      protocol: "ontoplato",
      actor,
      agents: { writer: { agentId: "sales" } },
    });
    await send("SetRuntimeBinding", { actor, ...builtInAgent });
    const task = {
      key: "A",
      title: "Approve",
      execution: builtIn,
      assignee: actor,
      reviewer: "review",
      workflow: {
        workflowId: "quote",
        version: 3,
        targetClass: "order",
        targetId: "order1",
        businessVersion: "7",
      },
    };
    const next = {
      key: "B",
      title: "Deliver",
      assignee: actor,
      reviewer: "review",
      inputs: [{ slot: "signed", from: "A" }],
    };
    const draft = await send("SavePlanDraft", { plan: { tasks: [task, next] } });
    const graph = async () =>
      pool.query(`SELECT src.work_key AS source,dst.work_key AS target,dst.plan_status
      FROM taxis_graph_edge_v1 edge JOIN taxis_graph_v1 src ON edge.producer_plan_work_id=src.id
      JOIN taxis_graph_v1 dst ON edge.consumer_plan_work_id=dst.id`);
    expect((await graph()).rows).toEqual([{ source: "A", target: "B", plan_status: "draft" }]);
    expect((await pool.query("SELECT id FROM assignment")).rowCount).toBe(0);
    const candidate = await send("ProposePlan", { draftId: draft.draftId, draftRevision: 1 });
    expect((await graph()).rows[0].plan_status).toBe("proposed");
    await send("ApprovePlan", { planId: candidate.planId, contentDigest: candidate.contentDigest });
    expect((await graph()).rows).toEqual([{ source: "A", target: "B", plan_status: "active" }]);
    const [a] = (await read(pool, { domain, actor }, projectId!, "MyAssignments")).rows;
    await send("StartWork", { assignmentId: a.id, round: a.round });
    await expect(
      send("SubmitDeliverable", { assignmentId: a.id, round: a.round, content: "approved" }),
    ).rejects.toMatchObject({ code: "WORKFLOW_RECEIPT_REQUIRED" });
    const worker = new Worker(pool, domain, httpAdapters("", site));
    await worker.once();
    await pool.query("UPDATE outbox SET next_attempt_at=now()");
    await worker.once();
    expect(starts).toHaveLength(1);
    expect(starts[0]).toMatchObject({
      actsOn: [{ targetId: "order1", targetClass: "order" }],
      variables: { taxis: { businessVersion: "7" } },
    });
    const [review] = (await read(pool, { domain, actor: "review" }, projectId!, "ReviewQueue")).rows;
    expect(JSON.parse(review.content)).toMatchObject({
      runId: approval.id,
      decision: { decisions: [{ decider: "rebecca" }] },
    });
    const route = {
      ...app.profile,
      ...binding,
      projectId,
      triggerId: "approval",
      triggerVersion: 1,
      source: "crm",
      eventType: "sales.signed",
      subject: "order1",
      evidenceKey: "signature",
    };
    const reader = () =>
      new TriggerReader(pool, JSON.stringify([route]), async (actor, projectId, commandId, payload) => {
        await execute(
          pool,
          { domain, actor, system: true },
          { schemaVersion: 1, commandName: "ConsumeTrigger", projectId, commandId, payload },
        );
      });
    await Promise.all([reader().due(), reader().due()]);
    await reader().due();
    expect((await pool.query("SELECT run_id FROM platform_event")).rows).toEqual([{ run_id: externalId }]);
    expect((await pool.query("SELECT source_version FROM evidence")).rows).toEqual([{ source_version: 1 }]);
    await expect(send("ConsumeTrigger", {})).rejects.toMatchObject({ code: "INVALID_SOURCE" });
    expect(() =>
      finalDecision(
        runSchema.parse({ ...approval, workItems: [{ ...approval.workItems[0], performer: "agent" }] }),
        binding,
      ),
    ).toThrow("MISSING_DECIDER");
    expect(() => finalDecision(runSchema.parse({ ...approval, workItems: [] }), binding)).toThrow(
      "MISSING_DECIDER",
    );
    expect(() =>
      finalDecision(
        runSchema.parse({
          ...approval,
          nodes: [...approval.nodes, { ...approval.nodes[0], round: 2, outcome: "rejected" }],
        }),
        binding,
      ),
    ).toThrow("NO_APPROVAL");
  } finally {
    app.close();
    await pool.end();
    const { schema, runtime, reader } = domainNames(domain);
    await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await admin.query(`DROP ROLE IF EXISTS "${runtime}","${reader}"`);
    await admin.end();
  }
});

it("rejects mismatched Praxis runs and only cancels the original request", async () => {
  const projectId = randomUUID();
  const job: Job = {
    kind: "work",
    projectId,
    executionId: randomUUID(),
    operationKey: randomUUID(),
    domain: "local",
    agentRef: "approval",
    actor: "user1",
    context: {
      assignmentId: randomUUID(),
      inputs: [],
      contract: {
        outputs: ["result"],
        workflow: {
          workflowId: "quote",
          version: 3,
          targetClass: "order",
          targetId: "order1",
          businessVersion: "7",
          inputs: { sign: { id: "order1" } },
        },
      },
    },
  };
  let cancelled = 0;
  let run: Record<string, unknown> = {};
  const app = await platform((url, body) => {
    if (url === "/workflows/quote/template")
      return {
        ref: approval.templateRef,
        version: 3,
        model: { nodes: [{ id: "sign", performer: "human" }] },
      };
    if (url === "/runs")
      run = {
        ...approval,
        status: "waiting",
        actsOn: body.actsOn,
        runtimeInputs: { startRequestId: body.requestId, nodeInputs: body.inputs, variables: body.variables },
      };
    if (url === "/runs/" + approval.id + "/cancel") {
      cancelled++;
      return { ...run, status: "cancelled" };
    }
    return run;
  });
  try {
    const adapter = httpAdapters(
      JSON.stringify({
        legal: {
          ...app.profile,
          praxisUrl: app.profile.url,
          projectIds: [projectId],
          protocol: "praxis",
          workflows: { approval: { ...binding, targetClass: "order" } },
        },
      }),
    ).get("legal")!;
    await expect(adapter.submit(job)).resolves.toEqual({ state: "running", ref: approval.id });
    const original = run;
    run = { ...original, actsOn: [{ targetClass: "order", targetId: "order2" }] };
    await expect(adapter.status(approval.id, job)).rejects.toMatchObject({ code: "WORKFLOW_MISMATCH" });
    run = { ...original, status: "completed", nodes: [{ ...approval.nodes[0], outcome: "rejected" }] };
    await expect(adapter.status(approval.id, job)).resolves.toEqual({ state: "failed", reason: "rejected" });
    run = original;
    await expect(adapter.cancel!(approval.id, randomUUID())).rejects.toMatchObject({ code: "RUN_MISMATCH" });
    expect(cancelled).toBe(0);
    await expect(adapter.cancel!(approval.id, job.operationKey)).resolves.toBe("cancelled");
    expect(cancelled).toBe(1);
  } finally {
    app.close();
  }
});
