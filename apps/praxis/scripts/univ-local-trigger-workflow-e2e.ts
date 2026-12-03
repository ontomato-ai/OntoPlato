import crypto from "node:crypto";
import "dotenv/config";
import assert from "node:assert/strict";
import pg from "pg";
import {
  SCENARIO_TRIGGERS,
  TRIGGER_PREFIX,
} from "./seed-local-workflow-scenarios.js";

type Credential = { loginCode: string; password: string };
type WorkItem = {
  id: string;
  nodeId: string;
  status: string;
  actor: string | null;
};
type WorkflowRun = {
  id: string;
  status: string;
  requester: string;
  executor: string | null;
  triggerRef: string | null;
  triggerKey: string | null;
  runtimeInputs: {
    variables?: {
      scenario?: string;
      event?: { id?: string; payload?: Record<string, unknown> };
    };
  };
  workItems: WorkItem[];
  nodes: Array<{ nodeId: string; status: string; error?: string | null }>;
};
type TriggerRun = {
  id: string;
  status: string;
  trigger: string;
  error?: { code?: string; message?: string } | null;
  executionDetails?: { workflowRunId?: string };
  handle?: { workflowRunId?: string };
};

const domainId = process.env.ONTOMATO_DOMAIN_ID;
if (!domainId) throw new Error("ONTOMATO_DOMAIN_ID is required");
const javaBase = (process.env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
const praxisBase = `http://${process.env.ONTOPRAXIS_HOST ?? "127.0.0.1"}:${process.env.PORT ?? "18600"}`;
const workflowDatabaseUrl = process.env.WORKFLOW_DATABASE_URL
  ?? "postgresql://data_agent:data_agent@127.0.0.1:5432/datarag";
const ledgerDatabaseUrl = process.env.DATABASE_URL
  ?? "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent";
const credentials = JSON.parse(
  process.env.ONTOMATO_PRINCIPAL_CREDENTIALS ?? "{}",
) as Record<string, Credential>;
const tokens = new Map<string, string>();
let publicKey: string | null = null;

async function readJson<T>(response: Response, operation: string): Promise<T> {
  const text = await response.text();
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new Error(`${operation} returned ${response.status}: ${text.slice(0, 300)}`);
  }
}

function publicKeyPem(raw: string): string {
  return raw.includes("BEGIN PUBLIC KEY")
    ? raw
    : `-----BEGIN PUBLIC KEY-----\n${raw}\n-----END PUBLIC KEY-----`;
}

async function login(principal: string): Promise<string> {
  const cached = tokens.get(principal);
  if (cached) return cached;
  const credential = credentials[principal];
  if (!credential) throw new Error(`No local credential for ${principal}`);
  if (!publicKey) {
    const response = await fetch(`${javaBase}/api/auth/publicKey`);
    const body = await readJson<{ success?: boolean; data?: { publicKey?: string }; message?: string }>(
      response,
      "public key",
    );
    const raw = body.data?.publicKey?.trim();
    if (!response.ok || body.success !== true || !raw) throw new Error(body.message ?? "public key unavailable");
    publicKey = publicKeyPem(raw);
  }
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
  const body = await readJson<{ success?: boolean; data?: { tk?: string }; message?: string }>(
    response,
    "login",
  );
  if (!body.data?.tk) throw new Error(body.message ?? `Login failed for ${principal}`);
  tokens.set(principal, body.data.tk);
  return body.data.tk;
}

async function javaGet<T>(path: string, principal = "univadmin"): Promise<T> {
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    headers: {
      tk: await login(principal),
      "Accept-Language": process.env.ONTOMATO_LANGUAGE ?? "zh-CN",
    },
  });
  const parsed = await readJson<T & { error?: { message?: string } }>(response, path);
  if (!response.ok) throw new Error(`${path}: ${parsed.error?.message ?? response.status}`);
  return parsed;
}

async function javaPost<T>(
  path: string,
  body: unknown,
  principal = "univadmin",
  headers: Record<string, string> = {},
): Promise<T> {
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      tk: await login(principal),
      "Accept-Language": process.env.ONTOMATO_LANGUAGE ?? "zh-CN",
      ...headers,
    },
    body: JSON.stringify(body),
  });
  const parsed = await readJson<T & { error?: { message?: string } }>(response, path);
  if (!response.ok) throw new Error(`${path}: ${parsed.error?.message ?? response.status}`);
  return parsed;
}

async function praxisGet<T>(path: string, principal = "univadmin"): Promise<T> {
  const response = await fetch(`${praxisBase}${path}`, {
    headers: {
      "x-ontomato-domain-id": domainId!,
      authorization: `Bearer ${await login(principal)}`,
    },
  });
  const parsed = await readJson<T & { error?: string }>(response, path);
  if (!response.ok) throw new Error(`${path}: ${parsed.error ?? response.status}`);
  return parsed;
}

