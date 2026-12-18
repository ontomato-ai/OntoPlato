import { randomBytes, timingSafeEqual } from "node:crypto";
import { renameSync, rmSync, writeFileSync } from "node:fs";
import { readdir } from "node:fs/promises";
import path from "node:path";
import type { RuntimeAgentDefinition, RuntimeRun } from "@ontomato/contracts/agent-runtime";
import type { RuntimeMessage } from "@ontomato/contracts/agent-runtime-messages";
import { isDirectUserRun } from "@ontomato/contracts/agent-visibility";
import {
  NativeSessionMissing,
  NativeSessionRebuildRequired,
  toolSurfaceSignature,
  type HarnessOpenRequest,
  type HarnessPlugin,
  type HarnessSession,
  type NativeSessionRebuildReason,
} from "./adapters/contract";
import { HarnessRegistry } from "./adapters/registry";
import { RuntimeError } from "./errors";
import { runtimeLogger } from "./logging";
import type { ModelGatewayClient } from "./gateway-client";
import { litellmEntry, type LitellmEntry, type ModelLease, type ResolvedChatModel } from "./model";
import { canonical, digest, type RuntimeStore, type Scope } from "./store";
import { sessionSandboxDirectory, type OpenSessionSandbox } from "./sandbox";
import { businessCallbackEnvironment } from "./business-callback";
import { egressEnvironment } from "./egress";
import { openSkillCallback } from "./skill-callback";
import { removeWorkerFiles } from "./worker";
import { historyHandoff } from "./history-handoff";

export interface SessionEngineEgressBinding {
  readonly caBundlePath: string;
  bindUnixSocket(socketPath: string, uid: number): Promise<() => Promise<void>>;
  bindLoopback(): Promise<{ url: string; close: () => Promise<void> }>;
}

export interface SessionEngineSandboxRequest {
  scope: Scope;
  sessionId: string;
  sessionDirectory: string;
  workspaceId: string | null;
  skills: readonly { name: string; directory: string }[];
  limits: RuntimeAgentDefinition["sandbox"]["limits"];
  gatewayUrl: string;
  callback: { host: string; port: number };
  egress?: SessionEngineEgressBinding;
  engineMount?: { readonly hostDir: string; readonly sandboxDir: string };
}

export type SessionEngineSandboxFactory = (request: SessionEngineSandboxRequest) => Promise<OpenSessionSandbox>;

type SessionLock = <T>(scope: Scope, id: string, operation: () => Promise<T>) => Promise<T>;

type EngineOpen = Pick<HarnessOpenRequest, "language" | "limits" | "signal" | "tools" | "engineTools"> & {
  plugin: HarnessPlugin;
  config: ResolvedChatModel;
  skills: readonly { name: string; directory: string; digest: string }[];
  runId?: string;
  previousContext(): Promise<RuntimeMessage[] | null>;
  prompt(directories: HarnessOpenRequest["directories"]): HarnessOpenRequest["prompt"];
};

interface LiveSession {
  scope: Scope;
  id: string;
  handle: HarnessSession;
  sandbox: OpenSessionSandbox;
  lease: ModelLease;
  mountedSkills: string;
  contextDigest: string;
  leaseEntry: LitellmEntry;
  exited(): boolean;
  credential: Buffer;
  runId?: string;
  /**
   * Database history for a new native session whose engine cannot import it, handed to each turn until one confirms
   * its opening input in the model context.
   */
  handoff?: string;
  contextOutdated?: boolean;
  idle?: ReturnType<typeof setTimeout>;
}

const idleMs = 10 * 60 * 1000;
const key = (scope: Scope, id: string) => canonical([scope.hostId, scope.domainId, id]);
const bashEnvironmentFile = "ontomato-bash-env";
const activeRunFile = "ontomato-run-id";
const bashEnvironment = [
  `_ontomato_run_id_file=\${BASH_ENV%/*}/${activeRunFile}`,
  'if [ -r "$_ontomato_run_id_file" ]; then',
  '  IFS= read -r ONTOMATO_RUN_ID < "$_ontomato_run_id_file" || ONTOMATO_RUN_ID=',
  '  export ONTOMATO_RUN_ID',
  'else',
  '  unset ONTOMATO_RUN_ID',
  'fi',
  'unset _ontomato_run_id_file',
].join("\n") + "\n";

/** Owns the native handle, process space and gateway lease for each admitted session. */
export class SessionEngines {
  private callback?: ReturnType<typeof openSkillCallback>;
  private readonly live = new Map<string, LiveSession>();
  private readonly rebuildPending = new Map<string, number>();

