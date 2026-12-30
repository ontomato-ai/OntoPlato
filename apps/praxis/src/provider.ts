import crypto from "node:crypto";
import { Agent } from "undici";
import type { Config, DomainConfig } from "./config.js";
import type {
  CapabilityDescription,
  DomainSubject,
  GrantRow,
  PlatformCredential,
  RuleActorContext,
  RunRecord,
  StepActorPolicy,
  StepRecord,
  StepCandidate,
  StepCandidatesResult,
  VerifiedCaller,
  WorkflowActionDefinition,
  WorkflowDefinition,
  WorkflowStepExecution,
} from "./types.js";

// Action execution owns its deadline; the HTTP client's five-minute header timer must not end it early.
const actionDispatcher = new Agent({ headersTimeout: 0, bodyTimeout: 0 });

export type CallerCoordinate =
  | { runId: string; workItemId?: string }
  | { mailboxItemId: string };

export type RunCredentialCoordinate =
  | { runId: string; purpose: "requester" | "triggerExecutor" | "system" }
  | { runId: string; workItemId: string }
  | { mailboxItemId: string };

export interface PraxisIssuedCredential {
  credential: PlatformCredential;
  principal: string;
  userId: string;
}

export interface AgentTaskRunInput {
  requestId: string;
  agentId: string;
  instruction: string;
  outputMode: "text" | "json";
  timeoutMs: number;
  runId: string;
  workflowId: string;
  nodeId: string;
  workItemId: string;
  workItemKey: string;
  requester: string;
  triggerRef: string | null;
  input: Record<string, unknown>;
  executeAs?: string;
  onBehalfOf?: string;
}

export interface AgentTaskResumeInput {
  requestId: string;
  sessionId: string;
  questionRequestId?: string;
  message: string;
  selectedOption?: number;
  outputMode: "text" | "json";
  timeoutMs: number;
  executeAs?: string;
}

export interface AgentTaskInspectionInput {
  sessionId: string;
  agentRunId?: string | null;
  questionRequestId?: string;
  outputMode: "text" | "json";
}

export interface AgentTaskQuestion {
  requestId?: string;
  message: string;
  defaultAssumption?: string;
  options?: unknown[];
}

export type AgentTaskRunResult =
  | {
      status: "completed";
      sessionId: string;
      agentRunId: string;
      text: string;
      output: unknown;
    }
  | {
      status: "waiting_input";
      sessionId: string;
      agentRunId: string;
      question: AgentTaskQuestion;
    };

export type AgentTaskInspection =
  | {
      status: "waiting_input";
      sessionId: string;
      agentRunId: string | null;
      question: AgentTaskQuestion;
    }
  | {
      status: "pending";
      sessionId: string;
      agentRunId: string | null;
    }
  | {
      status: "completed";
      sessionId: string;
      agentRunId: string;
      text: string;
      output: unknown;
    }
  | {
      status: "failed";
      sessionId: string;
      agentRunId: string | null;
      error: string;
    };

/** Upstream platform HTTP error whose status (e.g. 401/403/404) should be preserved by Praxis. */
export class PlatformHttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "PlatformHttpError";
  }
}

export function credentialHeaders(credential: PlatformCredential): Record<string, string> {
  return credential.kind === "apiKey"
    ? { "x-api-key": credential.value }
    : { tk: credential.value };
}

/**
 * The only coupling between Ontopraxis and Ontomato.
 *
 * Reads go through the platform's semantic API (workflow definitions, step candidates, action
 * metadata), writes go through /action/execute. Ontopraxis never opens a business-database
 * connection, never stores platform user passwords, and never logs in with account credentials.
 */
export class OntomatoProvider {
  constructor(
    private readonly config: Config,
    private readonly domain: DomainConfig,
  ) {}

  private get base(): string {
    return this.config.ONTOMATO_BASE_URL.replace(/\/+$/, "");
  }

  private get requestLanguage(): string {
    return this.config.ONTOMATO_LANGUAGE;
  }

