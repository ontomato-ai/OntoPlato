import { randomUUID } from "node:crypto";
import {
  auditEventInputSchema,
  type AuditArchiveRow,
  type AuditCategory,
  type AuditEventInput,
  type AuditEventPage,
  type AuditEventQuery,
  type AuditEventRow,
  type ComplianceRetentionStatus,
  type QaRecordPage,
  type QaRecordQuery,
  type QaRecordRow,
} from "@ontomato/contracts/audit-trail";
import { getPostgresPool, qualifiedTable as table } from "../../infrastructure/postgres";
import { createLogger } from "../../logging/logger";

const logger = createLogger("audit-trail");
const EXPORT_ROW_LIMIT = 50_000;

interface AccessScope {
  /** null is the deployment super administrator reading across domains. */
  domainId: string | null;
}

export async function recordAuditEvent(input: AuditEventInput): Promise<void> {
  const event = auditEventInputSchema.parse(input);
  await getPostgresPool().query(
    `INSERT INTO ${table("audit_events")}
       (id, category, action, outcome, source, user_id, login_code, user_name, domain_id, method, path,
        status_code, ip_address, user_agent, resource_type, resource_id, file_names, details, duration_ms)
     VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17::jsonb,$18::jsonb,$19)`,
    [
      randomUUID(),
      event.category,
      event.action,
      event.outcome,
      event.source,
      event.userId ?? null,
      event.loginCode ?? null,
      event.userName ?? null,
      event.domainId ?? null,
      event.method ?? null,
      event.path ?? null,
      event.statusCode ?? null,
      event.ipAddress ?? null,
      event.userAgent?.slice(0, 1024) ?? null,
      event.resourceType ?? null,
      event.resourceId ?? null,
      JSON.stringify(event.fileNames ?? []),
      JSON.stringify(sanitizeDetails(event.details ?? {})),
      event.durationMs ?? null,
    ],
  );
}

/** Audit writes are side effects: a recording failure is logged and never masks the operation being audited. */
export async function recordAuditEventSafely(input: AuditEventInput): Promise<void> {
  try {
    await recordAuditEvent(input);
  } catch (error) {
    logger.error(
      `Audit event recording failed action=${input.action} category=${input.category}`,
      error instanceof Error ? error : new Error(String(error)),
    );
  }
}

interface WhereClause {
  sql: string;
  params: unknown[];
}

function escapeLike(value: string): string {
  return value.replace(/[\\%_]/gu, "\\$&");
}

function effectiveDomain(access: AccessScope, requested?: string): string | null {
  if (access.domainId) return access.domainId;
  return requested ?? null;
}

function whereClause(query: AuditEventQuery, access: AccessScope): WhereClause {
  const conditions: string[] = [];
  const params: unknown[] = [];
  const push = (condition: (index: number) => string, value: unknown) => {
    params.push(value);
    conditions.push(condition(params.length));
  };
  const domain = effectiveDomain(access, query.domainId);
  if (domain) push((index) => `domain_id = $${index}`, domain);
  if (query.from) push((index) => `occurred_at >= $${index}`, query.from);
  if (query.to) push((index) => `occurred_at <= $${index}`, query.to);
  if (query.category) push((index) => `category = $${index}`, query.category);
  if (query.action) push((index) => `action = $${index}`, query.action);
  if (query.outcome) push((index) => `outcome = $${index}`, query.outcome);
  if (query.userId) push((index) => `user_id = $${index}`, query.userId);
  if (query.keyword) {
    const pattern = `%${escapeLike(query.keyword)}%`;
    push(
      (index) =>
        `(coalesce(login_code,'') ILIKE $${index} ESCAPE '\\' OR coalesce(user_name,'') ILIKE $${index} ESCAPE '\\'` +
        ` OR coalesce(user_id,'') ILIKE $${index} ESCAPE '\\' OR coalesce(path,'') ILIKE $${index} ESCAPE '\\'` +
        ` OR coalesce(resource_id,'') ILIKE $${index} ESCAPE '\\' OR file_names::text ILIKE $${index} ESCAPE '\\')`,
      pattern,
    );
  }
  return { sql: conditions.length ? `WHERE ${conditions.join(" AND ")}` : "", params };
}

