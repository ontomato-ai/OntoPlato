import { agentSessionNoticeRequestSchema, agentUserQuestionRequestSchema } from "@ontomato/contracts/agent-user-questions";
import { presentationBindingSchema } from "@ontomato/contracts/agent-presentation";
import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { agentInputSchema, agentRunContextSchema, agentRefSchema, agentActorRefSchema,agentChannelCommandSchema,agentAuthoritySchema,agentCredentialSchema } from "@ontomato/contracts/agent-channel";
import { workspaceRouter, workspaceOwner } from "./workspace-http";
import { runtimeCreateSessionRequestSchema } from "@ontomato/contracts/agent-runtime";
import { sessionHistoryQuerySchema } from "@ontomato/contracts/session-history";
import { runtimeHistoryQuerySchema } from "@ontomato/contracts/agent-runtime-history";
import { correlationId, withServiceLogContext, updateServiceLogContext, getServiceLogContext, LogQueryError } from "@ontomato/service-logging";
import { serviceLogIdentitySchema } from "@ontomato/contracts/service-logging";
import { runtimeLogger, runtimeDiagnostic } from "./logging";
import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { createWriteStream } from "node:fs";
import { mkdir, rm } from "node:fs/promises";
import path from "node:path";
import express, {
  type Request,
  type Response,
  type NextFunction,
} from "express";
import { z } from "zod";
import { codeExecutionRequestSchema, codeExecutionUploadMaxBytes } from "@ontomato/contracts/agent-runtime-code";
import { parseMultipartStream } from "./multipart";
import {
  runtimeAdmissionHeadersSchema,
  runtimeServiceHeadersSchema,
  runtimeRequestHeadersSchema,
  runtimeEventSubscriptionSchema,
  runtimeSessionStatusesRequestSchema,
  runtimeRunMessagesRequestSchema,
  runtimeRunMessageSearchRequestSchema,
  runtimeRunStatusQuerySchema,
} from "@ontomato/contracts/agent-runtime";
import { runtimeIdSchema } from "@ontomato/contracts/agent-runtime-values";
import type {
  RuntimeSessionRunFrame,
  RuntimeStreamFrame,
} from "@ontomato/contracts/agent-runtime-events";
import { AgentRuntime } from "./runtime";
import { RuntimeError } from "./errors";
import { EMBEDDING_MAX_BATCH_SIZE } from "./gateway-client";
import { chatModelSelectionCheckRequestSchema, reasoningSelectionSchema } from "@ontomato/contracts/model-settings";
import { runtimeEmbeddingsRequestSchema } from "@ontomato/contracts/runtime-embeddings";
import { litellmEntry } from "./model";
import { modelCallStatsQuerySchema } from "@ontomato/contracts/model-call-usage";
import { userAttachmentSchema } from "@ontomato/contracts/user-attachments";
import {
  ENGINE_PLUGIN_MAX_PACKAGE_BYTES,
  RUNTIME_ENGINE_PLUGIN_PATHS,
  enginePluginTransferQuerySchema,
  enginePluginUninstallPreflightRequestSchema,
  enginePluginUninstallRequestSchema,
  type EnginePluginTransferQuery,
} from "@ontomato/contracts/execution-engine-plugins";
import { canManageEnginePlugins } from "./skills";

const sessionFileUploadSchema = z.object({ bytes: z.string() }).strict();
const userAttachmentUploadSchema = z.object({ name: z.string(), bytes: z.string() }).strict();
/** The bytes of canonical base64 (no whitespace, exact padding), else null. */
function canonicalBase64(encoded: string) {
  if (encoded.length % 4 !== 0) return null;
  const bytes = Buffer.from(encoded, "base64");
  return bytes.toString("base64") === encoded ? bytes : null;
}
const domainIdParamSchema = z
  .string()
  .min(1)
  .max(256)
  .refine((value) => !/[\0/\\\r\n]/.test(value) && value !== "." && value !== "..", "Invalid domainId");

function readEventSubscription(query: Request["query"]) {
  const { afterSeq } = query;
  return runtimeEventSubscriptionSchema.parse({
    ...query,
    afterSeq: typeof afterSeq === "string" && afterSeq.trim() !== "" ? Number(afterSeq) : afterSeq,
  });
}