  private async post(
    path: string,
    body: unknown,
    credential: PlatformCredential,
  ): Promise<unknown> {
    const response = await fetch(`${this.base}/api/data-query${path}`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        ...credentialHeaders(credential),
        "Accept-Language": this.requestLanguage,
      },
      body: JSON.stringify(body ?? {}),
    });
    const text = await response.text();
    let parsed: { success?: boolean; message?: string; data?: unknown };
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new PlatformHttpError(
        response.status,
        `${path} returned ${response.status}: ${text.slice(0, 300)}`,
      );
    }
    if (!response.ok || parsed.success === false) {
      const status = !response.ok ? response.status : 400;
      throw new PlatformHttpError(
        status,
        `${path} failed (${response.status}): ${parsed.message ?? text.slice(0, 300)}`,
      );
    }
    return parsed.data !== undefined ? parsed.data : parsed;
  }

  async describe(
    ref: string,
    workflow?: WorkflowDefinition,
    credential?: PlatformCredential,
  ): Promise<CapabilityDescription> {
    const actionId = this.actionId(ref);
    let action: WorkflowActionDefinition | null | undefined = workflow?.executionActions?.[actionId];
    if (!action) {
      if (!credential) {
        throw new Error(`Platform credential is required to describe action ${actionId}`);
      }
      action = (await this.post(
        "/action/queryById",
        { id: actionId, purpose: "execute" },
        credential,
      )) as WorkflowActionDefinition | null;
    }
    if (!action) throw new Error(`Action not found: ${actionId}`);
    return {
      ref,
      approvalMode:
        action.approvalMode === "auto" ||
        action.approvalMode === "twoKeys" ||
        action.approvalMode === "human"
          ? action.approvalMode
          : this.config.ONTOMATO_ACTION_DEFAULT_APPROVAL,
      deterministic: true,
      compiledHash: action.codeHash,
      parameterNames: action.function?.parameters
        ?.map((parameter) => parameter.name)
        .filter((name): name is string => typeof name === "string"),
    };
  }

  private actionId(ref: string): string {
    const [kind, id] = ref.split(":", 2);
    if (kind !== "action" || !id) throw new Error(`Unsupported capability: ${ref}`);
    return id;
  }

  /**
   * Who can act in this domain, with their effective roles.
   *
   * Runs strictly under the caller's own credential so management directory permissions
   * (`MEMBERS_READ`) are enforced by data-engine without bypass.
   */
  async subjects(credential: PlatformCredential): Promise<DomainSubject[]> {
    const data = (await this.post("/platform/governance/members", {}, credential)) as
      | { members?: Array<Partial<DomainSubject>> }
      | null;
    const rows = data?.members;
    if (!Array.isArray(rows)) return [];
    return rows
      .filter((item) => typeof item?.loginCode === "string" || typeof item?.id === "string")
      .map((item) => ({
        id: String(item.id ?? item.loginCode ?? ""),
        loginCode: String(item.loginCode ?? item.id ?? ""),
        displayName: String(item.displayName ?? item.loginCode ?? item.id ?? ""),
        roleIds: Array.isArray(item.roleIds) ? item.roleIds.map((id) => String(id)) : [],
      }));
  }

  /**
   * The published grants of this domain, read strictly under the caller's own credential.
   */
  async grants(credential: PlatformCredential): Promise<GrantRow[]> {
    const data = (await this.post("/workflow/grants", {}, credential)) as
      | Array<Partial<GrantRow>>
      | null;
    if (!Array.isArray(data)) return [];
    return data.map((item) => ({
      roleId: item.roleId == null ? null : String(item.roleId),
      roleCode: item.roleCode == null ? null : String(item.roleCode),
      capabilityKind: item.capabilityKind == null ? null : String(item.capabilityKind),
      capabilityId: item.capabilityId == null ? null : String(item.capabilityId),
      workflowId: item.workflowId == null ? null : String(item.workflowId),
      stepNo: typeof item.stepNo === "number" ? item.stepNo : null,
      scope: item.scope == null ? null : String(item.scope),
    }));
  }

  /**
   * Live eligible candidates for one step or node of an active workflow revision.
   *
   * Authenticated with Praxis's service identity so advancing a workflow never borrows the
   * current operator's member-directory permissions. Handles role, principal, and any assignment
   * through one unified endpoint in data-engine.
   */
  async stepCandidates(
    workflowId: string,
    version: number,
    step: number | string,
  ): Promise<StepCandidatesResult> {
    const coordinates = typeof step === "number" ? { stepNo: step } : { nodeId: step };
    const response = await this.praxisPost("step-candidates", {
      domainId: this.domain.domainId,
      workflowId,
      version,
      ...coordinates,
    });
    const data = await this.jsonResponse<{
      workflowId?: string;
      version?: number;
      stepNo?: number;
      nodeId?: string | null;
      eligibleKind?: string | null;
      roleCode?: string | null;
      principal?: string | null;
      degraded?: boolean;
      candidates?: Array<Partial<StepCandidate>>;
    }>(response, "step-candidates");
    const rawCandidates = Array.isArray(data.candidates) ? data.candidates : [];
    return {
      workflowId: String(data.workflowId ?? workflowId),
      version: Number(data.version ?? version),
      stepNo: Number(data.stepNo ?? (typeof step === "number" ? step : 0)),
      nodeId: data.nodeId == null ? null : String(data.nodeId),
      eligibleKind: data.eligibleKind == null ? null : String(data.eligibleKind),
      roleCode: data.roleCode == null ? null : String(data.roleCode),
      principal: data.principal == null ? null : String(data.principal),
      degraded: data.degraded === true,
      candidates: rawCandidates
        .filter((item) => typeof item?.loginCode === "string" || typeof item?.id === "string")
        .map((item) => ({
          id: String(item.id ?? item.loginCode ?? ""),
          loginCode: String(item.loginCode ?? item.id ?? ""),
          displayName: String(item.displayName ?? item.loginCode ?? item.id ?? ""),
        })),
    };
  }

  /**
   * Verify that the caller is admitted to start an active workflow revision.
   *
   * Uses the same start-node step-admission rule enforced for scheduled and event triggers.
   */
  async authorizeStart(
    workflowId: string,
    version: number,
    userId: string,
    acceptLanguage?: string,
  ): Promise<void> {
    const trimmedLanguage = acceptLanguage?.trim();
    const language = trimmedLanguage && trimmedLanguage !== "*" ? trimmedLanguage : this.requestLanguage;
    const response = await this.praxisPost(
      "can-start",
      {
        domainId: this.domain.domainId,
        workflowId,
        version,
        userId,
      },
      undefined,
      "POST",
      language,
    );
    const body = await this.jsonResponse<{
      allowed?: boolean;
      message?: string;
      error?: { message?: string };
    }>(response, "can-start");
    if (body.allowed !== true) {
      throw new PlatformHttpError(
        403,
        body.error?.message ?? body.message ?? "Workflow start authorization refused",
      );
    }
  }

  /**
   * May the authenticated caller assign work to `to`?
   *
   * Data-engine always evaluates `from` from the caller's own verified credential.
   */
  async canAssign(
    to: string,
    credential: PlatformCredential,
  ): Promise<{ allowed: boolean; reason: string | null }> {
    const data = (await this.post("/workflow/can-assign", { to }, credential)) as
      | { allowed?: boolean; reason?: string | null }
      | null;
    return { allowed: data?.allowed === true, reason: data?.reason ?? null };
  }

  /**
   * May the authenticated caller override an existing pin?
   *
   * Data-engine evaluates live management-role membership for the caller's own credential without
   * exposing the domain role directory.
   */
  async canReassign(
    credential: PlatformCredential,
  ): Promise<{ allowed: boolean; reason: string | null }> {
    try {
      const data = (await this.post("/workflow/can-reassign", {}, credential)) as
        | { allowed?: boolean; reason?: string | null }
        | null;
      return { allowed: data?.allowed === true, reason: data?.reason ?? null };
    } catch {
      return { allowed: false, reason: "Reassignment authority could not be verified" };
    }
  }

  async stepCredential(
    workflowId: string,
    version: number,
    step: number | string,
  ): Promise<PlatformCredential> {
    const coordinates = typeof step === "number" ? { stepNo: step } : { nodeId: step };
    return (await this.issuePraxisCredential("step-credential", { workflowId, version, ...coordinates })).credential;
  }

  async workflowExecutionCredential(
    workflowId: string,
    version: number,
    step: number | string,
  ): Promise<PraxisIssuedCredential> {
    const coordinates = typeof step === "number" ? { stepNo: step } : { nodeId: step };
    return this.issuePraxisCredential("step-credential", { workflowId, version, ...coordinates, purpose: "execution" });
  }

  async runCredential(coordinate: RunCredentialCoordinate): Promise<PraxisIssuedCredential> {
    return this.issuePraxisCredential("run-credential", coordinate);
  }

  async registerCaller(coordinate: CallerCoordinate, credential: PlatformCredential): Promise<void> {
    const response = await this.praxisPost("caller-registration", coordinate, credential);
    if (!response.ok) await this.jsonResponse(response, "caller-registration");
  }

  async closeRegistration(coordinate: { runId: string } | { mailboxItemId: string }): Promise<void> {
    const response = await this.praxisPost("caller-registration", { domainId: this.domain.domainId, ...coordinate },
      undefined, "DELETE");
    if (!response.ok) await this.jsonResponse(response, "close caller registration");
  }

  private async issuePraxisCredential(
    operation: string,
    coordinate: Record<string, unknown>,
  ): Promise<PraxisIssuedCredential> {
    const response = await this.praxisPost(operation, { domainId: this.domain.domainId, ...coordinate });
    const issued = await this.jsonResponse<{
      apiKey: string;
      loginCode: string;
      executionUserId: string;
    }>(response, operation);
    if (!issued.apiKey) throw new PlatformHttpError(response.status, `${operation} returned no API key`);
    return {
      credential: { kind: "apiKey", value: issued.apiKey },
      principal: issued.loginCode,
      userId: issued.executionUserId,
    };
  }

  private async praxisPost(
    operation: string,
    body: Record<string, unknown>,
    credential?: PlatformCredential,
    method = "POST",
    language?: string,
  ): Promise<Response> {
    const internalBase = this.config.DATA_QUERY_BASE_URL?.replace(/\/+$/, "");
    const adminToken = this.config.ONTOPRAXIS_ADMIN_TOKEN;
    if (!internalBase || !adminToken) {
      throw new Error("DATA_QUERY_BASE_URL and ONTOPRAXIS_ADMIN_TOKEN are required for Praxis credentials");
    }
    return fetch(`${internalBase}/internal/praxis/${operation}`, {
      method,
      headers: {
        "content-type": "application/json",
        "x-ontopraxis-admin-token": adminToken,
        ...(language ? { "Accept-Language": language } : {}),
        ...(credential ? credentialHeaders(credential) : {}),
      },
      body: JSON.stringify(body),
    });
  }

  /**
   * Evaluate a deterministic MetricView rule and return a concrete eligible actor.
   *
   * Uses the declared step execution principal's background API key when configured; otherwise
   * uses the current request caller's credential. Always validates the proposed actor against live
   * step candidates.
   */
  async resolveRuleActor(
    policy: StepActorPolicy,
    context: RuleActorContext,
    callerCredential?: PlatformCredential,
  ): Promise<{ principal: string; reason: string }> {
    if (policy.mode !== "rule" || !policy.metricViewId || !policy.metricRevision) {
      throw new Error("Rule actorPolicy is incomplete");
    }
    const credential = policy.executionPrincipalId?.trim()
      ? await this.stepCredential(context.workflowId, context.version, context.nodeId ?? context.stepNo)
      : callerCredential;
    if (!credential) {
      throw new Error(
        "A caller credential or step executionPrincipalId is required to evaluate rule actorPolicy",
      );
    }
    const parameters = await this.ruleParameters(policy, context, credential);
    const body: Record<string, unknown> = {
      id: policy.metricViewId,
      revision: policy.metricRevision,
    };
    if (Object.keys(parameters).length > 0) {
      body.parameters = parameters;
    }
    const output = (await this.post(
      "/ontology/query/metrics/execute",
      body,
      credential,
    )) as {
      rows?: Array<Record<string, unknown>>;
    } | null;
    const field = policy.principalField ?? "principal";
    const rawProposed = output?.rows?.[0]?.[field];
    if (rawProposed == null || String(rawProposed).trim() === "") {
      throw new Error(`Rule MetricView returned no ${field}`);
    }
    const proposed = policy.valueMap?.[String(rawProposed)] ?? String(rawProposed);
    const candidateResult = context.candidateResult ?? await this.stepCandidates(
      context.workflowId,
      context.version,
      context.nodeId ?? context.stepNo,
    );
    if (candidateResult.eligibleKind === "requester") {
      if (proposed.trim().toLowerCase() !== context.requester.trim().toLowerCase()) {
        throw new Error(
          `Rule selected ${proposed}, which is outside the step candidate set`,
        );
      }
      return {
        principal: context.requester,
        reason: `MetricView ${policy.metricViewId} selected ${context.requester}`,
      };
    }
    if (candidateResult.degraded) {
      return {
        principal: proposed,
        reason: `MetricView ${policy.metricViewId} selected ${proposed}`,
      };
    }
    const match = candidateResult.candidates.find(
      (candidate) =>
        candidate.id === proposed ||
        candidate.loginCode.toLowerCase() === proposed.toLowerCase(),
    );
    if (!match) {
      throw new Error(
        `Rule selected ${proposed}, which is outside the step candidate set`,
      );
    }
    return {
      principal: match.loginCode,
      reason: `MetricView ${policy.metricViewId} selected ${match.loginCode}`,
    };
  }

  private async ruleParameters(
    policy: StepActorPolicy,
    context: RuleActorContext,
    credential: PlatformCredential,
  ): Promise<Record<string, unknown>> {
    const parameters = { ...(policy.parameters ?? {}) };
    const bindings = policy.parameterBindings ?? {};
    if (Object.keys(bindings).length === 0) return parameters;

    const businessFields = new Set<string>();
    const expressions = Object.entries(bindings).map(([parameter, expression]) => {
      if (!expression.startsWith("$")) {
        throw new Error(
          `Rule parameter binding ${parameter} must start with $, for example $business.main_dept`,
        );
      }
      const source = expression.slice(1);
      if (source.startsWith("business.")) businessFields.add(source.slice("business.".length));
      return { parameter, source };
    });

    let business: Record<string, unknown> = {};
    if (businessFields.size > 0) {
      if (!context.businessRef) {
        throw new Error("Rule parameter binding references business fields without a Run target");
      }
      business = await this.readBusinessObject(
        context.businessRef,
        [...businessFields],
        credential,
      );
    }

    for (const { parameter, source } of expressions) {
      parameters[parameter] = this.ruleContextValue(source, context, business);
    }
    return parameters;
  }

  private ruleContextValue(
    source: string,
    context: RuleActorContext,
    business: Record<string, unknown>,
  ): unknown {
    switch (source) {
      case "run.id":
        return context.runId;
      case "run.templateRef":
        return context.templateRef;
      case "run.requester":
        return context.requester;
      case "step.id":
        return context.stepId;
      case "step.ref":
        return context.stepRef;
      case "step.roleCode":
        return context.roleCode;
      case "business.className":
        return context.businessRef?.className ?? null;
      case "business.id":
        return context.businessRef?.targetId ?? null;
      default:
        if (source.startsWith("business.")) {
          const field = source.slice("business.".length);
          if (!Object.hasOwn(business, field)) {
            throw new Error(`Rule parameter binding requested a missing business field: ${field}`);
          }
          return business[field];
        }
        throw new Error(`Unknown rule parameter source: $${source}`);
    }
  }

  private async readBusinessObject(
    ref: { className: string; targetId: string },
    fields: string[],
    credential: PlatformCredential,
  ): Promise<Record<string, unknown>> {
    const selected = [...new Set(["id", ...fields])];
    const dsl = {
      problem: `read ${ref.className} ${ref.targetId}`,
      answer: {
        steps: [
          {
            graph: {
              patterns: [
                {
                  objects: [
                    {
                      idx: 0,
                      variable: "target",
                      class: ref.className,
                      conditions: {
                        properties: { field: "id", operator: "=", value: ref.targetId },
                      },
                    },
                  ],
                  pattern_logic: "and",
                },
              ],
              pattern_logic: "and",
            },
            output: {
              to_user: true,
              fields: selected.map((field) => ({
                variable: "target",
                field,
                as: field,
              })),
              limit: { offset: 0, count: 1 },
            },
          },
        ],
      },
    };
    const rows = (await this.post(
      "/ontology/query/execute-dsl",
      { dsl },
      credential,
    )) as Array<Record<string, unknown>> | null;
    if (!Array.isArray(rows) || rows.length === 0) {
      throw new Error(`Rule target not found: ${ref.className}/${ref.targetId}`);
    }
    const envelope = rows[0]!;
    const answer = envelope.answer;
    if (Array.isArray(answer)) {
      const row = answer[0];
      if (!row || typeof row !== "object") {
        throw new Error(`Rule target query returned no row: ${ref.className}/${ref.targetId}`);
      }
      return row as Record<string, unknown>;
    }
    return envelope;
  }

  /**
   * Perform one Agent WorkItem through the same assistant session API people
   * use. The Agent owns tool selection and business execution; Praxis only
   * freezes the task context and records its final output.
   */
  async runAgentTask(
    input: AgentTaskRunInput,
    credential?: PlatformCredential,
  ): Promise<AgentTaskRunResult> {
    if (!credential) throw new Error("A platform credential is required for Agent execution");
    const headers = {
      ...credentialHeaders(credential),
      "content-type": "application/json",
      "accept-language": this.requestLanguage,
    };
    const sessionResponse = await fetch(`${this.base}/api/assistant/sessions`, {
      method: "POST",
      headers: { ...headers, "Idempotency-Key": stableUuid(`${input.requestId}:session`) },
      body: JSON.stringify({ agentId: input.agentId }),
    });
    const sessionBody = await this.jsonResponse<{ session?: { id?: string } }>(
      sessionResponse,
      "create Agent task session",
    );
    const sessionId = sessionBody.session?.id;
    if (!sessionId) throw new Error("Agent task session id is missing");

    const variables = {
      operation: "perform-workflow-work-item",
      runId: input.runId,
      workflowId: input.workflowId,
      nodeId: input.nodeId,
      workItemId: input.workItemId,
      workItemKey: input.workItemKey,
      requester: input.requester,
      triggerRef: input.triggerRef,
      executeAs: input.executeAs ?? null,
      onBehalfOf: input.onBehalfOf ?? null,
      input: input.input,
    };
    const response = await fetch(
      `${this.base}/api/assistant/sessions/${encodeURIComponent(sessionId)}/runs`,
      {
        method: "POST",
        headers: { ...headers, "Idempotency-Key": stableUuid(`${input.requestId}:run`) },
        body: JSON.stringify({
          message:
            `${input.instruction}\n\n` +
            "You are performing one formal workflow WorkItem. Use the available tools and permissions " +
            "to complete the requested work, then return the final business result. Do not claim or " +
            `complete a different WorkItem. variables:\n${JSON.stringify(variables)}`,
          variables,
        }),
      },
    );
    const runBody = await this.jsonResponse<{
      delivery?: { runId?: string };
      snapshot?: { run?: { id?: string } };
    }>(response, "start Agent task run");
    const agentRunId = runBody.delivery?.runId ?? runBody.snapshot?.run?.id;
    if (!agentRunId) throw new Error("Agent task run id is missing");

    const deadline = Date.now() + input.timeoutMs;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      const snapshotResponse = await fetch(
        `${this.base}/api/assistant/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(agentRunId)}`,
        { headers },
      );
      const snapshot = await this.jsonResponse<{
        run?: { status?: string; errorMessage?: string | null };
        messages?: Array<{ message?: { role?: string; content?: unknown } }>;
        pendingQuestions?: unknown[];
      }>(snapshotResponse, "read Agent task run");
      const pendingQuestion = agentPendingQuestion(snapshot.pendingQuestions);
      if (pendingQuestion) {
        return {
          status: "waiting_input",
          sessionId,
          agentRunId,
          question: pendingQuestion,
        };
      }
      if (snapshot.run?.status !== "stopped") continue;
      if (snapshot.run.errorMessage) throw new Error(snapshot.run.errorMessage);
      const assistant = [...(snapshot.messages ?? [])]
        .reverse()
        .find((message) => message.message?.role === "assistant");
      const text = messageContent(assistant?.message?.content).trim();
      if (!text) throw new Error("Agent task returned no final message");
      return {
        status: "completed",
        sessionId,
        agentRunId,
        text,
        output: input.outputMode === "json" ? parseAgentJson(text) : text,
      };
    }
    throw new Error("Agent task timed out");
  }

  async resumeAgentTask(
    input: AgentTaskResumeInput,
    credential?: PlatformCredential,
  ): Promise<AgentTaskRunResult> {
    if (!credential) throw new Error("A platform credential is required for Agent execution");
    const headers = {
      ...credentialHeaders(credential),
      "content-type": "application/json",
      "accept-language": this.requestLanguage,
    };
    const response = await fetch(
      `${this.base}/api/assistant/sessions/${encodeURIComponent(input.sessionId)}/runs`,
      {
        method: "POST",
        headers: { ...headers, "Idempotency-Key": stableUuid(`${input.requestId}:resume`) },
        body: JSON.stringify({
          message: input.message,
          replyTo: input.questionRequestId,
          selectedOption: input.selectedOption,
        }),
      },
    );
    const runBody = await this.jsonResponse<{
      delivery?: { runId?: string };
      snapshot?: { run?: { id?: string } };
    }>(response, "resume Agent task run");
    const agentRunId = runBody.delivery?.runId ?? runBody.snapshot?.run?.id;
    if (!agentRunId) throw new Error("Resumed Agent task run id is missing");

    const deadline = Date.now() + input.timeoutMs;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 500));
      const snapshotResponse = await fetch(
        `${this.base}/api/assistant/sessions/${encodeURIComponent(input.sessionId)}/runs/${encodeURIComponent(agentRunId)}`,
        { headers },
      );
      const snapshot = await this.jsonResponse<{
        run?: { status?: string; errorMessage?: string | null };
        messages?: Array<{ message?: { role?: string; content?: unknown } }>;
        pendingQuestions?: unknown[];
      }>(snapshotResponse, "read resumed Agent task run");
      const pendingQuestion = agentPendingQuestion(snapshot.pendingQuestions);
      if (pendingQuestion) {
        return {
          status: "waiting_input",
          sessionId: input.sessionId,
          agentRunId,
          question: pendingQuestion,
        };
      }
      if (snapshot.run?.status !== "stopped") continue;
      if (snapshot.run.errorMessage) throw new Error(snapshot.run.errorMessage);
      const assistant = [...(snapshot.messages ?? [])]
        .reverse()
        .find((message) => message.message?.role === "assistant");
      const text = messageContent(assistant?.message?.content).trim();
      if (!text) throw new Error("Resumed Agent task returned no final message");
      return {
        status: "completed",
        sessionId: input.sessionId,
        agentRunId,
        text,
        output: input.outputMode === "json" ? parseAgentJson(text) : text,
      };
    }
    throw new Error("Resumed Agent task timed out");
  }

  /**
   * Observe a parked Agent task after the human may have answered it through
   * any conversation surface. The answer notification is the authority: a
   * stopped run without an agent-answer for the recorded question is not a
   * completed WorkItem.
   */
  async inspectAgentTask(
    input: AgentTaskInspectionInput,
    credential?: PlatformCredential,
  ): Promise<AgentTaskInspection> {
    if (!credential) throw new Error("A platform credential is required for Agent execution");
    const response = await fetch(
      `${this.base}/api/assistant/sessions/${encodeURIComponent(input.sessionId)}`,
      {
        headers: {
          ...credentialHeaders(credential),
          "accept-language": this.requestLanguage,
        },
      },
    );
    const snapshot = await this.jsonResponse<AgentTaskSessionSnapshot>(
      response,
      "inspect Agent task session",
    );
    const latestRun = snapshot.latestRun?.run ?? null;
    const agentRunId = latestRun?.id ?? input.agentRunId ?? null;
    const pendingQuestion = agentPendingQuestion(snapshot.pendingQuestions);
    if (pendingQuestion) {
      return {
        status: "waiting_input",
        sessionId: input.sessionId,
        agentRunId,
        question: pendingQuestion,
      };
    }
    if (!input.questionRequestId) {
      return { status: "pending", sessionId: input.sessionId, agentRunId };
    }
    const answer = [...(snapshot.messages ?? [])]
      .reverse()
      .find((record) => isAgentAnswer(record, input.questionRequestId!));
    if (!answer) {
      return { status: "pending", sessionId: input.sessionId, agentRunId };
    }
    if (!latestRun || !agentRunId || latestRun.status !== "stopped") {
      return { status: "pending", sessionId: input.sessionId, agentRunId };
    }
    if (latestRun.errorMessage) {
      return {
        status: "failed",
        sessionId: input.sessionId,
        agentRunId,
        error: latestRun.errorMessage,
      };
    }
    const assistant = [...(snapshot.latestRun?.messages ?? [])]
      .reverse()
      .find((record) => record.message?.role === "assistant"
        && messageContent(record.message.content).trim());
    if (!assistant) {
      return { status: "pending", sessionId: input.sessionId, agentRunId };
    }
    const answerTimestamp = messageTimestamp(answer);
    const assistantTimestamp = messageTimestamp(assistant);
    const sameStoredRun = input.agentRunId !== null
      && input.agentRunId !== undefined
      && agentRunId === input.agentRunId;
    if (sameStoredRun
      && (answerTimestamp === null || assistantTimestamp === null
        || assistantTimestamp < answerTimestamp)) {
      // The resumed run is not projected yet; the last answer belongs to the
      // run that asked the question, not to the completed WorkItem.
      return { status: "pending", sessionId: input.sessionId, agentRunId };
    }
    const text = messageContent(assistant.message?.content).trim();
    let output: unknown;
    try {
      output = input.outputMode === "json" ? parseAgentJson(text) : text;
    } catch (error) {
      return {
        status: "failed",
        sessionId: input.sessionId,
        agentRunId,
        error: error instanceof Error ? error.message : String(error),
      };
    }
    return {
      status: "completed",
      sessionId: input.sessionId,
      agentRunId,
      text,
      output,
    };
  }

  async resolveAgentActor(
    policy: StepActorPolicy,
    context: {
      runId: string;
      stepId: string;
      stepRef: string;
      requester: string;
      roleCode: string | null;
      candidates: StepCandidate[];
      businessRef?: { className: string; targetId: string } | null;
    },
    credential: PlatformCredential,
  ): Promise<{ principal: string; reason: string; evidence: unknown[] }> {
    if (policy.mode !== "agent" || !policy.agentId) {
      throw new Error("Agent actorPolicy is incomplete");
    }
    const headers = {
      ...credentialHeaders(credential),
      "content-type": "application/json",
      "accept-language": this.requestLanguage,
    };
    const sessionResponse = await fetch(`${this.base}/api/assistant/sessions`, {
      method: "POST",
      headers: { ...headers, "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ agentId: policy.agentId }),
    });
    const sessionBody = await this.jsonResponse<{ session?: { id?: string } }>(
      sessionResponse,
      "create assignment Agent session",
    );
    const sessionId = sessionBody.session?.id;
    if (!sessionId) throw new Error("Assignment Agent session id is missing");

    const variables = {
      operation: "propose-workflow-assignment",
      runId: context.runId,
      stepId: context.stepId,
      stepRef: context.stepRef,
      requester: context.requester,
      roleCode: context.roleCode,
      candidates: context.candidates.map((candidate) => ({
        principal: candidate.loginCode,
        displayName: candidate.displayName,
        id: candidate.id,
      })),
      businessRef: context.businessRef ?? null,
      actorPolicy: policy,
    };
    const runResponse = await fetch(
      `${this.base}/api/assistant/sessions/${encodeURIComponent(sessionId)}/runs`,
      {
        method: "POST",
        headers: { ...headers, "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          message:
            "Act as a workflow assignment policy. Select exactly one principal from variables.candidates. " +
            "Return only JSON with assignedTo, reason and evidence. Do not call assign, decide, run, or any write tool.",
          variables,
        }),
      },
    );
    const runBody = await this.jsonResponse<{
      delivery?: { runId?: string };
      snapshot?: { run?: { id?: string } };
    }>(runResponse, "start assignment Agent run");
    const runId = runBody.delivery?.runId ?? runBody.snapshot?.run?.id;
    if (!runId) throw new Error("Assignment Agent run id is missing");

    const deadline = Date.now() + 90_000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 1_000));
      const snapshotResponse = await fetch(
        `${this.base}/api/assistant/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(runId)}`,
        { headers },
      );
      const snapshot = await this.jsonResponse<{
        run?: { status?: string; errorMessage?: string | null };
        messages?: Array<{ message?: { role?: string; content?: unknown } }>;
        pendingQuestions?: unknown[];
      }>(snapshotResponse, "read assignment Agent run");
      if (agentPendingQuestion(snapshot.pendingQuestions)) {
        throw new Error("Assignment Agent requested human input");
      }
      if (snapshot.run?.status !== "stopped") continue;
      if (snapshot.run.errorMessage) throw new Error(snapshot.run.errorMessage);
      const assistant = [...(snapshot.messages ?? [])]
        .reverse()
        .find((message) => message.message?.role === "assistant");
      const text = messageContent(assistant?.message?.content);
      const proposal = parseAssignmentProposal(text);
      const assignedTo = String(proposal.assignedTo ?? "").trim();
      if (!assignedTo) throw new Error("Assignment Agent returned no assignedTo");
      return {
        principal: assignedTo,
        reason: String(proposal.reason ?? "Agent assignment"),
        evidence: Array.isArray(proposal.evidence) ? proposal.evidence : [],
      };
    }
    throw new Error("Assignment Agent timed out");
  }

  private async jsonResponse<T>(response: Response, operation: string): Promise<T> {
    const text = await response.text();
    let body: T & { error?: { message?: string }; message?: string };
    try {
      body = JSON.parse(text) as T & { error?: { message?: string }; message?: string };
    } catch {
      throw new PlatformHttpError(
        response.status,
        `${operation} returned ${response.status}: ${text.slice(0, 300)}`,
      );
    }
    if (!response.ok) {
      throw new PlatformHttpError(
        response.status,
        body.error?.message ?? body.message ?? `${operation} failed (${response.status})`,
      );
    }
    return body;
  }

  /**
   * Resolve a caller's identity and verified credential kind from presented credential candidates.
   *
   * <p>Verified live on every request without caching so revoked tokens or API keys stop working
   * immediately. Accepts interactive login tokens (`tk`) and API keys (`x-api-key`), and ensures
   * the credential belongs to this workflow domain.</p>
   */
  async whoami(
    presented: PlatformCredential | PlatformCredential[],
  ): Promise<VerifiedCaller | null> {
    const candidates = Array.isArray(presented) ? presented : [presented];
    for (const candidate of candidates) {
      if (!candidate?.value) continue;
      const request: { path: string; headers: Record<string, string>; body: string } =
        candidate.kind === "token"
          ? {
              path: "/api/auth/verify",
              headers: { "content-type": "application/json" },
              body: JSON.stringify({ tk: candidate.value }),
            }
          : {
              path: "/api/auth/verifyByApiKey",
              headers: { "content-type": "application/json", "x-api-key": candidate.value },
              body: "{}",
            };
      const response = await fetch(`${this.base}${request.path}`, {
        method: "POST",
        headers: request.headers,
        body: request.body,
      });
      if (!response.ok) continue;
      const body = (await response.json()) as {
        success?: boolean;
        data?: { id?: string; loginCode?: string; domainId?: string | number | null };
      };
      const owner = body.data?.domainId;
      if (
        body.success === true &&
        body.data?.loginCode &&
        owner !== null &&
        owner !== undefined &&
        String(owner) === this.domain.domainId
      ) {
        return {
          id: String(body.data.id ?? ""),
          loginCode: String(body.data.loginCode),
          credential: candidate,
        };
      }
    }
    return null;
  }

  async workflow(id: string, credential: PlatformCredential): Promise<WorkflowDefinition> {
    const workflow = (await this.post(
      "/workflow/query",
      { id, status: "ACTIVE", purpose: "execution" },
      credential,
    )) as WorkflowDefinition | null;
    if (!workflow) throw new Error(`Active version not found for workflow: ${id}`);
    return workflow;
  }

  /** The existing assertion covers the exact request and the frozen instance and step. */
  private caseHeaders(
    actionId: string,
    parameters: string,
    execution: WorkflowStepExecution,
    target: RunRecord["actsOn"][number] | null,
  ): Record<string, string> {
    const key = this.config.ONTOMATO_CASE_SIGNING_KEY;
    if (!key) throw new Error("ONTOMATO_CASE_SIGNING_KEY is required to execute a workflow step");
    const targetBinding = Buffer.from(
      JSON.stringify([target?.targetClass ?? null, target?.targetId ?? null]),
    ).toString("base64url");
    const proof = [
      execution.runId,
      execution.workflowId,
      execution.version,
      execution.stepNo,
      Date.now() + 60_000,
      ...(execution.nodeId && execution.workItemId
        ? [execution.nodeId, execution.workItemId]
        : []),
      targetBinding,
    ].join(":");
    const payload = [proof, this.domain.domainId, execution.actor, actionId, parameters].join("\n");
    const signature = crypto.createHmac("sha256", key).update(payload).digest("base64url");
    return {
      "X-Ontomato-Case-Run": proof,
      "X-Ontomato-Case-Signature": signature,
    };
  }

  /** A two-key capability must have distinct approving principals before its business call. */
  async requireApproval(ref: string, run: RunRecord, step: StepRecord, credential?: PlatformCredential): Promise<boolean> {
    if (step.decision?.verdict === "reject" && credential && run.templateRef.startsWith("workflow:")) {
      const workflow = await this.workflow(run.templateRef.slice("workflow:".length), credential);
      if (workflow.steps?.find(item => `s${item.stepNo}` === step.stepRef)?.actionType === "execute") return false;
    }
    const capability = await this.describe(ref, undefined, credential);
    if (capability.approvalMode !== "twoKeys") return true;
    const reviewers = new Set(run.steps.filter(candidate => candidate.ordinal <= step.ordinal
      && candidate.decider === "human" && (candidate.id === step.id || candidate.status === "done")
      && candidate.decision?.verdict === "approve")
      .map(candidate => candidate.decision!.decider.trim().toLocaleLowerCase()));
    if (reviewers.size < 2) throw new Error("This Action requires two distinct human approvers before execution");
    return true;
  }

  async execute(
    ref: string,
    input: Record<string, unknown>,
    as: string,
    execution?: WorkflowStepExecution,
    credential?: PlatformCredential,
  ): Promise<unknown> {
    if (!credential) {
      throw new Error(`No platform credential available for principal ${as}`);
    }
    const id = this.actionId(ref);
    const workflow = execution
      ? await this.workflow(execution.workflowId, credential)
      : undefined;
    if (execution && workflow?.version !== execution.version) {
      throw new Error("The workflow run version is no longer active");
    }
    const described = await this.describe(ref, workflow, credential);
    const accepted = described.parameterNames ? new Set(described.parameterNames) : null;
    const actionInput = accepted
      ? Object.fromEntries(Object.entries(input ?? {}).filter(([name]) => accepted.has(name)))
      : (input ?? {});
    const contract = workflow?.executionActions?.[id]?.target;
    let target: RunRecord["actsOn"][number] | null = null;
    if (execution && contract) {
      const supplied = actionInput[contract.keyParameter];
      const matches = execution.targets.filter(
        (candidate) =>
          candidate.targetClass === contract.className &&
          (supplied === undefined || supplied === candidate.targetId),
      );
      if (matches.length !== 1) {
        throw new Error("The action target does not match the workflow instance");
      }
      target = matches[0]!;
      actionInput[contract.keyParameter] = target.targetId;
    }
    const parameters = JSON.stringify(actionInput);
    const form = new FormData();
    form.append("id", id);
    form.append("param", parameters);
    // Use the authenticated service route so long Actions do not inherit the public gateway idle timeout.
    const actionBase = this.config.DATA_QUERY_BASE_URL?.replace(/\/+$/, "") ?? `${this.base}/api/data-query`;
    const response = await fetch(`${actionBase}/action/execute`, {
      method: "POST",
      headers: {
        ...credentialHeaders(credential),
        "Accept-Language": this.requestLanguage,
        ...(execution ? this.caseHeaders(id, parameters, execution, target) : {}),
      },
      body: form,
      dispatcher: actionDispatcher,
    } as RequestInit);
    const text = await response.text();
    let body: { success?: boolean; message?: string; data?: { result?: unknown; error?: string } };
    try {
      body = JSON.parse(text);
    } catch {
      throw new PlatformHttpError(
        response.status,
        `action/execute returned ${response.status}: ${text.slice(0, 300)}`,
      );
    }
    if (!response.ok || body.success !== true) {
      throw new PlatformHttpError(
        !response.ok ? response.status : 400,
        body.message ?? `action/execute failed (${response.status})`,
      );
    }
    if (body.data?.error) throw new Error(body.data.error);
    const result = body.data?.result;
    if (typeof result === "string") {
      try {
        return JSON.parse(result);
      } catch {
        return result;
      }
    }
    return result ?? null;
  }
}

