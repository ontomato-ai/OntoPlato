import { afterAll, expect, it, vi } from "vitest";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import pg from "pg";
import { randomUUID } from "node:crypto";

const state = vi.hoisted(() => ({ pool: null as pg.Pool | null, schema: "", skillsRoot: "" }));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => state.pool!,
  getSchemaName: () => state.schema,
  qualifiedTable: (name: string) => `"${state.schema}"."${name}"`,
}));
vi.mock("../../../content/layout", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../content/layout")>();
  return { ...actual, domainSkillsRoot: () => state.skillsRoot };
});
vi.mock("../../../logging/logger", () => ({ createLogger: () => ({ error: vi.fn(), info: vi.fn(), warn: vi.fn(), debug: vi.fn() }) }));

import { configureI18n } from "../../../i18n/index";
import { appTextEn } from "../../../i18n/app-text-en";
import { en, enLocaleMeta } from "../../../i18n/locales/en";
import { installWorkbenchProduct } from "../../../product/installed";
import { runPostgresBusinessMigrations } from "../../../infrastructure/postgres-migrations/index";
import { ensurePlatformEventCursorSchema } from "../../../infrastructure/postgres-migrations/20261103-platform-events/schema";
import { platformEventCursor } from "../platform-event-cursor";
import { consumePlatformEvents } from "../platform-event-consumer";
import {
  WORKBENCH_DOMAIN_TABLES,
  WORKBENCH_NON_DOMAIN_TABLES,
  cleanupDeletedDomain,
  deleteWorkbenchDomainDatabase,
  deleteWorkbenchDomainFiles,
} from "../workbench-domain-data";

afterAll(async () => {
  if (state.pool) {
    await state.pool.query(`DROP SCHEMA IF EXISTS "${state.schema}" CASCADE`);
    await state.pool.end();
  }
  if (state.skillsRoot) {
    fs.rmSync(state.skillsRoot, { recursive: true, force: true });
  }
});

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

configureI18n({
  defaultLocale: "en",
  languageSwitchEnabled: false,
  appTextLocale: "en",
  packs: { en: { messages: { ...en, ...appTextEn }, ...enLocaleMeta } },
});
installWorkbenchProduct({
  migrationLockKey: "ontomato:postgres-business-migrations",
  subgraphFence: "ontomato-subgraph",
  analysisMcpServerName: "ontomato-analysis-agents",
  opsMcpServerName: "ontomato-ops-agent",
  logDirEnvName: "ONTOMATO_LOG_DIR",
  logSource: "ontomato",
  appLogSourceType: "ontomato-app",
  logIdPatterns: {
    sessionId: /session[\s_-]*id\s*[=::-]\s*([a-zA-Z0-9_-]+)/i,
    backendNodeId: /backend[\s_-]*node[\s_-]*id\s*[=::-]\s*([a-zA-Z0-9_.:-]+)/i,
  },
  datasetClassPathPatterns: {
    line: /^(\/[^\s,,]+)/,
    tableCell: /^(\/[^\s,,|]+)/,
  },
  diagnosisWorkspaceNames: {
    rawLogs: "raw-logs",
    prompts: "prompts",
    diagnostics: "diagnostics",
    subTurns: "sub-turns",
    upstreamTurns: "upstream-turns",
    queryLogicFile: "query_logic.md",
  },
  serviceHealthNames: { backendGroup: "Backend", backendDefault: "backend" },
  groupColumnHeader: "group",
  primaryDimensionHeaders: {
    exact: ["district name", "district", "name"],
    contains: ["region", "district", "city", "province"],
  },
  userDataKeywords: { data: ["data", "value"], option: ["option"] },
  migrationCopy: {
    recordsMustBeObjects: (field) => `${field} must be an array of objects`,
    summaryTitle: "Comprehensive Summary",
    dimensionValueSeparator: ": ",
    conversionFailed: (message) => `Legacy process records could not be converted: ${message}`,
  },
});

