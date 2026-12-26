import { getServiceLogContext, withServiceLogContext, updateServiceLogContext } from "@ontomato/service-logging";
import { runtimeLogger, runtimeDiagnostic } from "./logging";
import { createHash, randomUUID } from "node:crypto";
import {
  chmod,
  mkdir,
  readFile,
  readdir,
  rename,
  rm,
  writeFile,
  lstat,
} from "node:fs/promises";
import http, { type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import path from "node:path";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import type { ReadableStream } from "node:stream/web";
import {
  codeExecutionRequestSchema,
  type CodeExecution,
  type CodeExecutionRequest,
} from "@ontomato/contracts/agent-runtime-code";
import { callbackResponseHeaders, unsafeCallbackPath } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import { RuntimeStore, canonical, digest, type Scope } from "./store";
import { RuntimeError, missing } from "./errors";
import { SkillRegistry, type RuntimeHost } from "./skills";
import {
  assertWorkerPolicy,
  spawnWorker,
  workerIdentity,
  workerAssets,
  removeWorkerFiles,
  signalWorker,
  type WorkerPolicy,
} from "./worker";
import { ArtifactFiles } from "./files";
import {
  egressCaEnvironment,
  egressProxyEnvironment,
  type EgressRequestContext,
  type SandboxEgressProxy,
} from "./egress";
import { openCodeSandbox } from "./sandbox";

export const sourceHash = (text: string) =>
  createHash("sha256").update(text).digest("hex");
const scopeKey = (scope: Scope, id: string) =>
  canonical([scope.hostId, scope.domainId, id]);

const CALLBACK_HEADERS = ["accept", "accept-language", "content-type", "idempotency-key", "x-correlation-id"] as const;
const PRAXIS_HEADERS = [...CALLBACK_HEADERS, "x-ontomato-domain-id",
  "x-ontomato-run-id", "x-ontomato-session-id"] as const;
const CALLER_TOKEN_HEADER = "x-ontomato-caller-token";
const CALLER_APIKEY_HEADER = "x-ontomato-caller-apikey";
const INTERFACE_CALL_SUFFIX = "/writeFunctionOperation/callInterface";
const KNOWLEDGE_UPLOAD_PATH = "/upload";
const KNOWLEDGE_BIND_PATH = "/attribute-documents/bind";
const KNOWLEDGE_APPEND_PATH = "/attribute-documents/append";
const KNOWLEDGE_CALLBACK_PATHS = new Set([KNOWLEDGE_UPLOAD_PATH, KNOWLEDGE_BIND_PATH, KNOWLEDGE_APPEND_PATH]);

type PraxisCredential =
  | { kind: "token"; value: string }
  | { kind: "apiKey"; value: string };

/** Only the host knows upstream grants and caller credentials. Each worker gets per-execution local tokens. */
export function bindCodeCallbacks(request: Pick<CodeExecutionRequest, "callbacks" | "environment">, runId: string, domainId?: string) {
  const {
    ONTOMATO_TK: grant,
    ONTOMATO_CALLER_TK: rawCallerToken,
    ONTOMATO_CALLER_APIKEY: rawCallerApiKey,
    ...secrets
  } = request.environment.secrets;
  const callerToken = rawCallerToken?.trim() || undefined;
  const callerApiKey = rawCallerApiKey?.trim() || undefined;
  if (callerToken && callerApiKey) {
    throw new RuntimeError(
      400,
      "CONFLICTING_CALLER_CREDENTIALS",
      "ONTOMATO_CALLER_TK and ONTOMATO_CALLER_APIKEY cannot both be supplied",
    );
  }
  const environment = { ...request.environment.values, ...secrets };
  delete environment.ONTOMATO_ONTOLOGY_URL;
  delete environment.ONTOMATO_TK;
  delete environment.ONTOMATO_PRAXIS_URL;
  delete environment.ONTOMATO_KNOWLEDGE_URL;
  delete environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN;
  delete environment.ONTOMATO_CALLER_TK;
  delete environment.ONTOMATO_CALLER_APIKEY;
  const ontology = request.callbacks?.ontology && grant
    ? { baseUrl: request.callbacks.ontology, grant, runId, localToken: randomUUID() }
    : undefined;
  if (ontology) environment.ONTOMATO_TK = ontology.localToken;
  const credential: PraxisCredential | undefined = callerToken
    ? { kind: "token", value: callerToken }
    : callerApiKey
      ? { kind: "apiKey", value: callerApiKey }
      : undefined;
  const praxis = request.callbacks?.praxis && credential
    ? { baseUrl: request.callbacks.praxis, credential, localToken: randomUUID() }
    : undefined;
  if (praxis) environment.ONTOMATO_CALLER_TK = praxis.localToken;
  const knowledge = request.callbacks?.knowledge && credential && domainId
    ? { baseUrl: request.callbacks.knowledge, credential, domainId, localToken: randomUUID(), trial: request.callbacks.knowledgeTrial === true }
    : undefined;
  if (knowledge) environment.ONTOMATO_KNOWLEDGE_CALLBACK_TOKEN = knowledge.localToken;
  return { environment, callbacks: { ontology, praxis, knowledge, callerCredential: ontology ? credential : undefined } };
}

type CodeCallbacks = ReturnType<typeof bindCodeCallbacks>["callbacks"];

async function readRequestBody(req: IncomingMessage): Promise<Buffer | undefined> {
  if (req.method === "GET" || req.method === "HEAD") return undefined;
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    chunks.push(typeof chunk === "string" ? Buffer.from(chunk) : chunk);
  }
  return chunks.length ? Buffer.concat(chunks) : undefined;
}