function rowOf(row: Record<string, unknown>): AuditEventRow {
  return {
    id: String(row.id),
    occurredAt: new Date(row.occurred_at as string | Date).toISOString(),
    category: row.category as AuditCategory,
    action: String(row.action),
    outcome: row.outcome as AuditEventRow["outcome"],
    source: String(row.source),
    userId: (row.user_id as string | null) ?? null,
    loginCode: (row.login_code as string | null) ?? null,
    userName: (row.user_name as string | null) ?? null,
    domainId: (row.domain_id as string | null) ?? null,
    method: (row.method as string | null) ?? null,
    path: (row.path as string | null) ?? null,
    statusCode: row.status_code === null || row.status_code === undefined ? null : Number(row.status_code),
    ipAddress: (row.ip_address as string | null) ?? null,
    userAgent: (row.user_agent as string | null) ?? null,
    resourceType: (row.resource_type as string | null) ?? null,
    resourceId: (row.resource_id as string | null) ?? null,
    fileNames: Array.isArray(row.file_names) ? (row.file_names as string[]) : [],
    details:
      row.details && typeof row.details === "object" && !Array.isArray(row.details)
        ? (row.details as Record<string, unknown>)
        : {},
    durationMs: row.duration_ms === null || row.duration_ms === undefined ? null : Number(row.duration_ms),
    archived: false,
  };
}

export async function listAuditEvents(query: AuditEventQuery, access: AccessScope): Promise<AuditEventPage> {
  const where = whereClause(query, access);
  const pool = getPostgresPool();
  const totalParams = [...where.params];
  const dataParams = [...where.params, query.limit, query.offset];
  const [rows, total, summary] = await Promise.all([
    pool.query(
      `SELECT id, occurred_at, category, action, outcome, source, user_id, login_code, user_name, domain_id,
              method, path, status_code, ip_address, user_agent, resource_type, resource_id, file_names,
              details, duration_ms
       FROM ${table("audit_events")} ${where.sql}
       ORDER BY occurred_at DESC, id DESC LIMIT $${totalParams.length + 1} OFFSET $${totalParams.length + 2}`,
      dataParams,
    ),
    pool.query(`SELECT count(*)::bigint AS total FROM ${table("audit_events")} ${where.sql}`, totalParams),
    pool.query(
      `SELECT category, outcome, count(*)::bigint AS count FROM ${table("audit_events")} ${where.sql}
       GROUP BY category, outcome`,
      totalParams,
    ),
  ]);
  const byCategory = new Map<AuditCategory, number>();
  const byOutcome = new Map<AuditCategory | string, number>();
  let failures = 0;
  for (const row of summary.rows) {
    const count = Number(row.count);
    byCategory.set(row.category as AuditCategory, (byCategory.get(row.category as AuditCategory) ?? 0) + count);
    byOutcome.set(row.outcome as string, (byOutcome.get(row.outcome as string) ?? 0) + count);
    if (row.outcome === "failure") failures += count;
  }
  return {
    items: rows.rows.map((row) => rowOf(row as Record<string, unknown>)),
    total: Number(total.rows[0]?.total ?? 0),
    summary: {
      total: Number(total.rows[0]?.total ?? 0),
      failures,
      byCategory: [...byCategory.entries()].map(([category, count]) => ({ category, count })),
      byOutcome: [...byOutcome.entries()].map(([outcome, count]) => ({ outcome: outcome as "success" | "failure", count })),
    },
  };
}

function csvCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  const text = typeof value === "string" ? value : typeof value === "object" ? JSON.stringify(value) : String(value);
  return `"${text.replace(/"/gu, '""')}"`;
}

const CSV_COLUMNS = [
  "occurred_at",
  "category",
  "action",
  "outcome",
  "source",
  "user_id",
  "login_code",
  "user_name",
  "domain_id",
  "ip_address",
  "method",
  "path",
  "status_code",
  "resource_type",
  "resource_id",
  "file_names",
  "details",
] as const;

export function auditEventsToCsv(events: readonly AuditEventRow[]): string {
  const lines = [CSV_COLUMNS.join(",")];
  for (const event of events)
    lines.push(
      [
        event.occurredAt,
        event.category,
        event.action,
        event.outcome,
        event.source,
        event.userId,
        event.loginCode,
        event.userName,
        event.domainId,
        event.ipAddress,
        event.method,
        event.path,
        event.statusCode,
        event.resourceType,
        event.resourceId,
        event.fileNames,
        event.details,
      ]
        .map(csvCell)
        .join(","),
    );
  return `\uFEFF${lines.join("\r\n")}\r\n`;
}