  constructor(
    private readonly store: RuntimeStore,
    private readonly root: string,
    private readonly gateway: ModelGatewayClient,
    private readonly registry: HarnessRegistry,
    private readonly sandboxFactory: SessionEngineSandboxFactory,
    private readonly locked: SessionLock,
    private readonly callbackDispatcher: Parameters<typeof openSkillCallback>[0],
    private readonly onCloseError: (error: unknown) => void,
    private readonly egressBinder?: (scope: Scope, sessionId: string) => SessionEngineEgressBinding | undefined,
  ) {}

  plugin(id: string) {
    return this.registry.get(id);
  }

  needsOpen(scope: Scope, id: string) {
    const entry = this.live.get(key(scope, id));
    return !entry || entry.exited();
  }

  admitted(scope: Scope, id: string) {
    const entry = this.live.get(key(scope, id));
    clearTimeout(entry?.idle);
    if (entry) entry.idle = undefined;
  }

  async open(scope: Scope, id: string, request: EngineOpen) {
    const sessionKey = key(scope, id);
    const existing = this.live.get(sessionKey);
    const config = request.config;
    const launchModel = { name: config.name, contextWindow: config.contextWindow, maxOutputTokens: config.maxOutputTokens };
    const toolSurface = toolSurfaceSignature(request.tools, request.engineTools);
    const { workspaceId = null } = await this.store.session(scope, id);
    const mountedSkills = canonical(request.skills.map(({ name, digest }) => ({ name, digest })));
    const contextDigest = (prompt: HarnessOpenRequest["prompt"]) => digest({
      workspaceId, launchModel, toolSurface, mountedSkills, system: digest(prompt.system),
    });
    const leaseEntry = litellmEntry(config);
    const models = { [config.name]: leaseEntry };
    if (
      existing
      && !this.needsOpen(scope, id)
      && !this.rebuildPending.has(sessionKey)
      && !existing.contextOutdated
      && existing.mountedSkills === mountedSkills
      && existing.contextDigest === contextDigest(request.prompt(existing.sandbox.directories))
    ) {
      if (request.runId) {
        clearTimeout(existing.idle);
        existing.idle = undefined;
        existing.runId = request.runId;
      }
      if (canonical(existing.leaseEntry) !== canonical(leaseEntry)) {
        await this.gateway.replace(existing.lease, models);
        existing.leaseEntry = leaseEntry;
      }
      return existing;
    }
    if (existing) await this.release(scope, id);

    const lease = await this.gateway.lease(models);
    let sandbox: OpenSessionSandbox | undefined;
    let handle: HarnessSession | undefined;
    try {
      request.signal.throwIfAborted();
      this.callback ??= openSkillCallback(this.callbackDispatcher);
      const { endpoint: callback } = await this.callback;
      const stored = await this.locked(scope, id, () => this.store.sessionEngine(scope, id));
      const token = randomBytes(32).toString("base64url");
      const credential = Buffer.from(token);
      const openNative = async (resumeRef: string | null) => {
        request.signal.throwIfAborted();
        const engineMount = this.registry.sandboxMount(request.plugin.id);
        sandbox = await this.sandboxFactory({
          scope, sessionId: id, sessionDirectory: sessionSandboxDirectory(this.root, scope, id), workspaceId,
          skills: request.skills, limits: request.limits, gatewayUrl: lease.url, callback,
          egress: this.egressBinder?.(scope, id),
          ...(engineMount ? { engineMount } : {}),
        });
        const processSpace = sandbox;
        const { directories } = processSpace;
        const prompt = request.prompt(directories);
        const fingerprint = contextDigest(prompt);
        if (resumeRef && stored.contextDigest !== fingerprint) await this.markContextOutdated(scope, id);
        const rebuildVersion = this.rebuildPending.get(sessionKey);
        const engineRef = rebuildVersion !== undefined ? null : resumeRef;
        if (engineRef === null) {
          await this.locked(scope, id, async () => {
            if (stored.engineRef !== null) await this.store.saveEngineRef(scope, id, null, null);
            for (const name of await readdir(processSpace.hostState))
              await removeWorkerFiles(path.join(processSpace.hostState, name));
          });
        }
        let exited = false;
        writeFileSync(path.join(processSpace.hostState, bashEnvironmentFile), bashEnvironment, { mode: 0o644 });
        rmSync(path.join(processSpace.hostState, activeRunFile), { force: true });
        const callbackUrl = new URL(
          `/v1/channel/hosts/${encodeURIComponent(scope.hostId)}/domains/${encodeURIComponent(scope.domainId)}/sessions/${encodeURIComponent(id)}`,
          processSpace.callbackBaseUrl,
        ).href;
        const history = engineRef === null ? await request.previousContext() : null;
        const imports = request.plugin.importsHistory;
        const handle = await request.plugin.open({
          sessionId: id,
          domainId: scope.domainId,
          engineRef,
          previousContext: imports ? history : null,
          sandbox: {
            spawn(command, args, env) {
              const child = processSpace.spawn(command, args, {
                ...env,
                BASH_ENV: path.posix.join(directories.state, bashEnvironmentFile),
                ONTOMATO_SKILL_SCENARIO: "platform",
                ONTOMATO_SESSION_ID: id,
                ONTOMATO_LANGUAGE: request.language,
                ONTOMATO_WORKSPACE: directories.workspace,
                ONTOMATO_SOURCE_DIR: path.posix.join(directories.workspace, "work"),
                ONTOMATO_OUTPUT_DIR: path.posix.join(directories.workspace, "outputs"),
                PYTHONPATH: directories.skills.map(skill => path.posix.join(skill.directory, "python")).join(":"),
                ONTOMATO_ASSISTANT_SESSION_ID: id,
                ONTOMATO_AGENT_COMMAND_URL: callbackUrl + "/commands",
                ...businessCallbackEnvironment(callbackUrl, token),
                ONTOMATO_AGENT_CALLBACK: token,
                ...(processSpace.egressProxyUrl && processSpace.caBundlePath
                  ? egressEnvironment(processSpace.egressProxyUrl, processSpace.caBundlePath)
                  : {}),
              });
              const markExited = () => { exited = true; };
              void child.exited.then(markExited, markExited);
              return child;
            },
          },
          directories,
          model: {
            baseUrl: processSpace.gatewayBaseUrl, token: lease.token,
            model: config.name, contextWindow: config.contextWindow,
            maxOutputTokens: config.maxOutputTokens ?? null,
          },
          prompt,
          tools: request.tools,
          engineTools: request.engineTools,
          limits: request.limits,
          language: request.language,
          signal: request.signal,
        });
        return {
          handle, sandbox: processSpace, exited: () => exited, engineRef, fingerprint, rebuildVersion,
          handoff: !imports && history?.length ? historyHandoff(history) : undefined,
        };
      };

      let opened;
      let rebuildReason: "missing" | NativeSessionRebuildReason | null = null;
      try {
        opened = await openNative(stored.engineRef);
      } catch (error) {
        if (stored.engineRef === null || this.rebuildPending.has(sessionKey)) throw error;
        if (error instanceof NativeSessionMissing) {
          rebuildReason = "missing";
        } else if (error instanceof NativeSessionRebuildRequired) {
          rebuildReason = error.reason;
        } else {
          throw error;
        }
        await sandbox!.stop();
        sandbox = undefined;
        opened = await openNative(null);
      }
      handle = opened.handle;
      // Serialize publication with notices that clear the stored reference and invalidate the context.
      return await this.locked(scope, id, async () => {
        const { engineRef, rebuildVersion, handle } = opened;
        const contextOutdated = this.rebuildPending.get(sessionKey) !== rebuildVersion;
        if (engineRef === null && !contextOutdated) {
          await this.store.saveEngineRef(scope, id, handle.engineRef, opened.fingerprint);
          this.rebuildPending.delete(sessionKey);
          if (rebuildReason === "missing") {
            runtimeLogger.warn(`NATIVE_SESSION_REBUILT ${request.plugin.id} ${stored.engineRef} -> ${handle.engineRef}`);
          } else if (rebuildReason !== null) {
            runtimeLogger.info(`NATIVE_SESSION_REBUILT reason=${rebuildReason} ${request.plugin.id} ${stored.engineRef} -> ${handle.engineRef}`);
          }
        }
        const entry: LiveSession = { scope, id, lease, mountedSkills, contextDigest: opened.fingerprint, contextOutdated,
          ...(request.runId ? { runId: request.runId } : {}),
          leaseEntry, credential, handle, sandbox: opened.sandbox, exited: opened.exited, handoff: opened.handoff };
        this.live.set(sessionKey, entry);
        return entry;
      });
    } catch (error) {
      await this.closeResources(lease, sandbox, handle);
      throw error;
    }
  }

