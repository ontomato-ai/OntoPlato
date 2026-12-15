import { randomUUID } from "node:crypto";
import {
  DEFAULT_DOMAIN_EGRESS_POLICY,
  domainEgressPolicySchema,
  egressRecordQuerySchema,
  type DeploymentEgressPolicy,
  type DomainEgressPolicy,
  type EgressDecision,
  type EgressDecisionSource,
  type EgressPolicySnapshot,
  type EgressRecord,
  type EgressRecordPage,
  type EgressSourceKind,
} from "@ontomato/contracts/sandbox-egress";
import { RuntimeError, missing } from "../errors";
import { runtimeLogger } from "../logging";
import type { RuntimeStore } from "../store";

export interface NewEgressRecord {
  domainId: string;
  sourceKind: EgressSourceKind;
  hostId: string;
  sessionId: string | null;
  runId: string | null;
  actorUserId: string | null;
  callerKind: string | null;
  callerId: string | null;
  callerName: string | null;
  method: string;
  scheme: "http" | "https";
  host: string;
  port: number;
  path: string;
  decision: EgressDecision;
  decisionSource: EgressDecisionSource;
  matchedRule: string | null;
  approverUserId: string | null;
  statusCode: number | null;
  durationMs: number;
  errorCode: string | null;
}

const CLEANUP_INTERVAL_MS = 60 * 60 * 1000;
const DELETE_BATCH_ROWS = 10_000;

function toRecord(row: Record<string, unknown>): EgressRecord {
  const created = row.created_at instanceof Date ? row.created_at.toISOString() : String(row.created_at);
  return {
    id: String(row.id),
    domainId: String(row.domain_id),
    createdAt: created,
    sourceKind: row.source_kind as EgressSourceKind,
    hostId: String(row.host_id),
    sessionId: row.session_id ? String(row.session_id) : null,
    runId: row.run_id ? String(row.run_id) : null,
    actorUserId: row.actor_user_id ? String(row.actor_user_id) : null,
    callerKind: row.caller_kind ? String(row.caller_kind) : null,
    callerId: row.caller_id ? String(row.caller_id) : null,
    callerName: row.caller_name ? String(row.caller_name) : null,
    method: String(row.method),
    scheme: row.scheme as "http" | "https",
    host: String(row.host),
    port: Number(row.port),
    path: String(row.path),
    decision: row.decision as EgressDecision,
    decisionSource: row.decision_source as EgressDecisionSource,
    matchedRule: row.matched_rule ? String(row.matched_rule) : null,
    approverUserId: row.approver_user_id ? String(row.approver_user_id) : null,
    statusCode: row.status_code === null || row.status_code === undefined ? null : Number(row.status_code),
    durationMs: Number(row.duration_ms),
    errorCode: row.error_code ? String(row.error_code) : null,
  };
}

/** Single owner of domain egress policy persistence, egress audit records, and retention cleanup. */
export class RuntimeEgressStore {
  private cleanupTimer?: ReturnType<typeof setInterval>;
  private cleaning = false;
  private closed = false;

  constructor(
    private readonly store: RuntimeStore,
    readonly deployment: DeploymentEgressPolicy,
  ) {}

  startRetention(): void {
    if (this.cleanupTimer || this.closed) return;
    this.cleanupTimer = setInterval(() => {
      void this.runRetentionCleanup();
    }, CLEANUP_INTERVAL_MS).unref();
    void this.runRetentionCleanup();
  }

  close(): void {
    this.closed = true;
    if (this.cleanupTimer) {
      clearInterval(this.cleanupTimer);
      this.cleanupTimer = undefined;
    }
  }

  async runRetentionCleanup(): Promise<number> {
    if (this.cleaning || this.closed) return 0;
    this.cleaning = true;
    let totalRemoved = 0;
    try {
      let removed = 0;
      do {
        const result = await this.store.transaction(async (client) => {
          const lock = await client.query(
            "SELECT pg_try_advisory_xact_lock(hashtext($1)) AS owned",
            [`${this.store.schema}.egress_records:retention`],
          );
          if (!lock.rows[0]?.owned) return null;
          const deleted = await client.query(
            `DELETE FROM ${this.store.table("egress_records")}
             WHERE id IN (
               SELECT id FROM ${this.store.table("egress_records")}
               WHERE created_at < now() - ($1::int * interval '1 day')
               ORDER BY created_at, id
               LIMIT $2
             )`,
            [this.deployment.retentionDays, DELETE_BATCH_ROWS],
          );
          return deleted.rowCount ?? 0;
        });
        if (result === null) return totalRemoved;
        removed = result;
        totalRemoved += removed;
        if (removed === DELETE_BATCH_ROWS && !this.closed) {
          await new Promise<void>((done) => setImmediate(done));
        }
      } while (!this.closed && removed === DELETE_BATCH_ROWS);
      return totalRemoved;
    } catch {
      runtimeLogger.warn("Sandbox egress record retention cleanup failed; it will retry on the next tick");
      return totalRemoved;
    } finally {
      this.cleaning = false;
    }
  }

  async getDomainPolicy(domainId: string): Promise<DomainEgressPolicy> {
    const { rows } = await this.store.pool.query(
      `SELECT policy FROM ${this.store.table("egress_policies")} WHERE domain_id=$1`,
      [domainId],
    );
    if (!rows.length) return DEFAULT_DOMAIN_EGRESS_POLICY;
    return domainEgressPolicySchema.parse(rows[0].policy);
  }

  async getSnapshot(domainId: string): Promise<EgressPolicySnapshot> {
    return {
      deployment: this.deployment,
      domain: await this.getDomainPolicy(domainId),
    };
  }

