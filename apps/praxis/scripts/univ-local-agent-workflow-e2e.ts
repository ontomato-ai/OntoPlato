import assert from "node:assert/strict";
import crypto from "node:crypto";
import { BASE, DOMAIN, login } from "./e2e-client.mjs";

const PRAXIS = process.env.PRAXIS_E2E_BASE_URL ?? "http://127.0.0.1:18600";
const TIMEOUT_MS = Number(process.env.PRAXIS_AGENT_E2E_TIMEOUT_MS ?? 240_000);

type WorkItem = {
  id: string;
  nodeId: string;
  status: string;
  performer: "human" | "service" | "agent";
  actor: string | null;
  output?: unknown;
  error?: string | null;
};

type Node = {
  id: string;
  nodeId: string;
  status: string;
};

type Transition = {
  fromNodeId: string;
  toNodeId: string;
  status: "active" | "dead";
};

type WorkflowRun = {
  id: string;
  status: string;
  requester: string;
  executor: string | null;
  workItems: WorkItem[];
  nodes: Node[];
  transitions: Transition[];
  error?: string | null;
};

type InboxItem = {
  kind: "workItem" | "agentQuestion";
  runId: string;
  workItemId: string;
  interaction: {
    kind: "agentQuestion";
    sessionId: string | null;
    agentRunId: string | null;
    question: { requestId: string | null; message: string };
  } | null;
};

type WorkflowTemplate = {
  model: {
    nodes: Array<{
      id: string;
      performer: "human" | "service" | "agent";
      actor?: { selector?: { kind?: string; agentId?: string } } | null;
      agent?: { id?: string; outputMode?: string } | null;
    }>;
  };
};

const cases: Array<{ name: string; runId: string; status: string }> = [];

const selectorWorkflow = "praxis_scenario_agent_selector";
const performerWorkflow = "praxis_scenario_agent_performer";
const proxyWorkflow = "praxis_scenario_agent_proxy";
const scheduledWorkflow = "praxis_scenario_scheduled_agent";
const routedWorkflow = "praxis_scenario_agent_output_route";

for (const id of [selectorWorkflow, performerWorkflow, proxyWorkflow, scheduledWorkflow, routedWorkflow]) {
  const template = await praxis<WorkflowTemplate>(`/workflows/${id}/template`, "univadmin");
  assert.ok(template.model.nodes.length > 0, `${id} has no workflow nodes`);
}

// 1. Agent is only an assignment policy; the selected human still performs the WorkItem.
let selectionRun = await createRun(selectorWorkflow, "univadmin", "agent-selector");
selectionRun = await waitForRun(selectionRun.id, (run) => {
  const item = selectionItem(run);
  return Boolean(item?.actor);
});
const selected = selectionItem(selectionRun);
assert.ok(selected);
assert.equal(selected.performer, "human");
assert.match(selected.actor ?? "", /^(dean01|dean02)$/);
selectionRun = await decide(selectionRun.id, selected.id, selected.actor!);
assert.equal((await waitForRun(selectionRun.id, (run) => run.status === "completed")).status, "completed");
cases.push({ name: "agent-selects-human", runId: selectionRun.id, status: selectionRun.status });

// 2. Agent performs the WorkItem, then a human confirms the Agent result.
let performerRun = await createRun(performerWorkflow, "univadmin", "agent-performer");
performerRun = await waitForRun(performerRun.id, (run) => {
  const draft = itemAt(run, "agent-draft");
  return draft?.status === "completed" && Boolean(itemAt(run, "agent-publish")?.actor);
});
const draft = itemAt(performerRun, "agent-draft");
const publish = itemAt(performerRun, "agent-publish");
assert.ok(draft);
assert.equal(draft.performer, "agent");
assert.ok(draft.output !== null && draft.output !== undefined, "Agent draft output is missing");
assert.ok(publish?.actor);
performerRun = await decide(performerRun.id, publish.id, publish.actor);
assert.equal((await waitForRun(performerRun.id, (run) => run.status === "completed")).status, "completed");
cases.push({ name: "agent-performs-work-item", runId: performerRun.id, status: performerRun.status });