  /** The engine has taken the history handover into its context; later turns go without it. */
  handoffTaken(scope: Scope, id: string) {
    this.live.get(key(scope, id))!.handoff = undefined;
  }

  beginRun(scope: Scope, id: string, runId: string) {
    const entry = this.live.get(key(scope, id))!;
    entry.runId = runId;
    const directory = entry.sandbox.hostState;
    const temporary = path.join(directory, `.${activeRunFile}.${process.pid}`);
    writeFileSync(temporary, runId + "\n", { mode: 0o644 });
    renameSync(temporary, path.join(directory, activeRunFile));
  }

  endRun(scope: Scope, id: string) {
    const entry = this.live.get(key(scope, id));
    if (!entry) return;
    entry.runId = undefined;
    rmSync(path.join(entry.sandbox.hostState, activeRunFile), { force: true });
  }

  activeRunId(scope: Scope, id: string): string | undefined {
    return this.live.get(key(scope, id))?.runId;
  }

  callbackRun(scope: Scope, id: string, credential: string | undefined) {
    const entry = this.live.get(key(scope, id));
    const supplied = Buffer.from(credential ?? "");
    if (!entry || supplied.length !== entry.credential.length || !timingSafeEqual(entry.credential, supplied))
      throw new RuntimeError(401, "UNAUTHENTICATED", "Invalid session callback credential");
    if (!entry.runId)
      throw new RuntimeError(409, "RUN_CLOSED", "No active run accepts skill commands");
    return entry.runId;
  }