function agentPendingQuestion(pendingQuestions: unknown[] | undefined): AgentTaskQuestion | null {
  if (!pendingQuestions?.length) return null;
  const question = pendingQuestions[0] !== null && typeof pendingQuestions[0] === "object"
    ? pendingQuestions[0] as Record<string, unknown>
    : {};
  return {
    ...(typeof question.requestId === "string" ? { requestId: question.requestId } : {}),
    message: typeof question.message === "string" && question.message.trim()
      ? question.message
      : "Agent requested human input",
    ...(typeof question.defaultAssumption === "string"
      ? { defaultAssumption: question.defaultAssumption }
      : {}),
    ...(Array.isArray(question.options) ? { options: question.options } : {}),
  };
}

type AgentTaskSessionSnapshot = {
  messages?: AgentTaskMessageRecord[];
  pendingQuestions?: unknown[];
  latestRun?: {
    run?: {
      id?: string;
      status?: string;
      errorMessage?: string | null;
    };
    messages?: AgentTaskMessageRecord[];
  } | null;
};

type AgentTaskMessageRecord = {
  message?: {
    role?: string;
    kind?: string;
    replyTo?: string;
    content?: unknown;
    timestamp?: number;
  };
};

function isAgentAnswer(record: AgentTaskMessageRecord, questionRequestId: string): boolean {
  return record.message?.role === "notification"
    && record.message.kind === "agent-answer"
    && record.message.replyTo === questionRequestId;
}

