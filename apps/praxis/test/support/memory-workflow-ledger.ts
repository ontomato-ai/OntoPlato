import crypto from "node:crypto";
import type {
  AgentExecutionRequest,
  AgentMailboxItem,
  RunRecord,
  RunTemplate,
  NodeStatus,
  WorkItemStatus,
} from "../../src/types.js";
import type { TaskNode } from "../../src/workflow-model.js";

type DecisionCheck = { ok: boolean; reason?: string };

/**
 * Executable in-memory ledger for API-level workflow tests. It follows the
 * production Ledger contract used by Engine and createApp without a database.
 */
export class MemoryWorkflowLedger {
  private readonly runs = new Map<string, RunRecord>();
  private readonly runLocks = new Map<string, Promise<void>>();
  private readonly startLocks = new Map<string, Promise<void>>();
  private readonly agentRequests = new Map<string, AgentExecutionRequest & {
    nodeInstanceId: string;
    workItemId: string;
    agentId: string;
  }>();
  private readonly mailboxItems = new Map<string, AgentMailboxItem>();

  constructor(readonly domainId = "test-domain") {}

  readonly registry = {
    domainForRun: async () => this.domainId,
    domainForStep: async () => this.domainId,
  };

  async withRunLock<T>(runId: string, work: () => Promise<T>): Promise<T> {
    return this.withLock(this.runLocks, runId, work);
  }

  async withRunStartLock<T>(
    domainId: string,
    workflowId: string,
    target: { targetClass: string; targetId: string },
    work: () => Promise<T>,
  ): Promise<T> {
    const key = JSON.stringify([
      "run-start",
      domainId,
      workflowId,
      target.targetClass,
      target.targetId,
    ]);
    return this.withLock(this.startLocks, key, work);
  }

  private async withLock<T>(
    locks: Map<string, Promise<void>>,
    key: string,
    work: () => Promise<T>,
  ): Promise<T> {
    const previous = locks.get(key) ?? Promise.resolve();
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const tail = previous.then(() => gate);
    locks.set(key, tail);
    await previous;
    try {
      return await work();
    } finally {
      release();
      if (locks.get(key) === tail) locks.delete(key);
    }
  }

  async createRun(
    _domainId: string,
    input: {
      templateRef: string;
      templateHash: string;
      schemaRef?: string | null;
      requester: string;
      executor?: string | null;
      goalText?: string | null;
      triggerRef?: string | null;
      triggerKey?: string | null;
      parentRunId?: string | null;
      branchId?: string;
      actsOn?: Array<{ targetClass: string; targetId: string }>;
      runtimeInputs?: Record<string, unknown>;
    },
    template: RunTemplate,
    id: string = crypto.randomUUID(),
  ): Promise<string> {
    if (!template.model) throw new Error("Memory workflow runtime requires a canonical model");
    const now = new Date().toISOString();
    const start = template.model.nodes.find((node) => node.id === template.model!.startNode);
    if (!start) throw new Error("Workflow has no start node");
    const run: RunRecord = {
      id,
      templateVersion: template.version ?? null,
      templateRef: template.ref,
      templateHash: template.hash,
      schemaRef: input.schemaRef ?? null,
      status: "pending",
      error: null,
      requester: input.requester,
      executor: input.executor ?? null,
      goalText: input.goalText ?? null,
      triggerRef: input.triggerRef ?? null,
      triggerKey: input.triggerKey ?? null,
      parentRunId: input.parentRunId ?? null,
      branchId: input.branchId ?? "main",
      startedAt: null,
      endedAt: null,
      createdAt: now,
      updatedAt: now,
      actsOn: input.actsOn ?? [],
      model: template.model,
      runtimeInputs: input.runtimeInputs ?? {},
      nodes: [this.node(id, start, 1, "ready")],
      workItems: [],
      transitions: [],
      steps: [],
      events: [],
    };
    this.runs.set(id, run);
    return id;
  }

  async getRun(runId: string): Promise<RunRecord | null> {
    const run = this.runs.get(runId);
    return run ? structuredClone(run) : null;
  }

