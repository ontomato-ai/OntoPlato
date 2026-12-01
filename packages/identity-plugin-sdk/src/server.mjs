import http from "node:http";
import { randomUUID } from "node:crypto";
import {
  PluginContractError,
  isSafeRelativeRedirect,
  isValidEntryPath,
  toErrorPayload,
  validateDirectorySnapshot,
  validateIcon,
  validateLocalizedMap,
  validateManifest,
  PLUGIN_ID_REGEX,
} from "./contract.mjs";
import {
  CONTRACT_VERSION,
  createSignatureVerifier,
  signHeaders,
} from "./signing.mjs";

const DEFAULT_MAX_BODY_BYTES = 2 * 1024 * 1024;
const REDIRECT_PREFIX = "/v1/redirect";

export function defineIdentityPlugin(spec) {
  if (!spec || typeof spec !== "object") {
    throw new Error("defineIdentityPlugin requires a configuration object");
  }
  const id = String(spec.id || "").trim();
  if (!PLUGIN_ID_REGEX.test(id)) {
    throw new Error(`Invalid plugin id [${id}]: must match ^[a-z0-9][a-z0-9-]{0,31}$`);
  }
  const pluginVersion = String(spec.pluginVersion || "1.0.0").trim() || "1.0.0";
  const displayName = validateLocalizedMap(spec.displayName, "displayName", true);
  const icon = validateIcon(spec.icon);

  const capabilities = [];
  if (typeof spec.authenticatePassword === "function") {
    capabilities.push("password");
  }
  if (typeof spec.handleRedirect === "function") {
    capabilities.push("redirect");
  }
  if (typeof spec.fetchDirectorySnapshot === "function") {
    capabilities.push("directory");
  }
  if (capabilities.length === 0) {
    throw new Error(`Plugin [${id}] must implement at least one handler (authenticatePassword, handleRedirect, fetchDirectorySnapshot)`);
  }

  let redirectManifest;
  if (capabilities.includes("redirect")) {
    if (!spec.redirect || typeof spec.redirect !== "object") {
      throw new Error(`Plugin [${id}] with handleRedirect must provide redirect manifest metadata`);
    }
    const entryPath = String(spec.redirect.entryPath || "/login").trim();
    if (!isValidEntryPath(entryPath)) {
      throw new Error(`Plugin [${id}] redirect.entryPath is invalid: ${entryPath}`);
    }
    redirectManifest = {
      entryPath,
      buttonLabel: validateLocalizedMap(spec.redirect.buttonLabel, "redirect.buttonLabel", true),
      supportsRedirectParam: spec.redirect.supportsRedirectParam !== false,
    };
  }

  let directoryManifest;
  if (capabilities.includes("directory")) {
    const description = spec.directory?.description
      ? validateLocalizedMap(spec.directory.description, "directory.description", false)
      : {};
    directoryManifest = Object.keys(description).length > 0 ? { description } : {};
  }

  const manifest = {
    contractVersion: CONTRACT_VERSION,
    pluginVersion,
    id,
    displayName,
    icon,
    capabilities,
    ...(redirectManifest ? { redirect: redirectManifest } : {}),
    ...(directoryManifest ? { directory: directoryManifest } : {}),
  };
  validateManifest(manifest, id);

  return Object.freeze({
    id,
    manifest,
    authenticatePassword: spec.authenticatePassword ?? null,
    handleRedirect: spec.handleRedirect ?? null,
    fetchDirectorySnapshot: spec.fetchDirectorySnapshot ?? null,
  });
}

