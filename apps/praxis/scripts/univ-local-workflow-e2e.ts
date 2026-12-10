import crypto from "node:crypto";
import "dotenv/config";
import pg from "pg";
import type { WorkflowModel, TaskNode } from "../src/workflow-model.js";

type Credential = { loginCode: string; password: string };

const javaBase = (process.env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
const praxisBase = `http://${process.env.ONTOPRAXIS_HOST ?? "127.0.0.1"}:${process.env.PORT ?? "18600"}`;
const domainId = process.env.ONTOMATO_DOMAIN_ID;
if (!domainId) throw new Error("ONTOMATO_DOMAIN_ID is required");

const credentials = JSON.parse(
  process.env.ONTOMATO_PRINCIPAL_CREDENTIALS ?? "{}",
) as Record<string, Credential>;
const tokens = new Map<string, string>();
let publicKeyPem: string | null = null;

function toPublicKeyPem(key: string): string {
  return key.includes("BEGIN PUBLIC KEY")
    ? key
    : `-----BEGIN PUBLIC KEY-----\n${key}\n-----END PUBLIC KEY-----`;
}

async function getPublicKey(): Promise<string> {
  if (process.env.ONTOMATO_AUTH_PUBLIC_KEY) {
    return toPublicKeyPem(process.env.ONTOMATO_AUTH_PUBLIC_KEY);
  }
  if (publicKeyPem) return publicKeyPem;
  const response = await fetch(`${javaBase}/api/auth/publicKey`);
  const body = await readJson<{
    success?: boolean;
    message?: string;
    data?: { publicKey?: string };
  }>(response, "public key");
  const key = body.data?.publicKey?.trim();
  if (!response.ok || body.success !== true || !key) {
    throw new Error(body.message ?? "public key unavailable");
  }
  publicKeyPem = toPublicKeyPem(key);
  return publicKeyPem;
}

async function login(principal: string): Promise<string> {
  const cached = tokens.get(principal);
  if (cached) return cached;
  const credential = credentials[principal];
  if (!credential) throw new Error(`No local credential for ${principal}`);
  const publicKey = await getPublicKey();
  const encrypt = (value: string) =>
    crypto.publicEncrypt(
      { key: publicKey, padding: crypto.constants.RSA_PKCS1_PADDING },
      Buffer.from(value, "utf8"),
    ).toString("base64");
  const response = await fetch(`${javaBase}/api/auth/doLogin`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      loginCode: encrypt(credential.loginCode),
      password: encrypt(credential.password),
      domainId,
    }),
  });
  const body = await readJson<{
    success?: boolean;
    message?: string;
    data?: { tk?: string };
  }>(response, "login");
  if (!body.data?.tk) throw new Error(body.message ?? `Login failed for ${principal}`);
  tokens.set(principal, body.data.tk);
  return body.data.tk;
}

async function javaPost<T>(path: string, body: unknown, principal = "univadmin"): Promise<T> {
  const token = await login(principal);
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      tk: token,
      "Accept-Language": "zh-CN",
    },
    body: JSON.stringify(body),
  });
  const parsed = await readJson<{ success?: boolean; message?: string; data?: T }>(
    response,
    path,
  );
  if (parsed.success !== true) throw new Error(`${path}: ${parsed.message ?? "failed"}`);
  return parsed.data as T;
}

async function javaPostRaw<T>(
  path: string,
  body: unknown,
  principal: string,
  headers: Record<string, string> = {},
): Promise<T> {
  const token = await login(principal);
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      tk: token,
      "Accept-Language": "zh-CN",
      ...headers,
    },
    body: JSON.stringify(body),
  });
  const parsed = await readJson<T & { error?: { message?: string } }>(response, path);
  if (!response.ok) {
    throw new Error(`${path}: ${parsed.error?.message ?? response.status}`);
  }
  return parsed;
}

async function javaGetRaw<T>(path: string, principal = "univadmin"): Promise<T> {
  const token = await login(principal);
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    headers: {
      tk: token,
      "Accept-Language": "zh-CN",
    },
  });
  const parsed = await readJson<T & { error?: { message?: string } }>(response, path);
  if (!response.ok) {
    throw new Error(`${path}: ${parsed.error?.message ?? response.status}`);
  }
  return parsed;
}

