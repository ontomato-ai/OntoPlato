import { chmod, chown } from "node:fs/promises";
import http, { type IncomingMessage, type OutgoingHttpHeaders, type ServerResponse } from "node:http";
import https from "node:https";
import type { AddressInfo, Socket } from "node:net";
import tls from "node:tls";
import type { AgentSessionRef, AgentUserRecipient } from "@ontomato/contracts/agent-channel";
import {
  evaluateEgressPolicy,
  normalizeEgressHost,
  type EgressDecisionSource,
  type EgressSourceKind,
} from "@ontomato/contracts/sandbox-egress";
import { runtimeLogger, runtimeDiagnostic } from "../logging";
import type { Scope } from "../store";
import type { EgressApprovalCoordinator } from "./approvals";
import type { EgressCertificateAuthority } from "./ca";
import { egressDenialMessage } from "./messages";
import {
  INVALID_EGRESS_HOST,
  defaultHostResolver,
  validateAndResolveEgressTarget,
  type HostResolver,
  type ResolvedAddress,
} from "./network-guard";
import type { RuntimeEgressStore } from "./store";

const UPSTREAM_IDLE_TIMEOUT_MS = 60_000;

export interface EgressInteractiveContext {
  readonly sourceScope: Scope;
  readonly sourceSession: AgentSessionRef;
  readonly sourceRunId: string;
  readonly rootRunId: string;
  readonly recipient: AgentUserRecipient;
  readonly recipientScope: Scope;
  readonly initiatorUserId: string;
}

export interface EgressRequestContext {
  readonly domainId: string;
  readonly hostId: string;
  readonly sourceKind: EgressSourceKind;
  readonly sessionId: string | null;
  readonly runId: string | null;
  readonly actorUserId: string | null;
  readonly callerKind: string | null;
  readonly callerId: string | null;
  readonly callerName: string | null;
  readonly language: string;
  readonly signal?: AbortSignal;
  readonly interactive?: EgressInteractiveContext;
  readonly onDenied?: (message: string) => void;
}

export type EgressContextResolver = () => EgressRequestContext;

export interface SandboxEgressProxyOptions {
  readonly hostResolver?: HostResolver;
  readonly allowLoopbackForTests?: boolean;
  readonly upstreamCaForTests?: string;
}

interface TunnelMetadata {
  readonly host: string;
  readonly port: number;
  readonly resolved: ResolvedAddress;
  readonly resolveContext: EgressContextResolver;
}

const HOP_BY_HOP_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "proxy-connection",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
]);

/**
 * Standard proxy and ephemeral CA environment variables injected into every sandboxed
 * agent engine and standalone code execution.
 */
export function egressEnvironment(proxyUrl: string, caBundlePath: string): Record<string, string> {
  return {
    HTTP_PROXY: proxyUrl,
    HTTPS_PROXY: proxyUrl,
    http_proxy: proxyUrl,
    https_proxy: proxyUrl,
    NO_PROXY: "127.0.0.1,localhost,::1",
    no_proxy: "127.0.0.1,localhost,::1",
    NODE_USE_ENV_PROXY: "1",
    SSL_CERT_FILE: caBundlePath,
    REQUESTS_CA_BUNDLE: caBundlePath,
    CURL_CA_BUNDLE: caBundlePath,
    NODE_EXTRA_CA_CERTS: caBundlePath,
    GIT_SSL_CAINFO: caBundlePath,
  };
}

/**
 * Prepares upstream request headers by stripping hop-by-hop proxy headers and setting Host.
 * Future supervisor-side credential injection hooks cleanly at this single seam.
 */
function prepareUpstreamHeaders(params: {
  host: string;
  port: number;
  scheme: "http" | "https";
  headers: IncomingMessage["headers"];
}): OutgoingHttpHeaders {
  const defaultPort = params.scheme === "https" ? 443 : 80;
  const connectionTokens = new Set(
    String(params.headers.connection ?? "")
      .split(",")
      .map((part) => part.trim().toLowerCase())
      .filter(Boolean),
  );
  const outgoing: OutgoingHttpHeaders = {};
  for (const [key, value] of Object.entries(params.headers)) {
    const lower = key.toLowerCase();
    if (HOP_BY_HOP_HEADERS.has(lower) || connectionTokens.has(lower) || lower === "host") {
      continue;
    }
    if (value !== undefined) outgoing[key] = value;
  }
  outgoing.host = params.port === defaultPort ? params.host : `${params.host}:${params.port}`;
  return outgoing;
}

