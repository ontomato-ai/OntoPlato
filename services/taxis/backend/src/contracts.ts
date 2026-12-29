import { createHash } from "node:crypto";
import { z } from "zod";

export class Refusal extends Error {
  constructor(
    public code: string,
    public status = 409,
    public detail?: string,
  ) {
    super(code);
  }
}
export function requireThat(value: unknown, code: string, status = 409, detail?: string): asserts value {
  if (!value) throw new Refusal(code, status, detail);
}

export function digest(value: unknown) {
  const body = JSON.stringify(value, (_, item) => {
    if (item === null || typeof item !== "object" || Array.isArray(item)) return item;
    return Object.fromEntries(
      Object.keys(item)
        .sort()
        .map((key) => [key, item[key]]),
    );
  });
  return createHash("sha256").update(body).digest("hex");
}

const id = z.string().uuid();
const key = z.string().trim().min(1).max(128);
const text = z.string().trim().min(1).max(2000);
const timestamp = z.string().datetime({ offset: true });
const version = z.number().int().nonnegative();
const quantity = z
  .string()
  .regex(/^(?:0|[1-9]\d{0,15})(?:\.\d{1,4})?$/)
  .refine((v) => Number(v) > 0);
const member = z
  .object({
    actor: key,
    role: z.enum(["worker", "reviewer", "pm", "observer", "coordinator"]),
    validUntil: timestamp.optional(),
  })
  .strict();
const goal = z
  .object({
    objective: text,
    criterion: z.enum(["delivery", "evidence", "quantity", "combined"]).optional(),
    latePolicy: z.enum(["record", "strict"]).default("record"),
    kind: z.enum(["delivery", "deadline", "periodic", "continuous"]).default("delivery"),
    evidenceKey: key.optional(),
    dueAt: timestamp.optional(),
    targetQuantity: quantity.optional(),
    unit: key.optional(),
  })
  .strict()
  .refine((g) => g.kind !== "deadline" || g.dueAt, "Deadline required")
  .refine((g) => Boolean(g.targetQuantity) === Boolean(g.unit), "Specify both quantity and unit")
  .transform((g) => {
    const periodic = g.kind === "periodic" || g.kind === "continuous";
    const evidence = Boolean(g.evidenceKey) || periodic;
    const base = evidence ? "evidence" : "delivery";
    const measured = evidence ? "combined" : "quantity";
    return { ...g, criterion: g.criterion ?? (g.targetQuantity ? measured : base) };
  })
  .refine(
    (g) => Boolean(g.targetQuantity) === ["quantity", "combined"].includes(g.criterion),
    "Invalid quantity criterion",
  )
  .refine((g) => !g.evidenceKey || ["evidence", "combined"].includes(g.criterion), "Unexpected evidence key")
  .refine(
    (g) => !["periodic", "continuous"].includes(g.kind) || ["evidence", "combined"].includes(g.criterion),
    "Each period requires evidence",
  )
  .refine(
    (g) => g.latePolicy !== "strict" || g.dueAt || ["periodic", "continuous"].includes(g.kind),
    "Strict deadlines require a time limit",
  );
const input = z
  .object({
    slot: key,
    from: key.optional(),
    item: key.default("result"),
    evidenceKey: key.optional(),
    purpose: key.default("internal"),
  })
  .strict()
  .refine((i) => Boolean(i.from) !== Boolean(i.evidenceKey), "Expected exactly one source");
const manual = z.object({ mode: z.literal("manual") }).strict();
const resource = z.object({ adapter: key, agentRef: key }).strict();

export const task = z
  .object({
    key,
    title: text,
    assignee: key,
    requiredSkills: z.array(key).min(1).max(32).optional(),
    criteria: text.optional(),
    effectKey: key.optional(),
    execution: z.union([manual, resource]).optional(),
    workflow: z
      .object({
        workflowId: key,
        version: version.positive(),
        targetClass: key,
        targetId: key,
        businessVersion: key,
        inputs: z.record(z.record(z.unknown())).default({}),
      })
      .strict()
      .optional(),
    reviewer: key,
    parent: key.optional(),
    inputs: z.array(input).max(100).default([]),
    outputs: z.array(key).min(1).max(50).default(["result"]),
    ruleVersion: key.default("1"),
    purpose: key.default("internal"),
    acceptWithinSeconds: z.number().int().positive().max(31536000).default(7200),
    dueAt: timestamp.optional(),
    automaticReworkLimit: z.number().int().min(0).max(10).default(0),
  })
  .strict();