async function praxis<T>(
  path: string,
  body: unknown,
  principal: string,
): Promise<T> {
  const token = await login(principal);
  const response = await fetch(`${praxisBase}${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-ontomato-domain-id": domainId!,
      authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
  });
  const parsed = await readJson<T & { error?: string }>(response, path);
  if (!response.ok) throw new Error(`${path}: ${parsed.error ?? response.status}`);
  return parsed;
}

async function praxisGet<T>(path: string, principal: string): Promise<T> {
  const token = await login(principal);
  const response = await fetch(`${praxisBase}${path}`, {
    headers: {
      "x-ontomato-domain-id": domainId!,
      authorization: `Bearer ${token}`,
    },
  });
  const parsed = await readJson<T & { error?: string }>(response, path);
  if (!response.ok) throw new Error(`${path}: ${parsed.error ?? response.status}`);
  return parsed;
}

async function readJson<T>(response: Response, operation: string): Promise<T> {
  const text = await response.text();
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new Error(`${operation} returned ${response.status}: ${text.slice(0, 300)}`);
  }
}

async function createNoopAction(name: string): Promise<string> {
  const id = `praxis_e2e_${crypto.randomUUID()}`;
  const functionId = `fun_${id}`;
  const now = Date.now();
  const code =
    "# ontomato-python:2\n" +
    "from query_runtime import parameters\n" +
    "print('done')\n";
  const connectionString = process.env.WORKFLOW_DATABASE_URL
    ?? `postgresql://${process.env.POSTGRE_USER_NAME}:${encodeURIComponent(process.env.POSTGRE_PASSWORD ?? "")}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;
  const client = new pg.Client({ connectionString });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query(
      `INSERT INTO function
         (id, name, origin, description, operation, parameters, return_def, code, logic,
          class_names, create_timestamp, modify_timestamp, domain_id, query_package, created_by,
          published, files, frozen_write_classes)
       VALUES ($1,$2,'USER',$3,'OPERATION_WRITE','[]',$4,$5,$6,NULL,$7,$7,$8,NULL,'univadmin',
               true,$9,'[]')`,
      [
        functionId,
        name,
        "Local Praxis workflow integration fixture; performs no business write.",
        JSON.stringify({ isVoid: true, classNames: [] }),
        code,
        "Returns a fixed result without touching business data.",
        now,
        domainId,
        JSON.stringify([{ path: "main.py", content: code }]),
      ],
    );
    await client.query(
      `INSERT INTO action
         (id, name, description, origin, function_id, code_segments, business_meaning,
          code_hash, explanation_version, status, class_names, submission_criteria, target,
          domain_id, create_timestamp, modify_timestamp, created_by, reviewed_by,
          approval_mode, brief, coauthor_ids, adopted)
       VALUES ($1,$2,$3,'USER',$4,'[]',NULL,$5,1,'PUBLISHED',NULL,NULL,NULL,$6,$7,$7,
               'univadmin','univadmin','auto',NULL,NULL,true)`,
      [
        id,
        name,
        "Local Praxis workflow integration fixture; performs no business write.",
        functionId,
        crypto.createHash("sha256").update(code).digest("hex"),
        domainId,
        now,
      ],
    );
    await client.query("COMMIT");
    return id;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function createAndActivateWorkflow(
  name: string,
  model: WorkflowModel,
): Promise<string> {
  const saved = await javaPost<{ id: string }>("/workflow/save", {
    name,
    description: "Praxis v2 WorkItem runtime integration fixture.",
    definition: model,
  });
  await javaPost("/workflow/activate", { id: saved.id });
  return saved.id;
}

function actor(
  expansion: NonNullable<TaskNode["actor"]>["expansion"],
  eligible: NonNullable<TaskNode["actor"]>["eligible"],
): NonNullable<TaskNode["actor"]> {
  return {
    expansion,
    multiplicity: expansion.kind === "none" ? "single" : "perUnit",
    eligible,
    dispatch: "assign",
    selector: { kind: "none" },
    timing: "onEnter",
  };
}

function task(
  id: string,
  name: string,
  actionId: string,
  performer: TaskNode["performer"],
  roleCode: string,
  actorRequirement: TaskNode["actor"],
): TaskNode {
  return {
    kind: "task",
    id,
    name,
    capability: `action:${actionId}`,
    performer,
    actor: actorRequirement,
    invocationMode: "manual",
    executionIdentity: performer === "human" ? "actor" : "triggerExecutor",
    startPolicy: "onEnter",
    completionPolicy: "all",
    authorization: { roleCode, scope: "all" },
    input: {},
  };
}

try {
const suffix = Date.now().toString(36);
const realAgentId = process.env.PRAXIS_E2E_REAL_AGENT === "1"
  ? await resolveLocalRealAgent()
  : null;
await ensureLocalInterfaceAuthorization(realAgentId);
const employeeCheckAction = await createNoopAction(`Praxis E2E employee check ${suffix}`);
const hrReviewAction = await createNoopAction(`Praxis E2E HR review ${suffix}`);
const employeeReworkAction = await createNoopAction(`Praxis E2E employee rework ${suffix}`);
const triggerAction = await createNoopAction(`Praxis E2E trigger sync ${suffix}`);
const triggerConfirmAction = await createNoopAction(`Praxis E2E trigger confirm ${suffix}`);
const agentAction = await createNoopAction(`Praxis E2E Agent output ${suffix}`);
const agentConfirmAction = await createNoopAction(`Praxis E2E Agent confirm ${suffix}`);

const hrDefinition: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: "workflow:univ-local-hr",
  version: 1,
  startNode: "employee-check",
  nodes: [
    task(
      "employee-check",
      "员工核对本人信息",
      employeeCheckAction,
      "human",
      "STAFF",
      actor(
        { kind: "items", source: "items" },
        { kind: "itemOwner" },
      ),
    ),
    task(
      "hr-review",
      "HR 逐项验收",
      hrReviewAction,
      "human",
      "HR_SPECIALIST",
      actor(
        { kind: "outcomes", sourceNode: "employee-check", selection: "all" },
        { kind: "role", roleCode: "HR_SPECIALIST" },
      ),
    ),
    task(
      "employee-rework",
      "员工修改被退回信息",
      employeeReworkAction,
      "human",
      "STAFF",
      actor(
        { kind: "outcomes", sourceNode: "hr-review", selection: "rejected" },
        { kind: "outcomeOwner" },
      ),
    ),
  ],
  transitions: [
    { from: "employee-check", to: "hr-review", outcome: "completed", priority: 0, isDefault: true },
    { from: "hr-review", to: "employee-rework", outcome: "rejected", priority: 0, isDefault: false },
  ],
};
const hrWorkflowId = await createAndActivateWorkflow(
  `Praxis E2E 员工信息核对 ${suffix}`,
  hrDefinition,
);

let hrRun = await praxis<{
  id: string;
  status: string;
  workItems: Array<{
    id: string;
    nodeId: string;
    actor: string | null;
    status: string;
  }>;
}>("/runs", {
  workflowId: hrWorkflowId,
  requester: "hr01",
  variables: { campaign: `praxis-e2e-${suffix}` },
  items: [
    { id: "staff01", owner: "staff01", employeeId: "staff01" },
    { id: "staff06", owner: "staff06", employeeId: "staff06" },
  ],
}, "hr01");

for (const item of hrRun.workItems.filter((candidate) => candidate.nodeId === "employee-check")) {
  hrRun = await praxis(`/runs/${hrRun.id}/work-items/${item.id}/decide`, {
    decider: item.actor,
    verdict: "approve",
    comment: "信息无误",
  }, item.actor!);
}
hrRun = await praxisGet(`/runs/${hrRun.id}`, "hr01");
const reviews = hrRun.workItems.filter((candidate) => candidate.nodeId === "hr-review");
if (reviews.length < 2) {
  throw new Error(
    `Expected two HR review items, got ${reviews.length}; run=${hrRun.id} status=${hrRun.status} ` +
      `items=${JSON.stringify(hrRun.workItems)}`,
  );
}
hrRun = await praxis(`/runs/${hrRun.id}/work-items/${reviews[0]!.id}/decide`, {
  decider: "hr01",
  verdict: "approve",
}, "hr01");
hrRun = await praxis(`/runs/${hrRun.id}/work-items/${reviews[1]!.id}/decide`, {
  decider: "hr01",
  verdict: "reject",
  comment: "请补充联系电话",
}, "hr01");
const rework = hrRun.workItems.find((candidate) => candidate.nodeId === "employee-rework");
if (!rework?.actor) throw new Error("Rejected employee did not receive a rework work item");
hrRun = await praxis(`/runs/${hrRun.id}/work-items/${rework.id}/decide`, {
  decider: rework.actor,
  verdict: "approve",
  comment: "已补充",
}, rework.actor);
if (hrRun.status !== "completed") throw new Error(`HR workflow ended ${hrRun.status}`);

const triggerDefinition: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: "workflow:univ-local-trigger",
  version: 1,
  startNode: "scheduled-sync",
  nodes: [
    {
      ...task(
        "scheduled-sync",
        "Trigger 同步",
        triggerAction,
        "service",
        "HR_SPECIALIST",
        null,
      ),
      executionIdentity: "triggerExecutor",
      completionPolicy: "singleImmediate",
    },
    task(
      "hr-confirm",
      "HR 确认同步结果",
      triggerConfirmAction,
      "human",
      "HR_SPECIALIST",
      actor(
        { kind: "none" },
        { kind: "role", roleCode: "HR_SPECIALIST" },
      ),
    ),
  ],
  transitions: [
    { from: "scheduled-sync", to: "hr-confirm", outcome: "completed", priority: 0, isDefault: true },
  ],
};
const triggerWorkflowId = await createAndActivateWorkflow(
  `Praxis E2E Trigger ${suffix}`,
  triggerDefinition,
);
let triggerRun = await praxis<{
  id: string;
  status: string;
  workItems: Array<{
    id: string;
    nodeId: string;
    actor: string | null;
  }>;
}>("/runs", {
  workflowId: triggerWorkflowId,
  requester: "hr01",
  triggerRef: "trigger:praxis-e2e",
  triggerKey: `trigger:praxis-e2e:${suffix}`,
}, "hr01");
const confirm = triggerRun.workItems.find((candidate) => candidate.nodeId === "hr-confirm");
if (!confirm?.actor) throw new Error("Trigger workflow did not create the HR confirmation item");
triggerRun = await praxis(`/runs/${triggerRun.id}/work-items/${confirm.id}/decide`, {
  decider: confirm.actor,
  verdict: "approve",
}, confirm.actor);
if (triggerRun.status !== "completed") throw new Error(`Trigger workflow ended ${triggerRun.status}`);

const eventWorkflowDefinition: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: "workflow:univ-local-event",
  version: 1,
  startNode: "event-sync",
  nodes: [
    {
      ...task(
        "event-sync",
        "事件同步",
        triggerAction,
        "service",
        "admin",
        null,
      ),
      executionIdentity: "triggerExecutor",
      completionPolicy: "singleImmediate",
    },
    task(
      "event-confirm",
      "管理员确认事件结果",
      triggerConfirmAction,
      "human",
      "admin",
      actor(
        { kind: "none" },
        { kind: "principal", id: "univadmin" },
      ),
    ),
  ],
  transitions: [
    { from: "event-sync", to: "event-confirm", outcome: "completed", priority: 0, isDefault: true },
  ],
};
const eventWorkflowId = await createAndActivateWorkflow(
  `Praxis E2E Event Workflow ${suffix}`,
  eventWorkflowDefinition,
);