  async dueWaitRuns(_domainId: string, now: Date, limit = 100): Promise<string[]> {
    return [...this.runs.values()]
      .filter((run) => !["completed", "failed", "cancelled"].includes(run.status))
      .filter((run) => run.nodes.some((node) => {
        if (!["running", "waiting", "routing"].includes(node.status)) return false;
        if (node.status === "waiting") {
          const wakeAt = Date.parse(String(node.input.wakeAt ?? ""));
          if (Number.isFinite(wakeAt) && wakeAt <= now.getTime()) return true;
        }
        return run.workItems.some(
          (item) =>
            item.nodeInstanceId === node.id &&
            item.expiresAt !== null &&
            Date.parse(item.expiresAt) <= now.getTime() &&
            ["available", "assigned", "ready"].includes(item.status),
        );
      }))
      .slice(0, limit)
      .map((run) => run.id);
  }

  async listRuns(
    _domainId: string,
    filter: {
      status?: string;
      workflowId?: string;
      requester?: string;
      targetClass?: string;
      targetId?: string;
      limit?: number;
    } = {},
  ): Promise<
    Array<
      Pick<
        RunRecord,
        | "id"
        | "templateRef"
        | "templateVersion"
        | "status"
        | "requester"
        | "error"
        | "endedAt"
        | "createdAt"
        | "updatedAt"
      >
    >
  > {
    return [...this.runs.values()]
      .filter((run) => !filter.status || run.status === filter.status)
      .filter((run) => !filter.workflowId || run.templateRef === `workflow:${filter.workflowId}`)
      .filter(
        (run) =>
          !filter.requester
          || run.requester.trim().toLowerCase() === filter.requester.trim().toLowerCase(),
      )
      .slice(0, filter.limit ?? 50)
      .map(({ id, templateRef, templateVersion, status, requester, error, endedAt, createdAt, updatedAt }) => ({
        id,
        templateRef,
        templateVersion,
        status,
        requester,
        error,
        endedAt,
        createdAt,
        updatedAt,
      }));
  }

  async countActiveWorkflowRuns(_domainId: string, workflowId: string): Promise<number> {
    return (await this.listActiveWorkflowRunIds(_domainId, workflowId)).length;
  }

  async listActiveWorkflowRunIds(
    _domainId: string,
    workflowId: string,
    options: { supersededByVersion?: number } = {},
  ): Promise<string[]> {
    return [...this.runs.values()]
      .filter((run) => run.templateRef === `workflow:${workflowId}`)
      .filter((run) => !["completed", "failed", "cancelled"].includes(run.status))
      .filter((run) =>
        options.supersededByVersion === undefined
        || run.templateVersion === null
        || run.templateVersion < options.supersededByVersion)
      .map((run) => run.id);
  }

  async setRunStatus(runId: string, status: RunRecord["status"]): Promise<void> {
    const run = this.require(runId);
    if (["completed", "failed", "cancelled"].includes(run.status)) return;
    run.status = status;
    run.updatedAt = new Date().toISOString();
    if (status === "running") run.startedAt ??= run.updatedAt;
    if (["completed", "failed", "cancelled"].includes(status)) run.endedAt = run.updatedAt;
  }

  async cancelRun(
    runId: string,
    reason: string | null = null,
    details?: Record<string, unknown>,
  ): Promise<RunRecord> {
    const run = this.require(runId);
    if (["completed", "failed", "cancelled"].includes(run.status)) return structuredClone(run);
    const now = new Date().toISOString();
    run.status = "cancelled";
    if (reason !== null) run.error = reason;
    run.endedAt = now;
    run.updatedAt = now;
    for (const node of run.nodes) {
      if (!["completed", "skipped", "failed", "cancelled"].includes(node.status)) {
        node.status = "cancelled";
        if (reason !== null) node.error = reason;
        node.endedAt = now;
      }
    }
    for (const item of run.workItems) {
      if (!["completed", "rejected", "timed_out", "failed", "cancelled"].includes(item.status)) {
        item.status = "cancelled";
        if (reason !== null) item.error = reason;
        item.completedAt = now;
      }
    }
    for (const step of run.steps) {
      if (!["done", "failed", "skipped"].includes(step.status)) {
        step.status = "skipped";
        if (reason !== null) step.error = reason;
        step.endedAt = now;
      }
    }
    for (const request of this.agentRequests.values()) {
      if (
        request.runId === runId
        && ["pending", "running", "waiting_input"].includes(request.status)
      ) {
        request.status = "cancelled";
        if (reason !== null) request.error = reason;
      }
    }
    run.events.push({
      id: run.events.length + 1,
      runId,
      stepId: null,
      seq: run.events.length + 1,
      kind: "run.cancelled",
      payload: { ...(details ?? {}), reason },
      at: now,
    });
    return structuredClone(run);
  }

