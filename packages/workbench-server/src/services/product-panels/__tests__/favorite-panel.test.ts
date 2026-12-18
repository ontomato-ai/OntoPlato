import { beforeEach, expect, it, vi } from "vitest";
import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import type { HomeItemRef, HomePinnedObject } from "@ontomato/contracts/platform-home";
import type { ProductProjection } from "@ontomato/contracts/product-panels";
import {
  ADD_FAVORITE,
  AGENT_SESSION,
  FAVORITE,
  MOVE_FAVORITE,
  REMOVE_FAVORITE,
} from "@ontomato/contracts/platform-object-types";
import { en } from "../../../i18n/locales/en";
import { HttpError } from "../../../utils/errors";
import type { PanelOperationHost, PanelRecordTarget } from "../server-operations";

const state = vi.hoisted(() => ({
  favorites: [] as HomeItemRef[],
  pinnedSessions: [] as string[],
  pinnedObjects: [] as HomePinnedObject[],
  agents: [] as Record<string, unknown>[],
  metricDescribe: vi.fn(),
  metricExecute: vi.fn(),
}));

vi.mock("../../assistant/agents", async (actual) => ({
  ...await actual<typeof import("../../assistant/agents")>(),
  listAssistantAgentsInRange: vi.fn(async () => ({ agents: state.agents })),
}));

vi.mock("../../platform-home/store", () => ({
  platformHomeStore: {
    preferences: vi.fn(async () => ({ favorites: [...state.favorites], railDefaults: [] })),
    saveFavorites: vi.fn(async (_owner, items: HomeItemRef[]) => { state.favorites = [...items]; }),
    pinnedSessions: vi.fn(async () => [...state.pinnedSessions]),
    savePinnedSessions: vi.fn(async (_owner, ids: string[]) => { state.pinnedSessions = [...ids]; }),
    pinnedObjects: vi.fn(async () => [...state.pinnedObjects]),
    savePinnedObjects: vi.fn(async (_owner, items: HomePinnedObject[]) => { state.pinnedObjects = [...items]; }),
    allFavoriteState: vi.fn(async () => ({
      favorites: [...state.favorites],
      pinnedSessions: [...state.pinnedSessions],
      pinnedObjects: [...state.pinnedObjects],
    })),
  },
}));

vi.mock("../java-panel-reads", () => ({ readViaJava: vi.fn() }));

vi.mock("../../assistant/store", () => ({
  assistantStore: {
    session: vi.fn(async (id: string) => ({
      id,
      agent_id: "11111111-1111-4111-8111-111111111111",
      title: `Session ${id}`,
      updated_at: new Date("2026-11-25T00:00:00Z"),
    })),
    ownedSessionsByIds: vi.fn(async (_owner, ids: readonly string[]) => new Map(
      ids.map(id => [id, {
        sessionId: id,
        agentId: "11111111-1111-4111-8111-111111111111",
        agentName: "Assistant",
        title: `Session ${id}`,
        updatedAt: "2026-11-25T00:00:00.000Z",
      }]),
    )),
  },
}));

import { favoriteDataReadRegistrations, readFavoriteStatus } from "../../platform-home/panel-reads";
import { readViaJava, type JavaPanelReadResult } from "../java-panel-reads";
import { registeredPanelOperation } from "../server-operations";
import { PanelReadBatchCache } from "../member-path";