export async function exportAuditEvents(
  query: Omit<AuditEventQuery, "limit" | "offset">,
  access: AccessScope,
  now = new Date(),
): Promise<{ csv: string; filename: string; rowCount: number }> {
  const where = whereClause({ ...query, limit: 1, offset: 0 }, access);
  const params = [...where.params, EXPORT_ROW_LIMIT];
  const result = await getPostgresPool().query(
    `SELECT id, occurred_at, category, action, outcome, source, user_id, login_code, user_name, domain_id,
            method, path, status_code, ip_address, user_agent, resource_type, resource_id, file_names,
            details, duration_ms
     FROM ${table("audit_events")} ${where.sql}
     ORDER BY occurred_at DESC, id DESC LIMIT $${params.length}`,
    params,
  );
  const events = result.rows.map((row) => rowOf(row as Record<string, unknown>));
  const stamp = now.toISOString().replace(/[-:]/gu, "").replace(/\.\d+Z$/u, "Z");
  return { csv: auditEventsToCsv(events), filename: `audit-events-${stamp}.csv`, rowCount: events.length };
}

function archiveRow(row: Record<string, unknown>): AuditArchiveRow {
  return {
    id: String(row.id),
    domainId: (row.domain_id as string | null) ?? null,
    createdAt: new Date(row.created_at as string | Date).toISOString(),
    periodStart: new Date(row.period_start as string | Date).toISOString(),
    periodEnd: new Date(row.period_end as string | Date).toISOString(),
    recordCount: Number(row.record_count),
    fileName: String(row.file_name),
    sizeBytes: Number(row.size_bytes),
    sha256: String(row.sha256),
  };
}

export async function listAuditArchives(access: AccessScope, limit = 100): Promise<AuditArchiveRow[]> {
  const params: unknown[] = [];
  let where = "";
  if (access.domainId) {
    params.push(access.domainId);
    where = "WHERE domain_id = $1";
  }
  params.push(Math.min(Math.max(limit, 1), 500));
  const result = await getPostgresPool().query(
    `SELECT id, domain_id, created_at, period_start, period_end, record_count, file_name, size_bytes, sha256
     FROM ${table("audit_archive_batches")} ${where}
     ORDER BY created_at DESC, id DESC LIMIT $${params.length}`,
    params,
  );
  return result.rows.map((row) => archiveRow(row as Record<string, unknown>));
}

export async function findAuditArchive(id: string, access: AccessScope): Promise<AuditArchiveRow | null> {
  const params: unknown[] = [id];
  let scopeSql = "";
  if (access.domainId) {
    params.push(access.domainId);
    scopeSql = "AND domain_id = $2";
  }
  const result = await getPostgresPool().query(
    `SELECT id, domain_id, created_at, period_start, period_end, record_count, file_name, size_bytes, sha256
     FROM ${table("audit_archive_batches")} WHERE id = $1 ${scopeSql}`,
    params,
  );
  return result.rows[0] ? archiveRow(result.rows[0] as Record<string, unknown>) : null;
}

