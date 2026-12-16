import { chmod, chown } from "node:fs/promises";
import http, { type IncomingMessage, type OutgoingHttpHeaders, type ServerResponse } from "node:http";
import https from "node:https";
import net, { type AddressInfo, type Socket } from "node:net";
import tls from "node:tls";
import type { AgentSessionRef, AgentUserRecipient } from "@ontomato/contracts/agent-channel";
import {
  evaluateEgressPolicy,
  normalizeEgressHost,
  parseIpLiteral,
  requiresEgressHttpMethodInspection,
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
  detectDeploymentContainerSubnets,
  normalizeProtectedSubnets,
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
  readonly ipDialOverrideForTests?: (ip: string) => ResolvedAddress | null;
  /**
   * Explicit CIDR subnets permanently blocked as deployment container networks.
   * When omitted, detected automatically from the runtime container's non-loopback interfaces.
   */
  readonly protectedSubnets?: readonly string[];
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

/** Default CA trust environment variables injected when not explicitly supplied by the execution. */
export function egressCaEnvironment(caBundlePath: string): Record<string, string> {
  return {
    SSL_CERT_FILE: caBundlePath,
    REQUESTS_CA_BUNDLE: caBundlePath,
    CURL_CA_BUNDLE: caBundlePath,
    NODE_EXTRA_CA_CERTS: caBundlePath,
    GIT_SSL_CAINFO: caBundlePath,
  };
}

/** Mandatory HTTP/HTTPS proxy routing variables enforced on every sandboxed execution. */
export function egressProxyEnvironment(proxyUrl: string): Record<string, string> {
  return {
    HTTP_PROXY: proxyUrl,
    HTTPS_PROXY: proxyUrl,
    http_proxy: proxyUrl,
    https_proxy: proxyUrl,
    NO_PROXY: "127.0.0.1,localhost,::1",
    no_proxy: "127.0.0.1,localhost,::1",
    NODE_USE_ENV_PROXY: "1",
  };
}

/**
 * Standard proxy and ephemeral CA environment variables injected into every sandboxed
 * agent engine and standalone code execution.
 */
export function egressEnvironment(proxyUrl: string, caBundlePath: string): Record<string, string> {
  return {
    ...egressCaEnvironment(caBundlePath),
    ...egressProxyEnvironment(proxyUrl),
  };
}

function formatHostForUrl(host: string): string {
  return host.includes(":") ? `[${host}]` : host;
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
  const formattedHost = formatHostForUrl(params.host);
  outgoing.host = params.port === defaultPort ? formattedHost : `${formattedHost}:${params.port}`;
  return outgoing;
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
  if (socket.destroyed || socket.writableEnded) return;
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
  readonly protectedSubnets: readonly string[];
  private readonly hostResolver: HostResolver;
  private readonly allowLoopbackForTests: boolean;
  private readonly upstreamCaForTests?: string;
  private readonly ipDialOverrideForTests?: (ip: string) => ResolvedAddress | null;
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
    this.ipDialOverrideForTests = options.ipDialOverrideForTests;
    this.protectedSubnets =
      options.protectedSubnets !== undefined
        ? normalizeProtectedSubnets(options.protectedSubnets)
        : detectDeploymentContainerSubnets();
  }

  private resolveDialAddress(resolved: ResolvedAddress): ResolvedAddress {
    if (this.ipDialOverrideForTests) {
      return this.ipDialOverrideForTests(resolved.address) ?? resolved;
    }
    return resolved;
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

  private createSocketAbort(socket: Socket, runSignal?: AbortSignal) {
    const controller = new AbortController();
    const abort = () => {
      if (!controller.signal.aborted) controller.abort();
    };
    if (runSignal?.aborted || socket.destroyed) {
      abort();
    } else {
      runSignal?.addEventListener("abort", abort, { once: true });
      socket.once("close", abort);
    }
    return {
      signal: controller.signal,
      cleanup: () => {
        runSignal?.removeEventListener("abort", abort);
        socket.off("close", abort);
      },
    };
  }

  private startTlsMitm(
    clientSocket: Socket,
    head: Buffer,
    target: { host: string; port: number; resolved: ResolvedAddress },
    resolveContext: EgressContextResolver,
    innerTlsServer: http.Server,
    track: (socket: Socket) => void,
    runSignal?: AbortSignal,
  ): void {
    const leaf = this.ca.leafCredentials(target.host);
    clientSocket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
    // Restore any pipelined ClientHello wire bytes onto the raw TCP socket BEFORE wrapping in TLSSocket.
    if (head.length > 0) {
      clientSocket.unshift(head);
    }
    const tlsSocket = new tls.TLSSocket(clientSocket, {
      isServer: true,
      key: leaf.key,
      cert: leaf.cert,
    });
    track(tlsSocket);
    const onAbort = () => {
      if (!tlsSocket.destroyed) tlsSocket.destroy();
      if (!clientSocket.destroyed) clientSocket.destroy();
    };
    if (runSignal?.aborted) {
      onAbort();
      return;
    }
    runSignal?.addEventListener("abort", onAbort, { once: true });
    tlsSocket.once("close", () => runSignal?.removeEventListener("abort", onAbort));
    tlsSocket.on("error", () => {
      if (!clientSocket.destroyed) clientSocket.destroy();
    });
    this.tunnelMeta.set(tlsSocket, {
      host: target.host,
      port: target.port,
      resolved: target.resolved,
      resolveContext,
    });
    innerTlsServer.emit("connection", tlsSocket);
  }

  private openPassthroughTunnel(params: {
    clientSocket: Socket;
    head: Buffer;
    ctx: EgressRequestContext;
    host: string;
    port: number;
    resolved: ResolvedAddress;
    decisionSource: EgressDecisionSource;
    matchedRule: string | null;
    approverUserId: string | null;
    started: number;
    track: (socket: Socket) => void;
  }): Promise<void> {
    const {
      clientSocket,
      head,
      ctx,
      host,
      port,
      resolved,
      decisionSource,
      matchedRule,
      approverUserId,
      started,
      track,
    } = params;

    if (clientSocket.destroyed || ctx.signal?.aborted) {
      if (!clientSocket.destroyed) clientSocket.destroy();
      return Promise.resolve();
    }

    const dial = this.resolveDialAddress(resolved);

    return new Promise<void>((resolve) => {
      let settled = false;
      let connected = false;

      const upstreamSocket = net.connect({
        host: dial.address,
        port,
        family: dial.family,
        allowHalfOpen: true,
      });
      track(upstreamSocket);

      const teardown = () => {
        ctx.signal?.removeEventListener("abort", onAbort);
      };

      const onAbort = () => {
        upstreamSocket.destroy();
        if (!clientSocket.destroyed) clientSocket.destroy();
      };
      ctx.signal?.addEventListener("abort", onAbort, { once: true });

      const finishBeforeConnect = (statusCode: number | null, errorCode: string | null, rejectStatus?: number, rejectMessage?: string) => {
        if (settled) return;
        settled = true;
        upstreamSocket.setTimeout(0);
        void this.safeRecord(ctx, {
          method: "CONNECT",
          scheme: "https",
          host,
          port,
          path: "",
          decision: "allow",
          decisionSource,
          matchedRule,
          approverUserId,
          statusCode,
          durationMs: performance.now() - started,
          errorCode,
        }).finally(() => {
          teardown();
          if (rejectStatus && rejectMessage && !clientSocket.destroyed) {
            writeConnectRejection(
              clientSocket,
              rejectStatus,
              rejectStatus === 504 ? "Gateway Timeout" : "Bad Gateway",
              rejectMessage,
            );
          } else if (!clientSocket.destroyed) {
            clientSocket.destroy();
          }
          resolve();
        });
      };

      upstreamSocket.setTimeout(UPSTREAM_IDLE_TIMEOUT_MS, () => {
        upstreamSocket.destroy();
        if (!connected) {
          finishBeforeConnect(504, "UPSTREAM_TIMEOUT", 504, "Upstream connection timed out");
        } else if (!clientSocket.destroyed) {
          clientSocket.destroy();
        }
      });

      clientSocket.once("close", (hadError) => {
        if (!upstreamSocket.destroyed) {
          if (!connected || hadError) {
            upstreamSocket.destroy();
          } else if (!upstreamSocket.writableEnded) {
            upstreamSocket.end();
          }
        }
        teardown();
        if (!settled) {
          settled = true;
          resolve();
        }
      });

      upstreamSocket.once("error", (error) => {
        const code = (error as NodeJS.ErrnoException).code ?? "UPSTREAM_ERROR";
        if (!connected) {
          finishBeforeConnect(null, code, 502, `Upstream connection error (${code})`);
        } else {
          teardown();
          if (!clientSocket.destroyed) clientSocket.destroy();
        }
      });

      upstreamSocket.once("close", (hadError) => {
        teardown();
        if (connected && !clientSocket.destroyed) {
          if (hadError) {
            clientSocket.destroy();
          } else if (!clientSocket.writableEnded) {
            clientSocket.end();
          }
        }
      });

      upstreamSocket.once("connect", () => {
        if (settled || clientSocket.destroyed || ctx.signal?.aborted) {
          upstreamSocket.destroy();
          teardown();
          if (!settled) {
            settled = true;
            resolve();
          }
          return;
        }
        connected = true;
        settled = true;
        upstreamSocket.pause();
        void this.safeRecord(ctx, {
          method: "CONNECT",
          scheme: "https",
          host,
          port,
          path: "",
          decision: "allow",
          decisionSource,
          matchedRule,
          approverUserId,
          statusCode: null,
          durationMs: performance.now() - started,
          errorCode: null,
        }).finally(() => {
          if (clientSocket.destroyed || upstreamSocket.destroyed || ctx.signal?.aborted) {
            upstreamSocket.destroy();
            if (!clientSocket.destroyed) clientSocket.destroy();
            teardown();
            resolve();
            return;
          }
          clientSocket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
          if (head.length > 0) {
            upstreamSocket.write(head);
          }
          clientSocket.pipe(upstreamSocket);
          upstreamSocket.pipe(clientSocket);
          upstreamSocket.resume();
          resolve();
        });
      });
    });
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

    let handedOff = false;
    let failed = false;
    const abortClient = () => {
      if (!handedOff && !clientSocket.destroyed) {
        clientSocket.destroy();
      }
    };
    if (ctx.signal?.aborted) {
      abortClient();
      return;
    }
    ctx.signal?.addEventListener("abort", abortClient, { once: true });

    try {
      const authority = parseConnectAuthority(req.url);
      const rawHost = authority?.host ?? "";
      const port = authority?.port ?? 443;
      const safePort = Number.isInteger(port) && port >= 1 && port <= 65535 ? port : 443;
      const safeHost = normalizeEgressHost(rawHost) ?? INVALID_EGRESS_HOST;

      if (!this.egressStore.deployment.enabled) {
        const msg = egressDenialMessage(ctx.language, "deployment_disabled", {
          method: "CONNECT",
          host: safeHost,
          path: "",
        });
        ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method: "CONNECT",
          scheme: "https",
          host: safeHost,
          port: safePort,
          path: "",
          decision: "deny",
          decisionSource: "deployment_disabled",
          matchedRule: null,
          approverUserId: null,
          statusCode: 403,
          durationMs: performance.now() - started,
          errorCode: "DEPLOYMENT_DISABLED",
        });
        handedOff = true;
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
        this.protectedSubnets,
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
        const errorCode =
          validation.reason === "private_network_blocked" && validation.permanentlyBlocked
            ? "PROTECTED_NETWORK_BLOCKED"
            : validation.reason.toUpperCase();
        const msg =
          validation.reason === "dns_failed"
            ? `DNS resolution failed for ${validation.host}: ${validation.detail}`
            : egressDenialMessage(
                ctx.language,
                decisionSource,
                { method: "CONNECT", host: validation.host, path: "" },
                { permanentlyBlocked: validation.permanentlyBlocked },
              );
        if (validation.reason !== "dns_failed" && !ctx.signal?.aborted) ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method: "CONNECT",
          scheme: "https",
          host: validation.host,
          port: validation.port,
          path: "",
          decision: "deny",
          decisionSource,
          matchedRule: null,
          approverUserId: null,
          statusCode: status,
          durationMs: performance.now() - started,
          errorCode,
        });
        if (!clientSocket.destroyed && !ctx.signal?.aborted) {
          handedOff = true;
          writeConnectRejection(clientSocket, status, reasonPhrase, msg);
        }
        return;
      }
      if (clientSocket.destroyed || ctx.signal?.aborted) return;

      const domainPolicy = await this.egressStore.getDomainPolicy(ctx.domainId);
      if (clientSocket.destroyed || ctx.signal?.aborted) return;

      // Terminate TLS ONLY when effective rules restrict this target by HTTP method.
      if (requiresEgressHttpMethodInspection(this.egressStore.deployment, domainPolicy, validation.host)) {
        handedOff = true;
        ctx.signal?.removeEventListener("abort", abortClient);
        this.startTlsMitm(clientSocket, head, validation, resolveContext, innerTlsServer, track, ctx.signal);
        return;
      }

      // No method-level restriction applies: decide at CONNECT time and forward encrypted TLS verbatim.
      const evaluation = evaluateEgressPolicy(this.egressStore.deployment, domainPolicy, {
        host: validation.host,
        method: "CONNECT",
      });

      let allowed = evaluation.action === "allow";
      let decisionSource: EgressDecisionSource = evaluation.source;
      let matchedRule: string | null = evaluation.matchedRule;
      let approverUserId: string | null = null;

      if (evaluation.action === "ask") {
        if (!ctx.interactive) {
          allowed = false;
          decisionSource = "approval_unavailable";
        } else {
          const socketAbort = this.createSocketAbort(clientSocket, ctx.signal);
          try {
            const outcome = await this.approvals.requestApproval({
              ...ctx.interactive,
              language: ctx.language,
              target: { method: "CONNECT", host: validation.host, path: "" },
              signal: socketAbort.signal,
            });
            allowed = outcome.allowed;
            decisionSource = outcome.decisionSource;
            approverUserId = outcome.approverUserId;
          } finally {
            socketAbort.cleanup();
          }
        }
      }

      if (clientSocket.destroyed || ctx.signal?.aborted) return;

      // Re-evaluate after interactive approval so newly added deny or method-restricted rules apply immediately.
      if (allowed && evaluation.action === "ask") {
        const latestPolicy = await this.egressStore.getDomainPolicy(ctx.domainId);
        if (clientSocket.destroyed || ctx.signal?.aborted) return;
        if (requiresEgressHttpMethodInspection(this.egressStore.deployment, latestPolicy, validation.host)) {
          handedOff = true;
          ctx.signal?.removeEventListener("abort", abortClient);
          this.startTlsMitm(clientSocket, head, validation, resolveContext, innerTlsServer, track, ctx.signal);
          return;
        }
        const latestEvaluation = evaluateEgressPolicy(this.egressStore.deployment, latestPolicy, {
          host: validation.host,
          method: "CONNECT",
        });
        if (latestEvaluation.action === "deny") {
          allowed = false;
          decisionSource = latestEvaluation.source;
          matchedRule = latestEvaluation.matchedRule;
          approverUserId = null;
        }
      }

      if (!allowed) {
        const msg = egressDenialMessage(ctx.language, decisionSource, {
          method: "CONNECT",
          host: validation.host,
          path: "",
        });
        ctx.onDenied?.(msg);
        await this.safeRecord(ctx, {
          method: "CONNECT",
          scheme: "https",
          host: validation.host,
          port: validation.port,
          path: "",
          decision: "deny",
          decisionSource,
          matchedRule,
          approverUserId,
          statusCode: 403,
          durationMs: performance.now() - started,
          errorCode: decisionSource.toUpperCase(),
        });
        handedOff = true;
        writeConnectRejection(clientSocket, 403, "Forbidden", msg);
        return;
      }

      handedOff = true;
      ctx.signal?.removeEventListener("abort", abortClient);
      await this.openPassthroughTunnel({
        clientSocket,
        head,
        ctx,
        host: validation.host,
        port: validation.port,
        resolved: validation.resolved,
        decisionSource,
        matchedRule,
        approverUserId,
        started,
        track,
      });
    } catch (error) {
      failed = true;
      throw error;
    } finally {
      ctx.signal?.removeEventListener("abort", abortClient);
      // On cancellation or early normal return before handoff, close clientSocket immediately;
      // on thrown errors let the outer CONNECT catch handler write its 502 response and close.
      if (!handedOff && !failed && !clientSocket.destroyed) {
        clientSocket.destroy();
      }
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
        this.protectedSubnets,
      );
      if (!validation.ok) {
        const decisionSource: EgressDecisionSource =
          validation.reason === "private_network_blocked"
            ? "private_network_blocked"
            : validation.reason === "invalid_target"
              ? "invalid_target"
              : "default_policy";
        const status = validation.reason === "dns_failed" ? 502 : 403;
        const errorCode =
          validation.reason === "private_network_blocked" && validation.permanentlyBlocked
            ? "PROTECTED_NETWORK_BLOCKED"
            : validation.reason.toUpperCase();
        const msg =
          validation.reason === "dns_failed"
            ? `DNS resolution failed for ${validation.host}: ${validation.detail}`
            : egressDenialMessage(
                ctx.language,
                decisionSource,
                { method, host: validation.host, path: auditPath },
                { permanentlyBlocked: validation.permanentlyBlocked },
              );
        if (validation.reason !== "dns_failed" && !requestAbort.signal.aborted) ctx.onDenied?.(msg);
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
          errorCode,
        });
        if (!requestAbort.signal.aborted) {
          this.sendDenial(res, status, msg);
        } else if (!res.destroyed) {
          res.destroy();
        }
        return;
      }
      if (requestAbort.signal.aborted) {
        if (!res.destroyed) res.destroy();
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
        parsed = new URL(req.url || "/", `https://${formatHostForUrl(meta.host)}:${meta.port}`);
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

    const dial = this.resolveDialAddress(resolved);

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
      const isIpHost = parseIpLiteral(host) !== null;
      const requestOptions: https.RequestOptions = {
        agent: false,
        hostname: dial.address,
        port,
        family: dial.family,
        path: upstreamPath,
        method,
        headers,
        ...(scheme === "https"
          ? {
              ...(isIpHost ? {} : { servername: host }),
              rejectUnauthorized: true,
              checkServerIdentity: (_hostname, cert) => tls.checkServerIdentity(host, cert),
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