const owner = { domainId: "domain-1", userId: "user-1", membershipId: "membership-1", membershipSeq: 1 };
const credentials = { token: "tok", locale: "en" };
const actor = { owner, credentials };
const host: PanelOperationHost = {
  initiator: { owner: { domainId: "domain-1", userId: "initiator" }, credentials: { token: "other-token" } },
  executor: actor,
  request: vi.fn(),
  requestWorkbench: vi.fn(),
  locale: "en",
};
async function presentFavoriteRead(
  method: string, params: Record<string, unknown>, facts: JavaPanelReadResult[] = [], firstPayload: unknown = null,
  firstVisibility?: Extract<JavaPanelReadResult, { status: "ready" }>["visibility"],
) {
  const registration = favoriteDataReadRegistrations.find(read => read.method === method)!;
  const context = {
    owner, credentials, params, inputs: {}, projection: {} as ProductProjection,
    selection: { kind: "platform" as const, typeId: FAVORITE, method },
    cache: new PanelReadBatchCache(owner, credentials),
  };
  const plan = await registration.plan(context);
  return plan.present([
    { status: "ready", payload: firstPayload, ...(firstVisibility !== undefined && { visibility: firstVisibility }) },
    ...facts,
  ], context);
}

async function listFavorites(targetGroup: "objects" | "sessions"): Promise<PanelRecord[]> {
  const facts: JavaPanelReadResult[] = targetGroup === "objects"
    ? state.pinnedObjects.map(({ className, primaryKey }) => ({
      status: "ready",
      payload: {
        className, primaryKey, label: `${className} #${primaryKey}`,
        fields: { id: primaryKey, name: `${className} #${primaryKey}` },
      },
    }))
    : [];
  return await presentFavoriteRead("list", { targetGroup }, facts) as PanelRecord[];
}
const [addOp, removeOp, moveOp] = [ADD_FAVORITE, REMOVE_FAVORITE, MOVE_FAVORITE].map(id => {
  const handler = registeredPanelOperation(id)!.handler;
  if (handler.effect !== "write" || handler.kind !== "action" || !handler.targetInput) throw new Error(id);
  return handler;
});

beforeEach(() => {
  state.favorites = [];
  state.pinnedSessions = [];
  state.pinnedObjects = [];
  state.agents = [];
  state.metricDescribe.mockReset();
  state.metricExecute.mockReset();
});