function pinnedLookup(resolved: ResolvedAddress) {
  return (
    _hostname: string,
    options:
      | { all?: boolean }
      | ((err: NodeJS.ErrnoException | null, address: unknown, family?: number) => void),
    callback?: (err: NodeJS.ErrnoException | null, address: unknown, family?: number) => void,
  ) => {
    const cb = typeof options === "function" ? options : callback!;
    const all = typeof options === "object" && options !== null && options.all === true;
    if (all) {
      cb(null, [{ address: resolved.address, family: resolved.family }]);
    } else {
      cb(null, resolved.address, resolved.family);
    }
  };
}

function parseConnectAuthority(raw: string | undefined): { host: string; port: number } | null {
  if (!raw) return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith("[")) {
    const close = trimmed.indexOf("]");
    if (close < 0) return null;
    const host = trimmed.slice(1, close);
    const rest = trimmed.slice(close + 1);
    const port = rest.startsWith(":") ? Number(rest.slice(1)) : 443;
    return { host, port };
  }
  const colon = trimmed.lastIndexOf(":");
  if (colon < 0) return { host: trimmed, port: 443 };
  return {
    host: trimmed.slice(0, colon),
    port: Number(trimmed.slice(colon + 1)),
  };
}

function writeConnectRejection(socket: Socket, statusCode: number, reasonPhrase: string, message: string): void {
  const body = Buffer.from(message, "utf8");
  const response = [
    `HTTP/1.1 ${statusCode} ${reasonPhrase}`,
    "Content-Type: text/plain; charset=utf-8",
    `Content-Length: ${body.length}`,
    "Connection: close",
    "",
    "",
  ].join("\r\n");
  socket.end(Buffer.concat([Buffer.from(response, "ascii"), body]));
}

/**
 * Unified supervisor-side HTTP/HTTPS egress proxy for all sandboxed executions
 * (agent sessions and standalone Action/Function code executions).
 */
export class SandboxEgressProxy {
  private readonly hostResolver: HostResolver;
  private readonly allowLoopbackForTests: boolean;
  private readonly upstreamCaForTests?: string;
  private readonly tunnelMeta = new WeakMap<Socket, TunnelMetadata>();

  constructor(
    private readonly ca: EgressCertificateAuthority,
    private readonly egressStore: RuntimeEgressStore,
    private readonly approvals: EgressApprovalCoordinator,
    options: SandboxEgressProxyOptions = {},
  ) {
    this.hostResolver = options.hostResolver ?? defaultHostResolver;
    this.allowLoopbackForTests = options.allowLoopbackForTests ?? false;
    this.upstreamCaForTests = options.upstreamCaForTests;
  }

  /** Binds a dedicated proxy instance onto a Unix socket mounted into an nsjail sandbox. */
  async bindUnixSocket(
    socketPath: string,
    uid: number,
    resolveContext: EgressContextResolver,
  ): Promise<() => Promise<void>> {
    const { server, close } = this.createServerPair(resolveContext);
    try {
      await new Promise<void>((resolve, reject) => {
        server.once("error", reject);
        server.listen(socketPath, () => {
          server.off("error", reject);
          resolve();
        });
      });
      await chown(socketPath, uid, uid);
      await chmod(socketPath, 0o600);
      return close;
    } catch (error) {
      await close();
      throw error;
    }
  }

  /** Binds a dedicated proxy instance onto 127.0.0.1 for development mode and tests. */
  async bindLoopback(
    resolveContext: EgressContextResolver,
  ): Promise<{ url: string; close: () => Promise<void> }> {
    const { server, close } = this.createServerPair(resolveContext);
    try {
      await new Promise<void>((resolve, reject) => {
        server.once("error", reject);
        server.listen(0, "127.0.0.1", () => {
          server.off("error", reject);
          resolve();
        });
      });
      const address = server.address() as AddressInfo;
      return { url: `http://127.0.0.1:${address.port}`, close };
    } catch (error) {
      await close();
      throw error;
    }
  }

