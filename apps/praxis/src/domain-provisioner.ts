import crypto from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import type { DomainConfig } from "./config.js";
import type { Db } from "./db.js";
import type { PraxisDomainStore, StoredPraxisDomain } from "./domain-store.js";
import { ledgerSchemaForDomain, quoteSchema } from "./registry.js";

export const PRAXIS_READER_VIEWS = [
  "workflow_run",
  "workflow_case",
  "step_run",
  "node_instance",
  "node_transition",
  "work_item",
  "artifact",
  "approval_decision",
  "model_decision",
  "context_assembly",
  "assignment_request",
  "agent_execution_request",
  "agent_mailbox_item",
] as const;

export class DomainProvisionInputError extends Error {}

export const provisionDomainSchema = z.object({
  singleSubject: z.string().min(1).nullable().optional(),
  readerRole: z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/).optional(),
  readerPassword: z.string().min(1).optional(),
}).strict();

export type ProvisionDomainInput = z.infer<typeof provisionDomainSchema>;

export interface ProvisionDomainResult {
  domain: StoredPraxisDomain;
  readerPasswordGenerated: boolean;
}

export interface DeprovisionDomainOptions {
  /** Invoked after taking the domain out of active rotation and before dropping database objects. */
  beforeDrop?: () => void;
}

export interface DeprovisionDomainResult {
  domainId: string;
  schemaName: string;
  readerRole: string | null;
  droppedSchemas: string[];
  droppedRoles: string[];
}

export class DomainProvisioner {
  private readonly migrations = fileURLToPath(
    new URL("../migrations/ledger", import.meta.url),
  );

  constructor(
    private readonly db: Db,
    private readonly store: PraxisDomainStore,
  ) {}

  async provision(
    domainIdInput: string,
    input: ProvisionDomainInput,
  ): Promise<ProvisionDomainResult> {
    const domainId = domainIdInput.trim();
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    const schemaName = ledgerSchemaForDomain(domainId);
    const existing = await this.store.get(domainId);
    const readerRole = input.readerRole ?? deriveReaderRole(domainId);
    const reuseReaderPassword =
      existing?.readerRole === readerRole ? existing.config.readerPassword : null;
    const readerPassword =
      input.readerPassword ?? reuseReaderPassword ?? crypto.randomBytes(32).toString("base64url");
    const config: DomainConfig = {
      domainId,
      singleSubject: input.singleSubject ?? null,
      readerRole,
      readerPassword,
    };

    await this.store.saveProvisioning(config);
    const client = await this.db.connect();
    const lockKey = `ontopraxis:provision:${domainId}`;
    let locked = false;
    try {
      await client.query("SELECT pg_advisory_lock(hashtext($1))", [lockKey]);
      locked = true;
      await client.query(`CREATE SCHEMA IF NOT EXISTS "${schemaName}"`);
      await this.applyLedgerMigrations(client, schemaName);
      await this.grantReader(client, schemaName, readerRole, readerPassword);
      await client.query(
        `INSERT INTO control.ledger_domain (domain_id, schema_name)
         VALUES ($1,$2)
         ON CONFLICT (domain_id) DO UPDATE SET schema_name = EXCLUDED.schema_name`,
        [domainId, schemaName],
      );
      const domain = await this.store.markActive(domainId);
      return {
        domain,
        readerPasswordGenerated:
          input.readerPassword === undefined && reuseReaderPassword === null,
      };
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      await this.store.markFailed(domainId, message).catch(() => undefined);
      throw error;
    } finally {
      if (locked) {
        await client.query("SELECT pg_advisory_unlock(hashtext($1))", [lockKey]).catch(
          () => undefined,
        );
      }
      client.release();
    }
  }