it("opens favorited agents at their application's page and keeps agent platform agents in conversation", async () => {
  state.favorites = [
    { kind: "agent", id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" },
    { kind: "agent", id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb" },
  ];
  state.agents = [
    {
      id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      name: "Builder",
      description: "",
      icon: null,
      enabled: true,
      applicationId: "app-builder",
      attachments: { files: true, images: false },
    },
    {
      id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      name: "Analyst",
      description: "",
      icon: null,
      enabled: true,
      applicationId: "agents",
      attachments: { files: true, images: false },
    },
  ];
  const catalog = [{
    id: "app-builder",
    kind: "native",
    names: { en: "App builder" },
    descriptions: { en: "Build applications" },
    icon: "hammer",
    rail: "builders",
    category: "build",
    sort: 1,
    entry: { path: "/app-builder", renderer: "app-builder", home: "/app-builder" },
    scheduleAdapter: null,
    releaseId: null,
  }];

  const rows = await presentFavoriteRead(
    "list", { targetGroup: "agents" }, [], catalog,
    { AGENT: { USE: { all: true, authorId: null, objectIds: [] } } },
  ) as PanelRecord[];
  expect(rows.map(row => ({ id: row.primaryKey, openPath: row.outputs?.openPath }))).toEqual([
    {
      id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      openPath: "/app-builder",
    },
    {
      id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
      openPath: "/agents/chat?agentId=bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    },
  ]);
});

it("lists real object identities, checks status, and adds/removes/reorders across target types", async () => {
  expect(addOp.handlerRef).toBe(ADD_FAVORITE);
  expect(removeOp.handlerRef).toBe(REMOVE_FAVORITE);
  expect(moveOp.handlerRef).toBe(MOVE_FAVORITE);

  const orderTarget: PanelRecordTarget = { kind: "object", objectType: "Order", primaryKey: "ord-1" };
  const sessionA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const sessionB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

  expect(await listFavorites("objects")).toEqual([]);
  expect((await readFavoriteStatus(owner, credentials.locale, { object: { className: "Order", primaryKey: "ord-1" } })).outputs).toMatchObject({
    favorited: false,
    className: "Order",
    primaryKey: "ord-1",
  });

  vi.mocked(readViaJava).mockResolvedValueOnce({ viewer: owner, results: [{
    status: "ready", payload: {
      className: "Order", primaryKey: "ord-1", label: "ord-1", fields: { id: "ord-1" },
    },
  }] });
  const added = await addOp.execute(host, orderTarget as never, {}, "intent-1");
  expect(readViaJava).toHaveBeenCalledWith(host.executor.owner, [{
    source: { kind: "direct" }, call: { type: "customer:ObjectType", name: "record", parameters: { className: "Order", primaryKey: "ord-1" } },
  }], host.executor.credentials);
  expect(added).toMatchObject({
    kind: "success",
    data: { favorited: true },
    affected: {
      objectTypes: [FAVORITE, "Order"],
      objects: [{ objectType: "Order", primaryKey: "ord-1" }],
    },
  });
  expect(state.pinnedObjects).toEqual([{ className: "Order", primaryKey: "ord-1" }]);
  expect(addOp.inputSchema.safeParse({ title: "Order #1" }).success).toBe(false);

  expect((await readFavoriteStatus(owner, credentials.locale, { objectType: "Order", primaryKey: "ord-1" })).outputs).toEqual({
    favorited: true,
    className: "Order",
    primaryKey: "ord-1",
  });

  const objectRows = await listFavorites("objects");
  expect(objectRows).toMatchObject([
    {
      className: "Order",
      primaryKey: "ord-1",
      label: "Order #ord-1",
      outputs: {
        favorited: true,
        openPath: "/home/object-detail?selected=Order~ord-1",
        canMoveUp: false,
        canMoveDown: false,
        unavailable: false,
      },
    },
  ]);

  // Renaming the underlying target immediately updates the displayed favorite name.
  const renamedRows = await presentFavoriteRead("list", { targetGroup: "objects" }, [{
    status: "ready",
    payload: { className: "Order", primaryKey: "ord-1", label: "Renamed Order #1", fields: { id: "ord-1", name: "Renamed Order #1" } },
  }]) as PanelRecord[];
  expect(renamedRows[0]).toMatchObject({
    className: "Order",
    primaryKey: "ord-1",
    label: "Renamed Order #1",
    fields: { title: "Renamed Order #1" },
  });

  // Add and reorder sessions
  await addOp.execute(host, { kind: "object", objectType: AGENT_SESSION, primaryKey: sessionA } as never, {}, "intent-2");
  await addOp.execute(host, { kind: "object", objectType: AGENT_SESSION, primaryKey: sessionB } as never, {}, "intent-3");
  await moveOp.execute(host, { kind: "object", objectType: AGENT_SESSION, primaryKey: sessionB } as never, { direction: "up" }, "intent-4");
  const sessionRows = await listFavorites("sessions");
  expect(sessionRows.map(row => row.primaryKey)).toEqual([sessionB, sessionA]);
  expect(sessionRows[0]?.className).toBe(AGENT_SESSION);
  expect(sessionRows[0]?.outputs).toMatchObject({ canMoveUp: false, canMoveDown: true });


  // Remove object
  const removed = await removeOp.execute(host, orderTarget as never, {}, "intent-7");
  expect(removed).toMatchObject({
    kind: "success",
    data: { favorited: false },
    affected: { objectTypes: [FAVORITE, "Order"] },
  });
  expect((await readFavoriteStatus(owner, credentials.locale, { object: { className: "Order", primaryKey: "ord-1" } })).outputs).toMatchObject({
    favorited: false,
  });
  expect(await listFavorites("objects")).toEqual([]);
});

it("stops a favorite write when the record owner fails", async () => {
  const target = { kind: "object", objectType: "Order", primaryKey: "ord-1" } as const;
  vi.mocked(readViaJava).mockResolvedValueOnce({ viewer: owner, results: [{ status: "error", error: "Record owner failed" }] });
  await expect(addOp.execute(host, target as never, {}, "intent")).rejects.toMatchObject({ status: 502 });
  expect(state.pinnedObjects).toEqual([]);
});


it("isolates 403/404 unavailable keys and 5xx/timeout row errors alongside healthy favorites", async () => {
  state.pinnedObjects = [
    { className: "Customer", primaryKey: "cust-ok" },
    { className: "Customer", primaryKey: "cust-403" },
    { className: "Order", primaryKey: "ord-404" },
    { className: "Order", primaryKey: "ord-500" },
    { className: "Invoice", primaryKey: "inv-timeout" },
  ];
  const rows = await presentFavoriteRead("list", { targetGroup: "objects" }, [
    { status: "ready", payload: { className: "Customer", primaryKey: "cust-ok", label: "Acme Corp", fields: { name: "Acme Corp" } } },
    { status: "forbidden", code: "CUSTOMER_DATA_PERMISSION", error: "Access denied" },
    { status: "error", code: "OBJECT_NOT_FOUND", error: "Not found" },
    { status: "error", code: "CUSTOMER_OBJECT_READ_FAILED", error: "HTTP 500: Internal database error" },
    { status: "error", code: "UPSTREAM_TIMEOUT", error: "ETIMEDOUT querying upstream" },
  ]) as PanelRecord[];

  expect(rows).toHaveLength(5);
  expect(rows[0]).toMatchObject({
    className: "Customer",
    primaryKey: "cust-ok",
    label: "Acme Corp",
    fields: { title: "Acme Corp", unavailable: false, canMoveUp: false, canMoveDown: true },
    outputs: { openPath: "/home/object-detail?selected=Customer~cust-ok", unavailable: false },
  });
  expect(rows[0]!.error).toBeUndefined();

  expect(rows[1]).toMatchObject({
    className: "Customer",
    primaryKey: "cust-403",
    label: "cust-403",
    fields: { title: "cust-403", status: en["panels.favorite.unavailable"], unavailable: true },
    tones: { status: "warning" },
    outputs: { openPath: "", unavailable: true },
  });
  expect(rows[1]!.error).toBeUndefined();

  expect(rows[2]).toMatchObject({
    className: "Order",
    primaryKey: "ord-404",
    label: "ord-404",
    fields: { title: "ord-404", status: en["panels.favorite.unavailable"], unavailable: true },
    tones: { status: "warning" },
    outputs: { openPath: "", unavailable: true },
  });
  expect(rows[2]!.error).toBeUndefined();

  expect(rows[3]).toMatchObject({
    className: "Order",
    primaryKey: "ord-500",
    label: "",
    fields: { unavailable: false },
    outputs: { openPath: "", unavailable: false },
    error: { code: "CUSTOMER_OBJECT_READ_FAILED", detail: "HTTP 500: Internal database error" },
  });
  expect(rows[3]!.error?.message).toBeUndefined();

  expect(rows[4]).toMatchObject({
    className: "Invoice",
    primaryKey: "inv-timeout",
    label: "",
    fields: { unavailable: false, canMoveUp: true, canMoveDown: false },
    outputs: { openPath: "", unavailable: false },
    error: { code: "UPSTREAM_TIMEOUT", detail: "ETIMEDOUT querying upstream" },
  });
  expect(rows[4]!.error?.message).toBeUndefined();
});

it("surfaces whole-group session lookup failures directly for DataState instead of fabricating duplicate error rows", async () => {
  const { assistantStore } = await import("../../assistant/store");
  state.pinnedSessions = ["aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"];
  vi.mocked(assistantStore.ownedSessionsByIds).mockRejectedValueOnce(new Error("ETIMEDOUT reading sessions"));

  await expect(presentFavoriteRead("list", { targetGroup: "sessions" })).rejects.toThrow("ETIMEDOUT reading sessions");
});