  async enterNode(
    runId: string,
    node: TaskNode,
    _input: Record<string, unknown> = {},
    status: NodeStatus = "pending",
  ): Promise<string> {
    const run = this.require(runId);
    const open = run.nodes.find(
      (candidate) =>
        candidate.nodeId === node.id &&
        !["completed", "skipped", "failed", "cancelled"].includes(candidate.status),
    );
    if (open) return open.id;
    const round = Math.max(0, ...run.nodes.filter((candidate) => candidate.nodeId === node.id)
      .map((candidate) => candidate.round)) + 1;
    const created = this.node(runId, node, round, status);
    run.nodes.push(created);
    return created.id;
  }

  async setNodeStatus(
    runId: string,
    nodeInstanceId: string,
    status: NodeStatus,
    change: {
      input?: Record<string, unknown>;
      output?: unknown;
      outcome?: "approved" | "rejected" | "timed_out" | null;
      error?: string | null;
    } = {},
  ): Promise<void> {
    const run = this.require(runId);
    const node = run.nodes.find((candidate) => candidate.id === nodeInstanceId);
    if (!node) throw new Error("Node instance not found");
    node.status = status;
    if (change.input !== undefined) node.input = change.input;
    if (change.output !== undefined) node.output = change.output;
    if (change.outcome !== undefined) node.outcome = change.outcome;
    if (change.error !== undefined) node.error = change.error;
    if (["running", "waiting", "routing"].includes(status)) {
      node.startedAt ??= new Date().toISOString();
    }
    if (["completed", "skipped", "failed", "cancelled"].includes(status)) {
      node.endedAt = new Date().toISOString();
    }
    run.updatedAt = new Date().toISOString();
  }

  async addWorkItems(
    runId: string,
    nodeInstanceId: string,
    items: Array<{
      key: string;
      nodeId: string;
      performer: "human" | "service" | "agent";
      actor: string | null;
      itemKey?: string;
      outcomeKey?: string;
      input?: Record<string, unknown>;
      status?: WorkItemStatus;
      expiresAt?: string | null;
    }>,
  ): Promise<void> {
    const run = this.require(runId);
    for (const item of items) {
      if (run.workItems.some(
        (candidate) => candidate.nodeInstanceId === nodeInstanceId && candidate.key === item.key,
      )) continue;
      const now = new Date().toISOString();
      run.workItems.push({
        id: crypto.randomUUID(),
        runId,
        nodeInstanceId,
        nodeId: item.nodeId,
        key: item.key,
        status: item.status ?? (item.actor ? "assigned" : "available"),
        performer: item.performer,
        actor: item.actor,
        itemKey: item.itemKey ?? null,
        outcomeKey: item.outcomeKey ?? null,
        input: item.input ?? {},
        decision: null,
        output: undefined,
        error: null,
        interaction: null,
        attempt: 0,
        expiresAt: item.expiresAt ?? null,
        createdAt: now,
        updatedAt: now,
        completedAt: null,
      });
    }
    run.updatedAt = new Date().toISOString();
  }

  async assignWorkItem(
    runId: string,
    workItemId: string,
    actor: string,
    _assignedBy: string,
  ): Promise<void> {
    const item = this.requireWorkItem(runId, workItemId);
    if (item.status !== "available") throw new Error("Work item is no longer available");
    item.actor = actor;
    item.status = "assigned";
    item.updatedAt = new Date().toISOString();
  }

  async claimWorkItem(runId: string, workItemId: string, actor: string): Promise<boolean> {
    const item = this.requireWorkItem(runId, workItemId);
    if (item.status !== "available") return false;
    item.actor = actor;
    item.status = "assigned";
    item.updatedAt = new Date().toISOString();
    return true;
  }

