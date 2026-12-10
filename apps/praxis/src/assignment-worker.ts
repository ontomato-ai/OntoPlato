import { samePrincipal } from "./assignment.js";
import type { Engine } from "./engine.js";
import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";

export interface AssignmentWorkerOptions {
  intervalMs?: number;
}

/**
 * Durable actor-policy worker.
 *
 * <p>Agent calls are deliberately outside `Engine.tick`: a model can be slow or unavailable, and a
 * workflow request must not hold a database transaction while it runs. Because no caller is online,
 * the worker requests the step's declared execution principal API key from data-engine using only
 * workflow coordinates, reads live step candidates under that key, asks the Agent for a proposal,
 * validates it against the live candidate set, and moves the step from routing to waiting.</p>
 */
export class AssignmentWorker {
  private timer?: ReturnType<typeof setInterval>;
  private draining = false;
  private stopped = false;

  constructor(
    private readonly ledger: Ledger,
    private readonly provider: Pick<
      OntomatoProvider,
      "stepCredential" | "stepCandidates" | "resolveAgentActor"
    >,
    private readonly engine: Pick<Engine, "tick">,
    private readonly domainId: string,
    private readonly options: AssignmentWorkerOptions = {},
  ) {}

  start() {
    if (this.timer) return;
    this.timer = setInterval(
      () => void this.drain(),
      this.options.intervalMs ?? 2_000,
    );
    this.timer.unref?.();
    void this.drain();
  }

  stop() {
    this.stopped = true;
    if (this.timer) clearInterval(this.timer);
    this.timer = undefined;
  }

  async drain() {
    if (this.draining || this.stopped) return;
    this.draining = true;
    try {
      for (;;) {
        if (this.stopped) break;
        const request = await this.ledger.claimAgentAssignment(this.domainId);
        if (!request || this.stopped) break;
        let runId = request.runId;
        try {
          if (request.policy.mode !== "agent" || !request.policy.agentId) {
            throw new Error("Assignment request does not name an Agent policy");
          }
          const run = await this.ledger.getRun(request.runId);
          if (!run) throw new Error("Run not found");
          if (!run.templateVersion) {
            throw new Error("The run has no frozen workflow version");
          }
          const step = await this.ledger.getStep(request.stepId);
          if (!step) throw new Error("Step not found");
          if (step.status !== "routing") throw new Error(`Step is ${step.status}, not routing`);
          const workflowId = run.templateRef.slice("workflow:".length);
          const stepNo = Number(step.stepRef.slice(1));
          const credential = await this.provider.stepCredential(
            workflowId,
            run.templateVersion,
            stepNo,
          );
          const candidateResult = await this.provider.stepCandidates(
            workflowId,
            run.templateVersion,
            stepNo,
            credential,
          );
          if (candidateResult.candidates.length === 0) {
            throw new Error("No eligible actor candidates");
          }
          const proposal = await this.provider.resolveAgentActor(
            request.policy,
            {
              runId: request.runId,
              stepId: request.stepId,
              stepRef: step.stepRef,
              requester: run.requester,
              roleCode:
                candidateResult.roleCode ??
                (step.assignee?.startsWith("role:") ? step.assignee.slice("role:".length) : null),
              candidates: candidateResult.candidates,
              businessRef: run.actsOn[0]
                ? {
                    className: run.actsOn[0].targetClass,
                    targetId: run.actsOn[0].targetId,
                  }
                : null,
            },
            credential,
          );
          const selected = candidateResult.candidates.find(
            (candidate) =>
              candidate.id === proposal.principal ||
              samePrincipal(candidate.loginCode, proposal.principal),
          );
          if (!selected) {
            throw new Error(
              `Agent selected ${proposal.principal}, which is outside the live candidate set`,
            );
          }
          await this.ledger.completeAgentAssignment(
            this.domainId,
            request.id,
            selected.loginCode,
            {
              assignedTo: selected.loginCode,
              reason: proposal.reason,
              evidence: proposal.evidence,
            },
            `policy:agent:${request.policy.agentId}`,
          );
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error);
          runId = await this.ledger.failAgentAssignment(this.domainId, request.id, message);
        }
        await this.engine.tick(runId).catch(() => undefined);
      }
    } finally {
      this.draining = false;
    }
  }
}