it("persists per-event progress across connections and restarts, including an offline backlog", async () => {
  state.schema = "node_identity_" + randomUUID().replaceAll("-", "");
  const connect = () => new pg.Pool({ connectionString: database });
  state.pool = connect();
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  await ensurePlatformEventCursorSchema(state.pool);
  await state.pool.query(`CREATE TABLE "${state.schema}".resources(user_id text PRIMARY KEY); INSERT INTO "${state.schema}".resources VALUES ('alice'),('bob')`);
  const readEvents = async (after: string) => ({
    events: ["alice", "bob"].map((userId, i) => ({ sequence: String(i + 1), userId, type: "account.deleted" as const, occurredAt: "2026-12-02T00:00:00Z" }))
      .filter((event) => BigInt(event.sequence) > BigInt(after)),
    nextCursor: "2",
    hasMore: false,
  });
  let fail = true;
  const cleanupUsers = async (users: readonly string[]) => {
    if (fail && users[0] === "bob") throw new Error("dependency failure");
    await state.pool!.query(`DELETE FROM "${state.schema}".resources WHERE user_id=$1`, [users[0]]);
  };
  await expect(consumePlatformEvents({
    ...platformEventCursor,
    readEvents,
    cleanupUsers,
    cleanupDomain: async () => {},
  })).rejects.toThrow("dependency failure");
  expect(await platformEventCursor.readCursor()).toBe("1");
  await state.pool.end();
  state.pool = connect();
  fail = false;
  await consumePlatformEvents({
    ...platformEventCursor,
    readEvents,
    cleanupUsers,
    cleanupDomain: async () => {},
  });
  expect(await platformEventCursor.readCursor()).toBe("2");
  expect((await state.pool.query(`SELECT * FROM "${state.schema}".resources`)).rows).toEqual([]);
  await platformEventCursor.saveCursor("0");
  await consumePlatformEvents({
    ...platformEventCursor,
    readEvents,
    cleanupUsers,
    cleanupDomain: async () => {},
  });
  expect(await platformEventCursor.readCursor()).toBe("2");
});

