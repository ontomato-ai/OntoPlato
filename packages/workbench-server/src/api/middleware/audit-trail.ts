import type { NextFunction, Request, Response } from "express";
import type { AuditCategory, AuditEventInput } from "@ontomato/contracts/audit-trail";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import { recordAuditEventSafely } from "../../services/audit/events";

const EXCLUDED_PATHS = [
  /^\/api\/health(?:\/|$)/u,
  /^\/api\/observe\/(?:logs|runtime-logs|backend-logs|live-logs)(?:\/|$)/u,
  /^\/api\/browser-events(?:\/|$)/u,
  /^\/api\/audit-trail\/(?:page-views|export|archives)(?:\/|$)/u,
  /^\/internal(?:\/|$)/u,
];

const MUTATION_ACTIONS: Record<string, string> = {
  POST: "create",
  PUT: "update",
  PATCH: "update",
  DELETE: "delete",
};

export interface AuditClassification {
  category: AuditCategory;
  action: string;
  fileNames: string[];
  details: Record<string, unknown>;
}

/** Query strings are never persisted: they can carry credentials, tokens or business data. */
export function auditedRequestPath(req: Pick<Request, "originalUrl" | "url">): string {
  return (req.originalUrl || req.url || "/")
    .split(/[?#]/u, 1)[0]!
    .replace(/(\/api\/application-file-resources\/)[^/]+/u, "$1[redacted]")
    .slice(0, 1024);
}

function headerFileName(value: string | undefined): string | null {
  if (!value || !/^attachment\b/iu.test(value)) return null;
  const encoded = /filename\*=UTF-8''([^;]+)/iu.exec(value)?.[1];
  if (encoded) {
    try {
      return decodeURIComponent(encoded).slice(0, 512);
    } catch {
      // Fall through to the plain filename parameter.
    }
  }
  return /filename="?([^";]+)"?/iu.exec(value)?.[1]?.slice(0, 512) ?? null;
}

function uploadedName(entry: unknown): string | null {
  if (!entry || typeof entry !== "object") return null;
  const record = entry as Record<string, unknown>;
  for (const key of ["originalname", "name", "fileName", "filename", "path"]) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return value.trim().slice(0, 512);
  }
  return null;
}

function collectUploadedNames(req: Request): string[] {
  const names = new Set<string>();
  const add = (entry: unknown) => {
    if (Array.isArray(entry)) for (const item of entry) add(item);
    else if (entry && typeof entry === "object" && !("originalname" in entry)) {
      for (const item of Object.values(entry as Record<string, unknown>)) add(item);
    } else {
      const name = uploadedName(entry);
      if (name) names.add(name);
    }
  };
  add(req.file);
  add(req.files);
  const contentType = (req.headers["content-type"] ?? "").toLowerCase();
  if (!contentType.startsWith("multipart/form-data") && req.body && typeof req.body === "object") {
    const body = req.body as Record<string, unknown>;
    for (const key of ["files", "attachments"]) {
      if (!Array.isArray(body[key])) continue;
      for (const entry of body[key] as unknown[]) {
        const name = uploadedName(entry);
        if (name) names.add(name);
      }
    }
  }
  return [...names].slice(0, 100);
}

/**
 * Classifies one completed HTTP request into the audit vocabulary. Reads without an attachment are page/API reads
 * and are covered by page-view beacons instead of flooding the audit trail with every polling request.
 */
export function classifyAuditRequest(req: Request, res: Response): AuditClassification | null {
  const path = auditedRequestPath(req);
  if (EXCLUDED_PATHS.some((pattern) => pattern.test(path))) return null;
  const method = req.method.toUpperCase();
  const uploaded = collectUploadedNames(req);
  const download = headerFileName(res.getHeader("content-disposition") as string | undefined);
  const contentType = String(req.headers["content-type"] ?? "").split(";", 1)[0]?.trim().toLowerCase();
  const details: Record<string, unknown> = {
    ...(contentType && !contentType.startsWith("multipart/") ? { contentType } : {}),
    ...(uploaded.length ? { fileCount: uploaded.length } : {}),
    ...(req.route && typeof req.route.path === "string" ? { route: req.route.path.slice(0, 300) } : {}),
  };
  if (download) {
    return { category: "file", action: "export", fileNames: [download], details };
  }
  if (uploaded.length) {
    return { category: "file", action: "upload", fileNames: uploaded, details };
  }
  if (method === "GET" || method === "HEAD" || method === "OPTIONS") return null;
  return {
    category: "operation",
    action: MUTATION_ACTIONS[method] ?? method.toLowerCase(),
    fileNames: [],
    details: { ...details, httpMethod: method },
  };
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/iu;

function resourceOf(path: string): { resourceType: string | null; resourceId: string | null } {
  const segments = path.split("/").filter(Boolean);
  const apiIndex = segments.indexOf("api");
  const resourceSegments = apiIndex >= 0 ? segments.slice(apiIndex + 1) : segments;
  const resourceId = resourceSegments.find((segment) => UUID.test(segment)) ?? null;
  return {
    resourceType: resourceSegments[0]?.slice(0, 80) ?? null,
    resourceId: resourceId?.slice(0, 256) ?? null,
  };
}

function clientIp(req: Request): string | null {
  const forwarded = req.headers["x-forwarded-for"];
  const first = Array.isArray(forwarded) ? forwarded[0] : forwarded?.split(",", 1)[0];
  return (first?.trim() || req.ip || req.socket?.remoteAddress || "").slice(0, 128) || null;
}

/**
 * Records every completed mutation, upload and attachment export from an authenticated request. Installed before
 * routes attach, it reads the identity that authentication filled in by the time the response finishes.
 */
export function auditTrailMiddleware(req: Request, res: Response, next: NextFunction): void {
  const started = performance.now();
  res.once("finish", () => {
    const classification = classifyAuditRequest(req, res);
    const actor = req as AuthenticatedRequest;
    if (!classification || !actor.userId) return;
    const path = auditedRequestPath(req);
    const resource = resourceOf(path);
    const statusCode = res.statusCode;
    const event: AuditEventInput = {
      category: classification.category,
      action: classification.action,
      outcome: statusCode >= 400 ? "failure" : "success",
      source: "workbench",
      userId: actor.userId,
      loginCode: actor.loginCode ?? null,
      userName: actor.userName ?? null,
      domainId: actor.domainId ?? null,
      method: req.method.toUpperCase(),
      path,
      statusCode,
      ipAddress: clientIp(req),
      userAgent: req.get("user-agent")?.slice(0, 1024) ?? null,
      resourceType: resource.resourceType,
      resourceId: resource.resourceId,
      fileNames: classification.fileNames,
      details: classification.details,
      durationMs: Math.round(Math.max(0, performance.now() - started)),
    };
    void recordAuditEventSafely(event);
  });
  next();
}