export function createIdentityPluginServer(plugin, options = {}) {
  const pluginId = String(options.pluginId || process.env.PLUGIN_ID || plugin.id).trim();
  if (pluginId !== plugin.id) {
    throw new Error(`Runtime pluginId [${pluginId}] does not match plugin definition id [${plugin.id}]`);
  }
  const sharedSecret = String(options.sharedSecret ?? process.env.PLUGIN_SHARED_SECRET ?? "");
  const platformInternalUrl = String(
    options.platformInternalUrl ?? process.env.PLATFORM_INTERNAL_URL ?? "http://datarag:18087"
  ).replace(/\/+$/, "");
  const maxBodyBytes = options.maxBodyBytes ?? DEFAULT_MAX_BODY_BYTES;
  const assertionTimeoutMs = options.assertionTimeoutMs ?? 5000;
  const fetchImpl = options.fetchImpl ?? globalThis.fetch;
  const logger = options.logger ?? console;

  const verifyIncoming = createSignatureVerifier({
    pluginId,
    sharedSecret,
    nowMs: options.nowMs,
  });

  async function assertIdentity({ identity, domainHint = null, redirect = null, requestId = `req-${randomUUID()}` }) {
    if (!identity || typeof identity.loginCode !== "string" || !identity.loginCode.trim()) {
      throw new PluginContractError(400, "INVALID_REQUEST", "identity.loginCode is required for assertion");
    }
    const payload = {
      contractVersion: CONTRACT_VERSION,
      requestId,
      identity: {
        loginCode: identity.loginCode.trim(),
        userName: identity.userName ?? null,
        email: identity.email ?? null,
        mobileNumber: identity.mobileNumber ?? null,
        imsAddress: identity.imsAddress ?? null,
        notes: identity.notes ?? null,
      },
      domainHint: domainHint ?? null,
      redirect: redirect && isSafeRelativeRedirect(redirect) ? redirect : null,
    };
    const path = `/internal/identity-plugins/${encodeURIComponent(pluginId)}/assertions`;
    const bodyBytes = Buffer.from(JSON.stringify(payload), "utf8");
    const headers = {
      "Content-Type": "application/json",
      Accept: "application/json",
      ...signHeaders({
        pluginId,
        sharedSecret,
        method: "POST",
        pathAndQuery: path,
        rawBody: bodyBytes,
      }),
    };
    const response = await fetchImpl(`${platformInternalUrl}${path}`, {
      method: "POST",
      headers,
      body: bodyBytes,
      signal: AbortSignal.timeout(assertionTimeoutMs),
    });
    const text = await response.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = {};
    }
    if (response.ok && data.status === "ticket_issued" && typeof data.callbackUrl === "string") {
      return {
        ok: true,
        status: response.status,
        ticket: data.ticket,
        callbackUrl: data.callbackUrl,
        expiresInSeconds: data.expiresInSeconds,
      };
    }
    return {
      ok: false,
      status: response.status,
      error: data.error ?? { code: "ASSERTION_FAILED", message: `Platform returned HTTP ${response.status}` },
      errorCallbackUrl: typeof data.errorCallbackUrl === "string" ? data.errorCallbackUrl : null,
    };
  }

  const server = http.createServer(async (req, res) => {
    try {
      const method = (req.method || "GET").toUpperCase();
      const parsedUrl = new URL(req.url || "/", "http://plugin.local");
      const pathname = parsedUrl.pathname;

      if (method === "GET" && pathname === "/health") {
        return sendJson(res, 200, {
          ok: true,
          id: pluginId,
          contractVersion: CONTRACT_VERSION,
          capabilities: plugin.manifest.capabilities,
        });
      }

      if (pathname === REDIRECT_PREFIX || pathname.startsWith(`${REDIRECT_PREFIX}/`)) {
        if (!plugin.handleRedirect) {
          return sendError(res, new PluginContractError(403, "CAPABILITY_DISABLED", "Redirect capability is not enabled"));
        }
        const subPath = pathname.slice(REDIRECT_PREFIX.length) || "/";
        const ctx = createRedirectContext(req, res, parsedUrl, subPath, assertIdentity);
        await plugin.handleRedirect(ctx);
        if (!res.writableEnded) {
          sendError(res, new PluginContractError(404, "NOT_FOUND", `No redirect route matched ${subPath}`));
        }
        return;
      }

      const rawBody = await readBody(req, maxBodyBytes);
      verifyIncoming(req, rawBody);

      if (method === "GET" && pathname === "/v1/manifest") {
        return sendJson(res, 200, plugin.manifest);
      }

      if (method === "POST" && pathname === "/v1/auth/password") {
        if (!plugin.authenticatePassword) {
          return sendError(res, new PluginContractError(403, "CAPABILITY_DISABLED", "Password capability is not enabled"));
        }
        const body = parseJsonBody(rawBody);
        if (body.contractVersion !== CONTRACT_VERSION) {
          return sendError(res, new PluginContractError(400, "INVALID_REQUEST", "contractVersion must be v1"));
        }
        const username = typeof body.username === "string" ? body.username.trim() : "";
        const password = typeof body.password === "string" ? body.password : "";
        if (!username || !password) {
          return sendJson(res, 200, {
            contractVersion: CONTRACT_VERSION,
            authenticated: false,
            errorCode: "INVALID_CREDENTIALS",
            message: "Username and password are required",
          });
        }
        const result = await plugin.authenticatePassword({
          requestId: typeof body.requestId === "string" ? body.requestId : `req-${randomUUID()}`,
          username,
          password,
          clientContext: body.clientContext ?? {},
        });
        if (!result || result.authenticated !== true || !result.identity?.loginCode) {
          return sendJson(res, 200, {
            contractVersion: CONTRACT_VERSION,
            authenticated: false,
            errorCode: result?.errorCode || "INVALID_CREDENTIALS",
            message: result?.message || "Invalid username or password",
          });
        }
        return sendJson(res, 200, {
          contractVersion: CONTRACT_VERSION,
          authenticated: true,
          identity: {
            loginCode: String(result.identity.loginCode).trim(),
            userName: result.identity.userName ?? null,
            email: result.identity.email ?? null,
            mobileNumber: result.identity.mobileNumber ?? null,
            imsAddress: result.identity.imsAddress ?? null,
            notes: result.identity.notes ?? null,
          },
        });
      }

      if (method === "POST" && pathname === "/v1/directory/snapshot") {
        if (!plugin.fetchDirectorySnapshot) {
          return sendError(res, new PluginContractError(403, "CAPABILITY_DISABLED", "Directory capability is not enabled"));
        }
        const body = parseJsonBody(rawBody);
        if (body.contractVersion !== CONTRACT_VERSION) {
          return sendError(res, new PluginContractError(400, "INVALID_REQUEST", "contractVersion must be v1"));
        }
        const targetDomainIds = Array.isArray(body.targetDomainIds)
          ? body.targetDomainIds.filter((d) => typeof d === "string" && d.trim()).map((d) => d.trim())
          : [];
        const rawSnapshot = await plugin.fetchDirectorySnapshot({
          requestId: typeof body.requestId === "string" ? body.requestId : `sync-${randomUUID()}`,
          targetDomainIds,
        });
        const snapshot = {
          contractVersion: CONTRACT_VERSION,
          snapshotId: rawSnapshot?.snapshotId || `snap-${new Date().toISOString()}`,
          generatedAt: rawSnapshot?.generatedAt || new Date().toISOString(),
          domains: rawSnapshot?.domains ?? [],
          globalDepartures: rawSnapshot?.globalDepartures ?? [],
          skipped: rawSnapshot?.skipped ?? [],
        };
        validateDirectorySnapshot(snapshot, targetDomainIds);
        return sendJson(res, 200, snapshot);
      }

      return sendError(res, new PluginContractError(404, "NOT_FOUND", `Unknown endpoint: ${method} ${pathname}`));
    } catch (err) {
      if (!(err instanceof PluginContractError)) {
        logger.error?.(`[identity-plugin:${pluginId}] unhandled error:`, err?.message || err);
      }
      sendError(res, err);
    }
  });

  return server;
}

