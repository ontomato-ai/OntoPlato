import crypto from "node:crypto";
import type { Db } from "./db.js";

export function ledgerSchemaForDomain(domainId: string): string {
  const safe = String(domainId).replace(/[^A-Za-z0-9_]/g, "_");
  if (!safe) throw new Error(`Cannot derive a schema name from domain ${domainId}`);
  const plain = `ledger_${safe}`;
  if (plain.length <= 63) return plain;
  const digest = crypto.createHash("sha256").update(safe).digest("hex").slice(0, 12);
  return `ledger_${safe.slice(0, 47)}_${digest}`;
}

/**
 * Resolves which ledger schema a domain (or a run/step) lives in.
 *
 * The schema is the isolation boundary: a query is always schema-qualified, so one domain can
 * never read another's rows even if a caller passes the wrong id. Ontomato never sees this
 * mapping — it only knows the clean class names.
 */
export class DomainRegistry {
  private readonly byDomain = new Map<string, string>();
  private readonly domainByRun = new Map<string, string>();
  private readonly domainByStep = new Map<string, string>();

  constructor(private readonly db: Db) {}

  async schemaForDomain(domainId: string): Promise<string> {
    const cached = this.byDomain.get(domainId);
    if (cached) return cached;
    const row = await this.db.query(
      "SELECT schema_name FROM control.ledger_domain WHERE domain_id = $1",
      [domainId],
    );
    if (row.rowCount === 0) {
      throw new Error(`No ledger schema is registered for domain ${domainId}`);
    }
    const schema = row.rows[0].schema_name as string;
    this.byDomain.set(domainId, schema);
    return schema;
  }

  async domainForRun(runId: string): Promise<string> {
    const cached = this.domainByRun.get(runId);
    if (cached) return cached;
    const row = await this.db.query(
      "SELECT domain_id FROM control.run_index WHERE run_id = $1",
      [runId],
    );
    if (row.rowCount === 0) throw new Error(`Run not found: ${runId}`);
    const domainId = String(row.rows[0].domain_id);
    this.domainByRun.set(runId, domainId);
    return domainId;
  }

  async domainForStep(stepId: string): Promise<string> {
    const cached = this.domainByStep.get(stepId);
    if (cached) return cached;
    const row = await this.db.query(
      "SELECT domain_id FROM control.step_index WHERE step_id = $1",
      [stepId],
    );
    if (row.rowCount === 0) throw new Error(`Step not found: ${stepId}`);
    const domainId = String(row.rows[0].domain_id);
    this.domainByStep.set(stepId, domainId);
    return domainId;
  }

  async schemaForRun(runId: string): Promise<string> {
    return this.schemaForDomain(await this.domainForRun(runId));
  }

  async schemaForStep(stepId: string): Promise<string> {
    return this.schemaForDomain(await this.domainForStep(stepId));
  }

  async register(domainId: string, schemaName: string): Promise<void> {
    if (!/^ledger_[A-Za-z0-9_]+$/.test(schemaName)) {
      throw new Error(`Invalid ledger schema name: ${schemaName}`);
    }
    await this.db.query(
      `INSERT INTO control.ledger_domain (domain_id, schema_name) VALUES ($1, $2)
       ON CONFLICT (domain_id) DO UPDATE SET schema_name = EXCLUDED.schema_name`,
      [domainId, schemaName],
    );
    this.byDomain.set(domainId, schemaName);
  }

  evict(domainId: string): void {
    this.byDomain.delete(domainId);
    for (const [runId, owner] of this.domainByRun) {
      if (owner === domainId) this.domainByRun.delete(runId);
    }
    for (const [stepId, owner] of this.domainByStep) {
      if (owner === domainId) this.domainByStep.delete(stepId);
    }
  }
}

/** A schema name is interpolated into SQL, so it is validated rather than escaped ad hoc. */
export function quoteSchema(schema: string): string {
  if (!/^ledger_[A-Za-z0-9_]+$/.test(schema)) {
    throw new Error(`Invalid ledger schema name: ${schema}`);
  }
  return `"${schema}"`;
}
