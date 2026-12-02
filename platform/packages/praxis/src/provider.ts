import crypto from "node:crypto";
import type { Config, DomainConfig } from "./config.js";
import type {
  CapabilityDescription,
  DomainSubject,
  GrantRow,
  RuleActorContext,
  StepActorPolicy,
  WorkflowDefinition,
  WorkflowStepExecution,
  WorkflowActionDefinition,
  RunRecord,
} from "./types.js";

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
      question: {
        requestId?: string;
        message: string;
        defaultAssumption?: string;
        options?: unknown[];
      };
    };

export type ActorCredentialKind = "token" | "apiKey";

/**
 * The only coupling between Ontopraxis and Ontomato.
 *
 * Reads go through the platform's semantic API (workflow definitions, action metadata),
 * writes go through /action/execute. Ontopraxis never opens a business-database connection.
 */
export class OntomatoProvider {
  private readonly tokens = new Map<string, string>();
  private readonly credentials: Record<string, { loginCode: string; password: string }>;
  private publicKeyPem: string | null = null;

  constructor(
    private readonly config: Config,
    private readonly domain: DomainConfig,
  ) {
    this.credentials = parseCredentials(domain.principalCredentials);
  }

  private get base(): string {
    return this.config.ONTOMATO_BASE_URL.replace(/\/+$/, "");
  }

  private async getPublicKey(): Promise<string> {
    if (this.config.ONTOMATO_AUTH_PUBLIC_KEY) {
      return toPublicKeyPem(this.config.ONTOMATO_AUTH_PUBLIC_KEY);
    }
    if (this.publicKeyPem) return this.publicKeyPem;
    const response = await fetch(`${this.base}/api/auth/publicKey`);
    const body = (await response.json()) as {
      success?: boolean;
      message?: string;
      data?: { publicKey?: string };
    };
    const rawKey = typeof body.data?.publicKey === "string" ? body.data.publicKey.trim() : "";
    if (!response.ok || body.success !== true || !rawKey) {
      throw new Error(
        `Ontomato public key fetch failed (${response.status}): ${body.message ?? "missing publicKey"}`,
      );
    }
    this.publicKeyPem = toPublicKeyPem(rawKey);
    return this.publicKeyPem;
  }

  private encrypt(plain: string, keyPem: string): string {
    return crypto
      .publicEncrypt(
        { key: keyPem, padding: crypto.constants.RSA_PKCS1_PADDING },
        Buffer.from(plain, "utf8"),
      )
      .toString("base64");
  }