  private createServerPair(resolveContext: EgressContextResolver) {
    const sockets = new Set<Socket>();
    const track = (socket: Socket) => {
      sockets.add(socket);
      socket.once("close", () => sockets.delete(socket));
    };

    const innerTlsServer = http.createServer((req, res) => {
      const meta = this.tunnelMeta.get(req.socket);
      if (!meta) {
        res.statusCode = 400;
        res.end("Missing TLS tunnel context");
        return;
      }
      void this.handleInnerHttpsRequest(req, res, meta).catch((error) => {
        runtimeLogger.warn("Unhandled error in sandbox HTTPS egress handler", runtimeDiagnostic(error));
        if (!res.headersSent && !res.destroyed) {
          this.sendDenial(res, 502, "Sandbox egress proxy internal error");
        } else if (!res.destroyed) {
          res.destroy();
        }
      });
    });
    innerTlsServer.on("clientError", (_err, socket) => {
      if (!socket.destroyed) socket.destroy();
    });

    const server = http.createServer((req, res) => {
      void this.handlePlainHttpRequest(req, res, resolveContext()).catch((error) => {
        runtimeLogger.warn("Unhandled error in sandbox HTTP egress handler", runtimeDiagnostic(error));
        if (!res.headersSent && !res.destroyed) {
          this.sendDenial(res, 502, "Sandbox egress proxy internal error");
        } else if (!res.destroyed) {
          res.destroy();
        }
      });
    });
    server.on("connection", track);
    server.on("clientError", (_err, socket) => {
      if (!socket.destroyed) socket.destroy();
    });
    server.on("connect", (req, clientSocket, head) => {
      const socket = clientSocket as Socket;
      track(socket);
      void this.handleConnect(req, socket, head, resolveContext, innerTlsServer, track).catch((error) => {
        runtimeLogger.warn("Unhandled error in sandbox CONNECT egress handler", runtimeDiagnostic(error));
        if (!socket.destroyed) {
          writeConnectRejection(socket, 502, "Bad Gateway", "Sandbox egress proxy internal error");
        }
      });
    });

    const close = async () => {
      for (const socket of sockets) socket.destroy();
      await new Promise<void>((resolve) => {
        if (!server.listening) {
          resolve();
          return;
        }
        server.close(() => resolve());
      });
      innerTlsServer.close();
    };
    return { server, close };
  }