export type Task = z.infer<typeof task>;
const spec = z
  .object({
    tasks: z.array(task).max(500),
    changes: z
      .array(z.object({ key, action: z.enum(["inherit", "replace", "withdraw"]), reason: text }).strict())
      .default([]),
  })
  .strict();
export type Plan = z.infer<typeof spec>;
const candidateTask = task.extend({ assignee: key.optional() });
const candidatePlan = spec.extend({ tasks: z.array(candidateTask).max(500) });
export type CandidatePlan = z.infer<typeof candidatePlan>;
const assignment = { assignmentId: id, round: version };
const content = z
  .string()
  .min(1)
  .max(64000)
  .refine((value) => !value.includes("\0"));
const item = key.default("result");
const external = { contentRef: text, digest: key };
const submission = z.union([
  z.object({ ...assignment, item, content, draftId: id.optional() }).strict(),
  z.object({ ...assignment, item, ...external }).strict(),
]);
const review = {
  revisionId: id,
  purpose: key.default("internal"),
  evidenceIds: z.array(id).max(50).default([]),
  validUntil: timestamp.optional(),
};
const create = z
  .object({ projectKey: key, title: text, goal, members: z.array(member).max(500).default([]) })
  .strict();
const edit = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("addTask"), task: candidateTask }).strict(),
  z.object({ kind: z.literal("setInput"), key, input }).strict(),
  z.object({ kind: z.literal("removeInput"), key, slot: key }).strict(),
  z.object({ kind: z.literal("changeAssignee"), key, actor: key }).strict(),
]);
const draft = z.union([
  z.object({ draftId: id.optional(), draftRevision: version.optional(), plan: candidatePlan }).strict(),
  z.object({ draftId: id, draftRevision: version, edit }).strict(),
]);
const candidate = { planId: id, contentDigest: key };
const ask = {
  recipient: key,
  topic: z.enum(["question", "supplement", "assistance", "objection", "reminder"]),
  message: text,
};
const answer = { message: text, needsReply: z.boolean().default(false) };
const steering = z.discriminatedUnion("action", [
  z
    .object({ action: z.literal("wait"), afterSeconds: z.number().int().min(30).max(604800).optional() })
    .strict(),
  z.object({ action: z.literal("ask"), ...assignment, ...ask }).strict(),
  z.object({ action: z.literal("escalate") }).strict(),
  z.object({ action: z.literal("reassign"), ...assignment, actor: key }).strict(),
  z.object({ action: z.literal("replan"), instruction: text }).strict(),
  z.object({ action: z.literal("investigate"), task: candidateTask }).strict(),
]);
export const results = {
  draft: z.object({ kind: z.literal("draft"), content: content.refine((v) => !!v.trim()) }).strict(),
  plan: z.object({ kind: z.literal("plan"), plan: candidatePlan }).strict(),
  work: z.union([
    z.object({ kind: z.literal("work"), item, ...external }).strict(),
    z.object({ kind: z.literal("work"), item, content }).strict(),
    z
      .object({
        kind: z.literal("work"),
        outputs: z
          .array(z.object({ item: key, content }).strict())
          .min(1)
          .max(50),
      })
      .strict(),
    z.object({ kind: z.literal("work"), ask: z.object(ask).strict() }).strict(),
    z.object({ kind: z.literal("work"), blocker: text }).strict(),
  ]),
  review: z
    .object({
      kind: z.literal("review"),
      revisionId: id,
      outcome: z.enum(["accepted", "rework"]),
      reason: text,
    })
    .strict(),
  message: z.object({ kind: z.literal("message"), messageId: id, ...answer }).strict(),
  steer: z.object({ kind: z.literal("steer"), reason: text, decision: steering }).strict(),
};
const result = z.union([
  results.plan,
  results.work,
  results.review,
  results.message,
  results.steer,
  results.draft,
]);
export type Result = z.infer<typeof result>;
const policy = z
  .object({
    enabled: z.boolean(),
    pm: key,
    instruction: text,
    allowMessages: z.boolean().default(true),
    allowReassign: z.boolean().default(false),
    initialTaskLimit: z.number().int().min(0).max(50).default(0),
    additionalTaskLimit: z.number().int().min(0).max(50).default(0),
    decisionLimit: z.number().int().min(1).max(500).default(30),
    riskWindowSeconds: z.number().int().min(0).max(2592000).default(86400),
  })
  .strict();
