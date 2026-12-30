import type { CompletionPolicy, WorkflowModel } from "./workflow-model.js";

export type Decider = "fixed" | "human" | "model";
export type ActorPolicyMode = "none" | "rule" | "agent";
export type InvocationMode = "manual" | "automatic";

export interface PlatformCredential {
  kind: "token" | "apiKey";
  value: string;
}

export interface VerifiedCaller {
  id: string;
  loginCode: string;
  credential: PlatformCredential;
}

export interface StepCandidate {
  id: string;
  loginCode: string;
  displayName: string;
}

export interface StepCandidatesResult {
  workflowId: string;
  version: number;
  stepNo: number;
  nodeId?: string | null;
  eligibleKind?: string | null;
  roleCode: string | null;
  principal?: string | null;
  degraded: boolean;
  candidates: StepCandidate[];
}

/**
 * How a step resolves its concrete actor. Rule and Agent results are proposals until the
 * candidate set and assignment permissions validate them.
 */
export interface StepActorPolicy {
  mode: ActorPolicyMode;
  metricViewId?: string;
  metricRevision?: string;
  principalField?: string;
  parameters?: Record<string, unknown>;
  /**
   * MetricView parameter name to rule-context expression, for example
   * `{"department":"$business.main_dept"}`. Bound values override static parameters.
   */
  parameterBindings?: Record<string, string>;
  valueMap?: Record<string, string>;
  /**
   * Subject used to evaluate the policy. Required for agent policies; when empty on a rule
   * policy, evaluation uses the current request caller's credential.
   * This is not the actor selected for the workflow step.
   */
  executionPrincipalId?: string;
  agentId?: string;
  instruction?: string;
}

/** Frozen Run and Step facts available while resolving a rule actor. */
export interface RuleActorContext {
  runId: string;
  workflowId: string;
  version: number;
  stepNo: number;
  nodeId?: string;
  templateRef: string;
  requester: string;
  stepId: string;
  stepRef: string;
  roleCode: string | null;
  businessRef: { className: string; targetId: string } | null;
  /** Candidate set already loaded by the model path for this node. */
  candidateResult?: Pick<StepCandidatesResult, "eligibleKind" | "degraded" | "candidates">;
}

export type StepStatus =
  | "blocked"
  | "ready"
  | "routing"
  | "running"
  | "waiting"
  | "done"
  | "failed"
  | "skipped";

export type RunStatus =
  | "pending"
  | "running"
  | "routing"
  | "waiting"
  | "completed"
  | "failed"
  | "cancelled";

export type NodeStatus =
  | "pending"
  | "ready"
  | "running"
  | "waiting"
  | "routing"
  | "completed"
  | "skipped"
  | "failed"
  | "cancelled";

export type WorkItemStatus =
  | "available"
  | "assigned"
  | "ready"
  | "running"
  | "waiting_input"
  | "submitted"
  | "completed"
  | "rejected"
  | "timed_out"
  | "failed"
  | "cancelled";

export interface TemplateStep {
  id: string;
  ordinal: number;
  decider: Decider;
  /** Capability reference, e.g. action:<uuid>. Model steps use skill:<name>. */
  capability?: string;
  skill?: string;
  /** A principal reference or the literal "requester". */
  executor?: string;
  /** Human steps: who may decide. A principal reference or role:<code>. */
  assignee?: string;
  actorPolicy?: StepActorPolicy;
  invocationMode?: InvocationMode;
  /**
   * The principal this step was pinned to when the run was created.
   *
   * Kept apart from `assignee`: that is what the definition declares and is part of the frozen
   * template hash, this is the decision made against it and is not. Folding an assignment into the
   * hash would make the same workflow yield a different template per person.
   */
  assignedTo?: string;
  dependsOn: string[];
  input?: Record<string, unknown>;
  /** Action parameters taken from the Case payload, keyed by action parameter name. */
  inputBindings?: Record<string, string>;
  /** Parameters the Case owns: a later caller cannot override them. */
  locked?: string[];
  /** Only the Case's current assignee may execute this step; no role-level grant is needed. */
  caseScoped?: boolean;
  toolSurface?: string[];
  limits?: Record<string, unknown>;
}