async function praxisPost<T>(
  path: string,
  body: unknown,
  principal: string,
): Promise<T> {
  const response = await fetch(`${praxisBase}${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-ontomato-domain-id": domainId!,
      authorization: `Bearer ${await login(principal)}`,
    },
    body: JSON.stringify(body),
  });
  const parsed = await readJson<T & { error?: string }>(response, path);
  if (!response.ok) throw new Error(`${path}: ${parsed.error ?? response.status}`);
  return parsed;
}

async function triggerIds(): Promise<Map<string, string>> {
  const client = new pg.Client({ connectionString: workflowDatabaseUrl });
  await client.connect();
  try {
    const rows = await client.query<{ id: string; title: string }>(
      "SELECT id,title FROM trigger_def WHERE domain_id=$1 AND title LIKE $2 ORDER BY title",
      [domainId, `${TRIGGER_PREFIX}%`],
    );
    return new Map(rows.rows.map((row) => [row.title.slice(TRIGGER_PREFIX.length), row.id]));
  } finally {
    await client.end();
  }
}

async function resetRunHistory(ids: string[]): Promise<void> {
  const product = new pg.Client({ connectionString: workflowDatabaseUrl });
  const ledger = new pg.Client({ connectionString: ledgerDatabaseUrl });
  await product.connect();
  await ledger.connect();
  try {
    await product.query("DELETE FROM trigger_run WHERE task_id = ANY($1::text[])", [ids]);
    await product.query(
      `UPDATE trigger_def
          SET next_run_at = CASE
            WHEN content->'source'->>'kind'='schedule' THEN now() + interval '1 day'
            ELSE NULL
          END,
          enabled = true,
          status = 'PUBLISHED'
        WHERE domain_id=$1 AND id = ANY($2::text[])`,
      [domainId, ids],
    );
    const schema = `ledger_${domainId!.replace(/[^A-Za-z0-9_]/g, "_")}`;
    const quoted = `"${schema.replaceAll("\"", "\"\"")}"`;
    await ledger.query(
      `DELETE FROM ${quoted}."_workflow_run" WHERE trigger_ref = ANY($1::text[])`,
      [ids.map((id) => `trigger:${id}`)],
    );
  } finally {
    await product.end();
    await ledger.end();
  }
}

async function forceSchedule(triggerId: string): Promise<void> {
  const client = new pg.Client({ connectionString: workflowDatabaseUrl });
  await client.connect();
  try {
    await client.query(
      "UPDATE trigger_def SET next_run_at=now(), enabled=true, status='PUBLISHED' WHERE domain_id=$1 AND id=$2",
      [domainId, triggerId],
    );
  } finally {
    await client.end();
  }
}

async function triggerRunDetail(triggerId: string, runId: string): Promise<TriggerRun> {
  return javaGet<TriggerRun>(`/platform/triggers/${triggerId}/runs/${runId}`);
}

