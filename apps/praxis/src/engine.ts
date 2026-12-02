import { samePrincipal } from "./assignment.js";
import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";
import type {
  PlatformCredential,
  RunRecord,
  StepRecord,
  WorkflowStepExecution,
} from "./types.js";

export interface ActorCredential {
  credential: PlatformCredential;
  principal: string;
}

export class Engine {
  constructor(
    private readonly ledger: Ledger,
    private readonly provider: Pick<OntomatoProvider, "execute"> &
      Partial<Pick<OntomatoProvider, "resolveRuleActor">>,
  ) {}

  /**
   * Advance a run as far as the current caller's identity and step state allow.
   *
   * Fixed steps execute only when the step's executor matches the current caller's verified
   * credential; otherwise they pause in `waiting` (assigned to the required actor) until that
   * actor resumes the run via `POST /runs/:id/tick`. Human steps wait for a decision; model steps
   * fail explicitly.
   */
  async tick(runId: string, actorCredential?: ActorCredential): Promise<RunRecord> {
    const initial = await this.ledger.getRun(runId);
    if (!initial) throw new Error(`Run not found: ${runId}`);
    if (initial.status === "pending") {
      // A run that starts executing has a start time, even if its first step ends up waiting.
      await this.ledger.setRunStatus(runId, "running");
    }
    await this.ledger.refreshReadiness(runId);

    for (let guard = 0; guard < 200; guard += 1) {
      const run = await this.ledger.getRun(runId);
      if (!run) throw new Error(`Run not found: ${runId}`);
      if (run.status === "completed" || run.status === "failed" || run.status === "cancelled") {
        return run;
      }

      const runnable = run.steps.filter(
        (step) =>
          step.status === "ready" ||
          (step.decider === "fixed" &&
            step.status === "waiting" &&
            actorCredential != null &&
            samePrincipal(actorCredential.principal, this.executorOf(run, step))),
      );
      if (runnable.length === 0) break;

      let progressed = false;
      for (const step of runnable) {
        if (step.decider === "fixed") {
          const ran = await this.runFixed(run, step, actorCredential);
          if (ran) progressed = true;
        } else if (step.decider === "human") {
          if (step.invocationMode === "automatic") {
            await this.ledger.failStep(
              step.id,
              "Automatic actor invocation is not implemented in this iteration",
            );
            progressed = true;
            await this.ledger.refreshReadiness(runId);
            continue;
          }
          if (step.decision) {
            await this.runDecided(run, step, actorCredential);
          } else {
            let assignedTo = step.assignedTo;
            if (!step.assignedTo && step.actorPolicy.mode === "rule") {
              if (!this.provider.resolveRuleActor) {
                await this.ledger.failStep(step.id, "Rule actor resolution is unavailable");
                progressed = true;
                await this.ledger.refreshReadiness(runId);
                continue;
              }
              try {
                if (!run.templateVersion) {
                  throw new Error("The run has no frozen workflow version");
                }
                const resolved = await this.provider.resolveRuleActor(
                  step.actorPolicy,
                  {
                    runId: run.id,
                    workflowId: run.templateRef.slice("workflow:".length),
                    version: run.templateVersion,
                    stepNo: Number(step.stepRef.slice(1)),
                    templateRef: run.templateRef,
                    requester: run.requester,
                    stepId: step.id,
                    stepRef: step.stepRef,
                    roleCode: step.assignee?.startsWith("role:")
                      ? step.assignee.slice("role:".length)
                      : null,
                    businessRef: run.actsOn[0]
                      ? {
                          className: run.actsOn[0].targetClass,
                          targetId: run.actsOn[0].targetId,
                        }
                      : null,
                  },
                  actorCredential?.credential,
                );
                await this.ledger.assignStep(
                  step.id,
                  resolved.principal,
                  `policy:rule:${step.actorPolicy.metricViewId}`,
                );
                assignedTo = resolved.principal;
              } catch (error) {
                await this.ledger.failStep(
                  step.id,
                  `Rule actor resolution failed: ${error instanceof Error ? error.message : String(error)}`,
                );
                progressed = true;
                await this.ledger.refreshReadiness(runId);
                continue;
              }
            }
            if (!assignedTo && step.actorPolicy.mode === "agent") {
              await this.ledger.queueAgentAssignment(run.id, step.id, step.actorPolicy);
              progressed = true;
              await this.ledger.refreshReadiness(runId);
              continue;
            }
            await this.ledger.waitStep(step.id, step.assignee);
            await this.ledger.updateCaseStep(run.id, step.stepRef, assignedTo ?? null);
          }
          progressed = true;
        } else {
          await this.ledger.failStep(
            step.id,
            "Model steps are not implemented in this round; declare a fixed or human step.",
          );
          progressed = true;
        }
        await this.ledger.refreshReadiness(runId);
      }
      if (!progressed) break;
    }

    return this.settle(runId);
  }

