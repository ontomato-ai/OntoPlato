import { randomUUID } from "node:crypto";
import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import pg from "pg";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { homeStateSchema } from "@ontomato/contracts/platform-home";
import { config } from "../../config/application";
import { ensureAssistantSchema } from "../../infrastructure/postgres-migrations/20261028-assistant/schema";
import { ensurePlatformHomeSchema } from "../../infrastructure/postgres-migrations/20261111-platform-home/schema";
import { ensureProductPanelsSchema } from "../../infrastructure/postgres-migrations/20261118-product-panels/schema";
import router from "../routes/platform-home";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

const state = vi.hoisted(() => ({ pool: undefined as pg.Pool | undefined, schema: "" }));
vi.mock("../../infrastructure/postgres", () => ({
  getPostgresPool: () => state.pool,
  qualifiedTable: (name: string) => `"${state.schema}"."${name}"`,
}));
vi.mock("../../utils/request-identity", async original => ({
  ...await original<typeof import("../../utils/request-identity")>(),
  requireDomainId: (req: { domainId: string }) => req.domainId,
}));

const table = (name: string) => `"${state.schema}"."${name}"`;
const oldQueryUrl = config.dataQuery.baseUrl;
let server: Server | undefined;
let base: string;
let railDefaultsFail = false;
const railDefaults = [{ kind: "application", id: "dashboards" }, { kind: "agent", id: "00000000-0000-4000-8000-000000000001" }];

beforeAll(async () => {
  state.schema = `platform_home_${randomUUID().replaceAll("-", "")}`;
  state.pool = new pg.Pool({ connectionString: database });
  await state.pool.query(`CREATE SCHEMA "${state.schema}"`);
  await ensureAssistantSchema(state.pool);
  await ensurePlatformHomeSchema(state.pool);
  await ensureProductPanelsSchema(state.pool);

  const app = express();
  app.use(express.json());
  app.get("/java/platform/rail-defaults", (_req, res) => {
    if (railDefaultsFail) res.status(500).json({ success: false, message: "rail defaults unavailable" });
    else res.json({ success: true, data: { items: railDefaults } });
  });
  app.use("/api/platform/home", (req, _res, next) => {
    const userId = req.header("test-user") ?? "owner";
    Object.assign(req, { userId, domainId: req.header("test-domain") ?? "domain-a", token: userId });
    next();
  }, router);
  server = app.listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  config.dataQuery.baseUrl = base + "/java";
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "fixture-service");
});

afterAll(async () => {
  config.dataQuery.baseUrl = oldQueryUrl;
  vi.unstubAllEnvs();
  if (server) {
    server.close();
    await once(server, "close");
  }
  await state.pool!.query(`DROP SCHEMA "${state.schema}" CASCADE`);
  await state.pool!.end();
});

it("relays the domain's rail defaults from the ontology service beside the reader's own favorites, and fails when it cannot read them", async () => {
  const userId = "rail-reader";
  const favorites = [{ kind: "application", id: "schedules" }];
  await state.pool!.query(
    `INSERT INTO ${table("platform_home_preferences")} (domain_id,user_id,favorites,dashboard_ids)
     VALUES ('domain-a',$1,$2::jsonb,'[]'::jsonb)`,
    [userId, JSON.stringify(favorites)],
  );
  const readHome = () => fetch(base + "/api/platform/home", { headers: { "test-user": userId, "test-domain": "domain-a" } });

  const home = homeStateSchema.parse(await (await readHome()).json());
  expect(home.railDefaults).toEqual(railDefaults);
  expect(home.favorites).toEqual(favorites);

  // No empty list stands in for defaults it could not read.
  railDefaultsFail = true;
  try {
    expect((await readHome()).status).toBeGreaterThanOrEqual(500);
  } finally {
    railDefaultsFail = false;
  }
});

it("removes only the departed member's preferences and usage", async () => {
  const { cleanupRemovedDomainMember } = await import("../../services/admin/user-resource-cleanup");
  const memberships = "('removed-domain', 'member'), ('other-domain', 'member'), ('removed-domain', 'another-member')";
  await state.pool!.query(`INSERT INTO ${table("platform_home_preferences")} (domain_id,user_id) VALUES ${memberships}`);
  await state.pool!.query(`
    INSERT INTO ${table("platform_application_usage")} (domain_id,user_id,application_id,last_opened_at)
    SELECT domain_id,user_id,'home',now() FROM ${table("platform_home_preferences")} WHERE user_id IN ('member','another-member')
  `);
  await cleanupRemovedDomainMember("removed-domain", "member");
  const remaining = [{ domain_id: "other-domain", user_id: "member" }, { domain_id: "removed-domain", user_id: "another-member" }];
  for (const name of ["platform_home_preferences", "platform_application_usage"]) {
    const { rows } = await state.pool!.query(`
      SELECT domain_id,user_id FROM ${table(name)} WHERE user_id IN ('member','another-member') ORDER BY domain_id,user_id
    `);
    expect(rows).toEqual(remaining);
  }
});
