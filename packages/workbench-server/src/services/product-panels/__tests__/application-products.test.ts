import { beforeEach, expect, it, vi } from "vitest";
import type { ProductPanelUsedBy, ProductProjectionUsedBy } from "@ontomato/contracts/product-panels";
import type { CurrentProductKind, CurrentProductRow } from "../../../infrastructure/product-current";
import { HttpError } from "../../../utils/errors";

const store = vi.hoisted(() => ({
  rows: new Map<string, { kind: CurrentProductKind; domainId: string | null; definition: Record<string, unknown> }>(),
  hidden: new Set<string>(),
  users: new Map<string, Partial<ProductPanelUsedBy>>(),
  deletes: [] as string[],
  refuse: new Map<string, HttpError>(),
  /** The listed projections a panel's delete takes along, as the single-item delete does with those only it used. */
  cascade: new Map<string, string[]>(),
}));
vi.mock("../../../infrastructure/product-current", async importOriginal => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-current")>(),
  findCurrentProducts: async (_domain: string, kind: CurrentProductKind, ids: readonly string[]) => new Map(ids.flatMap(id => {
    const row = store.rows.get(`${kind}:${id}`);
    return row ? [[id, { id, domainId: row.domainId, ownerId: "author", definition: row.definition, revision: 1 } as CurrentProductRow]] : [];
  })),
}));
vi.mock("../access", async importOriginal => ({
  ...await importOriginal<typeof import("../access")>(),
  usableCurrentIds: async (kind: CurrentProductKind, _domain: string, ids: readonly string[]) =>
    new Set(ids.filter(id => store.rows.has(`${kind}:${id}`) && !store.hidden.has(`${kind}:${id}`))),
}));
const usage = (key: string) => ({
  panels: [], hiddenCount: 0, applicationEntries: [], applicationFrames: [], classNames: [], ...store.users.get(key),
});
vi.mock("../used-by", async importOriginal => ({
  ...await importOriginal<typeof import("../used-by")>(),
  panelUsers: async (_domain: string, id: string): Promise<ProductPanelUsedBy> => usage(`panel:${id}`),
  panelsUsingProjection: async (_domain: string, id: string): Promise<ProductProjectionUsedBy> => {
    const { panels, hiddenCount } = usage(`projection:${id}`);
    return { panels, hiddenCount };
  },
}));
vi.mock("../catalog", () => ({
  deleteCurrentProduct: vi.fn(async (_owner: unknown, _credentials: unknown, kind: CurrentProductKind, id: string) => {
    const refusal = store.refuse.get(`${kind}:${id}`);
    if (refusal) throw refusal;
    store.deletes.push(`${kind}:${id}`);
    if (kind === "projection") return { success: true as const };
    return { success: true as const, deletedProjectionIds: store.cascade.get(id) ?? [], retainedProjectionIdsWithoutEdit: [] };
  }),
}));

const { applicationOnlyProducts, deleteApplicationProducts } = await import("../application-products");
const owner = { domainId: "domain", userId: "author" };
const credentials = { locale: "zh-CN" } as never;

function panel(id: string, name: string, members: Record<string, { panelId: string } | { projectionId: string }> = {}) {
  store.rows.set(`panel:${id}`, { kind: "panel", domainId: "domain", definition: {
    name, manifest: { state: {}, members: Object.fromEntries(Object.entries(members).map(([key, target]) => [key, { target }])) },
  } });
}
function projection(id: string, name: string) {
  store.rows.set(`projection:${id}`, { kind: "projection", domainId: "domain", definition: { name } });
}
const application = (overrides: object = {}) => ({
  id: "app-orders",
  framePanelId: "orders-frame",
  panelUses: [{ id: "list", pageKey: "list", panelId: "orders-list", path: "/applications/app-orders/list", names: { en: "List" } }],
  delivery: { panels: [], projections: ["orders-export"], packages: [], agents: [], skills: [] },
  ...overrides,
}) as never;
const listed = (items: { kind: string; id: string }[]) => items.map(({ kind, id }) => `${kind}:${id}`);

beforeEach(() => {
  store.rows.clear();
  store.hidden.clear();
  store.users.clear();
  store.deletes.length = 0;
  store.refuse.clear();
  store.cascade.clear();
  panel("orders-frame", "Orders frame");
  panel("orders-list", "Orders list", { table: { projectionId: "orders-table" }, detail: { panelId: "orders-detail" } });
  panel("orders-detail", "Order detail", { form: { projectionId: "orders-form" } });
  projection("orders-table", "Orders table");
  projection("orders-form", "Order form");
  projection("orders-export", "Orders export");
  store.users.set("panel:orders-frame", { applicationFrames: [{ applicationId: "app-orders", applicationName: "Orders" }] });
  store.users.set("panel:orders-list", {
    applicationEntries: [{ applicationId: "app-orders", applicationName: "Orders", entryId: "list", path: "/applications/app-orders/list" }],
  });
  store.users.set("panel:orders-detail", { panels: [{ id: "orders-list", name: "Orders list" }] });
  store.users.set("projection:orders-table", { panels: [{ id: "orders-list", name: "Orders list" }] });
  store.users.set("projection:orders-form", { panels: [{ id: "orders-detail", name: "Order detail" }] });
});

