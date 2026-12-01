import crypto from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { z } from "zod";
import type { DomainConfig } from "./config.js";
import type { Db } from "./db.js";
import type { PraxisDomainStore, StoredPraxisDomain } from "./domain-store.js";
import { ledgerSchemaForDomain } from "./registry.js";

const READER_VIEWS = [
  "workflow_run",
  "workflow_case",
  "assignment_request",
  "step_run",
  "approval_decision",
  "model_decision",
  "context_assembly",
];

const credentialsObject = z.record(
  z.object({ loginCode: z.string().min(1), password: z.string().min(1) }),
);

export const provisionDomainSchema = z.object({
  loginCode: z.string().min(1),
  password: z.string().min(1),
  principalCredentials: z
    .union([z.string(), credentialsObject])
    .optional(),
  executorFallback: z.enum(["deny", "service"]).optional(),
  singleSubject: z.string().min(1).nullable().optional(),
  readerRole: z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/).optional(),
  readerPassword: z.string().min(1).optional(),
});

export type ProvisionDomainInput = z.infer<typeof provisionDomainSchema>;

export interface ProvisionDomainResult {
  domain: StoredPraxisDomain;
  readerPasswordGenerated: boolean;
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
    if (!domainId) throw new Error("domainId is required");
    const schemaName = ledgerSchemaForDomain(domainId);
    const existing = await this.store.get(domainId);
    const readerRole = input.readerRole ?? deriveReaderRole(domainId);
    const reuseReaderPassword =
      existing?.readerRole === readerRole ? existing.config.readerPassword : null;
    const readerPassword =
      input.readerPassword ?? reuseReaderPassword ?? crypto.randomBytes(32).toString("base64url");
    const config: DomainConfig = {
      domainId,
      loginCode: input.loginCode,
      password: input.password,
      principalCredentials:
        typeof input.principalCredentials === "string"
          ? input.principalCredentials
          : input.principalCredentials
            ? JSON.stringify(input.principalCredentials)
            : undefined,
      executorFallback: input.executorFallback ?? "deny",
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
    await client.query(`GRANT CONNECT ON DATABASE "${database}" TO "${readerRole}"`);
    await client.query(`GRANT USAGE ON SCHEMA "${schemaName}" TO "${readerRole}"`);
    await client.query(
      `REVOKE ALL ON ALL TABLES IN SCHEMA "${schemaName}" FROM "${readerRole}"`,
    );
    for (const view of READER_VIEWS) {
      await client.query(`GRANT SELECT ON "${schemaName}"."${view}" TO "${readerRole}"`);
    }
    await client.query(`GRANT SELECT ON "${schemaName}"."_case" TO "${readerRole}"`);
  }
}

function deriveReaderRole(domainId: string): string {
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
