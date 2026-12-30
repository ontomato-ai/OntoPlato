import { samePrincipal } from "./assignment.js";
import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";
import type {
  DomainSubject,
  PlatformCredential,
  RunRecord,
  StepActorPolicy,
  StepCandidatesResult,
  StepRecord,
  WorkItemRecord,
  WorkflowStepExecution,
} from "./types.js";
import {
  completionOutcome,
  materializeWorkItems,
  requireBackgroundExecutionIdentity,
  transitionMatches,
  type EligibleSource,
  type TaskNode,
} from "./workflow-model.js";

export interface ActorCredential {
  credential: PlatformCredential;
  principal: string;
  userId?: string;
}

type ExecutionCredentialProvider = Pick<OntomatoProvider, "runCredential" | "workflowExecutionCredential">;

function matchesCredential(supplied: ActorCredential | undefined, member: string): supplied is ActorCredential {
  return supplied !== undefined && (samePrincipal(supplied.principal, member) || supplied.userId === member);
}

export async function nodeExecutionCredential(
  provider: ExecutionCredentialProvider,
  run: RunRecord,
  node: TaskNode,
  supplied?: ActorCredential,
): Promise<ActorCredential> {
  const identity = requireBackgroundExecutionIdentity(node.executionIdentity);
  if (typeof identity === "object") {
    const { workflowId, version } = modelStepCoordinates(run, node);
    return provider.workflowExecutionCredential(workflowId, version, node.id);
  }
  if (identity === "requester" && matchesCredential(supplied, run.requester)) return supplied;
  return provider.runCredential({ runId: run.id, purpose: identity });
}

export class Engine {
  constructor(
    private readonly ledger: Ledger,
    private readonly provider: Pick<OntomatoProvider, "execute" | "closeRegistration"> & ExecutionCredentialProvider &
      Partial<
        Pick<
          OntomatoProvider,
          "resolveRuleActor" | "stepCandidates" | "resolveAgentActor" | "stepCredential"
          | "requireApproval"
        >
      >,
  ) {}

  /**
   * Advance a run as far as the current caller's identity and step state allow.
   *
   * Fixed steps execute only when the step's executor matches the current caller's verified
   * credential; otherwise they pause in `waiting` (assigned to the required actor) until that
   * actor resumes the run via `POST /runs/:id/tick`. Human steps wait for a decision; model steps
   * fail explicitly.
   */
  async tick(runId: string, credential?: ActorCredential): Promise<RunRecord> {
    const lock = (this.ledger as Partial<Pick<Ledger, "withRunLock">>).withRunLock;
    const advance = async () => {
      const run = await this.tickUnlocked(runId, credential);
      if (isTerminalRun(run.status)) await this.provider.closeRegistration({ runId });
      return run;
    };
    if (typeof lock !== "function") return advance();
    return await (lock.call(this.ledger, runId, advance) as Promise<RunRecord>);
  }