it("lists what the frame, entries and delivery list reach, not counting the application itself or the reached items", async () => {
  // Platform panels are reached but never listed.
  store.rows.set("panel:builtin-product-platform-frame", { kind: "panel", domainId: null, definition: { name: "Frame", manifest: { state: {}, members: {} } } });
  const products = await applicationOnlyProducts(owner, credentials, application({
    panelUses: [
      { id: "list", pageKey: "list", panelId: "orders-list", path: "/applications/app-orders/list", names: { en: "List" } },
      { id: "chat", kind: "frame-conversation", names: { en: "Chat" }, path: "/applications/app-orders/chat", pageKey: "chat", defaultAgent: { kind: "id", id: "a" } },
    ],
    delivery: { panels: ["builtin-product-platform-frame"], projections: ["orders-export"], packages: [], agents: [], skills: [] },
  }));
  expect(products).toEqual([
    { kind: "panel", id: "orders-detail", name: "Order detail" },
    { kind: "panel", id: "orders-frame", name: "Orders frame" },
    { kind: "panel", id: "orders-list", name: "Orders list" },
    { kind: "projection", id: "orders-form", name: "Order form" },
    { kind: "projection", id: "orders-export", name: "Orders export" },
    { kind: "projection", id: "orders-table", name: "Orders table" },
  ]);
});

it("keeps what something outside uses, and what a kept item uses in turn", async () => {
  // Another application's entry shows the detail panel, so it stays, and so does the form only the detail panel uses.
  store.users.set("panel:orders-detail", {
    panels: [{ id: "orders-list", name: "Orders list" }],
    applicationEntries: [{ applicationId: "app-other", applicationName: "Other", entryId: "detail", path: "/applications/app-other/detail" }],
  });
  // Another application frames its entries with the same frame.
  store.users.get("panel:orders-frame")!.applicationFrames!.push({ applicationId: "app-other", applicationName: "Other" });
  // A panel outside the application shows the table; a hidden one uses the export.
  store.users.set("projection:orders-table", { panels: [{ id: "orders-list", name: "Orders list" }, { id: "elsewhere", name: "Elsewhere" }] });
  store.users.set("projection:orders-export", { hiddenCount: 1 });
  expect(listed(await applicationOnlyProducts(owner, credentials, application()))).toEqual(["panel:orders-list"]);
});

it("neither lists nor follows what the deleter cannot see, and keeps what such an item uses", async () => {
  store.hidden.add("panel:orders-detail");
  store.users.set("projection:orders-form", { hiddenCount: 1 });
  expect(listed(await applicationOnlyProducts(owner, credentials, application()))).toEqual([
    "panel:orders-frame", "panel:orders-list", "projection:orders-export", "projection:orders-table",
  ]);
});

it("keeps a panel an object type opens as its detail page", async () => {
  store.users.set("panel:orders-detail", { panels: [{ id: "orders-list", name: "Orders list" }], classNames: ["Order"] });
  expect(listed(await applicationOnlyProducts(owner, credentials, application()))).not.toContain("panel:orders-detail");
});

it("deletes each listed item through the single-item delete, retrying one still used by an item not yet deleted", async () => {
  const products = await applicationOnlyProducts(owner, credentials, application());
  const { deleteCurrentProduct } = await import("../catalog");
  // Tried first, the table is refused while the list still uses it, and goes once the list is gone.
  vi.mocked(deleteCurrentProduct).mockRejectedValueOnce(new HttpError(409, "投影仍被面板“Orders list”使用，不能删除。", "PRODUCT_IN_USE"));
  const tableFirst = [...products].sort((left, right) => Number(right.id === "orders-table") - Number(left.id === "orders-table"));
  const result = await deleteApplicationProducts(owner, credentials, tableFirst);
  expect(result.kept).toEqual([]);
  expect(listed(result.deleted).sort()).toEqual(listed(products).sort());
  expect(store.deletes.indexOf("projection:orders-table")).toBeGreaterThan(store.deletes.indexOf("panel:orders-list"));
});

it("counts a projection a panel's delete took along as deleted, without deleting it again", async () => {
  const products = await applicationOnlyProducts(owner, credentials, application());
  store.cascade.set("orders-detail", ["orders-form"]);
  const result = await deleteApplicationProducts(owner, credentials, products);
  expect(listed(result.deleted)).toContain("projection:orders-form");
  expect(store.deletes).not.toContain("projection:orders-form");
});

it("keeps an item the deleter may not edit, or one something started using after the confirmation, with the reason", async () => {
  const products = await applicationOnlyProducts(owner, credentials, application());
  store.refuse.set("panel:orders-frame", new HttpError(403, "Product edit Grant required", "OBJECT_FORBIDDEN"));
  // Listed when the dialog opened; by the time the delete runs another application uses it, and its delete refuses.
  const nowUsed = new HttpError(409, "投影仍被应用“Other”的入口 /x 使用，不能删除。", "PRODUCT_IN_USE");
  store.refuse.set("projection:orders-export", nowUsed);
  const result = await deleteApplicationProducts(owner, credentials, products);
  expect(result.kept).toEqual([
    { kind: "panel", id: "orders-frame", name: "Orders frame", reason: "没有编辑权限" },
    { kind: "projection", id: "orders-export", name: "Orders export", reason: nowUsed.message },
  ]);
  expect(store.deletes).not.toContain("panel:orders-frame");
  expect(store.deletes).not.toContain("projection:orders-export");
  expect(store.deletes).toContain("panel:orders-list");
});

it("lets a failure that is not the owner's refusal through", async () => {
  const products = await applicationOnlyProducts(owner, credentials, application());
  const { deleteCurrentProduct } = await import("../catalog");
  vi.mocked(deleteCurrentProduct).mockRejectedValueOnce(new Error("connection lost"));
  await expect(deleteApplicationProducts(owner, credentials, products)).rejects.toThrow("connection lost");
});
