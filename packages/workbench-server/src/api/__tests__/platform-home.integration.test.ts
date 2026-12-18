import { randomUUID } from "node:crypto";
import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import pg from "pg";
import { afterAll, beforeAll, expect, it, vi } from "vitest";
import { homeStateSchema } from "@ontomato/contracts/platform-home";
import { authenticate } from "../../identity/authenticate";
import { config } from "../../config/application";
import { ensureAssistantSchema } from "../../infrastructure/postgres-migrations/20261028-assistant/schema";
import { ensurePlatformHomeSchema } from "../../infrastructure/postgres-migrations/20261111-platform-home/schema";
import { ensureProductPanelsSchema } from "../../infrastructure/postgres-migrations/20261118-product-panels/schema";
import { ensurePersonalBoardsSchema } from "../../infrastructure/postgres-migrations/20261218-personal-boards/schema";
import { consumePlatformEvents } from "../../services/admin/platform-event-consumer";
import { cleanupRemovedDomainMember } from "../../services/admin/user-resource-cleanup";
import { platformHomeStore, type PlatformHomeOwner } from "../../services/platform-home/store";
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
  await ensurePersonalBoardsSchema(state.pool);
  await ensureProductPanelsSchema(state.pool);

  const app = express();
  app.use(express.json());
  app.get("/java/platform/rail-defaults", (_req, res) => {
    if (railDefaultsFail) res.status(500).json({ success: false, message: "rail defaults unavailable" });
    else res.json({ success: true, data: { items: railDefaults } });
  });
  app.post("/java/sso/verifyByApiKey", (_req, res) => {
    res.json({ success: true, data: { id: "api-member", domainId: "team", roles: [], membershipId: "M2", membershipSeq: 2 } });
  });
  app.use("/api/platform/home", (req, res, next) => {
    if (req.header("x-api-key")) {
      void authenticate(req, res, next);
      return;
    }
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

it.each(["M1", null])("removes preferences and usage for a departed member with stored membership %s", async membershipId => {
  const owner = { domainId: "removed-domain", userId: membershipId ?? "legacy", membershipId: "M1", membershipSeq: 1 };
  const others = [{ ...owner, domainId: "other-domain" }, { ...owner, userId: "another-member" }];
  for (const member of [owner, ...others]) {
    await platformHomeStore.saveFavorites(member, [{ kind: "application", id: "home" }]);
    await platformHomeStore.recordApplicationOpen(member, "home");
  }

  if (membershipId === null) {
    for (const name of ["platform_home_preferences", "platform_application_usage"]) {
      await state.pool!.query(
        `UPDATE ${table(name)} SET membership_id=NULL, membership_seq=NULL WHERE domain_id=$1 AND user_id=$2`,
        [owner.domainId, owner.userId],
      );
    }
    expect(await platformHomeStore.preferences(owner)).toEqual({ favorites: [{ kind: "application", id: "home" }] });
    expect(await platformHomeStore.recentApplications(owner)).toMatchObject([{ applicationId: "home" }]);
  }

  await cleanupRemovedDomainMember(owner.domainId, owner.userId, "M1", 1);
  expect(await platformHomeStore.preferences(owner)).toEqual({ favorites: [] });
  expect(await platformHomeStore.recentApplications(owner)).toEqual([]);
  for (const member of others) {
    expect(await platformHomeStore.preferences(member)).toEqual({ favorites: [{ kind: "application", id: "home" }] });
    expect(await platformHomeStore.recentApplications(member)).toMatchObject([{ applicationId: "home" }]);
  }
});

it.each(["late", "replayed"])("preserves the new membership's Home state when removal is %s", async mode => {
  const departed = { domainId: "team", userId: mode, membershipId: "M1", membershipSeq: 1 };
  const rejoined = { ...departed, membershipId: "M2", membershipSeq: 2 };
  const emptyBoards = { panelIds: [], selectedPanelId: null };
  const newBoards = { panelIds: ["new-board"], selectedPanelId: "new-board" };
  await platformHomeStore.changePersonalBoards(departed, () => ({ panelIds: ["old-board"], selectedPanelId: "old-board" }));
  await platformHomeStore.saveFavorites(departed, [{ kind: "application", id: "old-app" }]);
  await platformHomeStore.recordApplicationOpen(departed, "home");
  await state.pool!.query(`UPDATE ${table("platform_home_preferences")} SET home_panel_id='old-board' WHERE domain_id=$1 AND user_id=$2`,
    [departed.domainId, departed.userId]);

  const event = { sequence: "1", type: "member.removed" as const, ...departed, occurredAt: "2026-12-18T00:00:00Z" };
  const saveCursor = vi.fn().mockResolvedValue(undefined);
  const deps = { readCursor: async () => "0", saveCursor,
    readEvents: async () => ({ events: [event], nextCursor: "1", hasMore: false }),
    cleanupUsers: vi.fn(), cleanupDomain: vi.fn(), cleanupDomainMember: cleanupRemovedDomainMember };
  if (mode === "replayed") {
    saveCursor.mockRejectedValueOnce(new Error("cursor unavailable"));
    await expect(consumePlatformEvents(deps)).rejects.toThrow("cursor unavailable");
    expect(await platformHomeStore.personalBoards(departed)).toEqual(emptyBoards);
    await rejectHomeWrites(departed);
    for (const name of ["platform_home_preferences", "platform_application_usage"]) {
      const { rowCount } = await state.pool!.query(`SELECT 1 FROM ${table(name)} WHERE domain_id=$1 AND user_id=$2`,
        [departed.domainId, departed.userId]);
      expect(rowCount).toBe(0);
    }
  }
  expect(await platformHomeStore.personalBoards(rejoined)).toEqual(emptyBoards);
  expect(await platformHomeStore.recentApplications(rejoined)).toEqual([]);
  await platformHomeStore.changePersonalBoards(rejoined, current => {
    expect(current).toEqual(emptyBoards);
    return newBoards;
  });
  const opened = await platformHomeStore.recordApplicationOpen(rejoined, "home");
  const favorites = [{ kind: "application" as const, id: "new-app" }];
  expect(await platformHomeStore.allFavoriteState(rejoined)).toEqual({ favorites: [], pinnedObjects: [], pinnedSessions: [] });
  await platformHomeStore.saveFavorites(rejoined, favorites);
  await rejectHomeWrites(departed);

  await consumePlatformEvents(deps);
  expect(saveCursor).toHaveBeenLastCalledWith("1");
  expect(await platformHomeStore.personalBoards(rejoined)).toEqual(newBoards);
  expect(await platformHomeStore.allFavoriteState(rejoined)).toEqual({ favorites, pinnedObjects: [], pinnedSessions: [] });
  expect(await platformHomeStore.recentApplications(rejoined)).toEqual([opened]);
  const { rows } = await state.pool!.query(`SELECT membership_id, membership_seq, home_panel_id FROM ${table("platform_home_preferences")}
    WHERE domain_id=$1 AND user_id=$2`, [rejoined.domainId, rejoined.userId]);
  expect(rows).toEqual([{ membership_id: "M2", membership_seq: "2", home_panel_id: null }]);
});

async function rejectHomeWrites(owner: PlatformHomeOwner) {
  const denied = { status: 403, code: "DOMAIN_MEMBER_REQUIRED" };
  const change = vi.fn(current => current);
  await expect(platformHomeStore.changePersonalBoards(owner, change)).rejects.toMatchObject(denied);
  expect(change).not.toHaveBeenCalled();
  await expect(platformHomeStore.saveFavorites(owner, [])).rejects.toMatchObject(denied);
  await expect(platformHomeStore.savePinnedObjects(owner, [])).rejects.toMatchObject(denied);
  await expect(platformHomeStore.savePinnedSessions(owner, [])).rejects.toMatchObject(denied);
  await expect(platformHomeStore.recordApplicationOpen(owner, "home")).rejects.toMatchObject(denied);
  await expect(platformHomeStore.recordApplicationOpen(owner, "other-app")).rejects.toMatchObject(denied);
}

it("rejects Home writes without a membership sequence after member removal", async () => {
  const owner = { domainId: "team", userId: "unsequenced", membershipId: "M1" };
  const member = { ...owner, membershipSeq: 1 };
  await platformHomeStore.saveFavorites(member, [{ kind: "application", id: "home" }]);
  await platformHomeStore.recordApplicationOpen(member, "home");
  await cleanupRemovedDomainMember(owner.domainId, owner.userId, owner.membershipId, member.membershipSeq);

  await rejectHomeWrites(owner);
  for (const name of ["platform_home_preferences", "platform_application_usage"]) {
    const { rowCount } = await state.pool!.query(
      `SELECT 1 FROM ${table(name)} WHERE domain_id=$1 AND user_id=$2`, [owner.domainId, owner.userId],
    );
    expect(rowCount).toBe(0);
  }
});

it("stamps authenticated API key writes and preserves them through late removal", async () => {
  const headers = { "x-api-key": "fixture-key", "Content-Type": "application/json" };
  const favorites = [{ kind: "application", id: "dashboards" }];
  const save = await fetch(base + "/api/platform/home/favorites", {
    method: "PUT", headers, body: JSON.stringify({ items: favorites }),
  });
  expect(save.status).toBe(200);
  const open = await fetch(base + "/api/platform/home/applications/dashboards/open", { method: "POST", headers });
  expect(open.status).toBe(200);
  await cleanupRemovedDomainMember("team", "api-member", "M1", 1);

  for (const name of ["platform_home_preferences", "platform_application_usage"]) {
    const { rows } = await state.pool!.query(
      `SELECT membership_id, membership_seq FROM ${table(name)} WHERE domain_id='team' AND user_id='api-member'`,
    );
    expect(rows).toEqual([{ membership_id: "M2", membership_seq: "2" }]);
  }
  const home = homeStateSchema.parse(await (await fetch(base + "/api/platform/home", { headers })).json());
  expect(home.favorites).toEqual(favorites);
  expect(home.recentApplications).toMatchObject([{ applicationId: "dashboards" }]);
});
