import type { Engine } from "./engine.js";
import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";
import type { RunRecord, VerifiedCaller } from "./types.js";
import type { TaskNode } from "./workflow-model.js";

export interface AgentTaskWorkerOptions {
  intervalMs?: number;
}

/** Durable executor for WorkItems whose performer is an Ontomato Agent. */
export class AgentTaskWorker {
  private timer?: ReturnType<typeof setInterval>;
  private draining = false;
  private stopped = false;

  constructor(
    private readonly ledger: Ledger,
    private readonly provider: Pick<
      OntomatoProvider,
      "runAgentTask" | "resumeAgentTask" | "runCredential"
    >,
    private readonly engine: Pick<Engine, "tick">,
    private readonly domainId: string,
    private readonly options: AgentTaskWorkerOptions = {},
  ) {}

  start(): void {
    if (this.timer) return;
    this.timer = setInterval(() => void this.drain(), this.options.intervalMs ?? 1_000);
    this.timer.unref?.();
    void this.drain();
  }

  stop(): void {
    this.stopped = true;
    if (this.timer) clearInterval(this.timer);
    this.timer = undefined;
  }

  async drain(): Promise<void> {
    if (this.draining || this.stopped) return;
    this.draining = true;
    try {
      for (;;) {
        const request = await this.ledger.claimAgentExecution(this.domainId);
        if (!request) break;
        try {
          const run = await this.ledger.getRun(request.runId);
          if (!run) throw new Error("Run not found");
          const node = run.model?.nodes.find((candidate) => candidate.id === request.nodeId);
          if (!node) throw new Error(`Agent node ${request.nodeId} was not found`);
          if (node.performer !== "agent" || !node.agent) {
            throw new Error(`Node ${node.id} is not an Agent task`);
          }
          const workItem = run.workItems.find((candidate) => candidate.id === request.workItemId);
          if (!workItem) throw new Error("Agent WorkItem not found");
          const executeAs = agentExecutionSubject(run, node, workItem.actor);
          const executionCredential = await this.provider.runCredential(executeAs ?? run.requester);
          const result = await this.provider.runAgentTask({
            requestId: request.id,
            agentId: node.agent.id,
            instruction: node.agent.instruction,
            outputMode: node.agent.outputMode ?? "text",
            timeoutMs: node.agent.timeoutMs ?? 90_000,
            runId: run.id,
            workflowId: run.templateRef.slice("workflow:".length),
            nodeId: node.id,
            workItemId: workItem.id,
            workItemKey: workItem.key,
            requester: run.requester,
            triggerRef: run.triggerRef,
            input: workItem.input,
            executeAs,
            onBehalfOf: node.executionIdentity === "actor" ? workItem.actor ?? undefined : undefined,
          }, executionCredential);
          if (result.status === "waiting_input") {
            await this.ledger.parkAgentExecution(this.domainId, request.id, {
              sessionId: result.sessionId,
              agentRunId: result.agentRunId,
              question: result.question,
            });
            await this.ledger.parkWorkItem(run.id, workItem.id, result.question.message);
            continue;
          }
          await this.ledger.completeAgentExecution(this.domainId, request.id, {
            sessionId: result.sessionId,
            agentRunId: result.agentRunId,
            output: result.output,
          });
          if (await this.ledger.beginWorkItem(run.id, workItem.id, ["ready", "assigned", "available"])) {
            await this.ledger.finishWorkItem(run.id, workItem.id, result.output);
          }
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error);
          await this.ledger.failAgentExecution(this.domainId, request.id, message);
          await this.ledger.failWorkItem(request.runId, request.workItemId, message);
        }
        const completedRun = await this.ledger.getRun(request.runId);
        if (completedRun) {
          const tickPrincipal = completedRun.requester;
          const tickCredential = await this.provider.runCredential(tickPrincipal);
          await this.engine.tick(request.runId, {
            credential: tickCredential,
            principal: tickPrincipal,
          }).catch(() => undefined);
        }
      }
    } finally {
      this.draining = false;
    }
  }

  async answer(
    runId: string,
    workItemId: string,
    input: {
      message: string;
      selectedOption?: number;
    },
    caller?: VerifiedCaller,
  ): Promise<void> {
    const run = await this.ledger.getRun(runId);
    if (!run) throw new Error("Run not found");
    const workItem = run.workItems.find((item) => item.id === workItemId);
    if (!workItem) throw new Error("Agent WorkItem not found");
    if (workItem.status !== "waiting_input") {
      throw new Error(`Agent WorkItem is ${workItem.status}, not waiting for input`);
    }
    const request = await this.ledger.agentExecutionForWorkItem(runId, workItemId);
    if (!request || !request.sessionId) throw new Error("Agent execution request is missing");
    const node = run.model?.nodes.find((candidate) => candidate.id === workItem.nodeId);
    if (!node?.agent) throw new Error("Agent task definition is missing");
    const question = request.question !== null && typeof request.question === "object"
      ? request.question as Record<string, unknown>
      : {};
    const executeAs = agentExecutionSubject(run, node, workItem.actor);
    if (caller && (!executeAs || (executeAs !== caller.id && executeAs.toLowerCase() !== caller.loginCode.toLowerCase()))) {
      throw new Error("Agent task must be resumed by its execution subject");
    }
    try {
      if (!(await this.ledger.resumeAgentExecution(this.domainId, request.id))) {
        throw new Error("Agent execution is no longer waiting for input");
      }
      const result = await this.provider.resumeAgentTask({
        requestId: request.id,
        sessionId: request.sessionId,
        questionRequestId:
          typeof question.requestId === "string" ? question.requestId : undefined,
        message: input.message,
        selectedOption: input.selectedOption,
        outputMode: node.agent.outputMode ?? "text",
        timeoutMs: node.agent.timeoutMs ?? 90_000,
        executeAs,
      }, caller?.credential ?? await this.provider.runCredential(executeAs ?? run.requester));
      if (result.status === "waiting_input") {
        await this.ledger.parkAgentExecution(this.domainId, request.id, {
          sessionId: result.sessionId,
          agentRunId: result.agentRunId,
          question: result.question,
        });
        await this.ledger.parkWorkItem(run.id, workItem.id, result.question.message);
      } else {
        await this.ledger.completeAgentExecution(this.domainId, request.id, {
          sessionId: result.sessionId,
          agentRunId: result.agentRunId,
          output: result.output,
        });
        await this.ledger.finishWorkItem(run.id, workItem.id, result.output);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      await this.ledger.failAgentExecution(this.domainId, request.id, message);
      await this.ledger.failWorkItem(runId, workItemId, message);
    }
    const resumedRun = await this.ledger.getRun(runId);
    const tickPrincipal = resumedRun?.requester ?? run.requester;
    const tickCredential = await this.provider.runCredential(tickPrincipal);
    await this.engine.tick(runId, {
      credential: tickCredential,
      principal: tickPrincipal,
    }).catch(() => undefined);
  }
}

function agentExecutionSubject(
  run: RunRecord,
  node: TaskNode,
  workItemActor: string | null,
): string | undefined {
  const identity = node.executionIdentity;
  if (identity === "actor") {
    if (!workItemActor) throw new Error(`Agent task ${node.id} has no on-behalf actor`);
    return workItemActor;
  }
  if (identity === "requester") return run.requester;
  if (identity === "triggerExecutor") return run.executor ?? run.requester;
  if (identity === "system") return undefined;
  if (typeof identity === "object" && identity.kind === "principal") return identity.id;
  throw new Error(`Agent task ${node.id} has unsupported execution identity`);
}