export async function startIdentityPluginServer(plugin, options = {}) {
  const host = options.host ?? process.env.PLUGIN_HOST ?? "0.0.0.0";
  const port = Number(options.port ?? process.env.PLUGIN_PORT ?? 8090);
  const server = createIdentityPluginServer(plugin, options);
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, host, () => {
      server.removeListener("error", reject);
      resolve();
    });
  });
  const addr = server.address();
  const actualPort = typeof addr === "object" && addr ? addr.port : port;
  const logger = options.logger ?? console;
  logger.info?.(`[identity-plugin:${plugin.id}] listening on http://${host}:${actualPort} (capabilities=${plugin.manifest.capabilities.join(",")})`);

  if (options.installSignalHandlers !== false) {
    const shutdown = () => {
      server.close(() => process.exit(0));
    };
    process.once("SIGTERM", shutdown);
    process.once("SIGINT", shutdown);
  }
  return { server, host, port: actualPort };
}

function createRedirectContext(req, res, parsedUrl, subPath, assertIdentity) {
  const proto = firstHeader(req.headers, "x-forwarded-proto") || "http";
  const host = firstHeader(req.headers, "x-forwarded-host") || firstHeader(req.headers, "host") || "localhost";
  const prefix = (firstHeader(req.headers, "x-forwarded-prefix") || "").replace(/\/+$/, "");
  const publicOrigin = `${proto}://${host}`;
  const cookies = parseCookies(req.headers.cookie);

  return {
    req,
    res,
    method: (req.method || "GET").toUpperCase(),
    path: subPath,
    url: parsedUrl,
    query: parsedUrl.searchParams,
    cookies,
    publicPrefix: prefix,
    publicOrigin,
    publicUrl(relativePath = "/") {
      const normalized = relativePath.startsWith("/") ? relativePath : `/${relativePath}`;
      return `${publicOrigin}${prefix}${normalized}`;
    },
    safeRedirectParam(paramName = "redirect") {
      const candidate = parsedUrl.searchParams.get(paramName);
      return candidate && isSafeRelativeRedirect(candidate) ? candidate : null;
    },
    setCookie(name, value, opts = {}) {
      const parts = [`${name}=${encodeURIComponent(value)}`];
      parts.push(`Path=${opts.path || (prefix ? `${prefix}/` : "/")}`);
      if (opts.httpOnly !== false) parts.push("HttpOnly");
      if (opts.sameSite !== false) parts.push(`SameSite=${opts.sameSite || "Lax"}`);
      if (opts.maxAgeSeconds !== undefined) parts.push(`Max-Age=${Math.max(0, Math.floor(opts.maxAgeSeconds))}`);
      if (opts.secure ?? proto === "https") parts.push("Secure");
      const existing = res.getHeader("Set-Cookie");
      const list = Array.isArray(existing) ? existing : existing ? [String(existing)] : [];
      list.push(parts.join("; "));
      res.setHeader("Set-Cookie", list);
    },
    clearCookie(name) {
      this.setCookie(name, "", { maxAgeSeconds: 0 });
    },
    redirect(location, status = 302) {
      res.writeHead(status, {
        Location: location,
        "Cache-Control": "no-store",
      });
      res.end();
    },
    html(status, htmlBody) {
      const buf = Buffer.from(String(htmlBody), "utf8");
      res.writeHead(status, {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
        "Content-Length": String(buf.length),
      });
      res.end(buf);
    },
    assertIdentity,
  };
}