export async function getComplianceRetentionStatus(policy: {
  auditRetentionDays: number;
  qaRetentionDays: number;
}, domainId: string | null = null): Promise<ComplianceRetentionStatus> {
  const pool = getPostgresPool();
  const scopeParams: unknown[] = [];
  const auditWhere = domainId ? "WHERE domain_id = $1" : "";
  const [audit, archived, qa, policies] = await Promise.all([
    pool.query(
      `SELECT count(*)::bigint AS count, min(occurred_at) AS oldest FROM ${table("audit_events")} ${auditWhere}`,
      domainId ? [domainId] : scopeParams,
    ),
    pool.query(
      `SELECT coalesce(sum(record_count),0)::bigint AS count FROM ${table("audit_archive_batches")} ${auditWhere}`,
      domainId ? [domainId] : scopeParams,
    ),
    pool.query(
      `SELECT count(*)::bigint AS count, min(created_at) AS oldest FROM ${table("assistant_qa_records")} ${auditWhere}`,
      domainId ? [domainId] : scopeParams,
    ),
    pool.query(
      `SELECT policy, last_run_at, last_archived, last_deleted, last_error
       FROM ${table("compliance_retention_state")} ORDER BY policy`,
    ),
  ]);
  return {
    auditRetentionDays: policy.auditRetentionDays,
    qaRetentionDays: policy.qaRetentionDays,
    auditRecords: Number(audit.rows[0]?.count ?? 0),
    archivedRecords: Number(archived.rows[0]?.count ?? 0),
    qaRecords: Number(qa.rows[0]?.count ?? 0),
    oldestAuditAt: audit.rows[0]?.oldest ? new Date(audit.rows[0].oldest as string | Date).toISOString() : null,
    oldestQaAt: qa.rows[0]?.oldest ? new Date(qa.rows[0].oldest as string | Date).toISOString() : null,
    policies: domainId
      ? []
      : policies.rows.map((row) => ({
          policy: String(row.policy),
          lastRunAt: row.last_run_at ? new Date(row.last_run_at as string | Date).toISOString() : null,
          lastArchived: Number(row.last_archived ?? 0),
          lastDeleted: Number(row.last_deleted ?? 0),
          lastError: (row.last_error as string | null) ?? null,
        })),
  };
}

export async function listQaRecords(query: QaRecordQuery, access: AccessScope): Promise<QaRecordPage> {
  const conditions: string[] = [];
  const params: unknown[] = [];
  const push = (condition: (index: number) => string, value: unknown) => {
    params.push(value);
    conditions.push(condition(params.length));
  };
  const domain = effectiveDomain(access, query.domainId);
  if (domain) push((index) => `domain_id = $${index}`, domain);
  if (query.from) push((index) => `created_at >= $${index}`, query.from);
  if (query.to) push((index) => `created_at <= $${index}`, query.to);
  if (query.userId) push((index) => `user_id = $${index}`, query.userId);
  if (query.status) push((index) => `status = $${index}`, query.status);
  const where = conditions.length ? `WHERE ${conditions.join(" AND ")}` : "";
  const countParams = [...params];
  const dataParams = [...params, query.limit, query.offset];
  const pool = getPostgresPool();
  const [rows, total] = await Promise.all([
    pool.query(
      `SELECT id, run_id, session_id, domain_id, user_id, question, answer, status, stop_reason,
              error_message, model_name, created_at, settled_at
       FROM ${table("assistant_qa_records")} ${where}
       ORDER BY created_at DESC, id DESC LIMIT $${countParams.length + 1} OFFSET $${countParams.length + 2}`,
      dataParams,
    ),
    pool.query(`SELECT count(*)::bigint AS total FROM ${table("assistant_qa_records")} ${where}`, countParams),
  ]);
  return {
    items: rows.rows.map((row): QaRecordRow => ({
      id: String(row.id),
      runId: String(row.run_id),
      sessionId: String(row.session_id),
      domainId: String(row.domain_id),
      userId: (row.user_id as string | null) ?? null,
      question: String(row.question ?? ""),
      answer: String(row.answer ?? ""),
      status: String(row.status),
      stopReason: (row.stop_reason as string | null) ?? null,
      errorMessage: (row.error_message as string | null) ?? null,
      modelName: (row.model_name as string | null) ?? null,
      createdAt: new Date(row.created_at as string | Date).toISOString(),
      settledAt: row.settled_at ? new Date(row.settled_at as string | Date).toISOString() : null,
    })),
    total: Number(total.rows[0]?.total ?? 0),
  };
}

/** Secrets never enter the audit store; nested values under sensitive names are dropped before persistence. */
const SENSITIVE_KEY = /(password|passwd|secret|token|api[-_]?key|authorization|cookie|credential|private[-_]?key)/iu;

export function sanitizeDetails(value: unknown, depth = 0): unknown {
  if (depth > 6) return "[truncated]";
  if (value === null || typeof value !== "object") {
    if (typeof value === "string" && value.length > 4096) return `${value.slice(0, 4096)}…`;
    return value;
  }
  if (Array.isArray(value)) return value.slice(0, 100).map((item) => sanitizeDetails(item, depth + 1));
  const result: Record<string, unknown> = {};
  for (const [key, entry] of Object.entries(value as Record<string, unknown>)) {
    if (SENSITIVE_KEY.test(key)) continue;
    result[key] = sanitizeDetails(entry, depth + 1);
  }
  return result;
}