// 3. Agent runs as the requester, asks for the missing address, and resumes the same work item.
let proxyRun = await createRun(proxyWorkflow, "staff01", "agent-proxy");
proxyRun = await waitForRun(proxyRun.id, (run) => itemAt(run, "agent-proxy")?.status === "waiting_input");
const proxyItem = itemAt(proxyRun, "agent-proxy");
assert.ok(proxyItem);
assert.equal(proxyItem.performer, "agent");
assert.equal(proxyItem.actor, "staff01");
assert.equal(proxyItem.interaction?.question.message, "请提供当前住址");
const proxyInbox = await praxis<InboxItem[]>("/inbox?assignee=staff01", "staff01");
assert.ok(
  proxyInbox.some(
    (item) =>
      item.kind === "agentQuestion"
      && item.runId === proxyRun.id
      && item.workItemId === proxyItem.id
      && item.interaction?.question.message === "请提供当前住址",
  ),
  "Agent question did not appear in the assignee inbox",
);
proxyRun = await answer(
  proxyRun.id,
  proxyItem.id,
  "staff01",
  "上海市浦东新区本地测试路 16 号",
);
proxyRun = await waitForRun(proxyRun.id, (run) => run.status === "completed");
assert.equal(itemAt(proxyRun, "agent-proxy")?.status, "completed");
cases.push({ name: "agent-proxy-waits-and-resumes", runId: proxyRun.id, status: proxyRun.status });

// 4. The same question answered from the ordinary Agent conversation advances the Workflow.
let conversationRun = await createRun(proxyWorkflow, "staff01", "agent-conversation-answer");
conversationRun = await waitForRun(
  conversationRun.id,
  (run) => itemAt(run, "agent-proxy")?.status === "waiting_input",
);
const conversationItem = itemAt(conversationRun, "agent-proxy");
assert.ok(conversationItem?.interaction?.sessionId);
assert.ok(conversationItem.interaction.question.requestId);
await answerConversation(
  conversationItem.interaction.sessionId,
  conversationItem.interaction.question.requestId,
  "北京市海淀区本地会话回答路 18 号",
);
conversationRun = await waitForRun(conversationRun.id, (run) => run.status === "completed");
assert.equal(itemAt(conversationRun, "agent-proxy")?.status, "completed");
cases.push({
  name: "agent-proxy-answered-from-conversation",
  runId: conversationRun.id,
  status: conversationRun.status,
});

// 5. A Trigger-started workflow runs its first Agent node as Trigger.executor.
let scheduledRun = await createRun(scheduledWorkflow, "hr01", "scheduled-agent", {
  triggerRef: "trigger:praxis-local-scheduled-agent",
  triggerKey: `trigger:praxis-local-scheduled-agent:${crypto.randomUUID()}`,
});
scheduledRun = await waitForRun(scheduledRun.id, (run) => run.status === "completed");
const scheduledItem = itemAt(scheduledRun, "scheduled-agent");
assert.ok(scheduledItem);
assert.equal(scheduledItem.performer, "agent");
assert.equal(scheduledRun.executor, "hr01");
assert.ok(scheduledItem.output !== null && scheduledItem.output !== undefined);
cases.push({ name: "trigger-executor-agent-first-node", runId: scheduledRun.id, status: scheduledRun.status });

// 6. Agent JSON output is consumed by a declarative guard before a human branch runs.
let routedRun = await createRun(routedWorkflow, "univadmin", "agent-output-route");
routedRun = await waitForRun(routedRun.id, (run) => Boolean(itemAt(run, "high-review")?.actor));
const agentRisk = itemAt(routedRun, "agent-risk");
const highReview = itemAt(routedRun, "high-review");
assert.ok(agentRisk);
assert.equal(agentRisk.performer, "agent");
assert.ok(agentRisk.output !== null && agentRisk.output !== undefined);
assert.ok(highReview?.actor);
assert.ok(
  routedRun.transitions.some(
    (transition) =>
      transition.fromNodeId === "agent-risk"
      && transition.toNodeId === "high-review"
      && transition.status === "active",
  ),
  "Agent output did not activate the high-risk transition",
);
routedRun = await decide(routedRun.id, highReview.id, highReview.actor);
routedRun = await waitForRun(routedRun.id, (run) => run.status === "completed");
cases.push({ name: "agent-output-guarded-route", runId: routedRun.id, status: routedRun.status });

