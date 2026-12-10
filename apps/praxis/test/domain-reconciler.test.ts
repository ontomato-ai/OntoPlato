import http from "node:http";
import { readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { loadConfig } from "../src/config.js";
import type { Db } from "../src/db.js";
import { DomainProvisioner, PRAXIS_READER_VIEWS } from "../src/domain-provisioner.js";
import {
  StartupDomainReconciler,
  type DomainReconcilerLogger,
} from "../src/domain-reconciler.js";
import { PraxisDomainStore, type PraxisDomainStatus } from "../src/domain-store.js";
import { PraxisDomains } from "../src/domains.js";
import type { Ledger } from "../src/ledger.js";
import { DomainRegistry } from "../src/registry.js";
import { createApp } from "../src/server.js";

const SECRET_KEY = "0123456789abcdef0123456789abcdef";
const ADMIN_TOKEN = "praxis-reconcile-admin-token";

interface FakePraxisDomainRow {
  domain_id: string;
  schema_name: string;
  status: PraxisDomainStatus;
  reader_role: string | null;
  config_ciphertext: string;
  revision: number;
  last_error: string | null;
}

interface FakeRoleState {
  name: string;
  password: string;
  hasConnect: boolean;
  schemaUsage: Set<string>;
  grantedViews: Map<string, Set<string>>;
}

/**
 * In-memory PostgreSQL state machine implementing the queries used by PraxisDomainStore and
 * DomainProvisioner.provision so startup reconciliation can exercise real provisioning,
 * ledger migration execution, and idempotency without a live database server.
 */
class FakeProvisioningPgDatabase {
  readonly databaseName = "ontoplato";
  readonly schemas = new Set<string>(["public", "control"]);
  readonly roles = new Map<string, FakeRoleState>();
  readonly praxisDomains = new Map<string, FakePraxisDomainRow>();
  readonly ledgerDomains = new Map<string, string>();
  readonly schemaMigrations: Array<{ schema_name: string; name: string }> = [];
  readonly executedMigrationSql: Array<{ schema: string; sql: string }> = [];
  private failRules: Array<{ pattern: RegExp; error: Error }> = [];

  failNext(pattern: RegExp, error: Error): void {
    this.failRules.push({ pattern, error });
  }

  asDb(): Db {
    const query = (sql: string, params: unknown[] = []) =>
      this.execute(sql, params, { searchPath: "public" });
    return {
      query,
      connect: async () => {
        const state = { searchPath: "public" };
        return {
          query: (sql: string, params: unknown[] = []) =>
            this.execute(sql, params, state),
          release: () => undefined,
        };
      },
    } as unknown as Db;
  }

  private async execute(
    rawSql: string,
    params: unknown[],
    state: { searchPath: string },
  ): Promise<{ rows: unknown[]; rowCount: number }> {
    const sql = rawSql.trim();
    const failIndex = this.failRules.findIndex((rule) => rule.pattern.test(sql));
    if (failIndex >= 0) {
      const [rule] = this.failRules.splice(failIndex, 1);
      throw rule!.error;
    }

    if (sql === "BEGIN" || sql === "COMMIT" || sql === "ROLLBACK") {
      return { rows: [], rowCount: 0 };
    }
    if (
      sql.startsWith("SELECT pg_advisory_lock") ||
      sql.startsWith("SELECT pg_advisory_unlock")
    ) {
      return { rows: [], rowCount: 1 };
    }
    if (sql === "SELECT current_database() AS name") {
      return { rows: [{ name: this.databaseName }], rowCount: 1 };
    }

    if (sql.includes("FROM control.praxis_domain")) {
      if (sql.includes("WHERE status = 'active'")) {
        const rows = [...this.praxisDomains.values()]
          .filter((row) => row.status === "active")
          .sort((a, b) => a.domain_id.localeCompare(b.domain_id))
          .map((row) => ({ ...row }));
        return { rows, rowCount: rows.length };
      }
      if (sql.includes("WHERE domain_id = $1")) {
        const row = this.praxisDomains.get(String(params[0]));
        return { rows: row ? [{ ...row }] : [], rowCount: row ? 1 : 0 };
      }
      const rows = [...this.praxisDomains.values()]
        .sort((a, b) => a.domain_id.localeCompare(b.domain_id))
        .map((row) => ({ ...row }));
      return { rows, rowCount: rows.length };
    }

    if (sql.startsWith("INSERT INTO control.praxis_domain")) {
      const [domainId, schemaName, readerRole, ciphertext] = params as [
        string,
        string,
        string | null,
        string,
      ];
      const existing = this.praxisDomains.get(domainId);
      this.praxisDomains.set(domainId, {
        domain_id: domainId,
        schema_name: schemaName,
        status: "provisioning",
        reader_role: readerRole,
        config_ciphertext: ciphertext,
        revision: existing ? existing.revision + 1 : 1,
        last_error: null,
      });
      return { rows: [], rowCount: 1 };
    }

    if (sql.startsWith("UPDATE control.praxis_domain") && sql.includes("SET status = 'active'")) {
      const domainId = String(params[0]);
      const row = this.praxisDomains.get(domainId);
      if (!row) return { rows: [], rowCount: 0 };
      row.status = "active";
      row.revision += 1;
      row.last_error = null;
      return { rows: [{ ...row }], rowCount: 1 };
    }

    if (sql.startsWith("UPDATE control.praxis_domain") && sql.includes("SET status = 'failed'")) {
      const domainId = String(params[0]);
      const error = String(params[1]);
      const row = this.praxisDomains.get(domainId);
      if (!row) return { rows: [], rowCount: 0 };
      row.status = "failed";
      row.revision += 1;
      row.last_error = error;
      return { rows: [], rowCount: 1 };
    }

    const createSchemaMatch = sql.match(/^CREATE SCHEMA IF NOT EXISTS "([^"]+)"$/);
    if (createSchemaMatch) {
      this.schemas.add(createSchemaMatch[1]!);
      return { rows: [], rowCount: 0 };
    }

    const searchPathMatch = sql.match(/^SET search_path TO "([^"]+)"$/);
    if (searchPathMatch) {
      state.searchPath = searchPathMatch[1]!;
      return { rows: [], rowCount: 0 };
    }

    if (sql.startsWith("SELECT 1 FROM control.schema_migration")) {
      const [schemaName, name] = params as [string, string];
      const found = this.schemaMigrations.some(
        (m) => m.schema_name === schemaName && m.name === name,
      );
      return { rows: found ? [{ "?column?": 1 }] : [], rowCount: found ? 1 : 0 };
    }

    if (sql.startsWith("INSERT INTO control.schema_migration")) {
      const [schemaName, name] = params as [string, string];
      this.schemaMigrations.push({ schema_name: schemaName, name });
      return { rows: [], rowCount: 1 };
    }

    if (sql.startsWith("SELECT 1 FROM pg_roles WHERE rolname = $1")) {
      const roleName = String(params[0]);
      const exists = this.roles.has(roleName);
      return { rows: exists ? [{ "?column?": 1 }] : [], rowCount: exists ? 1 : 0 };
    }

    if (sql.startsWith("SELECT format('CREATE ROLE")) {
      const [roleName, password] = params as [string, string];
      return {
        rows: [{ sql: `CREATE ROLE "${roleName}" LOGIN PASSWORD '${password}'` }],
        rowCount: 1,
      };
    }

    if (sql.startsWith("SELECT format('ALTER ROLE")) {
      const [roleName, password] = params as [string, string];
      return {
        rows: [{ sql: `ALTER ROLE "${roleName}" WITH LOGIN PASSWORD '${password}'` }],
        rowCount: 1,
      };
    }

    const createRoleMatch = sql.match(/^CREATE ROLE "([^"]+)" LOGIN PASSWORD '([^']*)'$/);
    if (createRoleMatch) {
      this.roles.set(createRoleMatch[1]!, {
        name: createRoleMatch[1]!,
        password: createRoleMatch[2]!,
        hasConnect: false,
        schemaUsage: new Set(),
        grantedViews: new Map(),
      });
      return { rows: [], rowCount: 0 };
    }

    const alterRoleMatch = sql.match(/^ALTER ROLE "([^"]+)" WITH LOGIN PASSWORD '([^']*)'$/);
    if (alterRoleMatch) {
      const role = this.roles.get(alterRoleMatch[1]!);
      if (role) role.password = alterRoleMatch[2]!;
      return { rows: [], rowCount: 0 };
    }

    const grantConnectMatch = sql.match(/^GRANT CONNECT ON DATABASE "[^"]+" TO "([^"]+)"$/);
    if (grantConnectMatch) {
      const role = this.roles.get(grantConnectMatch[1]!);
      if (role) role.hasConnect = true;
      return { rows: [], rowCount: 0 };
    }

    const grantUsageMatch = sql.match(/^GRANT USAGE ON SCHEMA "([^"]+)" TO "([^"]+)"$/);
    if (grantUsageMatch) {
      const role = this.roles.get(grantUsageMatch[2]!);
      if (role) role.schemaUsage.add(grantUsageMatch[1]!);
      return { rows: [], rowCount: 0 };
    }

    const revokeAllMatch = sql.match(/^REVOKE ALL ON ALL TABLES IN SCHEMA "([^"]+)" FROM "([^"]+)"$/);
    if (revokeAllMatch) {
      const role = this.roles.get(revokeAllMatch[2]!);
      if (role) role.grantedViews.delete(revokeAllMatch[1]!);
      return { rows: [], rowCount: 0 };
    }

    const grantSelectMatch = sql.match(/^GRANT SELECT ON "([^"]+)"\."([^"]+)" TO "([^"]+)"$/);
    if (grantSelectMatch) {
      const [, schemaName, viewName, roleName] = grantSelectMatch;
      const role = this.roles.get(roleName!);
      if (role) {
        const views = role.grantedViews.get(schemaName!) ?? new Set<string>();
        views.add(viewName!);
        role.grantedViews.set(schemaName!, views);
      }
      return { rows: [], rowCount: 0 };
    }

    if (sql.startsWith("INSERT INTO control.ledger_domain")) {
      const [domainId, schemaName] = params as [string, string];
      this.ledgerDomains.set(domainId, schemaName);
      return { rows: [], rowCount: 1 };
    }

    if (sql.startsWith("SELECT schema_name FROM control.ledger_domain WHERE domain_id = $1")) {
      const schemaName = this.ledgerDomains.get(String(params[0]));
      return {
        rows: schemaName ? [{ schema_name: schemaName }] : [],
        rowCount: schemaName ? 1 : 0,
      };
    }

    // Ledger migration DDL statements executed inside applyLedgerMigrations.
    this.executedMigrationSql.push({ schema: state.searchPath, sql });
    return { rows: [], rowCount: 0 };
  }
}