  private async handleConnect(
    req: IncomingMessage,
    clientSocket: Socket,
    head: Buffer,
    resolveContext: EgressContextResolver,
    innerTlsServer: http.Server,
    track: (socket: Socket) => void,
  ): Promise<void> {
    const started = performance.now();
    const ctx = resolveContext();
    clientSocket.on("error", () => {});

    const authority = parseConnectAuthority(req.url);
    const rawHost = authority?.host ?? "";
    const port = authority?.port ?? 443;
    const safePort = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : 443;
    const safeHost = normalizeEgressHost(rawHost) ?? INVALID_EGRESS_HOST;

    if (!this.egressStore.deployment.enabled) {
      const msg = egressDenialMessage(ctx.language, "deployment_disabled", {
        method: "CONNECT",
        host: safeHost,
        path: "/",
      });
      ctx.onDenied?.(msg);
      await this.safeRecord(ctx, {
        method: "CONNECT",
        scheme: "https",
        host: safeHost,
        port: safePort,
        path: "/",
        decision: "deny",
        decisionSource: "deployment_disabled",
        matchedRule: null,
        approverUserId: null,
        statusCode: 403,
        durationMs: performance.now() - started,
        errorCode: "DEPLOYMENT_DISABLED",
      });
      writeConnectRejection(clientSocket, 403, "Forbidden", msg);
      return;
    }

    const validation = await validateAndResolveEgressTarget(
      rawHost,
      port,
      this.egressStore.deployment.allowPrivateNetworks,
      this.hostResolver,
      this.allowLoopbackForTests,
      443,
    );
    if (!validation.ok) {
      const decisionSource: EgressDecisionSource =
        validation.reason === "private_network_blocked"
          ? "private_network_blocked"
          : validation.reason === "invalid_target"
            ? "invalid_target"
            : "default_policy";
      const status = validation.reason === "dns_failed" ? 502 : 403;
      const reasonPhrase = status === 502 ? "Bad Gateway" : "Forbidden";
      const msg =
        validation.reason === "dns_failed"
          ? `DNS resolution failed for ${validation.host}: ${validation.detail}`
          : egressDenialMessage(ctx.language, decisionSource, {
              method: "CONNECT",
              host: validation.host,
              path: "/",
            });
      if (validation.reason !== "dns_failed") ctx.onDenied?.(msg);
      await this.safeRecord(ctx, {
        method: "CONNECT",
        scheme: "https",
        host: validation.host,
        port: validation.port,
        path: "/",
        decision: "deny",
        decisionSource,
        matchedRule: null,
        approverUserId: null,
        statusCode: status,
        durationMs: performance.now() - started,
        errorCode: validation.reason.toUpperCase(),
      });
      writeConnectRejection(clientSocket, status, reasonPhrase, msg);
      return;
    }

    const leaf = this.ca.leafCredentials(validation.host);
    clientSocket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
    const tlsSocket = new tls.TLSSocket(clientSocket, {
      isServer: true,
      key: leaf.key,
      cert: leaf.cert,
    });
    track(tlsSocket);
    tlsSocket.on("error", () => {
      if (!clientSocket.destroyed) clientSocket.destroy();
    });
    this.tunnelMeta.set(tlsSocket, {
      host: validation.host,
      port: validation.port,
      resolved: validation.resolved,
      resolveContext,
    });
    innerTlsServer.emit("connection", tlsSocket);
    if (head.length > 0) {
      tlsSocket.unshift(head);
    }
  }

  private createRequestAbort(req: IncomingMessage, res: ServerResponse, runSignal?: AbortSignal) {
    const controller = new AbortController();
    const abort = () => {
      if (!controller.signal.aborted) controller.abort();
    };
    const onClose = () => {
      if (!res.writableFinished) abort();
    };
    if (runSignal?.aborted || req.destroyed || res.destroyed) {
      abort();
    } else {
      runSignal?.addEventListener("abort", abort, { once: true });
      req.once("aborted", abort);
      res.once("close", onClose);
    }
    return {
      signal: controller.signal,
      cleanup: () => {
        runSignal?.removeEventListener("abort", abort);
        req.off("aborted", abort);
        res.off("close", onClose);
      },
    };
  }

  private async handlePlainHttpRequest(
    req: IncomingMessage,
    res: ServerResponse,
    ctx: EgressRequestContext,
  ): Promise<void> {
    req.pause();
    const started = performance.now();
    const method = (req.method ?? "GET").toUpperCase();
    const requestAbort = this.createRequestAbort(req, res, ctx.signal);

    try {
      let parsed: URL;
      try {
        parsed = new URL(req.url ?? "");
        if (parsed.protocol !== "http:") {
          throw new Error("Only http:// targets are supported on plain proxy requests");
        }
      } catch {
        const msg = egressDenialMessage(ctx.language, "invalid_target", {
          method,
          host: INVALID_EGRESS_HOST,
          path: "/",
        });
        ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method,
          scheme: "http",
          host: INVALID_EGRESS_HOST,
          port: 80,
          path: "/",
          decision: "deny",
          decisionSource: "invalid_target",
          matchedRule: null,
          approverUserId: null,
          statusCode: 400,
          durationMs: performance.now() - started,
          errorCode: "INVALID_TARGET",
        });
        this.sendDenial(res, 400, msg);
        return;
      }

      const rawHost = parsed.hostname;
      const safeHost = normalizeEgressHost(rawHost) ?? INVALID_EGRESS_HOST;
      const port = parsed.port ? Number(parsed.port) : 80;
      const safePort = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : 80;
      const auditPath = parsed.pathname || "/";
      const upstreamPath = `${parsed.pathname || "/"}${parsed.search}`;