console.log(JSON.stringify({
  ok: true,
  domainId: DOMAIN,
  cases,
}, null, 2));

function selectionItem(run: WorkflowRun): WorkItem | undefined {
  return itemAt(run, "agent-pick");
}

function itemAt(run: WorkflowRun, nodeId: string): WorkItem | undefined {
  return run.workItems.find((item) => item.nodeId === nodeId);
}

async function createRun(
  workflowId: string,
  requester: string,
  purpose: string,
  extra: Record<string, unknown> = {},
): Promise<WorkflowRun> {
  return praxis<WorkflowRun>("/runs", requester, {
    method: "POST",
    body: {
      workflowId,
      requester,
      variables: {
        purpose,
        e2eId: crypto.randomUUID(),
      },
      ...extra,
    },
  });
}

async function decide(runId: string, workItemId: string, actor: string): Promise<WorkflowRun> {
  return praxis<WorkflowRun>(`/runs/${runId}/work-items/${workItemId}/decide`, actor, {
    method: "POST",
    body: {
      decider: actor,
      verdict: "approve",
      comment: "Praxis local Agent workflow E2E",
    },
  });
}

async function answer(
  runId: string,
  workItemId: string,
  actor: string,
  message: string,
): Promise<WorkflowRun> {
  return praxis<WorkflowRun>(`/runs/${runId}/work-items/${workItemId}/answer`, actor, {
    method: "POST",
    body: { actor, message },
  });
}

async function answerConversation(
  sessionId: string,
  questionRequestId: string,
  message: string,
): Promise<void> {
  const response = await fetch(
    `${BASE}/api/assistant/sessions/${encodeURIComponent(sessionId)}/runs`,
    {
      method: "POST",
      headers: {
        tk: await login("staff01"),
        "content-type": "application/json",
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({ message, replyTo: questionRequestId }),
    },
  );
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`Agent conversation answer returned ${response.status}: ${text.slice(0, 500)}`);
  }
}

async function waitForRun(
  runId: string,
  predicate: (run: WorkflowRun) => boolean,
): Promise<WorkflowRun> {
  const deadline = Date.now() + TIMEOUT_MS;
  let last: WorkflowRun | null = null;
  while (Date.now() < deadline) {
    last = await praxis<WorkflowRun>(`/runs/${runId}`, "univadmin");
    if (predicate(last)) return last;
    if (["failed", "cancelled"].includes(last.status)) {
      throw new Error(`Workflow Run ${runId} ended ${last.status}: ${last.error ?? "unknown error"}`);
    }
    await sleep(1_000);
  }
  throw new Error(
    `Workflow Run ${runId} did not reach the expected state. Last state: ${JSON.stringify(last)}`,
  );
}

async function praxis<T>(
  path: string,
  principal: string,
  options: { method?: string; body?: unknown } = {},
): Promise<T> {
  const response = await fetch(`${PRAXIS}${path}`, {
    method: options.method ?? "GET",
    headers: {
      authorization: `Bearer ${await login(principal)}`,
      "x-ontomato-domain-id": DOMAIN,
      ...(options.body === undefined ? {} : { "content-type": "application/json" }),
    },
    ...(options.body === undefined ? {} : { body: JSON.stringify(options.body) }),
  });
  const text = await response.text();
  let body: T & { error?: string };
  try {
    body = JSON.parse(text) as T & { error?: string };
  } catch {
    throw new Error(`Praxis ${path} returned ${response.status}: ${text.slice(0, 500)}`);
  }
  if (!response.ok) {
    throw new Error(`Praxis ${path} returned ${response.status}: ${body.error ?? text}`);
  }
  return body;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
