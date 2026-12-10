import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";
import type { VerifiedCaller } from "./types.js";

export interface AgentMailboxWorkerOptions {
  intervalMs?: number;
}

/** Pull-based Agent execution without a Workflow Run. */
export class AgentMailboxWorker {
  private timer?: ReturnType<typeof setInterval>;
  private draining = false;
  private stopped = false;

  constructor(
    private readonly ledger: Ledger,
    private readonly provider: Pick<
      OntomatoProvider,
      "runAgentTask" | "resumeAgentTask" | "runCredential" | "closeRegistration"
    >,
    private readonly domainId: string,
    private readonly options: AgentMailboxWorkerOptions = {},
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
        const item = await this.ledger.claimAgentMailboxItem(this.domainId);
        if (!item) break;
        try {
          const execution = await this.provider.runCredential({ mailboxItemId: item.id });
          const result = await this.provider.runAgentTask({
            requestId: item.id,
            agentId: item.agentId,
            instruction: item.instruction,
            outputMode: item.outputMode,
            timeoutMs: item.timeoutMs,
            runId: item.sourceRef ?? item.id,
            workflowId: "agent-mailbox",
            nodeId: "agent-mailbox",
            workItemId: item.id,
            workItemKey: item.idempotencyKey,
            requester: item.onBehalfOf ?? item.executeAs ?? "agent-mailbox",
            triggerRef: item.sourceRef,
            input: {
              ...item.input,
              sourceKind: item.sourceKind,
              onBehalfOf: item.onBehalfOf,
            },
            executeAs: execution.principal,
            onBehalfOf: item.onBehalfOf ?? undefined,
          }, execution.credential);
          if (result.status === "waiting_input") {
            await this.ledger.parkAgentMailboxItem(this.domainId, item.id, {
              sessionId: result.sessionId,
              agentRunId: result.agentRunId,
              question: result.question,
            });
          } else {
            await this.ledger.completeAgentMailboxItem(this.domainId, item.id, {
              sessionId: result.sessionId,
              agentRunId: result.agentRunId,
              output: result.output,
            });
            await this.provider.closeRegistration({ mailboxItemId: item.id });
          }
        } catch (error) {
          await this.ledger.failAgentMailboxItem(
            this.domainId,
            item.id,
            error instanceof Error ? error.message : String(error),
          );
        }
      }
    } finally {
      this.draining = false;
    }
  }

  async answer(
    itemId: string,
    input: { message: string; selectedOption?: number },
    caller?: VerifiedCaller,
  ): Promise<void> {
    const item = await this.ledger.getAgentMailboxItem(this.domainId, itemId);
    if (!item) throw new Error("Agent mailbox item not found");
    if (item.status !== "waiting_input" || !item.sessionId) {
      throw new Error(`Agent mailbox item is ${item.status}, not waiting for input`);
    }
    const execution = await this.provider.runCredential({ mailboxItemId: item.id });
    if (caller && execution.userId !== caller.id) {
      throw new Error("Agent mailbox item must be resumed by its execution subject");
    }
    const question = item.question !== null && typeof item.question === "object"
      ? item.question as Record<string, unknown>
      : {};
    try {
      if (!(await this.ledger.resumeAgentMailboxItem(this.domainId, item.id))) {
        throw new Error("Agent mailbox item is no longer waiting for input");
      }
      const result = await this.provider.resumeAgentTask({
        requestId: item.id,
        sessionId: item.sessionId,
        questionRequestId:
          typeof question.requestId === "string" ? question.requestId : undefined,
        message: input.message,
        selectedOption: input.selectedOption,
        outputMode: item.outputMode,
        timeoutMs: item.timeoutMs,
        executeAs: execution.principal,
      }, caller?.credential ?? execution.credential);
      if (result.status === "waiting_input") {
        await this.ledger.parkAgentMailboxItem(this.domainId, item.id, {
          sessionId: result.sessionId,
          agentRunId: result.agentRunId,
          question: result.question,
        });
      } else {
        await this.ledger.completeAgentMailboxItem(this.domainId, item.id, {
          sessionId: result.sessionId,
          agentRunId: result.agentRunId,
          output: result.output,
        });
        await this.provider.closeRegistration({ mailboxItemId: item.id });
      }
    } catch (error) {
      await this.ledger.failAgentMailboxItem(
        this.domainId,
        item.id,
        error instanceof Error ? error.message : String(error),
      );
      throw error;
    }
  }
}
