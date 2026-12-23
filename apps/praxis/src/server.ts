import crypto from "node:crypto";
import { sealJson } from "./secret-box.js";
import express from "express";
import { z } from "zod";
import {
  EXECUTION_CONTEXT_HEADER,
  PREVIEW_WRITE_FORBIDDEN,
  PREVIEW_WRITE_MESSAGE,
  previewExecutionContextHeader,
} from "@ontomato/contracts/execution-context";
import {
  AssignmentError,
  assertEligible,
  buildRoleDirectory,
  canonicalizePrincipal,
  directoryFromStepCandidates,
  parseAssignee,
  reportCandidates,
  reportStepCandidates,
  requiresReassignAuthority,
  resolveAssignment,
  type RoleDirectory,
} from "./assignment.js";
import { compileWorkflow } from "./compiler.js";
import {
  DOMAIN_HEADER,
  DomainMismatchError,
  DomainNotConfiguredError,
  DomainRequiredError,
  type DomainLookup,
  type DomainRuntime,
} from "./domains.js";
import { sameSecret } from "./domain-admin.js";
import { modelStepCoordinates } from "./engine.js";
import type { Ledger } from "./ledger.js";
import { terminateRun } from "./run-termination.js";
import type { EligibleSource, TaskNode } from "./workflow-model.js";
import { PlatformHttpError, type OntomatoProvider } from "./provider.js";
import type {
  PlatformCredential,
  RunRecord,
  RunTemplate,
  StepCandidatesResult,
  VerifiedCaller,
  WorkflowDefinition,
} from "./types.js";

const createRunSchema = z.object({
  workflowId: z.string().min(1),
  requester: z.string().min(1),
  goalText: z.string().nullish(),
  triggerRef: z.string().nullish(),
  triggerKey: z.string().nullish(),
  requestId: z.string().trim().min(1).max(128).optional(),
  schemaRef: z.string().nullish(),
  branchId: z.string().optional(),
  actsOn: z
    .array(z.object({ targetClass: z.string().min(1), targetId: z.string().min(1) }))
    .optional(),
  inputs: z.record(z.record(z.unknown())).optional(),
  variables: z.record(z.unknown()).optional(),
  items: z.array(z.object({ id: z.string().min(1), owner: z.string().min(1).optional() })
    .passthrough()).optional(),
  outcomes: z.array(z.object({ id: z.string().min(1), owner: z.string().min(1).optional() })
    .passthrough()).optional(),
  /**
   * Explicit step assignments, keyed by template step id (`s2`).
   *
   * The policy that produced these names lives outside Ontopraxis on purpose: this endpoint only
   * checks that a named principal is eligible, never that picking them was a good idea.
   */
  assignments: z.record(z.string().min(1)).optional(),
  auto: z.boolean().optional(),
  background: z.boolean().optional(),
});

const decideSchema = z.object({
  decider: z.string().min(1),
  verdict: z.enum(["approve", "reject"]),
  comment: z.string().nullish(),
});

const workItemDecideSchema = decideSchema.extend({
  retryInterrupted: z.boolean().optional(),
});

const assignSchema = z.object({
  /** The principal to pin the step to. Absent clears the pin and returns the step to its pool. */
  principal: z.string().min(1).nullish(),
  /** Record who asked for the assignment; this is an actor, not a decision. */
  assignedBy: z.string().nullish(),
});

const workItemAssignSchema = z.object({
  principal: z.string().min(1).nullish(),
  assignedBy: z.string().nullish(),
});

const agentAnswerSchema = z.object({
  actor: z.string().min(1).nullish(),
  message: z.string().trim().min(1),
  selectedOption: z.number().int().nonnegative().optional(),
});

const agentMailboxCreateSchema = z.object({
  agentId: z.string().min(1),
  instruction: z.string().trim().min(1),
  outputMode: z.enum(["text", "json"]).optional(),
  timeoutMs: z.number().int().positive().optional(),
  sourceKind: z.string().min(1).optional(),
  sourceRef: z.string().min(1).nullish(),
  executeAs: z.string().min(1).nullish(),
  onBehalfOf: z.string().min(1).nullish(),
  input: z.record(z.unknown()).optional(),
});

const agentMailboxAnswerSchema = z.object({
  message: z.string().trim().min(1),
  selectedOption: z.number().int().nonnegative().optional(),
});

const cancelSchema = z.object({
  actor: z.string().min(1).nullish(),
  reason: z.string().trim().max(2000).nullish(),
});

const mailboxCancelSchema = z.object({
  reason: z.string().trim().max(2000).nullish(),
});

const caseWriteSchema = z.object({
  actor: z.string().nullish(),
  payload: z.record(z.unknown()).optional(),
});

export interface AppOptions {
  /** Whether business endpoints require the caller's platform credential. Defaults to true. */
  requireCredential?: boolean;
  backgroundSecret?: string;
  adminToken?: string;
}

/**
 * A business call that presented no usable platform credential.
 *
 * <p>Its own type because the answer is 401 and the caller must be told to authenticate — not that
 * its request was malformed.</p>
 */
export class CredentialRequired extends Error {}

/** The credential belongs to one subject and the request names another. */
export class IdentityMismatch extends Error {}

const EMPTY_DEGRADED_DIRECTORY = (singleSubject: string | null): RoleDirectory => ({
  subjects: [],
  roleIdsByCode: new Map(),
  singleSubject,
  degraded: true,
});

/**
 * Recover the business target from step inputs when a caller omitted `actsOn`.
 */