  /**
   * The identity a step runs as. "requester" is resolved from the run, never left literal.
   */
  executorOf(run: RunRecord, step: StepRecord): string {
    if (!step.executor || step.executor === "requester") return run.requester;
    return step.executor;
  }

  /**
   * A decided human step executes its capability with the decider's own credential so the business
   * object moves (both approvals and rejections write back).
   */
  private async runDecided(
    run: RunRecord,
    step: StepRecord,
    actorCredential?: ActorCredential,
  ): Promise<void> {
    const decision = step.decision!;
    if (!step.capabilityRef) {
      await this.ledger.failStep(step.id, `Step ${step.stepRef} has no capability`);
      return;
    }
    if (!(await this.ledger.claimStep(step.id))) return;
    try {
      const businessId =
        (step.input?.run_id as string | undefined) ?? run.actsOn[0]?.targetId ?? null;
      if (step.assignedTo && !samePrincipal(step.assignedTo, decision.decider)) {
        throw new Error("The decision no longer belongs to the assigned actor");
      }
      await this.requireCaseActor(run, step, decision.decider);
      const extra: Record<string, unknown> = {
        decision: decision.verdict === "approve" ? "approved" : "rejected",
        comment: decision.comment ?? (step.input?.comment as string | undefined) ?? "",
      };
      if (businessId) {
        extra.run_id = businessId;
      }
      const input = await this.bindCaseInput(run, step, extra);
      const execution = this.stepExecution(run, step, decision.decider);
      const matchingCredential =
        actorCredential && samePrincipal(actorCredential.principal, decision.decider)
          ? actorCredential.credential
          : undefined;
      const output = await this.provider.execute(
        step.capabilityRef,
        input,
        decision.decider,
        execution,
        matchingCredential,
      );
      await this.bindActionTarget(run, output);
      if (decision.verdict === "approve") {
        await this.ledger.finishStep(step.id, output);
      } else {
        const reason = `Rejected by ${decision.decider}${decision.comment ? `: ${decision.comment}` : ""}`;
        await this.ledger.rejectStep(step.id, output, reason);
        await this.ledger.failRun(run.id, reason);
      }
    } catch (error) {
      await this.ledger.failStep(step.id, messageOf(error));
    }
  }

  /**
   * Execute a fixed step when the step's actor is present; otherwise pause it in `waiting` so the
   * actor can see it in the run details and inbox and resume it with their own credential.
   */
  private async runFixed(
    run: RunRecord,
    step: StepRecord,
    actorCredential?: ActorCredential,
  ): Promise<boolean> {
    if (!step.capabilityRef) {
      await this.ledger.failStep(step.id, `Step ${step.stepRef} has no capability`);
      return true;
    }
    const actor = this.executorOf(run, step);
    const matchingCredential =
      actorCredential && samePrincipal(actorCredential.principal, actor)
        ? actorCredential.credential
        : undefined;
    if (!matchingCredential) {
      if (step.status === "ready") {
        await this.ledger.waitFixedStep(step.id, actor);
        await this.ledger.updateCaseStep(run.id, step.stepRef, actor);
        return true;
      }
      return false;
    }
    if (!(await this.ledger.claimStep(step.id))) return false;
    try {
      await this.requireCaseActor(run, step, actor);
      const input = await this.bindCaseInput(run, step, {});
      const execution = this.stepExecution(run, step, actor);
      const output = await this.provider.execute(
        step.capabilityRef,
        input,
        actor,
        execution,
        matchingCredential,
      );
      await this.bindActionTarget(run, output);
      await this.ledger.finishStep(step.id, output);
    } catch (error) {
      await this.ledger.failStep(step.id, messageOf(error));
    }
    return true;
  }

