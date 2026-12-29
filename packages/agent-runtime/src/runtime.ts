import { Semaphore } from "./semaphore";
import { AgentChannel, type AgentProvider } from "./channel";
import { presentationWaitingMessage, startupQueueMessage, processLanguageInstruction, runFailureMessage } from "./process-language";
import { agentChannelCommandSchema, type AgentDeliveredFile, type AgentRunContext } from "@ontomato/contracts/agent-channel";
import type { RuntimePresentationCallback } from "@ontomato/contracts/agent-presentation";
import { Workspaces, workspaceDirectory } from "./workspaces";
import type { RuntimeSessionHistory, SessionHistoryQuery } from "@ontomato/contracts/session-history";
import { ServiceLogStore, withServiceLogContext, getServiceLogContext, updateServiceLogContext } from "@ontomato/service-logging";
import { runtimeLogging, runtimeLogger, runtimeDiagnostic } from "./logging";
import { ArtifactFiles } from "./files";
import type { BusinessCallbackDispatcher } from "./business-callback";
import type { RuntimeBusinessCallbacks } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { SessionEngines, type SessionEngineSandboxFactory } from "./session-engines";
import { defaultEngineId, type HarnessRegistry } from "./adapters/registry";
import type { HarnessPlugin, HarnessSession } from "./adapters/contract";
import { EnginePluginManager, type EngineStartupSnapshot } from "./engine-plugins/manager";
import { RunPerformance } from "./run-performance";
import { EngineTurn, toolDisplay, type TurnEvent } from "./engine-turn";
import { mkdir, chmod, readFile, rm } from "node:fs/promises";
import { CodeExecutor } from "./code";
import { removeWorkerFiles, type WorkerPolicy } from "./worker";
import { randomUUID } from "node:crypto";
import { bindPlatformTools, declarePlatformTools } from "./platform-tools";
import path from "node:path";
import {
  runtimeStartRunRequestSchema,
  type RuntimeStartRunRequest,
  type RuntimeRunSnapshot,
  type RuntimeSessionSnapshot,
  type RuntimeRun,
} from "@ontomato/contracts/agent-runtime";
import {
  runtimeAssistantStreamEventSchema,
  runtimeSettledMessageSchema,
  type RuntimeMessage,
  type RuntimeRunInput,
  type RuntimeToolResultMessage,
} from "@ontomato/contracts/agent-runtime-messages";
import { runtimeRunDetailSchema } from "@ontomato/contracts/agent-runtime-details";
import type {
  RuntimeAgentEvent,
  RuntimeEventEnvelope,
  RuntimeSessionRunFrame,
  RuntimeStreamFrame,
  RuntimeToolResult,
} from "@ontomato/contracts/agent-runtime-events";
import type { RuntimeJsonObject, RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import { RuntimeStore, digest, canonical, type Scope } from "./store";
import { sanitizeJsonb } from "./jsonb";
import {
  domainSkillDirectory,
  preloadedSkillDocument,
  SkillRegistry,
  type RuntimeHost,
  type InstalledSkill,
} from "./skills";
import { RUNTIME_DOMAIN_TABLES } from "./domain-data";
import type { ResolvedChatModel } from "./model";
import type { ModelGatewayClient } from "./gateway-client";
import { RuntimeError, safeMessage } from "./errors";
import { sessionSandboxDirectory } from "./sandbox";
import { connectMcp } from "./tools";
import { RuntimeMcpServices } from "./mcp";
import { RuntimeModelSettings } from "./model-settings";
import { modelKeySealKey } from "@ontomato/contracts/model-key-seal";
import { stageSessionFile } from "./session-file";
import { assertUserAttachments, attachmentModelMessage, readUserAttachment, writeUserAttachment } from "./user-attachments";
import type { UserAttachment } from "@ontomato/contracts/user-attachments";
import {
  DEFAULT_DEPLOYMENT_EGRESS_POLICY,
  type DeploymentEgressPolicy,
} from "@ontomato/contracts/sandbox-egress";
import {
  EgressApprovalCoordinator,
  EgressCertificateAuthority,
  RuntimeEgressStore,
  SandboxEgressProxy,
  type EgressRequestContext,
  type SandboxEgressProxyOptions,
} from "./egress";

type Subscriber = (frame: RuntimeStreamFrame) => void;
type SessionRunSubscriber = (frame: RuntimeSessionRunFrame) => void;
interface Active {
  scope: Scope;
  run: RuntimeRun;
  initiatorUserId: string | null;
  controller: AbortController;
  done: Promise<void>;
  frames: RuntimeEventEnvelope[];
  lostThrough: number;
  streamId: string;
  nextSeq: number;
  pending: Map<string, RuntimeMessage>;
  messageIds: Map<string, string>;
  turnMessage?: RuntimeMessage;
  turnToolResults: RuntimeToolResultMessage[];
  toolResults: Map<string, RuntimeToolResult>;
  sentInputs: Map<string, { message: RuntimeMessage; context: string | null }>;
  engine?: HarnessSession;
  inputPump?: Promise<void>;
  inputPending: boolean;
  readonly steering: AbortController;
  inputError?: Error;
  skillCommands: Set<Promise<unknown>>;
  businessCallbacks: RuntimeBusinessCallbacks | undefined;
  turnIndex: number;
  subscribers: Set<Subscriber>;
  workspace?: string;
  /** Whether the run's model sees images; set with the workspace once the engine is open. */
  vision?: boolean;
  outputBaseline: Map<string, string>;
  toolCalls: number;
  toolShapes: Map<string, number>;
  // Arguments of the tool calls in progress: the end event does not carry them.
  toolArgs: Map<string, unknown>;
  sealed: boolean;
  /** The runtime ending this run's engine work after cancellation; the run settles only once it has. */
  cancelling?: Promise<void>;
  /** The input that carried the history handover to the engine, until the engine confirms it in the model context. */
  handoffInput?: string;
}
/** Aborts a run on its own behalf with the stop reason and notice message to record. */
class RunStop extends Error {
  constructor(message: string, readonly stopReason: "aborted" | "error" = "aborted") {
    super(message);
  }
}
const stopReason = (signal: AbortSignal): "aborted" | "error" =>
  signal.reason instanceof RunStop ? signal.reason.stopReason : "aborted";
const stopMessage = (signal: AbortSignal) =>
  signal.reason instanceof RunStop ? signal.reason.message : "Run cancelled";

const DELEGATED_TASK_PROMPT = `Delegated task

Another agent started you to carry out a task for it. Your final reply in this run is the result that agent reads verbatim; the user does not see it directly. Write it for that agent:
- the result itself, with the key figures or conclusions;
- what it rests on: the assumptions and choices you made, and why;
- what to keep in mind when using it, such as what a figure covers and what it leaves out;
- what each file you leave in outputs/ contains. Those files are delivered with that result.
To ask the agent that started you something, use the agent tool with needsInput.`;
/** Digits and whitespace are noise for a command that only drifts a line number or an ID. */
const shape = (value: string) => value.replace(/\d+/g, "#").replace(/\s+/g, " ").trim();

export interface RuntimeOptions {
  store: RuntimeStore;
  /** Every model call goes through this gateway; its leases are the only credentials the loop holds. */
  gateway: ModelGatewayClient;
  worker?: WorkerPolicy;
  root: string;
  hosts: RuntimeHost[];
  modelRuntimeToken?: string;
  /** Dedicated inference-only bearer token for internal services (cannot manage settings, sessions, or skills). */
  modelInferenceToken?: string;
  modelSeed?: { baseUrl?: string; apiKey?: string; modelName?: string };
  eventBufferSize?: number;
  startupConcurrency?: number;
  preparationConcurrency?: number;
  executionConcurrency?: number;
  startupQueueCapacity?: number;
  agentProviders?: AgentProvider[];
  engineRegistry: HarnessRegistry;
  enginePluginStartupSnapshots?: ReadonlyMap<string, EngineStartupSnapshot>;
  enginePluginArch?: string;
  openEngineSandbox: SessionEngineSandboxFactory;
  egressPolicy?: DeploymentEgressPolicy;
  egressProxyOptions?: SandboxEgressProxyOptions;
}

function key(scope: Scope, id: string) {
  return canonical([scope.hostId, scope.domainId, id]);
}

export class AgentRuntime {
  readonly channel: AgentChannel;
  readonly startups: Semaphore;
  readonly preparations: Semaphore;
  readonly rootExecutions: Semaphore;
  readonly workspaces: Workspaces;
  readonly store: RuntimeStore;
  readonly logs: ServiceLogStore;
  readonly registry: SkillRegistry;
  readonly code: CodeExecutor;
  readonly worker: WorkerPolicy;
  readonly files: ArtifactFiles;
  readonly mcp: RuntimeMcpServices;
  readonly models: RuntimeModelSettings;
  readonly modelInferenceToken: string | null;
  readonly gateway: ModelGatewayClient;
  readonly egressCa: EgressCertificateAuthority;
  readonly egress: RuntimeEgressStore;
  readonly egressApprovals: EgressApprovalCoordinator;
  readonly egressProxy: SandboxEgressProxy;
  readonly enginePlugins: EnginePluginManager;
  private readonly egressCaBundlePath: string;
  private readonly sessionEngines: SessionEngines;
  private active = new Map<string, Active>();
  private locks = new Map<string, Promise<unknown>>();
  private waiters = new Map<string, Set<() => void>>();
  private sessionRunSubscribers = new Map<string, Set<SessionRunSubscriber>>();
  private deletingDomains = new Map<string, Promise<void>>();
  constructor(readonly options: RuntimeOptions) {
    modelKeySealKey(options.modelRuntimeToken);
    this.store = options.store;
    this.startups = new Semaphore(options.startupConcurrency ?? 10, options.startupQueueCapacity);
    this.preparations = new Semaphore(options.preparationConcurrency ?? 4, options.startupQueueCapacity);
    this.rootExecutions = new Semaphore(options.executionConcurrency ?? 10, options.startupQueueCapacity);
    this.channel = new AgentChannel(this);
    this.logs = new ServiceLogStore("agent-runtime", this.store.connectionString, this.store.schema, runtimeLogging.warn);
    this.mcp = new RuntimeMcpServices(this.store);
    this.models = new RuntimeModelSettings(this.store, options.modelRuntimeToken, options.modelSeed);
    const inferenceToken = options.modelInferenceToken?.trim();
    this.modelInferenceToken = inferenceToken ? inferenceToken : null;
    this.gateway = options.gateway;
    const deploymentEgress = options.egressPolicy ?? DEFAULT_DEPLOYMENT_EGRESS_POLICY;
    this.egressCa = new EgressCertificateAuthority();
    this.egressCaBundlePath = path.join(options.root, "egress-ca-bundle.pem");
    this.egress = new RuntimeEgressStore(this.store, deploymentEgress);
    this.egressApprovals = new EgressApprovalCoordinator(
      this.egress,
      this.channel.egressApprovalBridge(),
      deploymentEgress.approvalTimeoutSeconds,
    );
    this.egressProxy = new SandboxEgressProxy(
      this.egressCa,
      this.egress,
      this.egressApprovals,
      options.egressProxyOptions,
    );
    this.enginePlugins = new EnginePluginManager(
      options.root,
      this.store,
      options.engineRegistry,
      options.enginePluginStartupSnapshots,
      options.enginePluginArch,
    );
    this.sessionEngines = new SessionEngines(
      this.store, options.root, this.gateway, options.engineRegistry,
      options.openEngineSandbox, this.locked.bind(this), this,
      error => runtimeLogger.error("Session engine release failed", runtimeDiagnostic(error)),
      (scope, sessionId) => ({
        caBundlePath: this.egressCaBundlePath,
        bindUnixSocket: (socketPath, uid) =>
          this.egressProxy.bindUnixSocket(socketPath, uid, () => this.resolveSessionEgressContext(scope, sessionId)),
        bindLoopback: () =>
          this.egressProxy.bindLoopback(() => this.resolveSessionEgressContext(scope, sessionId)),
      }),
    );
    this.worker = {
      ...(options.worker ?? {
        development: process.env.NODE_ENV === "test",
        python: process.env.AGENT_RUNTIME_PYTHON || "python3",
      }),
      uidStatePath: path.join(options.root, "worker-next-uid"),
    };
    this.workspaces = new Workspaces(this.store, options.root, this.worker);
    this.registry = new SkillRegistry(
      this.store,
      path.join(options.root, "skills"),
    );
    this.files = new ArtifactFiles(path.join(options.root, "artifacts"));
    this.code = new CodeExecutor(
      this.store,
      this.registry,
      path.join(options.root, "executions"),
      this.worker,
      this.files,
      { proxy: this.egressProxy, caBundlePath: () => this.egressCaBundlePath },
    );
  }
  async locked<T>(
    scope: Scope,
    sessionId: string,
    fn: () => Promise<T>,
  ): Promise<T> {
    const id = key(scope, sessionId);
    const previous = this.locks.get(id) ?? Promise.resolve();
    const next = previous.catch(() => {}).then(fn);
    this.locks.set(id, next);
    try {
      return await next;
    } finally {
      if (this.locks.get(id) === next) this.locks.delete(id);
    }
  }
  async initialize() {
    runtimeLogging.initialize({ directory: process.env.AGENT_RUNTIME_LOG_DIR || path.join(this.options.root, "logs"), level: process.env.LOG_LEVEL });
    await this.store.initialize();
    await this.store.backfillToolDisplay((engine, name, args) =>
      this.options.engineRegistry.hasDescriber(engine)
        ? toolDisplay(this.options.engineRegistry.describe(engine), name, args)
        : { kind: "other" },
    );
    await this.models.initialize();
    runtimeLogging.attach(this.logs);
    if (!this.worker.development) {
      const rows = (
        await this.store.pool.query(
          `SELECT worker_uid FROM ${this.store.table("sessions")} WHERE worker_uid IS NOT NULL UNION SELECT worker_uid FROM ${this.store.table("workspaces")}`,
        )
      ).rows;
      if (rows.length) {
        const next = Number(await readFile(this.worker.uidStatePath!, "utf8"));
        if (
          !Number.isSafeInteger(next) ||
          rows.some((r) => Number(r.worker_uid) >= next)
        )
          throw new Error(
            "Session UID allocation state is missing or inconsistent",
          );
      }
    }
    await this.store.recover();
    await this.workspaces.releaseStaleIndexLocks();
    await mkdir(this.options.root, { recursive: true, mode: 0o711 });
    await chmod(this.options.root, 0o711);
    await this.egressCa.writeCaBundle(this.egressCaBundlePath);
    await this.egressApprovals.recoverOrphanedQuestions();
    this.egress.startRetention();
    await this.code.initialize();
  }
  private resolveSessionEgressContext(scope: Scope, sessionId: string): EgressRequestContext {
    const runId = this.sessionEngines.activeRunId(scope, sessionId);
    const active = runId ? this.active.get(key(scope, runId)) : undefined;
    if (!active || active.sealed) {
      return {
        domainId: scope.domainId,
        hostId: scope.hostId,
        sourceKind: "agent_session",
        sessionId,
        runId: runId ?? null,
        actorUserId: null,
        callerKind: "agent",
        callerId: null,
        callerName: null,
        language: "en",
      };
    }
    const run = active.run;
    const recipient = run.channel?.userRecipient ?? null;
    const recipientScope = recipient ? this.channel.scope(recipient.session, scope.domainId) : null;
    const rootActive =
      run.channel && recipientScope
        ? this.active.get(key(recipientScope, run.channel.root.runId))
        : undefined;
    const verifiedInitiatorUserId =
      rootActive?.initiatorUserId ?? active.initiatorUserId ?? run.executionUserId ?? null;
    const interactive =
      recipient && run.channel && recipientScope && verifiedInitiatorUserId
        ? {
            sourceScope: scope,
            sourceSession: { providerId: run.channel.agent.providerId, sessionId },
            sourceRunId: run.id,
            rootRunId: run.channel.root.runId,
            recipient,
            recipientScope,
            initiatorUserId: verifiedInitiatorUserId,
          }
        : undefined;
    return {
      domainId: scope.domainId,
      hostId: scope.hostId,
      sourceKind: "agent_session",
      sessionId,
      runId: run.id,
      actorUserId: verifiedInitiatorUserId,
      callerKind: "agent",
      callerId: run.channel?.agent.agentId ?? null,
      callerName: null,
      language: run.language,
      signal: active.controller.signal,
      interactive,
    };
  }
  assertDomainNotDeleting(domainId: string) {
    if (this.deletingDomains?.has(domainId)) {
      throw new RuntimeError(409, "DOMAIN_DELETING", "Domain is being deleted");
    }
  }
  async start(
    host: RuntimeHost,
    scope: Scope,
    sessionId: string,
    runId: string,
    correlationId: string,
    body: unknown,
    reserved = false,
  ) {
    this.assertDomainNotDeleting(scope.domainId);
    const { presentationCallback, ...request } = runtimeStartRunRequestSchema.parse(body);
    const fingerprint = digest({
      sessionId,
      ...request,
      businessCallbacks: request.businessCallbacks && Object.fromEntries(
        Object.entries(request.businessCallbacks).map(([name, callback]) => [name, callback.baseUrl]),
      ),
    });
    return this.locked(scope, sessionId, async () => {
      // Admission retries must work even when a dependency is unavailable or the version was unmounted.
      const admitted = await this.store.pool.query(
        `SELECT 1 FROM ${this.store.table("admissions")} WHERE host_id=$1 AND domain_id=$2 AND key=$3`,
        [scope.hostId, scope.domainId, runId],
      );
      let config: ResolvedChatModel | undefined;
      let plugin: HarnessPlugin | undefined;
      let skills: InstalledSkill[] = [];
      // Read-only checks for unusable dependencies belong before admission, so a new run fails with
      // 422/503 instead of starting and reporting the same problem as a stopped run.
      if (!admitted.rowCount || reserved) {
        if (request.input.role === "user" && request.input.attachments)
          await this.assertInputs(scope, sessionId, request.input.attachments);
        const binding = await this.store.sessionEngine(scope, sessionId);
        plugin = this.sessionEngines.plugin(binding.engine ?? request.definition.engine ?? defaultEngineId);
        config = await this.models.resolve(scope.domainId, request.definition.modelId, "chat", request.definition.reasoningLevel);
        skills = await Promise.all(
          request.definition.skills.map((version) =>
            this.registry.resolve(host, scope.domainId, version),
          ),
        );
        if (new Set(skills.map((s) => s.skill.name)).size !== skills.length)
          throw new RuntimeError(
            400,
            "INVALID_REQUEST",
            "Skill names must be unique within a run",
          );
      }
      const run: RuntimeRun = {
        id: runId,
        sessionId,
        domainId: scope.domainId,
        status: "running",
        correlationId,
        language: request.language,
        definition: request.definition,
        channel: request.channel,
        executionUserId: request.executionActor?.userId ?? null,
        createdAt: new Date().toISOString(),
        finishedAt: null,
        stopReason: null,
        errorMessage: null,
        answerMessageId: null,
        resolvedSkills: skills.map(
          ({ directory: _directory, skillDocument: _skillDocument, ...registered }) => registered,
        ),
      };
      const accepted = await this.store.admit(
        scope,
        run,
        fingerprint,
        request.input,
        plugin?.id ?? defaultEngineId,
        reserved,
      );
      if (accepted.replayed) {
        const persisted = await this.store.pool.query(`SELECT log_context FROM ${this.store.table("runs")} WHERE host_id=$1 AND domain_id=$2 AND id=$3`, [scope.hostId, scope.domainId, runId]);
        updateServiceLogContext({ userId: persisted.rows[0]?.log_context?.userId ?? null });
        updateServiceLogContext({ correlationId: accepted.run.correlationId, runId: accepted.run.id, sessionId: accepted.run.sessionId });
        return accepted;
      }
      this.sessionEngines.admitted(scope, sessionId);
      // The admission is committed and this is not a retry: the session has a new run.
      this.publishSessionRun(scope, { type: "run_started", sessionId, runId });
      const logContext = { correlationId: run.correlationId, domainId: scope.domainId,
        userId: getServiceLogContext().userId ?? null, runId: run.id, sessionId: run.sessionId };
      updateServiceLogContext(logContext);
      const active: Active = {
        scope,
        run,
        initiatorUserId: logContext.userId,
        controller: new AbortController(),
        done: Promise.resolve(),
        frames: [],
        lostThrough: 0,
        streamId: accepted.streamId,
        nextSeq: accepted.seq + 1,
        pending: new Map(),
        messageIds: new Map(),
        turnToolResults: [],
        toolResults: new Map(),
        sentInputs: new Map(),
        inputPending: false,
        steering: new AbortController(),
        skillCommands: new Set(),
        businessCallbacks: request.businessCallbacks,
        turnIndex: -1,
        subscribers: new Set(),
        outputBaseline: new Map(),
        toolCalls: 0,
        toolShapes: new Map(),
        toolArgs: new Map(),
        sealed: false,
      };
      // Register before any further await so a cancel that follows the admission response always
      // finds this run instead of returning it still running.
      this.active.set(key(scope, runId), active);
      // Load the admitted events while this admission still holds the session lock, so the first
      // subscriber always sees a complete replay buffer instead of an empty one.
      const loading = this.store.events(scope, runId).then((frames) => {
        active.frames = frames;
      });
      // The first execution begins after this admission lock is released, never on a read/retry.
      active.done = (async () => {
        await loading;
        const presentation = reserved ? presentationCallback : undefined;
        await withServiceLogContext(logContext, () =>
          this.execute(active, plugin!, config!, accepted.inputId!, request, skills, presentation));
      })().finally(() => this.active.delete(key(scope, runId)));
      void active.done.catch(() =>
        withServiceLogContext(logContext, () => runtimeLogger.error("Runtime execution finalization failed")),
      );
      try {
        await loading;
      } catch (error) {
        this.active.delete(key(scope, runId));
        throw error;
      }
      return { run: accepted.run, replayed: false };
    });
  }
  private sessionWorkspace(scope: Scope, sessionId: string) {
    return path.join(sessionSandboxDirectory(this.options.root, scope, sessionId), "workspace");
  }
  async stageFile(scope: Scope, sessionId: string, bytes: Buffer) {
    return this.locked(scope, sessionId, async () => {
      await this.store.session(scope, sessionId);
      return stageSessionFile(this.sessionWorkspace(scope, sessionId), bytes);
    });
  }
  /** A file the user attaches to a message, written to the conversation workspace's `inputs/`. */
  async writeInput(scope: Scope, sessionId: string, name: string, bytes: Buffer) {
    return this.locked(scope, sessionId, async () => {
      await this.store.session(scope, sessionId);
      return writeUserAttachment(this.sessionWorkspace(scope, sessionId), name, bytes);
    });
  }
  async readInput(scope: Scope, sessionId: string, relative: string) {
    await this.store.session(scope, sessionId);
    return readUserAttachment(this.sessionWorkspace(scope, sessionId), relative);
  }
  async assertInputs(scope: Scope, sessionId: string, attachments: readonly UserAttachment[]) {
    await assertUserAttachments(this.sessionWorkspace(scope, sessionId), attachments);
  }
  /** Map a child delivery into the parent session workspace as read-only hard links and register resolvable references. */
  async linkAgentFiles(parentScope: Scope, parentSessionId: string, childScope: Scope, childSessionId: string, taskId: string, files: Array<{ id: string; name: string }>): Promise<AgentDeliveredFile[]> {
    const workspace = this.sessionWorkspace(parentScope, parentSessionId);
    const outputs = path.join(workspace, "outputs");
    const agents = path.join(outputs, "agents");
    const taskDirectory = path.join(agents, taskId);
    await mkdir(agents, { recursive: true });
    await chmod(agents, 0o755);
    await mkdir(taskDirectory, { recursive: true });
    await chmod(taskDirectory, 0o755);
    try {
      const delivered: AgentDeliveredFile[] = [];
      for (const file of files) {
        const source = await this.store.artifact(childScope, file.id);
        if (source.runId !== taskId || source.sessionId !== childSessionId)
          throw new RuntimeError(502, "INVALID_PROVIDER_DELIVERY", "A provider must deliver artifacts of this runtime execution");
        const relative = path.posix.join("outputs", "agents", taskId, `${file.id}-${file.name}`);
        await this.files.link(source, path.join(workspace, relative));
        const reference = await this.store.registerArtifactReference(parentScope, {
          sessionId: parentSessionId,
          taskId,
          source,
          path: relative,
        });
        delivered.push({ id: reference.id, name: file.name, path: relative });
      }
      return delivered;
    } finally {
      await chmod(taskDirectory, 0o555);
      await chmod(agents, 0o555);
    }
  }
  async updateHostContext(scope: Scope,runId: string,context: string) {
    const active=this.active.get(key(scope,runId))!;
    active.run.definition.context=context;
    await this.store.pool.query(`UPDATE ${this.store.table("runs")} SET run=jsonb_set(run,'{definition,context}',$4::jsonb) WHERE host_id=$1 AND domain_id=$2 AND id=$3`,[scope.hostId,scope.domainId,runId,JSON.stringify(sanitizeJsonb(context))]);
  }
  acceptsInput(scope: Scope, runId: string) { const active=this.active.get(key(scope,runId));return !!active && !active.sealed; }
  /** Inputs already handed to the engine but not yet consumed by the model. */
  inputInFlight(scope: Scope, runId: string) {
    const active = this.active.get(key(scope, runId));
    return active ? [...active.sentInputs].map(([id, input]) => ({ id, message: input.message })) : [];
  }
  private activeForSkillCallback(scope: Scope, sessionId: string, credential: string | undefined) {
    const runId = this.sessionEngines.callbackRun(scope, sessionId, credential);
    const active = this.active.get(key(scope, runId))!;
    if (active.sealed || active.controller.signal.aborted)
      throw new RuntimeError(409, "RUN_CLOSED", "No active run accepts skill commands");
    updateServiceLogContext({ domainId: scope.domainId, runId, sessionId, userId: active.run.executionUserId ?? null });
    return active;
  }

  private async trackSkillCommand<T>(active: Active, command: Promise<T>): Promise<T> {
    active.skillCommands.add(command);
    try {
      return await command;
    } finally {
      active.skillCommands.delete(command);
    }
  }

  /** A preview run's command runs as that run: an agent it starts inherits its identity from its channel. */
  async sessionChannelCommand(scope: Scope, sessionId: string, credential: string | undefined, body: unknown) {
    const active = this.activeForSkillCallback(scope, sessionId, credential);
    const { run, controller } = active;
    if (!run.channel)
      throw new RuntimeError(403, "FORBIDDEN", "Skill commands are not authorized for this run");
    return this.trackSkillCommand(active, this.channel.execute(scope, run, agentChannelCommandSchema.parse(body), controller.signal));
  }

  readonly withBusinessCallback: BusinessCallbackDispatcher["withBusinessCallback"] = async (scope, sessionId, kind, credential, forward) => {
    const active = this.activeForSkillCallback(scope, sessionId, credential);
    const target = active.businessCallbacks?.[kind];
    if (!target)
      throw new RuntimeError(403, "FORBIDDEN", "Business callback is not authorized for this run");
    await this.trackSkillCommand(active, forward(target, active.run.id, active.controller.signal));
  };

  async sessionContextChanged(scope: Scope, sessionId: string) {
    await this.sessionEngines.markContextOutdated(scope, sessionId);
  }

  async questionsChanged(scope: Scope, sessionId: string) {
    await this.locked(scope,sessionId,async()=>{
      const session=await this.store.session(scope,sessionId);
      if(!session.activeRunId) return;
      const active=this.active.get(key(scope,session.activeRunId))!;
      const envelope=await this.store.append(scope,session.activeRunId,{type:"pending_questions_changed",pendingQuestions:await this.channel.facts.pendingQuestions(scope,sessionId)},false,this.allocateSeq(active));
      this.publish(active,envelope);
    });
  }
  async inputReceived(scope: Scope, runId: string, row: Pick<import("./store").MessageRow, "id" | "messageSeq"> & { message: RuntimeRunInput }) {
    const active = this.active.get(key(scope, runId));
    if (!active || active.sealed) return;
    const envelope = await this.store.append(scope, runId, { type: "input_received", messageId: row.id, messageSeq: row.messageSeq, message: row.message }, false, this.allocateSeq(active));
    this.publish(active, envelope);
    this.pushInputs(active);
  }
  private publish(active: Active, envelope: RuntimeEventEnvelope) {
    active.frames.push(envelope);
    if (active.frames.length > (this.options.eventBufferSize ?? 512))
      active.lostThrough = active.frames.shift()!.cursor.seq;
    for (const subscriber of active.subscribers) {
      try {
        subscriber({ type: "event", envelope });
      } catch {
        active.subscribers.delete(subscriber);
      }
    }
    if (envelope.event.type === "agent_end") active.subscribers.clear();
  }
  publishSessionRun(scope: Scope, frame: RuntimeSessionRunFrame) {
    const id = canonical([scope.hostId, scope.domainId]);
    for (const subscriber of this.sessionRunSubscribers.get(id) ?? [])
      subscriber(frame);
  }
  private allocateSeq(active: Active) {
    return active.nextSeq++;
  }
  private publishVolatile(active: Active, event: RuntimeAgentEvent) {
    const envelope: RuntimeEventEnvelope = {
      sessionId: active.run.sessionId,
      cursor: { runId: active.run.id, seq: this.allocateSeq(active), streamId: active.streamId },
      timestamp: new Date().toISOString(),
      event,
    };
    this.publish(active, envelope);
    return envelope;
  }
  private async emitVolatile(active: Active, event: RuntimeAgentEvent) {
    return this.locked(active.scope, active.run.sessionId, async () =>
      this.publishVolatile(active, event),
    );
  }
  private async emit(active: Active, event: RuntimeAgentEvent) {
    return this.locked(active.scope, active.run.sessionId, async () => {
      const envelope = await this.store.append(
        active.scope,
        active.run.id,
        event,
        false,
        this.allocateSeq(active),
      );
      if (event.type === "message_end") active.pending.delete(event.messageId);
      this.publish(active, envelope);
      return envelope;
    });
  }
  private async receive(active: Active, event: TurnEvent, beginTurn: (turn: number) => void) {
    if (event.type === "turn_start") {
      active.turnIndex++;
      active.turnMessage = undefined;
      active.turnToolResults = [];
      beginTurn(active.turnIndex);
      await this.emit(active, { type: "turn_start", turnIndex: active.turnIndex });
      return;
    }
    if (event.type === "turn_end") {
      if (active.turnMessage) await this.emit(active, {
        type: "turn_end", turnIndex: active.turnIndex,
        message: active.turnMessage, toolResults: active.turnToolResults,
      });
      return;
    }
    if (event.type === "message_start") {
      const id = randomUUID();
      active.messageIds.set(event.key, id);
      const message = structuredClone(event.message);
      await this.locked(active.scope, active.run.sessionId, async () => {
        const envelope = await this.store.append(active.scope, active.run.id, { type: "message_start", messageId: id, message }, false, this.allocateSeq(active));
        active.pending.set(id, structuredClone(message));
        this.publish(active, envelope);
      });
      return;
    }
    if (event.type === "message_update") {
      const id = active.messageIds.get(event.key)!;
      await this.locked(active.scope, active.run.sessionId, async () => {
        active.pending.set(id, event.message);
        this.publishVolatile(active, {
          type: "message_update", messageId: id, assistantMessageEvent: runtimeAssistantStreamEventSchema.parse(event.update),
        });
      });
      return;
    }
    if (event.type === "message_end") {
      const id = active.messageIds.get(event.key)!;
      const source = event.message;
      const message = runtimeSettledMessageSchema.parse(source.role === "toolResult"
        ? { ...source, details: active.toolResults.get(source.toolCallId)?.details, outcome: source.isError ? "failure" : "success" }
        : source);
      if (message.role === "assistant" && message.errorMessage)
        message.errorMessage = runFailureMessage(message.errorMessage, active.run.language);
      if (message.role === "assistant") active.turnMessage = message;
      if (message.role === "toolResult") active.turnToolResults.push(message);
      await this.emit(active, { type: "message_end", messageId: id, messageSeq: 0, contextSeq: null, message });
      return;
    }
    if (event.type === "tool_execution_update") {
      await this.emitVolatile(active, event);
      return;
    }
    if (event.type === "tool_execution_end") {
      const result = {
        content: event.result.content,
        details: { ...event.result.details, artifactIds: await this.collect(active, event.toolCallId) },
      };
      await this.emit(active, { ...event, result, outcome: event.isError ? "failure" : "success" });
      active.toolResults.set(event.toolCallId, result);
      const args = active.toolArgs.get(event.toolCallId);
      active.toolArgs.delete(event.toolCallId);
      this.enforceToolCallPolicy(active, event.toolName, args);
      return;
    }
    if (event.type === "tool_execution_start") {
      active.toolArgs.set(event.toolCallId, event.args);
      await this.emit(active, event);
      return;
    }
    if (event.type === "run_detail") {
      await this.emit(active, { type: "run_detail", detail: runtimeRunDetailSchema.parse(event.detail) });
      return;
    }
    if (event.type === "usage_updated") {
      await this.emit(active, { type: "usage_updated", usage: { ...event.usage, messageId: null } });
      return;
    }
    await this.consumed(active, event.inputId);
  }

  /**
   * The runtime ends a cancelled turn of the engine it opened for this run: the engine's own interrupt when it has one,
   * otherwise, or when that fails, the engine's process. The native session stays on disk for the next turn.
   */
  private async cancelEngine(handle: HarnessSession, sandbox: { stop(): Promise<void> }) {
    if (!handle.interrupt) return sandbox.stop();
    await handle.interrupt().catch(error => {
      runtimeLogger.error("Engine interrupt failed; ending its process", runtimeDiagnostic(error));
      return sandbox.stop();
    });
  }

  private pushInputs(active: Active) {
    active.inputPending = true;
    if (!active.engine || active.inputPump || active.sealed) return;
    active.inputPump = this.sendInputs(active).catch(error => {
      if (!active.sealed && !active.controller.signal.aborted) {
        active.inputError = new Error(safeMessage(error));
        active.controller.abort(active.inputError);
      }
    }).finally(() => { active.inputPump = undefined; });
  }

  private async sendInputs(active: Active) {
    const { scope, run } = active;
    const signal = AbortSignal.any([active.controller.signal, active.steering.signal]);
    while (active.inputPending && !active.sealed && !signal.aborted) {
      active.inputPending = false;
      const pending = await this.locked(scope, run.sessionId, async () => {
        if ((await this.channel.facts.intent(scope, run.id)).cancelled) return [];
        return this.channel.facts.pending(scope, run.sessionId, undefined, run.id);
      });
      for (const row of pending) {
        if (active.sealed || signal.aborted) return;
        if (active.sentInputs.has(row.id)) continue;
        // An engine that cannot steer leaves later inputs queued; the next turn takes them once this one ends.
        if (!active.engine!.steer) return;
        const input = await this.channel.prepareSteer(scope, run, row, signal);
        if (active.sealed || signal.aborted) return;
        active.sentInputs.set(row.id, { message: row.message, context: input.context });
        const receipt = await active.engine!.steer!({
          ...input, message: await attachmentModelMessage(active.workspace!, input.message, active.vision!),
        });
        if (!receipt.accepted) {
          active.sentInputs.delete(row.id);
          active.sealed = true;
          return;
        }
      }
    }
  }

  private async consumed(active: Active, inputId: string) {
    const { scope, run } = active;
    await this.locked(scope, run.sessionId, async () => {
      const input = active.sentInputs.get(inputId);
      if (!input) throw new Error("Engine acknowledged an input that was not sent");
      const envelope = await this.store.append(scope, run.id, {
        type: "message_end", messageId: inputId, messageSeq: 0, contextSeq: null, message: input.message,
      }, true, this.allocateSeq(active));
      active.sentInputs.delete(inputId);
      if (input.context !== null) await this.updateHostContext(scope, run.id, input.context);
      this.publish(active, envelope);
      if (active.handoffInput === inputId) {
        active.handoffInput = undefined;
        this.sessionEngines.handoffTaken(scope, run.sessionId);
      }
    });
  }

  private async previousContext(scope: Scope, sessionId: string, vision: boolean) {
    const rows = await this.store.contextMessages(scope, sessionId);
    if (!rows.length) return null;
    const { rows: [summary] } = await this.store.pool.query(
      `SELECT covered_seq,summary FROM ${this.store.table("compactions")}
       WHERE host_id=$1 AND domain_id=$2 AND session_id=$3 ORDER BY covered_seq DESC LIMIT 1`,
      [scope.hostId, scope.domainId, sessionId],
    );
    const filtered = rows.filter(
      row => row.contextSeq! > Number(summary?.covered_seq ?? 0) && row.message.role !== "system",
    );
    const converted = await Promise.all(filtered.map(({ message }): Promise<RuntimeMessage> => {
      if (message.role === "assistant" && message.origin === "runtime") return Promise.resolve({
        role: "user", content: `Runtime notice: ${message.errorMessage ?? message.stopReason}`, timestamp: message.timestamp,
      });
      return this.channel.modelMessage(scope.domainId, message)
        .then(converted => attachmentModelMessage(this.sessionWorkspace(scope, sessionId), converted, vision));
    }));
    // Keep display-only session notices outside any assistant toolCall -> toolResult sequence.
    const messages: RuntimeMessage[] = [];
    const pendingToolCalls = new Set<string>();
    const deferredNotices: RuntimeMessage[] = [];
    for (let i = 0; i < filtered.length; i++) {
      const raw = filtered[i]!.message;
      const msg = converted[i]!;
      if (raw.role === "notification" && raw.kind === "session-notice" && pendingToolCalls.size > 0) {
        deferredNotices.push(msg);
        continue;
      }
      if (raw.role === "assistant") {
        if (pendingToolCalls.size === 0 && deferredNotices.length > 0) {
          messages.push(...deferredNotices.splice(0));
        }
        for (const part of raw.content) {
          if (part.type === "toolCall" && part.id) pendingToolCalls.add(part.id);
        }
        messages.push(msg);
        continue;
      }
      if (raw.role === "toolResult") {
        messages.push(msg);
        pendingToolCalls.delete(raw.toolCallId);
        if (pendingToolCalls.size === 0 && deferredNotices.length > 0) {
          messages.push(...deferredNotices.splice(0));
        }
        continue;
      }
      if (pendingToolCalls.size === 0 && deferredNotices.length > 0) {
        messages.push(...deferredNotices.splice(0));
      }
      messages.push(msg);
    }
    if (deferredNotices.length > 0) messages.push(...deferredNotices);
    if (summary) messages.unshift({
      role: "user", timestamp: Date.now(), content: `Previous conversation summary:\n${summary.summary}`,
    });
    return messages;
  }

  /** Counted after the call is recorded; aborting from the event sink lets the loop end and settle normally. */
  private enforceToolCallPolicy(active: Active, toolName: string, args: unknown) {
    const policy = active.run.definition.toolCallPolicy;
    if (!policy || active.controller.signal.aborted) return;
    active.toolCalls++;
    const waiting = toolName === "agent" && typeof args === "object" && args !== null && (args as { op?: unknown }).op === "wait";
    const key = shape(toolName) + ":" + shape(JSON.stringify(args ?? null));
    const same = waiting ? 0 : (active.toolShapes.get(key) ?? 0) + 1;
    if (!waiting) active.toolShapes.set(key, same);
    if (active.toolCalls > policy.maxCalls)
      active.controller.abort(new RunStop(`Stopped after more than ${policy.maxCalls} tool calls`));
    else if (!waiting && same >= policy.maxSameShape)
      active.controller.abort(new RunStop(`Stopped after ${same} repeated ${toolName} calls without progress`));
  }
  private async execute(
    active: Active,
    plugin: HarnessPlugin,
    config: ResolvedChatModel,
    openingInputId: string,
    request: RuntimeStartRunRequest,
    skills: InstalledSkill[],
    presentationCallback?: RuntimePresentationCallback,
  ) {
    const { scope, run, controller } = active;
    const signal = controller.signal;
    const timings = new RunPerformance();
    let openModelCall: { id: string; startedAt: number } | null = null;
    const modelBase = {
      model: config.name,
      provider: config.provider,
      upstream: config.upstream,
      engine: plugin.id,
    };
    const beginModelCall = async () => {
      if (openModelCall) {
        // A second start before an end means the previous call never reported its boundary.
        await endModelCall("failed", { errorMessage: "Model call ended without an end marker" });
      }
      const id = randomUUID(), startedAt = Date.now();
      openModelCall = { id, startedAt };
      try {
        await this.store.startModelCall(scope, run.id, {
          id,
          sessionId: run.sessionId,
          startedAt: new Date(startedAt).toISOString(),
          ...modelBase,
        });
      } catch (error) {
        openModelCall = null;
        runtimeLogger.error("Model call ledger start failed", runtimeDiagnostic(error));
      }
    };
    const endModelCall = async (
      status: "completed" | "failed" | "aborted",
      meta: { stopReason?: string | null; errorMessage?: string | null; usage?: unknown; model?: string | null; api?: string | null } = {},
    ) => {
      const call = openModelCall;
      if (!call) return;
      openModelCall = null;
      const endedAt = Date.now();
      const patch: RuntimeJsonObject = {
        status,
        endedAt: new Date(endedAt).toISOString(),
        durationMs: Math.max(0, endedAt - call.startedAt),
        stopReason: meta.stopReason ?? null,
        errorMessage: meta.errorMessage ?? null,
        usage: meta.usage && typeof meta.usage === "object" ? meta.usage as RuntimeJsonObject : null,
        ...(meta.model ? { reportedModel: meta.model } : {}),
        ...(meta.api ? { api: meta.api } : {}),
      };
      try {
        await this.store.finishModelCall(scope, run.id, call.id, patch);
      } catch (error) {
        runtimeLogger.error("Model call ledger finish failed", runtimeDiagnostic(error));
      }
    };
    const statusForStop = (value: RuntimeStopReason | string | null | undefined): "completed" | "failed" | "aborted" =>
      value === "error" ? "failed" : value === "aborted" ? "aborted" : "completed";
    let reason: RuntimeStopReason = "error";
    let failure: string | null | undefined;
    let closeMcp: (() => Promise<void>) | undefined;
    let releaseExecution: (() => void) | undefined;
    try {
      signal.throwIfAborted();
      runtimeLogger.info("run started");
      // The admission intent is the authority for delegation; run.channel is only the copy carried by this start request.
      const delegated = (await this.channel.facts.findIntent(scope, run.id))?.channel.requestedBy != null;
      // A root retains its execution slot while waiting for children.
      // Descendants never queue behind the parent that is waiting for them.
      const executions = this.rootExecutions;
      const queued = !delegated && executions.busy || this.startups.busy;
      if (queued) await this.emit(active, {
        type: "run_detail",
        detail: { key: "semaphore", category: "diagnostic", scope: "run", ref: null, level: "info", action: null,
          text: startupQueueMessage(run.language, true) },
      });
      if (!delegated) releaseExecution = await executions.acquire(signal);
      signal.throwIfAborted();
      const { engine, bound } = await this.startups.run(async () => {
        timings.preparationStarted();
        if (queued) await this.emit(active, {
          type: "run_detail",
          detail: { key: "semaphore", category: "diagnostic", scope: "run", ref: null, level: "info", action: null,
            text: startupQueueMessage(run.language, false) },
        });
        const services = await this.mcp.resolve(scope, request.definition.externalMcp.map(ref => ref.id));
        const knowledge = active.businessCallbacks?.knowledge;
        if (knowledge) services.push({
          id: `knowledge-${run.id}`, name: "Ontology-enhanced knowledge", fixedToolNames: true,
          url: knowledge.baseUrl,
          headers: { [knowledge.credentialHeader]: knowledge.credential, "X-Ontomato-Run-Id": run.id },
        });
        const { workspaceId } = await this.store.session(scope, run.sessionId);
        const reserved = declarePlatformTools({
          engineToolNames: plugin.nativeTools,
          hasChannel: Boolean(run.channel),
          hasWorkspaceCommit: Boolean(workspaceId),
          hasPresentation: Boolean(presentationCallback),
        });
        const mcp = await connectMcp(services, run.correlationId, signal, [
          ...plugin.nativeTools, ...reserved.tools.map(({ name }) => name),
        ]);
        closeMcp = mcp.close;
        const bound = bindPlatformTools({
          runId: run.id,
          engineToolNames: plugin.nativeTools,
          mcpTools: mcp.tools,
          channelTool: run.channel ? this.channel.tool(scope, run) : undefined,
          workspaceCommitTool: workspaceId ? this.workspaces.commitTool(scope, workspaceId) : undefined,
          presentationCallback,
          onPresentationWaiting: async (_toolName, waiting) => {
            timings.presentationWaiting(waiting);
            await this.emit(active, {
              type: "run_detail",
              detail: {
                key: "presentation-wait", category: "diagnostic", scope: "run", ref: null,
                level: "info", action: null,
                text: presentationWaitingMessage(run.language, waiting),
              },
            });
          },
          authorize: () => signal.throwIfAborted(),
          onClose: mcp.close,
        });
        closeMcp = () => bound.close();
        const engine = await this.sessionEngines.open(scope, run.sessionId, {
          plugin,
          config,
          runId: run.id,
          skills: skills.map(skill => ({ name: skill.skill.name, directory: skill.directory, digest: skill.digest })),
          language: run.language,
          limits: request.definition.sandbox.limits,
          tools: bound.declarations,
          engineTools: bound.engineTools,
          signal,
          previousContext: () => this.previousContext(scope, run.sessionId, config.supportsVision),
          prompt: (directories) => ({
            system: [
              ...skills.filter(skill => skill.preload).map(skill => preloadedSkillDocument(
                skill.skill.name,
                plugin.skillCatalogDirectory?.(directories, skill.skill.name)
                  ?? directories.skills.find(({ name }) => name === skill.skill.name)!.directory,
                skill.skillDocument,
                skill.explicitlyReferenced,
              )),
              request.definition.systemPrompt,
              delegated ? DELEGATED_TASK_PROMPT : "",
              processLanguageInstruction(run.language),
            ].filter(Boolean).join("\n\n"),
          }),
        });
        return { engine, bound };
      }, signal);
      active.workspace = engine.sandbox.hostWorkspace;
      active.vision = config.supportsVision;
      for (const file of await this.files.scan(active.workspace))
        active.outputBaseline.set(file.path, file.sha256);
      signal.throwIfAborted();
      const input = await attachmentModelMessage(active.workspace, await this.channel.modelMessage(scope.domainId, request.input), active.vision);
      active.sentInputs.set(openingInputId, { message: request.input, context: null });
      this.sessionEngines.beginRun(scope, run.sessionId, run.id);
      const turn = new EngineTurn(event => this.receive(active, event, step => bound.beginTurn(step)), plugin, config.name);
      const handoff = engine.handoff;
      if (handoff) active.handoffInput = openingInputId;
      const cancel = () => { active.cancelling = this.cancelEngine(engine.handle, engine.sandbox); };
      signal.throwIfAborted();
      signal.addEventListener("abort", cancel, { once: true });
      let result;
      timings.preparedForModel();
      try {
        const pending = engine.handle.startTurn({
          runId: run.id,
          context: [handoff, run.definition.context].filter(Boolean).join("\n\n") || null,
          input: { id: openingInputId, message: input, context: null },
          host: {
            emit: async fact => {
              timings.fact(fact);
              if (fact.type === "model_call_start") await beginModelCall();
              else if (fact.type === "model_call_end") {
                const meta = fact.meta;
                await endModelCall(statusForStop(meta.stopReason), {
                  stopReason: meta.stopReason ?? null,
                  errorMessage: meta.errorMessage ?? null,
                  usage: meta.usage,
                  model: meta.model ?? null,
                  api: meta.api ?? null,
                });
              }
              return turn.fact(fact);
            },
            invokeTool: call => bound.invoke({ ...call, signal: AbortSignal.any([signal, call.signal]) }),
          },
        });
        active.engine = engine.handle;
        if (run.channel) this.pushInputs(active);
        result = await pending;
      } finally {
        signal.removeEventListener("abort", cancel);
        await active.cancelling;
      }
      await turn.finish(signal.aborted ? "aborted" : result.stopReason);
      reason = active.inputError ? "error" : signal.aborted ? stopReason(signal) : result.stopReason;
      failure = active.inputError?.message ?? (signal.aborted ? stopMessage(signal) : result.errorMessage);
    } catch (error) {
      if (!signal.aborted) runtimeLogger.error("run execution failed", runtimeDiagnostic(error));
      reason = active.inputError ? "error" : signal.aborted ? stopReason(signal) : "error";
      failure = active.inputError?.message ?? (signal.aborted ? stopMessage(signal) : safeMessage(error));
    } finally {
      if (openModelCall) await endModelCall(statusForStop(reason), {
        stopReason: reason,
        errorMessage: failure ?? null,
      });
      active.sealed = true;
      active.steering.abort();
      try {
        this.sessionEngines.endRun(scope, run.sessionId);
      } catch (error) {
        runtimeLogger.error("Run state cleanup failed", runtimeDiagnostic(error));
      }
    }
    const cleanup = async () => {
      try {
        await active.inputPump;
        await Promise.allSettled(active.skillCommands);
        await closeMcp?.();
      } finally {
        if (reason === "aborted" || reason === "error")
          await this.sessionEngines.release(scope, run.sessionId);
      }
    };
    try {
      await cleanup();
    } catch (error) {
      runtimeLogger.error("Run resource release failed", runtimeDiagnostic(error));
    }
    try {
      await this.collect(active, null);
    } catch (error) {
      if (reason !== "aborted") {
        reason = "error";
        failure = safeMessage(error);
      }
    }
    // Queued turns must not accumulate idle native processes while new turns consume execution slots.
    if (this.rootExecutions.pending) {
      try { await this.sessionEngines.release(scope, run.sessionId); }
      catch (error) { runtimeLogger.error("Queued execution resource release failed", runtimeDiagnostic(error)); }
    }
    releaseExecution?.();
    const measured = timings.snapshot();
    await this.emit(active, {
      type: "run_detail",
      detail: {
        key: "performance", category: "performance", scope: "run", ref: null,
        timings: measured,
        text: run.language.toLowerCase().startsWith("zh")
          ? `运行 ${(measured.elapsedMs / 1000).toFixed(1)} 秒，模型 ${measured.modelCalls} 次，工具 ${measured.toolCalls} 次。`
          : `Run ${(measured.elapsedMs / 1000).toFixed(1)}s, ${measured.modelCalls} model calls, ${measured.toolCalls} tool calls.`,
      },
    });
    runtimeLogger.info(`RUN_PERFORMANCE ${JSON.stringify(measured)}`);
    await this.settle(active, reason, failure);
  }
  private async settle(
    active: Active,
    reason: RuntimeStopReason | undefined,
    failure: string | null,
  ) {
    const { scope, run } = active;
    runtimeLogger.info(reason === "error" ? "run failed" : "run completed");
    const { stopped, queued } = await this.locked(scope, run.sessionId, async () => {
      active.sealed = true;
      active.pending.clear();
      const before = (await this.store.run(scope, run.id)).seq;
      await this.store.finish(scope, run.id, reason, failure && runFailureMessage(failure, run.language),
        () => this.allocateSeq(active));
      // The lifecycle notice follows the finish commit, independently of subsequent intent preparation.
      this.publishSessionRun(scope, { type: "run_stopped", sessionId: run.sessionId, runId: run.id });
      const stopped = (await this.store.run(scope, run.id)).run;
      const queued = await this.channel.nextLocked(scope, stopped);
      await this.sessionEngines.settled(scope, stopped, queued !== undefined);
      for (const envelope of await this.store.events(scope, run.id))
        if (envelope.cursor.seq > before) this.publish(active, envelope);
      return { stopped, queued };
    });
    let next = queued;
    try {
      if (!next && stopped.channel?.requestedBy) {
        try {
          next = await this.channel.continueDelegationAfterStop(scope, stopped);
        } catch (error) {
          const code = error instanceof RuntimeError ? error.code : "INTERNAL_ERROR";
          runtimeLogger.error(`Delegated follow-up admission failed (${code})`, runtimeDiagnostic(error));
        }
      }
      await this.channel.stopped(scope, stopped, next);
    } finally {
      // The stop is committed even if its delivery or follow-up admission failed.
      for (const wake of this.waiters.get(key(scope, run.id)) ?? []) wake();
    }
  }

  delegatedRunDelivered(scope: Scope, sessionId: string, runId: string) {
    void this.sessionEngines.delivered(scope, sessionId, runId, async () =>
      (await this.channel.facts.waiting(scope, sessionId)) !== null);
  }

  private async collect(active: Active, toolCallId: string | null) {
    if (!active.workspace) return [];
    const workspace = active.workspace;
    return this.files.withLock(async () => {
      const ids: string[] = [];
      const current = await this.files.scan(workspace);
      const paths = new Set(current.map((f) => f.path));
      for (const name of active.outputBaseline.keys())
        if (!paths.has(name)) active.outputBaseline.delete(name);
      for (const file of current) {
        if (active.outputBaseline.get(file.path) === file.sha256) continue;
        await this.locked(active.scope, active.run.sessionId, async () => {
          const event = await this.store.registerArtifact(
            active.scope,
            active.run.id,
            toolCallId,
            file,
            this.allocateSeq(active),
          );
          if (event.event.type !== "artifact_registered")
            throw new Error("Invalid artifact event");
          ids.push(event.event.artifact.id);
          this.publish(active, event);
        });
        active.outputBaseline.set(file.path, file.sha256);
      }
      return ids;
    });
  }
  private async pruneUnreferencedArtifacts(hashes: readonly string[]) {
    for (const sha256 of new Set(hashes)) {
      const referenced = (
        await this.store.pool.query(
          `SELECT EXISTS(SELECT 1 FROM ${this.store.table("artifacts")} WHERE sha256=$1) OR EXISTS(SELECT 1 FROM ${this.store.table("artifact_references")} WHERE sha256=$1) OR EXISTS(SELECT 1 FROM ${this.store.table("code_executions")} c, jsonb_each(c.outputs) o WHERE o.value->>'sha256'=$1) AS present`,
          [sha256],
        )
      ).rows[0].present;
      if (!referenced) await this.files.remove(sha256);
    }
  }
  async deleteSession(scope: Scope, id: string) {
    await this.files.withLock(() =>
      this.locked(scope, id, async () => {
        const hashes = (
          await this.store.pool.query<{ sha256: string }>(
            `SELECT DISTINCT sha256 FROM ${this.store.table("artifacts")} WHERE host_id=$1 AND domain_id=$2 AND session_id=$3 UNION SELECT DISTINCT sha256 FROM ${this.store.table("artifact_references")} WHERE host_id=$1 AND domain_id=$2 AND session_id=$3`,
            [scope.hostId, scope.domainId, id],
          )
        ).rows;
        await this.sessionEngines.remove(scope, id);
        this.egressApprovals.clearSession(scope, id);
        await this.pruneUnreferencedArtifacts(hashes.map((h) => h.sha256));
      }),
    );
  }
  /**
   * Platform-level idempotent domain cleanup across all hosts: gates incoming work, aborts
   * in-flight runs and code executions, removes disk assets before or deterministically after
   * their database rows, and sweeps every table in RUNTIME_DOMAIN_TABLES.
   */
  async deleteDomain(domainId: string): Promise<void> {
    const existing = this.deletingDomains.get(domainId);
    if (existing) return existing;
    const task = this.executeDeleteDomain(domainId).finally(() => {
      if (this.deletingDomains.get(domainId) === task) this.deletingDomains.delete(domainId);
    });
    this.deletingDomains.set(domainId, task);
    return task;
  }
  private async executeDeleteDomain(domainId: string): Promise<void> {
    const activeRuns = [...this.active.values()].filter((active) => active.scope.domainId === domainId);
    for (const active of activeRuns) active.controller.abort(new RunStop("Domain deleted"));
    await Promise.allSettled(activeRuns.map((active) => active.done));
    await this.code.cancelDomain(domainId);
    await this.sessionEngines.releaseDomain(domainId);
    this.egressApprovals.clearDomain(domainId);
    this.channel.releaseDomain(domainId);

    const workspaceRows = (
      await this.store.pool.query<{ host_id: string; id: string }>(
        `SELECT host_id, id FROM ${this.store.table("workspaces")} WHERE domain_id=$1`,
        [domainId],
      )
    ).rows;
    for (const row of workspaceRows) {
      const wsScope = { hostId: row.host_id, domainId };
      // Delete workspace files before removing the DB row so a disk failure leaves the row for retry.
      await rm(workspaceDirectory(this.options.root, wsScope, row.id), { recursive: true, force: true });
      await this.store.pool.query(
        `DELETE FROM ${this.store.table("workspaces")} WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
        [row.host_id, domainId, row.id],
      );
    }

    const sessionRows = (
      await this.store.pool.query<{ host_id: string; id: string }>(
        `SELECT host_id, id FROM ${this.store.table("sessions")} WHERE domain_id=$1`,
        [domainId],
      )
    ).rows;
    for (const row of sessionRows) {
      const sessionScope = { hostId: row.host_id, domainId };
      await this.files.withLock(() =>
        this.locked(sessionScope, row.id, async () => {
          const hashes = (
            await this.store.pool.query<{ sha256: string }>(
              `SELECT DISTINCT sha256 FROM ${this.store.table("artifacts")} WHERE host_id=$1 AND domain_id=$2 AND session_id=$3
               UNION SELECT DISTINCT sha256 FROM ${this.store.table("artifact_references")} WHERE host_id=$1 AND domain_id=$2 AND session_id=$3`,
              [row.host_id, domainId, row.id],
            )
          ).rows;
          await this.sessionEngines.release(sessionScope, row.id);
          await removeWorkerFiles(sessionSandboxDirectory(this.options.root, sessionScope, row.id));
          await this.store.pool.query(
            `DELETE FROM ${this.store.table("sessions")} WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
            [row.host_id, domainId, row.id],
          );
          await this.pruneUnreferencedArtifacts(hashes.map((h) => h.sha256));
        }),
      );
    }

    const codeHostRows = (
      await this.store.pool.query<{ host_id: string }>(
        `SELECT DISTINCT host_id FROM ${this.store.table("code_executions")} WHERE domain_id=$1`,
        [domainId],
      )
    ).rows;
    await this.files.withLock(async () => {
      const codeHashes = (
        await this.store.pool.query<{ sha256: string }>(
          `SELECT DISTINCT o.value->>'sha256' AS sha256
           FROM ${this.store.table("code_executions")} c, jsonb_each(c.outputs) o
           WHERE c.domain_id=$1 AND o.value->>'sha256' IS NOT NULL`,
          [domainId],
        )
      ).rows;
      await this.store.pool.query(
        `DELETE FROM ${this.store.table("code_executions")} WHERE domain_id=$1`,
        [domainId],
      );
      await this.pruneUnreferencedArtifacts(codeHashes.map((h) => h.sha256));
    });
    const hostIds = new Set([
      ...this.options.hosts.map((host) => host.id),
      ...codeHostRows.map((row) => row.host_id),
    ]);
    await this.code.removeDomainDirectories([...hostIds], domainId);

    await this.store.transaction(async (c) => {
      await c.query("SELECT pg_advisory_xact_lock(hashtext($1))", [
        JSON.stringify([this.store.schema, "model_settings", domainId]),
      ]);
      for (const spec of RUNTIME_DOMAIN_TABLES) {
        await c.query(spec.deleteSql((name) => this.store.table(name)), [domainId]);
      }
    });

    // Domain skill paths are derived deterministically from domainId, so this always converges on retry.
    await rm(domainSkillDirectory(path.join(this.options.root, "skills"), domainId), {
      recursive: true,
      force: true,
    });
  }
  private async snapshotUnlocked(
    scope: Scope,
    runId: string,
    includeHistory = true,
  ): Promise<RuntimeRunSnapshot> {
    const state = await this.store.run(scope, runId);
    const active = this.active.get(key(scope, runId));
    const events = await this.store.toolEvents(scope, runId, !includeHistory);
    const presentation = (await this.store.runPresentation(scope, [runId])).get(runId);
    const tools = new Map<
      string,
      RuntimeRunSnapshot["toolExecutions"][number]
    >();
    for (const { event } of events) {
      if (event.type === "tool_execution_start")
        tools.set(event.toolCallId, {
          toolCallId: event.toolCallId,
          toolName: event.toolName,
          args: event.args,
          display: event.display,
          status: "running",
          result: null,
        });
      if (event.type === "tool_execution_end")
        tools.set(event.toolCallId, {
          toolCallId: event.toolCallId,
          toolName: event.toolName,
          args: tools.get(event.toolCallId)?.args ?? {},
          display: event.display,
          status:
            event.outcome === "unknown"
              ? "unknown"
              : event.outcome === "failure"
                ? "failed"
                : event.outcome === "success"
                  ? "completed"
                  : event.isError
                    ? "failed"
                    : "completed",
          result: event.result,
        });
    }
    if (state.run.status !== "running")
      for (const tool of tools.values())
        if (tool.status === "running") tool.status = "unknown";
    return {
      run: state.run,
      pendingQuestions: await this.channel.facts.pendingQuestions(scope,state.run.sessionId),
      cursor: { runId, seq: active ? active.nextSeq - 1 : state.seq, streamId: state.streamId },
      messages: includeHistory ? await this.store.messages(scope, state.run.sessionId, undefined, runId) : await this.store.consumedInputs(scope,state.run.sessionId,runId),
      pendingMessages: active
        ? [...active.pending].map(([id, message]) => ({
            id,
            message: structuredClone(message),
          }))
        : [],
      toolExecutions: [...tools.values()],
      artifacts: includeHistory ? await this.store.artifacts(scope, runId) : [],
      ...presentation,
    };
  }
  /**
   * The run's lifecycle view, read without events or the session lock. With a wait it returns once the
   * stop is committed, or still running at the timeout or when the caller goes away.
   */
  async runStatus(scope: Scope, runId: string, wait?: { timeoutMs: number; signal: AbortSignal }) {
    if (!wait) return this.store.runView(scope, runId);
    const id = key(scope, runId);
    let wake!: () => void;
    const woken = new Promise<void>((resolve) => (wake = resolve));
    // Register before reading, so a stop committed between the read and the wait still wakes this caller.
    const waiting = this.waiters.get(id) ?? new Set<() => void>();
    waiting.add(wake);
    this.waiters.set(id, waiting);
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const current = await this.store.runView(scope, runId);
      if (current.status === "stopped") return current;
      wait.signal.addEventListener("abort", wake, { once: true });
      timer = setTimeout(wake, wait.timeoutMs);
      await woken;
      return await this.store.runView(scope, runId);
    } finally {
      clearTimeout(timer);
      wait.signal.removeEventListener("abort", wake);
      waiting.delete(wake);
      if (!waiting.size && this.waiters.get(id) === waiting) this.waiters.delete(id);
    }
  }
  async snapshot(scope: Scope, runId: string) {
    const { run } = await this.store.run(scope, runId);
    return this.locked(scope, run.sessionId, () =>
      this.snapshotUnlocked(scope, runId),
    );
  }
  async session(
    scope: Scope,
    sessionId: string,
  ): Promise<RuntimeSessionSnapshot> {
    return this.locked(scope, sessionId, async () => {
      const session = await this.store.session(scope, sessionId);
      return {
        session,
        pendingQuestions: await this.channel.facts.pendingQuestions(scope,sessionId),
        messages: await this.store.messages(scope, sessionId),
        latestRun: session.latestRunId
          ? await this.snapshotUnlocked(scope, session.latestRunId)
          : null,
      };
    });
  }
  async history(scope: Scope, sessionId: string, query: SessionHistoryQuery): Promise<RuntimeSessionHistory> {
    return this.locked(scope, sessionId, async () => {
      const session = await this.store.session(scope, sessionId);
      const window = await this.store.historyWindow(scope, sessionId, query);
      const ids = new Set(window.messages.flatMap(message => message.runId ? [message.runId] : []));
      if (query.runId) {
        const selected = await this.store.run(scope, query.runId);
        if (selected.run.sessionId !== sessionId) throw new RuntimeError(404, "NOT_FOUND", "Run not found");
        ids.add(query.runId);
      }
      const runs = await this.store.historyRuns(scope, [...new Set([...ids, ...(session.latestRunId ? [session.latestRunId] : [])])]);
      const currentRun = runs.find(run => run.id === session.latestRunId) ?? null;
      let latestRun: RuntimeSessionHistory["latestRun"] = null;
      if (!query.before && !query.through && session.latestRunId) {
        const snapshot = await this.snapshotUnlocked(scope, session.latestRunId, false);
        ids.add(session.latestRunId);
        latestRun = {
          ...snapshot,
          run: currentRun!,
          pendingMessages: snapshot.pendingMessages.filter(entry => entry.message.role !== "system"),
        };
      }
      const presentation = await this.store.runPresentation(scope, [...ids].filter(id => id !== latestRun?.run.id));
      return {
        pendingQuestions: await this.channel.facts.pendingQuestions(scope,sessionId),
        session: { ...session, latestRun: currentRun }, ...window,
        runs: runs.filter(run => ids.has(run.id)).map(run => ({ ...run, ...presentation.get(run.id) })),
        latestRun,
      };
    });
  }
  /**
   * A process-local lifecycle subscription for one host/domain scope. Registering first
   * and then answering `ready` means every later change is delivered on this subscription.
   */
  subscribeSessionRuns(scope: Scope, subscriber: SessionRunSubscriber) {
    const id = canonical([scope.hostId, scope.domainId]);
    const subscribers =
      this.sessionRunSubscribers.get(id) ?? new Set<SessionRunSubscriber>();
    subscribers.add(subscriber);
    this.sessionRunSubscribers.set(id, subscribers);
    subscriber({ type: "ready" });
    return () => {
      subscribers.delete(subscriber);
      if (!subscribers.size) this.sessionRunSubscribers.delete(id);
    };
  }
  async subscribe(
    scope: Scope,
    runId: string,
    afterSeq: number,
    streamId: string,
    subscriber: Subscriber,
  ): Promise<() => void> {
    const { run } = await this.store.run(scope, runId);
    return this.locked(scope, run.sessionId, async () => {
      const state = await this.store.run(scope, runId);
      const active = this.active.get(key(scope, runId));
      const currentSeq = active ? active.nextSeq - 1 : state.seq;
      if (afterSeq > currentSeq)
        throw new RuntimeError(
          400,
          "INVALID_REQUEST",
          "Cursor is in the future",
        );
      if (
        streamId !== state.streamId ||
        (!active && afterSeq < state.seq) ||
        (active && afterSeq < active.lostThrough)
      ) {
        subscriber({
          type: "snapshot_required",
          runId,
          reason:
            streamId !== state.streamId ? "stream_replaced" : "buffer_lost",
        });
        return () => {};
      }
      if (active) {
        for (const envelope of active.frames)
          if (envelope.cursor.seq > afterSeq)
            subscriber({ type: "event", envelope });
        if (state.run.status === "running") active.subscribers.add(subscriber);
      }
      return () => {
        active?.subscribers.delete(subscriber);
      };
    });
  }
  async closeRunIntent(
    scope: Scope, sessionId: string, runId: string,
    executionKind: AgentRunContext["authority"]["executionKind"] = "live",
  ) {
    const entry = (await this.store.pool.query(`SELECT intent FROM ${this.store.table("admissions")} WHERE host_id=$1 AND domain_id=$2 AND key=$3`,[scope.hostId,scope.domainId,runId])).rows[0];
    if (entry?.intent) {
      const intent = await this.channel.facts.intent(scope,runId);
      if (intent.session.sessionId !== sessionId) throw new RuntimeError(404,"NOT_FOUND","Run not found");
      await this.channel.refusePreviewWrite(scope, sessionId, { executionKind }, intent.channel.authority.executionKind);
      await this.channel.cancel(scope,intent); return;
    }
    const admitted = await this.locked(scope, sessionId, async () => {
      await this.store.session(scope, sessionId);
      if (executionKind === "preview") {
        const { run } = await this.store.run(scope, runId);
        if (run.sessionId !== sessionId) throw new RuntimeError(404, "NOT_FOUND", "Run not found");
        await this.channel.refusePreviewWrite(scope, sessionId, { executionKind }, run.channel?.authority.executionKind ?? "live");
      }
      return this.store.closeAdmission(scope, runId, "run", sessionId);
    });
    // Run settlement takes the session lock; never await it while holding that lock.
    if (admitted) await this.cancel(scope, runId);
  }
  async cancel(scope: Scope, id: string, executionOnly = false) {
    const { run } = await this.store.run(scope, id);
    if (run.channel && !executionOnly) {
      await this.channel.cancel(scope, await this.channel.facts.intent(scope,id));
      return { run: (await this.store.run(scope,id)).run };
    }
    const active = this.active.get(key(scope, id));
    active?.controller.abort();
    await active?.done;
    return { run: (await this.store.run(scope, id)).run };
  }
  async close() {
    this.egress.close();
    this.egressApprovals.close();
    for (const active of this.active.values()) active.controller.abort();
    await Promise.allSettled([...this.active.values()].map((a) => a.done));
    await this.sessionEngines.close();
    await this.code.close();
    await runtimeLogging.close();
    await this.store.close();
  }
}
