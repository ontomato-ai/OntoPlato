import crypto from "node:crypto";
import "dotenv/config";
import assert from "node:assert/strict";
import pg from "pg";
import {
  ACTION_IDS,
  BUSINESS_CLASSES,
  BUSINESS_OBJECTS,
  PRAXIS_USERS,
  WORKFLOW_IDS,
} from "./seed-local-business-workflows.js";

type TestCredential = { loginCode: string; password: string };
type Run = {
  id: string;
  status: string;
  error?: string | null;
  nodes?: Array<{ nodeId: string; status: string; error?: string | null }>;
  workItems: Array<{
    id: string;
    nodeId: string;
    actor: string | null;
    status: string;
    attempt: number;
  }>;
};

const domainId = process.env.ONTOMATO_DOMAIN_ID;
if (!domainId) throw new Error("ONTOMATO_DOMAIN_ID is required");
const javaBase = (process.env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
const praxisBase = `http://${process.env.ONTOPRAXIS_HOST ?? "127.0.0.1"}:${process.env.PORT ?? "18600"}`;
const businessUrl = process.env.BUSINESS_DATABASE_URL
  ?? "postgresql://data_agent:data_agent@127.0.0.1:5432/business";
const requestLanguage = process.env.ONTOMATO_LANGUAGE ?? "zh-CN";
const testCredentials = JSON.parse(
  process.env.ONTOMATO_PRINCIPAL_CREDENTIALS
    ?? process.env.E2E_PRINCIPAL_CREDENTIALS
    ?? "{}",
) as Record<string, TestCredential>;
const adminLoginCode = process.env.ONTOMATO_LOGIN_CODE ?? "univadmin";

function requireAdminCredential(): TestCredential {
  const credential = testCredentials[adminLoginCode]
    ?? Object.values(testCredentials).find((item) => item.loginCode === adminLoginCode);
  if (!credential?.password) {
    throw new Error(`No local test credential for ${adminLoginCode}`);
  }
  return credential;
}
const tokens = new Map<string, string>();

async function login(loginCode: string): Promise<string> {
  const cached = tokens.get(loginCode);
  if (cached) return cached;
  const adminCredential = requireAdminCredential();
  const configured = testCredentials[loginCode]
    ?? Object.values(testCredentials).find((item) => item.loginCode === loginCode);
  const credential = configured ?? { ...adminCredential, loginCode };
  const keyResponse = await fetch(`${javaBase}/api/auth/publicKey`);
  const keyBody = await keyResponse.json() as { success?: boolean; data?: { publicKey?: string }; message?: string };
  const raw = keyBody.data?.publicKey?.trim();
  if (!keyResponse.ok || keyBody.success !== true || !raw) throw new Error(keyBody.message ?? "public key unavailable");
  const publicKey = raw.includes("BEGIN PUBLIC KEY") ? raw : `-----BEGIN PUBLIC KEY-----\n${raw}\n-----END PUBLIC KEY-----`;
  const encrypt = (value: string) => crypto.publicEncrypt(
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
  const body = await response.json() as { success?: boolean; data?: { tk?: string } | string; message?: string };
  const token = typeof body.data === "object" && body.data ? body.data.tk : undefined;
  if (!response.ok || body.success !== true || !token) throw new Error(body.message ?? `login failed: ${loginCode}`);
  tokens.set(loginCode, token);
  return token;
}

async function praxis<T>(method: "GET" | "POST", path: string, loginCode: string, body?: unknown): Promise<T> {
  const response = await fetch(`${praxisBase}${path}`, {
    method,
    headers: {
      authorization: `Bearer ${await login(loginCode)}`,
      "x-ontomato-domain-id": domainId!,
      "Accept-Language": requestLanguage,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const parsed = await response.json() as T & { error?: string };
  if (!response.ok) throw new Error(`${method} ${path}: ${parsed.error ?? response.status}`);
  return parsed;
}

function openItem(run: Run, nodeId: string): Run["workItems"][number] {
  const item = run.workItems.find((candidate) =>
    candidate.nodeId === nodeId
    && !["completed", "rejected", "failed", "cancelled"].includes(candidate.status));
  if (!item) throw new Error(`No open work item ${nodeId} in run ${run.id}: ${JSON.stringify(run.workItems)}`);
  return item;
}

async function decide(
  run: Run,
  nodeId: string,
  user: { loginCode: string },
  verdict: "approve" | "reject",
  comment = "",
): Promise<Run> {
  const item = openItem(run, nodeId);
  assert.equal(item.actor, user.loginCode, `${nodeId} actor`);
  return praxis<Run>("POST", `/runs/${run.id}/work-items/${item.id}/decide`, user.loginCode, {
    decider: user.loginCode,
    verdict,
    comment,
  });
}

async function startRun(input: Record<string, unknown>, requester: string): Promise<Run> {
  return praxis<Run>("POST", "/runs", requester, {
    ...input,
    requester,
  });
}

async function approveTaskHappy(taskId: string): Promise<Run> {
  let run = await startRun({
    workflowId: WORKFLOW_IDS.taskOrder,
    actsOn: [{ targetClass: BUSINESS_CLASSES.task, targetId: taskId }],
    inputs: {
      "clarify-estimate": {
        cost_estimate: 3200,
        planned_finish_at: "2026-12-15",
        communication_note: "需求已澄清",
      },
      "execute-task-order": {
        completion_note: "交付完成",
        artifact_url: "https://example.com/delivery",
      },
    },
  }, PRAXIS_USERS.requester.loginCode);
  assert.equal(openItem(run, "create-task-order").actor, PRAXIS_USERS.requester.loginCode);
  run = await decide(run, "create-task-order", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "clarify-estimate", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-approval", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "pm-approval", PRAXIS_USERS.pm, "approve");
  run = await decide(run, "requester-dept-approval", PRAXIS_USERS.requesterDept, "approve");
  run = await decide(run, "owner-dept-approval", PRAXIS_USERS.ownerDept, "approve");
  run = await decide(run, "start-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "execute-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-acceptance", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "pm-acceptance", PRAXIS_USERS.pm, "approve");
  return praxis<Run>("GET", `/runs/${run.id}`, PRAXIS_USERS.requester.loginCode);
}

async function runTaskApprovalRework(taskId: string): Promise<Run> {
  let run = await startRun({
    workflowId: WORKFLOW_IDS.taskOrder,
    actsOn: [{ targetClass: BUSINESS_CLASSES.task, targetId: taskId }],
    inputs: {
      "clarify-estimate": { cost_estimate: 2800, planned_finish_at: "2026-12-18" },
      "execute-task-order": { completion_note: "重办后完成", artifact_url: "https://example.com/reworked" },
    },
  }, PRAXIS_USERS.requester.loginCode);
  run = await decide(run, "create-task-order", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "clarify-estimate", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-approval", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "requester-dept-approval", PRAXIS_USERS.requesterDept, "approve");
  run = await decide(run, "owner-dept-approval", PRAXIS_USERS.ownerDept, "approve");
  run = await decide(run, "pm-approval", PRAXIS_USERS.pm, "reject", "成本评估依据不足");
  const reopened = openItem(run, "clarify-estimate");
  assert.equal(reopened.actor, PRAXIS_USERS.owner.loginCode);

  run = await decide(run, "clarify-estimate", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-approval", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "pm-approval", PRAXIS_USERS.pm, "approve");
  run = await decide(run, "requester-dept-approval", PRAXIS_USERS.requesterDept, "approve");
  run = await decide(run, "owner-dept-approval", PRAXIS_USERS.ownerDept, "approve");
  run = await decide(run, "start-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "execute-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-acceptance", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "pm-acceptance", PRAXIS_USERS.pm, "approve");
  return praxis<Run>("GET", `/runs/${run.id}`, PRAXIS_USERS.requester.loginCode);
}

async function runTaskAcceptanceRework(taskId: string): Promise<Run> {
  let run = await startRun({
    workflowId: WORKFLOW_IDS.taskOrder,
    actsOn: [{ targetClass: BUSINESS_CLASSES.task, targetId: taskId }],
    inputs: {
      "clarify-estimate": { cost_estimate: 4100, planned_finish_at: "2026-12-20" },
      "execute-task-order": { completion_note: "首轮交付", artifact_url: "https://example.com/v1" },
    },
  }, PRAXIS_USERS.requester.loginCode);
  run = await decide(run, "create-task-order", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "clarify-estimate", PRAXIS_USERS.owner, "approve");
  for (const [nodeId, user] of [
    ["requester-approval", PRAXIS_USERS.requester],
    ["pm-approval", PRAXIS_USERS.pm],
    ["requester-dept-approval", PRAXIS_USERS.requesterDept],
    ["owner-dept-approval", PRAXIS_USERS.ownerDept],
  ] as const) run = await decide(run, nodeId, user, "approve");
  run = await decide(run, "start-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "execute-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-acceptance", PRAXIS_USERS.requester, "reject", "资料地址无法访问");
  run = await decide(run, "execute-task-order", PRAXIS_USERS.owner, "approve");
  run = await decide(run, "requester-acceptance", PRAXIS_USERS.requester, "approve");
  run = await decide(run, "pm-acceptance", PRAXIS_USERS.pm, "approve");
  return praxis<Run>("GET", `/runs/${run.id}`, PRAXIS_USERS.requester.loginCode);
}

async function riskRun(riskId: string, learnedRisk: "low" | "high" | "other"): Promise<Run> {
  let run = await startRun({
    workflowId: WORKFLOW_IDS.riskRoute,
    actsOn: [{ targetClass: BUSINESS_CLASSES.risk, targetId: riskId }],
    inputs: {
      "risk-route": { risk_level: learnedRisk, review_note: `reviewed as ${learnedRisk}` },
    },
  }, PRAXIS_USERS.riskReviewer.loginCode);
  run = await decide(run, "risk-route", PRAXIS_USERS.riskReviewer, "approve");
  if (learnedRisk !== "low") {
    run = await decide(run, "manual-review", PRAXIS_USERS.riskManual, "approve", "人工复核通过");
  }
  return praxis<Run>("GET", `/runs/${run.id}`, PRAXIS_USERS.riskReviewer.loginCode);
}

async function businessRow<T extends Record<string, unknown>>(table: string, id: string): Promise<T> {
  const client = new pg.Client({ connectionString: businessUrl });
  await client.connect();
  try {
    const result = await client.query<T>(`SELECT * FROM univ_local."${table}" WHERE id=$1`, [id]);
    if (!result.rows[0]) throw new Error(`${table} ${id} not found`);
    return result.rows[0];
  } finally {
    await client.end();
  }
}

async function businessRows<T extends Record<string, unknown>>(
  table: string,
  field: string,
  value: string,
): Promise<T[]> {
  const client = new pg.Client({ connectionString: businessUrl });
  await client.connect();
  try {
    const result = await client.query<T>(
      `SELECT * FROM univ_local."${table}" WHERE "${field}"=$1`,
      [value],
    );
    return result.rows;
  } finally {
    await client.end();
  }
}

async function assertTaskCompleted(
  taskId: string,
  expected: {
    cost: number;
    rejectionStage: string;
    completionNote: string;
    artifactUrl: string;
  },
): Promise<void> {
  const fact = await businessRow<Record<string, unknown>>(BUSINESS_CLASSES.task, taskId);
  assert.equal(fact.status, "completed", `${taskId} fact status`);
  assert.equal(fact.current_stage, "completed", `${taskId} current stage`);
  assert.equal(fact.cost_estimate, expected.cost, `${taskId} cost estimate`);
  assert.equal(fact.rejection_stage, expected.rejectionStage, `${taskId} rejection stage`);
  assert.equal(fact.completion_note, expected.completionNote, `${taskId} completion note`);
  assert.equal(fact.artifact_url, expected.artifactUrl, `${taskId} artifact URL`);
  assert.equal(Number(fact.locked), 1, `${taskId} locked`);
  assert.ok(String(fact.actual_finish_at ?? ""), `${taskId} actual finish time`);

  const steps = await businessRows<Record<string, unknown>>(
    BUSINESS_CLASSES.taskStep,
    "task_id",
    taskId,
  );
  assert.equal(steps.length, 6, `${taskId} step count`);
  assert.ok(steps.every((step) => step.status === "approved"), `${taskId} step approvals`);
  assert.deepEqual(
    new Set(steps.map((step) => step.decider)),
    new Set([
      PRAXIS_USERS.requester.loginCode,
      PRAXIS_USERS.pm.loginCode,
      PRAXIS_USERS.requesterDept.loginCode,
      PRAXIS_USERS.ownerDept.loginCode,
    ]),
    `${taskId} step deciders`,
  );
}

const results: Array<Record<string, unknown>> = [];
for (const [riskId, level, expectedStatus, expectedLevel, expectedDecision] of [
  [BUSINESS_OBJECTS.riskLow, "low", "auto_approved", "low", "low risk auto approved"],
  [BUSINESS_OBJECTS.riskHigh, "high", "manual_approved", "high", "人工复核通过"],
  [BUSINESS_OBJECTS.riskDefault, "other", "manual_approved", "unknown", "人工复核通过"],
] as const) {
  const run = await riskRun(riskId, level);
  assert.equal(run.status, "completed", `risk ${level} run status: ${JSON.stringify(run)}`);
  const fact = await businessRow(BUSINESS_CLASSES.risk, riskId);
  assert.equal(fact.status, expectedStatus, `risk ${level} fact status`);
  assert.equal(fact.risk_level, expectedLevel, `risk ${level} fact risk level`);
  assert.equal(fact.review_note, `reviewed as ${level}`, `risk ${level} review note`);
  assert.equal(fact.decision_note, expectedDecision, `risk ${level} decision note`);
  results.push({ scenario: `risk-${level}`, runId: run.id, expectedStatus });
}

const happyRun = await approveTaskHappy(BUSINESS_OBJECTS.taskHappy);
assert.equal(happyRun.status, "completed", "happy task run status");
await assertTaskCompleted(BUSINESS_OBJECTS.taskHappy, {
  cost: 3200,
  rejectionStage: "",
  completionNote: "交付完成",
  artifactUrl: "https://example.com/delivery",
});
results.push({ scenario: "task-happy", runId: happyRun.id });

const approvalReworkRun = await runTaskApprovalRework(BUSINESS_OBJECTS.taskApprovalRework);
assert.equal(approvalReworkRun.status, "completed", "approval rework run status");
await assertTaskCompleted(BUSINESS_OBJECTS.taskApprovalRework, {
  cost: 2800,
  rejectionStage: "pm",
  completionNote: "重办后完成",
  artifactUrl: "https://example.com/reworked",
});
results.push({ scenario: "task-approval-rework", runId: approvalReworkRun.id });

const acceptanceReworkRun = await runTaskAcceptanceRework(BUSINESS_OBJECTS.taskAcceptanceRework);
assert.equal(acceptanceReworkRun.status, "completed", "acceptance rework run status");
await assertTaskCompleted(BUSINESS_OBJECTS.taskAcceptanceRework, {
  cost: 4100,
  rejectionStage: "requester_acceptance",
  completionNote: "首轮交付",
  artifactUrl: "https://example.com/v1",
});
results.push({ scenario: "task-acceptance-rework", runId: acceptanceReworkRun.id });

console.log(JSON.stringify({
  ok: true,
  domainId,
  workflows: Object.values(WORKFLOW_IDS),
  actions: Object.values(ACTION_IDS),
  rolesCovered: [...new Set(Object.values(PRAXIS_USERS).map((user) => user.role))],
  results,
}, null, 2));