  async recordWorkItemDecision(
    runId: string,
    workItemId: string,
    decider: string,
    verdict: "approve" | "reject",
    comment: string | null,
    verify?: (subject: {
      workItemId: string;
      workKey: string;
      nodeId: string;
      actor: string | null;
      requester: string;
    }) => DecisionCheck,
  ): Promise<void> {
    const run = this.require(runId);
    const item = this.requireWorkItem(runId, workItemId);
    if (!["available", "assigned", "ready"].includes(item.status)) {
      throw new Error(`Work item is ${item.status}, not open for decision`);
    }
    const check = verify?.({
      workItemId,
      workKey: item.key,
      nodeId: item.nodeId,
      actor: item.actor,
      requester: run.requester,
    });
    if (check && !check.ok) throw new Error(`Not eligible to decide: ${check.reason ?? "unknown"}`);
    item.actor ??= decider;
    item.status = "submitted";
    item.decision = { verdict, decider, comment };
    item.updatedAt = new Date().toISOString();
  }

  async beginWorkItem(
    runId: string,
    workItemId: string,
    allowedStatuses: WorkItemStatus[],
  ): Promise<boolean> {
    const item = this.requireWorkItem(runId, workItemId);
    if (!allowedStatuses.includes(item.status)) return false;
    item.status = "running";
    item.attempt += 1;
    item.updatedAt = new Date().toISOString();
    return true;
  }

  async finishWorkItem(runId: string, workItemId: string, output: unknown): Promise<void> {
    const item = this.requireWorkItem(runId, workItemId);
    item.status = item.decision?.verdict === "reject" ? "rejected" : "completed";
    item.output = output;
    item.updatedAt = new Date().toISOString();
    item.completedAt = item.updatedAt;
  }

  async failWorkItem(runId: string, workItemId: string, error: string): Promise<void> {
    const item = this.requireWorkItem(runId, workItemId);
    if (["completed", "rejected", "timed_out", "failed", "cancelled"].includes(item.status)) return;
    item.status = "failed";
    item.error = error;
    item.updatedAt = new Date().toISOString();
    item.completedAt = item.updatedAt;
  }

  async parkWorkItem(runId: string, workItemId: string): Promise<void> {
    const item = this.requireWorkItem(runId, workItemId);
    item.status = "waiting_input";
    item.error = null;
    const request = [...this.agentRequests.values()].find(
      (candidate) => candidate.runId === runId && candidate.workItemId === workItemId,
    );
    const question = request?.question !== null && typeof request?.question === "object"
      ? request.question as Record<string, unknown>
      : {};
    item.interaction = request
      ? {
          kind: "agentQuestion",
          sessionId: request.sessionId,
          agentRunId: request.agentRunId,
          question: {
            requestId: typeof question.requestId === "string" ? question.requestId : null,
            message: typeof question.message === "string" ? question.message : "Agent requested human input",
            defaultAssumption: typeof question.defaultAssumption === "string"
              ? question.defaultAssumption
              : null,
            options: Array.isArray(question.options) ? question.options : [],
          },
        }
      : null;
    item.updatedAt = new Date().toISOString();
    const node = this.require(runId).nodes.find((candidate) => candidate.id === item.nodeInstanceId);
    if (node?.status === "routing") node.status = "waiting";
  }

  async queueAgentExecution(
    runId: string,
    nodeInstanceId: string,
    workItemId: string,
    agent: { id: string; instruction: string; outputMode?: "text" | "json"; timeoutMs?: number },
  ): Promise<string | null> {
    const item = this.requireWorkItem(runId, workItemId);
    if ([...this.agentRequests.values()].some((request) => request.workItemId === workItemId)) {
      return null;
    }
    const id = crypto.randomUUID();
    this.agentRequests.set(id, {
      id,
      runId,
      nodeInstanceId,
      nodeId: this.require(runId).nodes.find((node) => node.id === nodeInstanceId)?.nodeId ?? "",
      workItemId,
      agentId: agent.id,
      status: "pending",
      attempt: 0,
      sessionId: null,
      agentRunId: null,
      question: null,
      result: null,
      error: null,
    });
    item.status = "ready";
    return id;
  }