export type Policy = z.infer<typeof policy>;
export const internalCommands = new Set(["ReceiveResult", "CheckDue", "WakePM", "ConsumeTrigger"]);
export const commands = {
  SetMemberProfile: z
    .object({
      actor: key,
      skills: z.array(key).max(100),
      available: z.boolean().default(true),
      loadPercent: z.number().int().min(0).max(100).default(0),
      capacity: z.number().int().min(1).max(500).default(1),
    })
    .strict(),
  SetAutonomy: policy,
  AskMember: z.object({ ...assignment, ...ask }).strict(),
  ReplyMessage: z.object({ messageId: id, ...answer }).strict(),
  WakePM: z.object({}).strict(),
  ConsumeTrigger: z
    .object({
      runId: id,
      triggerId: key,
      workflowId: key,
      workflowVersion: version.positive(),
      decisionId: key,
      source: key,
      eventId: key,
      subject: key,
      eventType: key,
      evidenceKey: key,
      sourceVersion: version,
      occurredAt: timestamp,
      verdict: z.enum(["satisfied", "unsatisfied"]),
    })
    .strict(),
  RetryExecution: z
    .object({ executionId: id, reason: text, confirmedNoEffect: z.boolean().default(false) })
    .strict(),
  JoinProgram: z.object({ programId: id.optional(), title: key }).strict(),
  CoordinateProjects: z
    .object({
      reason: text,
      items: z
        .array(z.object({ projectId: id, expectedRevision: version, instruction: text }).strict())
        .min(2)
        .max(100),
    })
    .strict(),
  ApplyCoordination: z.object({ itemId: id, resolution: text }).strict(),
  RecordReservation: z
    .object({
      ...assignment,
      source: key,
      resource: key,
      receipt: key,
      startsAt: timestamp,
      endsAt: timestamp,
      quantity,
      unit: key,
    })
    .strict(),
  SettleReservation: z.object({ reservationId: id, status: z.enum(["released", "consumed"]) }).strict(),
  DefinePeriod: z
    .object({ periodKey: key, startsAt: timestamp, endsAt: timestamp, evidenceKey: key })
    .strict(),
  RecordContribution: z
    .object({
      periodKey: key.default("once"),
      sourceLineKey: key,
      occurredAt: timestamp.optional(),
      quantity,
      unit: key,
      reversalOf: id.optional(),
    })
    .strict(),
  CreateProject: create,
  BindRole: member,
  RevokeRole: z.object({ bindingId: id }).strict(),
  SetRuntimeBinding: z.union([resource.extend({ actor: key }), manual.extend({ actor: key })]),
  RequestPlan: z.object({ pm: key, instruction: text }).strict(),
  SavePlanDraft: draft,
  ProposePlan: z.object({ draftId: id, draftRevision: version }).strict(),
  ApprovePlan: z.object(candidate).strict(),
  RejectPlan: z.object({ ...candidate, reason: text }).strict(),
  AcknowledgeAssignment: z.object(assignment).strict(),
  StartWork: z.object(assignment).strict(),
  RequestDraft: resource.extend({
    ...assignment,
    item,
    slots: z.array(key).max(100).default([]),
    instruction: text.optional(),
  }),
  SubmitDeliverable: submission,
  AcceptWork: z.object({ ...review, reason: text.default("accepted") }).strict(),
  RequestRework: z.object({ ...review, reason: text }).strict(),
  RevokeDecision: z.object({ acceptanceId: id, reason: text }).strict(),
  ReassignWork: z.object({ ...assignment, actor: key, reason: text }).strict(),
  WithdrawAssignment: z.object({ ...assignment, reason: text }).strict(),
  DelegateWork: z.object({ workId: id, actor: key, reason: text }).strict(),
  ReportBlocker: z.object({ ...assignment, reason: text }).strict(),
  RecordFeedback: z.object({ ...assignment, message: text }).strict(),
  EscalateIssue: z.object({ issueId: id, target: key, reason: text }).strict(),
  ResolveIssue: z
    .object({
      issueId: id,
      resolution: text,
      effect: z
        .object({ outcome: z.enum(["occurred", "not_occurred"]), evidenceRef: key })
        .strict()
        .optional(),
    })
    .strict(),
  RecordObservation: z
    .object({
      evidenceKey: key,
      sourceId: key,
      sourceVersion: version,
      occurredAt: timestamp,
      validUntil: timestamp.optional(),
      verdict: z.enum(["satisfied", "unsatisfied", "unknown"]),
    })
    .strict(),
  EvaluateGoal: z.object({ periodKey: key.default("once") }).strict(),
  CloseProject: z.object({}).strict(),
  PauseProject: z.object({ reason: text }).strict(),
  ResumeProject: z.object({}).strict(),
  TerminateProject: z.object({ reason: text }).strict(),
  ReviseGoal: z.object({ goal, reason: text }).strict(),
  ReceiveResult: z.object({ executionId: id, result, leaseToken: id.optional() }).strict(),
  CheckDue: z.object({ timerId: id }).strict(),
};
export type Name = keyof typeof commands;
export type Payload<K extends Name> = z.output<(typeof commands)[K]>;
export const envelope = z
  .object({
    schemaVersion: z.literal(1),
    commandId: id,
    commandName: z.string(),
    projectId: id.optional(),
    expectedRevision: version.optional(),
    payload: z.unknown(),
  })
  .strict();