function parseCookies(header) {
  const result = {};
  if (!header) return result;
  for (const part of String(header).split(";")) {
    const idx = part.indexOf("=");
    if (idx <= 0) continue;
    const key = part.slice(0, idx).trim();
    const raw = part.slice(idx + 1).trim();
    try {
      result[key] = decodeURIComponent(raw);
    } catch {
      result[key] = raw;
    }
  }
  return result;
}

function firstHeader(headers, lowerName) {
  const raw = headers?.[lowerName];
  if (Array.isArray(raw)) return String(raw[0] || "").split(",")[0].trim();
  return raw == null ? "" : String(raw).split(",")[0].trim();
}

async function readBody(req, maxBytes) {
  const chunks = [];
  let total = 0;
  for await (const chunk of req) {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    total += buf.length;
    if (total > maxBytes) {
      throw new PluginContractError(413, "INVALID_REQUEST", `Request body exceeds ${maxBytes} bytes`);
    }
    chunks.push(buf);
  }
  return chunks.length === 0 ? Buffer.alloc(0) : Buffer.concat(chunks);
}

function parseJsonBody(rawBody) {
  if (!rawBody || rawBody.length === 0) {
    throw new PluginContractError(400, "INVALID_REQUEST", "Request body is required");
  }
  try {
    const parsed = JSON.parse(rawBody.toString("utf8"));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("not an object");
    }
    return parsed;
  } catch {
    throw new PluginContractError(400, "INVALID_REQUEST", "Malformed JSON request body");
  }
}

function sendJson(res, status, payload) {
  const buf = Buffer.from(JSON.stringify(payload), "utf8");
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "Content-Length": String(buf.length),
  });
  res.end(buf);
}

function sendError(res, err) {
  if (res.writableEnded) return;
  const { status, body } = toErrorPayload(err);
  sendJson(res, status, body);
}
