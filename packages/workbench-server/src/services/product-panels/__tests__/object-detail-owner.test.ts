import { beforeEach, expect, it, vi } from "vitest";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { CLEAR_OBJECT_DETAIL_PANEL, OBJECT_TYPE, PRODUCT_PANEL, SAVE_OBJECT_DETAIL_PANEL } from "@ontomato/contracts/platform-object-types";
import { createObjectDetailReadAdapter } from "../../ontology-model/object-detail-reads";
import { clearObjectDetail, setObjectDetail } from "../object-detail-write";
import { panelServerOperation, type PanelOperationHost } from "../server-operations";
import { ready, refusalsOf } from "./availability-fixture";

const state = vi.hoisted(() => ({
  getMapping: vi.fn(), getPanel: vi.fn(),
  set: vi.fn(), clear: vi.fn(),
}));
vi.mock("../object-detail", () => ({
  findObjectDetailPanelId: state.getMapping, findDetailPanel: state.getPanel,
}));
vi.mock("../../../infrastructure/product-current", () => ({
  findCurrentProduct: async (domainId: string, kind: string, id: string) => {
    expect([domainId, kind, id]).toEqual([owner.domainId, "panel", "panel-1"]);
    return panel;
  },
}));
vi.mock("../object-detail-write", () => ({ setObjectDetail: state.set, clearObjectDetail: state.clear }));

const owner = { domainId: "domain", userId: "reader" };
const panel = { id: "panel-1", name: "Customer details", domainId: owner.domainId, ownerId: "panel-owner" };
const credentials = { token: "viewer", locale: "en" };
const visibility = { fixed: false, all: false, objectIds: [], authorId: null };
const adapter = createObjectDetailReadAdapter(owner, credentials.locale, true, { ...visibility, all: true });
const restrictedAdapter = createObjectDetailReadAdapter(owner, credentials.locale, false, visibility);
const actor = { owner, credentials };
const host: PanelOperationHost = {
  initiator: { owner: { ...owner, userId: "agent" }, credentials: { token: "agent", locale: "en" } },
  executor: actor, request: vi.fn(), requestWorkbench: vi.fn(), locale: "en",
};
const target = { kind: "object", objectType: OBJECT_TYPE, primaryKey: "Customer" } as const;

beforeEach(() => {
  vi.resetAllMocks();
  state.getMapping.mockResolvedValue("panel-1");
  state.getPanel.mockResolvedValue({ status: "available", panel });
});

it("distinguishes an absent, usable, forbidden or broken mapping", async () => {
  state.getMapping.mockResolvedValueOnce(null);
  expect((await adapter.record("Customer")).outputs).toMatchObject({ configured: false, panelStatus: "unconfigured" });
  expect(await adapter.record("Customer")).toMatchObject({
    fields: { panelId: "panel-1", panelName: "Customer details" },
    outputs: { configured: true, panelStatus: "configured", canConfigure: true },
  });

  expect(await restrictedAdapter.record("Customer")).toMatchObject({
    fields: { panelId: "", panelName: "" },
    outputs: { configured: true, panelStatus: "forbidden", canConfigure: false },
  });
  for (const status of ["missing", "invalid"]) {
    state.getPanel.mockResolvedValueOnce({ status });
    expect((await adapter.record("Customer")).outputs).toMatchObject({ configured: true, panelStatus: "unavailable" });
  }
});

it("offers a nullable panel reference and saves or clears through the binding owner", async () => {
  const form = panelFormDescriptionSchema.parse(await adapter.form("Customer", { panelId: null }));
  expect(form).toMatchObject({
    fields: [{ path: "/panelId", required: false, readOnly: false, control: { kind: "reference", objectType: PRODUCT_PANEL } }],
    values: { panelId: null },
    save: { operation: SAVE_OBJECT_DETAIL_PANEL },
  });
  expect((await restrictedAdapter.form("Customer")).fields[0].readOnly).toBe(true);

  const save = panelServerOperation(SAVE_OBJECT_DETAIL_PANEL);
  const clear = panelServerOperation(CLEAR_OBJECT_DETAIL_PANEL);
  if (save.kind !== "form.save" || clear.kind !== "action" || clear.effect !== "write" || clear.targetInput === undefined)
    throw new Error("Unexpected detail operation registration");
  const success = {
    kind: "success", data: {},
    affected: { objects: [{ objectType: OBJECT_TYPE, primaryKey: "Customer" }], objectTypes: [OBJECT_TYPE] },
  };
  expect(await save.execute(host, target, save.inputSchema.parse({ values: { panelId: "panel-2" } }), "intent")).toEqual(success);
  expect(setObjectDetail).toHaveBeenCalledWith(owner, credentials, "Customer", "panel-2");
  for (const panelId of ["", null]) {
    state.clear.mockClear();
    expect(await save.execute(host, target, save.inputSchema.parse({ values: { panelId } }), "intent")).toEqual(success);
    expect(clearObjectDetail).toHaveBeenCalledWith(owner, credentials, "Customer");
  }
  state.clear.mockClear();
  expect(await clear.execute(host, target, clear.inputSchema.parse({}), "intent")).toEqual(success);
  expect(clearObjectDetail).toHaveBeenCalledWith(owner, credentials, "Customer");
  const clearRefusal = async (canConfigure: boolean) => (await refusalsOf(clear, [target], () => ready(canConfigure),
    { context: { owner, credentials, locale: "en" } })).refusals[0];
  expect(await clearRefusal(true)).toBeUndefined();
  state.getMapping.mockResolvedValueOnce(null);
  expect(await clearRefusal(true)).toEqual({ reason: "Default read-only detail" });
  expect(await clearRefusal(false)).toEqual({ reason: "Ontology modeling permission is required." });
});
