import { afterEach, expect, it, vi } from "vitest";
import { resetBuiltinProductsRegistry, setBuiltinProductsRegistry } from "../../../infrastructure/builtin-product-registry";
import type { CurrentProductRow } from "../../../infrastructure/product-current";
import { listCurrentProducts } from "../catalog";

const query = vi.hoisted(() => vi.fn());
vi.mock("../../../infrastructure/postgres", async original => ({
  ...await original<typeof import("../../../infrastructure/postgres")>(),
  getPostgresPool: () => ({ query }),
}));
vi.mock("../../../config/environment", async original => {
  const { environment } = await original<typeof import("../../../config/environment")>();
  return { environment: { ...environment, agentRuntime: () => ({ ...environment.agentRuntime(), queryServiceToken: "fixture" }) } };
});
vi.mock("../../product-governance/service-authentication", async original => ({
  ...await original<typeof import("../../product-governance/service-authentication")>(),
  productDefinitionOwnerHeaders: () => ({}),
}));

afterEach(() => {
  vi.unstubAllGlobals();
  resetBuiltinProductsRegistry();
});

const owner = { domainId: "domain-1", userId: "reader" };
const credentials = { token: "reader-token", locale: "en" };
const date = new Date("2026-11-26T00:00:00Z");

it.each(["projection", "panel"] as const)("reads an authorized %s page with one range and one Java storage list call as the catalogue grows", async kind => {
  for (const size of [25, 210, 450]) {
    const builtinDefinitions = new Map<string, Record<string, unknown>>();
    const domainItems: Array<Record<string, unknown>> = [];
    for (let i = 0; i < size; i += 1) {
      const fixed = i % 2 === 0;
      const id = `${fixed ? "builtin-product-" : ""}${kind}-${String(i).padStart(3, "0")}`;
      const shared = { name: id, description: "", visibility: fixed ? "platform" : "domain" };
      const definition = kind === "panel"
        ? { ...shared, content: { html: "<main></main>", module: "export default {};" }, manifest: { state: {}, members: {} } }
        : { ...shared, componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {}, data: {} };
      if (fixed) {
        builtinDefinitions.set(id, definition);
      } else {
        domainItems.push({
          domainId: owner.domainId,
          kind: kind.toUpperCase(),
          id,
          ownerId: owner.userId,
          name: id,
          status: "ACTIVE",
          revision: 1,
          storageVersion: "1",
          definition,
          createdAt: date.toISOString(),
          updatedAt: date.toISOString(),
        });
      }
    }
    setBuiltinProductsRegistry(
      kind === "panel" ? builtinDefinitions as never : new Map(),
      kind === "projection" ? builtinDefinitions as never : new Map(),
      date,
    );
    const rpc = vi.fn(async (url: string, init: NonNullable<Parameters<typeof fetch>[1]>) => {
      if (url.endsWith("/authorization/objects/read-ranges")) {
        const readVerb = kind === "panel" ? "VIEW" : "USE";
        expect(JSON.parse(String(init.body))).toEqual({ kind: kind.toUpperCase(), verbs: [readVerb, "EDIT"] });
        const editable = { authorId: owner.userId, objectIds: [], all: false };
        const readable = { authorId: null, objectIds: [...builtinDefinitions.keys(), ...domainItems.map(item => item.id)], all: false };
        return Response.json({ ranges: { [readVerb]: readable, EDIT: editable } });
      }
      if (url.endsWith("/internal/product-storage/list")) {
        expect(JSON.parse(String(init.body))).toMatchObject({
          domainId: owner.domainId,
          kind: kind.toUpperCase(),
          ids: expect.arrayContaining(domainItems.map(item => item.id)),
        });
        return Response.json({ items: domainItems, total: domainItems.length });
      }
      throw new Error(`Unexpected RPC URL: ${url}`);
    });
    vi.stubGlobal("fetch", rpc);
    query.mockClear().mockImplementation(async (sql: string) => {
      throw new Error(`Unexpected Postgres query: ${sql}`);
    });

    const page = await listCurrentProducts(owner, credentials, kind, { q: "", scope: "all", sort: "name", limit: 20 });

    expect(page.total).toBe(size);
    expect(page.items).toHaveLength(20);
    expect(page.nextCursor).not.toBeNull();
    expect(query).not.toHaveBeenCalled();
    expect(rpc).toHaveBeenCalledTimes(2);
  }
});