  async claimAgentExecution(_domainId: string): Promise<AgentExecutionRequest | null> {
    const request = [...this.agentRequests.values()].find((candidate) => candidate.status === "pending");
    if (!request) return null;
    request.status = "running";
    request.attempt += 1;
    return structuredClone(request);
  }

  async waitingAgentExecutions(_domainId: string): Promise<AgentExecutionRequest[]> {
    return [...this.agentRequests.values()]
      .filter((request) => request.status === "waiting_input")
      .map((request) => structuredClone(request));
  }

  async refreshWaitingAgentExecution(
    _domainId: string,
    requestId: string,
    waiting: { sessionId: string; agentRunId: string | null; question: unknown },
  ): Promise<boolean> {
    const request = this.agentRequests.get(requestId);
    if (!request || request.status !== "waiting_input") return false;
    request.sessionId = waiting.sessionId;
    request.agentRunId = waiting.agentRunId;
    request.question = waiting.question;
    return true;
  }

  async completeWaitingAgentExecution(
    _domainId: string,
    requestId: string,
    result: { sessionId: string; agentRunId: string; output: unknown },
  ): Promise<{ runId: string; workItemId: string } | null> {
    const request = this.agentRequests.get(requestId);
    if (!request || request.status !== "waiting_input") return null;
    const run = this.require(request.runId);
    const workItem = run.workItems.find((item) => item.id === request.workItemId);
    if (workItem?.status !== "waiting_input") return null;
    request.status = "completed";
    request.sessionId = result.sessionId;
    request.agentRunId = result.agentRunId;
    request.result = result.output;
    request.question = null;
    workItem.status = "completed";
    workItem.output = result.output;
    workItem.completedAt = new Date().toISOString();
    workItem.updatedAt = workItem.completedAt;
    return { runId: request.runId, workItemId: request.workItemId };
  }

  async failWaitingAgentExecution(
    _domainId: string,
    requestId: string,
    error: string,
  ): Promise<{ runId: string; workItemId: string } | null> {
    const request = this.agentRequests.get(requestId);
    if (!request || request.status !== "waiting_input") return null;
    request.status = "failed";
    request.error = error;
    request.question = null;
    const run = this.require(request.runId);
    const workItem = run.workItems.find((item) => item.id === request.workItemId);
    if (workItem && !["completed", "rejected", "timed_out", "failed", "cancelled"].includes(workItem.status)) {
      workItem.status = "failed";
      workItem.error = error;
      workItem.completedAt = new Date().toISOString();
      workItem.updatedAt = workItem.completedAt;
    }
    return { runId: request.runId, workItemId: request.workItemId };
  }

  async completeAgentExecution(
    _domainId: string,
    requestId: string,
    result: { sessionId: string; agentRunId: string; output: unknown },
  ): Promise<void> {
    const request = this.agentRequests.get(requestId);
    if (!request || request.status !== "running") throw new Error("Agent request is not running");
    request.status = "completed";
    request.sessionId = result.sessionId;
    request.agentRunId = result.agentRunId;
    request.result = result.output;
  }

  async parkAgentExecution(
    _domainId: string,
    requestId: string,
    waiting: { sessionId: string; agentRunId: string; question: unknown },
  ): Promise<void> {
    const request = this.agentRequests.get(requestId);
    if (!request || request.status !== "running") throw new Error("Agent request is not running");
    request.status = "waiting_input";
    request.sessionId = waiting.sessionId;
    request.agentRunId = waiting.agentRunId;
    request.question = waiting.question;
  }

  async resumeAgentExecution(_domainId: string, requestId: string): Promise<boolean> {
    const request = this.agentRequests.get(requestId);
    if (!request || request.status !== "waiting_input") {
      return false;
    }
    request.status = "running";
    request.question = null;
    return true;
  }

  async agentExecutionForWorkItem(runId: string, workItemId: string) {
    return structuredClone(
      [...this.agentRequests.values()].find(
        (request) => request.runId === runId && request.workItemId === workItemId,
      ) ?? null,
    );
  }