const timerConfirmAction = await createNoopAction(`Praxis E2E timer confirm ${suffix}`);
const timerWorkflowDefinition: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: "workflow:univ-local-timer",
  version: 1,
  startNode: "timer-wait",
  nodes: [
    {
      ...task("timer-wait", "等待一秒", timerConfirmAction, "service", "HR_SPECIALIST", null),
      capability: "wait:timer",
      executionIdentity: "requester",
      wait: { durationSeconds: 1 },
    },
    task(
      "timer-confirm",
      "计时结束确认",
      timerConfirmAction,
      "human",
      "HR_SPECIALIST",
      actor(
        { kind: "none" },
        { kind: "role", roleCode: "HR_SPECIALIST" },
      ),
    ),
  ],
  transitions: [
    { from: "timer-wait", to: "timer-confirm", outcome: "completed", priority: 0, isDefault: true },
  ],
};
const timerWorkflowId = await createAndActivateWorkflow(
  `Praxis E2E Timer Workflow ${suffix}`,
  timerWorkflowDefinition,
);
let timerRun = await praxis<{
  id: string;
  status: string;
  workItems: Array<{ id: string; nodeId: string; actor: string | null }>;
}>("/runs", {
  workflowId: timerWorkflowId,
  requester: "hr01",
  inputs: {},
}, "hr01");
if (timerRun.workItems.some((item) => item.nodeId === "timer-confirm"))
  throw new Error("Timer workflow skipped its wait");