/**
 * A subject that can act in one Ontomato domain, with the roles it effectively holds there.
 *
 * This is the platform's answer, not Ontopraxis': the open-source edition has no account
 * directory and answers with an empty list, which is exactly why assignment has a degenerate
 * branch instead of treating an empty candidate set as "nobody may decide".
 */
export interface DomainSubject {
  id: string;
  loginCode: string;
  displayName: string;
  roleIds: string[];
}

/** One row of the platform's published-grant list; only the role mapping is used here. */
export interface GrantRow {
  roleId?: string | null;
  roleCode?: string | null;
  capabilityKind?: string | null;
  capabilityId?: string | null;
  workflowId?: string | null;
  stepNo?: number | null;
  scope?: string | null;
}

export interface RunTemplate {
  ref: string;
  version?: number;
  hash: string;
  /** Domain schema version the template was compiled against. */
  schemaRef?: string;
  /** A temporary run owns a Case; the form schema travels with the frozen template. */
  temporary?: boolean;
  caseFormSchema?: unknown;
  /** Canonical graph model consumed by the WorkItem runtime. */
  model?: WorkflowModel;
  /** Projection used only by pre-v2 ledger runs and grant-facing read models. */
  steps: TemplateStep[];
}

export interface WorkflowActionDefinition {
  approvalMode?: string;
  codeHash?: string;
  target?: { className: string; keyParameter: string } | null;
  function?: { parameters?: Array<{ name?: unknown }> } | null;
}

export interface CapabilityDescription {
  ref: string;
  approvalMode?: "auto" | "human" | "twoKeys";
  parameterNames?: string[];
  deterministic?: boolean;
  inputSchema?: unknown;
  outputSchema?: unknown;
  compiledHash?: string;
}

export interface WorkflowStep {
  actionId?: string;
  actionType?: string;
  name?: string;
  description?: string;
  roleCode?: string;
  scope?: string;
  stepNo?: number;
  decider?: Decider;
  executor?: string;
  assignee?: string;
  actorPolicy?: StepActorPolicy;
  invocationMode?: InvocationMode;
  input?: Record<string, unknown>;
  inputBindings?: Record<string, string>;
  locked?: string[];
  caseScoped?: boolean;
}

export interface WorkflowDefinition {
  executionActions?: Record<string, WorkflowActionDefinition>;
  id: string;
  name?: string;
  description?: string;
  status?: string;
  version?: number;
  runClassName?: string | null;
  runContract?: {
    idField?: string;
    stepField?: string;
    statusField?: string;
  } | null;
  temporary?: boolean;
  caseFormSchema?: unknown;
  /** Canonical v2 definition. Legacy steps are migration input only. */
  definition?: WorkflowModel | null;
  /** Migration input. The runtime compiler must not consume this field. */
  steps?: WorkflowStep[];
}

export type CaseStatus = "open" | "closed" | "cancelled";

/** One temporary workflow's form and step-to-step payload. */
export interface CaseRecord {
  id: string;
  runId: string;
  workflowId: string;
  formSchema: unknown;
  payload: Record<string, unknown>;
  status: CaseStatus;
  currentStep: string | null;
  requester: string;
  assignee: string | null;
  actsOnRefs: Array<{ targetClass: string; targetId: string }>;
  createdAt: string;
  updatedAt: string;
}

export interface RunRecord {
  id: string;
  templateVersion: number | null;
  templateRef: string;
  templateHash: string;
  schemaRef: string | null;
  status: RunStatus;
  error: string | null;
  requester: string;
  executor: string | null;
  goalText: string | null;
  triggerRef: string | null;
  triggerKey: string | null;
  parentRunId: string | null;
  branchId: string;
  startedAt: string | null;
  endedAt: string | null;
  createdAt: string;
  updatedAt: string;
  actsOn: Array<{ targetClass: string; targetId: string }>;
  model: WorkflowModel | null;
  runtimeInputs: Record<string, unknown>;
  nodes: NodeInstanceRecord[];
  workItems: WorkItemRecord[];
  transitions: NodeTransitionRecord[];
  steps: StepRecord[];
  events: RunEventRecord[];
}

