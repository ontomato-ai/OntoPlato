import { beforeEach, expect, it, vi } from "vitest";
import type { CurrentProductKind, CurrentProductRow } from "../../../infrastructure/product-current";
import type { ProductStorageDeleteRequest, ProductStorageUsedByRequest } from "@ontomato/contracts/java-product-storage";
import { BackendResponseError } from "../../../utils/backend-client";
import { decideObjects, requireAllowed, type ObjectDecisionRequest } from "../../product-governance/authorization";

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
vi.mock("../../../infrastructure/product-storage-client", async importOriginal => {
  const actual = await importOriginal<typeof import("../../../infrastructure/product-storage-client")>();
  const { extractPanelReferenceEdges } = await import("@ontomato/contracts/product-reference-edges");
  const referencingPanels = (kind: CurrentProductKind, id: string, excluding?: string) => {
    const targetKind = kind === "panel" ? "PANEL" : "PROJECTION";
    return [...store.rows.entries()].flatMap(([key, row]) => key.startsWith("panel:") && row.id !== excluding
      && extractPanelReferenceEdges(row.definition).some(edge => edge.targetKind === targetKind && edge.targetId === id)
      ? [{ id: row.id, name: String(row.definition.name ?? row.id), ownerId: row.ownerId ?? "author", domainId: row.domainId ?? "domain" }]
      : []);
  };
  return {
    ...actual,
    deleteStoredProduct: async (request: ProductStorageDeleteRequest) => {
      const kind: CurrentProductKind = request.kind === "PANEL" ? "panel" : "projection";
      const key = `${kind}:${request.id}`;
      const existing = store.rows.get(key);
      if (!existing) throw new BackendResponseError(404, JSON.stringify({ code: "OBJECT_NOT_FOUND", message: "not found" }));
      const users = referencingPanels(kind, request.id, kind === "panel" ? request.id : undefined);
      if (users.length > 0) {
        throw new BackendResponseError(409, JSON.stringify({
          code: "OBJECT_IN_USE",
          message: "Object is in use",
          usedBy: {
            applications: [],
            frames: [],
            panels: users.map(u => ({ domainId: u.domainId, id: u.id, name: u.name, builtin: false })),
            projections: [],
            objectDetails: [],
            components: [],
            agents: [],
            hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
          },
        }));
      }
      store.rows.delete(key);
      const deleted: Array<{ kind: "PANEL" | "PROJECTION"; id: string; revision: number }> = [
        { kind: request.kind as "PANEL" | "PROJECTION", id: request.id, revision: existing.revision },
      ];
      const retainedProjectionIdsWithoutEdit: string[] = [];
      if (kind === "panel" && request.cascadeExclusiveProjections) {
        const allowed = request.cascadeAllowedProjectionIds ? new Set(request.cascadeAllowedProjectionIds) : null;
        const excluded = new Set(request.cascadeExcludedProjectionIds ?? []);
        const referencedProjections = new Set(
          extractPanelReferenceEdges(existing.definition)
            .filter(edge => edge.targetKind === "PROJECTION")
            .map(edge => edge.targetId),
        );
        for (const projectionId of referencedProjections) {
          if ((allowed && !allowed.has(projectionId)) || excluded.has(projectionId)) continue;
          const proj = store.rows.get(`projection:${projectionId}`);
          if (!proj) continue;
          if (referencingPanels("projection", projectionId).length > 0) continue;
          if (store.notEditable.has(projectionId)) {
            retainedProjectionIdsWithoutEdit.push(projectionId);
            continue;
          }
          store.rows.delete(`projection:${projectionId}`);
          deleted.push({ kind: "PROJECTION", id: projectionId, revision: proj.revision });
        }
      }
      return { deleted, retainedProjectionIdsWithoutEdit };
    },
    readStoredProductUsedBy: async (request: ProductStorageUsedByRequest) => {
      const kind: CurrentProductKind = request.targetKind === "PANEL" ? "panel" : "projection";
      return {
        applications: [],
        frames: [],
        panels: referencingPanels(kind, request.targetId).map(u => ({ domainId: u.domainId, id: u.id, name: u.name, builtin: false })),
        projections: [],
        objectDetails: [],
        components: [],
        agents: [],
        hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
      };
    },
  };
});
vi.mock("../../../infrastructure/postgres", async importOriginal => ({
  ...await importOriginal<typeof import("../../../infrastructure/postgres")>(),
  qualifiedTable: (name: string) => name,
}));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (run: (client: { query: typeof query }) => unknown) => run({ query }),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({ lockProducts: vi.fn() }));
vi.mock("../../product-governance/service-authentication", async importOriginal => ({
  ...await importOriginal<typeof import("../../product-governance/service-authentication")>(),
  productDefinitionOwnerHeaders: () => ({}),
}));
vi.mock("../../../utils/backend-client", async importOriginal => ({
  ...await importOriginal<typeof import("../../../utils/backend-client")>(),
  backendPost: async (operation: string, _url: string, { requests }: { requests: ObjectDecisionRequest[] }) => {
    if (operation === "object-authorization-retire") return { text: "" };
    expect(operation).toBe("object-authorization-decide-batch");
    const decisions = requests.map(request => "target" in request && request.verb === "EDIT" && store.notEditable.has(request.target.id)
      ? { allowed: false, code: "OBJECT_FORBIDDEN", reason: "Edit permission required", params: editParams }
      : { allowed: true });
    return { text: JSON.stringify({ decisions }) };
  },
}));
vi.mock("../references", async importOriginal => {
  const actual = await importOriginal<typeof import("../references")>();
  return {
    ...actual,
    findPersonalPlacementPanelUsers: async () => [],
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
vi.mock("../definition-stream", () => ({ closeDeletedDefinitionStreams: vi.fn(), notifyProductDefinitionChanged: vi.fn() }));

const { deleteCurrentProduct } = await import("../catalog");
const { applicationOnlyProducts, deleteApplicationProducts } = await import("../application-products");
const owner = { domainId: "domain", userId: "author" };
const credentials = { locale: "en" };
const application = { id: "app-orders", framePanelId: "p", panelUses: [] };
const panel = { kind: "panel", id: "p", name: "p" };
const projection = { kind: "projection", id: "q", name: "q" };
const editParams = { objectKind: "PANEL", objectKindLabel: "Panel", verb: "EDIT", verbLabel: "Edit" };

async function query(sql: string) {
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

it("keeps the owner permission vocabulary from decide-batch through requireAllowed", async () => {
  store.notEditable.add("p");
  const [denied] = await decideObjects([{
    target: { kind: "PANEL", domainId: owner.domainId, id: "p" },
    ownerFacts: { ownerId: owner.userId, state: "PUBLISHED" },
    verb: "EDIT",
  }], credentials);

  expect(denied).toMatchObject({ allowed: false, params: editParams });
  expect(() => requireAllowed(denied)).toThrow(expect.objectContaining({
    status: 403, source: "java", code: "OBJECT_FORBIDDEN", params: editParams,
  }));
});

it("keeps the panel EDIT refusal before deleting a current panel", async () => {
  store.notEditable.add("p");

  await expect(deleteCurrentProduct(owner, credentials, "panel", "p", 1)).rejects.toMatchObject({
    status: 403, code: "OBJECT_FORBIDDEN", params: editParams,
  });
  expect(store.rows.has("panel:p")).toBe(true);
});