const openServers: http.Server[] = [];

afterEach(async () => {
  await Promise.all(
    openServers.splice(0).map(
      (server) =>
        new Promise<void>((resolve, reject) => {
          server.close((error) => (error ? reject(error) : resolve()));
          server.closeAllConnections?.();
        }),
    ),
  );
});

async function startHttpServer(
  handler: http.RequestListener,
): Promise<{ server: http.Server; baseUrl: string }> {
  const server = http.createServer(handler);
  openServers.push(server);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") {
    throw new Error("Mock server did not bind to a TCP port");
  }
  return { server, baseUrl: `http://127.0.0.1:${address.port}` };
}

function createCapturingLogger(): {
  logger: DomainReconcilerLogger;
  infos: string[];
  warns: string[];
} {
  const infos: string[] = [];
  const warns: string[] = [];
  return {
    infos,
    warns,
    logger: {
      info: (message) => infos.push(message),
      warn: (message) => warns.push(message),
    },
  };
}

async function expectedLedgerMigrationFiles(): Promise<string[]> {
  const dir = fileURLToPath(new URL("../migrations/ledger", import.meta.url));
  return (await readdir(dir)).filter((name) => name.endsWith(".sql")).sort();
}

describe("StartupDomainReconciler", () => {
  it("provisions all existing platform domains when the Praxis ledger is empty and is idempotent on restart", async () => {
    const fakeDb = new FakeProvisioningPgDatabase();
    const db = fakeDb.asDb();
    const store = new PraxisDomainStore(db, SECRET_KEY);
    const provisioner = new DomainProvisioner(db, store);
    const registry = new DomainRegistry(db);
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOPRAXIS_ADMIN_TOKEN: ADMIN_TOKEN,
      ONTOPRAXIS_SECRET_KEY: SECRET_KEY,
    });
    const domains = new PraxisDomains({ registry } as unknown as Ledger, config, { store });
    await domains.initialize(null);
    expect(domains.domainIds).toEqual([]);

    const seenTokens: Array<string | undefined> = [];
    const { baseUrl } = await startHttpServer((req, res) => {
      if (req.method === "GET" && req.url === "/internal/domains/ids") {
        seenTokens.push(req.headers["x-ontopraxis-admin-token"] as string | undefined);
        if (req.headers["x-ontopraxis-admin-token"] !== ADMIN_TOKEN) {
          res.writeHead(403, { "content-type": "application/json" });
          res.end(JSON.stringify({ error: "forbidden" }));
          return;
        }
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify(["domain-alpha", "domain-beta"]));
        return;
      }
      res.writeHead(404);
      res.end();
    });

    const provisionSpy = vi.spyOn(provisioner, "provision");
    const firstLogs = createCapturingLogger();
    const firstReconciler = new StartupDomainReconciler({
      dataQueryBaseUrl: baseUrl,
      adminToken: ADMIN_TOKEN,
      secretKey: SECRET_KEY,
      store,
      provisioner,
      domains,
      logger: firstLogs.logger,
      initialRetryDelayMs: 10,
      maxRetryDelayMs: 50,
    });

    firstReconciler.start();
    await firstReconciler.whenDone();

    // Verified authentication header and single provisioning path.
    expect(seenTokens).toEqual([ADMIN_TOKEN]);
    expect(provisionSpy).toHaveBeenCalledTimes(2);
    expect(provisionSpy).toHaveBeenNthCalledWith(1, "domain-alpha", {});
    expect(provisionSpy).toHaveBeenNthCalledWith(2, "domain-beta", {});

    // Both domains have schemas, ledger migrations, reader roles + 13 views, and active records.
    const migrationFiles = await expectedLedgerMigrationFiles();
    expect(migrationFiles.length).toBeGreaterThan(0);
    for (const [domainId, schemaName, readerRole] of [
      ["domain-alpha", "ledger_domain_alpha", "ontopraxis_reader_domain_alpha"],
      ["domain-beta", "ledger_domain_beta", "ontopraxis_reader_domain_beta"],
    ] as const) {
      expect(fakeDb.schemas.has(schemaName)).toBe(true);
      expect(fakeDb.ledgerDomains.get(domainId)).toBe(schemaName);
      expect(fakeDb.praxisDomains.get(domainId)?.status).toBe("active");
      const applied = fakeDb.schemaMigrations
        .filter((entry) => entry.schema_name === schemaName)
        .map((entry) => entry.name)
        .sort();
      expect(applied).toEqual(migrationFiles);
      const role = fakeDb.roles.get(readerRole);
      expect(role?.hasConnect).toBe(true);
      expect(role?.schemaUsage.has(schemaName)).toBe(true);
      expect([...(role?.grantedViews.get(schemaName) ?? [])].sort()).toEqual(
        [...PRAXIS_READER_VIEWS].sort(),
      );
    }

    // Both domains are loaded and resolvable in PraxisDomains.
    expect([...domains.domainIds].sort()).toEqual(["domain-alpha", "domain-beta"]);
    await expect(domains.resolve("domain-alpha")).resolves.toMatchObject({
      domainId: "domain-alpha",
    });
    await expect(domains.resolve("domain-beta")).resolves.toMatchObject({
      domainId: "domain-beta",
    });

    // Emits one info log per newly provisioned domain containing its domainId.
    expect(firstLogs.infos).toHaveLength(2);
    expect(firstLogs.infos[0]).toContain("domain-alpha");
    expect(firstLogs.infos[1]).toContain("domain-beta");
    expect(firstLogs.warns).toEqual([]);

    // Snapshot state before simulating a second Praxis startup / re-run.
    const alphaRevisionBefore = fakeDb.praxisDomains.get("domain-alpha")?.revision;
    const betaRevisionBefore = fakeDb.praxisDomains.get("domain-beta")?.revision;
    const migrationCountBefore = fakeDb.schemaMigrations.length;
    provisionSpy.mockClear();

    const restartedDomains = new PraxisDomains(
      { registry: new DomainRegistry(db) } as unknown as Ledger,
      config,
      { store },
    );
    await restartedDomains.initialize(null);
    const secondLogs = createCapturingLogger();
    const secondReconciler = new StartupDomainReconciler({
      dataQueryBaseUrl: baseUrl,
      adminToken: ADMIN_TOKEN,
      secretKey: SECRET_KEY,
      store,
      provisioner,
      domains: restartedDomains,
      logger: secondLogs.logger,
      initialRetryDelayMs: 10,
      maxRetryDelayMs: 50,
    });

    secondReconciler.start();
    await secondReconciler.whenDone();

    // Idempotent: existing active domains are not re-provisioned on restart.
    expect(provisionSpy).not.toHaveBeenCalled();
    expect(fakeDb.praxisDomains.get("domain-alpha")?.revision).toBe(alphaRevisionBefore);
    expect(fakeDb.praxisDomains.get("domain-beta")?.revision).toBe(betaRevisionBefore);
    expect(fakeDb.schemaMigrations).toHaveLength(migrationCountBefore);
    expect(secondLogs.infos).toEqual([]);
    expect([...restartedDomains.domainIds].sort()).toEqual(["domain-alpha", "domain-beta"]);
  });

  it("does not fail or block Praxis readiness while data-engine is starting and retries with backoff", async () => {
    const fakeDb = new FakeProvisioningPgDatabase();
    const db = fakeDb.asDb();
    const store = new PraxisDomainStore(db, SECRET_KEY);
    const provisioner = new DomainProvisioner(db, store);
    const registry = new DomainRegistry(db);
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOPRAXIS_ADMIN_TOKEN: ADMIN_TOKEN,
      ONTOPRAXIS_SECRET_KEY: SECRET_KEY,
    });
    const domains = new PraxisDomains({ registry } as unknown as Ledger, config, { store });
    await domains.initialize(null);

    let attempts = 0;
    let releaseDataEngine!: () => void;
    const dataEngineReady = new Promise<void>((resolve) => {
      releaseDataEngine = resolve;
    });
    let firstFailureObserved!: () => void;
    const sawFirstFailure = new Promise<void>((resolve) => {
      firstFailureObserved = resolve;
    });

    const { baseUrl: dataEngineUrl } = await startHttpServer((req, res) => {
      if (req.url === "/internal/domains/ids") {
        attempts += 1;
        if (attempts <= 2) {
          if (attempts === 1) firstFailureObserved();
          res.writeHead(503, { "content-type": "application/json" });
          res.end(JSON.stringify({ error: "starting" }));
          return;
        }
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify(["domain-1", "domain-2"]));
        return;
      }
      res.writeHead(404);
      res.end();
    });

    // Gate attempt 3 until after we assert /health is already serving 200.
    const gatedFetch: typeof fetch = async (input, init) => {
      if (attempts >= 2) {
        await dataEngineReady;
      }
      return fetch(input, init);
    };

    const app = createApp({ registry } as unknown as Ledger, domains, {
      requireCredential: false,
      backgroundSecret: SECRET_KEY,
      adminToken: ADMIN_TOKEN,
    });
    const praxisServer = app.listen(0, "127.0.0.1");
    openServers.push(praxisServer);
    await new Promise<void>((resolve) => praxisServer.once("listening", resolve));
    const praxisAddress = praxisServer.address();
    if (!praxisAddress || typeof praxisAddress === "string") {
      throw new Error("Praxis test server did not listen");
    }
    const praxisUrl = `http://127.0.0.1:${praxisAddress.port}`;

    const logs = createCapturingLogger();
    const reconciler = new StartupDomainReconciler({
      dataQueryBaseUrl: dataEngineUrl,
      adminToken: ADMIN_TOKEN,
      secretKey: SECRET_KEY,
      store,
      provisioner,
      domains,
      fetchImpl: gatedFetch,
      logger: logs.logger,
      initialRetryDelayMs: 10,
      maxRetryDelayMs: 30,
    });

    reconciler.start();
    await sawFirstFailure;

    // Praxis /health is immediately ready even while data-engine is still returning 503.
    const healthDuringOutage = await fetch(`${praxisUrl}/health`);
    expect(healthDuringOutage.status).toBe(200);
    await expect(healthDuringOutage.json()).resolves.toMatchObject({ ok: true });

    releaseDataEngine();
    await reconciler.whenDone();

    expect(attempts).toBe(3);
    expect(logs.warns.length).toBeGreaterThanOrEqual(2);
    expect(logs.infos).toHaveLength(2);
    expect(logs.infos[0]).toContain("domain-1");
    expect(logs.infos[1]).toContain("domain-2");

    const healthAfterReconcile = await fetch(`${praxisUrl}/health`);
    expect(healthAfterReconcile.status).toBe(200);
    const healthBody = (await healthAfterReconcile.json()) as {
      ok: boolean;
      domains: string[];
    };
    expect(healthBody.ok).toBe(true);
    expect([...healthBody.domains].sort()).toEqual(["domain-1", "domain-2"]);
  });

  it("retries failed domains without re-provisioning already active domains and skips disabled domains", async () => {
    const fakeDb = new FakeProvisioningPgDatabase();
    const db = fakeDb.asDb();
    const store = new PraxisDomainStore(db, SECRET_KEY);
    const provisioner = new DomainProvisioner(db, store);
    const registry = new DomainRegistry(db);
    const config = loadConfig({
      DATABASE_URL: "postgresql://unused",
      ONTOPRAXIS_ADMIN_TOKEN: ADMIN_TOKEN,
      ONTOPRAXIS_SECRET_KEY: SECRET_KEY,
    });
    const domains = new PraxisDomains({ registry } as unknown as Ledger, config, { store });

    // Seed a disabled domain that should not be resurrected.
    fakeDb.praxisDomains.set("domain-disabled", {
      domain_id: "domain-disabled",
      schema_name: "ledger_domain_disabled",
      status: "disabled",
      reader_role: "ontopraxis_reader_domain_disabled",
      config_ciphertext: "unused",
      revision: 3,
      last_error: null,
    });

    // Fail schema creation once for domain-second so the first pass partially fails.
    fakeDb.failNext(
      /^CREATE SCHEMA IF NOT EXISTS "ledger_domain_second"$/,
      new Error("temporary lock timeout"),
    );

    const { baseUrl } = await startHttpServer((req, res) => {
      if (req.url === "/internal/domains/ids") {
        res.writeHead(200, { "content-type": "application/json" });
        res.end(JSON.stringify(["domain-first", "domain-second", "domain-disabled"]));
        return;
      }
      res.writeHead(404);
      res.end();
    });

    const provisionSpy = vi.spyOn(provisioner, "provision");
    const logs = createCapturingLogger();
    const reconciler = new StartupDomainReconciler({
      dataQueryBaseUrl: baseUrl,
      adminToken: ADMIN_TOKEN,
      secretKey: SECRET_KEY,
      store,
      provisioner,
      domains,
      logger: logs.logger,
      initialRetryDelayMs: 10,
      maxRetryDelayMs: 30,
    });

    reconciler.start();
    await reconciler.whenDone();

    // Pass 1: domain-first succeeded, domain-second failed (marked failed), domain-disabled skipped.
    // Pass 2: domain-first skipped (already active), domain-second retried and succeeded.
    expect(provisionSpy.mock.calls.map(([domainId]) => domainId)).toEqual([
      "domain-first",
      "domain-second",
      "domain-second",
    ]);
    expect(fakeDb.praxisDomains.get("domain-first")?.status).toBe("active");
    expect(fakeDb.praxisDomains.get("domain-second")?.status).toBe("active");
    expect(fakeDb.praxisDomains.get("domain-disabled")?.status).toBe("disabled");
    expect(logs.infos).toHaveLength(2);
    expect(logs.infos[0]).toContain("domain-first");
    expect(logs.infos[1]).toContain("domain-second");
    expect(logs.warns.some((message) => message.includes("domain-second"))).toBe(true);
  });

  it("stops cleanly while waiting to retry and skips when required configuration is missing", async () => {
    const store = { list: vi.fn(async () => []) };
    const provisioner = { provision: vi.fn() };
    const domains = { refresh: vi.fn(async () => undefined) };

    const disabledReconciler = new StartupDomainReconciler({
      dataQueryBaseUrl: undefined,
      adminToken: ADMIN_TOKEN,
      secretKey: SECRET_KEY,
      store,
      provisioner,
      domains,
    });
    expect(disabledReconciler.enabled).toBe(false);
    disabledReconciler.start();
    await disabledReconciler.whenDone();
    expect(store.list).not.toHaveBeenCalled();

    let warnLogged!: () => void;
    const sawWarn = new Promise<void>((resolve) => {
      warnLogged = resolve;
    });
    const logs = createCapturingLogger();
    const reconciler = new StartupDomainReconciler({
      dataQueryBaseUrl: "http://127.0.0.1:1",
      adminToken: ADMIN_TOKEN,
      secretKey: SECRET_KEY,
      store,
      provisioner,
      domains,
      fetchImpl: async () => {
        throw new Error("ECONNREFUSED");
      },
      logger: {
        info: (message) => logs.logger.info(message),
        warn: (message) => {
          logs.logger.warn(message);
          warnLogged();
        },
      },
      initialRetryDelayMs: 60_000,
      maxRetryDelayMs: 60_000,
    });

    reconciler.start();
    await sawWarn;
    reconciler.stop();
    await reconciler.whenDone();

    expect(provisioner.provision).not.toHaveBeenCalled();
    expect(logs.warns.some((message) => message.includes("ECONNREFUSED"))).toBe(true);
  });
});
