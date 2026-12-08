import { nodeExecutionCredential, type Engine } from "./engine.js";
import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";
import type { VerifiedCaller } from "./types.js";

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
      "runAgentTask" | "resumeAgentTask" | "inspectAgentTask" | "runCredential" | "workflowExecutionCredential"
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
          const execution = await nodeExecutionCredential(this.provider, run, node, workItem);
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
            executeAs: execution.principal,
          }, execution.credential);
          if (result.status === "waiting_input") {
            await this.ledger.parkAgentExecution(this.domainId, request.id, {
              sessionId: result.sessionId,
              agentRunId: result.agentRunId,
              question: result.question,
            });
            await this.ledger.parkWorkItem(run.id, workItem.id);
            await this.engine.tick(run.id);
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
        await this.engine.tick(request.runId);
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
      let execution;
      try {
        execution = await nodeExecutionCredential(this.provider, run, node, workItem);
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        const failed = await this.ledger.failWaitingAgentExecution(this.domainId, request.id, message);
        if (failed) await this.engine.tick(failed.runId);
        continue;
      }
      try {
        const inspection = await this.provider.inspectAgentTask({
          sessionId: request.sessionId,
          agentRunId: request.agentRunId,
          questionRequestId:
            typeof question.requestId === "string" ? question.requestId : undefined,
          outputMode: node.agent.outputMode ?? "text",
        }, execution.credential);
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
          if (failed) await this.engine.tick(failed.runId);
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
          await this.engine.tick(completed.runId);
        }
      } catch {
        // Reading the conversation can fail transiently. The request remains
        // waiting_input and the next drain retries without failing the WorkItem.
      }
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
    const execution = await nodeExecutionCredential(this.provider, run, node, workItem, caller && {
      credential: caller.credential,
      principal: caller.loginCode,
      userId: caller.id,
    });
    if (caller && execution.userId !== caller.id) {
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
        executeAs: execution.principal,
      }, caller?.credential ?? execution.credential);
      if (result.status === "waiting_input") {
        await this.ledger.parkAgentExecution(this.domainId, request.id, {
          sessionId: result.sessionId,
          agentRunId: result.agentRunId,
          question: result.question,
        });
        await this.ledger.parkWorkItem(run.id, workItem.id);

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
    await this.engine.tick(runId);
  }
}