  private async login(as?: string): Promise<string> {
    const principal = as ?? this.config.ONTOPRAXIS_SYSTEM_PRINCIPAL;
    const cached = this.tokens.get(principal);
    if (cached) return cached;

    // Reads run as the service account itself. Step executors do not: a step must carry its
    // own credential, otherwise "以谁的身份执行" silently collapses into the service account.
    const isService = as === undefined || principal === this.config.ONTOPRAXIS_SYSTEM_PRINCIPAL;
    const own = this.credentials[principal];
    if (!isService && !own && this.domain.executorFallback === "deny") {
      throw new Error(
        `No credential configured for principal ${principal}; set ONTOMATO_PRINCIPAL_CREDENTIALS ` +
          `or opt into ONTOMATO_EXECUTOR_FALLBACK=service`,
      );
    }
    const loginCode = own?.loginCode ?? this.domain.loginCode;
    const password = own?.password ?? this.domain.password;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const publicKeyPem = await this.getPublicKey();
      const response = await fetch(`${this.base}/api/auth/doLogin`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          loginCode: this.encrypt(loginCode, publicKeyPem),
          password: this.encrypt(password, publicKeyPem),
          domainId: this.domain.domainId,
        }),
      });
      const body = (await response.json()) as {
        success?: boolean;
        message?: string;
        data?: { tk?: string; requiresDomainSelection?: boolean } | string;
      };
      if (
        body.success === false &&
        body.data === "AUTH_KEY_EXPIRED" &&
        attempt === 0 &&
        !this.config.ONTOMATO_AUTH_PUBLIC_KEY
      ) {
        this.publicKeyPem = null;
        continue;
      }
      const token = typeof body.data === "object" && body.data !== null ? body.data.tk : undefined;
      if (!response.ok || body.success !== true || !token) {
        throw new Error(
          `Ontomato login failed for ${principal} (${response.status}): ${body.message ?? "no token"}`,
        );
      }
      this.tokens.set(principal, token);
      return token;
    }
    throw new Error(`Ontomato login failed for ${principal} after refreshing public key`);
  }

  /** The principal a call runs as: the explicit one, else the deployment's service account. */
  private principalOf(as?: string): string {
    return as ?? this.config.ONTOPRAXIS_SYSTEM_PRINCIPAL;
  }

  /**
   * Resolve the subject that evaluates a rule or Agent policy.
   *
   * <p>A configured principal may be a login code or a platform user id. The credential map is keyed
   * by login code, so a user id is resolved through the domain directory first.</p>
   */
  private async policyExecutionPrincipal(policy: StepActorPolicy): Promise<string | undefined> {
    const configured = policy.executionPrincipalId?.trim();
    if (!configured) return undefined;
    if (configured === this.config.ONTOPRAXIS_SYSTEM_PRINCIPAL || this.credentials[configured]) {
      return configured;
    }
    const subject = (await this.subjects()).find(
      (candidate) =>
        candidate.id === configured ||
        candidate.loginCode.toLowerCase() === configured.toLowerCase(),
    );
    if (!subject) {
      throw new Error(`Policy execution principal ${configured} is not a domain subject`);
    }
    return subject.loginCode;
  }

  /**
   * Drop a cached token.
   *
   * <p>A token is cached for the life of the process, but the platform can restart under it — its sessions die while
   * this map still holds the old value, and every later call answers 401. Keeping the cache without this invalidation
   * turns one platform restart into a permanent outage.</p>
   */
  private invalidate(principal: string): void {
    this.tokens.delete(principal);
  }

  private async post(path: string, body: unknown, as?: string): Promise<unknown> {
    const principal = this.principalOf(as);
    const send = async (token: string) =>
      fetch(`${this.base}/api/data-query${path}`, {
        method: "POST",
        headers: { "content-type": "application/json", tk: token, "Accept-Language": "zh-CN" },
        body: JSON.stringify(body ?? {}),
      });
    let response = await send(await this.login(as));
    if (response.status === 401) {
      // The cached token is gone: log in again, once. A second 401 is a real refusal, not a stale session.
      this.invalidate(principal);
      response = await send(await this.login(as));
    }
    const text = await response.text();
    let parsed: { success?: boolean; message?: string; data?: unknown };
    try {
      parsed = JSON.parse(text);
    } catch {
      throw new Error(`${path} returned ${response.status}: ${text.slice(0, 300)}`);
    }
    if (!response.ok || parsed.success === false) {
      throw new Error(`${path} failed (${response.status}): ${parsed.message ?? text.slice(0, 300)}`);
    }
    return parsed.data !== undefined ? parsed.data : parsed;
  }

  async describe(ref: string, workflow?: WorkflowDefinition): Promise<CapabilityDescription> {
    const actionId = this.actionId(ref);
    const action = workflow
      ? workflow.executionActions?.[actionId]
      : (await this.post("/action/queryById", { id: actionId, purpose: "execute" })) as WorkflowActionDefinition | null;
    if (!action) throw new Error(`Action not found: ${actionId}`);
    return {
      ref,
      approvalMode: action.approvalMode === "auto" || action.approvalMode === "twoKeys" || action.approvalMode === "human"
        ? action.approvalMode
        : this.config.ONTOMATO_ACTION_DEFAULT_APPROVAL,
      deterministic: true,
      compiledHash: action.codeHash,
      parameterNames: action.function?.parameters?.map(parameter => parameter.name)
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
   * This is the platform's governance data, not a business query: it is read through the workflow
   * API as the service account, since resolving a candidate set is not itself an act. The
   * open-source edition answers with an empty list by design, and that answer is what makes the
   * single-subject branch of assignment reachable.
   */
  async subjects(): Promise<DomainSubject[]> {
    const data = (await this.post("/workflow/subjects", {})) as
      | Array<Partial<DomainSubject>>
      | null;
    if (!Array.isArray(data)) return [];
    return data
      .filter((item) => typeof item?.loginCode === "string" || typeof item?.id === "string")
      .map((item) => ({
        id: String(item.id ?? item.loginCode ?? ""),
        loginCode: String(item.loginCode ?? item.id ?? ""),
        displayName: String(item.displayName ?? item.loginCode ?? item.id ?? ""),
        roleIds: Array.isArray(item.roleIds) ? item.roleIds.map((id) => String(id)) : [],
      }));
  }

  /**
   * The published grants of this domain.
   *
   * Only the role-id-to-role-code mapping is used: a workflow step names a role by code, while a
   * subject carries role ids, and something has to translate between the two vocabularies. Grants
   * are the only published place that mapping exists.
   */
  async grants(): Promise<GrantRow[]> {
    const data = (await this.post("/workflow/grants", {})) as Array<Partial<GrantRow>> | null;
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
   * May `from` assign work to `to`?
   *
   * <p>The rule lives in the platform's organization model, so the execution plane asks instead of re-deriving it: a
   * copy here would disagree with the platform the first time a department is moved.</p>
   */
  async canAssign(from: string, to: string): Promise<{ allowed: boolean; reason: string | null }> {
    const data = (await this.post("/workflow/can-assign", { from, to })) as
      | { allowed?: boolean; reason?: string | null }
      | null;
    return { allowed: data?.allowed === true, reason: data?.reason ?? null };
  }

  /**
   * Whether this subject may override an existing pin.
   *
   * Ordinary role membership is not enough. The explicit administrator path is a management role
   * in the platform's own access model, read here rather than copied into Praxis configuration.
   */
  async canReassign(principal: string): Promise<{ allowed: boolean; reason: string | null }> {
    let subjects: Awaited<ReturnType<OntomatoProvider["subjects"]>>;
    let roles: Array<{ roleId?: string; managementRole?: boolean }> | null;
    try {
      [subjects, roles] = await Promise.all([
        this.subjects(),
        this.post("/workflow/platform-access", {}) as Promise<
          Array<{ roleId?: string; managementRole?: boolean }> | null
        >,
      ]);
    } catch {
      return { allowed: false, reason: "Reassignment authority could not be verified" };
    }
    const subject = subjects.find(
      (candidate) => candidate.id === principal || candidate.loginCode === principal,
    );
    if (!subject) return { allowed: false, reason: "The assigner is not a domain subject" };
    const roleIds = new Set(subject.roleIds);
    const management = (roles ?? []).some(
      (role) => role.managementRole === true && role.roleId != null && roleIds.has(role.roleId),
    );
    return management
      ? { allowed: true, reason: null }
      : { allowed: false, reason: "The assigner does not hold a management role" };
  }

  /**
   * Evaluate a deterministic MetricView rule and return a concrete eligible actor.
   *
   * The MetricView chooses a value; this method still resolves that value against the step's
   * published candidate set, so a stale or malformed rule cannot assign an ineligible subject.
   */
  async resolveRuleActor(
    policy: StepActorPolicy,
    assignee: string | null,
    context: RuleActorContext,
  ): Promise<{ principal: string; reason: string }> {
    if (policy.mode !== "rule" || !policy.metricViewId || !policy.metricRevision) {
      throw new Error("Rule actorPolicy is incomplete");
    }
    const parameters = await this.ruleParameters(policy, context);
    const body: Record<string, unknown> = {
      id: policy.metricViewId,
      revision: policy.metricRevision,
    };
    if (Object.keys(parameters).length > 0) {
      body.parameters = parameters;
    }
    const executionPrincipal = await this.policyExecutionPrincipal(policy);
    const output = (await this.post(
      "/ontology/query/metrics/execute",
      body,
      executionPrincipal,
    )) as {
      rows?: Array<Record<string, unknown>>;
    } | null;
    const field = policy.principalField ?? "principal";
    const rawProposed = output?.rows?.[0]?.[field];
    if (rawProposed == null || String(rawProposed).trim() === "") {
      throw new Error(`Rule MetricView returned no ${field}`);
    }
    const proposed = policy.valueMap?.[String(rawProposed)] ?? String(rawProposed);
    const candidates = await this.actorCandidates(assignee);
    const match = candidates.find(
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
        await this.policyExecutionPrincipal(policy),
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
    as?: string,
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
      as,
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

  async actorCandidates(assignee: string | null): Promise<DomainSubject[]> {
    const subjects = await this.subjects();
    if (!assignee || assignee === "role:any") return subjects;
    if (assignee.startsWith("principal:")) {
      const expected = assignee.slice("principal:".length);
      return subjects.filter(
        (subject) =>
          subject.id === expected ||
          subject.loginCode.toLowerCase() === expected.toLowerCase(),
      );
    }
    if (!assignee.startsWith("role:")) {
      return subjects.filter(
        (subject) =>
          subject.id === assignee || subject.loginCode.toLowerCase() === assignee.toLowerCase(),
      );
    }
    const roleCode = assignee.slice("role:".length).toUpperCase();
    const roleIds = new Set(
      (await this.grants())
        .filter((grant) => grant.roleCode?.toUpperCase() === roleCode && grant.roleId)
        .map((grant) => String(grant.roleId)),
    );
    return subjects.filter((subject) => subject.roleIds.some((id) => roleIds.has(id)));
  }

  /**
   * Perform one Agent WorkItem through the same assistant session API people
   * use. The Agent owns tool selection and business execution; Praxis only
   * freezes the task context and records its final output.
   */
  async runAgentTask(input: AgentTaskRunInput): Promise<AgentTaskRunResult> {
    const token = await this.login(this.principalOf(input.executeAs));
    const headers = {
      tk: token,
      "content-type": "application/json",
      "accept-language": "zh-CN",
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
      if (snapshot.run?.status !== "stopped") continue;
      if (snapshot.run.errorMessage) throw new Error(snapshot.run.errorMessage);
      if ((snapshot.pendingQuestions ?? []).length > 0) {
        const raw = snapshot.pendingQuestions![0];
        const question = raw !== null && typeof raw === "object"
          ? raw as Record<string, unknown>
          : {};
        return {
          status: "waiting_input",
          sessionId,
          agentRunId,
          question: {
            ...(typeof question.requestId === "string"
              ? { requestId: question.requestId }
              : {}),
            message: String(question.message ?? "Agent requested human input"),
            ...(typeof question.defaultAssumption === "string"
              ? { defaultAssumption: question.defaultAssumption }
              : {}),
            ...(Array.isArray(question.options) ? { options: question.options } : {}),
          },
        };
      }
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

  async resumeAgentTask(input: AgentTaskResumeInput): Promise<AgentTaskRunResult> {
    const token = await this.login(this.principalOf(input.executeAs));
    const headers = {
      tk: token,
      "content-type": "application/json",
      "accept-language": "zh-CN",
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
      if (snapshot.run?.status !== "stopped") continue;
      if (snapshot.run.errorMessage) throw new Error(snapshot.run.errorMessage);
      if ((snapshot.pendingQuestions ?? []).length > 0) {
        const raw = snapshot.pendingQuestions![0];
        const question = raw !== null && typeof raw === "object"
          ? raw as Record<string, unknown>
          : {};
        return {
          status: "waiting_input",
          sessionId: input.sessionId,
          agentRunId,
          question: {
            ...(typeof question.requestId === "string"
              ? { requestId: question.requestId }
              : {}),
            message: String(question.message ?? "Agent requested human input"),
            ...(typeof question.defaultAssumption === "string"
              ? { defaultAssumption: question.defaultAssumption }
              : {}),
            ...(Array.isArray(question.options) ? { options: question.options } : {}),
          },
        };
      }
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

  async resolveAgentActor(
    policy: StepActorPolicy,
    context: {
      runId: string;
      stepId: string;
      stepRef: string;
      requester: string;
      roleCode: string | null;
      candidates: DomainSubject[];
      businessRef?: { className: string; targetId: string } | null;
    },
  ): Promise<{ principal: string; reason: string; evidence: unknown[] }> {
    if (policy.mode !== "agent" || !policy.agentId) {
      throw new Error("Agent actorPolicy is incomplete");
    }
    const token = await this.login(await this.policyExecutionPrincipal(policy));
    const headers = {
      tk: token,
      "content-type": "application/json",
      "accept-language": "zh-CN",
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
    const runId =
      runBody.delivery?.runId ?? runBody.snapshot?.run?.id;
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
      if (snapshot.run?.status !== "stopped") continue;
      if (snapshot.run.errorMessage) throw new Error(snapshot.run.errorMessage);
      if ((snapshot.pendingQuestions ?? []).length > 0) {
        throw new Error("Assignment Agent requested human input");
      }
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
      throw new Error(`${operation} returned ${response.status}: ${text.slice(0, 300)}`);
    }
    if (!response.ok) {
      throw new Error(
        body.error?.message ?? body.message ?? `${operation} failed (${response.status})`,
      );
    }
    return body;
  }

  /**
   * Resolve a caller's identity from the token it presents.
   *
   * <p>This is the whole of route one: the execution plane does not keep its own account table, it asks the platform
   * who holds the token. A token that the platform no longer accepts answers nothing, which is the point — revocation is
   * the platform's, not a copy here.</p>
   */
  async whoami(
    token: string,
  ): Promise<{
    id: string;
    loginCode: string;
    credentialKind: ActorCredentialKind;
  } | null> {
    if (!token) return null;
    // Two credential kinds reach this: an interactive token (a person acting now) and an internal API key (a service
    // acting for a person, e.g. the trigger engine). Both are the platform's, so both are verified by it rather than
    // trusted here; the second is only tried after the first refuses.
    const credentials: Array<{
      path: string;
      kind: ActorCredentialKind;
      headers: Record<string, string>;
      body: string;
    }> = [
      {
        path: "/api/auth/verify",
        kind: "token",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ tk: token }),
      },
      {
        path: "/api/auth/verifyByApiKey",
        kind: "apiKey",
        headers: { "content-type": "application/json", "x-api-key": token },
        body: "{}",
      },
    ];
    for (const credential of credentials) {
      const response = await fetch(`${this.base}${credential.path}`, {
        method: "POST",
        headers: credential.headers,
        body: credential.body,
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
          credentialKind: credential.kind,
        };
      }
    }
    return null;
  }

  async workflow(id: string): Promise<WorkflowDefinition> {
    const workflow = (await this.post("/workflow/query", { id, status: "ACTIVE", purpose: "execution" })) as WorkflowDefinition | null;
    if (!workflow) throw new Error(`Active version not found for workflow: ${id}`);
    return workflow;
  }

  /** The existing assertion covers the exact request and the frozen instance and step. */
  private caseHeaders(
    actionId: string, parameters: string, execution: WorkflowStepExecution, target: RunRecord["actsOn"][number] | null,
  ): Record<string, string> {
    const key = this.config.ONTOMATO_CASE_SIGNING_KEY;
    if (!key) throw new Error("ONTOMATO_CASE_SIGNING_KEY is required to execute a workflow step");
    const targetBinding = Buffer.from(JSON.stringify([
      target?.targetClass ?? null,
      target?.targetId ?? null,
    ])).toString("base64url");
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
    const payload = [proof, this.config.ONTOMATO_DOMAIN_ID, execution.actor, actionId, parameters].join("\n");
    const signature = crypto.createHmac("sha256", key).update(payload).digest("base64url");
    return {
      "X-Ontomato-Case-Run": proof,
      "X-Ontomato-Case-Signature": signature,
    };
  }

  async execute(
    ref: string,
    input: Record<string, unknown>,
    as: string,
    execution?: WorkflowStepExecution,
    executionToken?: string,
    executionCredentialKind: ActorCredentialKind = "token",
  ): Promise<unknown> {
    const id = this.actionId(ref);
    const workflow = execution ? await this.workflow(execution.workflowId) : undefined;
    if (execution && workflow?.version !== execution.version)
      throw new Error("The workflow run version is no longer active");
    const described = await this.describe(ref, workflow);
    const accepted = described.parameterNames ? new Set(described.parameterNames) : null;
    const actionInput = accepted
      ? Object.fromEntries(Object.entries(input ?? {}).filter(([name]) => accepted.has(name)))
      : (input ?? {});
    const contract = workflow?.executionActions?.[id]?.target;
    let target: RunRecord["actsOn"][number] | null = null;
    if (execution && contract) {
      const supplied = actionInput[contract.keyParameter];
      const matches = execution.targets.filter(candidate => candidate.targetClass === contract.className
        && (supplied === undefined || supplied === candidate.targetId));
      if (matches.length !== 1) throw new Error("The action target does not match the workflow instance");
      target = matches[0]!;
      actionInput[contract.keyParameter] = target.targetId;
    }
    const parameters = JSON.stringify(actionInput);
    const principal = this.principalOf(as);
    // A fresh FormData per attempt: a body cannot be sent twice.
    const send = async (
      token: string,
      kind: ActorCredentialKind = "token",
    ) => {
      const form = new FormData();
      form.append("id", id);
      form.append("param", parameters);
      return fetch(`${this.base}/api/data-query/action/execute`, {
        method: "POST",
        headers: {
          ...(kind === "apiKey" ? { "x-api-key": token } : { tk: token }),
          "Accept-Language": "zh-CN",
          ...(execution ? this.caseHeaders(id, parameters, execution, target) : {}),
        },
        body: form,
      });
    };
    // A caller-supplied token is the platform's current user: never replace it with the service account.
    let response = executionToken
      ? await send(executionToken, executionCredentialKind)
      : await send(await this.login(as), "token");
    if (response.status === 401 && !executionToken) {
      // The platform restarted under a cached token; a real refusal would still be 401 after this second attempt.
      this.invalidate(principal);
      response = await send(await this.login(as));
    }
    const text = await response.text();
    let body: { success?: boolean; message?: string; data?: { result?: unknown; error?: string } };
    try {
      body = JSON.parse(text);
    } catch {
      throw new Error(`action/execute returned ${response.status}: ${text.slice(0, 300)}`);
    }
    if (!response.ok || body.success !== true) {
      throw new Error(body.message ?? `action/execute failed (${response.status})`);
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
  const candidate = fenced ?? text;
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

function toPublicKeyPem(key: string): string {
  const trimmed = key.trim();
  return trimmed.includes("BEGIN PUBLIC KEY")
    ? trimmed
    : `-----BEGIN PUBLIC KEY-----\n${trimmed}\n-----END PUBLIC KEY-----`;
}

/** Credentials are a JSON object keyed by principal; a missing map means no per-step identity. */
function parseCredentials(raw: string | undefined): Record<string, { loginCode: string; password: string }> {
  if (!raw) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new Error("ONTOMATO_PRINCIPAL_CREDENTIALS must be a JSON object");
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("ONTOMATO_PRINCIPAL_CREDENTIALS must be a JSON object");
  }
  const result: Record<string, { loginCode: string; password: string }> = {};
  for (const [principal, value] of Object.entries(parsed as Record<string, unknown>)) {
    const entry = value as { loginCode?: unknown; password?: unknown };
    if (typeof entry?.loginCode !== "string" || typeof entry?.password !== "string") {
      throw new Error(`ONTOMATO_PRINCIPAL_CREDENTIALS.${principal} needs loginCode and password`);
    }
    result[principal] = { loginCode: entry.loginCode, password: entry.password };
  }
  return result;
}
