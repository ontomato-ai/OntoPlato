import crypto from "node:crypto";
import type { OntomatoProvider } from "./provider.js";
import type {
  CapabilityDescription,
  Decider,
  PlatformCredential,
  RunTemplate,
  StepActorPolicy,
  TemplateStep,
  WorkflowDefinition,
} from "./types.js";

export class CompileError extends Error {}

export interface CompileOptions {
  schemaRef?: string | null;
  credential?: PlatformCredential;
}

/**
 * Compile a published Workflow into a frozen Run template.
 *
 * The compiler is the only place a decider is derived. It never widens an Action's gate:
 * an approve step is human, an action whose approvalMode is human is human, everything else
 * is fixed. A step may declare `decider: "model"` explicitly; nothing else becomes model.
 */
export async function compileWorkflow(
  workflow: WorkflowDefinition,
  provider: Pick<OntomatoProvider, "describe">,
  options: CompileOptions = {},
): Promise<RunTemplate> {
  if (!workflow.id) throw new CompileError("Workflow has no id");
  const source = [...(workflow.steps ?? [])].sort(
    (a, b) => (a.stepNo ?? 0) - (b.stepNo ?? 0),
  );
  if (source.length === 0) throw new CompileError(`Workflow ${workflow.id} has no steps`);

  const seen = new Set<string>();
  const steps: TemplateStep[] = [];

  for (const [index, step] of source.entries()) {
    const stepId = `s${step.stepNo ?? index + 1}`;
    if (seen.has(stepId)) throw new CompileError(`Duplicate step number: ${stepId}`);
    seen.add(stepId);

    if (!step.actionId) throw new CompileError(`Step ${stepId} has no actionId`);
    const capability = `action:${step.actionId}`;
    const described: CapabilityDescription = await provider.describe(
      capability,
      workflow,
      options.credential,
    );

    const decider = deriveDecider(step.decider, step.actionType, described.approvalMode);
    const actorPolicy = normalizeActorPolicy(step.actorPolicy);
    const invocationMode = step.invocationMode ?? "manual";
    const dependsOn = index === 0 ? [] : [`s${source[index - 1]!.stepNo ?? index}`];

    if (decider === "model" && !step.actionId) {
      throw new CompileError(`Model step ${stepId} must declare a skill`);
    }

    steps.push({
      id: stepId,
      ordinal: index + 1,
      decider,
      capability,
      executor: step.executor ?? "requester",
      assignee:
        decider === "human"
          ? step.assignee ?? (step.roleCode ? `role:${step.roleCode}` : "role:any")
          : undefined,
      actorPolicy,
      invocationMode,
      // The compiler records the declared expression only. Whoever is pinned to the step is
      // resolved per run, so it must not leak into the frozen template.
      dependsOn,
      input: step.input ?? {},
      inputBindings: step.inputBindings,
      locked: step.locked,
      caseScoped: step.caseScoped === true,
    });
  }

  const temporary = workflow.temporary === true || workflow.runClassName === "workflow_case";
  const normalized = {
    ref: `workflow:${workflow.id}`,
    version: workflow.version ?? 0,
    schemaRef: options.schemaRef ?? null,
    temporary,
    caseFormSchema: temporary ? workflow.caseFormSchema ?? null : null,
    steps,
  };
  const hash = crypto
    .createHash("sha256")
    .update(JSON.stringify(normalized))
    .digest("hex");

  return {
    ref: normalized.ref,
    version: normalized.version,
    hash: `sha256:${hash}`,
    schemaRef: normalized.schemaRef ?? undefined,
    temporary: normalized.temporary,
    caseFormSchema: normalized.caseFormSchema ?? undefined,
    steps,
  };
}

function normalizeActorPolicy(policy: StepActorPolicy | undefined): StepActorPolicy {
  if (!policy || policy.mode === "none") return { mode: "none" };
  if (policy.mode === "rule") {
    if (!policy.metricViewId || !policy.metricRevision) {
      throw new CompileError("Rule actorPolicy requires metricViewId and metricRevision");
    }
    return {
      mode: "rule",
      metricViewId: policy.metricViewId,
      metricRevision: policy.metricRevision,
      principalField: policy.principalField ?? "principal",
      parameters: policy.parameters ?? {},
      parameterBindings: policy.parameterBindings ?? {},
      valueMap: policy.valueMap ?? {},
      executionPrincipalId: policy.executionPrincipalId?.trim() || undefined,
    };
  }
  if (policy.mode === "agent") {
    if (!policy.agentId) throw new CompileError("Agent actorPolicy requires agentId");
    return {
      mode: "agent",
      executionPrincipalId: policy.executionPrincipalId?.trim() || undefined,
      agentId: policy.agentId,
      instruction: policy.instruction,
    };
  }
  throw new CompileError(`Unknown actorPolicy.mode: ${String(policy.mode)}`);
}

export function deriveDecider(
  declared: Decider | undefined,
  actionType: string | undefined,
  approvalMode: CapabilityDescription["approvalMode"],
): Decider {
  // An explicit model step is the only way to introduce a probabilistic decider.
  if (declared === "model") return "model";
  // A workflow cannot loosen a gate: human stays human even if the step says fixed.
  if (actionType === "approve") return "human";
  if (approvalMode === "human" || approvalMode === "twoKeys") return "human";
  if (declared === "human") return "human";
  return "fixed";
}