it("classifies every migrated workbench PG table and cleanly removes a deleted domain while preserving other domains and built-in global rows", async () => {
  if (state.pool) {
    await state.pool.query(`DROP SCHEMA IF EXISTS "${state.schema}" CASCADE`);
    await state.pool.end();
  }
  state.schema = "node_domain_cleanup_" + randomUUID().replaceAll("-", "");
  state.skillsRoot = fs.mkdtempSync(path.join(os.tmpdir(), "wb-domain-skills-"));
  state.pool = new pg.Pool({ connectionString: database });
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  const client = await state.pool.connect();
  try {
    await runPostgresBusinessMigrations(client);
  } finally {
    client.release();
  }

  // Real PG guard: every table in the workbench schema is explicitly classified.
  const actualTables = (
    await state.pool.query<{ table_name: string }>(
      "SELECT table_name FROM information_schema.tables WHERE table_schema=$1 AND table_type='BASE TABLE'",
      [state.schema],
    )
  ).rows.map((row) => row.table_name);
  const classified = new Set([
    ...WORKBENCH_DOMAIN_TABLES.map((spec) => spec.table),
    ...WORKBENCH_NON_DOMAIN_TABLES,
  ]);
  expect(actualTables.filter((name) => !classified.has(name))).toEqual([]);

  const t = (name: string) => `"${state.schema}"."${name}"`;
  const victim = "domain-victim";
  const survivor = "domain-survivor";

  // Seed representative domain tables (including parent/child, global empty-domain rows, and disk skills).
  const victimSession = randomUUID();
  const survivorSession = randomUUID();
  const agentVictim = randomUUID();
  const agentSurvivor = randomUUID();
  await state.pool.query(
    `INSERT INTO ${t("assistant_agents")} (id,domain_id,kind,name,system_prompt) VALUES ($1,$2,'custom-1','V','p'),($3,$4,'custom-1','S','p')`,
    [agentVictim, victim, agentSurvivor, survivor],
  );
  await state.pool.query(
    `INSERT INTO ${t("assistant_sessions")} (id,domain_id,owner_id,agent_id) VALUES ($1,$2,'u1',$3),($4,$5,'u1',$6)`,
    [victimSession, victim, agentVictim, survivorSession, survivor, agentSurvivor],
  );
  await state.pool.query(
    `INSERT INTO ${t("assistant_turns")} (id,session_id,request_seq,input_hash) VALUES ($1,$2,1,'h1'),($3,$4,1,'h2')`,
    [randomUUID(), victimSession, randomUUID(), survivorSession],
  );
  await state.pool.query(
    `INSERT INTO ${t("dashboards")} (id,owner_id,domain_id,name,created_at,updated_at) VALUES ('d-v','u1',$1,'V',1,1),('d-s','u1',$2,'S',1,1)`,
    [victim, survivor],
  );
  await state.pool.query(
    `INSERT INTO ${t("product_panel_entry_dependencies")} (domain_id,panel_id,dependencies) VALUES ('','builtin-panel','[]'::jsonb),($1,'victim-panel','[]'::jsonb),($2,'survivor-panel','[]'::jsonb)`,
    [victim, survivor],
  );
  await state.pool.query(
    `INSERT INTO ${t("product_bound_entry_panel_dependencies")} (domain_id,entry_id,panel_id,inputs,dependencies) VALUES ('','builtin-entry','builtin-panel','{}'::jsonb,'[]'::jsonb),($1,'v-entry','victim-panel','{}'::jsonb,'[]'::jsonb)`,
    [victim],
  );
  await state.pool.query(
    `INSERT INTO ${t("thread_metadata")} (thread_id,user_id,domain_id) VALUES ('t-v','u1',$1),('t-s','u1',$2)`,
    [victim, survivor],
  );
  await state.pool.query(
    `INSERT INTO ${t("turn_runs")} (thread_id,request_seq) VALUES ('t-v',1),('t-s',1)`,
  );
  await state.pool.query(
    `INSERT INTO ${t("ops_sessions")} (id,domain_id,owner_id) VALUES ($1,$2,'u1'),($3,$4,'u1')`,
    [victimSession, victim, survivorSession, survivor],
  );
  await state.pool.query(
    `INSERT INTO ${t("ops_run_intents")} (id,session_id,fingerprint,definition,language) VALUES ($1,$2,'fp','{}'::jsonb,'en'),($3,$4,'fp','{}'::jsonb,'en')`,
    [randomUUID(), victimSession, randomUUID(), survivorSession],
  );

  const victimSkillFile = path.join(state.skillsRoot, victim, "custom", "SKILL.md");
  const survivorSkillFile = path.join(state.skillsRoot, survivor, "custom", "SKILL.md");
  fs.mkdirSync(path.dirname(victimSkillFile), { recursive: true });
  fs.mkdirSync(path.dirname(survivorSkillFile), { recursive: true });
  fs.writeFileSync(victimSkillFile, "victim");
  fs.writeFileSync(survivorSkillFile, "survivor");

  // Simulate transient runtime failure first: cursor must not advance; then succeed on retry.
  let failRuntime = true;
  const runtimeCalls: string[] = [];
  const deps = {
    ...platformEventCursor,
    readEvents: async (after: string) => ({
      events: BigInt(after) < 1n ? [{
        sequence: "1",
        type: "domain.deleted" as const,
        domainId: victim,
        domainName: "Victim",
        actorId: "superAdmin",
        actorLoginCode: "superAdmin",
        occurredAt: "2026-12-02T00:00:00Z",
      }] : [],
      nextCursor: "1",
      hasMore: false,
    }),
    cleanupUsers: async () => {},
    cleanupDomain: async (domainId: string) => {
      await cleanupDeletedDomain(domainId, {
        deleteRuntimeDomain: async (id) => {
          runtimeCalls.push(id);
          if (failRuntime) throw new Error("runtime temporarily unavailable");
        },
        deleteWorkbenchDatabase: deleteWorkbenchDomainDatabase,
        deleteWorkbenchFiles: deleteWorkbenchDomainFiles,
      });
    },
  };

  await expect(consumePlatformEvents(deps)).rejects.toThrow("runtime temporarily unavailable");
  expect(await platformEventCursor.readCursor()).toBe("0");
  expect(fs.existsSync(victimSkillFile)).toBe(true);

  failRuntime = false;
  await consumePlatformEvents(deps);
  expect(await platformEventCursor.readCursor()).toBe("1");
  expect(runtimeCalls).toEqual([victim, victim]);

  // Victim rows & skill directory are completely removed.
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("assistant_agents")} WHERE domain_id=$1`, [victim])).rows[0]!.c).toBe(0);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("assistant_sessions")} WHERE domain_id=$1`, [victim])).rows[0]!.c).toBe(0);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("assistant_turns")} WHERE session_id=$1`, [victimSession])).rows[0]!.c).toBe(0);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("dashboards")} WHERE domain_id=$1`, [victim])).rows[0]!.c).toBe(0);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("turn_runs")} WHERE thread_id='t-v'`)).rows[0]!.c).toBe(0);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("ops_sessions")} WHERE domain_id=$1`, [victim])).rows[0]!.c).toBe(0);
  expect(fs.existsSync(path.join(state.skillsRoot, victim))).toBe(false);

  // Surviving domain & built-in global empty-domain rows & survivor skills remain intact.
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("assistant_agents")} WHERE domain_id=$1`, [survivor])).rows[0]!.c).toBe(1);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("dashboards")} WHERE domain_id=$1`, [survivor])).rows[0]!.c).toBe(1);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("turn_runs")} WHERE thread_id='t-s'`)).rows[0]!.c).toBe(1);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("product_panel_entry_dependencies")} WHERE domain_id=''`)).rows[0]!.c).toBe(1);
  expect((await state.pool.query(`SELECT count(*)::int AS c FROM ${t("product_bound_entry_panel_dependencies")} WHERE domain_id=''`)).rows[0]!.c).toBe(1);
  expect(fs.existsSync(survivorSkillFile)).toBe(true);
});
