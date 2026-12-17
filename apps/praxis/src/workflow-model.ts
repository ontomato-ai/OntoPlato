import type {
  CapabilityDescription,
  StepActorPolicy,
  WorkflowActionDefinition,
  WorkflowDefinition,
  WorkflowStep,
} from "./types.js";

export type Performer = "human" | "service" | "agent";
export type Multiplicity = "single" | "perUnit";
export type Dispatch = "assign" | "preset" | "claim";
export type SelectorKind = "none" | "explicit" | "rule" | "agent" | "roundRobin" | "leastLoaded";
export type ActorTiming = "onRunCreate" | "onEnter" | "onClaim";
export type ProductCardinality = "one" | "pool" | "all" | "perItem" | "perOutcome";
export type CompletionPolicy =
  | "singleImmediate"
  | "all"
  | "any"
  | { kind: "quorum"; count: number }
  | { kind: "percentage"; percent: number }
  | "manual";

export type ExecutionIdentity =
  | "actor"
  | "requester"
  | "system"
  | "itemOwner"
  | "outcomeOwner"
  | "triggerExecutor"
  | { kind: "principal"; id: string };

export type EligibleSource =
  | { kind: "any" }
  | { kind: "requester" }
  | { kind: "principal"; id: string }
  | { kind: "role"; roleCode: string }
  | { kind: "itemOwner" }
  | { kind: "outcomeOwner" };

export type Expansion =
  | { kind: "none" }
  | { kind: "actors" }
  | { kind: "items"; source: string }
  | {
      kind: "outcomes";
      sourceNode: string;
      selection: "all" | "approved" | "rejected";
    };

export interface SelectorSpec {
  kind: SelectorKind;
  metricViewId?: string;
  metricRevision?: string;
  principalField?: string;
  parameters?: Record<string, unknown>;
  parameterBindings?: Record<string, string>;
  valueMap?: Record<string, string>;
  executionPrincipalId?: string;
  agentId?: string;
  instruction?: string;
}

export interface ActorRequirement {
  /** Where work items come from. This does not constrain who may perform them. */
  expansion: Expansion;
  /** How many work items each expansion unit produces. */
  multiplicity: Multiplicity;
  /** The hard range of principals that may perform each work item. */
  eligible: EligibleSource;
  dispatch: Dispatch;
  selector: SelectorSpec;
  timing: ActorTiming;
}

export interface NodeAuthorization {
  /** The definition-level role grant, kept separate from actor selection. */
  roleCode?: string;
  scope?: string;
}

export interface AgentTaskConfig {
  id: string;
  instruction: string;
  outputMode?: "text" | "json";
  timeoutMs?: number;
}

export interface WorkItemTimeout {
  /** Time an unhandled WorkItem may remain open before the system times it out. */
  afterSeconds: number;
}

export interface TaskNode {
  kind: "task";
  id: string;
  name: string;
  capability: string;
  performer: Performer;
  actor: ActorRequirement | null;
  /** Required for performer=agent. This names the Agent that performs the WorkItem. */
  agent?: AgentTaskConfig | null;
  invocationMode: "manual" | "automatic";
  executionIdentity: ExecutionIdentity;
  startPolicy: "onEnter";
  completionPolicy: CompletionPolicy;
  joinPolicy?: "all" | "any";
  emptyPolicy?: "skip" | "fail" | "block";
  authorization: NodeAuthorization;
  input: Record<string, unknown>;
  inputBindings?: Record<string, string>;
  locked?: string[];
  caseScoped?: boolean;
  /** A timer wait has no WorkItem; the engine persists wakeAt and resumes through WaitWorker. */
  wait?: { durationSeconds: number } | null;
  /**
   * An SLA on human WorkItems. When the first item expires, the system closes the node and
   * routes the `timed_out` outcome without requiring a human decision.
   */
  timeout?: WorkItemTimeout | null;
}

export interface Transition {
  from: string;
  to: string;
  outcome: "completed" | "approved" | "rejected" | "timed_out";
  priority: number;
  isDefault: boolean;
  guard?: TransitionGuard;
}

export type TransitionGuardOperator =
  | "eq"
  | "neq"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "in"
  | "exists";

/**
 * A deliberately small, data-only condition. The path is a JSON Pointer into
 * { outcome, output }, where output is the terminal WorkItem result collection.
 */
export interface TransitionGuard {
  path: string;
  operator: TransitionGuardOperator;
  value?: unknown;
}

