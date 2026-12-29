import { createHash, randomUUID } from "node:crypto";
import { mkdir, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { gzipSync } from "node:zlib";
import { getPostgresPool, qualifiedTable as table } from "../../infrastructure/postgres";
import { runtimeDataDir } from "../../content/layout";
import { createLogger } from "../../logging/logger";
import { recordAuditEventSafely } from "./events";

const logger = createLogger("compliance-retention");

/** The compliance floor from the project requirement: records are kept at least six months. */
export const MIN_RETENTION_DAYS = 180;
const MAX_RETENTION_DAYS = 3650;
const ARCHIVE_BATCH_SIZE = 1000;
const MAX_BATCHES_PER_RUN = 20;
const RETENTION_INTERVAL_MS = 6 * 60 * 60 * 1000;

export interface ComplianceRetentionPolicy {
  auditRetentionDays: number;
  qaRetentionDays: number;
}

function retentionDaysFromEnv(name: string, fallback: number): number {
  const raw = process.env[name]?.trim();
  if (!raw) return fallback;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(MAX_RETENTION_DAYS, Math.max(MIN_RETENTION_DAYS, Math.trunc(parsed)));
}

export function complianceRetentionPolicy(): ComplianceRetentionPolicy {
  return {
    auditRetentionDays: retentionDaysFromEnv("ONTOMATO_AUDIT_RETENTION_DAYS", MIN_RETENTION_DAYS),
    qaRetentionDays: retentionDaysFromEnv("ONTOMATO_QA_RETENTION_DAYS", MIN_RETENTION_DAYS),
  };
}

export function auditArchiveDir(): string {
  return runtimeDataDir("compliance", "audit-archives");
}

export function retentionCutoff(days: number, now: number): Date {
  return new Date(now - days * 24 * 60 * 60 * 1000);
}

async function updateRetentionState(
  policy: string,
  state: { archived: number; deleted: number; error: string | null },
  now: Date,
): Promise<void> {
  await getPostgresPool().query(
    `INSERT INTO ${table("compliance_retention_state")}
       (policy, last_run_at, last_archived, last_deleted, last_error, updated_at)
     VALUES ($1,$2,$3,$4,$5,$2)
     ON CONFLICT (policy) DO UPDATE SET
       last_run_at = EXCLUDED.last_run_at,
       last_archived = EXCLUDED.last_archived,
       last_deleted = EXCLUDED.last_deleted,
       last_error = EXCLUDED.last_error,
       updated_at = EXCLUDED.updated_at`,
    [policy, now, state.archived, state.deleted, state.error],
  );
}

interface ExpiredAuditRow {
  id: string;
  occurred_at: Date;
  category: string;
  action: string;
  outcome: string;
  source: string;
  user_id: string | null;
  login_code: string | null;
  user_name: string | null;
  domain_id: string | null;
  method: string | null;
  path: string | null;
  status_code: number | null;
  ip_address: string | null;
  user_agent: string | null;
  resource_type: string | null;
  resource_id: string | null;
  file_names: unknown;
  details: unknown;
  duration_ms: number | null;
}

function archiveRecord(row: ExpiredAuditRow): Record<string, unknown> {
  return {
    id: row.id,
    occurredAt: new Date(row.occurred_at).toISOString(),
    category: row.category,
    action: row.action,
    outcome: row.outcome,
    source: row.source,
    userId: row.user_id,
    loginCode: row.login_code,
    userName: row.user_name,
    domainId: row.domain_id,
    method: row.method,
    path: row.path,
    statusCode: row.status_code,
    ipAddress: row.ip_address,
    userAgent: row.user_agent,
    resourceType: row.resource_type,
    resourceId: row.resource_id,
    fileNames: row.file_names,
    details: row.details,
    durationMs: row.duration_ms,
  };
}

/**
 * Archives and then deletes one bounded batch of expired audit events. The batch is selected under a row lock so
 * concurrent workbench instances cannot archive or delete the same event twice.
 */
async function archiveAndDeleteBatch(
  cutoff: Date,
  domainId: string | null,
): Promise<{ archived: number; deleted: number }> {
  const client = await getPostgresPool().connect();
  try {
    await client.query("BEGIN");
    await client.query("SELECT pg_advisory_xact_lock(hashtext($1))", ["ontomato:audit-retention"]);
    const selected = await client.query(
      `SELECT id, occurred_at, category, action, outcome, source, user_id, login_code, user_name, domain_id,
              method, path, status_code, ip_address, user_agent, resource_type, resource_id, file_names,
              details, duration_ms
       FROM ${table("audit_events")}
       WHERE occurred_at < $1 AND domain_id IS NOT DISTINCT FROM $3
       ORDER BY occurred_at ASC, id ASC
       LIMIT $2
       FOR UPDATE SKIP LOCKED`,
      [cutoff, ARCHIVE_BATCH_SIZE, domainId],
    );
    if (!selected.rows.length) {
      await client.query("COMMIT");
      return { archived: 0, deleted: 0 };
    }
    const rows = selected.rows as ExpiredAuditRow[];
    const lines = rows.map((row) => JSON.stringify(archiveRecord(row))).join("\n") + "\n";
    const compressed = gzipSync(Buffer.from(lines, "utf8"), { level: 6 });
    const sha256 = createHash("sha256").update(compressed).digest("hex");
    const periodStart = new Date(rows[0]!.occurred_at);
    const periodEnd = new Date(rows[rows.length - 1]!.occurred_at);
    const domainTag = (domainId ?? "shared").replace(/[^a-zA-Z0-9_-]/gu, "_").slice(0, 64);
    const fileName = `audit-${domainTag}-${periodStart.toISOString().replace(/[-:]/gu, "").replace(/\.\d+Z$/u, "Z")}-${randomUUID()}.jsonl.gz`;
    const directory = auditArchiveDir();
    await mkdir(directory, { recursive: true, mode: 0o700 });
    const target = path.join(directory, fileName);
    const temporary = `${target}.tmp`;
    await writeFile(temporary, compressed, { mode: 0o600 });
    await rename(temporary, target);
    await client.query(
      `INSERT INTO ${table("audit_archive_batches")}
         (id, domain_id, period_start, period_end, record_count, file_name, size_bytes, sha256)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8)`,
      [randomUUID(), domainId, periodStart, periodEnd, rows.length, fileName, compressed.byteLength, sha256],
    );
    const deleted = await client.query(
      `DELETE FROM ${table("audit_events")} WHERE id = ANY($1::uuid[])`,
      [rows.map((row) => row.id)],
    );
    await client.query("COMMIT");
    return { archived: rows.length, deleted: deleted.rowCount ?? 0 };
  } catch (error) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw error;
  } finally {
    client.release();
  }
}