const timerDeadline = Date.now() + 15_000;
while (Date.now() < timerDeadline) {
  timerRun = await praxisGet<typeof timerRun>(`/runs/${timerRun.id}`, "hr01");
  const confirm = timerRun.workItems.find((item) => item.nodeId === "timer-confirm" && item.actor);
  if (confirm?.actor) {
    timerRun = await praxis(`/runs/${timerRun.id}/work-items/${confirm.id}/decide`, {
      decider: confirm.actor,
      verdict: "approve",
    }, confirm.actor);
    break;
  }
  if (timerRun.status === "failed") {
    throw new Error(`Timer workflow failed before confirmation: ${JSON.stringify(timerRun)}`);
  }
  await new Promise((resolve) => setTimeout(resolve, 500));
}
const timerCompletionDeadline = Date.now() + 10_000;
while (timerRun.status === "waiting" && Date.now() < timerCompletionDeadline) {
  await new Promise((resolve) => setTimeout(resolve, 250));
  timerRun = await praxisGet<typeof timerRun>(`/runs/${timerRun.id}`, "hr01");
}
if (timerRun.status !== "completed") {
  console.error(JSON.stringify(timerRun, null, 2));
  throw new Error(`Timer workflow ended ${timerRun.status}`);
}

async function createEventTrigger(mode: "queue" | "httpService", eventSuffix: string) {
  const eventId = crypto.randomUUID();
  const wrapper = await javaPostRaw<{ id: string }>("/platform/triggers", {
    title: `Praxis E2E ${mode} ${eventSuffix}`,
    description: "Local queue/httpService event trigger integration fixture.",
    content: {
      source: {
        kind: "event",
        ingress: mode === "queue"
          ? {
              kind: "rabbitmq",
              host: "127.0.0.1",
              port: 5672,
              vhost: "/",
              username: "ontomato",
              password: "ontomato",
              queue: `praxis-e2e-${eventSuffix}`,
              declareQueue: true,
              eventTypes: ["employee.review.requested"],
            }
          : { kind: "http", eventTypes: ["employee.review.requested"] },
        ...(mode === "queue" ? { orderingKey: "/employeeId", maxConcurrency: 2 } : {}),
      },
      activation: {
        kind: "workflow",
        id: eventWorkflowId,
        inputs: {},
        variables: { source: mode },
      },
    },
    frequency: { kind: "event" },
    notifyEmail: null,
  }, "univadmin", { "Idempotency-Key": crypto.randomUUID() });
  const eventBody = {
    specversion: "1.0",
    id: eventId,
    source: `local-${mode}`,
    type: "employee.review.requested",
    datacontenttype: "application/json",
    data: { eventId, source: mode, employeeId: "staff01" },
  };
  await javaPostRaw(`/platform/triggers/${wrapper.id}/events`, eventBody, "univadmin", {
    "Idempotency-Key": eventId,
  });
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    const summaries = await praxisGet<Array<{ id: string; templateRef: string }>>("/runs?limit=100", "hr01");
    for (const summary of summaries.filter(
      (candidate) => candidate.templateRef === `workflow:${eventWorkflowId}`,
    )) {
      const candidate = await praxisGet<{
        id: string;
        status: string;
        runtimeInputs: { variables?: { event?: { id?: string } } };
        workItems: Array<{ id: string; nodeId: string; actor: string | null }>;
      }>(`/runs/${summary.id}`, "hr01");
      if (candidate.runtimeInputs.variables?.event?.id !== eventId) continue;
      const confirm = candidate.workItems.find((item) => item.nodeId === "event-confirm");
      if (!confirm?.actor) {
        if (candidate.status === "failed") {
          throw new Error(`${mode} event run failed before confirmation`);
        }
        continue;
      }
      return praxis(`/runs/${candidate.id}/work-items/${confirm.id}/decide`, {
        decider: confirm.actor,
        verdict: "approve",
      }, confirm.actor);
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`${mode} event did not start a Praxis workflow run`);
}

