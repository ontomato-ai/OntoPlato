import { z } from "zod";

/** The fixed vocabularies the compliance audit trail and its screens rely on. */
export const auditCategories = ["auth", "page", "file", "operation", "audit"] as const;
export const auditOutcomes = ["success", "failure"] as const;

export type AuditCategory = (typeof auditCategories)[number];
export type AuditOutcome = (typeof auditOutcomes)[number];

/** One operation event, as an HTTP layer, the data engine or a feature reports it. */
export const auditEventInputSchema = z
  .object({
    category: z.enum(auditCategories),
    action: z.string().trim().min(1).max(80),
    outcome: z.enum(auditOutcomes).default("success"),
    source: z.string().trim().min(1).max(40).default("workbench"),
    userId: z.string().max(128).nullable().optional(),
    loginCode: z.string().max(255).nullable().optional(),
    userName: z.string().max(255).nullable().optional(),
    domainId: z.string().max(128).nullable().optional(),
    method: z.string().max(16).nullable().optional(),
    path: z.string().max(1024).nullable().optional(),
    statusCode: z.number().int().min(100).max(999).nullable().optional(),
    ipAddress: z.string().max(128).nullable().optional(),
    userAgent: z.string().max(1024).nullable().optional(),
    resourceType: z.string().max(80).nullable().optional(),
    resourceId: z.string().max(256).nullable().optional(),
    fileNames: z.array(z.string().trim().min(1).max(512)).max(100).optional(),
    details: z.record(z.unknown()).optional(),
    durationMs: z.number().int().nonnegative().max(24 * 60 * 60 * 1000).nullable().optional(),
  })
  .strict();

export type AuditEventInput = z.infer<typeof auditEventInputSchema>;

const queryInstant = z.string().trim().refine(
  (value) => value !== "" && !Number.isNaN(Date.parse(value)),
  "Expected an ISO 8601 instant",
);

/** Filters shared by listing, summary and export; an export records the same filters it was asked for. */
export const auditEventQuerySchema = z
  .object({
    from: queryInstant.optional(),
    to: queryInstant.optional(),
    category: z.enum(auditCategories).optional(),
    action: z.string().trim().min(1).max(80).optional(),
    outcome: z.enum(auditOutcomes).optional(),
    domainId: z.string().trim().min(1).max(128).optional(),
    userId: z.string().trim().min(1).max(128).optional(),
    keyword: z.string().trim().max(200).optional(),
    limit: z.coerce.number().int().min(1).max(200).default(50),
    offset: z.coerce.number().int().nonnegative().default(0),
  })
  .strict();

export type AuditEventQuery = z.infer<typeof auditEventQuerySchema>;

export interface AuditEventRow {
  id: string;
  occurredAt: string;
  category: AuditCategory;
  action: string;
  outcome: AuditOutcome;
  source: string;
  userId: string | null;
  loginCode: string | null;
  userName: string | null;
  domainId: string | null;
  method: string | null;
  path: string | null;
  statusCode: number | null;
  ipAddress: string | null;
  userAgent: string | null;
  resourceType: string | null;
  resourceId: string | null;
  fileNames: string[];
  details: Record<string, unknown>;
  durationMs: number | null;
  archived: boolean;
}

export interface AuditEventPage {
  items: AuditEventRow[];
  total: number;
  summary: {
    total: number;
    failures: number;
    byCategory: Array<{ category: AuditCategory; count: number }>;
    byOutcome: Array<{ outcome: AuditOutcome; count: number }>;
  };
}

export interface AuditArchiveRow {
  id: string;
  domainId: string | null;
  createdAt: string;
  periodStart: string;
  periodEnd: string;
  recordCount: number;
  fileName: string;
  sizeBytes: number;
  sha256: string;
}

export interface ComplianceRetentionStatus {
  auditRetentionDays: number;
  qaRetentionDays: number;
  auditRecords: number;
  archivedRecords: number;
  qaRecords: number;
  oldestAuditAt: string | null;
  oldestQaAt: string | null;
  policies: Array<{
    policy: string;
    lastRunAt: string | null;
    lastArchived: number;
    lastDeleted: number;
    lastError: string | null;
  }>;
}

/** Question and answer fields retained for operations, independent of live conversation history. */
export const qaRecordQuerySchema = z
  .object({
    from: queryInstant.optional(),
    to: queryInstant.optional(),
    domainId: z.string().trim().min(1).max(128).optional(),
    userId: z.string().trim().min(1).max(128).optional(),
    status: z.string().trim().min(1).max(40).optional(),
    limit: z.coerce.number().int().min(1).max(100).default(30),
    offset: z.coerce.number().int().nonnegative().default(0),
  })
  .strict();

export type QaRecordQuery = z.infer<typeof qaRecordQuerySchema>;

export interface QaRecordRow {
  id: string;
  runId: string;
  sessionId: string;
  domainId: string;
  userId: string | null;
  question: string;
  answer: string;
  status: string;
  stopReason: string | null;
  errorMessage: string | null;
  modelName: string | null;
  createdAt: string;
  settledAt: string | null;
}

export interface QaRecordPage {
  items: QaRecordRow[];
  total: number;
}
