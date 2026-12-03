import crypto from "node:crypto";
import { execFileSync } from "node:child_process";
import { login } from "./e2e-client.mjs";

type Trigger = { id: string; status: string; enabled: boolean };
type TriggerRun = {
  id: string;
  status: string;
  trigger: string;
  error?: { code?: string; message?: string } | null;
  handle?: { workflowRunId?: string } | null;
  executionDetails?: { workflowRunId?: string } | null;
};
type WorkflowRun = {
  id: string;
  status: string;
  workItems: Array<{ id: string; status: string; actor: string | null }>;
};

const BASE = "http://127.0.0.1:8080";
const PRAXIS = "http://127.0.0.1:18600";
const ADMIN = "univadmin";
const WORKFLOW_ID = "praxis_scenario_trigger_fixed";
const suffix = "local";
const cases = [
  {
    kind: "http",
    triggerId: "d1000000-0000-4000-8000-000000000004",
    resource: "http",
    ingress: () => ({
      kind: "http",
      eventTypes: ["employee.review.requested"],
    }),
    publish: async (triggerId: string, _resource: string, body: string) => {
      const parsed = JSON.parse(body) as { id: string };
      await java("POST", `/platform/triggers/${triggerId}/events`, JSON.parse(body), {
        "Idempotency-Key": parsed.id,
      });
    },
  },
  {
    kind: "kafka",
    triggerId: "d1000000-0000-4000-8000-000000000001",
    resource: `praxis-mq-e2e-kafka-${suffix}`,
    ingress: (topic: string) => ({
      kind: "kafka",
      bootstrapServers: "127.0.0.1:19092",
      topic,
      consumerGroup: `ontomato-mq-e2e-${suffix}`,
      eventTypes: ["employee.review.requested"],
    }),
    publish: async (_triggerId: string, topic: string, body: string) => execFileSync("docker", [
      "exec", "-i", "ontomato-mq-test-kafka-1",
      "/opt/kafka/bin/kafka-console-producer.sh",
      "--bootstrap-server", "kafka:9092", "--topic", topic,
    ], { input: `${body}\n`, stdio: ["pipe", "pipe", "pipe"] }),
  },
  {
    kind: "rabbitmq",
    triggerId: "d1000000-0000-4000-8000-000000000002",
    resource: `praxis-mq-e2e-rabbit-${suffix}`,
    ingress: (queue: string) => ({
      kind: "rabbitmq",
      host: "127.0.0.1",
      port: 5672,
      vhost: "/",
      username: "ontomato",
      password: "ontomato",
      queue,
      declareQueue: true,
      eventTypes: ["employee.review.requested"],
    }),
    publish: async (_triggerId: string, queue: string, body: string) => execFileSync("docker", [
      "exec", "ontomato-mq-test-rabbitmq-1", "rabbitmqadmin",
      "-u", "ontomato", "-p", "ontomato", "publish", "message",
      `--routing-key=${queue}`, `--payload=${body}`,
    ], { stdio: ["ignore", "pipe", "pipe"] }),
  },
  {
    kind: "activemq",
    triggerId: "d1000000-0000-4000-8000-000000000003",
    resource: `praxis-mq-e2e-activemq-${suffix}`,
    ingress: (queue: string) => ({
      kind: "activemq",
      brokerUrl: "tcp://127.0.0.1:61616",
      username: "admin",
      password: "admin",
      queue,
      eventTypes: ["employee.review.requested"],
    }),
    publish: async (_triggerId: string, queue: string, body: string) => execFileSync("docker", [
      "exec", "ontomato-mq-test-activemq-1", "curl", "-fsS",
      "-u", "admin:admin", "--data-urlencode", `body=${body}`,
      `http://127.0.0.1:8161/api/message/${queue}?type=queue`,
    ], { stdio: ["ignore", "pipe", "pipe"] }),
  },
] as const;

const adminToken = await login(ADMIN);

