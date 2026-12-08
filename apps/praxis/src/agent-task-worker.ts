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
      "runAgentTask" | "resumeAgentTask" | "inspectAgentTask" | "runCredential"
    >,
    private readonly engine: Pick<Engine, "tick">,
    private readonly domainId: string,
    private readonly options: AgentTaskWorkerOptions = {},
  ) {}

  start(): void {
    if (this.timer) return;
    this.timer = setInterval(() => void this.drain().catch(() => undefined), this.options.intervalMs ?? 1_000);
    this.timer.unref?.();
    void this.drain().catch(() => undefined);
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
            await this.ledger.parkWorkItem(run.id, workItem.id);
            await this.engine.tick(run.id, {
              credential: executionCredential,
              principal: run.requester,
            }).catch(() => undefined);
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
      await this.reconcileWaiting();
    } finally {
      this.draining = false;
    }
  }

  /**
   * A Workflow Agent question belongs to its conversation, not to any one
   * product screen. Observe answered waiting executions so a reply sent from
   * the ordinary Agent chat also advances the Workflow.
   */
  private async reconcileWaiting(): Promise<void> {
    for (const request of await this.ledger.waitingAgentExecutions(this.domainId)) {
      if (this.stopped) return;
      const run = await this.ledger.getRun(request.runId);
      if (!run) {
        await this.ledger.failWaitingAgentExecution(
          this.domainId,
          request.id,
          "Workflow Run not found",
        );
        continue;
      }
      const node = run.model?.nodes.find((candidate) => candidate.id === request.nodeId);
      const workItem = run.workItems.find((candidate) => candidate.id === request.workItemId);
      if (!node?.agent || !workItem || !request.sessionId) {
        await this.ledger.failWaitingAgentExecution(
          this.domainId,
          request.id,
          "Waiting Agent execution is missing its task, WorkItem or Session",
        );
        continue;
      }
      const question = request.question !== null && typeof request.question === "object"
        ? request.question as Record<string, unknown>
        : {};
      const executeAs = agentExecutionSubject(run, node, workItem.actor);
      let executionCredential;
      try {
        executionCredential = await this.provider.runCredential(executeAs ?? run.requester);
      } catch {
        // Credential lookup is an external dependency; leave the durable wait intact for the next pass.
        continue;
      }
      try {
        const inspection = await this.provider.inspectAgentTask({
          sessionId: request.sessionId,
          agentRunId: request.agentRunId,
          questionRequestId:
            typeof question.requestId === "string" ? question.requestId : undefined,
          outputMode: node.agent.outputMode ?? "text",
        }, executionCredential);
        if (inspection.status === "pending") continue;
        if (inspection.status === "waiting_input") {
          await this.ledger.refreshWaitingAgentExecution(this.domainId, request.id, {
            sessionId: inspection.sessionId,
            agentRunId: inspection.agentRunId ?? request.agentRunId,
            question: inspection.question,
          });
          continue;
        }
        if (inspection.status === "failed") {
          const failed = await this.ledger.failWaitingAgentExecution(
            this.domainId,
            request.id,
            inspection.error,
          );
          if (failed) await this.tick(failed.runId);
          continue;
        }
        const completed = await this.ledger.completeWaitingAgentExecution(
          this.domainId,
          request.id,
          {
            sessionId: inspection.sessionId,
            agentRunId: inspection.agentRunId,
            output: inspection.output,
          },
        );
        if (completed) {
          await this.tick(completed.runId, undefined);
        }
      } catch {
        // Reading the conversation can fail transiently. The request remains
        // waiting_input and the next drain retries without failing the WorkItem.
      }
    }
  }

  private async tick(runId: string, credential?: Awaited<ReturnType<OntomatoProvider["runCredential"]>>): Promise<void> {
    const run = await this.ledger.getRun(runId);
    if (!run) return;
    await this.engine.tick(runId, {
      credential: credential ?? await this.provider.runCredential(run.requester),
      principal: run.requester,
    }).catch(() => undefined);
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
        await this.ledger.parkWorkItem(run.id, workItem.id);
        const waitingRun = await this.ledger.getRun(run.id);
        const tickPrincipal = waitingRun?.requester ?? run.requester;
        await this.engine.tick(run.id, {
          credential: await this.provider.runCredential(tickPrincipal),
          principal: tickPrincipal,
        }).catch(() => undefined);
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