  async failAgentExecution(_domainId: string, requestId: string, error: string): Promise<void> {
    const request = this.agentRequests.get(requestId);
    if (!request) return;
    request.status = "failed";
    request.error = error;
  }

  async expireWorkItems(
    runId: string,
    nodeInstanceId: string,
    workItemIds: readonly string[],
    expiredAt: Date = new Date(),
  ): Promise<string[]> {
    const run = this.require(runId);
    const now = expiredAt.toISOString();
    const output = {
      outcome: "timed_out",
      expiresAt: now,
      reason: "Work item expired before it was handled",
    };
    const expired: string[] = [];
    for (const item of run.workItems) {
      if (
        item.nodeInstanceId === nodeInstanceId &&
        workItemIds.includes(item.id) &&
        ["available", "assigned", "ready"].includes(item.status)
      ) {
        item.status = "timed_out";
        item.output = structuredClone(output);
        item.error = output.reason;
        item.updatedAt = now;
        item.completedAt = now;
        expired.push(item.id);
      }
    }
    run.updatedAt = now;
    return expired;
  }

  async cancelOpenWorkItems(
    runId: string,
    nodeInstanceId: string,
    keepWorkItemIds: readonly string[] = [],
  ): Promise<void> {
    const keep = new Set(keepWorkItemIds);
    for (const item of this.require(runId).workItems) {
      if (
        item.nodeInstanceId === nodeInstanceId &&
        !keep.has(item.id) &&
        !["completed", "rejected", "timed_out", "failed", "cancelled"].includes(item.status)
      ) {
        item.status = "cancelled";
        item.completedAt = new Date().toISOString();
      }
    }
  }

  async createAgentMailboxItem(
    _domainId: string,
    input: {
      idempotencyKey: string;
      agentId: string;
      instruction: string;
      outputMode?: "text" | "json";
      timeoutMs?: number;
      sourceKind?: string;
      sourceRef?: string | null;
      executeAs?: string | null;
      onBehalfOf?: string | null;
      input?: Record<string, unknown>;
    },
    id: string = crypto.randomUUID(),
    register?: (id: string) => Promise<void>,
  ): Promise<AgentMailboxItem> {
    const existing = [...this.mailboxItems.values()].find(
      (item) => item.idempotencyKey === input.idempotencyKey,
    );
    if (existing) return structuredClone(existing);
    await register?.(id);
    const now = new Date().toISOString();
    const item: AgentMailboxItem = {
      id,
      idempotencyKey: input.idempotencyKey,
      agentId: input.agentId,
      instruction: input.instruction,
      outputMode: input.outputMode ?? "text",
      timeoutMs: input.timeoutMs ?? 90_000,
      sourceKind: input.sourceKind ?? "external",
      sourceRef: input.sourceRef ?? null,
      executeAs: input.executeAs ?? null,
      onBehalfOf: input.onBehalfOf ?? null,
      input: input.input ?? {},
      status: "pending",
      attempt: 0,
      sessionId: null,
      agentRunId: null,
      question: null,
      result: null,
      error: null,
      createdAt: now,
      updatedAt: now,
      completedAt: null,
    };
    this.mailboxItems.set(item.id, item);
    return structuredClone(item);
  }

  async getAgentMailboxItem(
    _domainId: string,
    itemId: string,
  ): Promise<AgentMailboxItem | null> {
    const item = this.mailboxItems.get(itemId);
    return item ? structuredClone(item) : null;
  }

  async claimAgentMailboxItem(_domainId: string): Promise<AgentMailboxItem | null> {
    const item = [...this.mailboxItems.values()].find((candidate) => candidate.status === "pending");
    if (!item) return null;
    item.status = "running";
    item.attempt += 1;
    return structuredClone(item);
  }

  async parkAgentMailboxItem(
    _domainId: string,
    itemId: string,
    waiting: { sessionId: string; agentRunId: string; question: unknown },
  ): Promise<void> {
    const item = this.mailboxItems.get(itemId);
    if (!item || item.status !== "running") throw new Error("Agent mailbox item is not running");
    item.status = "waiting_input";
    item.sessionId = waiting.sessionId;
    item.agentRunId = waiting.agentRunId;
    item.question = waiting.question;
  }