export interface WorkflowModel {
  schema: "ontomato.workflow.v2";
  ref: string;
  version: number;
  nodes: TaskNode[];
  transitions: Transition[];
  startNode: string;
}

export interface WorkflowModelOptions {
  defaultServiceIdentity?: ExecutionIdentity;
}

export type WorkItemState = "available" | "assigned";

export interface WorkItemDescriptor {
  key: string;
  taskId: string;
  state: WorkItemState;
  actor: string | null;
  itemKey?: string;
  outcomeKey?: string;
  performer: Performer;
}

export interface MaterializationInput {
  actors?: readonly string[];
  items?: ReadonlyArray<{ id: string; owner?: string }>;
  outcomes?: ReadonlyArray<{ id: string; owner?: string }>;
  selectedActors?: readonly string[];
}

export interface ExpansionUnit {
  key: string;
  owner?: string;
  itemKey?: string;
  outcomeKey?: string;
  value?: unknown;
}

export class WorkflowModelError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "WorkflowModelError";
  }
}

/**
 * Normalize the legacy ordered step form into the canonical task graph.
 *
 * This is intentionally a compatibility adapter. New workflow definitions will
 * use the same canonical types directly; the current editor and stored steps
 * remain readable while the engine moves to explicit nodes and transitions.
 */
export function compileLegacyWorkflowModel(
  workflow: WorkflowDefinition,
  describe: (ref: string) => Promise<{ approvalMode?: CapabilityDescription["approvalMode"] }>,
  options: WorkflowModelOptions = {},
): Promise<WorkflowModel> {
  return compileLegacyWorkflowModelWithCapabilities(
    workflow,
    async (step) => describe(`action:${requireActionId(step)}`),
    options,
  );
}