export async function runAuditRetentionOnce(now = Date.now()): Promise<{ archived: number; deleted: number }> {
  const policy = complianceRetentionPolicy();
  const cutoff = retentionCutoff(policy.auditRetentionDays, now);
  let archived = 0;
  let deleted = 0;
  let batches = 0;
  try {
    const domains = await getPostgresPool().query(
      `SELECT domain_id FROM ${table("audit_events")}
       WHERE occurred_at < $1
       GROUP BY domain_id ORDER BY min(occurred_at) ASC LIMIT 100`,
      [cutoff],
    );
    for (const row of domains.rows) {
      const domainId = (row.domain_id as string | null) ?? null;
      while (batches < MAX_BATCHES_PER_RUN) {
        const result = await archiveAndDeleteBatch(cutoff, domainId);
        archived += result.archived;
        deleted += result.deleted;
        batches++;
        if (result.archived < ARCHIVE_BATCH_SIZE) break;
      }
      if (batches >= MAX_BATCHES_PER_RUN) break;
    }
    await updateRetentionState("audit-events", { archived, deleted, error: null }, new Date(now));
    if (archived || deleted) {
      await recordAuditEventSafely({
        category: "audit",
        action: "retention_cycle",
        outcome: "success",
        source: "workbench",
        details: {
          policy: "audit-events",
          retentionDays: policy.auditRetentionDays,
          archived,
          deleted,
          cutoff: cutoff.toISOString(),
        },
      });
      logger.info(`Audit retention cycle completed archived=${archived} deleted=${deleted}`);
    }
    return { archived, deleted };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    await updateRetentionState("audit-events", { archived, deleted, error: message.slice(0, 500) }, new Date(now)).catch(
      () => undefined,
    );
    throw error;
  }
}

export async function runQaRetentionOnce(now = Date.now()): Promise<{ deleted: number }> {
  const policy = complianceRetentionPolicy();
  const cutoff = retentionCutoff(policy.qaRetentionDays, now);
  let deleted = 0;
  try {
    for (let batch = 0; batch < MAX_BATCHES_PER_RUN; batch++) {
      const result = await getPostgresPool().query(
        `DELETE FROM ${table("assistant_qa_records")}
         WHERE id IN (
           SELECT id FROM ${table("assistant_qa_records")}
           WHERE created_at < $1 ORDER BY created_at ASC LIMIT $2
         )`,
        [cutoff, ARCHIVE_BATCH_SIZE],
      );
      deleted += result.rowCount ?? 0;
      if ((result.rowCount ?? 0) < ARCHIVE_BATCH_SIZE) break;
    }
    await updateRetentionState("assistant-qa-records", { archived: 0, deleted, error: null }, new Date(now));
    if (deleted) logger.info(`QA retention cycle completed deleted=${deleted}`);
    return { deleted };
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    await updateRetentionState(
      "assistant-qa-records",
      { archived: 0, deleted, error: message.slice(0, 500) },
      new Date(now),
    ).catch(() => undefined);
    throw error;
  }
}

export async function runComplianceRetentionOnce(now = Date.now()): Promise<{
  audit: { archived: number; deleted: number };
  qa: { deleted: number };
}> {
  const [audit, qa] = await Promise.allSettled([runAuditRetentionOnce(now), runQaRetentionOnce(now)]);
  if (audit.status === "rejected" || qa.status === "rejected") {
    throw audit.status === "rejected" ? audit.reason : (qa as PromiseRejectedResult).reason;
  }
  return { audit: audit.value, qa: qa.value };
}

function runScheduledRetention(): void {
  void runComplianceRetentionOnce().catch((error) => {
    logger.error(
      "Compliance retention cycle failed",
      error instanceof Error ? error : new Error(String(error)),
    );
  });
}

export function startComplianceRetentionScheduler(): void {
  runScheduledRetention();
  setInterval(runScheduledRetention, RETENTION_INTERVAL_MS).unref?.();
}