  async resumeAgentMailboxItem(_domainId: string, itemId: string): Promise<boolean> {
    const item = this.mailboxItems.get(itemId);
    if (!item || item.status !== "waiting_input") {
      return false;
    }
    item.status = "running";
    item.question = null;
    return true;
  }

  async completeAgentMailboxItem(
    _domainId: string,
    itemId: string,
    result: { sessionId: string; agentRunId: string; output: unknown },
  ): Promise<void> {
    const item = this.mailboxItems.get(itemId);
    if (!item || item.status !== "running") throw new Error("Agent mailbox item is not running");
    item.status = "completed";
    item.sessionId = result.sessionId;
    item.agentRunId = result.agentRunId;
    item.result = result.output;
    item.completedAt = new Date().toISOString();
  }

  async failAgentMailboxItem(_domainId: string, itemId: string, error: string): Promise<void> {
    const item = this.mailboxItems.get(itemId);
    if (!item) return;
    item.status = "failed";
    item.error = error;
    item.completedAt = new Date().toISOString();
  }

  async cancelAgentMailboxItem(
    _domainId: string,
    itemId: string,
    reason: string | null = null,
  ): Promise<AgentMailboxItem | null> {
    const item = this.mailboxItems.get(itemId);
    if (!item) return null;
    if (["pending", "running", "waiting_input"].includes(item.status)) {
      item.status = "cancelled";
      item.error ??= reason;
      item.completedAt = new Date().toISOString();
    }
    return structuredClone(item);
  }

  async retryAgentMailboxItem(
    domainId: string,
    itemId: string,
  ): Promise<AgentMailboxItem | null> {
    const item = this.mailboxItems.get(itemId);
    if (!item) return null;
    if (["failed", "cancelled"].includes(item.status)) {
      item.status = "pending";
      item.error = null;
      item.question = null;
      item.result = null;
      item.sessionId = null;
      item.agentRunId = null;
      item.completedAt = null;
      item.updatedAt = new Date().toISOString();
    }
    return structuredClone(item);
  }

  async recordTransition(
    runId: string,
    fromInstanceId: string,
    fromNodeId: string,
    toNodeId: string,
    outcome: string,
    status: "active" | "dead",
  ): Promise<void> {
    const run = this.require(runId);
    const existing = run.transitions.find(
      (transition) =>
        transition.fromInstanceId === fromInstanceId &&
        transition.toNodeId === toNodeId &&
        transition.outcome === outcome,
    );
    if (existing) {
      existing.status = status;
      return;
    }
    run.transitions.push({
      id: crypto.randomUUID(),
      runId,
      fromInstanceId,
      fromNodeId,
      toNodeId,
      outcome,
      status,
      createdAt: new Date().toISOString(),
    });
  }

  async getWorkItem(runId: string, workItemId: string) {
    return this.require(runId).workItems.find((item) => item.id === workItemId) ?? null;
  }

  async bindActsOn(runId: string, target: { targetClass: string; targetId: string }): Promise<void> {
    const run = this.require(runId);
    if (run.actsOn.length === 0) run.actsOn.push(target);
  }

  async getCase(): Promise<null> {
    return null;
  }

  async updateCaseStep(): Promise<void> {}

  private require(runId: string): RunRecord {
    const run = this.runs.get(runId);
    if (!run) throw new Error(`Run not found: ${runId}`);
    return run;
  }

  private requireWorkItem(runId: string, workItemId: string) {
    const item = this.require(runId).workItems.find((candidate) => candidate.id === workItemId);
    if (!item) throw new Error("Work item not found");
    return item;
  }

  private node(
    runId: string,
    node: TaskNode,
    round: number,
    status: NodeStatus,
  ): RunRecord["nodes"][number] {
    return {
      id: crypto.randomUUID(),
      runId,
      nodeId: node.id,
      round,
      status,
      capabilityRef: node.capability,
      performer: node.performer,
      completionPolicy: node.completionPolicy,
      joinPolicy: node.joinPolicy ?? "all",
      input: {},
      output: undefined,
      outcome: null,
      error: null,
      startedAt: status === "ready" ? new Date().toISOString() : null,
      endedAt: null,
    };
  }
}
