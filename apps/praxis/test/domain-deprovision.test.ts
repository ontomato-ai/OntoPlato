import http from "node:http";
import express from "express";
import { describe, expect, it, vi } from "vitest";
import { loadConfig } from "../src/config.js";
import type { Db } from "../src/db.js";
import { createDomainAdminRouter } from "../src/domain-admin.js";
import { DomainProvisioner } from "../src/domain-provisioner.js";
import { PraxisDomainStore } from "../src/domain-store.js";
import { PraxisDomains } from "../src/domains.js";
import type { Ledger } from "../src/ledger.js";
import { DomainRegistry } from "../src/registry.js";

interface FakeRole {
  oid: string;
  name: string;
  canLogin: boolean;
  isSuper: boolean;
  hasDbPrivilege: boolean;
  schemaPrivileges: Set<string>;
  externalDependencies: number;
  activeSessions: number;
}

interface FakePraxisDomainRow {
  domain_id: string;
  schema_name: string;
  status: string;
  reader_role: string | null;
  revision: number;
  last_error: string | null;
}

interface FakeControlSnapshot {
  praxisDomains: Map<string, FakePraxisDomainRow>;
  ledgerDomains: Map<string, string>;
  schemaMigrations: Array<{ schema_name: string; name: string }>;
  runIndex: Array<{ run_id: string; domain_id: string }>;
  stepIndex: Array<{ step_id: string; run_id: string; domain_id: string }>;
}

/**
 * In-memory PostgreSQL state machine covering schema, role, pg_shdepend, FK, and transaction
 * semantics so deprovision invariants can be verified without a live database server.
 */
class FakePgDatabase {
  readonly databaseName = "ontoplato";
  readonly currentUser = "ontoplato";
  readonly schemas = new Set<string>(["public", "control"]);
  readonly roles = new Map<string, FakeRole>();
  readonly heldLocks = new Set<string>();
  canTerminateBackends = true;
  private nextOid = 10000;

  praxisDomains = new Map<string, FakePraxisDomainRow>();
  ledgerDomains = new Map<string, string>();
  schemaMigrations: Array<{ schema_name: string; name: string }> = [];
  runIndex: Array<{ run_id: string; domain_id: string }> = [];
  stepIndex: Array<{ step_id: string; run_id: string; domain_id: string }> = [];

  private failRules: Array<{ pattern: RegExp; error: Error }> = [];

  failNext(pattern: RegExp, error: Error): void {
    this.failRules.push({ pattern, error });
  }

  seedDomain(options: {
    domainId: string;
    schemaName: string;
    readerRole?: string | null;
    status?: string;
    runIds?: string[];
    stepIds?: string[];
    activeSessions?: number;
    sharedWithSchema?: string;
    roleIsSuper?: boolean;
    omitPraxisRow?: boolean;
    omitRole?: boolean;
  }): void {
    this.schemas.add(options.schemaName);
    this.ledgerDomains.set(options.domainId, options.schemaName);
    this.schemaMigrations.push(
      { schema_name: options.schemaName, name: "001_init.sql" },
      { schema_name: options.schemaName, name: "002_assignment.sql" },
    );
    if (!options.omitPraxisRow) {
      this.praxisDomains.set(options.domainId, {
        domain_id: options.domainId,
        schema_name: options.schemaName,
        status: options.status ?? "active",
        reader_role: options.readerRole ?? null,
        revision: 1,
        last_error: null,
      });
    }
    for (const runId of options.runIds ?? []) {
      this.runIndex.push({ run_id: runId, domain_id: options.domainId });
    }
    for (const stepId of options.stepIds ?? []) {
      this.stepIndex.push({
        step_id: stepId,
        run_id: options.runIds?.[0] ?? "run-default",
        domain_id: options.domainId,
      });
    }
    if (options.readerRole && !options.omitRole) {
      const existing = this.roles.get(options.readerRole);
      const role: FakeRole = existing ?? {
        oid: String(this.nextOid++),
        name: options.readerRole,
        canLogin: true,
        isSuper: options.roleIsSuper ?? false,
        hasDbPrivilege: true,
        schemaPrivileges: new Set<string>(),
        externalDependencies: 0,
        activeSessions: 0,
      };
      role.schemaPrivileges.add(options.schemaName);
      if (options.sharedWithSchema) {
        role.schemaPrivileges.add(options.sharedWithSchema);
      }
      if (options.activeSessions !== undefined) {
        role.activeSessions = options.activeSessions;
      }
      this.roles.set(options.readerRole, role);
    }
  }