  validateDomainPolicy(body: unknown): DomainEgressPolicy {
    const parsed = domainEgressPolicySchema.safeParse(body);
    if (!parsed.success) {
      const details = parsed.error.issues
        .map((issue) => `${issue.path.join(".") || "policy"}: ${issue.message}`)
        .join("; ");
      throw new RuntimeError(400, "INVALID_EGRESS_POLICY", details);
    }
    return parsed.data;
  }

  async saveDomainPolicy(domainId: string, body: unknown): Promise<EgressPolicySnapshot> {
    const policy = this.validateDomainPolicy(body);
    await this.store.pool.query(
      `INSERT INTO ${this.store.table("egress_policies")} (domain_id, policy, updated_at)
       VALUES ($1, $2::jsonb, now())
       ON CONFLICT (domain_id) DO UPDATE SET policy = EXCLUDED.policy, updated_at = now()`,
      [domainId, JSON.stringify(policy)],
    );
    return { deployment: this.deployment, domain: policy };
  }

  async record(entry: NewEgressRecord): Promise<EgressRecord> {
    const id = randomUUID();
    const { rows } = await this.store.pool.query(
      `INSERT INTO ${this.store.table("egress_records")} (
        id, domain_id, source_kind, host_id, session_id, run_id,
        actor_user_id, caller_kind, caller_id, caller_name,
        method, scheme, host, port, path,
        decision, decision_source, matched_rule, approver_user_id,
        status_code, duration_ms, error_code
      ) VALUES (
        $1,$2,$3,$4,$5,$6,
        $7,$8,$9,$10,
        $11,$12,$13,$14,$15,
        $16,$17,$18,$19,
        $20,$21,$22
      ) RETURNING *`,
      [
        id,
        entry.domainId,
        entry.sourceKind,
        entry.hostId,
        entry.sessionId,
        entry.runId,
        entry.actorUserId,
        entry.callerKind,
        entry.callerId,
        entry.callerName,
        entry.method,
        entry.scheme,
        entry.host,
        entry.port,
        entry.path,
        entry.decision,
        entry.decisionSource,
        entry.matchedRule,
        entry.approverUserId,
        entry.statusCode,
        Math.max(0, Math.round(entry.durationMs)),
        entry.errorCode,
      ],
    );
    return toRecord(rows[0]);
  }

  async queryRecords(domainId: string, rawQuery: unknown): Promise<EgressRecordPage> {
    const query = egressRecordQuerySchema.parse(rawQuery);
    const clauses = ["domain_id = $1"];
    const params: unknown[] = [domainId];
    if (query.decision) {
      params.push(query.decision);
      clauses.push(`decision = $${params.length}`);
    }
    if (query.sourceKind) {
      params.push(query.sourceKind);
      clauses.push(`source_kind = $${params.length}`);
    }
    if (query.method) {
      params.push(query.method);
      clauses.push(`method = $${params.length}`);
    }
    if (query.host) {
      params.push(`%${query.host.toLowerCase()}%`);
      clauses.push(`lower(host) LIKE $${params.length}`);
    }
    const where = clauses.join(" AND ");
    const countRes = await this.store.pool.query(
      `SELECT count(*)::int AS total FROM ${this.store.table("egress_records")} WHERE ${where}`,
      params,
    );
    const total = Number(countRes.rows[0]?.total ?? 0);
    const offset = (query.page - 1) * query.pageSize;
    const rowsRes = await this.store.pool.query(
      `SELECT * FROM ${this.store.table("egress_records")}
       WHERE ${where}
       ORDER BY created_at DESC, id DESC
       LIMIT $${params.length + 1} OFFSET $${params.length + 2}`,
      [...params, query.pageSize, offset],
    );
    return {
      items: rowsRes.rows.map((row) => toRecord(row)),
      total,
      page: query.page,
      pageSize: query.pageSize,
      retentionDays: this.deployment.retentionDays,
    };
  }

  async getRecord(domainId: string, id: string): Promise<EgressRecord> {
    const { rows } = await this.store.pool.query(
      `SELECT * FROM ${this.store.table("egress_records")} WHERE domain_id=$1 AND id=$2`,
      [domainId, id],
    );
    if (!rows.length) missing();
    return toRecord(rows[0]);
  }

  async registerPendingQuestion(entry: {
    questionId: string;
    hostId: string;
    domainId: string;
    sessionId: string;
    method: string;
    host: string;
    path: string;
    language: string;
  }): Promise<void> {
    await this.store.pool.query(
      `INSERT INTO ${this.store.table("egress_pending_questions")}
       (question_id, host_id, domain_id, session_id, method, host, path, language)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
       ON CONFLICT (question_id) DO NOTHING`,
      [
        entry.questionId,
        entry.hostId,
        entry.domainId,
        entry.sessionId,
        entry.method,
        entry.host,
        entry.path,
        entry.language,
      ],
    );
  }

  async clearPendingQuestion(questionId: string): Promise<void> {
    await this.store.pool.query(
      `DELETE FROM ${this.store.table("egress_pending_questions")} WHERE question_id=$1`,
      [questionId],
    );
  }

  async listOrphanedPendingQuestions(): Promise<
    Array<{
      questionId: string;
      hostId: string;
      domainId: string;
      sessionId: string;
      method: string;
      host: string;
      path: string;
      language: string;
    }>
  > {
    const { rows } = await this.store.pool.query(
      `SELECT question_id, host_id, domain_id, session_id, method, host, path, language
       FROM ${this.store.table("egress_pending_questions")}`,
    );
    return rows.map((row) => ({
      questionId: String(row.question_id),
      hostId: String(row.host_id),
      domainId: String(row.domain_id),
      sessionId: String(row.session_id),
      method: String(row.method),
      host: String(row.host),
      path: String(row.path),
      language: String(row.language),
    }));
  }
}
