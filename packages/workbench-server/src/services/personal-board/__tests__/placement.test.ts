import { beforeEach, expect, it, vi } from "vitest";
import { PRODUCT_PANEL } from "@ontomato/contracts/platform-object-types";
import { panelManifestSchema } from "@ontomato/contracts/panel-manifest";
import type { ProductPanelNestedReadRequest } from "@ontomato/contracts/panel-host";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({ personal: vi.fn(), preferences: vi.fn(), scopes: vi.fn(), public: vi.fn(), use: vi.fn(), component: vi.fn() }));
vi.mock("../../platform-home/store", () => ({ platformHomeStore: { personalBoards: mocks.preferences } }));
vi.mock("../../../infrastructure/personal-product-storage-client", () => ({ personalProductStorage: { get: mocks.personal }, readPanelScopes: mocks.scopes }));
vi.mock("../../../infrastructure/product-current", async original => ({
  ...await original<typeof import("../../../infrastructure/product-current")>(), findCurrentProduct: mocks.public,
}));
vi.mock("../../product-panels/access", async original => ({
  ...await original<typeof import("../../product-panels/access")>(), requireCurrentDefinitionUse: mocks.use,
}));
vi.mock("../../product-panels/component-catalogue", async original => ({
  ...await original<typeof import("../../product-panels/component-catalogue")>(), requireProjectionComponentUse: mocks.component,
}));
import { PanelReadBatchCache, resolvePanelMemberPath } from "../../product-panels/member-path";

const owner = { domainId: "domain", userId: "reader" };
const login = { token: "reader-token", interactiveLogin: true };
const home = { kind: "registered" as const, applicationId: "home", useId: "home" };
const root = {
  id: "builtin-product-personal-workspace",
  manifest: panelManifestSchema.parse({
    state: { selectedBoard: { type: { kind: "object", objectType: PRODUCT_PANEL } } },
    members: {
      activeBoard: { target: { fromState: "selectedBoard", candidates: { rule: "usable" } } },
      otherBoard: { target: { fromState: "selectedBoard", candidates: { rule: "usable" } } },
    },
  }),
};
const path: ProductPanelNestedReadRequest["memberPath"] = [
  { member: "activeBoard", selection: { stateValue: { className: PRODUCT_PANEL, primaryKey: "board" }, target: { panelId: "board" } } },
  { member: "tile" },
];
const panelDefinition = { name: "Board", description: "", visibility: "private", content: { html: "<main></main>" },
  manifest: { state: {}, members: { tile: { target: { projectionId: "tile" } } } } };
const projectionDefinition = { name: "Tile", description: "", visibility: "private", componentId: "@ontomato/sdk:GroupedGrid",
  inputs: {}, outputs: {}, data: {}, config: {} };
const timestamp = "2026-12-18T00:00:00Z";
const record = (id: string, kind: "PANEL" | "PROJECTION", isPersonal: boolean) => ({
  id, kind, scope: isPersonal ? "personal" : "domain", domainId: owner.domainId, ownerId: owner.userId,
  revision: 1, name: id, status: "ACTIVE", storageVersion: "1",
  createdAt: isPersonal ? timestamp : new Date(timestamp), updatedAt: isPersonal ? timestamp : new Date(timestamp),
  definition: kind === "PANEL" ? panelDefinition : projectionDefinition,
});

beforeEach(() => {
  vi.resetAllMocks();
  mocks.preferences.mockResolvedValue({ panelIds: ["board"], selectedPanelId: "board" });
  mocks.personal.mockResolvedValue({ items: [] });
  mocks.use.mockResolvedValue(undefined);
  mocks.scopes.mockResolvedValue(new Map([["board", "personal"]]));
  mocks.public.mockImplementation(async (_domain: string, _kind: string, id: string) => record(id, id === "board" ? "PANEL" : "PROJECTION", false));
});

it("resolves an attached personal panel and its saved personal projection before any public lookup", async () => {
  mocks.personal.mockResolvedValueOnce({ items: [record("board", "PANEL", true)] })
    .mockResolvedValueOnce({ items: [record("tile", "PROJECTION", true)] });
  expect(await resolvePanelMemberPath(owner, login, root, path, undefined, undefined, undefined, undefined, undefined, home))
    .toMatchObject({ kind: "projection", projection: { id: "tile", editable: true }, scope: "personal", rootBoardPanelId: "board" });
  expect(mocks.personal.mock.calls.map(([query]) => query.keys)).toEqual([[{ kind: "PANEL", id: "board" }], [{ kind: "PROJECTION", id: "tile" }]]);
  expect(mocks.public).not.toHaveBeenCalled();
});

it("authorizes public references inside a personal board through the public owner", async () => {
  mocks.personal.mockResolvedValueOnce({ items: [record("board", "PANEL", true)] });
  mocks.public.mockResolvedValueOnce(record("tile", "PROJECTION", false));
  expect(await resolvePanelMemberPath(owner, login, root, path, undefined, undefined, undefined, undefined, undefined, home))
    .toMatchObject({ kind: "projection", projection: { id: "tile", editable: false } });
  expect(mocks.use).toHaveBeenCalledWith("projection", expect.objectContaining({ id: "tile" }), owner.domainId, login);
});

it("reads an attached public board and its descendants through public grants only once classified", async () => {
  mocks.scopes.mockResolvedValue(new Map([["board", "domain"]]));
  const batch = new PanelReadBatchCache(owner, login);
  const resolve = () => resolvePanelMemberPath(owner, login, root, path, undefined, undefined, batch, undefined, undefined, home);
  const placements = await Promise.all([resolve(), resolve()]);
  for (const placement of placements) {
    expect(placement).toMatchObject({ kind: "projection", scope: "domain", projection: { id: "tile", editable: false } });
  }
  expect(mocks.scopes).toHaveBeenCalledOnce();
  expect(mocks.personal).not.toHaveBeenCalled();
  expect(mocks.use.mock.calls.map(([kind, row]) => [kind, row.id])).toEqual([["panel", "board"], ["projection", "tile"]]);
});

it.each(["other-entry", "other-slot", "share", "api-key", "non-interactive"] as const)(
  "never attempts personal discovery from %s, even on a public 404 or 403", async scenario => {
    const source = scenario === "other-entry" ? { ...home, useId: "other" } : home;
    const viewer = scenario === "api-key" ? { ...login, apiKey: "executor" }
      : scenario === "non-interactive" ? { ...login, interactiveLogin: false } : login;
    const requested = scenario === "other-slot" ? [{ ...path[0], member: "otherBoard" }, path[1]] : path;
    for (const status of [404, 403]) {
      const batch = new PanelReadBatchCache(owner, viewer, undefined, undefined, scenario === "share");
      if (status === 404) mocks.public.mockResolvedValueOnce(undefined);
      else {
        mocks.public.mockResolvedValueOnce(record("board", "PANEL", false));
        mocks.use.mockRejectedValueOnce(new HttpError(403, "Public USE refused"));
      }
      await expect(resolvePanelMemberPath(owner, viewer, root, requested, undefined, undefined, batch, undefined, undefined, source))
        .rejects.toMatchObject({ status: scenario === "other-entry" || scenario === "other-slot" ? status : 403 });
    }
    expect(mocks.personal).not.toHaveBeenCalled();
    expect(mocks.preferences).not.toHaveBeenCalled();
  },
);