  private stepExecution(run: RunRecord, step: StepRecord, actor: string): WorkflowStepExecution {
    if (!run.templateVersion) throw new Error("The run has no frozen workflow version");
    return {
      runId: run.id,
      workflowId: run.templateRef.slice("workflow:".length),
      version: run.templateVersion,
      stepNo: Number(step.stepRef.slice(1)),
      actor,
      targets: run.actsOn,
    };
  }

  private async bindActionTarget(run: RunRecord, output: unknown): Promise<void> {
    if (run.actsOn.length > 0 || output === null || typeof output !== "object") return;
    const result = output as Record<string, unknown>;
    const targetClass =
      typeof result.targetClass === "string" ? result.targetClass.trim() : "";
    const targetIdValue = result.targetId ?? result.run_id ?? result.id;
    const targetId = typeof targetIdValue === "string" ? targetIdValue.trim() : "";
    if (!targetClass || !targetId) return;
    await this.ledger.bindActsOn(run.id, { targetClass, targetId });
  }

  private async bindCaseInput(
    run: RunRecord,
    step: StepRecord,
    base: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    const input = { ...(step.input ?? {}), ...base };
    const found = await this.ledger.getCase(run.id);
    if (!found) return input;
    for (const [target, source] of Object.entries(step.inputBindings ?? {})) {
      const path = source.startsWith("payload.") ? source.slice("payload.".length) : source;
      let value: unknown = found.payload;
      for (const key of path.split(".")) value = (value as Record<string, unknown> | undefined)?.[key];
      if (value !== undefined) input[target] = value;
    }
    for (const key of step.locked ?? []) {
      const value = found.payload[key];
      if (value !== undefined) input[key] = value;
    }
    return input;
  }

  private async requireCaseActor(run: RunRecord, step: StepRecord, actor: string): Promise<void> {
    if (!step.caseScoped) return;
    const found = await this.ledger.getCase(run.id);
    if (!found) throw new Error("Case is missing for a case-scoped step");
    if (found.status !== "open") throw new Error(`Case is ${found.status}, not open`);
    const decidedByActor =
      step.decider === "human" && step.decision?.decider === actor;
    if (
      actor !== found.requester &&
      actor !== found.assignee &&
      actor !== step.assignedTo &&
      !decidedByActor
    ) {
      throw new Error(`Case is not assigned to ${actor}`);
    }
  }

  private async settle(runId: string): Promise<RunRecord> {
    const run = await this.ledger.getRun(runId);
    if (!run) throw new Error(`Run not found: ${runId}`);

    const failed = run.steps.some((step) => step.status === "failed");
    const allDone = run.steps.every((step) => step.status === "done" || step.status === "skipped");
    const waiting = run.steps.some((step) => step.status === "waiting");
    const routing = run.steps.some((step) => step.status === "routing");
    const running = run.steps.some((step) => step.status === "running");
    const ready = run.steps.some((step) => step.status === "ready");

    const status: RunRecord["status"] =
      run.error || failed
        ? "failed"
        : allDone
          ? "completed"
          : routing
            ? "routing"
            : waiting
              ? "waiting"
              : running || ready
                ? "running"
                : "failed";

    if (status !== run.status) {
      await this.ledger.setRunStatus(runId, status);
    }
    const fresh = await this.ledger.getRun(runId);
    if (!fresh) throw new Error(`Run not found: ${runId}`);
    if (status === "failed" && !failed) {
      throw new Error(`Run ${runId} has no runnable step`);
    }
    return fresh;
  }
}

function messageOf(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}
