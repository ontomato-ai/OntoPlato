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
  RoleDirectoryLoader,
  assertEligible,
  reportCandidates,
  requiresReassignAuthority,
  resolveAssignment,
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
import type { Ledger } from "./ledger.js";
import type { OntomatoProvider } from "./provider.js";
import type { RunTemplate, WorkflowDefinition } from "./types.js";
import type { EligibleSource, TaskNode } from "./workflow-model.js";

const createRunSchema = z.object({
  workflowId: z.string().min(1),
  requester: z.string().min(1),
  goalText: z.string().nullish(),
  triggerRef: z.string().nullish(),
  triggerKey: z.string().nullish(),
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
});

const decideSchema = z.object({
  decider: z.string().min(1),
  verdict: z.enum(["approve", "reject"]),
  comment: z.string().nullish(),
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
  /** Whether a mutating call must present the caller's platform token. Defaults to true. */
  requireCredential?: boolean;
}

/**
 * A mutating call that presented no usable credential.
 *
 * <p>Its own type because the answer is 401 and the caller must be told to authenticate — not that its request was
 * malformed, which is what a plain `Error` would report.</p>
 */
export class CredentialRequired extends Error {}

/** The token belongs to one subject and the body names another. */
export class IdentityMismatch extends Error {}

/**
 * Recover the business target from step inputs when a caller omitted `actsOn`.
 *
 * <p>Workflow inputs commonly carry the business object key (`run_id`, the contract's id field, or
 * `id`). Binding that key at Run creation keeps later rule/Agent policy context available without
 * asking an interactive caller to remember `/acts-on`. Ambiguous or non-text keys are left unbound.</p>
 */
export function inferRunTarget(
  workflow: Pick<WorkflowDefinition, "runClassName" | "runContract">,
  inputs: Record<string, Record<string, unknown>> | undefined,
): Array<{ targetClass: string; targetId: string }> {
  const targetClass = workflow.runClassName?.trim();
  if (!targetClass || !inputs) return [];
  const keys = [
    workflow.runContract?.idField,
    "run_id",
    "id",
  ].filter((key, index, all): key is string =>
    Boolean(key?.trim()) && all.indexOf(key) === index
  );
  const targets = new Set<string>();
  for (const step of Object.values(inputs)) {
    for (const key of keys) {
      const value = step?.[key];
      if (typeof value === "string" && value.trim()) targets.add(value.trim());
    }
  }
  return targets.size === 1
    ? [{ targetClass, targetId: [...targets][0]! }]
    : [];
}

export function createApp(
  ledger: Ledger,
  domains: DomainLookup,
  options: AppOptions = {},
): express.Express {
  const app = express();
  // A preview runs nothing here. Every write under `/runs` and `/steps` starts, advances or changes a formal workflow run
  // (a run, its case, its business target, a step's decision or assignee), which is business data whose steps go on to
  // execute Actions. It is refused before its body is read, so no run, ledger entry, case, step or tick is touched.
  // Reads are the caller's, as live.
  app.use(["/runs", "/steps", "/agent-mailbox"], (request, response, next) => {
    if (request.method === "GET" || request.method === "HEAD"
      || request.header(EXECUTION_CONTEXT_HEADER) !== previewExecutionContextHeader) return next();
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

  /** The token a caller presented, if any: `Authorization: Bearer …` first, then a bare `tk` header. */
  function tokenOf(request: express.Request): string | null {
    const authorization = request.headers.authorization;
    if (typeof authorization === "string") {
      const bearer = authorization.match(/^Bearer\s+(.+)$/i);
      if (bearer?.[1]) return bearer[1].trim();
    }
    const raw = request.headers.tk;
    return typeof raw === "string" && raw.trim() ? raw.trim() : null;
  }

  /**
   * The subject making this call, from its credential.
   *
   * <p>Resolved per request rather than cached: the point of asking the platform is that a revoked token stops working
   * immediately, which a cache would defeat.</p>
   */
  async function callerOf(
    request: express.Request,
    provider: OntomatoProvider,
  ): ReturnType<OntomatoProvider["whoami"]> {
    const presented = tokenOf(request);
    if (!presented) return null;
    const caller = await provider.whoami(presented);
    if (!caller) throw new CredentialRequired("The platform credential is invalid in this workflow domain");
    return caller;
  }

  /**
   * The body may restate the caller's identity but may not replace it.
   *
   * <p>The credential decides who is acting; a body naming someone else is refused rather than ignored, because silently
   * ignoring it would let a caller believe it acted as that person.</p>
   */
  function claimedSubject(
    caller: { id: string; loginCode: string } | null,
    claimed: string | null | undefined,
    role: string,
  ): string {
    if (!caller) {
      if (requireCredential) {
        throw new CredentialRequired(
          `A platform token is required to act as the ${role}; present it as Authorization: Bearer <tk>`,
        );
      }
      if (!claimed) throw new CredentialRequired(`No ${role} was supplied and no token was presented`);
      return claimed;
    }
    if (claimed && !samePrincipalLoose(claimed, caller.loginCode) && claimed !== caller.id) {
      throw new IdentityMismatch(
        `The ${role} is ${claimed} but the token belongs to ${caller.loginCode}`,
      );
    }
    return caller.loginCode;
  }

  /**
   * Assignment is resolved when the run is created, not when a step is reached: a policy that
   * picks a person before the run exists and one that picks later must land in the same column,
   * so later steps are resolved eagerly too. A role that cannot be resolved yet is left as a pool
   * rather than failing the run.
   */
  async function applyAssignments(
    input: { requester: string; assignments?: Record<string, string> | undefined },
    template: RunTemplate,
    provider: OntomatoProvider,
    directory: RoleDirectoryLoader | null,
  ): Promise<void> {
    const humanSteps = template.steps.filter((step) => step.decider === "human");
    if (humanSteps.length === 0) return;
    if (!directory) {
      if (input.assignments && Object.keys(input.assignments).length > 0) {
        throw new AssignmentError(
          "This deployment has no subject directory loaded, so assignments cannot be validated",
        );
      }
      return;
    }
    const unknown = Object.keys(input.assignments ?? {}).filter(
      (key) => !humanSteps.some((step) => step.id === key),
    );
    if (unknown.length > 0) {
      throw new AssignmentError(
        `Assignment names no human step: ${unknown.join(", ")}; human steps are ` +
          humanSteps.map((step) => step.id).join(", "),
      );
    }
    const loaded = await directory.load();
    for (const step of humanSteps) {
      const resolved = resolveAssignment(step, {
        requester: input.requester,
        assignments: input.assignments,
        directory: loaded,
      });
      if (resolved.assignedTo) {
        // An assignment made by a caller is an organizational act, so the caller's scope is checked before the pin is
        // stored. A step the definition already pins (a `principal:` expression) is the definition author's choice and
        // is not re-checked here: nobody is assigning it at run time.
        if (resolved.source === "explicit") {
          const authority = await provider.canAssign(input.requester, resolved.assignedTo);
          if (!authority.allowed) {
            throw new AssignmentError(
              `Cannot assign step ${step.id} to ${resolved.assignedTo}: ${authority.reason ?? "outside your organization scope"}`,
            );
          }
        }
        step.assignedTo = resolved.assignedTo;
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
      // The token decides who is asking; the body may name the same person but not another.
      const caller = await callerOf(request, runtime.provider);
      input.requester = claimedSubject(
        caller,
        input.requester,
        "requester",
      );
      const workflow = await runtime.provider.workflow(input.workflowId);
      const template = await compileWorkflow(workflow, runtime.provider, {
        schemaRef: input.schemaRef,
      });
      applyInputs(template, input.inputs);
      await applyAssignments(
        input,
        template,
        runtime.provider,
        runtime.directory,
      );
      const actsOn = input.actsOn?.length
        ? input.actsOn
        : inferRunTarget(workflow, input.inputs);

      // The runtime was resolved from the domain header (or the legacy single-domain default).
      // The ledger schema remains the isolation boundary.
      const runId = await ledger.createRun(
        runtime.domainId,
        {
          templateRef: template.ref,
          templateHash: template.hash,
          schemaRef: input.schemaRef ?? null,
          requester: input.requester,
          executor:
            input.triggerRef || input.triggerKey
              ? input.requester
              : null,
          goalText: input.goalText ?? null,
          triggerRef: input.triggerRef ?? null,
          triggerKey: input.triggerKey ?? null,
          branchId: input.branchId ?? "main",
          actsOn,
          runtimeInputs: {
            variables: input.variables ?? {},
            nodeInputs: input.inputs ?? {},
            items: input.items ?? [],
            outcomes: input.outcomes ?? [],
            assignments: input.assignments ?? {},
          },
        },
        template,
      );

      const run = input.auto === false
        ? await ledger.getRun(runId)
        : await runtime.engine.tick(
            runId,
            caller
              ? {
                  token: tokenOf(request)!,
                  principal: caller.loginCode,
                  credentialKind: caller.credentialKind,
                }
              : undefined,
          );
      response.status(201).json(run);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/runs/:id", async (request, response) => {
    try {
      await runtimeOf(request, { runId: request.params.id });
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      response.json(run);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/runs/:id/case", async (request, response) => {
    try {
      await runtimeOf(request, { runId: request.params.id });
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
      const input = caseWriteSchema.parse(request.body);
      const actor = claimedSubject(
        await callerOf(request, runtime.provider),
        input.actor,
        "requester",
      );
      response.json(await ledger.writeCase(request.params.id, actor, input.payload ?? {}, "submit"));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/case/fill", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = caseWriteSchema.parse(request.body);
      const actor = claimedSubject(
        await callerOf(request, runtime.provider),
        input.actor,
        "assignee",
      );
      response.json(await ledger.writeCase(request.params.id, actor, input.payload ?? {}, "fill"));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/case/close", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = caseWriteSchema.parse(request.body);
      const actor = claimedSubject(
        await callerOf(request, runtime.provider),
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
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const caller = await callerOf(request, runtime.provider);
      claimedSubject(caller, run.requester, "requester");
      response.json(await runtime.engine.tick(
        run.id,
        caller
          ? {
              token: tokenOf(request)!,
              principal: caller.loginCode,
              credentialKind: caller.credentialKind,
            }
          : undefined,
      ));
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
      const caller = await callerOf(request, runtime.provider);
      claimedSubject(caller, input.actor ?? run.requester, "actor");
      response.json(await ledger.cancelRun(run.id, input.reason ?? null));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/runs", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const runs = await ledger.listRuns(runtime.domainId, {
        status: typeof request.query.status === "string" ? request.query.status : undefined,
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
      // The decider is the caller, resolved from the token, not a name the body asserts.
      const caller = await callerOf(request, runtime.provider);
      input.decider = claimedSubject(
        caller,
        input.decider,
        "decider",
      );
      // The directory is read before the transaction starts, not left to a placeholder: the
      // verifier runs under the step's row lock and must not perform I/O there, but it must still
      // answer with the real membership. So load once, then check synchronously.
      const loaded = await runtime.directory.load();
      const { runId } = await ledger.decide(
        request.params.id,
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
      response.json(await runtime.engine.tick(
        runId,
        caller
          ? {
              token: tokenOf(request)!,
              principal: caller.loginCode,
              credentialKind: caller.credentialKind,
            }
          : undefined,
      ));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/work-items/:workItemId/decide", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = decideSchema.parse(request.body);
      const caller = await callerOf(request, runtime.provider);
      input.decider = claimedSubject(caller, input.decider, "decider");
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const item = run.workItems.find((candidate) => candidate.id === request.params.workItemId);
      if (!item) return response.status(404).json({ error: "Work item not found" });
      const node = run.model?.nodes.find((candidate) => candidate.id === item.nodeId);
      if (!node) return response.status(400).json({ error: "Work item has no canonical task node" });
      const loaded = await runtime.directory.load();
      await ledger.recordWorkItemDecision(
        run.id,
        item.id,
        input.decider,
        input.verdict,
        input.comment ?? null,
        (subject) =>
          workItemEligibility(node, subject.actor, input.decider, subject.requester, loaded),
      );
      response.json(
        await runtime.engine.tick(
          run.id,
          caller
            ? {
                token: tokenOf(request)!,
                principal: caller.loginCode,
                credentialKind: caller.credentialKind,
              }
            : undefined,
        ),
      );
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
      const assigner = claimedSubject(
        await callerOf(request, runtime.provider),
        input.assignedBy ?? null,
        "assigner",
      );
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      const item = run.workItems.find((candidate) => candidate.id === request.params.workItemId);
      if (!item) return response.status(404).json({ error: "Work item not found" });
      const node = run.model?.nodes.find((candidate) => candidate.id === item.nodeId);
      if (!node) return response.status(400).json({ error: "Work item has no canonical task node" });
      const authority = await runtime.provider.canAssign(assigner, input.principal);
      if (!authority.allowed) {
        const override = await runtime.provider.canReassign(assigner);
        if (!override.allowed) {
          return response.status(403).json({
            error: `Cannot assign to ${input.principal}: ${authority.reason ?? "outside your organization scope"}`,
          });
        }
      }
      const loaded = await runtime.directory.load();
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
      await ledger.assignWorkItem(run.id, item.id, input.principal, assigner);
      response.json(await runtime.engine.tick(run.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/runs/:id/work-items/:workItemId/answer", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { runId: request.params.id });
      const input = agentAnswerSchema.parse(request.body);
      const actor = claimedSubject(
        await callerOf(request, runtime.provider),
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
      const loaded = await runtime.directory.load();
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
      });
      response.json(await ledger.getRun(run.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/steps/:id/assign", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { stepId: request.params.id });
      const input = assignSchema.parse(request.body);
      const step = await ledger.getStep(request.params.id);
      if (!step) return response.status(404).json({ error: "Step not found" });
      if (step.decider !== "human") {
        return response.status(400).json({ error: "Only a human step carries an assignment" });
      }
      // Who is assigning is part of the question the platform answers, so it comes from the token.
      const assigner = claimedSubject(
        await callerOf(request, runtime.provider),
        input.assignedBy ?? null,
        "assigner",
      );
      let reassignmentAdmin = false;
      if (requiresReassignAuthority(step, assigner)) {
        const reassign = await runtime.provider.canReassign(assigner);
        if (!reassign.allowed) {
          return response.status(403).json({
            error: `Cannot reassign step ${step.stepRef} from ${step.assignedTo}: ${reassign.reason ?? "not the assignee, requester or reassignment administrator"}`,
          });
        }
        reassignmentAdmin = true;
      }
      if (input.principal) {
        // Who is assigning is part of the question: the platform's rule is "may this subject hand work to that one",
        // so an assignment that does not say who made it cannot be checked and is refused rather than stored.
        const authority = await runtime.provider.canAssign(
          assigner,
          input.principal,
        );
        if (!authority.allowed && !reassignmentAdmin) {
          const override = await runtime.provider.canReassign(assigner);
          reassignmentAdmin = override.allowed;
        }
        if (!authority.allowed && !reassignmentAdmin) {
          return response
            .status(403)
            .json({ error: `Cannot assign to ${input.principal}: ${authority.reason ?? "outside your organization scope"}` });
        }
        const loaded = await runtime.directory.load();
        const check = assertEligible(
          { stepRef: step.stepRef, assignee: step.assignee, assignedTo: null },
          input.principal,
          { requester: step.runRequester, directory: loaded },
        );
        if (!check.ok) {
          return response.status(400).json({ error: check.reason ?? "Not eligible" });
        }
      }
      await ledger.assignStep(request.params.id, input.principal ?? null, assigner);
      const run = await ledger.getRun(step.runId);
      response.json(run);
    } catch (error) {
      sendError(response, error);
    }
  });

  /** Who may decide one step, and who could be pinned to it. Answers the policy's question. */
  app.get("/steps/:id/candidates", async (request, response) => {
    try {
      const runtime = await runtimeOf(request, { stepId: request.params.id });
      const step = await ledger.getStep(request.params.id);
      if (!step) return response.status(404).json({ error: "Step not found" });
      const loaded = await runtime.directory.load();
      const expression = step.assignee ?? null;
      const roleCode = expression?.startsWith("role:") ? expression.slice(5) : null;
      response.json({
        stepId: step.id,
        stepRef: step.stepRef,
        assignee: expression,
        assignedTo: step.assignedTo,
        ...reportCandidates(loaded, roleCode),
      });
    } catch (error) {
      sendError(response, error);
    }
  });

  /** Candidates for a role code without a step: what a policy queries before creating the run. */
  app.get("/subjects", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const roleCode = typeof request.query.role === "string" ? request.query.role : null;
      const loaded = await runtime.directory.load();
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
      const run = await ledger.getRun(request.params.id);
      if (!run) return response.status(404).json({ error: "Run not found" });
      claimedSubject(
        await callerOf(request, runtime.provider),
        run.requester,
        "requester",
      );
      await ledger.bindActsOn(run.id, target);
      response.json(await ledger.getRun(run.id));
    } catch (error) {
      sendError(response, error);
    }
  });

  /**
   * The pending items one principal can act on.
   *
   * A step waits either because it is pinned to this principal or because it is a role pool this
   * principal belongs to. Filtering only on the pinned column would hide every unpinned approval
   * — which is most of them — so the pool case is resolved through the directory.
   */
  app.get("/inbox", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const assignee =
        typeof request.query.assignee === "string" ? request.query.assignee : undefined;
      const runs = await ledger.listRuns(runtime.domainId, {
        status: "waiting",
        limit: 200,
      });
      let pool: Awaited<ReturnType<RoleDirectoryLoader["load"]>> | null = null;
      if (assignee) {
        try {
          pool = await runtime.directory.load();
        } catch {
          // An unreachable directory narrows the inbox to pinned steps; it must not fail the read.
          pool = null;
        }
      }
      const items = [];
      for (const run of runs) {
        const full = await ledger.getRun(run.id);
        const waitingNodes = new Map(
          (full?.nodes ?? [])
            .filter((node) => node.status === "waiting" || node.status === "routing")
            .map((node) => [node.id, node]),
        );
        for (const workItem of full?.workItems ?? []) {
          if (!["available", "assigned", "ready"].includes(workItem.status)) continue;
          if (!waitingNodes.has(workItem.nodeId)) continue;
          const node = full?.model?.nodes.find((candidate) => candidate.id === workItem.nodeId);
          if (!node) continue;
          if (assignee) {
            const eligibility = workItemEligibility(
              node,
              workItem.actor,
              assignee,
              full?.requester ?? "",
              pool ?? {
                subjects: [],
                roleIdsByCode: new Map(),
                singleSubject: null,
              },
            );
            if (!eligibility.ok) continue;
          }
          items.push({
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
            waitingSince: workItem.updatedAt,
          });
        }
        for (const step of full?.steps ?? []) {
          if (step.status !== "waiting") continue;
          if (assignee) {
            const pinned = step.assignedTo ?? null;
            let eligible = pinned ? samePrincipalLoose(pinned, assignee) : false;
            if (!eligible && !pinned && pool) {
              eligible = assertEligible(
                { stepRef: step.stepRef, assignee: step.assignee, assignedTo: null },
                assignee,
                { requester: full?.requester ?? "", directory: pool },
              ).ok;
            }
            if (!eligible) continue;
          }
          items.push({
            runId: run.id,
            stepId: step.id,
            stepRef: step.stepRef,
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
      const workflow = await runtime.provider.workflow(request.params.id);
      response.json(await compileWorkflow(workflow, runtime.provider));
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
      const caller = await callerOf(request, runtime.provider);
      if (input.executeAs && caller
        && !samePrincipalLoose(input.executeAs, caller.loginCode)
        && input.executeAs !== caller.id) {
        return response.status(403).json({ error: "A mailbox item cannot execute as another subject" });
      }
      if (input.onBehalfOf && caller && !samePrincipalLoose(input.onBehalfOf, caller.loginCode)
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
        onBehalfOf: input.onBehalfOf,
        input: input.input,
      });
      response.status(202).json(item);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.get("/agent-mailbox/items/:id", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      response.json(item);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/agent-mailbox/items/:id/answer", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const input = agentMailboxAnswerSchema.parse(request.body);
      await runtime.mailboxWorker.answer(request.params.id, input);
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      response.json(item);
    } catch (error) {
      sendError(response, error);
    }
  });

  app.post("/agent-mailbox/items/:id/cancel", async (request, response) => {
    try {
      const runtime = await runtimeOf(request);
      const input = mailboxCancelSchema.parse(request.body ?? {});
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      const caller = await callerOf(request, runtime.provider);
      if (
        caller
        && item.onBehalfOf
        && !samePrincipalLoose(item.onBehalfOf, caller.loginCode)
        && item.onBehalfOf !== caller.id
      ) {
        return response.status(403).json({ error: "A mailbox item cannot be cancelled by another subject" });
      }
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
      const item = await ledger.getAgentMailboxItem(runtime.domainId, request.params.id);
      if (!item) return response.status(404).json({ error: "Agent mailbox item not found" });
      const caller = await callerOf(request, runtime.provider);
      const subject = item.onBehalfOf ?? item.executeAs;
      if (
        caller
        && subject
        && !samePrincipalLoose(subject, caller.loginCode)
        && subject !== caller.id
      ) {
        return response.status(403).json({ error: "A mailbox item cannot be retried by another subject" });
      }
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

function samePrincipalLoose(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase();
}

function workItemEligibility(
  node: TaskNode,
  assignedActor: string | null,
  decider: string,
  requester: string,
  directory: Awaited<ReturnType<RoleDirectoryLoader["load"]>>,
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
      : error instanceof DomainRequiredError
        ? 400
        : error instanceof DomainMismatchError
          ? 403
          : error instanceof DomainNotConfiguredError
            ? 404
      : error instanceof IdentityMismatch || error instanceof AssignmentError || /not eligible to decide/i.test(message)
        ? 403
        : /not found/i.test(message)
          ? 404
          : /duplicate key|unique constraint/i.test(message)
            ? 409
            : 400;
  response.status(status).json({ error: message });
}