async function createQueueSemanticsTrigger(label: string, maxConcurrency: number) {
  return await javaPostRaw<{ id: string }>("/platform/triggers", {
    title: `Praxis E2E queue semantics ${label}`,
    description: "Queue ordering and concurrency integration fixture.",
    content: {
      source: {
        kind: "event",
        ingress: {
          kind: "rabbitmq",
          host: "127.0.0.1",
          port: 5672,
          vhost: "/",
          username: "ontomato",
          password: "ontomato",
          queue: `praxis-e2e-semantics-${label}`,
          declareQueue: true,
          eventTypes: ["employee.review.requested"],
        },
        orderingKey: "/employeeId",
        maxConcurrency,
      },
      activation: {
        kind: "workflow",
        id: eventWorkflowId,
        inputs: {},
        variables: { source: "queue-semantics" },
      },
    },
    frequency: { kind: "event" },
    notifyEmail: null,
  }, "univadmin", { "Idempotency-Key": crypto.randomUUID() });
}

async function sendQueueEvent(
  triggerId: string,
  employeeId: string,
  eventType = "employee.review.requested",
) {
  const eventId = crypto.randomUUID();
  await javaPostRaw(`/platform/triggers/${triggerId}/events`, {
    specversion: "1.0",
    id: eventId,
    source: "queue-semantics",
    type: eventType,
    datacontenttype: "application/json",
    data: { eventId, employeeId, source: "queue-semantics" },
  }, "univadmin", {
    "Idempotency-Key": eventId,
  });
  return eventId;
}

async function findEventRun(eventId: string) {
  const summaries = await praxisGet<Array<{ id: string }>>("/runs?limit=100", "hr01");
  for (const summary of summaries) {
    const candidate = await praxisGet<{
      id: string;
      status: string;
      runtimeInputs: { variables?: { event?: { id?: string } } };
      workItems: Array<{ id: string; nodeId: string; actor: string | null }>;
    }>(`/runs/${summary.id}`, "hr01");
    if (candidate.runtimeInputs.variables?.event?.id === eventId) return candidate;
  }
  return null;
}

async function waitForEventRun(eventId: string, timeoutMs = 45_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const candidate = await findEventRun(eventId);
    if (candidate?.workItems.some((item) => item.nodeId === "event-confirm" && item.actor)) return candidate;
    if (candidate?.status === "failed") throw new Error(`Queue event run ${eventId} failed`);
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`Queue event ${eventId} did not start within ${timeoutMs}ms`);
}

async function requireEventAbsent(eventId: string, withinMs = 4_000) {
  const deadline = Date.now() + withinMs;
  while (Date.now() < deadline) {
    if (await findEventRun(eventId)) throw new Error(`Queue event ${eventId} bypassed ordering/concurrency`);
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
}

async function approveEventRun(run: Awaited<ReturnType<typeof waitForEventRun>>) {
  const confirm = run.workItems.find((item) => item.nodeId === "event-confirm" && item.actor);
  if (!confirm?.actor) throw new Error("Queue event confirmation work item is missing");
  await praxis(`/runs/${run.id}/work-items/${confirm.id}/decide`, {
    decider: confirm.actor,
    verdict: "approve",
  }, confirm.actor);
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    const current = await praxisGet<{ status: string }>(`/runs/${run.id}`, "hr01");
    if (current.status === "completed") return;
    if (current.status === "failed" || current.status === "cancelled")
      throw new Error(`Queue event run ended ${current.status}`);
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error("Queue event run did not complete after approval");
}

async function waitForAgentMailboxItem(eventId: string) {
  const client = new pg.Client({ connectionString: process.env.DATABASE_URL });
  await client.connect();
  try {
    const schema = `ledger_${domainId!.replace(/[^A-Za-z0-9_]/g, "_")}`;
    const deadline = Date.now() + 30_000;
    while (Date.now() < deadline) {
      const found = await client.query<{
        id: string;
        agent_id: string;
        source_kind: string;
        source_ref: string | null;
        status: string;
      }>(
        `SELECT id::text,agent_id,source_kind,source_ref,status
           FROM "${schema.replaceAll("\"", "\"\"")}"."_agent_mailbox_item"
          WHERE idempotency_key=$1`,
        [eventId],
      );
      if (found.rows[0]) return found.rows[0];
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  } finally {
    await client.end();
  }
  throw new Error(`AgentMailbox item for event ${eventId} was not created`);
}

async function waitForTriggerRunStatus(
  triggerId: string,
  runId: string,
  status: string,
  timeoutMs = 20_000,
) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const run = await javaGetRaw<{ status: string }>(
      `/platform/triggers/${triggerId}/runs/${runId}`,
    );
    if (run.status === status) return run;
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`Trigger run ${runId} did not reach ${status}`);
}

