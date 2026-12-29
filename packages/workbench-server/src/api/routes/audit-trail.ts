import { readFile } from "node:fs/promises";
import path from "node:path";
import { Router, type Request, type RequestHandler } from "express";
import { z } from "zod";
import {
  auditEventQuerySchema,
  qaRecordQuerySchema,
} from "@ontomato/contracts/audit-trail";
import { modelCallStatsQuerySchema, modelCallStatsSchema } from "@ontomato/contracts/model-call-usage";
import type { WorkbenchManagementOperation } from "@ontomato/contracts/workbench-management";
import { requireManagement } from "../../identity/management";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import { asyncHandler, buildAttachmentContentDisposition } from "../utils/http";
import {
  exportAuditEvents,
  findAuditArchive,
  getComplianceRetentionStatus,
  listAuditArchives,
  listAuditEvents,
  listQaRecords,
  recordAuditEvent,
  recordAuditEventSafely,
} from "../../services/audit/events";
import { auditArchiveDir, complianceRetentionPolicy } from "../../services/audit/retention";

const router: ReturnType<typeof Router> = Router();

const pageViewSchema = z.object({ path: z.string().trim().min(1).max(512) }).strict();
const archiveIdSchema = z.string().uuid();

function isDeploymentAdmin(req: Request): boolean {
  const actor = req as AuthenticatedRequest;
  return actor.userId === "superAdmin" && !actor.domainId;
}

function permission(id: string): RequestHandler {
  return (req, res, next) => {
    if (isDeploymentAdmin(req)) {
      next();
      return;
    }
    return requireManagement({ id } as unknown as Pick<WorkbenchManagementOperation, "id">)(req, res, next);
  };
}

const readAudit = permission("records.audit.read");
const readMonitoring = permission("records.monitoring.read");

function accessOf(req: Request): { domainId: string | null } {
  if (isDeploymentAdmin(req)) return { domainId: null };
  const domainId = (req as AuthenticatedRequest).domainId;
  if (!domainId) throw new HttpError(403, "A business domain is required", "DOMAIN_REQUIRED");
  return { domainId };
}

function clientIp(req: Request): string | null {
  const forwarded = req.headers["x-forwarded-for"];
  const first = Array.isArray(forwarded) ? forwarded[0] : forwarded?.split(",", 1)[0];
  return (first?.trim() || req.ip || req.socket?.remoteAddress || "").slice(0, 128) || null;
}

function actorFields(req: Request) {
  const actor = req as AuthenticatedRequest;
  return {
    userId: actor.userId,
    loginCode: actor.loginCode ?? null,
    userName: actor.userName ?? null,
    domainId: actor.domainId ?? null,
    ipAddress: clientIp(req),
    userAgent: req.get("user-agent")?.slice(0, 1024) ?? null,
  };
}

router.get(
  "/events",
  readAudit,
  asyncHandler(async (req, res) => {
    const query = auditEventQuerySchema.parse(req.query);
    res.json(await listAuditEvents(query, accessOf(req)));
  }),
);

router.post(
  "/export",
  readAudit,
  asyncHandler(async (req, res) => {
    const filters = auditEventQuerySchema.omit({ limit: true, offset: true }).parse(req.body ?? {});
    // The audit record identifies the exported slice without copying a free-text keyword into another log.
    const loggedFilters = {
      ...filters,
      ...(filters.keyword ? { keyword: "[redacted]" } : {}),
    };
    const actor = actorFields(req);
    try {
      const result = await exportAuditEvents(filters, accessOf(req));
      await recordAuditEvent({
        ...actor,
        category: "audit",
        action: "export",
        outcome: "success",
        source: "workbench",
        resourceType: "audit-trail",
        fileNames: [result.filename],
        details: { format: "csv", rowCount: result.rowCount, filters: loggedFilters },
      });
      res.set({
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": buildAttachmentContentDisposition(result.filename),
        "Cache-Control": "no-store",
      });
      res.send(result.csv);
    } catch (error) {
      await recordAuditEventSafely({
        ...actor,
        category: "audit",
        action: "export",
        outcome: "failure",
        source: "workbench",
        resourceType: "audit-trail",
        details: { format: "csv", filters: loggedFilters },
      });
      throw error;
    }
  }),
);

router.get(
  "/archives",
  readAudit,
  asyncHandler(async (req, res) => {
    res.json({ items: await listAuditArchives(accessOf(req)) });
  }),
);

router.get(
  "/archives/:id/download",
  readAudit,
  asyncHandler(async (req, res) => {
    const id = archiveIdSchema.parse(req.params.id);
    const archive = await findAuditArchive(id, accessOf(req));
    if (!archive) throw new HttpError(404, "Audit archive not found", "NOT_FOUND");
    if (path.basename(archive.fileName) !== archive.fileName) {
      throw new HttpError(500, "Audit archive name is invalid", "AUDIT_ARCHIVE_INVALID");
    }
    let bytes: Buffer;
    try {
      bytes = await readFile(path.join(auditArchiveDir(), archive.fileName));
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === "ENOENT") {
        throw new HttpError(404, "Audit archive file is missing", "NOT_FOUND");
      }
      throw error;
    }
    await recordAuditEvent({
      ...actorFields(req),
      category: "audit",
      action: "archive_download",
      outcome: "success",
      source: "workbench",
      resourceType: "audit-archive",
      resourceId: archive.id,
      fileNames: [archive.fileName],
      details: { recordCount: archive.recordCount, periodStart: archive.periodStart, periodEnd: archive.periodEnd },
    });
    res.set({
      "Content-Type": "application/gzip",
      "Content-Disposition": buildAttachmentContentDisposition(archive.fileName),
      "Content-Length": String(bytes.byteLength),
      "Cache-Control": "no-store",
    });
    res.send(bytes);
  }),
);

router.get(
  "/retention",
  readMonitoring,
  asyncHandler(async (req, res) => {
    res.json(await getComplianceRetentionStatus(complianceRetentionPolicy(), accessOf(req).domainId));
  }),
);

router.get(
  "/model-calls",
  readMonitoring,
  asyncHandler(async (req, res) => {
    const actor = req as AuthenticatedRequest;
    if (!actor.domainId) {
      throw new HttpError(403, "Select a business domain to read model call statistics", "DOMAIN_REQUIRED");
    }
    const query = modelCallStatsQuerySchema.parse(req.query);
    const params = new URLSearchParams();
    if (query.from) params.set("from", query.from);
    if (query.to) params.set("to", query.to);
    const suffix = params.size ? `?${params}` : "";
    const stats = await new RuntimeClient(actor.domainId).request(`/v1/model-calls/stats${suffix}`);
    res.json(modelCallStatsSchema.parse(stats));
  }),
);

router.get(
  "/qa-records",
  readAudit,
  asyncHandler(async (req, res) => {
    const query = qaRecordQuerySchema.parse(req.query);
    res.json(await listQaRecords(query, accessOf(req)));
  }),
);

router.post(
  "/page-views",
  asyncHandler(async (req, res) => {
    const actor = req as AuthenticatedRequest;
    const body = pageViewSchema.parse(req.body ?? {});
    const pagePath = body.path.split(/[?#]/u, 1)[0]!.slice(0, 512);
    if (pagePath !== "/login" && pagePath !== "/auth/callback") {
      await recordAuditEventSafely({
        ...actorFields(req),
        category: "page",
        action: "page_view",
        outcome: "success",
        source: "workbench",
        method: "POST",
        path: pagePath,
        resourceType: "page",
        details: {},
      });
    }
    res.status(204).end();
  }),
);

export default router;