function messageTimestamp(record: AgentTaskMessageRecord): number | null {
  return typeof record.message?.timestamp === "number" ? record.message.timestamp : null;
}

function messageContent(content: unknown): string {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .map((part) =>
      part && typeof part === "object" && "text" in part
        ? String((part as { text?: unknown }).text ?? "")
        : "",
    )
    .join("\n");
}

function parseAssignmentProposal(text: string): Record<string, unknown> {
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/i)?.[1]?.trim();
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  const candidate = fenced ?? (start >= 0 && end > start ? text.slice(start, end + 1) : "");
  if (!candidate) throw new Error("Assignment Agent did not return JSON");
  let parsed: unknown;
  try {
    parsed = JSON.parse(candidate);
  } catch {
    throw new Error("Assignment Agent returned invalid JSON");
  }
  if (parsed === null || Array.isArray(parsed) || typeof parsed !== "object") {
    throw new Error("Assignment Agent proposal must be a JSON object");
  }
  return parsed as Record<string, unknown>;
}

function parseAgentJson(text: string): unknown {
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/i)?.[1]?.trim();
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  const candidate = fenced ?? (start >= 0 && end > start ? text.slice(start, end + 1) : text);
  try {
    return JSON.parse(candidate);
  } catch {
    throw new Error("Agent task did not return valid JSON");
  }
}

function stableUuid(seed: string): string {
  const bytes = crypto.createHash("sha256").update(seed).digest().subarray(0, 16);
  bytes[6] = (bytes[6]! & 0x0f) | 0x50;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = bytes.toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