async function cancelTriggerRun(triggerId: string, runId: string, reason: string) {
  for (let attempt = 0; attempt < 10; attempt++) {
    try {
      await javaPostRaw(`/platform/triggers/${triggerId}/runs/${runId}/cancel`, {
        reason,
      }, "univadmin");
      return;
    } catch (error) {
      if (!(error instanceof Error) || !error.message.includes("RUN_HANDLE_PENDING")) throw error;
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  }
  throw new Error(`Trigger run ${runId} handle did not become cancellable`);
}

const queueEventRun = await createEventTrigger("queue", suffix);
const httpEventRun = await createEventTrigger("httpService", suffix);
if (queueEventRun.status !== "completed" || httpEventRun.status !== "completed") {
  throw new Error("Queue or HTTP-service event workflow did not complete");
}

const orderedQueue = await createQueueSemanticsTrigger("ordered", 2);
const orderedFirst = await sendQueueEvent(orderedQueue.id, "staff01");
const orderedSecond = await sendQueueEvent(orderedQueue.id, "staff01");
const orderedFirstRun = await waitForEventRun(orderedFirst);
await requireEventAbsent(orderedSecond);
await approveEventRun(orderedFirstRun);
await approveEventRun(await waitForEventRun(orderedSecond));

const boundedQueue = await createQueueSemanticsTrigger("bounded", 1);
const boundedFirst = await sendQueueEvent(boundedQueue.id, "staff01");
const boundedSecond = await sendQueueEvent(boundedQueue.id, "staff02");
const boundedFirstRun = await waitForEventRun(boundedFirst);
await requireEventAbsent(boundedSecond);
await approveEventRun(boundedFirstRun);
await approveEventRun(await waitForEventRun(boundedSecond));

const cancellableQueue = await createQueueSemanticsTrigger("cancel", 1);
const cancelledEvent = await sendQueueEvent(cancellableQueue.id, "staff04");
const cancellableRun = await waitForEventRun(cancelledEvent);
await cancelTriggerRun(cancellableQueue.id, cancelledEvent, "E2E cancellation");
await waitForTriggerRunStatus(cancellableQueue.id, cancelledEvent, "cancelled");
const cancelledPraxisRun = await praxisGet<{ status: string }>(
  `/runs/${cancellableRun.id}`,
  "hr01",
);
if (cancelledPraxisRun.status !== "cancelled")
  throw new Error(`Cancelled Trigger left Workflow Run ${cancelledPraxisRun.status}`);
const retriedEvent = crypto.randomUUID();
await javaPostRaw(`/platform/triggers/${cancellableQueue.id}/runs/${cancelledEvent}/retry`, {},
  "univadmin", { "Idempotency-Key": retriedEvent });
await waitForTriggerRunStatus(cancellableQueue.id, retriedEvent, "running");
await cancelTriggerRun(cancellableQueue.id, retriedEvent, "E2E retry cleanup");
await waitForTriggerRunStatus(cancellableQueue.id, retriedEvent, "cancelled");

const mailboxTrigger = await javaPostRaw<{ id: string }>("/platform/triggers", {
  title: "Praxis E2E agent mailbox activation",
  description: "Backend activation and cancellation fixture.",
  content: {
    source: {
      kind: "event",
      ingress: {
        kind: "rabbitmq",
        host: "127.0.0.1",
        port: 5672,
        vhost: "/",
        username: "ontomato",
        password: "ontomato",
        queue: "praxis-e2e-agent-mailbox",
        declareQueue: true,
        eventTypes: ["agent.signal"],
      },
      orderingKey: "/employeeId",
      maxConcurrency: 1,
    },
    activation: {
      kind: "agentMailbox",
      id: "praxis-e2e-missing-agent",
      instruction: "Prepare the employee review.",
      outputMode: "text",
      timeoutMs: 5_000,
      input: { purpose: "backend-activation-test" },
    },
  },
  frequency: { kind: "event" },
  notifyEmail: null,
}, "univadmin", { "Idempotency-Key": crypto.randomUUID() });
const mailboxEventId = await sendQueueEvent(mailboxTrigger.id, "staff03", "agent.signal");
const mailboxItem = await waitForAgentMailboxItem(mailboxEventId);
if (
  mailboxItem.agent_id !== "praxis-e2e-missing-agent"
  || mailboxItem.source_kind !== "rabbitmq"
  || mailboxItem.source_ref !== mailboxTrigger.id
) {
  throw new Error("AgentMailbox Trigger did not preserve its activation metadata");
}
let expectedMailboxStatus = "cancelled";
try {
  await praxis(`/agent-mailbox/items/${mailboxItem.id}/cancel`, {
    reason: "E2E cleanup",
  }, "univadmin");
} catch {
  const current = await praxisGet<{ status: string }>(
    `/agent-mailbox/items/${mailboxItem.id}`,
    "univadmin",
  );
  if (!["failed", "cancelled"].includes(current.status)) throw new Error(
    `AgentMailbox item could not be cancelled or failed cleanly: ${current.status}`,
  );
  expectedMailboxStatus = current.status;
}
await waitForTriggerRunStatus(
  mailboxTrigger.id,
  mailboxEventId,
  expectedMailboxStatus === "cancelled" ? "cancelled" : "failed",
);

let agentWorkflowId: string | null = null;
let agentRunId: string | null = null;
if (process.env.PRAXIS_E2E_REAL_AGENT === "1") {
const agentWorkflowDefinition: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: "workflow:univ-local-agent",
  version: 1,
  startNode: "agent-report",
  nodes: [
    {
      ...task(
        "agent-report",
        "Agent 处理待办",
        agentAction,
        "agent",
        "HR_SPECIALIST",
        null,
      ),
      agent: {
        id: realAgentId!,
        instruction:
          "Inspect variables.event and return exactly one JSON object: {\"acknowledged\":true}. " +
          "Do not call write tools.",
        outputMode: "json",
        timeoutMs: 180000,
      },
      executionIdentity: { kind: "principal", id: "univadmin" },
      invocationMode: "automatic",
      completionPolicy: "singleImmediate",
    },
    task(
      "hr-agent-confirm",
      "HR 确认 Agent 结果",
      agentConfirmAction,
      "human",
      "HR_SPECIALIST",
      actor(
        { kind: "none" },
        { kind: "role", roleCode: "HR_SPECIALIST" },
      ),
    ),
  ],
  transitions: [
    { from: "agent-report", to: "hr-agent-confirm", outcome: "completed", priority: 0, isDefault: true },
  ],
};
agentWorkflowId = await createAndActivateWorkflow(
  `Praxis E2E Agent ${suffix}`,
  agentWorkflowDefinition,
);
let agentRun = await praxis<{
  id: string;
  status: string;
  workItems: Array<{
    id: string;
    nodeId: string;
    actor: string | null;
    status: string;
  }>;
}>("/runs", {
  workflowId: agentWorkflowId,
  requester: "hr01",
  triggerRef: "trigger:praxis-agent-e2e",
  triggerKey: `trigger:praxis-agent-e2e:${suffix}`,
  variables: {
    event: {
      specversion: "1.0",
      id: crypto.randomUUID(),
      source: "local-agent-signal",
      type: "agent.signal",
      datacontenttype: "application/json",
      data: { employeeId: "staff01" },
    },
  },
}, "hr01");
const deadline = Date.now() + 180_000;
while (Date.now() < deadline) {
  agentRun = await praxisGet(`/runs/${agentRun.id}`, "hr01");
  const confirm = agentRun.workItems.find((item) => item.nodeId === "hr-agent-confirm");
  if (confirm?.actor) {
    agentRun = await praxis(`/runs/${agentRun.id}/work-items/${confirm.id}/decide`, {
      decider: confirm.actor,
      verdict: "approve",
    }, confirm.actor);
    break;
  }
  if (agentRun.status === "failed") throw new Error("Agent workflow failed before HR confirmation");
  await new Promise((resolve) => setTimeout(resolve, 1_000));
}
if (agentRun.status !== "completed") throw new Error(`Agent workflow ended ${agentRun.status}`);
agentRunId = agentRun.id;
}

