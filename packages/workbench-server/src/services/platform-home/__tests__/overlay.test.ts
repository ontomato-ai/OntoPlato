import { beforeEach, expect, it, vi } from "vitest";
import { homePinnedObjectSchema, type HomeItemRef, type HomePinnedObject } from "@ontomato/contracts/platform-home";

const storeState = vi.hoisted(() => ({
  favorites: [] as HomeItemRef[],
  pinnedObjects: [] as HomePinnedObject[],
}));

vi.mock("../store", () => ({
  platformHomeStore: {
    preferences: vi.fn(async () => ({
      favorites: [...storeState.favorites],
    })),
    saveFavorites: vi.fn(async (_owner, items: HomeItemRef[]) => {
      storeState.favorites = [...items];
    }),
    pinnedObjects: vi.fn(async () => [...storeState.pinnedObjects]),
    savePinnedObjects: vi.fn(async (_owner, items: HomePinnedObject[]) => {
      storeState.pinnedObjects = [...items];
    }),
    recentApplications: vi.fn(async () => []),
  },
}));
vi.mock("../../assistant/store", () => ({
  assistantStore: { recentConversations: async () => [] },
}));
vi.mock("../../../utils/backend-client", () => ({
  buildBackendHeaders: () => ({}),
  backendGet: vi.fn(async () => ({ text: JSON.stringify({ success: true, data: { items: [{ kind: "application", id: "agents" }] } }) })),
}));

import {
  addHomeFavorite, addPinnedObject, readHome, readPinnedObjects, removeHomeFavorite, removePinnedObject,
  saveFavorites, savePinnedObjects,
} from "../service";

beforeEach(() => {
  storeState.favorites = [{ kind: "application", id: "ontology" }];
  storeState.pinnedObjects = [];
});

it("reads and writes personal favorites directly in platformHomeStore without touching legacy assets", async () => {
  const owner = { domainId: "domain", userId: "reader", membershipId: "membership-1", membershipSeq: 1 };
  const credentials = { token: "reader" } as Parameters<typeof readHome>[1];
  expect((await readHome(owner, credentials)).favorites).toEqual([{ kind: "application", id: "ontology" }]);

  await addHomeFavorite(owner, { kind: "application", id: "agents" });
  // Adding an already pinned item is idempotent and preserves order.
  await addHomeFavorite(owner, { kind: "application", id: "ontology" });
  expect((await readHome(owner, credentials)).favorites).toEqual([
    { kind: "application", id: "ontology" },
    { kind: "application", id: "agents" },
  ]);

  await removeHomeFavorite(owner, { kind: "application", id: "ontology" });
  // Removing an absent item is idempotent.
  await removeHomeFavorite(owner, { kind: "application", id: "ontology" });
  expect((await readHome(owner, credentials)).favorites).toEqual([{ kind: "application", id: "agents" }]);

  await saveFavorites(owner, [{ kind: "application", id: "schedules" }]);
  expect(await readHome(owner, credentials)).toMatchObject({
    favorites: [{ kind: "application", id: "schedules" }],
    railDefaults: [{ kind: "application", id: "agents" }],
  });
});

it("manages pinned objects as reference-only entries deduplicated by className + primaryKey in platformHomeStore", async () => {
  const owner = { domainId: "domain", userId: "reader", membershipId: "membership-1", membershipSeq: 1 };
  expect(await readPinnedObjects(owner)).toEqual([]);

  await addPinnedObject(owner, { className: "Order", primaryKey: "ord-1" });
  await addPinnedObject(owner, { className: "Order", primaryKey: "ord-1" });
  await addPinnedObject(owner, { className: "Customer", primaryKey: "cust-1" });
  expect(await readPinnedObjects(owner)).toEqual([
    { className: "Order", primaryKey: "ord-1" },
    { className: "Customer", primaryKey: "cust-1" },
  ]);

  // Legacy persisted entries that still carry a saved title strip down to the reference only.
  expect(homePinnedObjectSchema.parse({ className: "Order", primaryKey: "ord-1", title: "Legacy title" })).toEqual({
    className: "Order",
    primaryKey: "ord-1",
  });

  await removePinnedObject(owner, { className: "Order", primaryKey: "ord-1" });
  await removePinnedObject(owner, { className: "Order", primaryKey: "ord-1" });
  expect(await readPinnedObjects(owner)).toEqual([
    { className: "Customer", primaryKey: "cust-1" },
  ]);

  await savePinnedObjects(owner, [
    { className: "Order", primaryKey: "ord-2" },
    { className: "Order", primaryKey: "ord-2" },
  ]);
  expect(await readPinnedObjects(owner)).toEqual([
    { className: "Order", primaryKey: "ord-2" },
  ]);
});