  async markContextOutdated(scope: Scope, id: string) {
    const sessionKey = key(scope, id);
    this.rebuildPending.set(sessionKey, (this.rebuildPending.get(sessionKey) ?? 0) + 1);
    const entry = this.live.get(sessionKey);
    if (!entry) return;
    if (entry.runId) {
      entry.contextOutdated = true;
      return;
    }
    await this.release(scope, id);
  }

  async settled(scope: Scope, run: Pick<RuntimeRun, "sessionId" | "channel">, hasQueuedRun: boolean) {
    const { sessionId: id, channel } = run;
    const entry = this.live.get(key(scope, id));
    if (!entry) return;
    if (entry.contextOutdated) {
      await this.release(scope, id).catch(this.onCloseError);
      return;
    }
    if (!channel || !isDirectUserRun(channel, id)) {
      // Delegated results release through the delivery notification, after the parent can read the result.
      if (!channel?.requestedBy && !hasQueuedRun) await this.release(scope, id).catch(this.onCloseError);
      return;
    }
    const timer = setTimeout(() => {
      void this.locked(scope, id, async () => {
        if (entry.idle === timer) await this.release(scope, id);
      }).catch(this.onCloseError);
    }, idleMs);
    entry.idle = timer.unref();
  }

  delivered(scope: Scope, id: string, runId: string, hasQueuedRun: () => Promise<boolean>) {
    return this.locked(scope, id, async () => {
      if (!this.live.has(key(scope, id))) return;
      const { activeRunId, latestRunId } = await this.store.session(scope, id);
      if (!activeRunId && latestRunId === runId && !(await hasQueuedRun())) await this.release(scope, id);
    }).catch(this.onCloseError);
  }

  async release(scope: Scope, id: string) {
    const sessionKey = key(scope, id);
    const entry = this.live.get(sessionKey);
    if (!entry) return;
    clearTimeout(entry.idle);
    entry.idle = undefined;
    this.live.delete(sessionKey);
    // A native session that never took its history handover is opened anew from the database next time.
    if (entry.handoff) this.rebuildPending.set(sessionKey, (this.rebuildPending.get(sessionKey) ?? 0) + 1);
    await this.closeResources(entry.lease, entry.sandbox, entry.handle);
  }

  async remove(scope: Scope, id: string) {
    this.rebuildPending.delete(key(scope, id));
    await this.store.deleteSession(scope, id, () => this.release(scope, id));
    await removeWorkerFiles(sessionSandboxDirectory(this.root, scope, id));
  }

  async releaseDomain(domainId: string) {
    const entries = [...this.live.values()].filter((entry) => entry.scope.domainId === domainId);
    const outcomes = await Promise.allSettled(entries.map(({ scope, id }) => this.release(scope, id)));
    for (const result of outcomes) {
      if (result.status === "rejected") this.onCloseError(result.reason);
    }
  }

  async close() {
    const outcomes = await Promise.allSettled([...this.live.values()].map(({ scope, id }) => this.release(scope, id)));
    for (const result of outcomes) {
      if (result.status === "rejected") this.onCloseError(result.reason);
    }
    if (this.callback) {
      const callback = await this.callback.catch(() => undefined);
      await callback?.close();
    }
  }

  private async closeResources(lease: ModelLease, sandbox?: OpenSessionSandbox, handle?: HarnessSession) {
    try {
      await handle?.close();
    } finally {
      try {
        await sandbox?.stop();
      } finally {
        await this.gateway.release(lease);
      }
    }
  }
}