  private async tickUnlocked(runId: string, actorCredential?: ActorCredential): Promise<RunRecord> {
    const initial = await this.ledger.getRun(runId);
    if (!initial) throw new Error(`Run not found: ${runId}`);
    if (initial.model) return this.tickModel(runId, initial, actorCredential);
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
   * Advance a canonical v2 model. Unlike the legacy Step projection, this path
   * owns node activations and work items directly.
   */
  private async tickModel(
    runId: string,
    initial: RunRecord,
    credential?: ActorCredential,
  ): Promise<RunRecord> {
    if (initial.status === "pending") await this.ledger.setRunStatus(runId, "running");

    for (let guard = 0; guard < 500; guard += 1) {
      let run = (await this.ledger.getRun(runId))!;
      if (isTerminalRun(run.status)) return run;
      let progressed = false;

      for (const nodeInstance of run.nodes.filter((node) => node.status === "ready")) {
        const node = run.model?.nodes.find((candidate) => candidate.id === nodeInstance.nodeId);
        if (!node) {
          await this.ledger.setNodeStatus(runId, nodeInstance.id, "failed", {
            error: `Node ${nodeInstance.nodeId} is absent from the frozen model`,
          });
          progressed = true;
          continue;
        }
        if (node.wait) {
          const wakeAt = new Date(
            Date.now() + node.wait.durationSeconds * 1000,
          ).toISOString();
          await this.ledger.setNodeStatus(runId, nodeInstance.id, "waiting", {
            input: { ...nodeInstance.input, wakeAt },
          });
          progressed = true;
          continue;
        }
        const items = run.workItems.filter((item) => item.nodeInstanceId === nodeInstance.id);
        if (items.length === 0) {
          try {
            await this.materializeNode(run, node, nodeInstance.id, credential?.credential);
          } catch (error) {
            await this.ledger.setNodeStatus(runId, nodeInstance.id, "failed", {
              error: messageOf(error),
            });
          }
          progressed = true;
          continue;
        }
        if (node.performer === "service") {
          await this.ledger.setNodeStatus(runId, nodeInstance.id, "running");
          const item = items[0]!;
          await this.executeServiceItem(run, node, item, credential);
          progressed = true;
          continue;
        }
        if (node.performer === "human") {
          await this.ledger.setNodeStatus(runId, nodeInstance.id, "waiting");
          if (node.caseScoped) {
            const actor = items.find((item) => item.actor)?.actor ?? null;
            await this.ledger.updateCaseStep(runId, node.id, actor);
          }
          progressed = true;
          continue;
        }
        if (node.performer === "agent" && node.agent) {
          await this.ledger.setNodeStatus(runId, nodeInstance.id, "routing");
          await this.ledger.queueAgentExecution(
            run.id,
            nodeInstance.id,
            items[0]!.id,
            node.agent,
          );
          progressed = true;
          continue;
        }
        await this.ledger.setNodeStatus(runId, nodeInstance.id, "failed", {
          error: `Provider-target Agent execution is not implemented for node ${node.id}`,
        });
        progressed = true;
      }

      run = (await this.ledger.getRun(runId))!;
      for (const item of run.workItems.filter((candidate) => candidate.status === "submitted")) {
        const node = run.model?.nodes.find((candidate) => candidate.id === item.nodeId);
        if (!node) {
          await this.ledger.failWorkItem(runId, item.id, `Node ${item.nodeId} is missing`);
          progressed = true;
          continue;
        }
        await this.executeHumanItem(run, node, item, credential);
        progressed = true;
      }

      run = (await this.ledger.getRun(runId))!;
      const evaluated = await this.evaluateOpenNodes(run);
      progressed ||= evaluated > 0;

      run = (await this.ledger.getRun(runId))!;
      const promoted = await this.promotePendingNodes(run);
      progressed ||= promoted > 0;

      const settled = await this.settleModel(runId);
      if (isTerminalRun(settled.status)) return settled;
      if (!progressed && promoted === 0) return settled;
    }

    throw new Error(`Run ${runId} exceeded the model execution guard`);
  }

  private async materializeNode(
    run: RunRecord,
    node: TaskNode,
    nodeInstanceId: string,
    credential?: PlatformCredential,
  ): Promise<void> {
    const base = this.nodeInput(run, node);
    const actor = node.actor;
    if (!actor) {
      await this.ledger.addWorkItems(run.id, nodeInstanceId, [{
        key: node.id,
        nodeId: node.id,
        performer: node.performer,
        actor: null,
        input: base,
      }]);
      return;
    }

    const expression = eligibleExpression(actor.eligible);
    const resolvedCandidates = await this.candidates(run, node, actor.eligible);
    const candidates = resolvedCandidates.candidates;
    const assignments = recordOf(run.runtimeInputs.assignments);
    const selected = assignments[node.id] ? [String(assignments[node.id])] : [];

    if (actor.expansion.kind === "none" && selected.length === 0) {
      if (actor.selector.kind === "rule") {
        selected.push(await this.resolveRuleActor(run, node, resolvedCandidates, credential));
      } else if (actor.selector.kind === "agent") {
        selected.push(await this.resolveAgentActor(run, node, candidates, expression, credential));
      }
    }
    if (selected.length === 0) {
      if (actor.eligible.kind === "requester") {
        selected.push(run.requester);
      } else if (actor.eligible.kind === "principal") {
        if (candidates.length > 0) {
          selected.push(candidates[0]!.loginCode);
        } else {
          throw new Error(`Principal ${actor.eligible.id} is not an active member of this domain`);
        }
      }
    }

    const items = actor.expansion.kind === "items"
      ? this.itemsFor(run, node)
      : actor.expansion.kind === "outcomes"
        ? this.outcomesFor(run, node)
        : undefined;
    if (selected.length > 0 && candidates.length > 0) {
      const candidateNames = new Set(candidates.map((subject) => subject.loginCode.toLowerCase()));
      const outside = selected.find((principal) => !candidateNames.has(principal.toLowerCase()));
      if (outside) {
        throw new Error(`Selected principal ${outside} is outside node ${node.id}'s eligible set`);
      }
    }

    let descriptors;
    try {
      descriptors = materializeWorkItems(node, {
        actors: candidates.map((subject) => subject.loginCode),
        selectedActors: selected,
        items,
        outcomes: items,
      });
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      const empty =
        actor.expansion.kind !== "none" &&
        (actor.expansion.kind === "actors"
          ? candidates.length === 0
          : (items?.length ?? 0) === 0);
      if (!empty) throw error;
      const policy = node.emptyPolicy ?? (actor.expansion.kind === "actors" ? "fail" : "skip");
      if (policy === "skip") {
        await this.ledger.setNodeStatus(run.id, nodeInstanceId, "completed", {
          outcome: "approved",
          output: [],
        });
        await this.recordNodeTransitions(run, node, nodeInstanceId, "approved", []);
        return;
      }
      if (policy === "block") {
        await this.ledger.setNodeStatus(run.id, nodeInstanceId, "waiting", {
          error: message,
        });
        return;
      }
      await this.ledger.setNodeStatus(run.id, nodeInstanceId, "failed", {
        error:
          policy === "fail"
            ? `Node ${node.id} expanded to no work items`
            : message,
      });
      return;
    }

    if (descriptors.length === 0) {
      const policy = node.emptyPolicy ?? (actor.expansion.kind === "actors" ? "fail" : "skip");
      await this.ledger.setNodeStatus(
        run.id,
        nodeInstanceId,
        policy === "skip" ? "completed" : policy === "block" ? "waiting" : "failed",
        policy === "skip"
          ? { outcome: "approved", output: [] }
          : { error: `Node ${node.id} expanded to no work items` },
      );
      if (policy === "skip") {
        await this.recordNodeTransitions(run, node, nodeInstanceId, "approved", []);
      }
      return;
    }

    const expiresAt = node.timeout
      ? new Date(Date.now() + node.timeout.afterSeconds * 1000).toISOString()
      : null;
    await this.ledger.addWorkItems(
      run.id,
      nodeInstanceId,
      descriptors.map((descriptor) => {
        const expansionValue =
          descriptor.itemKey
            ? items?.find((item) => item.id === descriptor.itemKey)?.value
            : descriptor.outcomeKey
              ? items?.find((item) => item.id === descriptor.outcomeKey)?.value
              : null;
        return {
          key: descriptor.key,
          nodeId: node.id,
          performer: descriptor.performer,
          actor: descriptor.actor,
          itemKey: descriptor.itemKey,
          outcomeKey: descriptor.outcomeKey,
          expiresAt: descriptor.performer === "human" ? expiresAt : null,
          input: {
            ...base,
            ...(isRecord(expansionValue) ? expansionValue : {}),
            ...(descriptor.itemKey ? { itemKey: descriptor.itemKey } : {}),
            ...(descriptor.outcomeKey ? { outcomeKey: descriptor.outcomeKey } : {}),
            ...(expansionValue !== null && expansionValue !== undefined
              ? { expansionValue }
              : {}),
          },
        };
      }),
    );
  }

  private async executeServiceItem(
    run: RunRecord,
    node: TaskNode,
    item: WorkItemRecord,
    credential?: ActorCredential,
  ): Promise<void> {
    if (!(await this.ledger.beginWorkItem(run.id, item.id, ["assigned", "available"]))) return;
    try {
      const { principal: actor, credential: key } = await nodeExecutionCredential(this.provider, run, node, credential);
      const execution = this.modelExecution(run, node, item, actor);
      const output = await this.provider.execute(
        node.capability,
        item.input,
        actor,
        execution,
        key,
      );
      await this.bindActionTarget(run, output);
      await this.ledger.finishWorkItem(run.id, item.id, output);
    } catch (error) {
      await this.ledger.failWorkItem(run.id, item.id, messageOf(error));
    }
  }

  private async executeHumanItem(
    run: RunRecord,
    node: TaskNode,
    item: WorkItemRecord,
    credential?: ActorCredential,
  ): Promise<void> {
    const decision = item.decision;
    if (!decision) {
      await this.ledger.failWorkItem(run.id, item.id, "Human work item has no decision");
      return;
    }
    if (!(await this.ledger.beginWorkItem(run.id, item.id, ["submitted"]))) return;
    try {
      if (item.actor && !samePrincipal(item.actor, decision.decider)) {
        throw new Error("The decision no longer belongs to the work item actor");
      }
      const { principal: actor, credential: key } = await this.decisionCredential(run, item.id, decision.decider, credential);
      const execution = this.modelExecution(run, node, item, actor);
      const input = {
        ...item.input,
        decision: decision.verdict === "approve" ? "approved" : "rejected",
        comment: decision.comment ?? String(item.input.comment ?? ""),
      };
      const output = await this.provider.execute(
        node.capability,
        input,
        actor,
        execution,
        key,
      );
      await this.bindActionTarget(run, output);
      await this.ledger.finishWorkItem(run.id, item.id, output);
    } catch (error) {
      await this.ledger.failWorkItem(run.id, item.id, messageOf(error));
    }
  }

  private async evaluateOpenNodes(run: RunRecord): Promise<number> {
    let changed = 0;
    for (const nodeInstance of run.nodes.filter(
      (node) =>
        node.status === "running" ||
        node.status === "waiting" ||
        node.status === "routing",
    )) {
      const node = run.model?.nodes.find((candidate) => candidate.id === nodeInstance.nodeId);
      if (!node) continue;
      if (node.wait) {
        const wakeAt = Date.parse(String(nodeInstance.input.wakeAt ?? ""));
        if (!Number.isFinite(wakeAt)) {
          await this.ledger.setNodeStatus(run.id, nodeInstance.id, "failed", {
            error: `Wait node ${node.id} has no valid wakeAt`,
          });
          changed += 1;
          continue;
        }
        if (wakeAt > Date.now()) continue;
        await this.ledger.setNodeStatus(run.id, nodeInstance.id, "completed", {
          outcome: "approved",
          output: { wakeAt },
        });
        await this.recordNodeTransitions(run, node, nodeInstance.id, "approved", []);
        changed += 1;
        continue;
      }
      let items = run.workItems.filter((item) => item.nodeInstanceId === nodeInstance.id);
      if (items.length === 0) continue;
      const now = Date.now();
      const expiredIds = items
        .filter(
          (item) =>
            item.expiresAt !== null &&
            Date.parse(item.expiresAt) <= now &&
            ["available", "assigned", "ready"].includes(item.status),
        )
        .map((item) => item.id);
      if (expiredIds.length > 0) {
        await this.ledger.expireWorkItems(run.id, nodeInstance.id, expiredIds, new Date(now));
        items = (await this.ledger.getRun(run.id))!.workItems.filter(
          (item) => item.nodeInstanceId === nodeInstance.id,
        );
        changed += 1;
      }
      if (items.every((item) => !isTerminalWorkItem(item.status))) continue;
      const states = items.map((item) =>
        item.status === "completed"
          ? "done" as const
          : item.status === "timed_out"
            ? "timed_out" as const
            : item.status === "rejected" || item.status === "failed"
            ? "failed" as const
            : "pending" as const,
      );
      const outcome = completionOutcome(node, states);
      if (outcome === "pending") continue;
      if (
        outcome === "timed_out" ||
        (node.completionPolicy !== "all" && node.completionPolicy !== "manual")
      ) {
        await this.ledger.cancelOpenWorkItems(
          run.id,
          nodeInstance.id,
          items
            .filter((item) => isTerminalWorkItem(item.status))
            .map((item) => item.id),
        );
      }
      const fresh = (await this.ledger.getRun(run.id))!;
      const outputs = fresh.workItems
        .filter((item) => item.nodeInstanceId === nodeInstance.id && isTerminalWorkItem(item.status))
        .map((item) => ({
          workItemId: item.id,
          key: item.key,
          actor: item.actor,
          itemKey: item.itemKey,
          outcomeKey: item.outcomeKey,
          status: item.status,
          decision: item.decision,
          output: item.output,
        }));
      await this.ledger.setNodeStatus(run.id, nodeInstance.id, "completed", {
        outcome,
        output: outputs,
      });
      await this.recordNodeTransitions(run, node, nodeInstance.id, outcome, outputs);
      changed += 1;
    }
    return changed;
  }

  private async recordNodeTransitions(
    run: RunRecord,
    node: TaskNode,
    nodeInstanceId: string,
    outcome: "approved" | "rejected" | "timed_out",
    outputs: unknown[],
  ): Promise<void> {
    if (!run.model) return;
    const fromTransitions = run.model.transitions.filter((candidate) => candidate.from === node.id);
    const context = {
      outcome,
      output: outputs.map((item) =>
        item !== null && typeof item === "object" && "output" in item
          ? (item as { output: unknown }).output
          : item),
    };
    const compatible = fromTransitions.filter((transition) =>
      (outcome === "approved" &&
        (transition.outcome === "completed" || transition.outcome === "approved")) ||
      (outcome === "rejected" && transition.outcome === "rejected") ||
      (outcome === "timed_out" && transition.outcome === "timed_out"),
    );
    const unconditional = compatible.filter(
      (transition) => !transition.isDefault && !transition.guard,
    );
    const matching = compatible.filter(
      (transition) =>
        !transition.isDefault
        && transition.guard
        && transitionMatches(transition.guard, context),
    );
    const highestPriority = Math.max(...matching.map((transition) => transition.priority));
    const chosen = matching.length > 0
      ? matching.filter((transition) => transition.priority === highestPriority)
      : unconditional.length > 0
        ? unconditional
        : compatible.filter((transition) => transition.isDefault);
    if (compatible.length > 0 && chosen.length === 0) {
      await this.ledger.failRun(
        run.id,
        `No transition from ${node.id} matched outcome ${outcome}`,
      );
      return;
    }
    const activeKeys = new Set(chosen.map((transition) =>
      `${transition.to}:${transition.outcome}`));
    for (const transition of fromTransitions) {
      const isActive =
        activeKeys.has(`${transition.to}:${transition.outcome}`);
      await this.ledger.recordTransition(
        run.id,
        nodeInstanceId,
        node.id,
        transition.to,
        transition.outcome,
        isActive ? "active" : "dead",
      );
      if (isActive) {
        const target = run.model.nodes.find((candidate) => candidate.id === transition.to);
        if (target) {
          await this.ledger.enterNode(run.id, target, {}, "pending");
        }
      }
    }
  }

  private async promotePendingNodes(run: RunRecord): Promise<number> {
    if (!run.model) return 0;
    let changed = 0;
    for (const instance of run.nodes.filter((node) => node.status === "pending")) {
      const node = run.model.nodes.find((candidate) => candidate.id === instance.nodeId);
      if (!node) continue;
      const configured = run.model.transitions.filter((transition) => transition.to === node.id);
      if (configured.length === 0) {
        await this.ledger.setNodeStatus(run.id, instance.id, "ready");
        changed += 1;
        continue;
      }
      const latestInstanceByNode = new Map<string, RunRecord["nodes"][number]>();
      for (const candidate of run.nodes) {
        const current = latestInstanceByNode.get(candidate.nodeId);
        if (!current || candidate.round > current.round) {
          latestInstanceByNode.set(candidate.nodeId, candidate);
        }
      }
      const incoming = run.transitions.filter(
        (transition) =>
          transition.toNodeId === node.id
          && latestInstanceByNode.get(transition.fromNodeId)?.id === transition.fromInstanceId,
      );
      const predecessors = new Set(configured.map((transition) => transition.from));
      const resolved = new Set(incoming.map((transition) => transition.fromNodeId));
      const active = new Set(
        incoming
          .filter((transition) => transition.status === "active")
          .map((transition) => transition.fromNodeId),
      );
      const joinPolicy = node.joinPolicy ?? "all";
      if (joinPolicy === "any" && active.size > 0) {
        await this.ledger.setNodeStatus(run.id, instance.id, "ready");
        changed += 1;
      } else if (
        joinPolicy === "all"
        && [...predecessors].every((predecessor) => resolved.has(predecessor))
      ) {
        await this.ledger.setNodeStatus(
          run.id,
          instance.id,
          [...predecessors].every((predecessor) => active.has(predecessor)) ? "ready" : "skipped",
        );
        changed += 1;
      }
    }
    return changed;
  }

  private async settleModel(runId: string): Promise<RunRecord> {
    const run = (await this.ledger.getRun(runId))!;
    const failed =
      run.nodes.some((node) => node.status === "failed") ||
      run.workItems.some((item) => item.status === "failed");
    const routing = run.nodes.some((node) => node.status === "routing");
    const waiting = run.nodes.some((node) => node.status === "waiting");
    const running = run.nodes.some(
      (node) => node.status === "ready" || node.status === "running",
    );
    const pending = run.nodes.some((node) => node.status === "pending");
    const unresolved = run.workItems.some(
      (item) =>
        !isTerminalWorkItem(item.status) &&
        !["available", "assigned", "ready"].includes(item.status),
    );
    const status: RunRecord["status"] = failed
      ? "failed"
      : routing
        ? "routing"
        : waiting
        ? "waiting"
        : running
          ? "running"
          : pending
            ? "waiting"
            : unresolved
              ? "waiting"
              : "completed";
    if (status !== run.status) await this.ledger.setRunStatus(runId, status);
    return (await this.ledger.getRun(runId))!;
  }

  private nodeInput(run: RunRecord, node: TaskNode): Record<string, unknown> {
    const variables = recordOf(run.runtimeInputs.variables);
    const nodeInputs = recordOf(run.runtimeInputs.nodeInputs);
    const supplied = recordOf(nodeInputs[node.id]);
    return { ...variables, ...node.input, ...supplied };
  }

  private itemsFor(
    run: RunRecord,
    node: TaskNode,
  ): Array<{ id: string; owner?: string; value?: unknown }> {
    const actor = node.actor;
    if (!actor || actor.expansion.kind !== "items") return [];
    const source = actor.expansion.source;
    const fromVariables = run.runtimeInputs[source];
    const fromInputs = recordOf(run.runtimeInputs.nodeInputs)[node.id];
    const candidate = Array.isArray(fromVariables)
      ? fromVariables
      : isRecord(fromInputs) && Array.isArray(fromInputs[source])
        ? fromInputs[source]
        : Array.isArray(run.runtimeInputs.items)
          ? run.runtimeInputs.items
          : [];
    return candidate.flatMap((value) => {
      if (!isRecord(value)) return [];
      const id = String(value.id ?? value.itemKey ?? "").trim();
      if (!id) return [];
      return [{
        id,
        owner: typeof value.owner === "string" ? value.owner : undefined,
        value,
      }];
    });
  }

  private outcomesFor(
    run: RunRecord,
    node: TaskNode,
  ): Array<{ id: string; owner?: string; value?: unknown }> {
    const actor = node.actor;
    if (!actor || actor.expansion.kind !== "outcomes") return [];
    const { sourceNode, selection } = actor.expansion;
    return run.workItems
      .filter((item) => item.nodeId === sourceNode && isTerminalWorkItem(item.status))
      .filter((item) => {
        const approved = item.decision?.verdict === "approve" || item.status === "completed";
        const rejected = item.decision?.verdict === "reject" || item.status === "rejected";
        return selection === "all" || (selection === "approved" ? approved : rejected);
      })
      .map((item) => {
        const owner =
          typeof item.input.sourceActor === "string"
            ? item.input.sourceActor
            : item.actor ?? undefined;
        return {
          id: item.itemKey ?? item.id,
          owner,
          value: {
            sourceWorkItemId: item.id,
            sourceActor: owner,
            sourceItemKey: item.itemKey,
            decision: item.decision,
            output: item.output,
          },
        };
      });
  }

  private async candidates(
    run: RunRecord,
    node: TaskNode,
    eligible: EligibleSource,
  ): Promise<{ degraded: boolean; candidates: DomainSubject[] }> {
    if (eligible.kind === "requester") {
      return {
        degraded: false,
        candidates: [{
          id: run.requester,
          loginCode: run.requester,
          displayName: run.requester,
          roleIds: [],
        }],
      };
    }
    if (eligible.kind === "itemOwner" || eligible.kind === "outcomeOwner") {
      return { degraded: false, candidates: [] };
    }
    if (!this.provider.stepCandidates) {
      if (eligible.kind === "principal") {
        return {
          degraded: true,
          candidates: [{
            id: eligible.id,
            loginCode: eligible.id,
            displayName: eligible.id,
            roleIds: [],
          }],
        };
      }
      if (eligible.kind === "any") return { degraded: true, candidates: [] };
      throw new Error(`Candidate resolution is unavailable for ${eligible.kind}`);
    }
    const { workflowId, version } = modelStepCoordinates(run, node);
    const result = await this.provider.stepCandidates(workflowId, version, node.id);
    if (
      eligible.kind === "role" &&
      !result.degraded &&
      result.roleCode?.toUpperCase() !== eligible.roleCode.toUpperCase()
    ) {
      throw new Error("The workflow node's eligible role does not match its published step role");
    }
    return {
      degraded: result.degraded,
      candidates: result.candidates.map((subject) => ({ ...subject, roleIds: [] })),
    };
  }

  private async resolveRuleActor(
    run: RunRecord,
    node: TaskNode,
    candidateResult: Pick<StepCandidatesResult, "eligibleKind" | "degraded" | "candidates">,
    credential?: PlatformCredential,
  ): Promise<string> {
    const actor = node.actor!;
    if (!this.provider.resolveRuleActor) {
      throw new Error(`Rule selector on node ${node.id} is unavailable`);
    }
    const policy = selectorPolicy(actor);
    const resolved = await this.provider.resolveRuleActor(
      policy,
      {
        ...modelStepCoordinates(run, node),
        nodeId: node.id,
        runId: run.id,
        templateRef: run.templateRef,
        requester: run.requester,
        stepId: node.id,
        stepRef: node.id,
        roleCode:
          actor.eligible.kind === "role" ? actor.eligible.roleCode : null,
        businessRef: run.actsOn[0]
          ? {
              className: run.actsOn[0].targetClass,
              targetId: run.actsOn[0].targetId,
            }
          : null,
        candidateResult: {
          ...candidateResult,
          eligibleKind: actor.eligible.kind,
        },
      },
      policy.executionPrincipalId ? undefined
        : credential ?? (await this.provider.runCredential({ runId: run.id, purpose: "requester" })).credential,
    );
    return resolved.principal;
  }

  private async resolveAgentActor(
    run: RunRecord,
    node: TaskNode,
    candidates: DomainSubject[],
    expression: string | null,
    credential?: PlatformCredential,
  ): Promise<string> {
    const actor = node.actor!;
    if (!this.provider.resolveAgentActor) {
      throw new Error(`Agent selector on node ${node.id} is unavailable`);
    }
    const policy = selectorPolicy(actor);
    if (policy.executionPrincipalId) {
      if (!this.provider.stepCredential) throw new Error("Step credential resolution is unavailable");
      const { workflowId, version } = modelStepCoordinates(run, node);
      credential = await this.provider.stepCredential(workflowId, version, node.id);
    }
    credential ??= (await this.provider.runCredential({ runId: run.id, purpose: "requester" })).credential;
    const resolved = await this.provider.resolveAgentActor(policy, {
      runId: run.id,
      stepId: node.id,
      stepRef: node.id,
      requester: run.requester,
      roleCode:
        expression?.startsWith("role:")
          ? expression.slice("role:".length)
          : null,
      candidates,
      businessRef: run.actsOn[0]
        ? {
            className: run.actsOn[0].targetClass,
            targetId: run.actsOn[0].targetId,
          }
        : null,
    }, credential);
    return resolved.principal;
  }

  private modelExecution(
    run: RunRecord,
    node: TaskNode,
    item: WorkItemRecord,
    actor: string,
  ): WorkflowStepExecution {
    return {
      runId: run.id,
      ...modelStepCoordinates(run, node),
      actor,
      nodeId: node.id,
      workItemId: item.id,
      targets: run.actsOn,
    };
  }

  private async decisionCredential(
    run: RunRecord,
    item: string,
    decider: string,
    supplied?: ActorCredential,
  ): Promise<ActorCredential> {
    if (matchesCredential(supplied, decider)) return supplied;
    return this.provider.runCredential({ runId: run.id, workItemId: item });
  }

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
      const { credential: matchingCredential, principal } =
        await this.decisionCredential(run, step.id, decision.decider, actorCredential);
      const execution = this.stepExecution(run, step, principal);
      if (await this.provider.requireApproval?.(step.capabilityRef, run, step, matchingCredential) === false) {
        const reason = `Rejected by ${decision.decider}${decision.comment ? `: ${decision.comment}` : ""}`;
        await this.ledger.rejectStep(step.id, null, reason);
        await this.ledger.failRun(run.id, reason);
        return;
      }
      const output = await this.provider.execute(
        step.capabilityRef,
        input,
        principal,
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
    if (!(await this.ledger.claimStep(step.id))) return false;
    try {
      const executor = this.executorOf(run, step);
      const resolved = matchesCredential(actorCredential, executor)
        ? actorCredential
        : !step.executor || step.executor === "requester"
          ? await this.provider.runCredential({ runId: run.id, purpose: "requester" })
          : await this.provider.workflowExecutionCredential(
            run.templateRef.slice("workflow:".length), run.templateVersion!, Number(step.stepRef.slice(1)),
          );
      const { credential: matchingCredential, principal: actor } = resolved;
      await this.requireCaseActor(run, step, actor);
      const input = await this.bindCaseInput(run, step, {});
      const execution = this.stepExecution(run, step, actor);
      await this.provider.requireApproval?.(step.capabilityRef, run, step, matchingCredential);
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

function isTerminalRun(status: RunRecord["status"]): boolean {
  return status === "completed" || status === "failed" || status === "cancelled";
}

function isTerminalWorkItem(status: WorkItemRecord["status"]): boolean {
  return (
    status === "completed" ||
    status === "rejected" ||
    status === "timed_out" ||
    status === "failed" ||
    status === "cancelled"
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function recordOf(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {};
}

function eligibleExpression(eligible: EligibleSource): string | null {
  if (eligible.kind === "role") return `role:${eligible.roleCode}`;
  if (eligible.kind === "principal") return `principal:${eligible.id}`;
  if (eligible.kind === "requester") return "requester";
  return null;
}

export function modelStepCoordinates(
  run: Pick<RunRecord, "model" | "templateRef" | "templateVersion">,
  node: TaskNode,
) {
  if (!run.model) throw new Error("The run has no canonical workflow model");
  return {
    workflowId: run.templateRef.slice("workflow:".length),
    version: run.templateVersion ?? run.model.version,
    stepNo: run.model.nodes.indexOf(node) + 1,
  };
}

function selectorPolicy(actor: NonNullable<TaskNode["actor"]>): StepActorPolicy {
  const selector = actor.selector;
  if (selector.kind === "rule") {
    return {
      mode: "rule",
      metricViewId: selector.metricViewId,
      metricRevision: selector.metricRevision,
      principalField: selector.principalField,
      parameters: selector.parameters,
      parameterBindings: selector.parameterBindings,
      valueMap: selector.valueMap,
      executionPrincipalId: selector.executionPrincipalId,
    };
  }
  if (selector.kind === "agent") {
    return {
      mode: "agent",
      agentId: selector.agentId,
      instruction: selector.instruction,
      executionPrincipalId: selector.executionPrincipalId,
    };
  }
  return { mode: "none" };
}

function messageOf(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}
