import crypto from "node:crypto";
import type { OntomatoProvider } from "./provider.js";
import type {
  CapabilityDescription,
  Decider,
  PlatformCredential,
  RunTemplate,
  TemplateStep,
  WorkflowDefinition,
} from "./types.js";
import {
  verifyCapabilityGates,
  type ActorRequirement,
  type EligibleSource,
  type ExecutionIdentity,
  type SelectorSpec,
  type TaskNode,
  type WorkflowModel,
} from "./workflow-model.js";

export class CompileError extends Error {}

export interface CompileOptions {
  schemaRef?: string | null;
  credential?: PlatformCredential;
}

/**
 * Compile a published v2 Workflow into a frozen Run template.
 *
 * The public definition is a canonical graph. Derived TemplateSteps remain only
 * as a projection for existing grant and run read models; execution consumes the
 * canonical model and its persisted NodeInstance/WorkItem records.
 */
export async function compileWorkflow(
  workflow: WorkflowDefinition,
  provider: Pick<OntomatoProvider, "describe">,
  options: CompileOptions = {},
): Promise<RunTemplate> {
  if (!workflow.id) throw new CompileError("Workflow has no id");
  if (!workflow.definition) {
    throw new CompileError(
      `Workflow ${workflow.id} has no v2 definition; run the workflow migration before starting it`,
    );
  }

  const model: WorkflowModel = {
    ...workflow.definition,
    ref: `workflow:${workflow.id}`,
    version: workflow.version ?? 0,
  };
  const capabilities = new Map<string, CapabilityDescription>();
  for (const node of model.nodes) {
    if (node.wait) continue;
    capabilities.set(node.capability, await provider.describe(node.capability, workflow, options.credential));
  }
  await verifyCapabilityGates(model, async (ref) => {
    const described = capabilities.get(ref);
    if (!described) throw new CompileError(`Capability was not described: ${ref}`);
    return described;
  });

  const steps = model.nodes.map((node, index) =>
    templateStepFromNode(node, model, index),
  );
  const temporary = workflow.temporary === true || workflow.runClassName === "workflow_case";
  const normalized = {
    ref: model.ref,
    version: model.version,
    schemaRef: options.schemaRef ?? null,
    temporary,
    caseFormSchema: temporary ? workflow.caseFormSchema ?? null : null,
    steps,
    model,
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
    model,
    steps,
  };
}

function templateStepFromNode(
  node: TaskNode,
  model: WorkflowModel,
  index: number,
): TemplateStep {
  const decider: Decider =
    node.performer === "human"
      ? "human"
      : node.performer === "agent"
        ? "model"
        : "fixed";
  return {
    id: node.id,
    ordinal: index + 1,
    decider,
    capability: node.capability,
    executor:
      node.performer === "human" ? "requester" : templateExecutor(node.executionIdentity),
    assignee: node.actor ? templateAssignee(node.actor) : undefined,
    actorPolicy: templateActorPolicy(node.actor?.selector),
    invocationMode: node.invocationMode,
    dependsOn: model.transitions
      .filter((transition) => transition.to === node.id)
      .map((transition) => transition.from),
    input: node.input,
    inputBindings: node.inputBindings,
    locked: node.locked,
    caseScoped: node.caseScoped,
  };
}

function templateExecutor(identity: ExecutionIdentity): string {
  if (identity === "requester" || identity === "triggerExecutor" || identity === "actor") {
    return "requester";
  }
  if (typeof identity === "object" && identity.kind === "principal") return identity.id;
  throw new CompileError(
    `Execution identity ${typeof identity === "string" ? identity : identity.kind} is not supported by the current engine`,
  );
}

function templateAssignee(actor: ActorRequirement): string {
  return assigneeExpression(actor.eligible);
}

function assigneeExpression(source: EligibleSource): string {
  switch (source.kind) {
    case "role":
      return `role:${source.roleCode}`;
    case "principal":
      return `principal:${source.id}`;
    case "requester":
      return "requester";
    case "any":
      return "role:any";
    case "itemOwner":
    case "outcomeOwner":
      return "role:any";
  }
}

function templateActorPolicy(selector: SelectorSpec | undefined) {
  if (!selector || selector.kind === "none" || selector.kind === "explicit") {
    return { mode: "none" as const };
  }
  if (selector.kind === "rule") {
    if (!selector.metricViewId || !selector.metricRevision) {
      throw new CompileError("Rule selector requires metricViewId and metricRevision");
    }
    return {
      mode: "rule" as const,
      metricViewId: selector.metricViewId,
      metricRevision: selector.metricRevision,
      principalField: selector.principalField ?? "principal",
      parameters: selector.parameters ?? {},
      parameterBindings: selector.parameterBindings ?? {},
      valueMap: selector.valueMap ?? {},
      executionPrincipalId: selector.executionPrincipalId,
    };
  }
  if (selector.kind === "agent") {
    if (!selector.agentId) throw new CompileError("Agent selector requires agentId");
    return {
      mode: "agent" as const,
      agentId: selector.agentId,
      instruction: selector.instruction,
      executionPrincipalId: selector.executionPrincipalId,
    };
  }
  throw new CompileError(`Selector ${selector.kind} is not supported by the current engine`);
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