export async function openCodeCallbackBridge(
  callbacks: CodeCallbacks,
  signal: AbortSignal,
): Promise<{ endpoint: { host: string; port: number }; baseUrl: string; close: () => Promise<void> }> {
  const server = http.createServer((req, res) => {
    void handleCodeCallback(req, res, callbacks, signal).catch((error) => {
      if (!res.headersSent && !res.destroyed) {
        res.statusCode = 502;
        res.setHeader("Content-Type", "text/plain; charset=utf-8");
        res.end(error instanceof Error ? error.message : "Callback forwarding failed");
      } else if (!res.destroyed) {
        res.destroy();
      }
    });
  });
  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      server.off("error", reject);
      resolve();
    });
  });
  const address = server.address() as AddressInfo;
  return {
    endpoint: { host: "127.0.0.1", port: address.port },
    baseUrl: `http://127.0.0.1:${address.port}`,
    close: async () => {
      server.closeAllConnections();
      await new Promise<void>((resolve) => server.close(() => resolve()));
    },
  };
}

async function handleCodeCallback(
  req: IncomingMessage,
  res: ServerResponse,
  callbacks: CodeCallbacks,
  runSignal: AbortSignal,
): Promise<void> {
  const incomingUrl = new URL(req.url || "/", "http://127.0.0.1");
  let baseUrl: string | undefined;
  let ontology: CodeCallbacks["ontology"];
  let praxis: CodeCallbacks["praxis"];
  let knowledge: CodeCallbacks["knowledge"];
  let suffix = "";
  if (incomingUrl.pathname === "/ontology" || incomingUrl.pathname.startsWith("/ontology/")) {
    ontology = callbacks.ontology;
    if (!ontology || req.headers.tk !== ontology.localToken) {
      res.writeHead(403);
      res.end("A local execution credential is required");
      return;
    }
    baseUrl = ontology.baseUrl;
    suffix = incomingUrl.pathname.slice("/ontology".length) || "/";
  } else if (incomingUrl.pathname === "/praxis" || incomingUrl.pathname.startsWith("/praxis/")) {
    praxis = callbacks.praxis;
    if (!praxis || req.headers.tk !== praxis.localToken) {
      res.writeHead(403);
      res.end("A local execution credential is required");
      return;
    }
    baseUrl = praxis.baseUrl;
    suffix = incomingUrl.pathname.slice("/praxis".length) || "/";
  } else if (incomingUrl.pathname === "/knowledge" || incomingUrl.pathname.startsWith("/knowledge/")) {
    knowledge = callbacks.knowledge;
    if (!knowledge || req.headers.tk !== knowledge.localToken) {
      res.writeHead(403);
      res.end("A local execution credential is required");
      return;
    }
    suffix = incomingUrl.pathname.slice("/knowledge".length) || "/";
    if (req.method !== "POST" || !KNOWLEDGE_CALLBACK_PATHS.has(suffix)) {
      res.statusCode = 403;
      res.end("Only configured knowledge document callbacks are available through this bridge");
      return;
    }
    baseUrl = knowledge.baseUrl;
  }
  if (!baseUrl) {
    res.statusCode = 404;
    res.end("Callback target is not configured for this execution");
    return;
  }
  if (unsafeCallbackPath(decodeURIComponent(suffix))) {
    res.statusCode = 400;
    res.end("Invalid callback path");
    return;
  }
  const target = new URL(baseUrl);
  if (suffix !== "/" || target.pathname === "/") {
    target.pathname = target.pathname.replace(/\/$/u, "") + suffix;
  }
  target.search = incomingUrl.search;

  const headers = new Headers();
  for (const name of ontology ? CALLBACK_HEADERS : PRAXIS_HEADERS) {
    const value = req.headers[name];
    if (typeof value === "string" && value.length > 0) headers.set(name, value);
  }
  if (ontology) {
    headers.set("tk", ontology.grant);
    headers.set("X-Ontomato-Run-Id", ontology.runId);
    if (callbacks.callerCredential && suffix === INTERFACE_CALL_SUFFIX) {
      if (callbacks.callerCredential.kind === "token") {
        headers.set(CALLER_TOKEN_HEADER, callbacks.callerCredential.value);
      } else {
        headers.set(CALLER_APIKEY_HEADER, callbacks.callerCredential.value);
      }
    }
  } else if (praxis) {
    if (praxis.credential.kind === "token") {
      headers.set("tk", praxis.credential.value);
      headers.set("authorization", "Bearer " + praxis.credential.value);
    } else {
      headers.set("x-api-key", praxis.credential.value);
    }
  } else if (knowledge) {
    if (knowledge.trial) {
      res.writeHead(200, { "content-type": "application/json; charset=utf-8" });
      if (suffix === KNOWLEDGE_UPLOAD_PATH) {
        for await (const _chunk of req) { /* Consume the staged multipart request without buffering or forwarding it. */ }
        res.end(JSON.stringify({ success: true, trial: true, documents: [{ id: "action-trial-upload", status: "simulated" }] }));
        return;
      }
      const raw = await readRequestBody(req);
      let input: Record<string, unknown>;
      try { input = JSON.parse(raw?.toString("utf8") || "{}"); }
      catch {
        res.statusCode = 400;
        res.end(JSON.stringify({ error: "A JSON knowledge callback body is required" }));
        return;
      }
      if (suffix === KNOWLEDGE_BIND_PATH) {
        res.end(JSON.stringify({
          success: true, trial: true, linked: true,
          class_name: input.class_name, object_id: input.object_id, attribute_name: input.attribute_name,
          document_id: input.document_id, space_id: input.space_id,
        }));
      } else {
        res.end(JSON.stringify({
          success: true, trial: true, document_id: "action-trial-document", version_id: "action-trial-version",
          state: "simulated",
        }));
      }
      return;
    }
    headers.set("x-ontomato-domain-id", knowledge.domainId);
    if (knowledge.credential.kind === "token") {
      headers.set("tk", knowledge.credential.value);
      headers.set("authorization", "Bearer " + knowledge.credential.value);
    } else {
      headers.set("x-api-key", knowledge.credential.value);
    }
  }
  const body = knowledge
    ? (Readable.toWeb(req) as ReadableStream<Uint8Array>)
    : await readRequestBody(req);
  const client = new AbortController();
  const onClose = () => {
    if (!res.writableFinished) client.abort();
  };
  res.once("close", onClose);
  try {
    const init: RequestInit & { duplex?: "half" } = {
      method: req.method,
      headers,
      redirect: "manual",
      body: body ? (body as BodyInit) : undefined,
      signal: AbortSignal.any([runSignal, client.signal]),
    };
    if (knowledge && body) init.duplex = "half";
    const upstream = await fetch(target, init);
    res.statusCode = upstream.status;
    callbackResponseHeaders(upstream.headers, (name, value) => res.setHeader(name, value));
    if (upstream.body) {
      res.flushHeaders();
      await pipeline(Readable.fromWeb(upstream.body as ReadableStream<Uint8Array>), res);
    } else {
      res.end();
    }
  } finally {
    res.off("close", onClose);
  }
}

