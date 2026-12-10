import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { AffectedEntryRoot } from "@ontomato/contracts/entry-dependencies";
import { workbenchLogging } from "../../../logging/logger";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  listStoredProducts: vi.fn(),
  readAffectedEntryRoots: vi.fn(),
  deliverPendingEntryDependencyPublications: vi.fn(),
  lockProducts: vi.fn(),
  compileRegisteredPanelRoots: vi.fn(),
  removePanelDependencies: vi.fn(),
  saveBoundEntryDependencies: vi.fn(),
  deleteBoundEntryDependencies: vi.fn(),
  compileBound: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...await original<typeof import("../../../infrastructure/product-storage-client")>(),
  listStoredProducts: mocks.listStoredProducts,
}));

vi.mock("../../../infrastructure/postgres", () => ({
  qualifiedTable: (name: string) => name,
}));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (action: (client: { query: typeof mocks.query }) => unknown) => action({ query: mocks.query }),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({
  lockProducts: mocks.lockProducts,
}));
vi.mock("../entry-dependency-compiler", async original => ({
  ...await original<typeof import("../entry-dependency-compiler")>(),
  entryDependencyCompiler: () => mocks.compileBound,
}));
vi.mock("../entry-dependency-store", async original => ({
  ...await original<typeof import("../entry-dependency-store")>(),
  compileRegisteredPanelRoots: mocks.compileRegisteredPanelRoots,
  removePanelDependencies: mocks.removePanelDependencies,
  saveBoundEntryDependencies: mocks.saveBoundEntryDependencies,
  deleteBoundEntryDependencies: mocks.deleteBoundEntryDependencies,
}));
vi.mock("../entry-dependency-publication", () => ({
  readAffectedEntryRoots: mocks.readAffectedEntryRoots,
  deliverPendingEntryDependencyPublications: mocks.deliverPendingEntryDependencyPublications,
}));
vi.mock("../../app-builder/sdk", () => ({
  readCurrentAppSdkComponents: async () => ({
    version: "test",
    digest: "0".repeat(64),
    catalogue: { version: "test", components: [] },
  }),
}));

const { installRegisteredPanelDependencies, registerBuiltinProducts } = await import("../builtin-products");

function seedStartupQueries(domains: Array<{ domain_id: string; panel_ids: string[]; detail_panel_ids: string[] }>, entries: AffectedEntryRoot[]) {
  const now = new Date(0).toISOString();
  mocks.listStoredProducts.mockImplementation(async ({ kind }: { kind: string }) => {
    if (kind === "PANEL") {
      const items = domains.flatMap(d => d.panel_ids.map(id => ({
        domainId: d.domain_id,
        kind: "PANEL" as const,
        id,
        ownerId: "owner",
        name: id,
        status: "ACTIVE",
        revision: 1,
        storageVersion: "1",
        createdAt: now,
        updatedAt: now,
      })));
      return { items, total: items.length, nextCursor: null };
    }
    if (kind === "OBJECT_DETAIL") {
      const items = domains.flatMap(d => d.detail_panel_ids.map((panelId, index) => ({
        domainId: d.domain_id,
        kind: "OBJECT_DETAIL" as const,
        id: `Class${index}`,
        ownerId: "owner",
        name: `Class${index}`,
        status: "ACTIVE",
        revision: 1,
        storageVersion: "1",
        createdAt: now,
        updatedAt: now,
        definition: { panelId },
      })));
      return { items, total: items.length, nextCursor: null };
    }
    return { items: [], total: 0, nextCursor: null };
  });
  mocks.query.mockResolvedValue({ rows: [] });
  mocks.readAffectedEntryRoots.mockResolvedValue(entries);
}