await cleanupFixtures();

console.log(JSON.stringify({
  ok: true,
  domainId,
  hrWorkflowId,
  hrRunId: hrRun.id,
  triggerWorkflowId,
  triggerRunId: triggerRun.id,
  timerWorkflowId,
  timerRunId: timerRun.id,
  agentWorkflowId,
  agentRunId,
  createdActions: [
    employeeCheckAction,
    hrReviewAction,
    employeeReworkAction,
    triggerAction,
    triggerConfirmAction,
    agentAction,
    agentConfirmAction,
  ],
}, null, 2));
} catch (error) {
  await cleanupFixtures().catch((cleanupError) => {
    console.error("E2E fixture cleanup failed", cleanupError);
  });
  throw error;
}

async function cleanupFixtures(): Promise<void> {
  const connectionString = process.env.WORKFLOW_DATABASE_URL
    ?? `postgresql://${process.env.POSTGRE_USER_NAME}:${encodeURIComponent(process.env.POSTGRE_PASSWORD ?? "")}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;
  const client = new pg.Client({ connectionString });
  const ledgerClient = new pg.Client({
    connectionString: process.env.DATABASE_URL,
  });
  await client.connect();
  await ledgerClient.connect();
  try {
    await client.query("BEGIN");
    const workflows = await client.query<{ id: string }>(
      "SELECT id FROM workflow WHERE domain_id = $1 AND name LIKE 'Praxis E2E %'",
      [domainId],
    );
    const ids = workflows.rows.map((row) => row.id);
    const schema = `ledger_${domainId!.replace(/[^A-Za-z0-9_]/g, "_")}`;
    if (ids.length > 0) {
      const quoted = `"${schema.replaceAll("\"", "\"\"")}"`;
      await ledgerClient.query(
        `DELETE FROM ${quoted}."_workflow_run" WHERE template_ref = ANY($1::text[])`,
        [ids.map((id) => `workflow:${id}`)],
      );
    }
    if (ids.length > 0) {
      await client.query("DELETE FROM workflow_version WHERE workflow_id = ANY($1::text[])", [ids]);
      await client.query("DELETE FROM workflow_event WHERE workflow_id = ANY($1::text[])", [ids]);
      await client.query("DELETE FROM workflow WHERE id = ANY($1::text[])", [ids]);
    }
    const triggers = await client.query<{ id: string }>(
      "SELECT id FROM trigger_def WHERE domain_id = $1 AND title LIKE 'Praxis E2E %'",
      [domainId],
    );
    const triggerIds = triggers.rows.map((row) => row.id);
    if (triggerIds.length > 0) {
      await client.query("DELETE FROM trigger_run WHERE task_id = ANY($1::text[])", [triggerIds]);
      await client.query("DELETE FROM trigger_def WHERE id = ANY($1::text[])", [triggerIds]);
    }
    await client.query("DELETE FROM action WHERE id LIKE 'praxis_e2e_%'");
    await client.query("DELETE FROM function WHERE id LIKE 'fun_praxis_e2e_%'");
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
    await ledgerClient.end();
  }
}