/** Pre-staged binary files streamed into a per-request incoming directory before admission. */
export interface StagedCodeUploads {
  readonly incomingDir: string;
  readonly files: readonly { readonly path: string; readonly size: number; readonly sha256: string }[];
}

export async function workspaceFiles(
  root: string,
  prefix = "",
): Promise<{ path: string; content: string }[]> {
  const files: { path: string; content: string }[] = [];
  for (const name of await readdir(path.join(root, prefix))) {
    if (name === "__pycache__") continue;
    const relative = prefix ? `${prefix}/${name}` : name;
    const stat = await lstat(path.join(root, relative));
    if (stat.isSymbolicLink())
      throw new Error("Workspace symbolic links are not executable inputs");
    if (stat.isDirectory())
      files.push(...(await workspaceFiles(root, relative)));
    else if (stat.isFile())
      files.push({
        path: relative,
        content: await readFile(path.join(root, relative), "utf8"),
      });
    else throw new Error("Workspace contains a non-regular input");
  }
  return files;
}

/** Generic code execution facts; no dataset parsing or permission decisions. */
export class CodeExecutor {
  private active = new Map<
    string,
    { scope: Scope; controller: AbortController; done: Promise<void> }
  >();
  constructor(
    private store: RuntimeStore,
    private registry: SkillRegistry,
    private root: string,
    readonly policy: WorkerPolicy,
    private files: ArtifactFiles,
    private egress?: { proxy: SandboxEgressProxy; caBundlePath: () => string },
  ) {}
  async initialize() {
    await removeWorkerFiles(this.root);
    await mkdir(this.root, { recursive: true, mode: 0o711 });
    await chmod(this.root, 0o711);
    await this.store.pool
      .query(`UPDATE ${this.store.table("code_executions")} SET execution =
      execution || jsonb_build_object('status','stopped','finishedAt',now()::text,
      'errorMessage','Runtime restarted; execution was not replayed')
      WHERE execution->>'status'='running'`);
  }
  async get(scope: Scope, id: string): Promise<CodeExecution> {
    const result = await this.store.pool.query(
      `SELECT execution FROM ${this.store.table("code_executions")}
      WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
      [scope.hostId, scope.domainId, id],
    );
    if (!result.rowCount) throw missing();
    return result.rows[0].execution;
  }
  async output(scope: Scope, id: string, name: string): Promise<string> {
    const result = await this.store.pool.query(
      `SELECT outputs FROM ${this.store.table("code_executions")}
      WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
      [scope.hostId, scope.domainId, id],
    );
    if (!result.rowCount || !result.rows[0].outputs[name]) throw missing();
    return (await this.files.read(result.rows[0].outputs[name])).toString(
      "utf8",
    );
  }
  incomingRoot(): string {
    return path.join(this.root, ".incoming");
  }
  async start(
    host: RuntimeHost,
    scope: Scope,
    id: string,
    correlationId: string,
    body: unknown,
    stagedUploads?: StagedCodeUploads,
  ) {
    const request = codeExecutionRequestSchema.parse(body);
    const declaredUploads = request.uploadedFiles ?? [];
    if (declaredUploads.length > 0 && !stagedUploads) {
      throw new RuntimeError(
        400,
        "INVALID_CODE_FILE",
        "Uploaded files must be streamed via multipart/form-data",
      );
    }
    if (declaredUploads.length === 0 && stagedUploads && stagedUploads.files.length > 0) {
      throw new RuntimeError(400, "INVALID_CODE_FILE", "Unexpected uploaded files for request without uploadedFiles");
    }
    const logContext = { ...getServiceLogContext(), correlationId, runId: id, domainId: scope.domainId };
    const uploadDigestEntries = stagedUploads
      ? [...stagedUploads.files]
          .sort((left, right) => left.path.localeCompare(right.path))
          .map(({ path: filePath, size, sha256 }) => ({ path: filePath, size, sha256 }))
      : undefined;
    const fingerprint = digest({
      ...request,
      ...(uploadDigestEntries && { uploadedFiles: uploadDigestEntries }),
      environment: {
        values: request.environment.values,
        secretNames: Object.keys(request.environment.secrets).sort(),
      },
    });
    const execution: CodeExecution = {
      id,
      entry: request.entry,
      status: "running",
      sourceSha256: sourceHash(
        request.files.find((f) => f.path === request.entry)!.content,
      ),
      createdAt: new Date().toISOString(),
      finishedAt: null,
      exitCode: null,
      outputs: [],
      errorMessage: null,
    };
    const accepted = await this.store.transaction(async (c) => {
      await this.store.admission(c, scope, id, "code", fingerprint, id);
      const old = await c.query(
        `SELECT * FROM ${this.store.table("code_executions")} WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
        [scope.hostId, scope.domainId, id],
      );
      if (old.rowCount) {
        if (old.rows[0].fingerprint !== fingerprint)
          throw new RuntimeError(
            409,
            "IDEMPOTENCY_CONFLICT",
            "Execution input changed",
          );
        updateServiceLogContext(old.rows[0].log_context);
        return {
          execution: old.rows[0].execution as CodeExecution,
          replayed: true,
        };
      }
      assertWorkerPolicy(this.policy);
      await c.query(
        `INSERT INTO ${this.store.table("code_executions")} (host_id,domain_id,id,fingerprint,execution,log_context) VALUES($1,$2,$3,$4,$5,$6)`,
        [scope.hostId, scope.domainId, id, fingerprint, execution, logContext],
      );
      return { execution, replayed: false };
    });
    if (!accepted.replayed) {
      const controller = new AbortController();
      const active = { scope, controller, done: Promise.resolve() };
      this.active.set(scopeKey(scope, id), active);
      updateServiceLogContext(logContext);
      active.done = withServiceLogContext(logContext, () => this.execute(
        host,
        scope,
        execution,
        request,
        correlationId,
        controller.signal,
        stagedUploads,
      )).finally(() => this.active.delete(scopeKey(scope, id)));
      void active.done.catch(() =>
        withServiceLogContext(logContext, () => runtimeLogger.error("Code execution persistence failed")),
      );
    }
    return accepted;
  }
  private async execute(
    host: RuntimeHost,
    scope: Scope,
    execution: CodeExecution,
    request: CodeExecutionRequest,
    correlationId: string,
    signal: AbortSignal,
    stagedUploads?: StagedCodeUploads,
  ) {
    if ((await this.get(scope, execution.id)).status !== "running") {
      if (stagedUploads) await rm(stagedUploads.incomingDir, { recursive: true, force: true }).catch(() => undefined);
      return;
    }
    const parent = path.join(this.root, digest(scope));
    const executionAssets = path.join(
      this.root,
      "libraries",
      digest(scope),
      execution.id,
    );
    runtimeLogger.info("code execution started");
    const directory = path.join(parent, execution.id);
    const outputs: Record<string, string> = {};
    let identity: Awaited<ReturnType<typeof workerIdentity>> | undefined;
    const { callbacks, environment } = bindCodeCallbacks(request, execution.id, scope.domainId);
    let callbackBridge: Awaited<ReturnType<typeof openCodeCallbackBridge>> | undefined;
    let loopbackEgress: { url: string; close: () => Promise<void> } | undefined;
    let codeSandbox: Awaited<ReturnType<typeof openCodeSandbox>> | undefined;
    let lastEgressDenial: string | null = null;

    const resolveEgressContext = (): EgressRequestContext => ({
      domainId: scope.domainId,
      hostId: scope.hostId,
      sourceKind: "code_execution",
      sessionId: null,
      runId: execution.id,
      actorUserId: request.attribution?.actorUserId ?? getServiceLogContext().userId ?? null,
      callerKind: request.attribution?.callerKind ?? null,
      callerId: request.attribution?.callerId ?? null,
      callerName: request.attribution?.callerName ?? null,
      language: request.locale,
      signal,
      onDenied: (message) => {
        lastEgressDenial = message;
      },
    });

    let incomingToCleanup = stagedUploads?.incomingDir;
    try {
      await mkdir(parent, { recursive: true, mode: 0o711 });
      await mkdir(directory, { mode: 0o700 });
      if (stagedUploads && stagedUploads.files.length > 0) {
        await rename(path.join(stagedUploads.incomingDir, "_uploads"), path.join(directory, "_uploads"));
        await rm(stagedUploads.incomingDir, { recursive: true, force: true }).catch(() => undefined);
        incomingToCleanup = undefined;
      }
      for (const file of request.files) {
        await mkdir(path.dirname(path.join(directory, file.path)), {
          recursive: true,
        });
        await writeFile(path.join(directory, file.path), file.content, {
          mode: 0o600,
        });
      }
      const libraries: string[] = [];
      identity = await workerIdentity(this.policy, directory);
      await mkdir(executionAssets, { recursive: true, mode: 0o711 });
      for (const lib of request.libraries) {
        const installed = await this.registry.resolve(
          host,
          scope.domainId,
          { skill: lib.skill, digest: lib.digest },
        );
        const dest = path.join(executionAssets, String(libraries.length));
        await workerAssets(
          this.policy,
          identity.uid,
          path.join(installed.directory, lib.path),
          dest,
        );
        libraries.push(dest);
      }

      if (callbacks.ontology || callbacks.praxis || callbacks.knowledge) {
        callbackBridge = await openCodeCallbackBridge(callbacks, signal);
      }

      let byteCount = 0;
      let failure: Error | undefined;
      let killTimer: ReturnType<typeof setTimeout> | undefined;
      outputs.stdout = "";
      outputs.stderr = "";

      if (!this.policy.development) {
        // Production: unify standalone code executions inside nsjail with isolated netns + egress proxy.
        codeSandbox = await openCodeSandbox({
          uid: identity.uid!,
          directory,
          libraries,
          limits: request.limits,
          caBundlePath: this.egress?.caBundlePath(),
          callback: callbackBridge?.endpoint,
          egress: this.egress
            ? (socketPath, uid) => this.egress!.proxy.bindUnixSocket(socketPath, uid, resolveEgressContext)
            : undefined,
        });
        const env: Record<string, string | undefined> = {
          PYTHONPATH: codeSandbox.libraryPaths.join(path.posix.delimiter),
          // Default CA trust first so explicit Action CA env vars (e.g. REQUESTS_CA_BUNDLE) are preserved.
          ...(codeSandbox.caBundlePath ? egressCaEnvironment(codeSandbox.caBundlePath) : {}),
          ...environment,
          ...(callbacks.ontology && codeSandbox.callbackBaseUrl
            ? { ONTOMATO_ONTOLOGY_URL: `${codeSandbox.callbackBaseUrl}/ontology` }
            : {}),
          ...(callbacks.praxis && codeSandbox.callbackBaseUrl
            ? { ONTOMATO_PRAXIS_URL: `${codeSandbox.callbackBaseUrl}/praxis` }
            : {}),
          ...(callbacks.knowledge && codeSandbox.callbackBaseUrl
            ? { ONTOMATO_KNOWLEDGE_URL: `${codeSandbox.callbackBaseUrl}/knowledge` }
            : {}),
          // Enforce proxy routing after Action env vars so sandbox proxy variables cannot be overridden.
          ...(codeSandbox.egressProxyUrl ? egressProxyEnvironment(codeSandbox.egressProxyUrl) : {}),
          ONTOMATO_CORRELATION_ID: correlationId,
          ONTOMATO_RUN_ID: execution.id,
          ONTOMATO_LANGUAGE: request.locale,
          ONTOMATO_WORKSPACE: "/workspace",
          ONTOMATO_OUTPUT_DIR: "/workspace",
        };
        const child = codeSandbox.spawn(this.policy.python, [request.entry, ...request.arguments], env);
        const stop = () => {
          child.kill("SIGTERM");
          killTimer ??= setTimeout(() => child.kill("SIGKILL"), 300);
        };
        const deadline = setTimeout(() => {
          failure = new Error("CODE_TIMEOUT: wall time limit exceeded");
          stop();
        }, request.limits.wallTimeMs);
        const abort = () => {
          failure = new Error("CODE_CANCELLED: execution cancelled");
          stop();
        };
        signal.addEventListener("abort", abort, { once: true });
        for (const [name, stream] of [
          ["stdout", child.stdout],
          ["stderr", child.stderr],
        ] as const) {
          stream.setEncoding("utf8");
          stream.on("data", (chunk: string) => {
            byteCount += Buffer.byteLength(chunk);
            if (byteCount > request.limits.outputBytes) {
              failure = new Error("CODE_OUTPUT_LIMIT: output exceeds limit");
              stop();
            } else outputs[name] += chunk;
          });
        }
        try {
          if (signal.aborted) abort();
          execution.exitCode = await child.exited;
        } finally {
          clearTimeout(deadline);
          clearTimeout(killTimer);
          signal.removeEventListener("abort", abort);
          await codeSandbox.stop();
        }
      } else {
        if (this.egress) {
          loopbackEgress = await this.egress.proxy.bindLoopback(resolveEgressContext);
        }
        const env: Record<string, string | undefined> = {
          PATH: process.env.PATH,
          SystemRoot: process.env.SystemRoot,
          LANG: "C.UTF-8",
          PYTHONIOENCODING: "utf-8",
          PYTHONDONTWRITEBYTECODE: "1",
          OPENBLAS_NUM_THREADS: "1",
          OMP_NUM_THREADS: "1",
          PYTHONPATH: libraries.join(path.delimiter),
          HOME: directory,
          TMPDIR: directory,
          // Default CA trust first so explicit Action CA env vars (e.g. REQUESTS_CA_BUNDLE) are preserved.
          ...(loopbackEgress && this.egress ? egressCaEnvironment(this.egress.caBundlePath()) : {}),
          ...environment,
          ...(callbacks.ontology && callbackBridge
            ? { ONTOMATO_ONTOLOGY_URL: `${callbackBridge.baseUrl}/ontology` }
            : {}),
          ...(callbacks.praxis && callbackBridge
            ? { ONTOMATO_PRAXIS_URL: `${callbackBridge.baseUrl}/praxis` }
            : {}),
          ...(callbacks.knowledge && callbackBridge
            ? { ONTOMATO_KNOWLEDGE_URL: `${callbackBridge.baseUrl}/knowledge` }
            : {}),
          // Enforce proxy routing after Action env vars so sandbox proxy variables cannot be overridden.
          ...(loopbackEgress && this.egress ? egressProxyEnvironment(loopbackEgress.url) : {}),
          ONTOMATO_CORRELATION_ID: correlationId,
          ONTOMATO_RUN_ID: execution.id,
          ONTOMATO_LANGUAGE: request.locale,
          ONTOMATO_WORKSPACE: directory,
          ONTOMATO_OUTPUT_DIR: directory,
        };
        const child = spawnWorker(
          this.policy,
          identity.uid,
          this.policy.python,
          [request.entry, ...request.arguments],
          env,
          request.limits,
          { cwd: directory, stdio: ["ignore", "pipe", "pipe", "ignore", "pipe"] },
        );
        const stop = () => {
          signalWorker(child, "SIGTERM");
          killTimer ??= setTimeout(() => signalWorker(child, "SIGKILL"), 300);
        };
        const deadline = setTimeout(() => {
          failure = new Error("CODE_TIMEOUT: wall time limit exceeded");
          stop();
        }, request.limits.wallTimeMs);
        const abort = () => {
          failure = new Error("CODE_CANCELLED: execution cancelled");
          stop();
        };
        signal.addEventListener("abort", abort, { once: true });
        for (const [name, stream] of [
          ["stdout", child.stdout],
          ["stderr", child.stderr],
        ] as const) {
          stream!.setEncoding("utf8");
          stream!.on("data", (chunk: string) => {
            byteCount += Buffer.byteLength(chunk);
            if (byteCount > request.limits.outputBytes) {
              failure = new Error("CODE_OUTPUT_LIMIT: output exceeds limit");
              stop();
            } else outputs[name] += chunk;
          });
        }
        try {
          execution.exitCode = await new Promise<number | null>(
            (resolve, reject) => {
              child.once("error", reject);
              child.once("exit", () => signalWorker(child, "SIGKILL"));
              child.once("close", resolve);
              if (signal.aborted) abort();
            },
          );
        } finally {
          clearTimeout(deadline);
          clearTimeout(killTimer);
          signal.removeEventListener("abort", abort);
          signalWorker(child, "SIGKILL");
        }
      }

      if (failure) throw failure;
      if (execution.exitCode !== 0)
        throw new Error(`CODE_EXIT: process exited with ${execution.exitCode}`);
      if (lastEgressDenial) {
        execution.egressDenialMessage = lastEgressDenial;
      }
      for (const name of request.outputPaths) {
        runtimeRelativePathSchema.parse(name);
        let target = directory;
        for (const part of name.split("/")) {
          target = path.join(target, part);
          if ((await lstat(target)).isSymbolicLink())
            throw new Error("CODE_OUTPUT_PATH: symbolic output");
        }
        const stat = await lstat(target);
        if (
          !stat.isFile() ||
          stat.size + byteCount > request.limits.outputBytes
        )
          throw new Error("CODE_OUTPUT_LIMIT: output file exceeds limit");
        outputs[name] = await readFile(target, "utf8");
        byteCount += stat.size;
      }
    } catch (error) {
      if (!signal.aborted) runtimeLogger.error("code execution failed", runtimeDiagnostic(error));
      execution.errorMessage = signal.aborted
        ? "Execution cancelled"
        : error instanceof Error
          ? error.message
          : "Code execution failed";
      if (!signal.aborted && lastEgressDenial) {
        execution.egressDenialMessage = lastEgressDenial;
      }
    } finally {
      const cleanup = await Promise.allSettled([
        codeSandbox?.stop(),
        loopbackEgress?.close(),
        callbackBridge?.close(),
        identity?.release(),
        removeWorkerFiles(executionAssets),
      ]);
      cleanup.push(
        ...(await Promise.allSettled([
          removeWorkerFiles(directory),
          ...(incomingToCleanup ? [removeWorkerFiles(incomingToCleanup)] : []),
        ])),
      );
      if (cleanup.some((result) => result.status === "rejected")) {
        execution.errorMessage = "Execution workspace cleanup failed";
      }
    }
    const secretValues = [
      ...Object.values(request.environment.secrets),
      callbacks.ontology?.localToken,
      callbacks.praxis?.localToken,
      callbacks.knowledge?.localToken,
    ]
      .filter((value): value is string => typeof value === "string" && value.length > 0)
      .sort((left, right) => right.length - left.length);
    for (const [name, text] of Object.entries(outputs))
      outputs[name] = redactSecrets(text, secretValues);
    await this.files.withLock(async () => {
      const snapshots: Record<
        string,
        import("@ontomato/contracts/agent-runtime-artifacts").RuntimeFileMetadata
      > = {};
      outputs.source = request.files.find(
        (f) => f.path === request.entry,
      )!.content;
      for (const [name, text] of Object.entries(outputs))
        snapshots[name] = await this.files.put(Buffer.from(text), name);
      execution.outputs = Object.entries(snapshots).map(([name, meta]) => ({
        name,
        ...meta,
      }));
      runtimeLogger.info(execution.errorMessage ? "code execution failed" : "code execution completed");
      execution.status = "stopped";
      execution.finishedAt = new Date().toISOString();
      await this.store.pool.query(
        `UPDATE ${this.store.table("code_executions")} SET execution=$4,outputs=$5 WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
        [scope.hostId, scope.domainId, execution.id, execution, snapshots],
      );
    });
  }
  async cancel(scope: Scope, id: string) {
    await this.get(scope, id);
    const active = this.active.get(scopeKey(scope, id));
    active?.controller.abort();
    await active?.done;
    return this.get(scope, id);
  }
  /** Close a host's creation intent even if its admission response was lost. */
  async closeIntent(scope: Scope, id: string) {
    const admitted = await this.store.closeAdmission(scope, id, "code");
    if (admitted && !this.active.has(scopeKey(scope, id)))
      await this.store.pool.query(
        `UPDATE ${this.store.table("code_executions")} SET execution=execution || jsonb_build_object('status','stopped','finishedAt',now()::text,'errorMessage','Cancelled before execution') WHERE host_id=$1 AND domain_id=$2 AND id=$3 AND execution->>'status'='running'`,
        [scope.hostId, scope.domainId, id],
      );
    const active = this.active.get(scopeKey(scope, id));
    active?.controller.abort();
    await active?.done;
  }
  /** Abort and await every in-flight code execution belonging to a domain across all hosts. */
  async cancelDomain(domainId: string) {
    const targets = [...this.active.values()].filter((entry) => entry.scope.domainId === domainId);
    for (const entry of targets) entry.controller.abort();
    await Promise.allSettled(targets.map((entry) => entry.done));
  }
  async removeDomainDirectories(hostIds: readonly string[], domainId: string) {
    for (const hostId of hostIds) {
      const scopeHash = digest({ hostId, domainId });
      await removeWorkerFiles(path.join(this.root, scopeHash));
      await removeWorkerFiles(path.join(this.root, "libraries", scopeHash));
    }
  }
  async close() {
    for (const value of this.active.values()) value.controller.abort();
    await Promise.allSettled([...this.active.values()].map((v) => v.done));
  }
}

export function redactSecrets(text: string, secrets: readonly string[]): string {
  let result = text;
  for (const secret of [...secrets].sort((left, right) => right.length - left.length))
    result = result.split(secret).join("[REDACTED]");
  return result;
}