describe("installRegisteredPanelDependencies", () => {
  let builtinBundle = "";
  const warnRecords: Array<{ domainId: string | null; errorName: string | null; errorCode: string | null; message: string; line: string }> = [];
  let unsubscribe = () => {};

  beforeAll(async () => {
    builtinBundle = await mkdtemp(path.join(tmpdir(), "builtin-startup-deps-"));
    const homeDir = path.join(builtinBundle, "home");
    await mkdir(homeDir);
    await writeFile(path.join(builtinBundle, "index.json"), JSON.stringify(["home"]));
    await writeFile(path.join(homeDir, "registration.json"), JSON.stringify({
      panels: [{ id: "builtin-product-home", input: { name: "Home", description: "" } }],
    }));
    await writeFile(path.join(homeDir, "panel.json"), JSON.stringify({ manifest: { state: {}, members: {} } }));
    await writeFile(path.join(homeDir, "panel.html"), "<main></main>");
    await registerBuiltinProducts(builtinBundle);
  });

  afterAll(async () => {
    if (builtinBundle) await rm(builtinBundle, { recursive: true, force: true });
  });

  beforeEach(() => {
    vi.resetAllMocks();
    mocks.deliverPendingEntryDependencyPublications.mockResolvedValue(undefined);
    warnRecords.length = 0;
    unsubscribe = workbenchLogging.subscribe(record => {
      if (record.level === "WARN" && record.module === "builtin-products") {
        warnRecords.push({
          domainId: record.domainId ?? null,
          errorName: record.errorName ?? null,
          errorCode: record.errorCode ?? null,
          message: record.message,
          line: record.line,
        });
      }
    });
  });

  afterEach(() => {
    unsubscribe();
  });

  it("isolates a broken domain panel in a savepoint, clears old dependencies, logs a warning, and compiles sibling panels", async () => {
    const brokenId = "broken-assistant";
    const healthyId = "healthy-panel";
    const reason = `Panel '${brokenId}' manifest members.newWorkflow.target references unavailable projection 'builtin-product-missing-form'`;
    seedStartupQueries(
      [{ domain_id: "domain-a", panel_ids: [brokenId, healthyId], detail_panel_ids: [] }],
      [
        { entryId: "app/broken", domainId: "domain-a", roots: { panelIds: [brokenId, "builtin-product-home"], agentIds: [] } },
        { entryId: "app/healthy", domainId: "domain-a", roots: { panelIds: [healthyId], agentIds: [] } },
      ],
    );
    mocks.compileRegisteredPanelRoots.mockImplementation(async (_client, _domainId, panelIds: Iterable<string>) => {
      const [id] = [...panelIds];
      if (id === brokenId) throw new HttpError(404, reason, "PRODUCT_UNAVAILABLE");
    });

    await expect(installRegisteredPanelDependencies()).resolves.toBeUndefined();

    expect(mocks.compileRegisteredPanelRoots).toHaveBeenCalledTimes(2);
    expect(mocks.compileRegisteredPanelRoots).toHaveBeenNthCalledWith(1, expect.anything(), "domain-a", [brokenId]);
    expect(mocks.compileRegisteredPanelRoots).toHaveBeenNthCalledWith(2, expect.anything(), "domain-a", [healthyId]);

    const savepointSql = mocks.query.mock.calls.map(([sql]) => String(sql)).filter(sql => sql.includes("SAVEPOINT"));
    expect(savepointSql).toEqual([
      "SAVEPOINT compile_registered_panel",
      "ROLLBACK TO SAVEPOINT compile_registered_panel",
      "RELEASE SAVEPOINT compile_registered_panel",
      "SAVEPOINT compile_registered_panel",
      "RELEASE SAVEPOINT compile_registered_panel",
    ]);

    expect(mocks.removePanelDependencies).toHaveBeenCalledTimes(1);
    expect(mocks.removePanelDependencies).toHaveBeenCalledWith(expect.anything(), "domain-a", "system:workbench-startup", brokenId);
    expect(warnRecords).toHaveLength(1);
    expect(warnRecords[0]).toMatchObject({
      domainId: "domain-a",
      errorName: "Error",
      errorCode: "PRODUCT_UNAVAILABLE",
    });
    expect(warnRecords[0]!.line).toContain('domainId="domain-a"');
    expect(warnRecords[0]!.line).toContain(brokenId);
    expect(warnRecords[0]!.line).toContain(reason);
    expect(mocks.deliverPendingEntryDependencyPublications).toHaveBeenCalledTimes(1);
  });

  it("isolates a broken bound domain panel root and clears its stale bound dependency row", async () => {
    const boundInputs = { item: { literal: { id: "p1", target: { projectionId: "missing-proj" } } } };
    const reason = "Panel 'bound-panel' bound state.item references unavailable projection 'missing-proj'";
    seedStartupQueries(
      [{ domain_id: "domain-a", panel_ids: ["bound-panel", "healthy-bound"], detail_panel_ids: [] }],
      [
        {
          entryId: "app/broken-bound",
          domainId: "domain-a",
          roots: {
            panelIds: ["bound-panel"],
            agentIds: [],
            boundPanelRoot: { panelId: "bound-panel", inputs: boundInputs, alsoUnbound: false },
          },
        },
        {
          entryId: "app/healthy-bound",
          domainId: "domain-a",
          roots: {
            panelIds: ["healthy-bound"],
            agentIds: [],
            boundPanelRoot: { panelId: "healthy-bound", inputs: { tab: { literal: "a" } }, alsoUnbound: false },
          },
        },
      ],
    );
    mocks.compileRegisteredPanelRoots.mockResolvedValue(undefined);
    mocks.compileBound.mockImplementation(async (panelId: string) => {
      if (panelId === "bound-panel") throw new HttpError(404, reason, "PRODUCT_UNAVAILABLE");
      return { dependencies: [{ objectType: "PANEL", objectKey: panelId, verb: "USE" }] };
    });

    await expect(installRegisteredPanelDependencies()).resolves.toBeUndefined();

    expect(mocks.deleteBoundEntryDependencies).toHaveBeenCalledWith(expect.anything(), "domain-a", "app/broken-bound");
    expect(mocks.saveBoundEntryDependencies).toHaveBeenCalledTimes(1);
    expect(mocks.saveBoundEntryDependencies).toHaveBeenCalledWith(
      expect.anything(),
      "domain-a",
      "app/healthy-bound",
      expect.objectContaining({ panelId: "healthy-bound" }),
      expect.anything(),
    );
    expect(warnRecords).toHaveLength(1);
    expect(warnRecords[0]!.line).toContain('domainId="domain-a"');
    expect(warnRecords[0]!.line).toContain("app/broken-bound");
    expect(warnRecords[0]!.line).toContain("bound-panel");
    expect(warnRecords[0]!.line).toContain(reason);
  });

  it("isolates a domain entry binding a builtin panel whose stored inputs no longer compile", async () => {
    const builtinId = "builtin-product-ontology-workflows";
    const boundInputs = { view: { literal: { id: "p1", target: { projectionId: "builtin-product-deleted-form" } } } };
    const reason = `Panel '${builtinId}' bound state.view references unavailable projection 'builtin-product-deleted-form'`;
    seedStartupQueries(
      [{ domain_id: "domain-a", panel_ids: ["healthy-panel"], detail_panel_ids: [] }],
      [
        {
          entryId: "app/legacy-builtin-bound",
          domainId: "domain-a",
          roots: {
            panelIds: [builtinId],
            agentIds: [],
            boundPanelRoot: { panelId: builtinId, inputs: boundInputs, alsoUnbound: false },
          },
        },
        {
          entryId: "app/healthy",
          domainId: "domain-a",
          roots: { panelIds: ["healthy-panel"], agentIds: [] },
        },
      ],
    );
    mocks.compileRegisteredPanelRoots.mockResolvedValue(undefined);
    mocks.compileBound.mockRejectedValue(new HttpError(404, reason, "PRODUCT_UNAVAILABLE"));

    await expect(installRegisteredPanelDependencies()).resolves.toBeUndefined();

    const savepointSql = mocks.query.mock.calls.map(([sql]) => String(sql)).filter(sql => sql.includes("SAVEPOINT"));
    expect(savepointSql).toContain("SAVEPOINT compile_bound_panel");
    expect(savepointSql).toContain("ROLLBACK TO SAVEPOINT compile_bound_panel");
    expect(mocks.deleteBoundEntryDependencies).toHaveBeenCalledWith(expect.anything(), "domain-a", "app/legacy-builtin-bound");
    expect(mocks.compileRegisteredPanelRoots).toHaveBeenCalledWith(expect.anything(), "domain-a", ["healthy-panel"]);
    expect(warnRecords).toHaveLength(1);
    expect(warnRecords[0]).toMatchObject({
      domainId: "domain-a",
      errorName: "Error",
      errorCode: "PRODUCT_UNAVAILABLE",
    });
    expect(warnRecords[0]!.line).toContain('domainId="domain-a"');
    expect(warnRecords[0]!.line).toContain("app/legacy-builtin-bound");
    expect(warnRecords[0]!.line).toContain(builtinId);
    expect(warnRecords[0]!.line).toContain(reason);
  });

  it("still fails startup on non-HttpError failures such as database connection errors", async () => {
    seedStartupQueries(
      [{ domain_id: "domain-a", panel_ids: ["panel-a"], detail_panel_ids: [] }],
      [{ entryId: "app/a", domainId: "domain-a", roots: { panelIds: ["panel-a"], agentIds: [] } }],
    );
    const dbError = new Error("Connection terminated unexpectedly");
    mocks.compileRegisteredPanelRoots.mockRejectedValue(dbError);

    await expect(installRegisteredPanelDependencies()).rejects.toBe(dbError);
    expect(mocks.removePanelDependencies).not.toHaveBeenCalled();
    expect(warnRecords).toHaveLength(0);
  });

  it("still fails startup when a builtin bound panel fails to compile", async () => {
    seedStartupQueries(
      [],
      [{
        entryId: "platform/broken",
        domainId: null,
        roots: {
          panelIds: ["builtin-product-home"],
          agentIds: [],
          boundPanelRoot: { panelId: "builtin-product-home", inputs: { tab: { literal: "x" } }, alsoUnbound: false },
        },
      }],
    );
    const err = new HttpError(404, "Panel 'builtin-product-home' references unavailable projection 'builtin-product-missing'", "PRODUCT_UNAVAILABLE");
    mocks.compileBound.mockRejectedValue(err);

    await expect(installRegisteredPanelDependencies()).rejects.toBe(err);
    expect(mocks.deleteBoundEntryDependencies).not.toHaveBeenCalled();
    expect(warnRecords).toHaveLength(0);
  });
});