  asDb(): Db {
    const query = (sql: string, params: unknown[] = []) => this.execute(sql, params, { tx: null });
    return {
      query,
      connect: async () => {
        const state: { tx: FakeControlSnapshot | null } = { tx: null };
        return {
          query: (sql: string, params: unknown[] = []) => this.execute(sql, params, state),
          release: () => undefined,
        };
      },
    } as unknown as Db;
  }

  private snapshotControl(): FakeControlSnapshot {
    return {
      praxisDomains: new Map(
        [...this.praxisDomains.entries()].map(([k, v]) => [k, { ...v }]),
      ),
      ledgerDomains: new Map(this.ledgerDomains),
      schemaMigrations: this.schemaMigrations.map((row) => ({ ...row })),
      runIndex: this.runIndex.map((row) => ({ ...row })),
      stepIndex: this.stepIndex.map((row) => ({ ...row })),
    };
  }

  private restoreControl(snapshot: FakeControlSnapshot): void {
    this.praxisDomains = snapshot.praxisDomains;
    this.ledgerDomains = snapshot.ledgerDomains;
    this.schemaMigrations = snapshot.schemaMigrations;
    this.runIndex = snapshot.runIndex;
    this.stepIndex = snapshot.stepIndex;
  }

  private async execute(
    rawSql: string,
    params: unknown[],
    state: { tx: FakeControlSnapshot | null },
  ): Promise<{ rows: Record<string, unknown>[]; rowCount: number }> {
    const sql = rawSql.replace(/\s+/g, " ").trim();

    const failIndex = this.failRules.findIndex((rule) => rule.pattern.test(sql));
    if (failIndex >= 0) {
      const [rule] = this.failRules.splice(failIndex, 1);
      throw rule!.error;
    }

    if (sql === "BEGIN") {
      state.tx = this.snapshotControl();
      return { rows: [], rowCount: 0 };
    }
    if (sql === "COMMIT") {
      state.tx = null;
      return { rows: [], rowCount: 0 };
    }
    if (sql === "ROLLBACK") {
      if (state.tx) {
        this.restoreControl(state.tx);
        state.tx = null;
      }
      return { rows: [], rowCount: 0 };
    }
    if (sql.startsWith("SELECT pg_advisory_lock")) {
      this.heldLocks.add(String(params[0]));
      return { rows: [{ pg_advisory_lock: "" }], rowCount: 1 };
    }
    if (sql.startsWith("SELECT pg_advisory_unlock")) {
      this.heldLocks.delete(String(params[0]));
      return { rows: [{ pg_advisory_unlock: true }], rowCount: 1 };
    }
    if (sql === "SELECT current_database() AS name") {
      return { rows: [{ name: this.databaseName }], rowCount: 1 };
    }
    if (
      sql ===
      "SELECT schema_name, reader_role FROM control.praxis_domain WHERE domain_id = $1"
    ) {
      const row = this.praxisDomains.get(String(params[0]));
      return row
        ? { rows: [{ schema_name: row.schema_name, reader_role: row.reader_role }], rowCount: 1 }
        : { rows: [], rowCount: 0 };
    }
    if (sql === "SELECT schema_name FROM control.ledger_domain WHERE domain_id = $1") {
      const schemaName = this.ledgerDomains.get(String(params[0]));
      return schemaName
        ? { rows: [{ schema_name: schemaName }], rowCount: 1 }
        : { rows: [], rowCount: 0 };
    }
    if (sql.includes("FROM control.praxis_domain WHERE schema_name = $1 AND domain_id <> $2")) {
      const schemaName = String(params[0]);
      const domainId = String(params[1]);
      const conflict =
        [...this.praxisDomains.values()].some(
          (row) => row.schema_name === schemaName && row.domain_id !== domainId,
        ) ||
        [...this.ledgerDomains.entries()].some(
          ([owner, ownedSchema]) => ownedSchema === schemaName && owner !== domainId,
        );
      return conflict ? { rows: [{ "?column?": 1 }], rowCount: 1 } : { rows: [], rowCount: 0 };
    }
    if (sql.includes("FROM control.praxis_domain WHERE reader_role = $1 AND domain_id <> $2")) {
      const roleName = String(params[0]);
      const domainId = String(params[1]);
      const conflict = [...this.praxisDomains.values()].some(
        (row) => row.reader_role === roleName && row.domain_id !== domainId,
      );
      return conflict ? { rows: [{ "?column?": 1 }], rowCount: 1 } : { rows: [], rowCount: 0 };
    }
    if (sql.startsWith("UPDATE control.praxis_domain SET status = 'disabled'")) {
      const row = this.praxisDomains.get(String(params[0]));
      if (!row || row.status === "disabled") return { rows: [], rowCount: 0 };
      row.status = "disabled";
      row.revision += 1;
      row.last_error = null;
      return { rows: [], rowCount: 1 };
    }
    if (sql.includes("FROM pg_roles WHERE rolname = $1")) {
      const roleName = String(params[0]);
      const role = this.roles.get(roleName);
      if (!role) return { rows: [], rowCount: 0 };
      return {
        rows: [
          {
            oid: role.oid,
            rolsuper: role.isSuper,
            is_current_user: role.name === this.currentUser,
            is_session_user: role.name === this.currentUser,
          },
        ],
        rowCount: 1,
      };
    }
    if (sql.includes("FROM pg_shdepend d")) {
      const roleOid = String(params[0]);
      const allowedSchemas = new Set<string>(Array.isArray(params[1]) ? (params[1] as string[]) : []);
      const role = [...this.roles.values()].find((entry) => entry.oid === roleOid);
      if (!role) return { rows: [], rowCount: 0 };
      const hasOtherSchema = [...role.schemaPrivileges].some(
        (schemaName) => !allowedSchemas.has(schemaName),
      );
      const hasExternal = role.externalDependencies > 0 || hasOtherSchema;
      return hasExternal
        ? { rows: [{ "?column?": 1 }], rowCount: 1 }
        : { rows: [], rowCount: 0 };
    }
    if (sql.startsWith("SELECT pg_terminate_backend(pid)")) {
      if (!this.canTerminateBackends) {
        const error = Object.assign(new Error("permission denied for function pg_terminate_backend"), {
          code: "42501",
        });
        throw error;
      }
      const role = this.roles.get(String(params[0]));
      if (role) role.activeSessions = 0;
      return { rows: [], rowCount: 0 };
    }
    const alterRoleMatch = /^ALTER ROLE "([^"]+)" NOLOGIN$/.exec(sql);
    if (alterRoleMatch) {
      const role = this.roles.get(alterRoleMatch[1]!);
      if (!role) throw new Error(`role "${alterRoleMatch[1]}" does not exist`);
      role.canLogin = false;
      return { rows: [], rowCount: 0 };
    }
    const dropSchemaMatch = /^DROP SCHEMA IF EXISTS "([^"]+)" CASCADE$/.exec(sql);
    if (dropSchemaMatch) {
      const schemaName = dropSchemaMatch[1]!;
      this.schemas.delete(schemaName);
      // Mirror PostgreSQL CASCADE: schema and view privileges vanish, database privileges stay.
      for (const role of this.roles.values()) {
        role.schemaPrivileges.delete(schemaName);
      }
      return { rows: [], rowCount: 0 };
    }
    const revokeDbMatch = /^REVOKE ALL PRIVILEGES ON DATABASE "([^"]+)" FROM "([^"]+)"$/.exec(sql);
    if (revokeDbMatch) {
      const role = this.roles.get(revokeDbMatch[2]!);
      if (!role) throw new Error(`role "${revokeDbMatch[2]}" does not exist`);
      role.hasDbPrivilege = false;
      return { rows: [], rowCount: 0 };
    }
    const dropRoleMatch = /^DROP ROLE IF EXISTS "([^"]+)"$/.exec(sql);
    if (dropRoleMatch) {
      const roleName = dropRoleMatch[1]!;
      const role = this.roles.get(roleName);
      if (role) {
        if (role.hasDbPrivilege || role.schemaPrivileges.size > 0 || role.externalDependencies > 0) {
          throw new Error(
            `role "${roleName}" cannot be dropped because some objects depend on it`,
          );
        }
        this.roles.delete(roleName);
      }
      return { rows: [], rowCount: 0 };
    }
    if (sql === "DELETE FROM control.step_index WHERE domain_id = $1") {
      const domainId = String(params[0]);
      const before = this.stepIndex.length;
      this.stepIndex = this.stepIndex.filter((row) => row.domain_id !== domainId);
      return { rows: [], rowCount: before - this.stepIndex.length };
    }
    if (sql === "DELETE FROM control.run_index WHERE domain_id = $1") {
      const domainId = String(params[0]);
      const before = this.runIndex.length;
      this.runIndex = this.runIndex.filter((row) => row.domain_id !== domainId);
      return { rows: [], rowCount: before - this.runIndex.length };
    }
    if (sql === "DELETE FROM control.schema_migration WHERE schema_name = ANY($1::text[])") {
      const targets = new Set<string>(params[0] as string[]);
      const before = this.schemaMigrations.length;
      this.schemaMigrations = this.schemaMigrations.filter((row) => !targets.has(row.schema_name));
      return { rows: [], rowCount: before - this.schemaMigrations.length };
    }
    if (sql === "DELETE FROM control.ledger_domain WHERE domain_id = $1") {
      const domainId = String(params[0]);
      const referencedByRun = this.runIndex.some((row) => row.domain_id === domainId);
      const referencedByStep = this.stepIndex.some((row) => row.domain_id === domainId);
      if (referencedByRun || referencedByStep) {
        throw new Error(
          `update or delete on table "ledger_domain" violates foreign key constraint`,
        );
      }
      const existed = this.ledgerDomains.delete(domainId);
      return { rows: [], rowCount: existed ? 1 : 0 };
    }
    if (sql === "DELETE FROM control.praxis_domain WHERE domain_id = $1") {
      const existed = this.praxisDomains.delete(String(params[0]));
      return { rows: [], rowCount: existed ? 1 : 0 };
    }
    if (sql.includes("FROM control.praxis_domain WHERE status = 'active'")) {
      return { rows: [], rowCount: 0 };
    }
    throw new Error(`Unhandled SQL in FakePgDatabase: ${sql}`);
  }
}