async function waitForTriggerRun(
  triggerId: string,
  runId: string,
  predicate: (run: TriggerRun) => boolean,
  timeoutMs = 45_000,
): Promise<TriggerRun> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const run = await triggerRunDetail(triggerId, runId);
    if (predicate(run)) return run;
    if (["failed", "cancelled"].includes(run.status)) {
      throw new Error(`Trigger run ${runId} ended ${run.status}: ${JSON.stringify(run.error ?? {})}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`Trigger run ${runId} did not reach the expected state`);
}

async function workflowIdOf(triggerId: string, runId: string): Promise<string> {
  const run = await waitForTriggerRun(
    triggerId,
    runId,
    (candidate) => Boolean(
      candidate.executionDetails?.workflowRunId ?? candidate.handle?.workflowRunId,
    ),
  );
  return String(run.executionDetails?.workflowRunId ?? run.handle?.workflowRunId);
}

async function workflowRun(runId: string): Promise<WorkflowRun> {
  return praxisGet<WorkflowRun>(`/runs/${runId}`);
}

async function waitForWorkflowStatus(
  runId: string,
  statuses: string[],
  timeoutMs = 45_000,
): Promise<WorkflowRun> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const run = await workflowRun(runId);
    if (statuses.includes(run.status)) return run;
    if (["failed", "cancelled"].includes(run.status)) {
      throw new Error(`Workflow run ${runId} ended ${run.status}: ${JSON.stringify(run.nodes)}`);
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`Workflow run ${runId} did not reach ${statuses.join("/")}`);
}

async function completeHumanSteps(runId: string): Promise<WorkflowRun> {
  for (let guard = 0; guard < 20; guard += 1) {
    let run = await workflowRun(runId);
    if (run.status === "completed") return run;
    if (["failed", "cancelled"].includes(run.status)) {
      throw new Error(`Workflow run ${runId} ended ${run.status}: ${JSON.stringify(run.nodes)}`);
    }
    const item = run.workItems.find(
      (candidate) =>
        ["assigned", "available", "ready"].includes(candidate.status) &&
        Boolean(candidate.actor),
    );
    if (!item?.actor) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      continue;
    }
    run = await praxisPost<WorkflowRun>(
      `/runs/${runId}/work-items/${item.id}/decide`,
      { decider: item.actor, verdict: "approve", comment: "Trigger E2E" },
      item.actor,
    );
    if (run.status === "completed") return run;
  }
  throw new Error(`Workflow run ${runId} did not settle after human decisions`);
}

async function waitTriggerCompleted(triggerId: string, runId: string): Promise<TriggerRun> {
  return waitForTriggerRun(triggerId, runId, (run) => run.status === "completed");
}

async function completeTriggerWorkflow(triggerId: string, runId: string): Promise<WorkflowRun> {
  const workflowRunId = await workflowIdOf(triggerId, runId);
  const completed = await completeHumanSteps(workflowRunId);
  await waitTriggerCompleted(triggerId, runId);
  return completed;
}

function spec(key: string) {
  const found = SCENARIO_TRIGGERS.find((trigger) => trigger.key === key);
  if (!found) throw new Error(`Unknown trigger fixture ${key}`);
  return found;
}

async function sendEvent(key: string, ids: Map<string, string>, payload: Record<string, unknown>) {
  const trigger = spec(key);
  const triggerId = ids.get(trigger.title);
  if (!triggerId) throw new Error(`Seeded trigger ${trigger.title} is missing`);
  const eventId = crypto.randomUUID();
  const type = key === "domain-event"
    ? "domain.event"
    : key === "agent-signal" ? "agent.signal" : "employee.review.requested";
  const run = await javaPost<TriggerRun>(
    `/platform/triggers/${triggerId}/events`,
    {
      specversion: "1.0",
      id: eventId,
      source: `local-trigger-${key}`,
      type,
      datacontenttype: "application/json",
      data: { eventId, ...payload },
    },
    "univadmin",
    { "Idempotency-Key": eventId },
  );
  return { trigger, triggerId, eventId, run };
}

async function verifyEventWorkflow(
  triggerId: string,
  eventId: string,
  triggerRunId: string,
  expectedTrigger: string,
  expectedDataSource: string,
): Promise<WorkflowRun> {
  const trigger = await waitForTriggerRun(
    triggerId,
    triggerRunId,
    (run) => Boolean(run.executionDetails?.workflowRunId ?? run.handle?.workflowRunId),
  );
  assert.equal(trigger.trigger, expectedTrigger);
  const configured = await workflowIdOf(triggerId, triggerRunId);
  const run = await workflowRun(configured);
  assert.equal(run.requester, "staff01");
  assert.equal(run.executor, "univadmin");
  assert.equal(run.runtimeInputs.variables?.event?.id, eventId);
  assert.equal(run.runtimeInputs.variables?.event?.data?.source, expectedDataSource);
  return run;
}

const ids = await triggerIds();
for (const trigger of SCENARIO_TRIGGERS) {
  if (!ids.has(trigger.title)) {
    throw new Error(`Run seed:local-workflow-scenarios first; missing ${trigger.title}`);
  }
}
await resetRunHistory([...ids.values()]);

const manualSpec = spec("schedule-auto");
const manualTriggerId = ids.get(manualSpec.title)!;
const manualKey = crypto.randomUUID();
const manual = await javaPost<TriggerRun>(
  `/platform/triggers/${manualTriggerId}/runs`,
  {},
  "univadmin",
  { "Idempotency-Key": manualKey },
);
const manualWorkflowId = await workflowIdOf(manualTriggerId, manual.id);
let manualWorkflow = await workflowRun(manualWorkflowId);
assert.equal((await triggerRunDetail(manualTriggerId, manual.id)).trigger, "manual");
assert.equal(manualWorkflow.requester, "univadmin");
assert.equal(manualWorkflow.executor, "univadmin");
manualWorkflow = await completeTriggerWorkflow(manualTriggerId, manual.id);
assert.equal(manualWorkflow.status, "completed");
const manualReplay = await javaPost<TriggerRun>(
  `/platform/triggers/${manualTriggerId}/runs`,
  {},
  "univadmin",
  { "Idempotency-Key": manualKey },
);
assert.equal(manualReplay.id, manual.id, "manual retry must reuse the idempotent Trigger run");

async function scheduledRun(key: string): Promise<{ workflow: WorkflowRun; triggerRunId: string }> {
  const trigger = spec(key);
  const triggerId = ids.get(trigger.title)!;
  const before = new Set(
    (await javaGet<{ runs: TriggerRun[] }>(`/platform/triggers/${triggerId}/runs?limit=50`)).runs
      .map((run) => run.id),
  );
  await forceSchedule(triggerId);
  const deadline = Date.now() + 45_000;
  while (Date.now() < deadline) {
    const runs = (await javaGet<{ runs: TriggerRun[] }>(
      `/platform/triggers/${triggerId}/runs?limit=50`,
    )).runs;
    const run = runs.find((candidate) => !before.has(candidate.id) && candidate.trigger === "schedule");
    if (run) {
      const workflowRunId = await workflowIdOf(triggerId, run.id);
      const workflow = await workflowRun(workflowRunId);
      assert.equal(workflow.requester, "staff01");
      assert.equal(workflow.executor, "univadmin");
      return { workflow, triggerRunId: run.id };
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`Scheduled trigger ${key} did not dispatch`);
}

const scheduledAuto = await scheduledRun("schedule-auto");
assert.equal((await completeTriggerWorkflow(manualTriggerId, scheduledAuto.triggerRunId)).status, "completed");

const scheduleHuman = spec("schedule-human");
const scheduleHumanId = ids.get(scheduleHuman.title)!;
const scheduledHuman = await scheduledRun("schedule-human");
assert.equal(scheduledHuman.workflow.status, "waiting");
const humanFirst = await completeTriggerWorkflow(scheduleHumanId, scheduledHuman.triggerRunId);
assert.equal(humanFirst.status, "completed");
assert.equal(humanFirst.runtimeInputs.variables?.scenario, "schedule-human-first");

const queueFirst = await sendEvent("queue", ids, { employeeId: "staff01", source: "queue" });
const firstWorkflowId = await workflowIdOf(queueFirst.triggerId, queueFirst.run.id);
const queueSecond = await sendEvent("queue", ids, { employeeId: "staff01", source: "queue" });
await waitForTriggerRun(queueSecond.triggerId, queueSecond.run.id, (run) => run.status === "queued");
await new Promise((resolve) => setTimeout(resolve, 2_500));
const blockedSecond = await triggerRunDetail(queueFirst.triggerId, queueSecond.run.id);
assert.equal(blockedSecond.executionDetails?.workflowRunId ?? null, null);
assert.equal((await workflowRun(firstWorkflowId)).status, "waiting");
await completeTriggerWorkflow(queueFirst.triggerId, queueFirst.run.id);
const secondWorkflow = await workflowIdOf(queueSecond.triggerId, queueSecond.run.id);
assert.notEqual(secondWorkflow, firstWorkflowId);
assert.equal((await completeTriggerWorkflow(queueSecond.triggerId, queueSecond.run.id)).status, "completed");

const httpFirst = await sendEvent("http", ids, { requestId: "http-1", source: "httpService" });
const httpSecond = await sendEvent("http", ids, { requestId: "http-2", source: "httpService" });
const httpFirstWorkflowId = await workflowIdOf(httpFirst.triggerId, httpFirst.run.id);
const httpSecondWorkflowId = await workflowIdOf(httpSecond.triggerId, httpSecond.run.id);
assert.notEqual(httpFirstWorkflowId, httpSecondWorkflowId);
assert.equal((await waitForWorkflowStatus(httpFirstWorkflowId, ["waiting"])).status, "waiting");
assert.equal((await waitForWorkflowStatus(httpSecondWorkflowId, ["waiting"])).status, "waiting");
await Promise.all([
  completeTriggerWorkflow(httpFirst.triggerId, httpFirst.run.id),
  completeTriggerWorkflow(httpSecond.triggerId, httpSecond.run.id),
]);

for (const [key, source, triggerLabel] of [
  ["domain-event", "domainEvent", "platform"],
  ["agent-signal", "agentSignal", "platform"],
] as const) {
  const event = await sendEvent(key, ids, {
    source,
    objectId: `${source}-object-1`,
  });
  const workflow = await verifyEventWorkflow(
    event.triggerId,
    event.eventId,
    event.run.id,
    triggerLabel,
    source,
  );
  assert.equal((await completeTriggerWorkflow(event.triggerId, event.run.id)).status, "completed");
  assert.equal(workflow.status, "waiting");
}

console.log(JSON.stringify({
  ok: true,
  domainId,
  combinations: SCENARIO_TRIGGERS.map((trigger) => ({
    key: trigger.key,
    triggerId: ids.get(trigger.title),
    source: trigger.source.kind,
    workflowId: trigger.workflowId,
  })),
  tested: [
    "manual run now",
    "schedule auto-first workflow",
    "schedule human-first workflow",
    "queue ordering and maxConcurrency",
    "http concurrent events",
    "domain event payload binding",
    "agent signal payload binding",
    "manual idempotent replay",
  ],
}, null, 2));
