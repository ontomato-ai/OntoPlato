import { beforeEach, expect, it, vi } from "vitest";
import type { CurrentProductKind, CurrentProductRow } from "../../../infrastructure/product-current";
import { HttpError } from "../../../utils/errors";

const store = vi.hoisted(() => ({
  rows: new Map<string, CurrentProductRow>(),
  notEditable: new Set<string>(),
}));

vi.mock("../../../infrastructure/product-current", async importOriginal => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-current")>(),
  findCurrentProduct: async (_domain: string, kind: CurrentProductKind, id: string) => store.rows.get(`${kind}:${id}`),
  findCurrentProducts: async (_domain: string, kind: CurrentProductKind, ids: readonly string[]) =>
    new Map(ids.flatMap(id => {
      const row = store.rows.get(`${kind}:${id}`);
      return row ? [[id, row] as const] : [];
    })),
}));
vi.mock("../../../infrastructure/postgres", async importOriginal => ({
  ...await importOriginal<typeof import("../../../infrastructure/postgres")>(),
  qualifiedTable: (name: string) => name,
}));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (run: (client: { query: typeof query }) => unknown) => run({ query }),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({ lockProducts: vi.fn() }));
vi.mock("../../product-governance/authorization", async importOriginal => {
  const actual = await importOriginal<typeof import("../../product-governance/authorization")>();
  const allows = (request: Parameters<typeof actual.requireObject>[0]) =>
    "target" in request && (request.verb !== "EDIT" || !store.notEditable.has(request.target.id));
  return {
    ...actual,
    decideObjects: async (requests: Parameters<typeof actual.decideObjects>[0]) =>
      requests.map(request => ({ allowed: allows(request) })),
    requireObject: async (request: Parameters<typeof actual.requireObject>[0]) => {
      if (!allows(request)) throw new HttpError(403, "Edit permission required", "OBJECT_FORBIDDEN");
    },
    retireObject: vi.fn(),
  };
});
vi.mock("../references", async importOriginal => {
  const actual = await importOriginal<typeof import("../references")>();
  return {
    ...actual,
    findPanelUsers: async (_domain: string, kind: CurrentProductKind, id: string, _client: unknown, excluding?: string) =>
      [...store.rows.entries()].flatMap(([key, row]) => key.startsWith("panel:") && row.id !== excluding
        && actual.storedPanelTargets(row.id, row.definition).some(target => target.kind === kind && target.id === id)
        ? [{ id: row.id, name: String(row.definition.name) }] : []),
  };
});
vi.mock("../used-by", async importOriginal => ({
  ...await importOriginal<typeof import("../used-by")>(),
  panelUsers: async () => ({ panels: [], hiddenCount: 0, applicationEntries: [], applicationFrames: [], classNames: [] }),
}));
vi.mock("../entry-dependency-store", async importOriginal => ({
  ...await importOriginal<typeof import("../entry-dependency-store")>(),
  removePanelDependencies: vi.fn(),
}));
vi.mock("../entry-dependency-publication", () => ({ deliverEntryDependencyPublications: vi.fn() }));
vi.mock("../definition-stream", () => ({ closeDeletedDefinitionStreams: vi.fn(), notifyProductDefinitionChanged: vi.fn() }));

const { deleteCurrentProduct } = await import("../catalog");
const { applicationOnlyProducts, deleteApplicationProducts } = await import("../application-products");
const owner = { domainId: "domain", userId: "author" };
const credentials = { locale: "en" };
const application = { id: "app-orders", framePanelId: "p", panelUses: [] };
const panel = { kind: "panel", id: "p", name: "p" };
const projection = { kind: "projection", id: "q", name: "q" };

async function query(sql: string, [, value]: [string, string | string[]]) {
  if (sql.startsWith("SELECT") && Array.isArray(value)) {
    return { rows: value.flatMap(id => {
      const row = store.rows.get(`projection:${id}`);
      return row ? [row] : [];
    }) };
  }
  if (sql.startsWith("DELETE FROM product_panels")) return { rowCount: Number(store.rows.delete(`panel:${value}`)) };
  if (sql.startsWith("DELETE FROM product_projections")) return { rowCount: Number(store.rows.delete(`projection:${value}`)) };
  throw new Error(`Unexpected test query: ${sql}`);
}

function put(kind: CurrentProductKind, id: string, definition: Record<string, unknown>) {
  store.rows.set(`${kind}:${id}`, {
    id, domainId: owner.domainId, ownerId: owner.userId, revision: 1, definition: { name: id, ...definition },
    createdAt: new Date(0), updatedAt: new Date(0),
  });
}

function connect(panelId: string, projectionId: string) {
  put("panel", panelId, { manifest: { state: {}, members: { main: { target: { projectionId } } } } });
}

beforeEach(() => {
  store.rows.clear();
  store.notEditable.clear();
  connect("p", "q");
  put("projection", "q", {});
  put("projection", "r", {});
});

it("deletes only confirmed products after the panel is rewired from q to r", async () => {
  const confirmed = await applicationOnlyProducts(owner, credentials, application);
  expect(confirmed).toEqual([panel, projection]);

  connect("p", "r");
  expect(await deleteApplicationProducts(owner, credentials, confirmed)).toEqual({
    deleted: [panel, projection], kept: [],
  });
  expect([...store.rows.keys()]).toEqual(["projection:r"]);
});

it.each(["other reference", "lost edit"] as const)("reports a confirmed projection kept because of %s", async reason => {
  const confirmed = await applicationOnlyProducts(owner, credentials, application);
  expect(confirmed).toEqual([panel, projection]);

  if (reason === "other reference") connect("other", "q");
  else store.notEditable.add("q");

  const result = await deleteApplicationProducts(owner, credentials, confirmed);
  expect(result).toEqual({
    deleted: [panel],
    kept: [{ ...projection, reason: reason === "other reference" ? expect.stringContaining("other") : "you do not have edit permission" }],
  });
  expect(store.rows.has("projection:q")).toBe(true);
});

it("keeps the standalone panel delete's current orphan cleanup", async () => {
  connect("p", "r");
  expect(await deleteCurrentProduct(owner, credentials, "panel", "p", 1)).toEqual({
    success: true, deletedProjectionIds: ["r"], retainedProjectionIdsWithoutEdit: [],
  });
  expect([...store.rows.keys()]).toEqual(["projection:q"]);
});