export function inferRunTarget(
  workflow: Pick<WorkflowDefinition, "runClassName" | "runContract">,
  inputs: Record<string, Record<string, unknown>> | undefined,
): Array<{ targetClass: string; targetId: string }> {
  const targetClass = workflow.runClassName?.trim();
  if (!targetClass || !inputs) return [];
  const keys = [workflow.runContract?.idField, "run_id", "id"].filter(
    (key, index, all): key is string => Boolean(key?.trim()) && all.indexOf(key) === index,
  );
  const targets = new Set<string>();
  for (const step of Object.values(inputs)) {
    for (const key of keys) {
      const value = step?.[key];
      if (typeof value === "string" && value.trim()) targets.add(value.trim());
    }
  }
  return targets.size === 1 ? [{ targetClass, targetId: [...targets][0]! }] : [];
}

/**
 * Extract presented platform credential candidates from inbound headers.
 *
 * Explicit `tk` and `x-api-key` headers keep their exact kind; `Authorization: Bearer <value>`
 * tries interactive token verification first and falls back to API key verification.
 */
export function presentedCredentialsOf(request: express.Request): PlatformCredential[] {
  const candidates: PlatformCredential[] = [];
  const tk = typeof request.headers.tk === "string" ? request.headers.tk.trim() : "";
  const apiKey =
    typeof request.headers["x-api-key"] === "string" ? request.headers["x-api-key"].trim() : "";
  if (tk) candidates.push({ kind: "token", value: tk });
  if (apiKey) candidates.push({ kind: "apiKey", value: apiKey });
  if (candidates.length > 0) return candidates;

  const authorization = request.headers.authorization;
  if (typeof authorization === "string") {
    const bearer = authorization.match(/^Bearer\s+(.+)$/i);
    const value = bearer?.[1]?.trim();
    if (value) {
      candidates.push({ kind: "token", value }, { kind: "apiKey", value });
    }
  }
  return candidates;
}