for (const item of cases) {
  const trigger = await java<Trigger>("POST", "/platform/triggers?enabled=true", {
    title: `Praxis MQ Ingress E2E · ${item.kind}`,
    description: `Local ${item.kind} CloudEvent ingress verification.`,
    content: {
      source: {
        kind: "event",
        ingress: item.ingress(item.resource),
        orderingKey: "/employeeId",
        maxConcurrency: 2,
      },
      activation: {
        kind: "workflow",
        id: WORKFLOW_ID,
        inputs: { "trigger-sync": { source: `mq-${item.kind}` } },
        variables: { scenario: `mq-${item.kind}` },
      },
    },
    frequency: { kind: "event" },
    notifyEmail: null,
  }, { "Idempotency-Key": item.triggerId });
  if (trigger.status !== "PUBLISHED" || !trigger.enabled)
    throw new Error(`${item.kind} trigger was not published and enabled`);

  // The ingress supervisor reconciles every three seconds.
  await sleep(4_000);
  const eventId = crypto.randomUUID();
  const event = {
    specversion: "1.0",
    id: eventId,
    source: "local-mq-e2e",
    type: "employee.review.requested",
    subject: "employee/staff01",
    datacontenttype: "application/json",
    data: { employeeId: "staff01", requestId: `${item.kind}-${suffix}` },
  };
  await item.publish(item.triggerId, item.resource, JSON.stringify(event));
  const admitted = await waitTriggerRun(item.triggerId, eventId);
  if (admitted.trigger !== item.kind)
    throw new Error(`${item.kind} run recorded trigger=${admitted.trigger}`);
  const workflowRunId = await waitWorkflowId(item.triggerId, eventId);
  const completed = await completeHumanSteps(workflowRunId);
  const triggerCompleted = await waitTriggerRun(item.triggerId, eventId, "completed");
  console.log(JSON.stringify({
    ingress: item.kind,
    triggerId: item.triggerId,
    resource: item.resource,
    eventId,
    triggerStatus: triggerCompleted.status,
    workflowRunId,
    workflowStatus: completed.status,
  }));
}

async function java<T>(
  method: string,
  path: string,
  body?: unknown,
  headers: Record<string, string> = {},
): Promise<T> {
  const response = await fetch(`${BASE}/api/data-query${path}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { "content-type": "application/json" }),
      tk: adminToken,
      "Accept-Language": "zh-CN",
      ...headers,
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const parsed = await response.json();
  if (!response.ok) throw new Error(`${method} ${path}: ${parsed?.error?.message ?? response.status}`);
  return parsed as T;
}

async function waitTriggerRun(
  triggerId: string,
  runId: string,
  status: string | null = null,
): Promise<TriggerRun> {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    try {
      const run = await java<TriggerRun>("GET", `/platform/triggers/${triggerId}/runs/${runId}`);
      if (status && run.status === status) return run;
      if (!status && run.status !== "queued") return run;
      if (["failed", "cancelled"].includes(run.status))
        throw new Error(`Trigger run ${runId} ended ${run.status}: ${JSON.stringify(run.error)}`);
    } catch (error) {
      if (!(error instanceof Error)
          || (!error.message.includes("404") && !error.message.includes("not found"))) throw error;
    }
    await sleep(500);
  }
  throw new Error(`Trigger run ${runId} did not reach ${status ?? "admitted"}`);
}

async function waitWorkflowId(triggerId: string, runId: string): Promise<string> {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    const run = await java<TriggerRun>("GET", `/platform/triggers/${triggerId}/runs/${runId}`);
    const id = run.executionDetails?.workflowRunId ?? run.handle?.workflowRunId;
    if (id) return id;
    if (["failed", "cancelled"].includes(run.status))
      throw new Error(`Trigger run ${runId} ended ${run.status}: ${JSON.stringify(run.error)}`);
    await sleep(500);
  }
  throw new Error(`Trigger run ${runId} did not expose a workflow run`);
}

async function praxis<T>(method: "GET" | "POST", path: string, principal: string, body?: unknown): Promise<T> {
  const token = await login(principal);
  const response = await fetch(`${PRAXIS}${path}`, {
    method,
    headers: {
      authorization: `Bearer ${token}`,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const parsed = await response.json();
  if (!response.ok) throw new Error(`Praxis ${method} ${path}: ${parsed?.error ?? response.status}`);
  return parsed as T;
}

async function completeHumanSteps(runId: string): Promise<WorkflowRun> {
  for (let guard = 0; guard < 30; guard += 1) {
    let run = await praxis<WorkflowRun>("GET", `/runs/${runId}`, ADMIN);
    if (run.status === "completed") return run;
    if (["failed", "cancelled"].includes(run.status))
      throw new Error(`Workflow run ${runId} ended ${run.status}`);
    const item = run.workItems.find(
      (candidate) => ["assigned", "available", "ready"].includes(candidate.status) && candidate.actor,
    );
    if (!item?.actor) {
      await sleep(500);
      continue;
    }
    run = await praxis<WorkflowRun>(
      "POST",
      `/runs/${runId}/work-items/${item.id}/decide`,
      item.actor,
      { decider: item.actor, verdict: "approve", comment: "MQ ingress E2E" },
    );
  }
  throw new Error(`Workflow run ${runId} did not complete`);
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