describe("DomainProvisioner.deprovision", () => {
  it("physically deletes the target domain schema, control rows, and reader role without touching other domains", async () => {
    const fakeDb = new FakePgDatabase();
    fakeDb.seedDomain({
      domainId: "domain-a",
      schemaName: "ledger_domain_a",
      readerRole: "ontopraxis_reader_domain_a",
      runIds: ["run-a1"],
      stepIds: ["step-a1"],
      activeSessions: 2,
    });
    fakeDb.seedDomain({
      domainId: "domain-b",
      schemaName: "ledger_domain_b",
      readerRole: "ontopraxis_reader_domain_b",
      runIds: ["run-b1"],
      stepIds: ["step-b1"],
      activeSessions: 1,
    });
    const db = fakeDb.asDb();
    const provisioner = new DomainProvisioner(db, new PraxisDomainStore(db, "secret"));

    const result = await provisioner.deprovision("domain-a");

    expect(result).toEqual({
      domainId: "domain-a",
      schemaName: "ledger_domain_a",
      readerRole: "ontopraxis_reader_domain_a",
      droppedSchemas: ["ledger_domain_a"],
      droppedRoles: ["ontopraxis_reader_domain_a"],
    });
    expect(fakeDb.heldLocks.size).toBe(0);

    // Target domain is completely gone.
    expect(fakeDb.schemas.has("ledger_domain_a")).toBe(false);
    expect(fakeDb.roles.has("ontopraxis_reader_domain_a")).toBe(false);
    expect(fakeDb.praxisDomains.has("domain-a")).toBe(false);
    expect(fakeDb.ledgerDomains.has("domain-a")).toBe(false);
    expect(fakeDb.schemaMigrations.filter((r) => r.schema_name === "ledger_domain_a")).toHaveLength(0);
    expect(fakeDb.runIndex.filter((r) => r.domain_id === "domain-a")).toHaveLength(0);
    expect(fakeDb.stepIndex.filter((r) => r.domain_id === "domain-a")).toHaveLength(0);

    // Sibling domain is completely untouched.
    expect(fakeDb.schemas.has("ledger_domain_b")).toBe(true);
    expect(fakeDb.roles.get("ontopraxis_reader_domain_b")).toMatchObject({
      canLogin: true,
      hasDbPrivilege: true,
      activeSessions: 1,
    });
    expect(fakeDb.praxisDomains.get("domain-b")?.status).toBe("active");
    expect(fakeDb.ledgerDomains.get("domain-b")).toBe("ledger_domain_b");
    expect(fakeDb.schemaMigrations.filter((r) => r.schema_name === "ledger_domain_b")).toHaveLength(2);
    expect(fakeDb.runIndex.filter((r) => r.domain_id === "domain-b")).toHaveLength(1);
    expect(fakeDb.stepIndex.filter((r) => r.domain_id === "domain-b")).toHaveLength(1);
  });

  it("is idempotent for already-deleted and never-provisioned domains", async () => {
    const fakeDb = new FakePgDatabase();
    fakeDb.seedDomain({
      domainId: "domain-keep",
      schemaName: "ledger_domain_keep",
      readerRole: "ontopraxis_reader_domain_keep",
      runIds: ["run-k1"],
    });
    fakeDb.seedDomain({
      domainId: "domain-gone",
      schemaName: "ledger_domain_gone",
      readerRole: "ontopraxis_reader_domain_gone",
    });
    const db = fakeDb.asDb();
    const provisioner = new DomainProvisioner(db, new PraxisDomainStore(db, "secret"));

    await provisioner.deprovision("domain-gone");
    // Second deletion of the same domain succeeds cleanly.
    await expect(provisioner.deprovision("domain-gone")).resolves.toMatchObject({
      domainId: "domain-gone",
      schemaName: "ledger_domain_gone",
      droppedRoles: [],
    });
    // Deletion of a domain that was never provisioned succeeds cleanly.
    await expect(provisioner.deprovision("never-existed")).resolves.toMatchObject({
      domainId: "never-existed",
      schemaName: "ledger_never_existed",
      droppedRoles: [],
    });

    expect(fakeDb.schemas.has("ledger_domain_keep")).toBe(true);
    expect(fakeDb.roles.has("ontopraxis_reader_domain_keep")).toBe(true);
    expect(fakeDb.praxisDomains.has("domain-keep")).toBe(true);
  });

  it("never touches another domain's schema or role on normalized-name collisions or shared roles", async () => {
    const fakeDb = new FakePgDatabase();
    // "alpha_1" normalizes to ledger_alpha_1 and ontopraxis_reader_alpha_1, the exact same
    // derived names as an unprovisioned "alpha-1".
    fakeDb.seedDomain({
      domainId: "alpha_1",
      schemaName: "ledger_alpha_1",
      readerRole: "ontopraxis_reader_alpha_1",
      runIds: ["run-alpha"],
    });
    // "shared-a" and "shared-b" share a legacy reader role across schemas.
    fakeDb.seedDomain({
      domainId: "shared-a",
      schemaName: "ledger_shared_a",
      readerRole: "ontopraxis_reader",
      sharedWithSchema: "ledger_shared_b",
      activeSessions: 1,
    });
    fakeDb.seedDomain({
      domainId: "shared-b",
      schemaName: "ledger_shared_b",
      omitPraxisRow: true,
      readerRole: "ontopraxis_reader",
    });
    const db = fakeDb.asDb();
    const provisioner = new DomainProvisioner(db, new PraxisDomainStore(db, "secret"));

    // Deleting unprovisioned "alpha-1" must NOT drop alpha_1's schema, migrations, or role.
    const collisionResult = await provisioner.deprovision("alpha-1");
    expect(collisionResult.droppedSchemas).toEqual([]);
    expect(collisionResult.droppedRoles).toEqual([]);
    expect(fakeDb.schemas.has("ledger_alpha_1")).toBe(true);
    expect(fakeDb.roles.has("ontopraxis_reader_alpha_1")).toBe(true);
    expect(fakeDb.schemaMigrations.filter((r) => r.schema_name === "ledger_alpha_1")).toHaveLength(2);

    // Deleting "shared-a" drops shared-a's schema & control rows but leaves the shared role intact.
    const sharedResult = await provisioner.deprovision("shared-a");
    expect(sharedResult.droppedSchemas).toEqual(["ledger_shared_a"]);
    expect(sharedResult.droppedRoles).toEqual([]);
    expect(fakeDb.schemas.has("ledger_shared_a")).toBe(false);
    expect(fakeDb.schemas.has("ledger_shared_b")).toBe(true);
    expect(fakeDb.praxisDomains.has("shared-a")).toBe(false);
    expect(fakeDb.roles.get("ontopraxis_reader")).toMatchObject({
      canLogin: true,
      hasDbPrivilege: true,
      activeSessions: 1,
    });
    expect(fakeDb.roles.get("ontopraxis_reader")?.schemaPrivileges.has("ledger_shared_b")).toBe(true);
  });

  it("recovers cleanly on retry when interrupted at schema drop, role drop, or control-row deletion", async () => {
    const failureStages: Array<{ label: string; pattern: RegExp }> = [
      { label: "during DROP SCHEMA", pattern: /^DROP SCHEMA IF EXISTS/ },
      { label: "during DROP ROLE", pattern: /^DROP ROLE IF EXISTS/ },
      { label: "during control table transaction", pattern: /^DELETE FROM control\.praxis_domain/ },
    ];

    for (const stage of failureStages) {
      const fakeDb = new FakePgDatabase();
      // Use a custom reader role name that cannot be derived from domainId: control.praxis_domain
      // must remain intact until the role is actually dropped, otherwise retry would leak it.
      fakeDb.seedDomain({
        domainId: "retry-domain",
        schemaName: "ledger_retry_domain",
        readerRole: "custom_reader_non_derivable",
        runIds: ["run-r1"],
        stepIds: ["step-r1"],
      });
      fakeDb.failNext(stage.pattern, new Error(`transient failure ${stage.label}`));

      const db = fakeDb.asDb();
      const provisioner = new DomainProvisioner(db, new PraxisDomainStore(db, "secret"));

      await expect(provisioner.deprovision("retry-domain")).rejects.toThrow(stage.label);
      expect(fakeDb.heldLocks.size).toBe(0);
      // After any partial failure, control.praxis_domain stays disabled (never active) and keeps
      // its metadata so a subsequent retry finishes the cleanup.
      expect(fakeDb.praxisDomains.get("retry-domain")).toMatchObject({
        status: "disabled",
        reader_role: "custom_reader_non_derivable",
      });

      // Retry completes the physical removal with zero leftovers.
      const retryResult = await provisioner.deprovision("retry-domain");
      expect(retryResult.domainId).toBe("retry-domain");
      expect(fakeDb.schemas.has("ledger_retry_domain")).toBe(false);
      expect(fakeDb.roles.has("custom_reader_non_derivable")).toBe(false);
      expect(fakeDb.praxisDomains.has("retry-domain")).toBe(false);
      expect(fakeDb.ledgerDomains.has("retry-domain")).toBe(false);
      expect(fakeDb.schemaMigrations).toHaveLength(0);
      expect(fakeDb.runIndex).toHaveLength(0);
      expect(fakeDb.stepIndex).toHaveLength(0);
    }
  });

  it("proceeds when the database user lacks pg_signal_backend privilege to terminate sessions", async () => {
    const fakeDb = new FakePgDatabase();
    fakeDb.canTerminateBackends = false;
    fakeDb.seedDomain({
      domainId: "no-signal-domain",
      schemaName: "ledger_no_signal_domain",
      readerRole: "ontopraxis_reader_no_signal_domain",
    });
    const db = fakeDb.asDb();
    const provisioner = new DomainProvisioner(db, new PraxisDomainStore(db, "secret"));

    await expect(provisioner.deprovision("no-signal-domain")).resolves.toMatchObject({
      droppedSchemas: ["ledger_no_signal_domain"],
      droppedRoles: ["ontopraxis_reader_no_signal_domain"],
    });
    expect(fakeDb.schemas.has("ledger_no_signal_domain")).toBe(false);
    expect(fakeDb.roles.has("ontopraxis_reader_no_signal_domain")).toBe(false);
  });
});