  /**
   * Physically removes a domain's ledger schema, dedicated read-only role, and control-plane rows.
   *
   * Ordering is chosen for retryability: control-plane rows stay in place (with `praxis_domain`
   * marked disabled to stop active traffic) until the schema and reader role have been dropped,
   * so any partial failure can be completed cleanly by retrying the same call.
   */
  async deprovision(
    domainIdInput: string,
    options: DeprovisionDomainOptions = {},
  ): Promise<DeprovisionDomainResult> {
    const domainId = domainIdInput.trim();
    if (!domainId) throw new DomainProvisionInputError("domainId is required");
    const derivedSchema = ledgerSchemaForDomain(domainId);
    const derivedRole = deriveReaderRole(domainId);

    const client = await this.db.connect();
    const lockKey = `ontopraxis:provision:${domainId}`;
    let locked = false;
    try {
      await client.query("SELECT pg_advisory_lock(hashtext($1))", [lockKey]);
      locked = true;

      // Read plaintext metadata directly so deprovisioning never depends on decrypting config.
      const praxisRow = (
        await client.query<{ schema_name: string; reader_role: string | null }>(
          "SELECT schema_name, reader_role FROM control.praxis_domain WHERE domain_id = $1",
          [domainId],
        )
      ).rows[0];
      const ledgerRow = (
        await client.query<{ schema_name: string }>(
          "SELECT schema_name FROM control.ledger_domain WHERE domain_id = $1",
          [domainId],
        )
      ).rows[0];

      const candidateSchemas = uniqueNonEmpty([
        praxisRow?.schema_name,
        ledgerRow?.schema_name,
        derivedSchema,
      ]);
      const schemasToDrop: string[] = [];
      for (const schemaName of candidateSchemas) {
        if (!/^ledger_[A-Za-z0-9_]+$/.test(schemaName)) continue;
        const ownedByOther = await client.query(
          `SELECT 1 FROM control.praxis_domain WHERE schema_name = $1 AND domain_id <> $2
           UNION ALL
           SELECT 1 FROM control.ledger_domain WHERE schema_name = $1 AND domain_id <> $2
           LIMIT 1`,
          [schemaName, domainId],
        );
        if ((ownedByOther.rowCount ?? 0) === 0) {
          schemasToDrop.push(schemaName);
        }
      }

      const candidateRoles = uniqueNonEmpty([
        praxisRow?.reader_role,
        derivedRole,
      ]);
      const unsharedCandidateRoles: string[] = [];
      for (const roleName of candidateRoles) {
        if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(roleName)) continue;
        const ownedByOther = await client.query(
          `SELECT 1
             FROM control.praxis_domain
            WHERE reader_role = $1
              AND domain_id <> $2
            LIMIT 1`,
          [roleName, domainId],
        );
        if ((ownedByOther.rowCount ?? 0) === 0) {
          unsharedCandidateRoles.push(roleName);
        }
      }

      // Take the domain out of active rotation before dropping objects while keeping control rows
      // intact so a retry after any mid-flight failure still knows the exact schema and role names.
      if (praxisRow) {
        await client.query(
          `UPDATE control.praxis_domain
              SET status = 'disabled',
                  revision = revision + 1,
                  last_error = NULL,
                  updated_at = now()
            WHERE domain_id = $1
              AND status <> 'disabled'`,
          [domainId],
        );
      }
      options.beforeDrop?.();

      const database = String(
        (await client.query<{ name: string }>("SELECT current_database() AS name")).rows[0]!
          .name,
      );

      // Lock out and disconnect exclusive reader roles before dropping schemas so idle or active
      // reader pool connections cannot hold locks or reconnect during DROP SCHEMA.
      for (const roleName of unsharedCandidateRoles) {
        const roleOid = await this.findDroppableRoleOid(client, roleName);
        if (roleOid === null) continue;
        if (await this.hasExternalRoleDependencies(client, roleOid, schemasToDrop)) continue;
        await client.query(`ALTER ROLE "${roleName}" NOLOGIN`);
        await this.terminateRoleSessions(client, roleName);
      }

      for (const schemaName of schemasToDrop) {
        await client.query(`DROP SCHEMA IF EXISTS ${quoteSchema(schemaName)} CASCADE`);
      }

      const droppedRoles: string[] = [];
      for (const roleName of unsharedCandidateRoles) {
        const roleOid = await this.findDroppableRoleOid(client, roleName);
        if (roleOid === null) continue;
        // Re-check after schema removal: any remaining non-database dependency belongs to another
        // schema or database, so the role must be left intact.
        if (await this.hasExternalRoleDependencies(client, roleOid, [])) continue;
        await client.query(`ALTER ROLE "${roleName}" NOLOGIN`);
        await this.terminateRoleSessions(client, roleName);
        await client.query(
          `REVOKE ALL PRIVILEGES ON DATABASE ${quoteIdent(database)} FROM "${roleName}"`,
        );
        await client.query(`DROP ROLE IF EXISTS "${roleName}"`);
        droppedRoles.push(roleName);
      }

      // Delete control-plane rows last in a single transaction, honoring foreign keys from
      // step_index and run_index to ledger_domain.
      await client.query("BEGIN");
      try {
        await client.query("DELETE FROM control.step_index WHERE domain_id = $1", [domainId]);
        await client.query("DELETE FROM control.run_index WHERE domain_id = $1", [domainId]);
        if (schemasToDrop.length > 0) {
          await client.query(
            "DELETE FROM control.schema_migration WHERE schema_name = ANY($1::text[])",
            [schemasToDrop],
          );
        }
        await client.query("DELETE FROM control.ledger_domain WHERE domain_id = $1", [domainId]);
        await client.query("DELETE FROM control.praxis_domain WHERE domain_id = $1", [domainId]);
        await client.query("COMMIT");
      } catch (error) {
        await client.query("ROLLBACK").catch(() => undefined);
        throw error;
      }

      return {
        domainId,
        schemaName: praxisRow?.schema_name ?? ledgerRow?.schema_name ?? derivedSchema,
        readerRole: praxisRow?.reader_role ?? droppedRoles[0] ?? null,
        droppedSchemas: schemasToDrop,
        droppedRoles,
      };
    } finally {
      if (locked) {
        await client.query("SELECT pg_advisory_unlock(hashtext($1))", [lockKey]).catch(
          () => undefined,
        );
      }
      client.release();
    }
  }

  private async applyLedgerMigrations(
    client: import("pg").PoolClient,
    schemaName: string,
  ): Promise<void> {
    await client.query(`SET search_path TO "${schemaName}"`);
    const files = (await readdir(this.migrations))
      .filter((name) => name.endsWith(".sql"))
      .sort();
    for (const file of files) {
      const applied = await client.query(
        "SELECT 1 FROM control.schema_migration WHERE schema_name = $1 AND name = $2",
        [schemaName, file],
      );
      if ((applied.rowCount ?? 0) > 0) continue;
      const sql = await readFile(path.join(this.migrations, file), "utf8");
      await client.query("BEGIN");
      try {
        await client.query(sql);
        await client.query(
          "INSERT INTO control.schema_migration (schema_name, name) VALUES ($1,$2)",
          [schemaName, file],
        );
        await client.query("COMMIT");
      } catch (error) {
        await client.query("ROLLBACK");
        throw error;
      }
    }
  }

  private async grantReader(
    client: import("pg").PoolClient,
    schemaName: string,
    readerRole: string,
    readerPassword: string,
  ): Promise<void> {
    assertIdentifier(readerRole);
    const exists = await client.query("SELECT 1 FROM pg_roles WHERE rolname = $1", [
      readerRole,
    ]);
    const statement = exists.rowCount
      ? "SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', $1::text, $2::text) AS sql"
      : "SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', $1::text, $2::text) AS sql";
    const ddl = await client.query<{ sql: string }>(statement, [
      readerRole,
      readerPassword,
    ]);
    await client.query(ddl.rows[0]!.sql);
    const database = String(
      (await client.query<{ name: string }>("SELECT current_database() AS name")).rows[0]!
        .name,
    );
    await client.query(`GRANT CONNECT ON DATABASE ${quoteIdent(database)} TO "${readerRole}"`);
    await client.query(`GRANT USAGE ON SCHEMA "${schemaName}" TO "${readerRole}"`);
    await client.query(
      `REVOKE ALL ON ALL TABLES IN SCHEMA "${schemaName}" FROM "${readerRole}"`,
    );
    for (const view of PRAXIS_READER_VIEWS) {
      await client.query(`GRANT SELECT ON "${schemaName}"."${view}" TO "${readerRole}"`);
    }
  }

  private async findDroppableRoleOid(
    client: import("pg").PoolClient,
    roleName: string,
  ): Promise<string | null> {
    assertIdentifier(roleName);
    if (roleName.startsWith("pg_")) return null;
    const result = await client.query<{
      oid: string;
      rolsuper: boolean;
      is_current_user: boolean;
      is_session_user: boolean;
    }>(
      `SELECT oid::text AS oid,
              rolsuper,
              rolname = current_user AS is_current_user,
              rolname = session_user AS is_session_user
         FROM pg_roles
        WHERE rolname = $1`,
      [roleName],
    );
    const row = result.rows[0];
    if (!row || row.rolsuper || row.is_current_user || row.is_session_user) {
      return null;
    }
    return row.oid;
  }

  private async hasExternalRoleDependencies(
    client: import("pg").PoolClient,
    roleOid: string,
    allowedSchemas: readonly string[],
  ): Promise<boolean> {
    if (allowedSchemas.length === 0) {
      const result = await client.query(
        `SELECT 1
           FROM pg_shdepend d
           JOIN pg_database db ON db.datname = current_database()
          WHERE d.refclassid = 'pg_authid'::regclass
            AND d.refobjid = $1::oid
            AND NOT (
              d.dbid = 0
              AND d.classid = 'pg_database'::regclass
              AND d.objid = db.oid
            )
          LIMIT 1`,
        [roleOid],
      );
      return (result.rowCount ?? 0) > 0;
    }
    const result = await client.query(
      `SELECT 1
         FROM pg_shdepend d
         JOIN pg_database db ON db.datname = current_database()
        WHERE d.refclassid = 'pg_authid'::regclass
          AND d.refobjid = $1::oid
          AND NOT (
            d.dbid = 0
            AND d.classid = 'pg_database'::regclass
            AND d.objid = db.oid
          )
          AND NOT (
            d.dbid = db.oid
            AND d.classid = 'pg_namespace'::regclass
            AND EXISTS (
              SELECT 1 FROM pg_namespace n
               WHERE n.oid = d.objid
                 AND n.nspname = ANY($2::text[])
            )
          )
          AND NOT (
            d.dbid = db.oid
            AND d.classid = 'pg_class'::regclass
            AND EXISTS (
              SELECT 1 FROM pg_class c
              JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE c.oid = d.objid
                 AND n.nspname = ANY($2::text[])
            )
          )
        LIMIT 1`,
      [roleOid, allowedSchemas],
    );
    return (result.rowCount ?? 0) > 0;
  }

  private async terminateRoleSessions(
    client: import("pg").PoolClient,
    roleName: string,
  ): Promise<void> {
    try {
      await client.query(
        `SELECT pg_terminate_backend(pid)
           FROM pg_stat_activity
          WHERE datname = current_database()
            AND usename = $1
            AND pid <> pg_backend_pid()`,
        [roleName],
      );
    } catch (error) {
      if (!isInsufficientPrivilege(error)) throw error;
    }
  }
}

export function deriveReaderRole(domainId: string): string {
  const safe = domainId.replace(/[^A-Za-z0-9_]/g, "_");
  const plain = `ontopraxis_reader_${safe}`;
  if (plain.length <= 63) return plain;
  const digest = crypto.createHash("sha256").update(safe).digest("hex").slice(0, 12);
  return `ontopraxis_reader_${safe.slice(0, 36)}_${digest}`;
}

function assertIdentifier(value: string): void {
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(value)) {
    throw new Error(`Invalid reader role: ${value}`);
  }
}

function quoteIdent(value: string): string {
  return `"${value.replace(/"/g, '""')}"`;
}

function uniqueNonEmpty(values: Array<string | null | undefined>): string[] {
  const result: string[] = [];
  for (const value of values) {
    if (value && !result.includes(value)) result.push(value);
  }
  return result;
}

function isInsufficientPrivilege(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    (error as { code?: unknown }).code === "42501"
  );
}