export async function compileLegacyWorkflowModelWithCapabilities(
  workflow: WorkflowDefinition,
  describe: (step: WorkflowStep) => Promise<{ approvalMode?: CapabilityDescription["approvalMode"] }>,
  options: WorkflowModelOptions = {},
): Promise<WorkflowModel> {
  const source = [...(workflow.steps ?? [])].sort(
    (a, b) => (a.stepNo ?? 0) - (b.stepNo ?? 0),
  );
  if (source.length === 0) throw new WorkflowModelError(`Workflow ${workflow.id} has no steps`);

  const nodes: TaskNode[] = [];
  const transitions: Transition[] = [];
  for (const [index, step] of source.entries()) {
    const id = stableStepId(step, index);
    const description = await describe(step);
    const performer = performerOf(step, description.approvalMode);
    const node = taskFromLegacyStep(step, id, performer, options, index);
    validateTask(node);
    nodes.push(node);
    if (index > 0) {
      transitions.push({
        from: stableStepId(source[index - 1]!, index - 1),
        to: id,
        outcome: "completed",
        priority: 0,
        isDefault: true,
      });
    }
  }

  return {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${workflow.id}`,
    version: workflow.version ?? 0,
    nodes,
    transitions,
    startNode: nodes[0]!.id,
  };
}

function taskFromLegacyStep(
  step: WorkflowStep,
  id: string,
  performer: Performer,
  options: WorkflowModelOptions,
  _index: number,
): TaskNode {
  const actor = performer === "human" ? actorFromLegacyStep(step) : null;
  return {
    kind: "task",
    id,
    name: step.name ?? id,
    capability: `action:${requireActionId(step)}`,
    performer,
    actor,
    invocationMode: step.invocationMode ?? "manual",
    executionIdentity:
      performer === "human"
        ? "actor"
        : executionIdentityFromLegacyStep(
            step,
            options.defaultServiceIdentity ?? "requester",
          ),
    startPolicy: "onEnter",
    completionPolicy: "singleImmediate",
    authorization: {
      ...(step.roleCode ? { roleCode: step.roleCode } : {}),
      ...(step.scope ? { scope: step.scope } : {}),
    },
    input: step.input ?? {},
    ...(step.inputBindings ? { inputBindings: step.inputBindings } : {}),
    ...(step.locked ? { locked: step.locked } : {}),
    ...(step.caseScoped ? { caseScoped: true } : {}),
  };
}

function actorFromLegacyStep(step: WorkflowStep): ActorRequirement {
  const policy = step.actorPolicy ?? { mode: "none" };
  const eligible = eligibleFromLegacyStep(step, policy);
  const selector = selectorFromLegacyPolicy(policy);
  const declared = step.assignee?.trim();
  const policySelects = policy.mode === "rule" || policy.mode === "agent";

  return {
    expansion: { kind: "none" },
    multiplicity: "single",
    eligible,
    dispatch: policySelects ? "assign" : declared ? "preset" : "claim",
    selector,
    timing: policySelects ? "onEnter" : declared ? "onRunCreate" : "onClaim",
  };
}

function eligibleFromLegacyStep(
  step: WorkflowStep,
  policy: StepActorPolicy,
): EligibleSource {
  const declared = step.assignee?.trim();
  if (declared === "requester") return { kind: "requester" };
  if (declared?.startsWith("principal:")) {
    return { kind: "principal", id: declared.slice("principal:".length) };
  }
  if (declared?.startsWith("role:")) {
    const roleCode = declared.slice("role:".length);
    return roleCode && roleCode !== "any" ? { kind: "role", roleCode } : { kind: "any" };
  }
  if (declared) return { kind: "principal", id: declared };
  if (step.roleCode?.trim()) return { kind: "role", roleCode: step.roleCode.trim() };
  if (policy.mode === "rule" || policy.mode === "agent") return { kind: "any" };
  return { kind: "any" };
}

function selectorFromLegacyPolicy(policy: StepActorPolicy): SelectorSpec {
  if (policy.mode === "rule") {
    return {
      kind: "rule",
      metricViewId: policy.metricViewId,
      metricRevision: policy.metricRevision,
      principalField: policy.principalField ?? "principal",
      parameters: policy.parameters ?? {},
      parameterBindings: policy.parameterBindings ?? {},
      valueMap: policy.valueMap ?? {},
      ...(policy.executionPrincipalId
        ? { executionPrincipalId: policy.executionPrincipalId }
        : {}),
    };
  }
  if (policy.mode === "agent") {
    return {
      kind: "agent",
      ...(policy.agentId ? { agentId: policy.agentId } : {}),
      ...(policy.instruction ? { instruction: policy.instruction } : {}),
      ...(policy.executionPrincipalId
        ? { executionPrincipalId: policy.executionPrincipalId }
        : {}),
    };
  }
  return { kind: "none" };
}

function executionIdentityFromLegacyStep(
  step: WorkflowStep,
  fallback: ExecutionIdentity,
): ExecutionIdentity {
  const executor = step.executor?.trim();
  if (!executor || executor === "requester") return fallback;
  return { kind: "principal", id: executor };
}

function performerOf(
  step: WorkflowStep,
  approvalMode: CapabilityDescription["approvalMode"],
): Performer {
  if (step.decider === "model") return "agent";
  if (step.actionType === "approve") return "human";
  if (approvalMode === "human" || approvalMode === "twoKeys") return "human";
  if (step.decider === "human") return "human";
  return "service";
}

function stableStepId(step: WorkflowStep, index: number): string {
  return `s${step.stepNo ?? index + 1}`;
}

function requireActionId(step: WorkflowStep): string {
  if (!step.actionId?.trim()) throw new WorkflowModelError("A task requires an actionId");
  return step.actionId.trim();
}

export function requireBackgroundExecutionIdentity(identity: ExecutionIdentity) {
  if (
    identity === "requester" || identity === "triggerExecutor" || identity === "system"
    || (typeof identity === "object" && identity?.kind === "principal")
  ) {
    return identity;
  }
  throw new WorkflowModelError(
    "To write back as the approver, put the write-back action on the approval node. " +
    "Service and Agent nodes must use the requester, trigger executor, system, or a declared execution principal.",
  );
}

/**
 * Validate combinations that have no coherent runtime meaning. This is the
 * guard that keeps the combination matrix business-oriented instead of
 * accepting every cross-product mechanically.
 */
export function validateTask(task: TaskNode): void {
  if (task.wait) {
    if (task.performer !== "service" || task.actor)
      throw new WorkflowModelError(`Wait task ${task.id} must be a service task without actor requirements`);
    if (task.capability !== "wait:timer")
      throw new WorkflowModelError(`Wait task ${task.id} must use capability wait:timer`);
    if (!Number.isFinite(task.wait.durationSeconds) || task.wait.durationSeconds < 0)
      throw new WorkflowModelError(`Wait task ${task.id} requires a non-negative duration`);
    if (task.wait.durationSeconds > 365 * 24 * 60 * 60)
      throw new WorkflowModelError(`Wait task ${task.id} exceeds the one-year duration limit`);
  }
  if (task.timeout) {
    if (task.performer !== "human") {
      throw new WorkflowModelError(`Timed task ${task.id} must be a human task`);
    }
    if (task.wait) {
      throw new WorkflowModelError(`Task ${task.id} cannot combine wait and timeout`);
    }
    if (!Number.isFinite(task.timeout.afterSeconds) || task.timeout.afterSeconds <= 0) {
      throw new WorkflowModelError(`Timed task ${task.id} requires a positive afterSeconds value`);
    }
    if (task.timeout.afterSeconds > 365 * 24 * 60 * 60) {
      throw new WorkflowModelError(`Timed task ${task.id} exceeds the one-year timeout limit`);
    }
  }
  if (task.performer === "agent" && !task.agent?.id?.trim()) {
    throw new WorkflowModelError(`Agent task ${task.id} requires an agent id`);
  }
  if (task.performer !== "agent" && task.agent) {
    throw new WorkflowModelError(`Task ${task.id} declares an Agent but is performed by ${task.performer}`);
  }
  if (task.performer === "agent" && !task.agent?.instruction?.trim()) {
    throw new WorkflowModelError(`Agent task ${task.id} requires an instruction`);
  }
  if (task.performer !== "human") requireBackgroundExecutionIdentity(task.executionIdentity);
  if (task.performer === "service" && task.actor) {
    throw new WorkflowModelError(`Service task ${task.id} must not declare an actor requirement`);
  }
  if (task.performer === "human" && !task.actor) {
    throw new WorkflowModelError(`Human task ${task.id} requires an actor requirement`);
  }
  if (task.performer === "human" && task.executionIdentity !== "actor") {
    throw new WorkflowModelError(`Human task ${task.id} must execute as the actor`);
  }
  if (!task.actor) return;

  const { expansion, multiplicity, dispatch, selector, eligible } = task.actor;
  if (expansion.kind === "none" && multiplicity === "perUnit") {
    throw new WorkflowModelError(
      `Task ${task.id} cannot use perUnit multiplicity without an expansion source`,
    );
  }
  if (expansion.kind !== "none" && multiplicity === "single") {
    throw new WorkflowModelError(
      `Task ${task.id} expands ${expansion.kind} but only produces a single work item; use perUnit`,
    );
  }
  if (eligible.kind === "itemOwner" && expansion.kind !== "items") {
    throw new WorkflowModelError(
      `itemOwner eligibility on task ${task.id} requires an items expansion`,
    );
  }
  if (eligible.kind === "outcomeOwner" && expansion.kind !== "outcomes") {
    throw new WorkflowModelError(
      `outcomeOwner eligibility on task ${task.id} requires an outcomes expansion`,
    );
  }
  if (expansion.kind === "actors" && dispatch === "claim") {
    throw new WorkflowModelError(
      `Task ${task.id} expands actors, so each generated work item must be assigned`,
    );
  }
  if (
    (selector.kind === "rule" || selector.kind === "agent") &&
    dispatch !== "assign"
  ) {
    throw new WorkflowModelError(
      `Selector ${selector.kind} on task ${task.id} requires dispatch=assign`,
    );
  }
  if (
    (selector.kind === "rule" ||
      selector.kind === "agent" ||
      selector.kind === "roundRobin" ||
      selector.kind === "leastLoaded") &&
    (expansion.kind !== "none" || multiplicity !== "single")
  ) {
    throw new WorkflowModelError(
      `Selector ${selector.kind} on task ${task.id} can only select one actor for a single work item`,
    );
  }
  if (
    selector.kind === "explicit" &&
    dispatch !== "preset" &&
    dispatch !== "assign"
  ) {
    throw new WorkflowModelError(
      `Explicit selector on task ${task.id} requires dispatch=preset or assign`,
    );
  }
}

export function validateWorkflowModel(model: WorkflowModel): void {
  if (model.schema !== "ontomato.workflow.v2") {
    throw new WorkflowModelError(`Unsupported workflow schema: ${String(model.schema)}`);
  }
  if (model.nodes.length === 0) throw new WorkflowModelError("Workflow model has no nodes");
  const ids = new Set<string>();
  for (const node of model.nodes) {
    if (ids.has(node.id)) throw new WorkflowModelError(`Duplicate workflow node: ${node.id}`);
    ids.add(node.id);
    validateTask(node);
  }
  for (const node of model.nodes) {
    if (
      node.actor?.expansion.kind === "outcomes" &&
      !ids.has(node.actor.expansion.sourceNode)
    ) {
      throw new WorkflowModelError(
        `Task ${node.id} expands outcomes from unknown node ${node.actor.expansion.sourceNode}`,
      );
    }
  }
  if (!ids.has(model.startNode)) {
    throw new WorkflowModelError(`Workflow start node does not exist: ${model.startNode}`);
  }
  for (const transition of model.transitions) {
    if (!ids.has(transition.from) || !ids.has(transition.to)) {
      throw new WorkflowModelError(
        `Transition references an unknown node: ${transition.from} -> ${transition.to}`,
      );
    }
  }
  const edges = new Set<string>();
  for (const transition of model.transitions) {
    const key = `${transition.from}:${transition.to}:${transition.outcome}`;
    if (edges.has(key)) {
      throw new WorkflowModelError(
        `Duplicate transition: ${transition.from} -> ${transition.to} (${transition.outcome})`,
      );
    }
    edges.add(key);
    if (transition.guard) {
      if (!transition.guard.path.startsWith("/"))
        throw new WorkflowModelError(
          `Transition guard path must be a JSON Pointer: ${transition.guard.path}`,
        );
      if (![
        "eq",
        "neq",
        "gt",
        "gte",
        "lt",
        "lte",
        "in",
        "exists",
      ].includes(transition.guard.operator)) {
        throw new WorkflowModelError(
          `Unsupported transition guard operator: ${String(transition.guard.operator)}`,
        );
      }
      if (transition.isDefault)
        throw new WorkflowModelError("A default transition cannot also declare a guard");
    }
  }
  for (const node of model.nodes) {
    if (
      node.timeout &&
      !model.transitions.some(
        (transition) => transition.from === node.id && transition.outcome === "timed_out",
      )
    ) {
      throw new WorkflowModelError(
        `Timed task ${node.id} requires a timed_out transition`,
      );
    }
  }
}

export function transitionMatches(
  guard: TransitionGuard | undefined,
  context: Record<string, unknown>,
): boolean {
  if (!guard) return true;
  const actual = pointerValue(context, guard.path);
  switch (guard.operator) {
    case "exists":
      return actual !== undefined && actual !== null;
    case "eq":
      return actual === guard.value;
    case "neq":
      return actual !== guard.value;
    case "in":
      return Array.isArray(guard.value) && guard.value.includes(actual);
    case "gt":
      return ordered(actual, guard.value, (left, right) => left > right);
    case "gte":
      return ordered(actual, guard.value, (left, right) => left >= right);
    case "lt":
      return ordered(actual, guard.value, (left, right) => left < right);
    case "lte":
      return ordered(actual, guard.value, (left, right) => left <= right);
  }
}

function pointerValue(value: unknown, pointer: string): unknown {
  let current = value;
  for (const raw of pointer.slice(1).split("/")) {
    const segment = raw.replaceAll("~1", "/").replaceAll("~0", "~");
    if (Array.isArray(current)) {
      const index = Number(segment);
      if (!Number.isInteger(index) || index < 0) return undefined;
      current = current[index];
    } else if (current !== null && typeof current === "object") {
      current = (current as Record<string, unknown>)[segment];
    } else {
      return undefined;
    }
  }
  return current;
}

function ordered(
  left: unknown,
  right: unknown,
  compare: (left: number | string, right: number | string) => boolean,
): boolean {
  if (typeof left === "number" && typeof right === "number") return compare(left, right);
  if (typeof left === "string" && typeof right === "string") return compare(left, right);
  return false;
}

export async function verifyCapabilityGates(
  model: WorkflowModel,
  describe: (ref: string) => Promise<{ approvalMode?: CapabilityDescription["approvalMode"] }>,
): Promise<void> {
  validateWorkflowModel(model);
  for (const node of model.nodes) {
    if (node.wait) continue;
    const capability = await describe(node.capability);
    if (
      node.performer === "service" &&
      (capability.approvalMode === "human" || capability.approvalMode === "twoKeys")
    ) {
      throw new WorkflowModelError(
        `Service task ${node.id} cannot loosen Action ${node.capability} gate ${capability.approvalMode}`,
      );
    }
  }
}

/**
 * Materialize the work-item shape a task produces. This is deliberately pure:
 * the future ledger can persist these descriptors without changing selection
 * semantics, and tests can reason about fan-out without a database.
 */
export function materializeWorkItems(
  task: TaskNode,
  input: MaterializationInput = {},
): WorkItemDescriptor[] {
  validateTask(task);
  if (task.performer === "service" || !task.actor) {
    return [{
      key: task.id,
      taskId: task.id,
      state: "assigned",
      actor: null,
      performer: task.performer,
    }];
  }

  const actors = [...(input.actors ?? [])];
  const selected = [...(input.selectedActors ?? [])];
  const { expansion, dispatch, eligible } = task.actor;

  if (expansion.kind === "none") {
    if (dispatch === "claim") {
      return [{
        key: task.id,
        taskId: task.id,
        state: "available",
        actor: null,
      performer: task.performer,
      }];
    }
    const actor = selected[0] ?? (actors.length === 1 ? actors[0] : undefined);
    return [{
      key: actor ? `${task.id}:${actor}` : task.id,
      taskId: task.id,
      state: actor ? "assigned" : "available",
      actor: actor ?? null,
      performer: task.performer,
    }];
  }

  if (expansion.kind === "actors") {
    return actors.map((actor) => ({
      key: `${task.id}:${actor}`,
      taskId: task.id,
      state: "assigned" as const,
      actor,
      performer: task.performer,
    }));
  }

  const units: ExpansionUnit[] =
    expansion.kind === "items"
      ? (input.items ?? []).map((item) => ({
          key: item.id,
          owner: item.owner,
          itemKey: item.id,
          value: item,
        }))
      : (input.outcomes ?? []).map((outcome) => ({
          key: outcome.id,
          owner: outcome.owner,
          outcomeKey: outcome.id,
          value: outcome,
        }));

  return units.map((unit) => {
    let actor: string | null;
    if (eligible.kind === "itemOwner" || eligible.kind === "outcomeOwner") {
      actor = unit.owner ?? null;
      if (!actor) {
        throw new WorkflowModelError(
          `Expansion unit ${unit.key} has no owner for task ${task.id}`,
        );
      }
    } else if (dispatch === "claim") {
      actor = null;
    } else {
      actor = selected[0] ?? (actors.length === 1 ? actors[0]! : null);
    }
    const descriptor: WorkItemDescriptor = {
      key: `${task.id}:${unit.key}`,
      taskId: task.id,
      state: actor ? "assigned" : "available",
      actor,
      performer: task.performer,
    };
    if (unit.itemKey) descriptor.itemKey = unit.itemKey;
    if (unit.outcomeKey) descriptor.outcomeKey = unit.outcomeKey;
    return descriptor;
  });
}

export function expansionUnits(
  task: TaskNode,
  input: MaterializationInput = {},
): ExpansionUnit[] {
  validateTask(task);
  const actor = task.actor;
  if (!actor || actor.expansion.kind === "none") return [{ key: task.id }];
  if (actor.expansion.kind === "actors") {
    return [...(input.actors ?? [])].map((principal) => ({ key: principal, owner: principal }));
  }
  if (actor.expansion.kind === "items") {
    return (input.items ?? []).map((item) => ({
      key: item.id,
      owner: item.owner,
      itemKey: item.id,
      value: item,
    }));
  }
  return (input.outcomes ?? []).map((outcome) => ({
    key: outcome.id,
    owner: outcome.owner,
    outcomeKey: outcome.id,
    value: outcome,
  }));
}

export function productCardinality(task: TaskNode): ProductCardinality {
  if (!task.actor) {
    throw new WorkflowModelError(`Task ${task.id} has no actor requirement`);
  }
  const { expansion, dispatch } = task.actor;
  if (expansion.kind === "actors") return "all";
  if (expansion.kind === "items") return "perItem";
  if (expansion.kind === "outcomes") return "perOutcome";
  if (dispatch === "claim") return "pool";
  return "one";
}

export function productMultiplicity(
  value: ProductCardinality,
): Pick<ActorRequirement, "expansion" | "multiplicity" | "dispatch"> {
  switch (value) {
    case "one":
      return {
        expansion: { kind: "none" },
        multiplicity: "single",
        dispatch: "preset",
      };
    case "pool":
      return {
        expansion: { kind: "none" },
        multiplicity: "single",
        dispatch: "claim",
      };
    case "all":
      return {
        expansion: { kind: "actors" },
        multiplicity: "perUnit",
        dispatch: "assign",
      };
    case "perItem":
      return {
        expansion: { kind: "items", source: "items" },
        multiplicity: "perUnit",
        dispatch: "assign",
      };
    case "perOutcome":
      return {
        expansion: {
          kind: "outcomes",
          sourceNode: "",
          selection: "all",
        },
        multiplicity: "perUnit",
        dispatch: "assign",
      };
  }
}

export function isProductCombination(
  task: TaskNode,
  cardinality: ProductCardinality,
): boolean {
  try {
    validateTask(task);
    return productCardinality(task) === cardinality;
  } catch {
    return false;
  }
}

export function evaluateCompletion(
  policy: CompletionPolicy,
  states: readonly ("done" | "failed" | "pending")[],
): boolean {
  const done = states.filter((state) => state === "done").length;
  if (policy === "all") return states.length > 0 && done === states.length;
  if (policy === "any") return done > 0;
  if (policy === "singleImmediate") return done === 1;
  if (policy === "manual") return false;
  if (typeof policy === "object" && policy.kind === "quorum") return done >= policy.count;
  if (typeof policy === "object" && policy.kind === "percentage") {
    return states.length > 0 && done / states.length >= policy.percent / 100;
  }
  return false;
}

export function completionImpossible(
  policy: CompletionPolicy,
  states: readonly ("done" | "failed" | "pending")[],
): boolean {
  const done = states.filter((state) => state === "done").length;
  if (policy === "all") {
    return states.length > 0 && states.some((state) => state === "failed");
  }
  if (policy === "any" || policy === "singleImmediate" || policy === "manual") return false;
  const remaining = states.filter((state) => state === "pending").length;
  if (typeof policy === "object" && policy.kind === "quorum") {
    return done + remaining < policy.count;
  }
  if (typeof policy === "object" && policy.kind === "percentage") {
    return states.length > 0 && (done + remaining) / states.length < policy.percent / 100;
  }
  return false;
}

export function completionOutcome(
  task: TaskNode,
  states: readonly ("done" | "failed" | "timed_out" | "pending")[],
): "approved" | "rejected" | "timed_out" | "pending" {
  const actor = task.actor;
  const policy = task.completionPolicy;
  if (!actor) {
    if (states.some((state) => state === "timed_out")) return "timed_out";
    return states.some((state) => state === "failed")
      ? "rejected"
      : evaluateCompletion(policy, states.filter((state) => state !== "timed_out"))
        ? "approved"
        : "pending";
  }

  const done = states.filter((state) => state === "done").length;
  const failed = states.filter((state) => state === "failed").length;
  const timedOut = states.filter((state) => state === "timed_out").length;
  const remaining = states.filter((state) => state === "pending").length;

  if (policy === "all") {
    if (remaining > 0) return "pending";
    if (timedOut > 0) return "timed_out";
    return failed > 0 ? "rejected" : "approved";
  }
  if (policy === "any" || policy === "singleImmediate") {
    if (done > 0) return "approved";
    if (timedOut > 0) return "timed_out";
    if (failed > 0 && remaining === 0) return "rejected";
    return "pending";
  }
  if (policy === "manual") return timedOut > 0 ? "timed_out" : "pending";
  if (typeof policy === "object" && policy.kind === "quorum") {
    if (done >= policy.count) return "approved";
    if (done + remaining < policy.count) {
      return timedOut > 0 ? "timed_out" : "rejected";
    }
    return "pending";
  }
  if (typeof policy === "object" && policy.kind === "percentage") {
    if (states.length > 0 && done / states.length >= policy.percent / 100) return "approved";
    if (states.length > 0 && (done + remaining) / states.length < policy.percent / 100) {
      return timedOut > 0 ? "timed_out" : "rejected";
    }
    return "pending";
  }
  return "pending";
}

export function remainingWorkItemState(
  policy: CompletionPolicy,
): "cancelled" | "skip" | "keep" {
  if (policy === "all" || policy === "manual") return "keep";
  return "cancelled";
}

export function capabilityDescription(
  ref: string,
  approvalMode: CapabilityDescription["approvalMode"],
): CapabilityDescription {
  return { ref, approvalMode, deterministic: true };
}

export function actionDefinition(
  approvalMode: WorkflowActionDefinition["approvalMode"],
): WorkflowActionDefinition {
  return { approvalMode };
}
