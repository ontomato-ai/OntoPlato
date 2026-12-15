import { beforeEach, expect, it, vi } from "vitest";
import { PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import type { CurrentProductRow } from "../../../infrastructure/product-current";
import { openApplicationDefinitions } from "../open-entry";

const mocks = vi.hoisted(() => ({
  open: vi.fn(),
  admit: vi.fn(),
  find: vi.fn(),
  homePanelId: vi.fn(),
  findResourceOwners: vi.fn(),
  listManifest: vi.fn(),
}));
vi.mock("../java-panel-reads", () => ({ openViaJava: mocks.open, admitEntryViaJava: mocks.admit }));
vi.mock("../../platform-home/store", () => ({ platformHomeStore: { homePanelId: mocks.homePanelId } }));
vi.mock("../../app-builder/project-store", () => ({ appBuilderProjectStore: { findResourceOwners: mocks.findResourceOwners } }));
vi.mock("../../application-assets/store", () => ({ applicationAssetsStore: { listManifest: mocks.listManifest } }));
vi.mock("../../../infrastructure/product-current", async original => ({
  ...await original<typeof import("../../../infrastructure/product-current")>(), findCurrentProducts: mocks.find,
}));

const owner = { domainId: "team", userId: "reader" };
const credentials = { locale: "en", token: "reader-token" };
const date = new Date("2026-11-26T00:00:00Z");
const records = { panel: new Map<string, CurrentProductRow>(), projection: new Map<string, CurrentProductRow>() };
const add = (kind: keyof typeof records, id: string, definition: Record<string, unknown>) => records[kind].set(id, {
  id, domainId: owner.domainId, ownerId: "author", definition: { name: id, description: "", visibility: "domain", ...definition },
  revision: 1, createdAt: date, updatedAt: date,
});
const panel = (targets: Record<string, string>) => ({
  content: { html: "<div></div>" },
  manifest: { state: {}, members: Object.fromEntries(Object.entries(targets).map(([name, projectionId]) => [name, { target: { projectionId } }])) },
});
const use = { id: "list", names: { en: "list" }, pageKey: "app-list", path: "/applications/app-test/list", panelId: "content" };
const entry = {
  applicationId: "app-test", use, framePanelId: "frame", allowStandalone: false,
  menu: { groups: [], panelUses: [use], singleEntry: false },
};
const range = (objectIds: string[]) => ({ USE: { authorId: null, objectIds, all: false } });
const visibility = { PROJECTION: range(["shared"]), COMPONENT: range([]) };

beforeEach(() => {
  vi.resetAllMocks();
  for (const rows of Object.values(records)) rows.clear();
  mocks.homePanelId.mockResolvedValue(null);
  mocks.findResourceOwners.mockResolvedValue(new Map());
  mocks.listManifest.mockResolvedValue({});
  mocks.open.mockResolvedValue({ viewer: owner, entry, visibility });
  mocks.admit.mockResolvedValue({ viewer: owner, status: "ready" });
  mocks.find.mockImplementation(async (_domainId: string, kind: keyof typeof records, ids: string[]) =>
    new Map(ids.flatMap(id => records[kind].has(id) ? [[id, records[kind].get(id)]] : [])));
  add("panel", "frame", panel({ visible: "shared" }));
  add("panel", "content", panel({ visible: "shared", secret: "secret", removed: "missing" }));
  for (const id of ["shared", "secret"]) add("projection", id, {
    componentId: "@ontomato/sdk:DataTable", data: {}, config: {}, inputs: {}, outputs: {},
  });
});

it("consumes the Java owner's admitted menu and panel roots directly while keeping projection checks", async () => {
  const reply = await openApplicationDefinitions({ path: use.path }, credentials);
  expect(mocks.open).toHaveBeenCalledTimes(1);
  expect(reply.entry).toMatchObject({
    allowStandalone: false,
    menu: { panelUses: [use] }, pageSkillContext: { applicationId: entry.applicationId, useId: use.id, panelId: use.panelId, memberPath: [] },
  });
  expect(reply.frame?.panel.id).toBe("frame");
  expect(reply.content?.panel.id).toBe("content");
  expect(reply.projections.get("shared")).toMatchObject({ ok: true, projection: { id: "shared" } });
  expect(reply.projections.get("secret")).toMatchObject({ ok: false, error: { status: 403 } });
  expect(reply.projections.get("missing")).toMatchObject({ ok: false, error: { status: 404 } });
});

it("selects a registered literal for a dynamic placement and keeps the admitted page placement", async () => {
  const ref = (primaryKey: string) => ({ className: PRODUCT_PROJECTION, primaryKey });
  const dynamic = (fallback: string) => ({
    ...panel({ fixed: "shared" }),
    manifest: {
      state: { selected: { type: { kind: "object", objectType: PRODUCT_PROJECTION }, default: ref(fallback) } },
      members: {
        fixed: { target: { projectionId: "shared" } },
        preview: { target: { fromState: "selected", candidates: { projectionIds: ["frame-default", "content-default", "secret"] } } },
      },
    },
  });
  add("panel", "dynamic-frame", dynamic("frame-default"));
  add("panel", "dynamic-content", dynamic("content-default"));
  const placed = { ...use, panelId: "dynamic-content", inputs: { selected: { literal: ref("secret") } } };
  mocks.open.mockResolvedValue({
    viewer: owner, entry: { ...entry, framePanelId: "dynamic-frame", use: placed },
    visibility,
  });

  const result = await openApplicationDefinitions({ path: use.path }, credentials);
  expect(result.frame?.projectionIds).toEqual(["shared", "frame-default"]);
  expect(result.content?.projectionIds).toEqual(["shared", "secret"]);
  expect(result.projections.get("secret")).toMatchObject({ ok: false, error: { status: 403 } });
  expect(result.entry.pageSkillContext).toMatchObject({ applicationId: entry.applicationId, useId: use.id, panelId: placed.panelId, memberPath: [] });
});

it("falls back to the admitted default home panel when Java rejects a personal home override", async () => {
  const homeUse = { id: "home", names: { en: "Home" }, pageKey: "home", path: "/home", panelId: "default-home" };
  add("panel", "default-home", panel({}));
  add("panel", "revoked-home", panel({}));
  mocks.homePanelId.mockResolvedValue("revoked-home");
  mocks.admit.mockResolvedValueOnce({ viewer: owner, status: "forbidden", code: "OBJECT_FORBIDDEN", reason: "The panel cannot be used" });
  mocks.open.mockResolvedValue({
    viewer: owner,
    entry: {
      applicationId: "home", use: homeUse, framePanelId: "frame", allowStandalone: false,
      menu: { groups: [], panelUses: [homeUse], singleEntry: true },
    },
    visibility,
  });

  const result = await openApplicationDefinitions({ path: "/home" }, credentials);
  expect(mocks.admit).toHaveBeenCalledWith({ applicationId: "home", useId: "home", panelId: "revoked-home" }, credentials);
  expect(result.content?.panel.id).toBe("default-home");
  expect(result.entry.pageSkillContext).toMatchObject({ applicationId: "home", useId: "home", panelId: "default-home" });
});

it("uses a personal home override when Java admits it through admit-entry", async () => {
  const homeUse = { id: "home", names: { en: "Home" }, pageKey: "home", path: "/home", panelId: "default-home" };
  add("panel", "default-home", panel({}));
  add("panel", "custom-home", panel({}));
  mocks.homePanelId.mockResolvedValue("custom-home");
  mocks.admit.mockResolvedValueOnce({ viewer: owner, status: "ready" });
  mocks.open.mockResolvedValue({
    viewer: owner,
    entry: {
      applicationId: "home", use: homeUse, framePanelId: "frame", allowStandalone: false,
      menu: { groups: [], panelUses: [homeUse], singleEntry: true },
    },
    visibility,
  });

  const result = await openApplicationDefinitions({ path: "/home" }, credentials);
  expect(mocks.admit).toHaveBeenCalledWith({ applicationId: "home", useId: "home", panelId: "custom-home" }, credentials);
  expect(result.content?.panel.id).toBe("custom-home");
  expect(result.entry.pageSkillContext).toMatchObject({ applicationId: "home", useId: "home", panelId: "custom-home" });
});

it("resolves app-asset manifest from a custom home panel's owning application rather than 'home'", async () => {
  const homeUse = { id: "home", names: { en: "Home" }, pageKey: "home", path: "/home", panelId: "default-home" };
  const digest = "a".repeat(64);
  const ownerManifest = { "assets/4a/1-1-1.png": { digest, mime: "image/png" as const, size: 128 } };
  add("panel", "default-home", panel({}));
  add("panel", "app-media-panel", {
    content: { html: '<div id="app"><img src="app-asset:assets/4a/1-1-1.png" /></div>' },
    manifest: { state: {}, members: {} },
  });
  mocks.homePanelId.mockResolvedValue("app-media-panel");
  mocks.admit.mockResolvedValueOnce({ viewer: owner, status: "ready" });
  mocks.findResourceOwners.mockResolvedValue(new Map([["app-media-panel", "app-owner"]]));
  mocks.listManifest.mockImplementation(async (_domainId: string, appId: string) =>
    appId === "app-owner" ? ownerManifest : {});
  mocks.open.mockResolvedValue({
    viewer: owner,
    entry: {
      applicationId: "home", use: homeUse, framePanelId: "frame", allowStandalone: false,
      menu: { groups: [], panelUses: [homeUse], singleEntry: true },
    },
    visibility,
  });

  const result = await openApplicationDefinitions({ path: "/home" }, credentials);
  expect(result.content?.panel.id).toBe("app-media-panel");
  expect(result.content?.assetApplicationId).toBe("app-owner");
  expect(result.content?.applicationAssets).toEqual(ownerManifest);
  expect(result.frame?.assetApplicationId).toBeUndefined();
});

it("keeps the consuming application's own assets when another application reuses an owned panel", async () => {
  const digestA = "a".repeat(64);
  const digestB = "b".repeat(64);
  const consumingManifest = { "assets/logo.png": { digest: digestB, mime: "image/png" as const, size: 256 } };
  const ownerManifest = { "assets/logo.png": { digest: digestA, mime: "image/png" as const, size: 128 } };
  const reusedUse = { id: "main", names: { en: "Main" }, pageKey: "main", path: "/applications/app-consumer/main", panelId: "shared-media" };
  add("panel", "shared-media", {
    content: { html: '<div id="app"><img src="app-asset:assets/logo.png" /></div>' },
    manifest: { state: {}, members: {} },
  });
  mocks.findResourceOwners.mockResolvedValue(new Map([["shared-media", "app-owner"]]));
  mocks.listManifest.mockImplementation(async (_domainId: string, appId: string) =>
    appId === "app-consumer" ? consumingManifest : appId === "app-owner" ? ownerManifest : {});
  mocks.open.mockResolvedValue({
    viewer: owner,
    entry: {
      applicationId: "app-consumer", use: reusedUse, framePanelId: "frame", allowStandalone: false,
      menu: { groups: [], panelUses: [reusedUse], singleEntry: true },
    },
    visibility,
  });

  const result = await openApplicationDefinitions({ path: reusedUse.path }, credentials);
  expect(result.content?.assetApplicationId).toBeUndefined();
  expect(result.content?.applicationAssets).toEqual(consumingManifest);
});

it("does not fall back to the panel's original application when a consuming application is missing a referenced asset", async () => {
  const digestA = "a".repeat(64);
  const ownerManifest = { "assets/logo.png": { digest: digestA, mime: "image/png" as const, size: 128 } };
  const reusedUse = { id: "main", names: { en: "Main" }, pageKey: "main", path: "/applications/app-consumer/main", panelId: "shared-media" };
  add("panel", "shared-media", {
    content: { html: '<div id="app"><img src="app-asset:assets/logo.png" /></div>' },
    manifest: { state: {}, members: {} },
  });
  mocks.findResourceOwners.mockResolvedValue(new Map([["shared-media", "app-owner"]]));
  mocks.listManifest.mockImplementation(async (_domainId: string, appId: string) =>
    appId === "app-owner" ? ownerManifest : {});
  mocks.open.mockResolvedValue({
    viewer: owner,
    entry: {
      applicationId: "app-consumer", use: reusedUse, framePanelId: "frame", allowStandalone: false,
      menu: { groups: [], panelUses: [reusedUse], singleEntry: true },
    },
    visibility,
  });

  const result = await openApplicationDefinitions({ path: reusedUse.path }, credentials);
  expect(result.content?.assetApplicationId).toBeUndefined();
  expect(result.content?.applicationAssets).toBeUndefined();
});