/** A one-second PCM sample verifies the transcription endpoint without sending user audio. */
function silentTestWav(): string {
  const pcmBytes = 32_000;
  const wav = Buffer.alloc(44 + pcmBytes);
  wav.write("RIFF", 0);
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(1, 22);
  wav.writeUInt32LE(16_000, 24);
  wav.writeUInt32LE(pcmBytes, 28);
  wav.writeUInt16LE(2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(pcmBytes, 40);
  return wav.toString("base64");
}

export function createRuntimeHttp(runtime: AgentRuntime) {
  const app = express();
  app.disable("x-powered-by");
  app.use((req, res, next) => {
    const context = { correlationId: correlationId(req.header("X-Correlation-Id")) };
    res.setHeader("X-Correlation-Id", context.correlationId);
    withServiceLogContext(context, () => {
      const attribution = getServiceLogContext(), started = performance.now();
      res.once("close", () => {
        if (req.path === "/health" || req.path === "/v1/logs") return;
        withServiceLogContext(attribution, () => runtimeLogger.http({
          level: "info", message: "request completed", method: req.method, path: req.path, status: res.headersSent ? res.statusCode : null,
          durationMs: Math.floor(performance.now() - started), outcome: !res.writableFinished ? "cancelled" : res.statusCode >= 400 ? "failure" : "success",
        }));
      });
      next();
    });
  });
  const identity = (req: Request) => {
    if (
      typeof req.headers.authorization !== "string" ||
      !/^Bearer \S+$/.test(req.headers.authorization)
    )
      throw new RuntimeError(
        401,
        "UNAUTHENTICATED",
        "Host service credential is required",
      );
    const headers = runtimeServiceHeadersSchema.parse(req.headers);
    const supplied = Buffer.from(headers.authorization.slice(7));
    const host = runtime.options.hosts.find((h) => {
      const expected = Buffer.from(h.token);
      return (
        expected.length === supplied.length &&
        timingSafeEqual(expected, supplied)
      );
    });
    if (!host)
      throw new RuntimeError(
        401,
        "UNAUTHENTICATED",
        "Invalid host service credential",
      );
    const user = serviceLogIdentitySchema.safeParse(req.header("X-Ontomato-User-Id"));
    updateServiceLogContext({ correlationId: headers["x-correlation-id"], userId: user.success ? user.data : null });
    for (const [field, header] of [["runId", "X-Ontomato-Run-Id"], ["sessionId", "X-Ontomato-Session-Id"]] as const) {
      const parsed = serviceLogIdentitySchema.safeParse(req.header(header));
      updateServiceLogContext({ [field]: parsed.success ? parsed.data : null });
    }
    return { host, correlationId: headers["x-correlation-id"] };
  };
  const scope = (req: Request) => {
    const { host, correlationId } = identity(req);
    const headers = runtimeRequestHeadersSchema.parse(req.headers);
    runtime.assertDomainNotDeleting?.(headers["x-domain-id"]);
    updateServiceLogContext({ domainId: headers["x-domain-id"] });
    return {
      host,
      correlationId,
      scope: { hostId: host.id, domainId: headers["x-domain-id"] },
    };
  };
  const route =
    (fn: (req: Request, res: Response) => Promise<void>) =>
    (req: Request, res: Response, next: NextFunction) => {
      void fn(req, res).catch(next);
    };
  // Platform-level domain lifecycle cleanup across all hosts; idempotent and safe to replay.
  app.delete(
    "/v1/domains/:domainId",
    route(async (req, res) => {
      const { host } = identity(req);
      if (!host.domainLifecycle && !host.domainSkills) {
        throw new RuntimeError(
          403,
          "FORBIDDEN",
          "Domain lifecycle management capability is required",
        );
      }
      const domainId = domainIdParamSchema.parse(req.params.domainId);
      updateServiceLogContext({ domainId });
      await runtime.deleteDomain(domainId);
      res.status(204).end();
    }),
  );
  // Allow JSON syntax and formatting in addition to a full-size encoded file.
  app.post("/v1/sessions/:sessionId/files", express.json({ limit: Number.POSITIVE_INFINITY }), route(async (req, res) => {
    const ctx = scope(req), sessionId = runtimeIdSchema.parse(req.params.sessionId);
    const { bytes: encoded } = sessionFileUploadSchema.parse(req.body);
    const bytes = canonicalBase64(encoded);
    if (bytes === null)
      throw new RuntimeError(400, "INVALID_SESSION_FILE", "Expected a canonical base64 file");
    res.status(201).json(await runtime.stageFile(ctx.scope, sessionId, bytes));
  }));
  // No application-level attachment size limit: files are bounded only by the available
  // transport, memory and workspace storage of the deployment.
  app.post("/v1/sessions/:sessionId/inputs", express.json({ limit: Number.POSITIVE_INFINITY }), route(async (req, res) => {
    const ctx = scope(req), sessionId = runtimeIdSchema.parse(req.params.sessionId);
    const { name, bytes: encoded } = userAttachmentUploadSchema.parse(req.body);
    const bytes = canonicalBase64(encoded);
    if (!bytes) throw new RuntimeError(400, "INVALID_USER_ATTACHMENT", "Expected a canonical base64 file");
    res.status(201).json(await runtime.writeInput(ctx.scope, sessionId, name, bytes));
  }));
  app.get("/v1/sessions/:sessionId/inputs/content", route(async (req, res) => {
    const ctx = scope(req), sessionId = runtimeIdSchema.parse(req.params.sessionId);
    const file = await runtime.readInput(ctx.scope, sessionId, userAttachmentSchema.shape.path.parse(req.query.path));
    res.type(file.mediaType).send(file.bytes);
  }));
  // Ordinary JSON code executions retain the existing 64 MiB limit; binary Action file inputs stream via multipart/form-data.
  const CODE_EXECUTION_JSON_MAX_BYTES = 64 * 1024 * 1024;
  app.post(
    "/v1/code-executions",
    express.json({ limit: "64mb" }),
    route(async (req, res) => {
      const ctx = scope(req),
        headers = runtimeAdmissionHeadersSchema.parse(req.headers);
      const rawContentType = req.header("content-type") ?? "";
      const mediaType = rawContentType.split(";")[0]?.trim().toLowerCase();
      if (mediaType !== "multipart/form-data") {
        res
          .status(202)
          .json(
            await runtime.code.start(
              ctx.host,
              ctx.scope,
              headers["idempotency-key"],
              ctx.correlationId,
              req.body,
            ),
          );
        return;
      }

      const incomingDir = path.join(runtime.code.incomingRoot(), randomUUID());
      await mkdir(incomingDir, { recursive: true, mode: 0o700 });
      let transferred = false;
      try {
        let parsedRequest: z.infer<typeof codeExecutionRequestSchema> | null = null;
        const expectedByPath = new Map<string, number>();
        const receivedFiles: Array<{ path: string; size: number; sha256: string }> = [];
        const seenPaths = new Set<string>();
        let totalUploadedBytes = 0;

        await parseMultipartStream(req, rawContentType, async (meta) => {
          if (meta.name === "metadata") {
            if (parsedRequest !== null) {
              throw new RuntimeError(400, "INVALID_MULTIPART", "Duplicate metadata part");
            }
            const chunks: Buffer[] = [];
            let metadataBytes = 0;
            return {
              write(chunk) {
                metadataBytes += chunk.length;
                if (metadataBytes > CODE_EXECUTION_JSON_MAX_BYTES) {
                  throw new RuntimeError(413, "PAYLOAD_TOO_LARGE", "Code execution metadata exceeds size limit");
                }
                chunks.push(Buffer.from(chunk));
              },
              end() {
                let rawJson: unknown;
                try {
                  rawJson = JSON.parse(Buffer.concat(chunks).toString("utf8"));
                } catch {
                  throw new RuntimeError(400, "INVALID_MULTIPART", "Invalid JSON in metadata part");
                }
                parsedRequest = codeExecutionRequestSchema.parse(rawJson);
                for (const item of parsedRequest.uploadedFiles ?? []) {
                  expectedByPath.set(item.path, item.size);
                }
              },
            };
          }

          if (meta.name !== "file") {
            throw new RuntimeError(400, "INVALID_MULTIPART", `Unexpected multipart field: ${meta.name}`);
          }
          if (parsedRequest === null) {
            throw new RuntimeError(400, "INVALID_MULTIPART", "metadata part must precede uploaded file parts");
          }
          const declaredPath = meta.filename;
          if (!declaredPath || !expectedByPath.has(declaredPath)) {
            throw new RuntimeError(400, "INVALID_CODE_FILE", `Undeclared upload file path: ${declaredPath ?? ""}`);
          }
          if (seenPaths.has(declaredPath)) {
            throw new RuntimeError(400, "INVALID_CODE_FILE", `Duplicate uploaded file part: ${declaredPath}`);
          }
          seenPaths.add(declaredPath);
          const expectedSize = expectedByPath.get(declaredPath)!;
          const destination = path.resolve(incomingDir, declaredPath);
          const resolvedRoot = path.resolve(incomingDir);
          if (!destination.startsWith(resolvedRoot + path.sep)) {
            throw new RuntimeError(400, "INVALID_CODE_FILE", `Unsafe upload path: ${declaredPath}`);
          }
          await mkdir(path.dirname(destination), { recursive: true, mode: 0o700 });
          const writer = createWriteStream(destination, { flags: "wx", mode: 0o600 });
          let writeError: Error | null = null;
          writer.on("error", (error) => { writeError = error; });
          const hash = createHash("sha256");
          let fileBytes = 0;

          return {
            async write(chunk) {
              if (writeError) throw writeError;
              fileBytes += chunk.length;
              totalUploadedBytes += chunk.length;
              if (fileBytes > expectedSize || fileBytes > codeExecutionUploadMaxBytes || totalUploadedBytes > codeExecutionUploadMaxBytes) {
                writer.destroy();
                throw new RuntimeError(413, "CODE_UPLOAD_TOO_LARGE", `Uploaded file '${declaredPath}' exceeds declared size limit`);
              }
              hash.update(chunk);
              if (!writer.write(chunk)) {
                await new Promise<void>((resolve, reject) => {
                  const onDrain = () => { writer.off("error", onError); resolve(); };
                  const onError = (error: Error) => { writer.off("drain", onDrain); reject(error); };
                  writer.once("drain", onDrain);
                  writer.once("error", onError);
                });
              }
            },
            async end() {
              if (writeError) throw writeError;
              await new Promise<void>((resolve, reject) => {
                const onFinish = () => { writer.off("error", onError); resolve(); };
                const onError = (error: Error) => { writer.off("finish", onFinish); reject(error); };
                writer.once("finish", onFinish);
                writer.once("error", onError);
                writer.end();
              });
              if (fileBytes !== expectedSize) {
                throw new RuntimeError(
                  400,
                  "INVALID_CODE_FILE",
                  `Uploaded file '${declaredPath}' size mismatch: expected ${expectedSize}, got ${fileBytes}`,
                );
              }
              receivedFiles.push({ path: declaredPath, size: fileBytes, sha256: hash.digest("hex") });
            },
          };
        });

        if (parsedRequest === null) {
          throw new RuntimeError(400, "INVALID_MULTIPART", "Missing metadata part");
        }
        if (receivedFiles.length !== expectedByPath.size) {
          throw new RuntimeError(400, "INVALID_CODE_FILE", "Missing one or more declared uploaded files");
        }

        const accepted = await runtime.code.start(
          ctx.host,
          ctx.scope,
          headers["idempotency-key"],
          ctx.correlationId,
          parsedRequest,
          { incomingDir, files: receivedFiles },
        );
        if (!accepted.replayed) transferred = true;
        res.status(202).json(accepted);
      } finally {
        if (!transferred) {
          await rm(incomingDir, { recursive: true, force: true }).catch(() => undefined);
        }
      }
    }),
  );
  // Skill packages hold up to 20 MiB raw bytes encoded as Base64 (~26.7 MiB) plus JSON metadata.
  app.post(
    "/v1/skills",
    express.json({ limit: "36mb" }),
    route(async (req, res) => {
      const { host } = identity(req);
      const domain =
        typeof req.headers["x-domain-id"] === "string"
          ? req.headers["x-domain-id"]
          : undefined;
      if (domain) runtime.assertDomainNotDeleting?.(domain);
      res
        .status(201)
        .json(
          await runtime.registry.register(
            host,
            domain,
            req.body,
          ),
        );
    }),
  );
  const requireEnginePluginsHost = (req: Request) => {
    const ctx = identity(req);
    if (!canManageEnginePlugins(ctx.host)) {
      throw new RuntimeError(
        403,
        "FORBIDDEN",
        "Execution engine plugin management capability is required",
      );
    }
    return ctx;
  };
  const handleEnginePluginUpload = async <T>(
    req: Request,
    res: Response,
    status: number,
    handler: (tempFile: string, query: EnginePluginTransferQuery) => Promise<T>,
  ): Promise<void> => {
    requireEnginePluginsHost(req);
    const contentType = (req.header("content-type") ?? "").split(";")[0]?.trim().toLowerCase();
    if (contentType !== "application/zip" && contentType !== "application/octet-stream") {
      throw new RuntimeError(
        415,
        "UNSUPPORTED_MEDIA_TYPE",
        "Expected application/zip or application/octet-stream",
      );
    }
    const declaredLength = req.header("content-length");
    if (declaredLength !== undefined) {
      const parsedLength = Number(declaredLength);
      if (!Number.isFinite(parsedLength) || parsedLength < 0) {
        throw new RuntimeError(400, "INVALID_REQUEST", "Invalid Content-Length header");
      }
      if (parsedLength > ENGINE_PLUGIN_MAX_PACKAGE_BYTES) {
        throw new RuntimeError(
          413,
          "ENGINE_PLUGIN_TOO_LARGE",
          `Execution engine plugin package exceeds the ${Math.round(ENGINE_PLUGIN_MAX_PACKAGE_BYTES / (1024 * 1024))} MiB size limit`,
        );
      }
    }
    const query = enginePluginTransferQuerySchema.parse(req.query);
    const uploadDir = path.join(runtime.options.root, "engine-plugins", ".tmp");
    await mkdir(uploadDir, { recursive: true, mode: 0o700 });
    const tempFile = path.join(uploadDir, `upload-${randomUUID()}.zip`);
    const writer = createWriteStream(tempFile, { flags: "wx", mode: 0o600 });
    let writeError: Error | null = null;
    writer.on("error", (error) => {
      writeError = error;
    });
    let result: T;
    try {
      let receivedBytes = 0;
      for await (const rawChunk of req) {
        if (writeError) throw writeError;
        const chunk = Buffer.isBuffer(rawChunk) ? rawChunk : Buffer.from(rawChunk as Uint8Array);
        receivedBytes += chunk.byteLength;
        if (receivedBytes > ENGINE_PLUGIN_MAX_PACKAGE_BYTES) {
          throw new RuntimeError(
            413,
            "ENGINE_PLUGIN_TOO_LARGE",
            `Execution engine plugin package exceeds the ${Math.round(ENGINE_PLUGIN_MAX_PACKAGE_BYTES / (1024 * 1024))} MiB size limit`,
          );
        }
        if (!writer.write(chunk)) {
          await new Promise<void>((resolve, reject) => {
            const onDrain = () => {
              writer.off("error", onError);
              resolve();
            };
            const onError = (error: Error) => {
              writer.off("drain", onDrain);
              reject(error);
            };
            writer.once("drain", onDrain);
            writer.once("error", onError);
          });
        }
      }
      if (writeError) throw writeError;
      if (!req.complete) {
        throw new RuntimeError(400, "UPLOAD_ABORTED", "Package upload was interrupted before completion");
      }
      if (receivedBytes === 0) {
        throw new RuntimeError(400, "INVALID_ENGINE_PLUGIN_PACKAGE", "Uploaded package body is empty");
      }
      await new Promise<void>((resolve, reject) => {
        const onFinish = () => {
          writer.off("error", onError);
          resolve();
        };
        const onError = (error: Error) => {
          writer.off("finish", onFinish);
          reject(error);
        };
        writer.once("finish", onFinish);
        writer.once("error", onError);
        writer.end();
      });
      result = await handler(tempFile, query);
    } finally {
      if (!writer.closed) {
        await new Promise<void>((resolve) => {
          writer.once("close", resolve);
          writer.destroy();
        });
      }
      await rm(tempFile, { force: true }).catch(() => {});
    }
    res.status(status).json(result);
  };
  app.post(
    RUNTIME_ENGINE_PLUGIN_PATHS.preflight,
    route((req, res) =>
      handleEnginePluginUpload(req, res, 200, (tempFile, query) =>
        runtime.enginePlugins.preflight(tempFile, query),
      ),
    ),
  );
  app.post(
    RUNTIME_ENGINE_PLUGIN_PATHS.stage,
    route((req, res) =>
      handleEnginePluginUpload(req, res, 201, (tempFile, query) =>
        runtime.enginePlugins.stage(tempFile, query),
      ),
    ),
  );
  app.use(express.json({ limit: "32mb" }));
  app.get(
    RUNTIME_ENGINE_PLUGIN_PATHS.runtime,
    route(async (req, res) => {
      requireEnginePluginsHost(req);
      res.json(await runtime.enginePlugins.runtimeReport());
    }),
  );
  app.post(
    RUNTIME_ENGINE_PLUGIN_PATHS.uninstallPreflight,
    route(async (req, res) => {
      requireEnginePluginsHost(req);
      res.json(
        await runtime.enginePlugins.uninstallPreflight(
          enginePluginUninstallPreflightRequestSchema.parse(req.body),
        ),
      );
    }),
  );
  app.post(
    RUNTIME_ENGINE_PLUGIN_PATHS.uninstall,
    route(async (req, res) => {
      requireEnginePluginsHost(req);
      res.json(
        await runtime.enginePlugins.uninstall(
          enginePluginUninstallRequestSchema.parse(req.body),
        ),
      );
    }),
  );
  app.use("/v1/workspaces", workspaceRouter(runtime, req => scope(req).scope));
  app.get("/v1/logs", route(async (req, res) => {
    identity(req);
    res.json(await runtime.logs.query(req.query));
  }));
  app.get("/v1/model-calls/stats", route(async (req, res) => {
    const ctx = scope(req);
    const query = modelCallStatsQuerySchema.parse(req.query);
    const stats = await runtime.store.modelCallStats(ctx.scope, query);
    const total = stats.byModel.reduce(
      (sum, row) => ({
        calls: sum.calls + row.calls,
        failures: sum.failures + row.failures,
        aborted: sum.aborted + row.aborted,
        durationMs: sum.durationMs + row.durationMs,
        totalTokens: sum.totalTokens + row.totalTokens,
      }),
      { calls: 0, failures: 0, aborted: 0, durationMs: 0, totalTokens: 0 },
    );
    res.json({
      domainId: stats.domainId,
      from: stats.from,
      to: stats.to,
      totalCalls: total.calls,
      totalFailures: total.failures,
      totalAborted: total.aborted,
      totalDurationMs: total.durationMs,
      totalTokens: total.totalTokens,
      byModel: stats.byModel,
      byDay: stats.byDay,
    });
  }));
  app.get("/v1/engines", route(async (req, res) => {
    identity(req);
    res.json(runtime.options.engineRegistry.catalog());
  }));
  app.get("/health", (_req, res) => {
    res.json({ status: "ready" });
  });
  /** One unsaved connection and model, tried once: the lease lasts this call, and a cancelled call revokes it too. */
  app.post("/v1/models/test", route(async (req, res) => {
    const ctx = scope(req);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    const { config, prompt } = await runtime.models.testDraft(ctx.scope.domainId, req.body);
    const lease = await runtime.gateway.lease({ [config.name]: litellmEntry(config) });
    try {
      const result = config.type === "embedding"
        ? { type: "embedding" as const, dimensions: (await runtime.gateway.embeddings(lease, config.name, [prompt],
          config.dimensions!, controller.signal, "MODEL_TEST_FAILED")).dimensions }
        : config.type === "rerank"
          ? { type: "rerank" as const, ...await runtime.gateway.rerank(lease, config.name, prompt,
            ["A relevant result about the requested topic.", "An unrelated document about another subject."], controller.signal, "MODEL_TEST_FAILED") }
          : config.type === "transcription"
            ? { type: "transcription" as const, ...await runtime.gateway.transcribe(lease, config.name,
              silentTestWav(), ctx.correlationId, controller.signal, "MODEL_TEST_FAILED") }
            : await runtime.gateway.chat(lease, config.name, prompt, ctx.correlationId, controller.signal);
      if (!controller.signal.aborted) res.json(result);
    } finally {
      await runtime.gateway.release(lease);
    }
  }));
  app.post("/v1/models/describe", route(async (req, res) => {
    const ctx = scope(req);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    res.json(await runtime.models.describeDraft(ctx.scope.domainId, req.body, runtime.gateway, controller.signal));
  }));
  app.get("/v1/models/migration-map", route(async (req, res) => {
    res.json(await runtime.models.migrationMap(scope(req).scope.domainId));
  }));
  app.post("/v1/models/import-embedding", route(async (req, res) => {
    res.json(await runtime.models.importEmbedding(scope(req).scope.domainId, req.body));
  }));
  app.post("/v1/models/discover", route(async (req, res) => {
    const draft = await runtime.models.discoveryDraft(scope(req).scope.domainId, req.body);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    res.json(await runtime.gateway.discover(draft, controller.signal));
  }));
  app.post("/v1/models/transcribe", route(async (req, res) => {
    const ctx = scope(req);
    if (ctx.host.id !== "workbench") throw new RuntimeError(403, "FORBIDDEN", "Transcription requires the Workbench service");
    const { wav } = z.object({
      wav: z.string().min(60).max(2_570_000).regex(/^[A-Za-z0-9+/]+={0,2}$/),
    }).strict().parse(req.body);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    const model = await runtime.models.resolveTranscription(ctx.scope.domainId);
    const lease = await runtime.gateway.lease({ [model.name]: litellmEntry(model) });
    try {
      const result = await runtime.gateway.transcribe(lease, model.name, wav, ctx.correlationId, controller.signal);
      if (!controller.signal.aborted) res.json(result);
    } finally { await runtime.gateway.release(lease); }
  }));
  /** One direct tool-less chat completion using a configured domain model (e.g., fast column lineage). */
  app.post("/v1/models/chat", route(async (req, res) => {
    const ctx = scope(req);
    const body = z.object({
      model: z.string().min(1).nullish(),
      reasoningLevel: reasoningSelectionSchema.nullish(),
      preferLowestReasoning: z.boolean().optional(),
      systemPrompt: z.string().nullish(),
      prompt: z.string().min(1),
      image: z.object({
        mime: z.enum(["image/png", "image/jpeg", "image/webp"]),
        bytes: z.string().max(2_097_152).regex(/^[A-Za-z0-9+/]+={0,2}$/),
      }).strict().optional(),
    }).strict().parse(req.body);
    if (body.image) {
      const bytes = Buffer.from(body.image.bytes, "base64");
      const mime = bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])) ? "image/png"
        : bytes.subarray(0, 3).equals(Buffer.from([255, 216, 255])) ? "image/jpeg"
          : bytes.toString("ascii", 0, 4) === "RIFF" && bytes.toString("ascii", 8, 12) === "WEBP" ? "image/webp" : null;
      if (mime !== body.image.mime || bytes.toString("base64") !== body.image.bytes) {
        throw new RuntimeError(400, "INVALID_MODEL_IMAGE", "Image bytes do not match the declared format");
      }
    }
    const config = await runtime.models.resolveChat(
      ctx.scope.domainId,
      body.model ?? null,
      body.reasoningLevel ?? null,
      body.preferLowestReasoning === true,
    );
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    const lease = await runtime.gateway.lease({ [config.name]: litellmEntry(config) });
    const messages: Parameters<typeof runtime.gateway.chatMessages>[2] = [];
    if (body.systemPrompt && body.systemPrompt.trim())
      messages.push({ role: "system", content: body.systemPrompt });
    messages.push({ role: "user", content: body.image
      ? [{ type: "text", text: body.prompt }, { type: "image_url", image_url: { url: `data:${body.image.mime};base64,${body.image.bytes}` } }]
      : body.prompt });
    try {
      const result = await runtime.gateway.chatMessages(lease, config.name, messages, ctx.correlationId, controller.signal);
      if (!controller.signal.aborted) res.json(result);
    } finally {
      await runtime.gateway.release(lease);
    }
  }));
  app.post("/v1/models/rerank", route(async (req, res) => {
    const ctx = scope(req).scope;
    const { query, documents } = z.object({ query: z.string().min(1), documents: z.array(z.string().min(1)).min(1).max(50) }).strict().parse(req.body);
    const config = await runtime.models.resolveRerank(ctx.domainId);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    const lease = await runtime.gateway.lease({ [config.name]: litellmEntry(config) });
    try {
      const results = await runtime.gateway.rerank(lease, config.name, query, documents, controller.signal);
      if (!controller.signal.aborted) res.json(results);
    } finally { await runtime.gateway.release(lease); }
  }));
  /** A vector rebuild has no session: its lease lasts the batch, and is revoked when the batch ends or is cancelled. */
  app.post("/v1/models/embeddings", route(async (req, res) => {
    const config = await runtime.models.resolve(scope(req).scope.domainId, null, "embedding");
    const { texts } = runtimeEmbeddingsRequestSchema.parse(req.body);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    const lease = await runtime.gateway.lease({ [config.name]: litellmEntry(config) });
    try {
      res.json(await runtime.gateway.embeddings(lease, config.name, texts, config.dimensions!, controller.signal));
    } finally {
      await runtime.gateway.release(lease);
    }
  }));
  app.post("/v1/models/chat-selection/check", route(async (req, res) => {
    const domain = scope(req).scope.domainId;
    const { selections } = chatModelSelectionCheckRequestSchema.parse(req.body);
    res.json({ results: await runtime.models.checkChatSelections(domain, selections) });
  }));
  app.get("/v1/models/options", route(async (req, res) => {
    res.json(await runtime.models.options(scope(req).scope.domainId));
  }));
  app.get("/v1/models/settings", route(async (req, res) => {
    res.json(await runtime.models.get(scope(req).scope.domainId));
  }));
  app.put("/v1/models/settings", route(async (req, res) => {
    res.json(await runtime.models.save(scope(req).scope.domainId, req.body));
  }));
  const inferenceScope = (req: Request) => {
    const expectedToken = runtime.modelInferenceToken;
    if (!expectedToken) {
      throw new RuntimeError(
        503,
        "MODEL_INFERENCE_UNCONFIGURED",
        "Domain model inference endpoint is not configured",
      );
    }
    if (
      typeof req.headers.authorization !== "string" ||
      !/^Bearer \S+$/.test(req.headers.authorization)
    ) {
      throw new RuntimeError(
        401,
        "UNAUTHENTICATED",
        "Model inference credential is required",
      );
    }
    const supplied = Buffer.from(req.headers.authorization.slice(7));
    const expected = Buffer.from(expectedToken);
    if (supplied.length !== expected.length || !timingSafeEqual(expected, supplied)) {
      throw new RuntimeError(
        401,
        "UNAUTHENTICATED",
        "Invalid model inference credential",
      );
    }
    const domainId = domainIdParamSchema.parse(req.params.domainId);
    runtime.assertDomainNotDeleting?.(domainId);
    const reqCorrelationId = correlationId(req.header("X-Correlation-Id"));
    updateServiceLogContext({ domainId, correlationId: reqCorrelationId });
    return { domainId, correlationId: reqCorrelationId };
  };
  const forwardGatewayInference = async (
    req: Request,
    res: Response,
    path: "/v1/chat/completions" | "/v1/embeddings",
    model: import("./model").ResolvedModel,
    payload: Record<string, unknown>,
    reqCorrelationId: string,
  ) => {
    const controller = new AbortController();
    res.on("close", () => {
      if (!res.writableFinished) controller.abort();
    });
    const lease = await runtime.gateway.lease({ [model.name]: litellmEntry(model) });
    try {
      let upstream: globalThis.Response | undefined;
      try {
        const input = payload.input;
        const batches = path === "/v1/embeddings" && Array.isArray(input) && input.length > EMBEDDING_MAX_BATCH_SIZE
          ? Array.from({ length: Math.ceil(input.length / EMBEDDING_MAX_BATCH_SIZE) }, (_, index) =>
            input.slice(index * EMBEDDING_MAX_BATCH_SIZE, (index + 1) * EMBEDDING_MAX_BATCH_SIZE))
          : [input];
        if (batches.length === 1) {
          upstream = await runtime.gateway.rawCall(
            lease,
            path,
            { ...payload, model: model.name },
            reqCorrelationId,
            controller.signal,
          );
        } else {
          const responses: { body: Record<string, unknown>; response: globalThis.Response; offset: number }[] = [];
          for (let index = 0; index < batches.length; index += 1) {
            const response = await runtime.gateway.rawCall(
              lease,
              path,
              { ...payload, input: batches[index], model: model.name },
              reqCorrelationId,
              controller.signal,
            );
            if (!response.ok) {
              upstream = response;
              break;
            }
            const contentType = response.headers.get("content-type") || "application/json";
            if (!contentType.toLowerCase().includes("application/json")) {
              upstream = response;
              break;
            }
            responses.push({
              body: await response.json() as Record<string, unknown>,
              response,
              offset: index * EMBEDDING_MAX_BATCH_SIZE,
            });
          }
          if (responses.length === batches.length) {
            const first = responses[0]!;
            const data = responses.flatMap(({ body, offset }) =>
              Array.isArray(body.data)
                ? body.data.map((row) => ({ ...(row as Record<string, unknown>),
                  index: typeof (row as Record<string, unknown>).index === "number"
                    ? (row as Record<string, unknown>).index as number + offset
                    : (row as Record<string, unknown>).index }))
                : []);
            upstream = new Response(JSON.stringify({ ...first.body, data }), {
              status: first.response.status,
              headers: first.response.headers,
            });
          }
        }
      } catch (error) {
        if (controller.signal.aborted) return;
        throw error;
      }
      if (!upstream) throw new RuntimeError(502, "MODEL_GATEWAY_FAILED", "Model gateway returned no response");
      const status = upstream.status === 401 || upstream.status === 403 ? 502 : upstream.status;
      const contentType = upstream.headers.get("content-type") || "application/json";
      if (!upstream.ok) {
        let text: string;
        try {
          text = await upstream.text();
        } catch (error) {
          if (controller.signal.aborted) return;
          throw error;
        }
        if (!controller.signal.aborted && !res.headersSent) {
          res.status(status).type(contentType).send(text);
        }
        return;
      }
      if (contentType.toLowerCase().includes("text/event-stream") && upstream.body) {
        res.status(status);
        res.setHeader("Content-Type", contentType);
        res.setHeader("Cache-Control", "no-cache");
        res.setHeader("X-Accel-Buffering", "no");
        res.flushHeaders();
        try {
          await pipeline(
            Readable.fromWeb(upstream.body as import("node:stream/web").ReadableStream),
            res,
          );
        } catch (error) {
          if (!controller.signal.aborted) throw error;
        }
        return;
      }
      let text: string;
      try {
        text = await upstream.text();
      } catch (error) {
        if (controller.signal.aborted) return;
        throw error;
      }
      if (!controller.signal.aborted && !res.headersSent) {
        res.status(status).type(contentType).send(text);
      }
    } finally {
      await runtime.gateway.release(lease).catch((error) => {
        runtimeLogger.warn("Failed to release inference model lease", runtimeDiagnostic(error));
      });
    }
  };
  app.get("/v1/model-inference/domains/:domainId/status", route(async (req, res) => {
    const { domainId } = inferenceScope(req);
    res.json(await runtime.models.inferenceStatus(domainId));
  }));
  app.post("/v1/model-inference/domains/:domainId/v1/chat/completions", route(async (req, res) => {
    const { domainId, correlationId: reqCorrelationId } = inferenceScope(req);
    if (!req.body || typeof req.body !== "object" || Array.isArray(req.body)) {
      throw new RuntimeError(400, "INVALID_REQUEST", "Request body must be a JSON object");
    }
    const body = req.body as Record<string, unknown>;
    if (!Array.isArray(body.messages) || body.messages.length === 0) {
      throw new RuntimeError(400, "INVALID_REQUEST", "messages must be a non-empty array");
    }
    const config = await runtime.models.resolveChat(domainId, null, null);
    await forwardGatewayInference(req, res, "/v1/chat/completions", config, body, reqCorrelationId);
  }));
  app.post("/v1/model-inference/domains/:domainId/v1/embeddings", route(async (req, res) => {
    const { domainId, correlationId: reqCorrelationId } = inferenceScope(req);
    if (!req.body || typeof req.body !== "object" || Array.isArray(req.body)) {
      throw new RuntimeError(400, "INVALID_REQUEST", "Request body must be a JSON object");
    }
    const body = req.body as Record<string, unknown>;
    const input = body.input;
    const validInput = (typeof input === "string" && input.length > 0)
      || (Array.isArray(input) && input.length > 0 && input.every(item => typeof item === "string"));
    if (!validInput) {
      throw new RuntimeError(400, "INVALID_REQUEST", "input must be a non-empty string or array of strings");
    }
    const config = await runtime.models.resolve(domainId, null, "embedding");
    await forwardGatewayInference(req, res, "/v1/embeddings", config, { input }, reqCorrelationId);
  }));
  app.get("/v1/egress/policy", route(async (req, res) => {
    res.json(await runtime.egress.getSnapshot(scope(req).scope.domainId));
  }));
  app.put("/v1/egress/policy", route(async (req, res) => {
    res.json(await runtime.egress.saveDomainPolicy(scope(req).scope.domainId, req.body));
  }));
  app.post("/v1/egress/policy/validate", route(async (req, res) => {
    scope(req);
    const policy = runtime.egress.validateDomainPolicy(req.body);
    res.json({ valid: true, policy });
  }));
  app.get("/v1/egress/records", route(async (req, res) => {
    res.json(await runtime.egress.queryRecords(scope(req).scope.domainId, req.query));
  }));
  app.get("/v1/egress/records/:id", route(async (req, res) => {
    res.json(await runtime.egress.getRecord(scope(req).scope.domainId, runtimeIdSchema.parse(req.params.id)));
  }));
  app.get("/v1/mcp/services/names", route(async (req, res) => {
    res.json(await runtime.mcp.options(scope(req).scope));
  }));
  app.get("/v1/mcp/services", route(async (req, res) => {
    res.json({ services: await runtime.mcp.list(scope(req).scope) });
  }));
  app.post("/v1/mcp/services", route(async (req, res) => {
    res.status(201).json({ service: await runtime.mcp.create(scope(req).scope, req.body) });
  }));
  app.put("/v1/mcp/services/:id", route(async (req, res) => {
    res.json({ service: await runtime.mcp.update(scope(req).scope, runtimeIdSchema.parse(req.params.id), req.body) });
  }));
  app.delete("/v1/mcp/services/:id", route(async (req, res) => {
    await runtime.mcp.delete(scope(req).scope, runtimeIdSchema.parse(req.params.id));
    res.status(204).end();
  }));
  app.get("/v1/mcp/services/:id/tools", route(async (req, res) => {
    const ctx = scope(req), id = runtimeIdSchema.parse(req.params.id);
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    const tools = await runtime.mcp.discover(ctx.scope, id, ctx.correlationId, controller.signal);
    if (!controller.signal.aborted) res.json({ tools });
  }));
  app.get(
    "/v1/code-executions/:id",
    route(async (req, res) => {
      res.json(
        await runtime.code.get(
          scope(req).scope,
          runtimeIdSchema.parse(req.params.id),
        ),
      );
    }),
  );
  app.get(
    "/v1/code-executions/:id/outputs/:name",
    route(async (req, res) => {
      res
        .type("text/plain")
        .send(
          await runtime.code.output(
            scope(req).scope,
            runtimeIdSchema.parse(req.params.id),
            req.params.name,
          ),
        );
    }),
  );
  app.post(
    "/v1/code-executions/:id/cancel",
    route(async (req, res) => {
      res.json(
        await runtime.code.cancel(
          scope(req).scope,
          runtimeIdSchema.parse(req.params.id),
        ),
      );
    }),
  );
  app.post(
    "/v1/code-execution-intents/:id/cancel",
    route(async (req, res) => {
      await runtime.code.closeIntent(
        scope(req).scope,
        runtimeIdSchema.parse(req.params.id),
      );
      res.status(204).end();
    }),
  );
  app.get("/v1/history", route(async (req, res) => {
    const ctx = scope(req);
    res.json(await runtime.store.searchHistory(ctx.scope, ctx.host.domainHistory === true,
      runtimeHistoryQuerySchema.parse(req.query)));
  }));
  app.get("/v1/history/:hostId/:runId", route(async (req, res) => {
    const ctx = scope(req);
    res.json(await runtime.store.history(ctx.scope, ctx.host.domainHistory === true,
      req.params.hostId, runtimeIdSchema.parse(req.params.runId)));
  }));
  app.get("/v1/history/:hostId/:runId/artifacts/:artifactId/content", route(async (req, res) => {
    const ctx = scope(req);
    const record = await runtime.store.history(ctx.scope, ctx.host.domainHistory === true,
      req.params.hostId, runtimeIdSchema.parse(req.params.runId));
    const id = runtimeIdSchema.parse(req.params.artifactId);
    const artifact = record.artifacts.find(item => item.id === id);
    if (!artifact) throw new RuntimeError(404, "NOT_FOUND", "Artifact not found");
    res.type(artifact.mediaType).send(await runtime.files.read(artifact));
  }));
  app.post(
    "/v1/sessions",
    route(async (req, res) => {
      const ctx = scope(req);
      const headers = runtimeAdmissionHeadersSchema.parse(req.headers);
      const input = runtimeCreateSessionRequestSchema.parse(req.body);
      res
        .status(201)
        .json(
          await runtime.store.createSession(
            ctx.scope,
            headers["idempotency-key"],
            input.workspaceId,
            input.workspaceId ? workspaceOwner(req) : undefined,
          ),
        );
    }),
  );
  app.post(
    "/v1/sessions/status",
    route(async (req, res) => {
      const ctx = scope(req);
      const { sessionIds } = runtimeSessionStatusesRequestSchema.parse(
        req.body,
      );
      res.json({
        sessions: await runtime.store.sessionStatuses(ctx.scope, sessionIds),
      });
    }),
  );
  app.get(
    "/v1/sessions/run-events",
    route(async (req, res) => {
      const ctx = scope(req);
      res.set({
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
      });
      res.flushHeaders();
      let closed = false;
      const write = (frame: RuntimeSessionRunFrame) => {
        if (closed || res.writableEnded || res.destroyed) return;
        res.write(`event: session-run\ndata: ${JSON.stringify(frame)}\n\n`);
      };
      const timer = setInterval(() => {
        if (!closed && !res.destroyed && !res.writableEnded)
          res.write(": heartbeat\n\n");
      }, 15000);
      timer.unref();
      // Register before the first frame: `ready` promises that every later change for this
      // host/domain reaches this connection.
      const unsubscribe = runtime.subscribeSessionRuns(ctx.scope, write);
      res.on("close", () => {
        closed = true;
        clearInterval(timer);
        unsubscribe();
      });
    }),
  );
  function gateway(req:Request) {
    const ctx=scope(req);
    if(!ctx.host.channelGateway) throw new RuntimeError(403,"FORBIDDEN","The channel gateway capability is required");
    return ctx;
  }
  async function ownedGatewayTask(req:Request) {
    const ctx=gateway(req),entry=await runtime.channel.facts.task(ctx.scope.domainId,runtimeIdSchema.parse(req.params.taskId));
    if(!entry) throw new RuntimeError(404,"NOT_FOUND","Task not found");
    if(runtimeIdSchema.parse(req.query.actorId)!==entry.intent.channel.actor.id) throw new RuntimeError(403,"FORBIDDEN","Task authorization does not match");
    return {ctx,entry};
  }
  app.post("/v1/channel/commands",route(async(req,res)=>{
    const ctx=gateway(req),body=z.object({command:agentChannelCommandSchema,actor:agentActorRefSchema,authority:agentAuthoritySchema,language:z.string().min(1),credential:agentCredentialSchema}).strict().parse(req.body);
    if(body.actor.domainId!==ctx.scope.domainId) throw new RuntimeError(403,"CROSS_DOMAIN","Actor belongs to another domain");
    res.json(await runtime.channel.execute(ctx.scope,{kind:"external",actor:body.actor,authority:body.authority,language:body.language,credential:body.credential},body.command));
  }));
  app.get("/v1/channel/tasks/:taskId/actor",route(async(req,res)=>{
    const ctx=gateway(req),entry=await runtime.channel.facts.task(ctx.scope.domainId,runtimeIdSchema.parse(req.params.taskId));
    if(!entry) throw new RuntimeError(404,"NOT_FOUND","Task not found");
    res.json({actor:entry.intent.channel.actor});
  }));
  app.get("/v1/channel/providers/:providerId/sessions/:sessionId/actor",route(async(req,res)=>{
    const ctx=gateway(req),ref={providerId:z.string().min(1).parse(req.params.providerId),sessionId:runtimeIdSchema.parse(req.params.sessionId)};
    res.json({actor:(await runtime.channel.facts.binding(runtime.channel.scope(ref,ctx.scope.domainId),ref.sessionId)).actor});
  }));
  app.get("/v1/channel/tasks/:taskId/events",route(async(req,res)=>{
    const {ctx,entry}=await ownedGatewayTask(req);
    res.set({"Content-Type":"text/event-stream","Cache-Control":"no-cache, no-transform","X-Accel-Buffering":"no"});res.flushHeaders();
    let closed=false,queue=Promise.resolve();
    const send=()=>{queue=queue.then(async()=>{
      if(closed) return;
      const task=await runtime.channel.execute(ctx.scope,{kind:"external",actor:entry.intent.channel.actor,authority:{classNames:[],executionKind:"live"},language:entry.intent.language,credential:{token:null,apiKey:null}},{op:"read",taskId:entry.intent.id});
      if(!closed) res.write(`event: task\ndata: ${JSON.stringify({type:"task_snapshot",task})}\n\n`);
    }).catch(error=>{if(!closed){res.write(`event: task\ndata: ${JSON.stringify({type:"error",error:{code:error instanceof RuntimeError?error.code:"INTERNAL_ERROR",message:error instanceof Error?error.message:"Task projection failed"}})}\n\n`);res.end();}});};
    const detach=runtime.channel.subscribe(entry.scope,entry.intent.session.sessionId,send);send();
    const timer=setInterval(()=>res.write(": heartbeat\n\n"),15000);timer.unref();
    res.on("close",()=>{closed=true;clearInterval(timer);detach();});
  }));
  app.get("/v1/channel/tasks/:taskId/files/:fileId",route(async(req,res)=>{
    const {entry}=await ownedGatewayTask(req),response=await runtime.channel.file(entry.intent,runtimeIdSchema.parse(req.params.fileId));
    res.type(response.headers.get("content-type") || "application/octet-stream");
    Readable.fromWeb(response.body as import("node:stream/web").ReadableStream<Uint8Array>).pipe(res);
  }));
  app.get("/v1/channel/intents/:runId",route(async(req,res)=>{
    res.json(await runtime.channel.facts.intent(scope(req).scope,runtimeIdSchema.parse(req.params.runId)));
  }));
  app.get("/v1/channel/sessions/:sessionId/intents/:runId",route(async(req,res)=>{
    const ctx=scope(req),sessionId=runtimeIdSchema.parse(req.params.sessionId),intent=await runtime.channel.facts.intent(ctx.scope,runtimeIdSchema.parse(req.params.runId));
    if(intent.session.sessionId!==sessionId) throw new RuntimeError(404,"NOT_FOUND","Execution intent not found");
    res.json(intent);
  }));
  app.post("/v1/channel/runs/:runId/stop-model",route(async(req,res)=>{
    const ctx=scope(req);z.object({}).strict().parse(req.body);
    await runtime.channel.stopModel(ctx.scope,runtimeIdSchema.parse(req.params.runId));res.json({accepted:true});
  }));
  app.post("/v1/channel/runs/:runId/changed",route(async(req,res)=>{
    const ctx=scope(req),body=z.object({kind:z.enum(["delivery","quality","progress"])}).strict().parse(req.body);
    await runtime.channel.changed(ctx.scope,runtimeIdSchema.parse(req.params.runId),body.kind);
    res.json({accepted:true});
  }));
  app.post("/v1/channel/sessions/:sessionId/workspace", route(async (req, res) => {
    const ctx = scope(req), id = runtimeIdSchema.parse(req.params.sessionId);
    const { workspaceId, ownerId } = z.object({ workspaceId: runtimeIdSchema, ownerId: z.string().min(1) }).strict().parse(req.body);
    await runtime.workspaces.get(ctx.scope, ownerId, workspaceId);
    const result = await runtime.store.pool.query(`UPDATE ${runtime.store.table("sessions")} SET workspace_id=$4 WHERE host_id=$1 AND domain_id=$2 AND id=$3 AND (workspace_id IS NULL OR workspace_id=$4) AND active_run_id IS NULL RETURNING id`, [ctx.scope.hostId,ctx.scope.domainId,id,workspaceId]);
    if (!result.rowCount) throw new RuntimeError(409,"WORKSPACE_CHANGED","Session workspace cannot change");
    res.json({ accepted: true });
  }));
  const taskProcess = (req: Request) => runtime.channel.process(scope(req).scope,
    runtimeIdSchema.parse(req.params.sessionId), runtimeIdSchema.parse(req.params.taskId));
  app.get("/v1/channel/sessions/:sessionId/tasks/:taskId/process/admission", route(async (req, res) => {
    await taskProcess(req);
    res.status(204).end();
  }));
  app.get("/v1/channel/sessions/:sessionId/tasks/:taskId/process", route(async (req, res) => {
    const target = await taskProcess(req);
    res.json(await runtime.snapshot(target.scope, target.runId));
  }));
  app.get("/v1/channel/sessions/:sessionId/tasks/:taskId/process/events", route(async (req, res) => {
    const target = await taskProcess(req);
    const after = readEventSubscription(req.query);
    res.set({ "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no" }); res.flushHeaders();
    const detach = await runtime.subscribe(target.scope, target.runId, after.afterSeq, after.streamId, frame => res.write(`event: runtime\ndata: ${JSON.stringify(frame)}\n\n`));
    const timer = setInterval(() => res.write(": heartbeat\n\n"),15000); timer.unref();
    res.on("close", () => { clearInterval(timer); detach(); });
  }));
  app.post("/v1/channel/sessions/:sessionId/bind", route(async (req, res) => {
    const ctx = scope(req), id = runtimeIdSchema.parse(req.params.sessionId);
    const body = z.object({ agent: agentRefSchema, actor: agentActorRefSchema }).strict().parse(req.body);
    if (ctx.scope.domainId !== body.actor.domainId || runtime.channel.provider(body.agent.providerId).hostId !== ctx.scope.hostId) throw new RuntimeError(403, "CROSS_DOMAIN", "Caller and provider must belong to this scope");
    await runtime.store.session(ctx.scope,id);
    const previous = (await runtime.store.pool.query(`SELECT channel FROM ${runtime.store.table("sessions")} WHERE host_id=$1 AND domain_id=$2 AND id=$3`, [ctx.scope.hostId,ctx.scope.domainId,id])).rows[0].channel;
    await runtime.channel.facts.bind(ctx.scope, id, { ...body, parent: previous?.parent ?? null });
    res.json({ accepted: true });
  }));
  app.post("/v1/channel/user-questions", route(async (req,res) => {
    const ctx = scope(req), headers = runtimeAdmissionHeadersSchema.parse(req.headers);
    res.status(201).json(await runtime.channel.userQuestion(ctx.scope,headers["idempotency-key"],agentUserQuestionRequestSchema.parse(req.body)));
  }));
  app.post("/v1/channel/sessions/:sessionId/notices", route(async (req, res) => {
    const ctx = scope(req), headers = runtimeAdmissionHeadersSchema.parse(req.headers);
    res.status(201).json(await runtime.channel.sessionNotice(
      ctx.scope,
      runtimeIdSchema.parse(req.params.sessionId),
      headers["idempotency-key"],
      agentSessionNoticeRequestSchema.parse(req.body),
    ));
  }));
  app.get("/v1/channel/user-questions/:questionId/answers/:answerId",route(async(req,res) => {
    res.json(await runtime.channel.facts.userAnswer(scope(req).scope,runtimeIdSchema.parse(req.params.questionId),runtimeIdSchema.parse(req.params.answerId)));
  }));
  app.post("/v1/channel/sessions/:sessionId/runs", route(async (req, res) => {
    const ctx = scope(req), headers = runtimeAdmissionHeadersSchema.parse(req.headers);
    const body = z.object({ channel: agentRunContextSchema, language: z.string().min(1), input: agentInputSchema, replyTo: runtimeIdSchema.optional(), selectedOption: z.number().int().nonnegative().optional(), credential: agentCredentialSchema.optional(), credentialFrom: runtimeIdSchema.optional(), context: z.record(z.unknown()).optional(), presentationBinding: presentationBindingSchema.optional() }).strict().parse(req.body);
    if (Boolean(body.credential) === Boolean(body.credentialFrom)) throw new RuntimeError(400,"INVALID_REQUEST","Provide exactly one initiating credential or source execution");
    const attachments = body.input.role === "user" ? body.input.attachments : undefined;
    if (body.input.role === "user" && body.input.referencedSkills !== undefined && body.replyTo !== undefined)
      throw new RuntimeError(400, "INVALID_REQUEST", "An answer to a question carries no skill references");
    if (body.input.role === "user" && body.input.boardEditTarget !== undefined && body.replyTo !== undefined)
      throw new RuntimeError(400, "INVALID_REQUEST", "An answer to a question carries no board edit target");
    if (attachments && body.replyTo) throw new RuntimeError(400,"INVALID_REQUEST","An answer to a question carries no attachments");
    if (attachments) await runtime.assertInputs(ctx.scope, runtimeIdSchema.parse(req.params.sessionId), attachments);
    const entry = body.credentialFrom ? await runtime.channel.facts.task(ctx.scope.domainId,body.credentialFrom) : null;
    if(body.credentialFrom && !entry)throw new RuntimeError(404,"NOT_FOUND","Source execution not found");
    if(entry && entry.scope.hostId!==ctx.scope.hostId && !ctx.host.channelGateway)throw new RuntimeError(403,"FORBIDDEN","Cross-provider admission requires the channel gateway");
    const source=entry?.intent;
    const channel = source ? {...body.channel,root:source.channel.root,userRecipient:source.channel.userRecipient ?? null} : body.channel;
    const credential = body.credential ?? runtime.channel.credential(source!.channel);
    res.status(202).json(await runtime.channel.request(ctx.scope, runtimeIdSchema.parse(req.params.sessionId), headers["idempotency-key"], channel, body.replyTo ? {role:"notification",kind:"agent-answer",source:{kind:"user"},content:body.input.content,timestamp:body.input.timestamp,replyTo:body.replyTo,selectedOption:body.selectedOption,respondent:channel.actor} : body.input, body.language, body.context as import("@ontomato/contracts/agent-channel").AgentRunIntent["context"], credential, source?.executionUserId, source ? undefined : body.presentationBinding));
  }));
  app.get("/v1/channel/sessions/:sessionId/runs/:runId/chain", route(async (req, res) => {
    const ctx = scope(req);
    res.json(await runtime.channel.chainStatus(ctx.scope,
      runtimeIdSchema.parse(req.params.sessionId), runtimeIdSchema.parse(req.params.runId)));
  }));
  app.post("/v1/channel/sessions/:sessionId/runs/:runId/chain/cancel", route(async (req, res) => {
    const ctx = scope(req);
    z.object({}).strict().parse(req.body);
    await runtime.channel.cancelChain(ctx.scope,
      runtimeIdSchema.parse(req.params.sessionId), runtimeIdSchema.parse(req.params.runId));
    res.json({ accepted: true });
  }));
  app.get("/v1/channel/sessions/:sessionId/tasks", route(async (req, res) => {
    res.json(await runtime.channel.tasks(scope(req).scope, runtimeIdSchema.parse(req.params.sessionId)));
  }));
  app.get("/v1/channel/sessions/:sessionId/events", route(async (req, res) => {
    const ctx = scope(req), sessionId = runtimeIdSchema.parse(req.params.sessionId);
    await runtime.store.session(ctx.scope, sessionId);
    let closed = false;
    let changed = false;
    let send = () => { changed = true; };
    let timer: ReturnType<typeof setInterval> | undefined;
    const detach = runtime.channel.subscribe(ctx.scope, sessionId, () => send());
    const close = () => {
      if (closed) return;
      closed = true;
      clearInterval(timer);
      detach();
    };
    res.once("close", close);

    const writeSnapshot = (snapshot: Awaited<ReturnType<typeof runtime.channel.tasks>>) =>
      res.write(`event: tasks\ndata: ${JSON.stringify({ ...snapshot, type: "tasks_snapshot", settled: false })}\n\n`);
    try {
      const initial = await runtime.channel.tasks(ctx.scope, sessionId);
      if (closed) return;
      res.set({ "Content-Type": "text/event-stream", "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no" });
      res.write('event: ready\ndata: {"type":"ready"}\n\n');
      writeSnapshot(initial);
    } catch (error) {
      close();
      throw error;
    }

    let queue = Promise.resolve();
    send = () => {
      queue = queue.then(async () => {
        if (closed) return;
        const snapshot = await runtime.channel.tasks(ctx.scope, sessionId);
        if (!closed) writeSnapshot(snapshot);
      }).catch(error => {
        if (closed) return;
        close();
        runtimeLogger.error("Channel projection failed", runtimeDiagnostic(error));
        if (error instanceof RuntimeError && error.code === "DELEGATED_TASK_NAME_MISSING") {
          const data = { type: "error", error: { code: error.code, message: error.message } };
          res.end(`event: tasks\ndata: ${JSON.stringify(data)}\n\n`);
        } else res.destroy(error);
      });
    };
    if (changed) send();
    timer = setInterval(() => res.write(": heartbeat\n\n"), 15000);
    timer.unref();
  }));
  app.get("/v1/sessions/:sessionId/history", route(async (req, res) => {
    res.json(await runtime.history(scope(req).scope, runtimeIdSchema.parse(req.params.sessionId), sessionHistoryQuerySchema.parse(req.query)));
  }));
  app.get(
    "/v1/sessions/:sessionId",
    route(async (req, res) => {
      res.json(
        await runtime.session(
          scope(req).scope,
          runtimeIdSchema.parse(req.params.sessionId),
        ),
      );
    }),
  );
  app.delete(
    "/v1/sessions/:sessionId",
    route(async (req, res) => {
      const ctx = scope(req);
      const sessionId = runtimeIdSchema.parse(req.params.sessionId);
      await runtime.deleteSession(ctx.scope, sessionId);
      runtime.channel.releaseSession(ctx.scope, sessionId);
      res.status(204).end();
    }),
  );
  app.post(
    "/v1/sessions/:sessionId/runs",
    route(async (req, res) => {
      const ctx = scope(req);
      const headers = runtimeAdmissionHeadersSchema.parse(req.headers);
      res
        .status(202)
        .json(
          await runtime.start(
            ctx.host,
            ctx.scope,
            runtimeIdSchema.parse(req.params.sessionId),
            headers["idempotency-key"],
            ctx.correlationId,
            req.body,
          ),
        );
    }),
  );
  app.post("/v1/runs/messages", route(async (req, res) => {
    const { runIds } = runtimeRunMessagesRequestSchema.parse(req.body);
    res.json({ runs: await runtime.store.runMessages(scope(req).scope, runIds) });
  }));
  app.post("/v1/runs/messages/search", route(async (req, res) => {
    const { runIds, text } = runtimeRunMessageSearchRequestSchema.parse(req.body);
    res.json(await runtime.store.searchRunMessages(scope(req).scope, runIds, text));
  }));
  app.get("/v1/runs/:runId/final-reply", route(async (req, res) => {
    res.json(await runtime.store.finalReply(scope(req).scope, runtimeIdSchema.parse(req.params.runId)));
  }));
  app.get(
    "/v1/runs/:runId/status",
    route(async (req, res) => {
      const query = runtimeRunStatusQuerySchema.parse(req.query);
      const gone = new AbortController();
      res.on("close", () => gone.abort());
      const run = await runtime.runStatus(
        scope(req).scope,
        runtimeIdSchema.parse(req.params.runId),
        query.waitFor ? { timeoutMs: query.timeoutMs ?? 30000, signal: gone.signal } : undefined,
      );
      if (!res.writableEnded && !gone.signal.aborted) res.json({ run });
    }),
  );
  app.get(
    "/v1/runs/:runId",
    route(async (req, res) => {
      res.json(
        await runtime.snapshot(
          scope(req).scope,
          runtimeIdSchema.parse(req.params.runId),
        ),
      );
    }),
  );
  app.post(
    "/v1/sessions/:sessionId/run-intents/:runId/cancel",
    route(async (req, res) => {
      const { executionKind } = z.object({
        executionKind: agentAuthoritySchema.shape.executionKind.optional(),
      }).strict().parse(req.body);
      await runtime.closeRunIntent(
        scope(req).scope,
        runtimeIdSchema.parse(req.params.sessionId),
        runtimeIdSchema.parse(req.params.runId),
        executionKind,
      );
      res.status(204).end();
    }),
  );
  app.post(
    "/v1/runs/:runId/cancel",
    route(async (req, res) => {
      z.object({}).strict().parse(req.body);
      res.json(
        await runtime.cancel(
          scope(req).scope,
          runtimeIdSchema.parse(req.params.runId),
        ),
      );
    }),
  );
  app.get(
    "/v1/artifacts/:artifactId/content",
    route(async (req, res) => {
      const artifact = await runtime.store.artifact(
        scope(req).scope,
        runtimeIdSchema.parse(req.params.artifactId),
      );
      const bytes = await runtime.files.read(artifact);
      res.setHeader("Content-Type", artifact.mediaType);
      res.setHeader("ETag", `"${artifact.sha256}"`);
      res.setHeader("Content-Length", artifact.size);
      res.send(bytes);
    }),
  );
  app.get("/v1/runs/:runId/produced-artifacts", route(async (req, res) => {
    const caller = scope(req).scope;
    const runId = runtimeIdSchema.parse(req.params.runId);
    await runtime.store.run(caller, runId);
    res.json(await runtime.store.artifacts(caller, runId));
  }));
  app.get(
    "/v1/runs/:runId/artifacts",
    route(async (req, res) => {
      const ctx = scope(req),
        id = runtimeIdSchema.parse(req.params.runId);
      const atSeq =
        req.query.atSeq === undefined
          ? undefined
          : z.coerce.number().int().nonnegative().parse(req.query.atSeq);
      const target =
        req.query.path === undefined
          ? undefined
          : z.string().parse(req.query.path);
      const checkOtherRuns = z.literal("true").optional().parse(req.query.checkOtherRuns);
      const artifacts = await runtime.store.resolveArtifacts(ctx.scope, id, target, atSeq);
      const samePathInAnotherRun = checkOtherRuns && target !== undefined && atSeq === undefined
        && !artifacts.some(artifact => artifact.runId === id)
        ? await runtime.store.hasArtifactInAnotherRun(ctx.scope, id, target)
        : undefined;
      res.json({ artifacts, ...(samePathInAnotherRun && { samePathInAnotherRun }) });
    }),
  );
  app.get(
    "/v1/artifacts/:artifactId",
    route(async (req, res) => {
      res.json(
        await runtime.store.artifact(
          scope(req).scope,
          runtimeIdSchema.parse(req.params.artifactId),
        ),
      );
    }),
  );
  app.get(
    "/v1/runs/:runId/events",
    route(async (req, res) => {
      const ctx = scope(req);
      const runId = runtimeIdSchema.parse(req.params.runId);
      const cursor = readEventSubscription(req.query);
      // Subscribe before any header is sent: a rejected subscription must stay an HTTP error rather
      // than an empty 200 stream. Frames arriving before the stream opens are buffered in order.
      const buffered: RuntimeStreamFrame[] = [];
      let open = false;
      let closed = false;
      let unsubscribe = () => {};
      let timer: ReturnType<typeof setInterval> | undefined;
      const write = (frame: RuntimeStreamFrame) => {
        if (closed || res.writableEnded || res.destroyed) return;
        res.write(
          `${frame.type === "event" ? `id: ${frame.envelope.cursor.seq}\n` : ""}event: runtime\ndata: ${JSON.stringify(frame)}\n\n`,
        );
        if (
          frame.type === "snapshot_required" ||
          frame.envelope.event.type === "agent_end"
        ) {
          // Stop the heartbeat before ending the response. Otherwise the timer can fire between
          // end() and the socket close event, writing after end and crashing the runtime with
          // ERR_STREAM_WRITE_AFTER_END.
          closed = true;
          if (timer) clearInterval(timer);
          unsubscribe();
          res.end();
        }
      };
      res.on("close", () => {
        closed = true;
        if (timer) clearInterval(timer);
        unsubscribe();
      });
      unsubscribe = await runtime.subscribe(
        ctx.scope,
        runId,
        cursor.afterSeq,
        cursor.streamId,
        (frame) => {
          if (open) write(frame);
          else buffered.push(frame);
        },
      );
      res.set({
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
      });
      res.flushHeaders();
      timer = setInterval(() => {
        if (!closed && !res.destroyed && !res.writableEnded)
          res.write(": heartbeat\n\n");
      }, 15000);
      timer.unref();
      open = true;
      for (const frame of buffered) write(frame);
      if (closed) unsubscribe();
      if (
        (await runtime.store.run(ctx.scope, runId)).run.status !== "running" &&
        !res.writableEnded
      )
        res.end();
    }),
  );
  app.use((_req, _res, next) =>
    next(new RuntimeError(404, "NOT_FOUND", "Runtime endpoint not found")),
  );
  app.use(
    (error: unknown, req: Request, res: Response, _next: NextFunction) => {
      if (res.headersSent) {
        res.end();
        return;
      }
      if ((error as { code?: string }).code === "55P03")
        error = new RuntimeError(409, "WORKSPACE_BUSY", "Workspace is being modified");
      if ((error as { type?: string }).type === "entity.too.large")
        error = new RuntimeError(413, "REQUEST_TOO_LARGE", "The request body exceeds the size limit");
      const status =
        (error instanceof RuntimeError || error instanceof LogQueryError)
          ? error.status
          : error instanceof z.ZodError || error instanceof SyntaxError
            ? 400
            : 500;
      const code =
        (error instanceof RuntimeError || error instanceof LogQueryError)
          ? error.code
          : status === 400
            ? req.path === "/v1/logs" ? "INVALID_LOG_QUERY" : "INVALID_REQUEST"
            : req.path === "/v1/logs" ? "LOG_QUERY_FAILED" : "INTERNAL_ERROR";
      if (status >= 500 && !(error instanceof LogQueryError)) runtimeLogger.error("request failed", runtimeDiagnostic(error));
      // Never echo validation inputs, provider headers, body-parser text or a stack.
      res.status(status).json({
        error: {
          code,
          message:
            (error instanceof RuntimeError || error instanceof LogQueryError)
              ? error.message
              : status === 400
                ? "Invalid request"
                : "Runtime request failed",
        },
        ...(error instanceof RuntimeError && error.details !== undefined ? { details: error.details } : {}),
        correlationId: getServiceLogContext().correlationId,
      });
    },
  );
  return app;
}