async function resolveLocalRealAgent(): Promise<string> {
  const connectionString = process.env.DATABASE_URL
    ?? `postgresql://${process.env.POSTGRE_USER_NAME}:${encodeURIComponent(process.env.POSTGRE_PASSWORD ?? "")}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/data_agent`;
  const client = new pg.Client({ connectionString });
  await client.connect();
  try {
    const configured = process.env.PRAXIS_E2E_AGENT_ID?.trim() || null;
    const result = await client.query<{ id: string; name: string }>(
      `SELECT a.id, a.name
         FROM public.assistant_agents a
         JOIN agent_runtime.model_settings settings
           ON settings.domain_id = a.domain_id
        WHERE a.domain_id = $1
          AND a.enabled
          AND ($2::text IS NULL OR a.id::text = $2)
          AND settings.settings->'models'
              ? COALESCE(a.model_selection->>'modelId', settings.settings->>'defaultModel')
        ORDER BY (a.skills @> '[{"name":"ontomato-process-operator"}]'::jsonb) DESC,
                 a.sort_order, a.name
        LIMIT 1`,
      [domainId, configured],
    );
    const agent = result.rows[0];
    if (!agent) {
      throw new Error(
        configured
          ? `PRAXIS_E2E_AGENT_ID ${configured} is not enabled or has no configured chat model`
          : "No enabled univ_local Agent has a configured chat model",
      );
    }
    return agent.id;
  } finally {
    await client.end();
  }
}

async function ensureLocalInterfaceAuthorization(agentId: string | null): Promise<void> {
  const connectionString = process.env.WORKFLOW_DATABASE_URL
    ?? `postgresql://${process.env.POSTGRE_USER_NAME}:${encodeURIComponent(process.env.POSTGRE_PASSWORD ?? "")}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;
  const client = new pg.Client({ connectionString });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query(
      `UPDATE sys_post p SET post_type = 3
        WHERE p.id IN (
          SELECT rp.post_id FROM sys_role_post_rlt rp
          JOIN sys_role r ON r.id = rp.role_id
          WHERE r.role_type = 2
        )`,
    );
    await client.query(
      `UPDATE sys_role_post_rlt rp SET post_type = 3
         FROM sys_role r
        WHERE r.id = rp.role_id AND r.role_type = 2`,
    );
    const admin = await client.query<{ role_id: string; management_policy_id: string }>(
      `SELECT r.id AS role_id, p.id AS management_policy_id
         FROM sys_role r
         JOIN sys_role_post_rlt rp ON rp.role_id = r.id AND rp.post_type = 1
         JOIN sys_post p ON p.id = rp.post_id AND p.post_type = 1
        WHERE r.domain_id = $1 AND r.role_name = 'admin'
        LIMIT 1`,
      [domainId],
    );
    const role = admin.rows[0];
    if (!role) throw new Error("Local univ_local admin role was not found");
    await client.query(
      `INSERT INTO sys_post
         (id,post_name,post_type,full_data,post_desc,sort,parent_id,create_time,modify_time,domain_id)
       VALUES ('praxis_e2e_admin_object_policy','Praxis E2E admin object policy',3,0,
               'Local integration fixture',0,NULL,now(),now(),$1)
       ON CONFLICT (id) DO NOTHING`,
      [domainId],
    );
    await client.query(
      `INSERT INTO sys_role_post_rlt
         (id,role_id,post_id,post_type,create_time,modify_time)
       VALUES ('praxis_e2e_admin_object_link',$1,'praxis_e2e_admin_object_policy',3,now(),now())
       ON CONFLICT (id) DO NOTHING`,
      [role.role_id],
    );
    await client.query(
      `INSERT INTO object_policy_grant (domain_id,policy_id,target_kind,target_key,verb,scope)
       VALUES ($1,'praxis_e2e_admin_object_policy','WORKFLOW','','CREATE','null'::jsonb),
              ($1,'praxis_e2e_admin_object_policy','TRIGGER','','CREATE','null'::jsonb),
              ($1,'praxis_e2e_admin_object_policy','APPLICATION','ontology','ENTER','null'::jsonb),
              ($1,'praxis_e2e_admin_object_policy','APPLICATION','ontology','USE','null'::jsonb),
              ($1,'praxis_e2e_admin_object_policy','ENTRY','ontology/ontology-workflows','ENTER','null'::jsonb),
              ($1,'praxis_e2e_admin_object_policy','ENTRY','ontology/ontology-triggers','ENTER','null'::jsonb)
       ON CONFLICT DO NOTHING`,
      [domainId],
    );
    if (agentId) {
      await client.query(
        `INSERT INTO object_policy_grant (domain_id,policy_id,target_kind,target_key,verb,scope)
         VALUES ($1,'praxis_e2e_admin_object_policy','AGENT',$2,'USE','null'::jsonb)
         ON CONFLICT DO NOTHING`,
        [domainId, agentId],
      );
    }
    await client.query(
      `INSERT INTO management_policy_group (domain_id,policy_id,group_id,access)
       VALUES ($1,$2,'workflow','CHANGE')
       ON CONFLICT (domain_id,policy_id,group_id) DO UPDATE SET access = EXCLUDED.access`,
      [domainId, role.management_policy_id],
    );
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}