      if (!this.egressStore.deployment.enabled) {
        const msg = egressDenialMessage(ctx.language, "deployment_disabled", {
          method,
          host: safeHost,
          path: auditPath,
        });
        ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method,
          scheme: "http",
          host: safeHost,
          port: safePort,
          path: auditPath,
          decision: "deny",
          decisionSource: "deployment_disabled",
          matchedRule: null,
          approverUserId: null,
          statusCode: 403,
          durationMs: performance.now() - started,
          errorCode: "DEPLOYMENT_DISABLED",
        });
        this.sendDenial(res, 403, msg);
        return;
      }

      const validation = await validateAndResolveEgressTarget(
        rawHost,
        port,
        this.egressStore.deployment.allowPrivateNetworks,
        this.hostResolver,
        this.allowLoopbackForTests,
        80,
      );
      if (requestAbort.signal.aborted) return;
      if (!validation.ok) {
        const decisionSource: EgressDecisionSource =
          validation.reason === "private_network_blocked"
            ? "private_network_blocked"
            : validation.reason === "invalid_target"
              ? "invalid_target"
              : "default_policy";
        const status = validation.reason === "dns_failed" ? 502 : 403;
        const msg =
          validation.reason === "dns_failed"
            ? `DNS resolution failed for ${validation.host}: ${validation.detail}`
            : egressDenialMessage(ctx.language, decisionSource, {
                method,
                host: validation.host,
                path: auditPath,
              });
        if (validation.reason !== "dns_failed") ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method,
          scheme: "http",
          host: validation.host,
          port: validation.port,
          path: auditPath,
          decision: "deny",
          decisionSource,
          matchedRule: null,
          approverUserId: null,
          statusCode: status,
          durationMs: performance.now() - started,
          errorCode: validation.reason.toUpperCase(),
        });
        this.sendDenial(res, status, msg);
        return;
      }

      await this.evaluateAndForward({
        req,
        res,
        ctx,
        requestSignal: requestAbort.signal,
        scheme: "http",
        host: validation.host,
        port: validation.port,
        resolved: validation.resolved,
        method,
        auditPath,
        upstreamPath,
        started,
      });
    } finally {
      requestAbort.cleanup();
    }
  }

  private async handleInnerHttpsRequest(
    req: IncomingMessage,
    res: ServerResponse,
    meta: TunnelMetadata,
  ): Promise<void> {
    req.pause();
    const started = performance.now();
    const method = (req.method ?? "GET").toUpperCase();
    const ctx = meta.resolveContext();
    const requestAbort = this.createRequestAbort(req, res, ctx.signal);

    try {
      let parsed: URL;
      try {
        parsed = new URL(req.url || "/", `https://${meta.host}:${meta.port}`);
      } catch {
        const msg = egressDenialMessage(ctx.language, "invalid_target", {
          method,
          host: meta.host,
          path: "/",
        });
        ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method,
          scheme: "https",
          host: meta.host,
          port: meta.port,
          path: "/",
          decision: "deny",
          decisionSource: "invalid_target",
          matchedRule: null,
          approverUserId: null,
          statusCode: 400,
          durationMs: performance.now() - started,
          errorCode: "INVALID_TARGET",
        });
        this.sendDenial(res, 400, msg);
        return;
      }
      const auditPath = parsed.pathname || "/";
      const upstreamPath = `${parsed.pathname || "/"}${parsed.search}`;

      await this.evaluateAndForward({
        req,
        res,
        ctx,
        requestSignal: requestAbort.signal,
        scheme: "https",
        host: meta.host,
        port: meta.port,
        resolved: meta.resolved,
        method,
        auditPath,
        upstreamPath,
        started,
      });
    } finally {
      requestAbort.cleanup();
    }
  }

  private async evaluateAndForward(params: {
    req: IncomingMessage;
    res: ServerResponse;
    ctx: EgressRequestContext;
    requestSignal: AbortSignal;
    scheme: "http" | "https";
    host: string;
    port: number;
    resolved: ResolvedAddress;
    method: string;
    auditPath: string;
    upstreamPath: string;
    started: number;
  }): Promise<void> {
    const { req, res, ctx, requestSignal, scheme, host, port, resolved, method, auditPath, upstreamPath, started } = params;
    if (requestSignal.aborted) return;

    const domainPolicy = await this.egressStore.getDomainPolicy(ctx.domainId);
    if (requestSignal.aborted) return;

    const evaluation = evaluateEgressPolicy(this.egressStore.deployment, domainPolicy, { host, method });

    let allowed = evaluation.action === "allow";
    let decisionSource: EgressDecisionSource = evaluation.source;
    let matchedRule: string | null = evaluation.matchedRule;
    let approverUserId: string | null = null;

    if (evaluation.action === "ask") {
      if (!ctx.interactive) {
        allowed = false;
        decisionSource = "approval_unavailable";
      } else {
        const outcome = await this.approvals.requestApproval({
          ...ctx.interactive,
          language: ctx.language,
          target: { method, host, path: auditPath },
          signal: requestSignal,
        });
        allowed = outcome.allowed;
        decisionSource = outcome.decisionSource;
        approverUserId = outcome.approverUserId;
      }
    }

    if (requestSignal.aborted) return;

    // Re-evaluate current policy after waiting for interactive approval so any newly added deny rule wins immediately.
    if (allowed && evaluation.action === "ask") {
      const latestPolicy = await this.egressStore.getDomainPolicy(ctx.domainId);
      if (requestSignal.aborted) return;
      const latestEvaluation = evaluateEgressPolicy(this.egressStore.deployment, latestPolicy, { host, method });
      if (latestEvaluation.action === "deny") {
        allowed = false;
        decisionSource = latestEvaluation.source;
        matchedRule = latestEvaluation.matchedRule;
        approverUserId = null;
      }
    }

    if (!allowed) {
      const msg = egressDenialMessage(ctx.language, decisionSource, { method, host, path: auditPath });
      ctx.onDenied?.(msg);
      await this.safeRecord(ctx, {
        method,
        scheme,
        host,
        port,
        path: auditPath,
        decision: "deny",
        decisionSource,
        matchedRule,
        approverUserId,
        statusCode: 403,
        durationMs: performance.now() - started,
        errorCode: decisionSource.toUpperCase(),
      });
      this.sendDenial(res, 403, msg);
      return;
    }

    if (requestSignal.aborted) return;

    await this.forwardUpstream({
      req,
      res,
      ctx,
      requestSignal,
      scheme,
      host,
      port,
      resolved,
      method,
      auditPath,
      upstreamPath,
      decisionSource,
      matchedRule,
      approverUserId,
      started,
    });
  }

  private forwardUpstream(params: {
    req: IncomingMessage;
    res: ServerResponse;
    ctx: EgressRequestContext;
    requestSignal: AbortSignal;
    scheme: "http" | "https";
    host: string;
    port: number;
    resolved: ResolvedAddress;
    method: string;
    auditPath: string;
    upstreamPath: string;
    decisionSource: EgressDecisionSource;
    matchedRule: string | null;
    approverUserId: string | null;
    started: number;
  }): Promise<void> {
    const {
      req,
      res,
      ctx,
      requestSignal,
      scheme,
      host,
      port,
      resolved,
      method,
      auditPath,
      upstreamPath,
      decisionSource,
      matchedRule,
      approverUserId,
      started,
    } = params;

    if (requestSignal.aborted) return Promise.resolve();

    return new Promise<void>((resolve) => {
      let settled = false;
      let recorded = false;
      let activeUpstreamRes: IncomingMessage | null = null;

      const finishRecord = async (statusCode: number | null, errorCode: string | null) => {
        if (recorded) return;
        recorded = true;
        await this.safeRecord(ctx, {
          method,
          scheme,
          host,
          port,
          path: auditPath,
          decision: "allow",
          decisionSource,
          matchedRule,
          approverUserId,
          statusCode,
          durationMs: performance.now() - started,
          errorCode,
        });
      };

      const headers = prepareUpstreamHeaders({ host, port, scheme, headers: req.headers });
      const requestOptions: https.RequestOptions = {
        agent: false,
        hostname: host,
        port,
        path: upstreamPath,
        method,
        headers,
        lookup: pinnedLookup(resolved) as unknown as https.RequestOptions["lookup"],
        ...(scheme === "https"
          ? {
              servername: host,
              rejectUnauthorized: true,
              ...(this.upstreamCaForTests ? { ca: this.upstreamCaForTests } : {}),
            }
          : {}),
      };

      const upstreamReq =
        scheme === "https" ? https.request(requestOptions) : http.request(requestOptions);

      const cleanupListeners = () => {
        requestSignal.removeEventListener("abort", onAbort);
      };

      const finalize = (statusCode: number | null, errorCode: string | null, afterRecord: () => void) => {
        if (settled) return;
        settled = true;
        cleanupListeners();
        void finishRecord(statusCode, errorCode).finally(() => {
          afterRecord();
          resolve();
        });
      };

      const onAbort = () => {
        upstreamReq.destroy();
        activeUpstreamRes?.destroy();
        finalize(null, "REQUEST_ABORTED", () => {
          if (!res.destroyed) res.destroy();
        });
      };
      requestSignal.addEventListener("abort", onAbort, { once: true });

      upstreamReq.setTimeout(UPSTREAM_IDLE_TIMEOUT_MS, () => {
        upstreamReq.destroy();
        activeUpstreamRes?.destroy();
        finalize(504, "UPSTREAM_TIMEOUT", () => {
          if (!res.headersSent && !res.destroyed) {
            this.sendDenial(res, 504, "Upstream connection timed out");
          } else if (!res.destroyed) {
            res.destroy();
          }
        });
      });

      upstreamReq.on("response", (upstreamRes) => {
        activeUpstreamRes = upstreamRes;
        if (requestSignal.aborted) {
          upstreamRes.destroy();
          return;
        }
        const statusCode = upstreamRes.statusCode ?? 502;
        const responseHeaders: OutgoingHttpHeaders = {};
        for (const [key, value] of Object.entries(upstreamRes.headers)) {
          if (HOP_BY_HOP_HEADERS.has(key.toLowerCase())) continue;
          if (value !== undefined) responseHeaders[key] = value;
        }
        res.writeHead(statusCode, upstreamRes.statusMessage, responseHeaders);
        upstreamRes.pipe(res, { end: false });
        upstreamRes.on("end", () => {
          finalize(statusCode, null, () => {
            if (!res.destroyed && !res.writableEnded) res.end();
          });
        });
        upstreamRes.on("error", (error) => {
          const code = (error as NodeJS.ErrnoException).code ?? "UPSTREAM_STREAM_ERROR";
          finalize(statusCode, code, () => {
            if (!res.destroyed) res.destroy();
          });
        });
      });

      upstreamReq.on("error", (error) => {
        const code = (error as NodeJS.ErrnoException).code ?? "UPSTREAM_ERROR";
        finalize(null, code, () => {
          if (!res.headersSent && !res.destroyed) {
            this.sendDenial(res, 502, `Upstream connection error (${code})`);
          } else if (!res.destroyed) {
            res.destroy();
          }
        });
      });

      req.pipe(upstreamReq);
      req.resume();
    });
  }

  private sendDenial(res: ServerResponse, statusCode: number, message: string): void {
    if (res.destroyed || res.writableEnded) return;
    const body = Buffer.from(message, "utf8");
    res.writeHead(statusCode, {
      "Content-Type": "text/plain; charset=utf-8",
      "Content-Length": body.length,
      Connection: "close",
    });
    res.end(body);
  }

  private async safeRecord(
    ctx: EgressRequestContext,
    entry: {
      method: string;
      scheme: "http" | "https";
      host: string;
      port: number;
      path: string;
      decision: "allow" | "deny";
      decisionSource: EgressDecisionSource;
      matchedRule: string | null;
      approverUserId: string | null;
      statusCode: number | null;
      durationMs: number;
      errorCode: string | null;
    },
  ): Promise<void> {
    try {
      await this.egressStore.record({
        domainId: ctx.domainId,
        sourceKind: ctx.sourceKind,
        hostId: ctx.hostId,
        sessionId: ctx.sessionId,
        runId: ctx.runId,
        actorUserId: ctx.actorUserId,
        callerKind: ctx.callerKind,
        callerId: ctx.callerId,
        callerName: ctx.callerName,
        ...entry,
      });
    } catch (error) {
      runtimeLogger.warn("Failed to persist sandbox egress record", runtimeDiagnostic(error));
    }
  }
}