describe("DELETE /internal/domains/:domainId", () => {
  it("stops the runtime, evicts registry caches, returns deleted status, and surfaces failures as 500", async () => {
    const fakeDb = new FakePgDatabase();
    fakeDb.seedDomain({
      domainId: "http-domain",
      schemaName: "ledger_http_domain",
      readerRole: "ontopraxis_reader_http_domain",
      runIds: ["run-http-1"],
      stepIds: ["step-http-1"],
    });
    const db = fakeDb.asDb();
    const store = new PraxisDomainStore(db, "0123456789abcdef");
    const provisioner = new DomainProvisioner(db, store);
    const registry = new DomainRegistry(db);
    // Populate registry caches before deletion to confirm eviction.
    await registry.schemaForDomain("http-domain");
    const evictSpy = vi.spyOn(registry, "evict");

    const domains = new PraxisDomains(
      { registry } as unknown as Ledger,
      loadConfig({ DATABASE_URL: "postgresql://unused" }),
      {
        store,
        initial: [
          {
            domainId: "http-domain",
            singleSubject: null,
            readerRole: "ontopraxis_reader_http_domain",
            readerPassword: "pw",
          },
        ],
      },
    );
    const app = express();
    app.use(express.json());
    app.use(
      "/internal/domains",
      createDomainAdminRouter({
        adminToken: "secret-admin",
        store,
        provisioner,
        domains,
      }),
    );

    const server = app.listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("server did not listen");
    const base = `http://127.0.0.1:${address.port}`;

    try {
      const unauthorized = await fetch(`${base}/internal/domains/http-domain`, {
        method: "DELETE",
      });
      expect(unauthorized.status).toBe(401);

      // Simulate a transient failure first: must return 500 so caller retry loops keep retrying.
      fakeDb.failNext(/^DROP SCHEMA IF EXISTS/, new Error("lock timeout"));
      const failed = await fetch(`${base}/internal/domains/http-domain`, {
        method: "DELETE",
        headers: { "x-ontopraxis-admin-token": "secret-admin" },
      });
      expect(failed.status).toBe(500);
      expect(domains.domainIds).not.toContain("http-domain");
      expect(evictSpy).toHaveBeenCalledWith("http-domain");

      // Retry succeeds and physically removes all resources.
      const deleted = await fetch(`${base}/internal/domains/http-domain`, {
        method: "DELETE",
        headers: { "x-ontopraxis-admin-token": "secret-admin" },
      });
      expect(deleted.status).toBe(200);
      const body = await deleted.json();
      expect(body).toEqual({
        domainId: "http-domain",
        status: "deleted",
        schemaName: "ledger_http_domain",
        readerRole: "ontopraxis_reader_http_domain",
      });
      expect(body).not.toHaveProperty("schemaPreserved");

      // Repeat delete is idempotent and returns 200.
      const repeated = await fetch(`${base}/internal/domains/http-domain`, {
        method: "DELETE",
        headers: { "x-ontopraxis-admin-token": "secret-admin" },
      });
      expect(repeated.status).toBe(200);
      await expect(repeated.json()).resolves.toMatchObject({
        domainId: "http-domain",
        status: "deleted",
      });
    } finally {
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
      if (server instanceof http.Server) server.closeAllConnections?.();
    }
  });
});