export interface NodeInstanceRecord {
  id: string;
  runId: string;
  nodeId: string;
  round: number;
  status: NodeStatus;
  capabilityRef: string;
  performer: "human" | "service" | "agent";
  completionPolicy: CompletionPolicy;
  joinPolicy: "all" | "any";
  input: Record<string, unknown>;
  output: unknown;
  outcome: "approved" | "rejected" | "timed_out" | null;
  error: string | null;
  startedAt: string | null;
  endedAt: string | null;
}

export interface WorkItemRecord {
  id: string;
  runId: string;
  nodeInstanceId: string;
  nodeId: string;
  key: string;
  status: WorkItemStatus;
  performer: "human" | "service" | "agent";
  actor: string | null;
  itemKey: string | null;
  outcomeKey: string | null;
  input: Record<string, unknown>;
  decision: { verdict: "approve" | "reject"; decider: string; comment: string | null } | null;
  output: unknown;
  error: string | null;
  interaction: AgentQuestionInteraction | null;
  attempt: number;
  expiresAt: string | null;
  createdAt: string;
  updatedAt: string;
  completedAt: string | null;
}

export interface AgentQuestionInteraction {
  kind: "agentQuestion";
  sessionId: string | null;
  agentRunId: string | null;
  question: {
    requestId: string | null;
    message: string;
    defaultAssumption: string | null;
    options: unknown[];
  };
}

export interface AgentExecutionRequest {
  id: string;
  runId: string;
  nodeInstanceId: string;
  nodeId: string;
  workItemId: string;
  agentId: string;
  status: "pending" | "running" | "waiting_input" | "completed" | "failed" | "cancelled";
  attempt: number;
  sessionId: string | null;
  agentRunId: string | null;
  question: unknown;
  result: unknown;
  error: string | null;
}

export interface AgentMailboxItem {
  id: string;
  idempotencyKey: string;
  agentId: string;
  instruction: string;
  outputMode: "text" | "json";
  timeoutMs: number;
  sourceKind: string;
  sourceRef: string | null;
  executeAs: string | null;
  onBehalfOf: string | null;
  input: Record<string, unknown>;
  status: "pending" | "running" | "waiting_input" | "completed" | "failed" | "cancelled";
  attempt: number;
  sessionId: string | null;
  agentRunId: string | null;
  question: unknown;
  result: unknown;
  error: string | null;
  createdAt: string;
  updatedAt: string;
  completedAt: string | null;
}

export interface NodeTransitionRecord {
  id: string;
  runId: string;
  fromInstanceId: string;
  fromNodeId: string;
  toNodeId: string;
  outcome: string;
  status: "active" | "dead";
  createdAt: string;
}

export interface StepRecord {
  id: string;
  runId: string;
  ordinal: number;
  stepRef: string;
  decider: Decider;
  status: StepStatus;
  capabilityRef: string | null;
  capabilityHash: string | null;
  executor: string | null;
  /** Who the definition says may decide: `requester`, `principal:<id>`, `role:<code>` or `role:any`. */
  assignee: string | null;
  actorPolicy: StepActorPolicy;
  invocationMode: InvocationMode;
  /**
   * The concrete principal pinned to this step, if any. Null is not a gap: it means the step is a
   * pool that any eligible subject may take, which is how a role step normally behaves.
   */
  assignedTo: string | null;
  input: Record<string, unknown>;
  inputBindings: Record<string, string>;
  locked: string[];
  caseScoped: boolean;
  inputHash: string | null;
  decision: { verdict: "approve" | "reject"; decider: string; comment: string | null } | null;
  output: unknown;
  attempt: number;
  error: string | null;
  startedAt: string | null;
  endedAt: string | null;
  dependsOn: string[];
}

export interface AssignmentRequest {
  id: string;
  runId: string;
  stepId: string;
  policy: StepActorPolicy;
  status: "pending" | "running" | "completed" | "failed";
  attempt: number;
  proposal: Record<string, unknown> | null;
  error: string | null;
}

export interface RunEventRecord {
  id: number;
  runId: string;
  stepId: string | null;
  seq: number;
  kind: string;
  payload: unknown;
  at: string;
}

export interface WorkflowStepExecution {
  runId: string;
  workflowId: string;
  version: number;
  stepNo: number;
  actor: string;
  nodeId?: string;
  workItemId?: string;
  targets: RunRecord["actsOn"];
}