export function createApp(
  ledger: Ledger,
  domains: DomainLookup,
  options: AppOptions = {},
): express.Express {
  const app = express();
  // A preview runs nothing here. Every write under `/runs` and `/steps` starts, advances or changes
  // a formal workflow run, which is business data whose steps go on to execute Actions. It is
  // refused before its body is read. Reads remain the caller's, as live.
  app.use(["/runs", "/steps", "/agent-mailbox"], (request, response, next) => {
    if (
      request.method === "GET" ||
      request.method === "HEAD" ||
      request.header(EXECUTION_CONTEXT_HEADER) !== previewExecutionContextHeader
    ) {
      return next();
    }
    response.status(422).json({ error: PREVIEW_WRITE_MESSAGE, code: PREVIEW_WRITE_FORBIDDEN });
  });
  app.use(express.json({ limit: "2mb" }));

  const requireCredential = options.requireCredential ?? true;

  function headerOf(request: express.Request): string | null {
    const value = request.headers[DOMAIN_HEADER];
    return typeof value === "string" && value.trim() ? value.trim() : null;
  }

  async function runtimeOf(
    request: express.Request,
    refs: { runId?: string; stepId?: string } = {},
  ): Promise<DomainRuntime> {
    return domains.resolve(headerOf(request), refs);
  }

  /**
   * Verify the caller live against the platform without caching.
   */
  async function callerOf(
    request: express.Request,
    provider: OntomatoProvider,
  ): Promise<VerifiedCaller | null> {
    const presented = presentedCredentialsOf(request);
    if (presented.length === 0) return null;
    const caller = await provider.whoami(presented);
    if (!caller) {
      throw new CredentialRequired("The platform credential is invalid in this workflow domain");
    }
    return caller;
  }

  /**
   * Require a verified caller on business endpoints unless credential checking is disabled for tests.
   */
  async function requireCaller(
    request: express.Request,
    provider: OntomatoProvider,
  ): Promise<VerifiedCaller | null> {
    const caller = await callerOf(request, provider);
    if (!caller && requireCredential) {
      throw new CredentialRequired(
        "A platform credential is required; present tk, X-API-Key, or Authorization: Bearer <credential>",
      );
    }
    return caller;
  }

  /**
   * The request body may restate the caller's identity but may not replace it.
   */
  function claimedSubject(
    caller: VerifiedCaller | null,
    claimed: string | null | undefined,
    role: string,
  ): string {
    if (!caller) {
      if (requireCredential) {
        throw new CredentialRequired(
          `A platform credential is required to act as the ${role}; present tk, X-API-Key, or Authorization: Bearer <credential>`,
        );
      }
      if (!claimed) throw new CredentialRequired(`No ${role} was supplied and no credential was presented`);
      return claimed;
    }
    if (claimed && !samePrincipalLoose(claimed, caller.loginCode) && claimed !== caller.id) {
      throw new IdentityMismatch(
        `The ${role} is ${claimed} but the credential belongs to ${caller.loginCode}`,
      );
    }
    return caller.loginCode;
  }

  function stepCoordsOf(
    templateRef: string,
    templateVersion: number | null | undefined,
    stepRef: string,
  ): { workflowId: string; version: number; step: number } | null {
    if (!templateRef.startsWith("workflow:") || !templateVersion || templateVersion < 1) {
      return null;
    }
    const stepNo = Number(stepRef.slice(1));
    if (!Number.isInteger(stepNo) || stepNo < 1) return null;
    return {
      workflowId: templateRef.slice("workflow:".length),
      version: templateVersion,
      step: stepNo,
    };
  }

  function actorCredentialOf(caller: VerifiedCaller | null) {
    return caller ? { credential: caller.credential, principal: caller.loginCode, userId: caller.id } : undefined;
  }

  async function writeCaseAndContinue(
    request: express.Request,
    runtime: DomainRuntime,
    mode: "submit" | "fill",
    role: "requester" | "assignee",
  ) {
    const input = caseWriteSchema.parse(request.body);
    const caller = await requireCaller(request, runtime.provider);
    const actor = claimedSubject(caller, input.actor, role);
    const runId = request.params.id;
    if (!runId) throw new Error("Run not found");
    const saved = await ledger.withRunLock(runId, async () => {
      const result = await ledger.writeCase(
        runId,
        actor,
        input.payload ?? {},
        mode,
      );
      if (caller && options.backgroundSecret && runtime.backgroundWorker) {
        await ledger.scheduleBackground(
          runId,
          sealJson(actorCredentialOf(caller), options.backgroundSecret),
        );
      }
      return result;
    });
    if (caller && options.backgroundSecret && runtime.backgroundWorker) {
      void runtime.backgroundWorker.drain().catch(() => undefined);
    }
    return saved;
  }

  function triggerDispatchId(request: express.Request): string | undefined {
    const coordinate = request.header("x-ontopraxis-trigger-run");
    if (!coordinate) return undefined;
    const token = request.header("x-ontopraxis-admin-token") ?? "";
    if (!options.adminToken || !sameSecret(token, options.adminToken)) {
      throw new IdentityMismatch("Praxis service authentication is required for a trigger dispatch");
    }
    return z.string().uuid().parse(coordinate);
  }

  function requireMember(caller: VerifiedCaller | null): VerifiedCaller {
    if (!caller) throw new CredentialRequired("A current domain member is required");
    return caller;
  }

  async function stepDirectory(
    runtime: DomainRuntime,
    coords: { workflowId: string; version: number; step: number | string } | null,
  ): Promise<RoleDirectory> {
    if (!coords) {
      return EMPTY_DEGRADED_DIRECTORY(runtime.singleSubject);
    }
    const result = await runtime.provider.stepCandidates(
      coords.workflowId,
      coords.version,
      coords.step,
    );
    return directoryFromStepCandidates(result, runtime.singleSubject);
  }

  async function workItemDirectory(
    runtime: DomainRuntime,
    run: RunRecord,
    node: TaskNode,
    assignedActor: string | null,
  ): Promise<RoleDirectory> {
    const eligible = node.actor?.eligible;
    if (
      assignedActor ||
      !eligible ||
      (eligible.kind !== "role" && eligible.kind !== "any" && eligible.kind !== "principal")
    ) {
      return EMPTY_DEGRADED_DIRECTORY(runtime.singleSubject);
    }
    const { workflowId, version } = modelStepCoordinates(run, node);
    return stepDirectory(runtime, { workflowId, version, step: node.id });
  }

  /**
   * Assignment is resolved when the run is created using live step candidates from data-engine.
   */
  async function applyAssignments(
    input: { requester: string; assignments?: Record<string, string> | undefined },
    template: RunTemplate,
    runtime: DomainRuntime,
    caller: VerifiedCaller | null,
  ): Promise<void> {
    const humanSteps = template.steps.filter((step) => step.decider === "human");
    if (humanSteps.length === 0) return;

    const unknown = Object.keys(input.assignments ?? {}).filter(
      (key) => !humanSteps.some((step) => step.id === key),
    );
    if (unknown.length > 0) {
      throw new AssignmentError(
        `Assignment names no human step: ${unknown.join(", ")}; human steps are ` +
          humanSteps.map((step) => step.id).join(", "),
      );
    }
    for (const step of humanSteps) {
      const expression = parseAssignee(step.assignee);
      const needsLookup =
        ((expression.kind === "role" || expression.kind === "any") &&
          (Boolean(input.assignments?.[step.id]) || Boolean(runtime.singleSubject))) ||
        (expression.kind === "principal" && Boolean(input.assignments?.[step.id]));
      const coords = template.model && template.version
        ? { workflowId: template.ref.slice("workflow:".length), version: template.version, step: step.id }
        : stepCoordsOf(template.ref, template.version, step.id);
      const directory = needsLookup
        ? await stepDirectory(runtime, coords)
        : EMPTY_DEGRADED_DIRECTORY(runtime.singleSubject);
      const resolved = resolveAssignment(step, {
        requester: input.requester,
        assignments: input.assignments,
        directory,
      });
      if (resolved.assignedTo) {
        const canonical = canonicalizePrincipal(resolved.assignedTo, directory);
        if (resolved.source === "explicit") {
          if (!caller && requireCredential) {
            throw new CredentialRequired("A platform credential is required to assign a step");
          }
          if (caller) {
            const authority = await runtime.provider.canAssign(
              canonical,
              caller.credential,
            );
            if (!authority.allowed) {
              throw new AssignmentError(
                `Cannot assign step ${step.id} to ${canonical}: ${authority.reason ?? "outside your organization scope"}`,
              );
            }
          }
          if (input.assignments && Object.hasOwn(input.assignments, step.id)) {
            input.assignments[step.id] = canonical;
          }
        }
        step.assignedTo = canonical;
      }
    }
  }

  app.get("/health", (_request, response) => {
    response.json({
      ok: true,
      directory: domains.domainIds.length > 0,
      domains: domains.domainIds,
    });
  });

  app.get("/domains", (_request, response) => {
    response.json({ domains: domains.domainIds });
  });

  app.post("/runs", async (request, response) => {
    try {
      const input = createRunSchema.parse(request.body);
      const runtime = await runtimeOf(request);
      const caller = requireMember(await requireCaller(request, runtime.provider));
      const triggerRunId = triggerDispatchId(request);
      if (input.requestId && (triggerRunId || input.triggerRef || input.triggerKey)) {
        throw new PlatformHttpError(400, "A start request ID may only be used for an ordinary Run");
      }
      if (input.background && (!options.backgroundSecret || input.auto === false)) {
        response.status(422).json({ error: "Background execution requires configured encryption and a verified caller" });
        return;
      }
      // A verified trigger dispatch preserves its business requester separately from its executor.
      if (!triggerRunId) input.requester = claimedSubject(caller, input.requester, "requester");
      const runId = triggerRunId ?? crypto.randomUUID();
      const prepare = async () => {
        const workflow = await runtime.provider.workflow(
          input.workflowId,
          caller.credential,
        );
        if (typeof workflow.version !== "number" || workflow.version < 1) {
          throw new PlatformHttpError(400, "Active workflow revision has no version");
        }
        const acceptLanguage = request.header("accept-language")?.trim();
        await runtime.provider.authorizeStart(
          workflow.id,
          workflow.version,
          caller.id,
          acceptLanguage && acceptLanguage !== "*" ? acceptLanguage : undefined,
        );
        const actsOn = input.actsOn?.length
          ? input.actsOn
          : inferRunTarget(workflow, input.inputs);
        if (input.requestId && actsOn.length !== 1) {
          throw new PlatformHttpError(400, "A start request ID requires exactly one business target");
        }
        return { workflow, actsOn };
      };
      const admit = async (prepared?: Awaited<ReturnType<typeof prepare>>) => {
        if (triggerRunId) {
          const existing = await ledger.getRun(runId, runtime.domainId);
          if (existing) {
            if (!existing.executor || existing.templateRef !== `workflow:${input.workflowId}`
                || existing.triggerRef !== (input.triggerRef ?? null) || existing.triggerKey !== (input.triggerKey ?? null)) {
              throw new PlatformHttpError(409, "Run coordinate already belongs to another execution");
            }
            return existing;
          }
        }
        const { workflow, actsOn } = prepared ?? await prepare();
        const target = actsOn[0];
        if (!triggerRunId && target) {
          const matches = await ledger.listRuns(runtime.domainId, {
            workflowId: workflow.id,
            targetClass: target.targetClass,
            targetId: target.targetId,
            ...(input.requestId ? { requestId: input.requestId } : {}),
            limit: 2,
          });
          if (matches.length > 1) {
            throw new PlatformHttpError(
              409,
              "Multiple runs already exist for this workflow and business target; resolve them before retrying",
            );
          }
          if (matches[0]) {
            const existing = await ledger.getRun(matches[0].id, runtime.domainId);
            if (!existing) throw new Error(`Run not found: ${matches[0].id}`);
            if (input.requestId && !samePrincipalLoose(existing.requester, input.requester)) {
              throw new PlatformHttpError(409, "The start request already belongs to another requester");
            }
            return existing;
          }
        }
        const template = await compileWorkflow(workflow, runtime.provider, {
          schemaRef: input.schemaRef,
          credential: caller.credential,
        });
        applyInputs(template, input.inputs);
        await applyAssignments(input, template, runtime, caller);

        if (!triggerRunId) await runtime.provider.registerCaller({ runId }, caller.credential);
        await ledger.createRun(
          runtime.domainId,
          {
            templateRef: template.ref,
            templateHash: template.hash,
            schemaRef: input.schemaRef ?? null,
            requester: input.requester,
            executor: triggerRunId ? caller.loginCode : null,
            goalText: input.goalText ?? null,
            triggerRef: input.triggerRef ?? null,
            triggerKey: input.triggerKey ?? null,
            branchId: input.branchId ?? "main",
            actsOn,
            runtimeInputs: {
              ...(input.requestId ? { startRequestId: input.requestId } : {}),
              variables: input.variables ?? {},
              nodeInputs: input.inputs ?? {},
              items: input.items ?? [],
              outcomes: input.outcomes ?? [],
              assignments: input.assignments ?? {},
            },
          },
          template,
          runId,
        );
        return null;
      };

      let existing: RunRecord | null;
      if (triggerRunId) {
        existing = await ledger.withRunLock(runId, () => admit());
      } else {
        const prepared = await prepare();
        const target = prepared.actsOn[0];
        existing = target
          ? await ledger.withRunStartLock(
              runtime.domainId,
              prepared.workflow.id,
              input.requestId ? { ...target, requestId: input.requestId } : target,
              () => admit(prepared),
            )
          : await admit(prepared);
      }
      if (existing) {
        response.status(200).json(existing);
        return;
      }

      if (input.background) {
        await ledger.scheduleBackground(runId, sealJson(actorCredentialOf(caller), options.backgroundSecret!));
        response.status(202).json(await ledger.getRun(runId));
        void runtime.backgroundWorker?.drain().catch(() => undefined);
        return;
      }
      const run =
        input.auto === false
          ? await ledger.getRun(runId)
          : await runtime.engine.tick(runId, actorCredentialOf(caller));
      response.status(201).json(run);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/runs/:id", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      await requireCaller(request, runtime.provider);
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      response.json(run);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/runs/:id/case", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      await requireCaller(request, runtime.provider);
      const found = await ledger.getCase(request.params.id);
      if (!found) return response.status(404).json({ error: "Case not found" });
      response.json(found);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/case/submit", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      response.json(await writeCaseAndContinue(request, runtime, "submit", "requester"));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/case/fill", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      response.json(await writeCaseAndContinue(request, runtime, "fill", "assignee"));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/case/close", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = caseWriteSchema.parse(request.body);
      const actor = claimedSubject(
        await requireCaller(request, runtime.provider),
        input.actor,
        "actor",
      );
      response.json(await ledger.closeCase(request.params.id, actor));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/tick", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const caller = await requireCaller(request, runtime.provider);
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      assertTickCaller(caller, run, runtime, requireCredential);
      response.json(await runtime.engine.tick(run.id, actorCredentialOf(caller)));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/cancel", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = cancelSchema.parse(request.body ?? {});
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const caller = await requireCaller(request, runtime.provider);
      const actor = claimedSubject(caller, input.actor ?? run.requester, "actor");
      if (caller && !samePrincipalLoose(actor, run.requester) && caller.id !== run.requester) {
        throw new IdentityMismatch("Only the requester may cancel this run");
      }
      const cancelled = await terminateRun(ledger, runtime, run.id, input.reason ?? null);
      response.json(cancelled);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/runs", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      await requireCaller(request, runtime.provider);
      const runs = await ledger.listRuns(runtime.domainId, {
        status: typeof request.query.status === "string" ? request.query.status : undefined,
        workflowId:
          typeof request.query.workflowId === "string" ? request.query.workflowId : undefined,
        requester:
          typeof request.query.requester === "string" ? request.query.requester : undefined,
        targetClass:
          typeof request.query.targetClass === "string" ? request.query.targetClass : undefined,
        targetId:
          typeof request.query.targetId === "string" ? request.query.targetId : undefined,
        limit: request.query.limit ? Number(request.query.limit) : undefined,
      });
      response.json(runs);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/steps/:id/decide", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { stepId: request.params.id });
      const input = decideSchema.parse(request.body);
      const caller = requireMember(await requireCaller(request, runtime.provider));
      input.decider = claimedSubject(caller, input.decider, "decider");
      const step = await ledger.getStep(request.params.id);
      if (!step) return response.status(404).json({ error: "Step not found" });
      const expression = parseAssignee(step.assignee);
      const needsDirectory =
        !step.assignedTo && (expression.kind === "role" || expression.kind === "any");
      const loaded = needsDirectory
        ? await stepDirectory(
            runtime,
            stepCoordsOf(step.runTemplateRef, step.runTemplateVersion, step.stepRef),
          )
        : EMPTY_DEGRADED_DIRECTORY(runtime.singleSubject);
      const runId = step.runId;
      await ledger.withRunLock(runId, async () => {
        await ledger.decide(
          step.id,
          input.decider,
          input.verdict,
          input.comment ?? null,
          (subject) => {
            const check = assertEligible(subject, input.decider, {
              requester: subject.requester,
              directory: loaded,
            });
            return { ok: check.ok, reason: check.reason, mode: check.mode };
          },
        );
        await runtime.provider.registerCaller({ runId, workItemId: step.id }, caller.credential);
      });
      response.json(await runtime.engine.tick(runId, actorCredentialOf(caller)));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/work-items/:workItemId/decide", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = workItemDecideSchema.parse(request.body);
      const caller = requireMember(await requireCaller(request, runtime.provider));
      input.decider = claimedSubject(caller, input.decider, "decider");
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const item = run.workItems.find((candidate) => candidate.id === request.params.workItemId);
      if (!item) return response.status(404).json({ error: "Work item not found" });
      const node = run.model?.nodes.find((candidate) => candidate.id === item.nodeId);
      if (!node) return response.status(400).json({ error: "Work item has no canonical task node" });
      if (input.retryInterrupted && node.performer !== "human") {
        return response.status(400).json({ error: "Only human decisions support interrupted retry" });
      }
      const loaded = await workItemDirectory(runtime, run, node, item.actor);
      const outcome = await ledger.withRunLock(run.id, async () => {
        const result = await ledger.recordWorkItemDecision(
          run.id,
          item.id,
          input.decider,
          input.verdict,
          input.comment ?? null,
          (subject) =>
            workItemEligibility(node, subject.actor, input.decider, subject.requester, loaded),
          input.retryInterrupted,
        );
        if (result !== "unchanged") {
          await runtime.provider.registerCaller({ runId: run.id, workItemId: item.id }, caller.credential);
        }
        return result;
      });
      if (outcome === "unchanged") return response.json(await ledger.getRun(run.id));
      response.json(await runtime.engine.tick(run.id, actorCredentialOf(caller)));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/work-items/:workItemId/assign", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = workItemAssignSchema.parse(request.body);
      if (!input.principal) {
        return response.status(400).json({ error: "Work item assignment requires a principal" });
      }
      const caller = await requireCaller(request, runtime.provider);
      const assigner = claimedSubject(
        caller,
        input.assignedBy ?? null,
        "assigner",
      );
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const item = run.workItems.find((candidate) => candidate.id === request.params.workItemId);
      if (!item) return response.status(404).json({ error: "Work item not found" });
      const node = run.model?.nodes.find((candidate) => candidate.id === item.nodeId);
      if (!node) return response.status(400).json({ error: "Work item has no canonical task node" });
      if (caller) {
        const needsOverride = requiresReassignAuthority(
          { assignedTo: item.actor, runRequester: run.requester },
          assigner,
        );
        const authority = await runtime.provider.canAssign(input.principal, caller.credential);
        if (needsOverride || !authority.allowed) {
          const override = await runtime.provider.canReassign(caller.credential);
          if (!override.allowed) {
            return response.status(403).json({
              error: `Cannot assign to ${input.principal}: ${authority.reason ?? override.reason ?? "outside your organization scope"}`,
            });
          }
        }
      }
      const loaded = await workItemDirectory(runtime, run, node, null);
      const eligibility = workItemEligibility(
        node,
        null,
        input.principal,
        run.requester,
        loaded,
      );
      if (!eligibility.ok) {
        return response.status(403).json({ error: eligibility.reason ?? "Not eligible" });
      }
      const canonical = canonicalizePrincipal(input.principal, loaded);
      await ledger.assignWorkItem(run.id, item.id, canonical, assigner);
      response.json(await runtime.engine.tick(run.id, actorCredentialOf(caller)));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/work-items/:workItemId/answer", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = agentAnswerSchema.parse(request.body);
      const caller = await requireCaller(request, runtime.provider);
      const actor = claimedSubject(
        caller,
        input.actor ?? null,
        "actor",
      );
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const item = run.workItems.find((candidate) => candidate.id === request.params.workItemId);
      if (!item) return response.status(404).json({ error: "Work item not found" });
      if (item.status !== "waiting_input") {
        return response.status(409).json({ error: "Work item is not waiting for Agent input" });
      }
      const node = run.model?.nodes.find((candidate) => candidate.id === item.nodeId);
      if (!node) return response.status(400).json({ error: "Work item has no canonical task node" });
      const loaded = await workItemDirectory(runtime, run, node, item.actor);
      const eligibility = workItemEligibility(
        node,
        item.actor,
        actor,
        run.requester,
        loaded,
      );
      if (!eligibility.ok) {
        return response.status(403).json({ error: eligibility.reason ?? "Not eligible" });
      }
      await runtime.agentWorker.answer(run.id, item.id, {
        message: input.message,
        selectedOption: input.selectedOption,
      }, caller ?? undefined);
      response.json(await ledger.getRun(run.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/steps/:id/assign", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { stepId: request.params.id });
      const input = assignSchema.parse(request.body);
      const caller = await requireCaller(request, runtime.provider);
      const step = await ledger.getStep(request.params.id);
      if (!step) return response.status(404).json({ error: "Step not found" });
      if (step.decider !== "human") {
        return response.status(400).json({ error: "Only a human step carries an assignment" });
      }
      const assigner = claimedSubject(caller, input.assignedBy ?? null, "assigner");
      let reassignmentAdmin = false;
      if (requiresReassignAuthority(step, assigner)) {
        const reassign = caller
          ? await runtime.provider.canReassign(caller.credential)
          : { allowed: false, reason: "A platform credential is required" };
        if (!reassign.allowed) {
          return response.status(403).json({
            error: `Cannot reassign step ${step.stepRef} from ${step.assignedTo}: ${reassign.reason ?? "not the assignee, requester or reassignment administrator"}`,
          });
        }
        reassignmentAdmin = true;
      }
      let targetPrincipal = input.principal ?? null;
      if (input.principal) {
        if (caller) {
          const authority = await runtime.provider.canAssign(input.principal, caller.credential);
          if (!authority.allowed && !reassignmentAdmin) {
            const override = await runtime.provider.canReassign(caller.credential);
            reassignmentAdmin = override.allowed;
          }
          if (!authority.allowed && !reassignmentAdmin) {
            return response.status(403).json({
              error: `Cannot assign to ${input.principal}: ${authority.reason ?? "outside your organization scope"}`,
            });
          }
        }
        const expression = parseAssignee(step.assignee);
        const needsDirectory =
          expression.kind === "role" || expression.kind === "any" || expression.kind === "principal";
        const loaded = needsDirectory
          ? await stepDirectory(
              runtime,
              stepCoordsOf(step.runTemplateRef, step.runTemplateVersion, step.stepRef),
            )
          : EMPTY_DEGRADED_DIRECTORY(runtime.singleSubject);
        const check = assertEligible(
          { stepRef: step.stepRef, assignee: step.assignee, assignedTo: null },
          input.principal,
          { requester: step.runRequester, directory: loaded },
        );
        if (!check.ok) {
          return response.status(400).json({ error: check.reason ?? "Not eligible" });
        }
        targetPrincipal = canonicalizePrincipal(input.principal, loaded);
      }
      await ledger.assignStep(request.params.id, targetPrincipal, assigner);
      const run = await ledger.getRun(step.runId);
      response.json(run);
    } catch (error) {
      sendError(response, error);
    }
  });

  /** Live candidates for one step of an active workflow revision. */
  app.get("/steps/:id/candidates", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { stepId: request.params.id });
      await requireCaller(request, runtime.provider);
      const step = await ledger.getStep(request.params.id);
      if (!step) return response.status(404).json({ error: "Step not found" });
      const expression = step.assignee ?? null;
      const roleCode = expression?.startsWith("role:") ? expression.slice(5) : null;
      const coords = stepCoordsOf(step.runTemplateRef, step.runTemplateVersion, step.stepRef);
      if (coords) {
        const result = await runtime.provider.stepCandidates(
          coords.workflowId,
          coords.version,
          coords.step,
        );
        return response.json({
          stepId: step.id,
          stepRef: step.stepRef,
          assignee: expression,
          assignedTo: step.assignedTo,
          ...reportStepCandidates(result, runtime.singleSubject),
        });
      }
      response.json({
        stepId: step.id,
        stepRef: step.stepRef,
        assignee: expression,
        assignedTo: step.assignedTo,
        roleCode,
        candidates: [],
        degraded: true,
        fallback: runtime.singleSubject,
      });
    } catch (error) {
      sendError(response, error);
    }
  });

  /**
   * Candidates for a role code without a step. Runs under the caller's own credential so
   * data-engine's management directory permissions apply directly.
   */
  app.get("/subjects", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const roleCode = typeof request.query.role === "string" ? request.query.role : null;
      const [subjects, grants] = caller
        ? await Promise.all([
            runtime.provider.subjects(caller.credential),
            runtime.provider.grants(caller.credential),
          ])
        : [[], []];
      const loaded = buildRoleDirectory(subjects, grants, runtime.singleSubject);
      response.json(reportCandidates(loaded, roleCode));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/acts-on", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const target = z
        .object({ targetClass: z.string().min(1), targetId: z.string().min(1) })
        .parse(request.body);
      const caller = await requireCaller(request, runtime.provider);
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      claimedSubject(caller, run.requester, "requester");
      await ledger.bindActsOn(run.id, target);
      response.json(await ledger.getRun(run.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  /**
   * Pending items the signed-in caller can act on right now.
   *
   * Includes both human approval steps (pinned or eligible by live step role) and fixed steps
   * paused while waiting for this actor's own credential (`POST /runs/:id/tick`).
   */
  app.get("/inbox", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const requestedAssignee =
        typeof request.query.assignee === "string" && request.query.assignee.trim()
          ? request.query.assignee.trim()
          : undefined;
      const assignee = caller
        ? claimedSubject(caller, requestedAssignee, "assignee")
        : requestedAssignee;

      const runs = await ledger.listRuns(runtime.domainId, {
        status: "waiting",
        limit: 200,
      });
      // Request-local deduplication only; never persisted across requests.
      const stepCandidateCache = new Map<string, StepCandidatesResult | null>();
      const items = [];
      for (const run of runs) {
        const full = await ledger.getRun(run.id);
        const waitingNodes = new Map(
          (full?.nodes ?? [])
            .filter((node) => node.status === "waiting" || node.status === "routing")
            .map((node) => [node.id, node]),
        );
        for (const workItem of full?.workItems ?? []) {
          if (!["available", "assigned", "ready", "waiting_input"].includes(workItem.status)) continue;
          if (!full || !waitingNodes.has(workItem.nodeInstanceId)) continue;
          const node = full.model?.nodes.find((candidate) => candidate.id === workItem.nodeId);
          if (!node) continue;
          if (assignee) {
            const eligibility = workItemEligibility(
              node,
              workItem.actor,
              assignee,
              full.requester,
              await workItemDirectory(runtime, full, node, workItem.actor),
            );
            if (!eligibility.ok) continue;
          }
          items.push({
            kind: workItem.status === "waiting_input" ? "agentQuestion" : "workItem",
            runId: run.id,
            workItemId: workItem.id,
            nodeInstanceId: workItem.nodeInstanceId,
            nodeId: workItem.nodeId,
            workKey: workItem.key,
            actor: workItem.actor,
            performer: workItem.performer,
            itemKey: workItem.itemKey,
            outcomeKey: workItem.outcomeKey,
            input: workItem.input,
            interaction: workItem.interaction,
            waitingSince: workItem.updatedAt,
          });
        }
        for (const step of full?.steps ?? []) {
          if (step.status !== "waiting") continue;
          if (assignee) {
            if (step.decider === "fixed") {
              const actor = step.assignedTo ?? runtime.engine.executorOf(full!, step);
              if (!samePrincipalLoose(actor, assignee)) continue;
            } else {
              const pinned = step.assignedTo ?? null;
              let eligible = pinned ? samePrincipalLoose(pinned, assignee) : false;
              if (!eligible && !pinned) {
                const expression = parseAssignee(step.assignee);
                if (expression.kind === "requester" || expression.kind === "principal") {
                  eligible = assertEligible(
                    { stepRef: step.stepRef, assignee: step.assignee, assignedTo: null },
                    assignee,
                    {
                      requester: full?.requester ?? "",
                      directory: EMPTY_DEGRADED_DIRECTORY(runtime.singleSubject),
                    },
                  ).ok;
                } else if (full) {
                  const coords = stepCoordsOf(full.templateRef, full.templateVersion, step.stepRef);
                  if (coords) {
                    const key = `${coords.workflowId}:${coords.version}:${coords.step}`;
                    let result = stepCandidateCache.get(key);
                    if (result === undefined) {
                      try {
                        result = await runtime.provider.stepCandidates(
                          coords.workflowId,
                          coords.version,
                          coords.step,
                        );
                      } catch {
                        // A superseded or deactivated workflow version cannot be resolved; skip it
                        // without breaking the caller's remaining active inbox items.
                        result = null;
                      }
                      stepCandidateCache.set(key, result);
                    }
                    if (result) {
                      eligible = assertEligible(
                        { stepRef: step.stepRef, assignee: step.assignee, assignedTo: null },
                        assignee,
                        {
                          requester: full.requester,
                          directory: directoryFromStepCandidates(result, runtime.singleSubject),
                        },
                      ).ok;
                    }
                  }
                }
              }
              if (!eligible) continue;
            }
          }
          items.push({
            runId: run.id,
            stepId: step.id,
            stepRef: step.stepRef,
            decider: step.decider,
            assignee: step.assignee,
            assignedTo: step.assignedTo,
            capabilityRef: step.capabilityRef,
            input: step.input,
            waitingSince: full?.updatedAt,
          });
        }
      }
      response.json(items);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/workflows/:id/template", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const workflow = await runtime.provider.workflow(
        request.params.id,
        caller?.credential as PlatformCredential,
      );
      response.json(
        await compileWorkflow(workflow, runtime.provider, {
          credential: caller?.credential,
        }),
      );
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/agent-mailbox/items", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const key = request.header("Idempotency-Key");
      if (!key) return response.status(400).json({ error: "Idempotency-Key is required" });
      const input = agentMailboxCreateSchema.parse(request.body);
      const caller = requireMember(await requireCaller(request, runtime.provider));
      const triggerRunId = triggerDispatchId(request);
      if (input.executeAs
        && !samePrincipalLoose(input.executeAs, caller.loginCode)
        && input.executeAs !== caller.id) {
        return response.status(403).json({ error: "A mailbox item cannot execute as another subject" });
      }
      if (input.onBehalfOf && !samePrincipalLoose(input.onBehalfOf, caller.loginCode)
        && input.onBehalfOf !== caller.id) {
        return response.status(403).json({ error: "A mailbox item cannot act for another subject" });
      }
      const item = await ledger.createAgentMailboxItem(runtime.domainId, {
        idempotencyKey: key,
        agentId: input.agentId,
        instruction: input.instruction,
        outputMode: input.outputMode,
        timeoutMs: input.timeoutMs,
        sourceKind: input.sourceKind,
        sourceRef: input.sourceRef,
        executeAs: input.executeAs,
        onBehalfOf: input.onBehalfOf ?? caller.loginCode,
        input: input.input,
      }, triggerRunId, triggerRunId
        ? undefined
        : (id) => runtime.provider.registerCaller({ mailboxItemId: id }, caller.credential));
      if (triggerRunId && item.id !== triggerRunId) {
        throw new IdentityMismatch("Mailbox item does not match the trigger dispatch");
      }
      assertMailboxOwner(caller, item);
      response.status(202).json(item);
    } catch (error) {
      sendError(response, error);
    }
  });

  function assertMailboxOwner(
    caller: VerifiedCaller | null,
    item: { onBehalfOf: string | null; executeAs: string | null },
  ): void {
    const owner = item.onBehalfOf ?? item.executeAs;
    if (caller && (!owner || (!samePrincipalLoose(owner, caller.loginCode) && owner !== caller.id))) {
      throw new IdentityMismatch("The Agent mailbox item belongs to a different subject");
    }
  }

  app.get("/agent-mailbox/items/:id", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      assertMailboxOwner(caller, item);
      response.json(item);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/agent-mailbox/items/:id/answer", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const input = agentMailboxAnswerSchema.parse(request.body);
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      assertMailboxOwner(caller, item);
      await runtime.mailboxWorker.answer(item.id, input, caller ?? undefined);
      response.json(await ledger.getAgentMailboxItem(runtime.domainId, item.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/agent-mailbox/items/:id/cancel", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const input = mailboxCancelSchema.parse(request.body ?? {});
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      assertMailboxOwner(caller, item);
      if (item.status === "cancelled") return response.json(item);
      if (["completed", "failed"].includes(item.status)) {
        return response.status(409).json({ error: `Agent mailbox item is already ${item.status}` });
      }
      response.json(await ledger.cancelAgentMailboxItem(
        runtime.domainId,
        item.id,
        input.reason ?? null,
      ));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/agent-mailbox/items/:id/retry", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const caller = await requireCaller(request, runtime.provider);
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      assertMailboxOwner(caller, item);
      if (!["failed", "cancelled"].includes(item.status)) {
        return response.status(409).json({ error: `Agent mailbox item is ${item.status}, not retryable` });
      }
      response.json(await ledger.retryAgentMailboxItem(runtime.domainId, item.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  return app;
}

function assertTickCaller(
  caller: VerifiedCaller | null,
  run: RunRecord,
  runtime: DomainRuntime,
  requireCredential: boolean,
): void {
  if (!caller) {
    if (requireCredential) {
      throw new CredentialRequired(
        "A platform credential is required to advance this run; present tk, X-API-Key, or Authorization: Bearer <credential>",
      );
    }
    return;
  }
  if (samePrincipalLoose(caller.loginCode, run.requester) || caller.id === run.requester) {
    return;
  }
  const matchesPausedFixedActor = run.steps.some(
    (step) =>
      step.decider === "fixed" &&
      (step.status === "ready" || step.status === "waiting") &&
      (samePrincipalLoose(caller.loginCode, runtime.engine.executorOf(run, step)) ||
        caller.id === runtime.engine.executorOf(run, step)),
  );
  if (matchesPausedFixedActor) return;
  throw new IdentityMismatch(
    `The requester is ${run.requester} but the credential belongs to ${caller.loginCode}`,
  );
}

function samePrincipalLoose(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

function workItemEligibility(
  node: TaskNode,
  assignedActor: string | null,
  decider: string,
  requester: string,
  directory: RoleDirectory,
): { ok: boolean; reason?: string } {
  if (assignedActor) {
    return samePrincipalLoose(assignedActor, decider)
      ? { ok: true }
      : { ok: false, reason: `Work item is assigned to ${assignedActor}` };
  }
  const actor = node.actor;
  if (!actor) return { ok: false, reason: `Node ${node.id} has no actor requirement` };
  if (actor.eligible.kind === "itemOwner" || actor.eligible.kind === "outcomeOwner") {
    return { ok: false, reason: `Node ${node.id} requires a resolved expansion owner` };
  }
  return assertEligible(
    {
      stepRef: node.id,
      assignee: eligibleExpression(actor.eligible),
      assignedTo: null,
    },
    decider,
    { requester, directory },
  );
}

function eligibleExpression(eligible: EligibleSource): string {
  switch (eligible.kind) {
    case "requester":
      return "requester";
    case "principal":
      return `principal:${eligible.id}`;
    case "role":
      return `role:${eligible.roleCode}`;
    case "any":
      return "role:any";
    case "itemOwner":
    case "outcomeOwner":
      return "role:any";
  }
}

function applyInputs(template: RunTemplate, inputs: Record<string, Record<string, unknown>> | undefined): void {
  if (!inputs) return;
  for (const step of template.steps) {
    const override = inputs[step.id];
    if (override) step.input = { ...(step.input ?? {}), ...override };
  }
}

function sendError(response: express.Response, error: unknown): void {
  const message = error instanceof Error ? error.message : String(error);
  const status =
    error instanceof CredentialRequired
      ? 401
      : error instanceof PlatformHttpError
        ? error.status
        : error instanceof DomainRequiredError
          ? 400
          : error instanceof DomainMismatchError
            ? 403
            : error instanceof DomainNotConfiguredError
              ? 404
              : error instanceof IdentityMismatch ||
                  error instanceof AssignmentError ||
                  /not eligible to decide/i.test(message)
                ? 403
                : /not found/i.test(message)
                  ? 404
                  : /duplicate key|unique constraint/i.test(message)
                    ? 409
                    : 400;
  response.status(status).json({ error: message });
}