export type Command = z.output<typeof envelope>;
export type Identity = { actor: string; domain: string; system?: boolean };

export function validatePlan(plan: Plan) {
  const tasks = new Map(plan.tasks.map((t) => [t.key, t]));
  requireThat(tasks.size > 0 && tasks.size === plan.tasks.length, "INVALID_WORK_KEYS", 422);
  const effects = new Set(plan.tasks.map((t) => t.effectKey ?? t.key));
  requireThat(effects.size === plan.tasks.length, "DUPLICATE_EFFECT_KEY", 422);
  requireThat(new Set(plan.changes.map((c) => c.key)).size === plan.changes.length, "DUPLICATE_CHANGE", 422);
  for (const t of tasks.values()) {
    if (t.effectKey) requireThat(t.automaticReworkLimit === 0, "EFFECT_REWORK_REQUIRES_REVIEW", 422, t.key);
    if (t.workflow)
      requireThat(
        t.outputs.length === 1 && t.automaticReworkLimit === 0 && !(t.execution && "mode" in t.execution),
        "INVALID_WORKFLOW_CONTRACT",
        422,
        t.key,
      );
    requireThat(t.assignee !== t.reviewer, "INDEPENDENT_REVIEW_REQUIRED", 422, t.key);
    requireThat(!t.parent || tasks.has(t.parent), "UNKNOWN_PARENT", 422, t.key);
    requireThat(new Set(t.outputs).size === t.outputs.length, "DUPLICATE_OUTPUT", 422, t.key);
    requireThat(new Set(t.inputs.map((i) => i.slot)).size === t.inputs.length, "DUPLICATE_SLOT", 422, t.key);
    for (const i of t.inputs) {
      if (i.from) {
        const upstream = tasks.get(i.from);
        requireThat(upstream && upstream.outputs.includes(i.item), "INVALID_INPUT", 422, t.key);
        requireThat(upstream.purpose === i.purpose, "INCOMPATIBLE_PURPOSE", 422, t.key);
      }
    }
  }
  function acyclic(edges: (task: Task) => string[], error: string) {
    const visited = new Set<string>();
    const path = new Set<string>();
    function visit(key: string) {
      if (visited.has(key)) return;
      requireThat(!path.has(key), error, 422, key);
      path.add(key);
      for (const next of edges(tasks.get(key)!)) visit(next);
      path.delete(key);
      visited.add(key);
    }
    for (const key of tasks.keys()) visit(key);
  }
  acyclic((t) => (t.parent ? [t.parent] : []), "PARENT_CYCLE");
  acyclic((t) => t.inputs.flatMap((i) => (i.from ? [i.from] : [])), "DEPENDENCY_CYCLE");
}
