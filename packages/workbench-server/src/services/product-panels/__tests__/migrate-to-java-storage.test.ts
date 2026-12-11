import type { PoolClient } from "pg";
import type { ProductStorageMigrateItem } from "@ontomato/contracts/java-product-storage";
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  migrateProductObjectsToJavaStorage,
  PRODUCT_STORAGE_MIGRATION_VERSION,
} from "../migrate-to-java-storage";

const loggerMocks = vi.hoisted(() => ({
  info: vi.fn(),
  warn: vi.fn(),
  debug: vi.fn(),
  error: vi.fn(),
}));

vi.mock("../../../logging/logger", () => ({
  createLogger: () => loggerMocks,
}));

vi.mock("../../../infrastructure/postgres", () => ({
  getSchemaName: () => "public",
  qualifiedTable: (name: string) => `"${name}"`,
  getPostgresPool: () => {
    throw new Error("getPostgresPool should not be called directly when deps.connect is injected");
  },
}));

function validPanelDefinition(name = "Orders Panel") {
  return {
    name,
    description: "Desc",
    visibility: "domain",
    manifest: {
      state: {},
      members: {
        main: { target: { projectionId: "proj-1" } },
      },
    },
    content: {
      html: "<div>hello</div>",
    },
  };
}

function validProjectionDefinition(name = "Orders List") {
  return {
    name,
    description: "Desc",
    visibility: "domain",
    componentId: "@ontomato/sdk:ObjectList",
    inputs: {},
    outputs: {},
    config: {},
    data: {
      rows: {
        source: { type: { kind: "ObjectType", id: "Order" } },
        read: "query",
        params: {},
      },
    },
  };
}

function validComponentDefinition(id = "domain-component:comp-1") {
  return {
    name: "My Component",
    declaration: {
      componentId: id,
      role: "presentation",
      meaning: "Shows orders",
      ports: { props: [], slots: [], events: [] },
    },
    source: {
      template: "<div />",
      module: "export default {};",
    },
  };
}

function createFakeClient(options: {
  alreadyApplied?: boolean;
  presentTables?: string[];
  tableRows?: Record<string, unknown[]>;
}) {
  const queries: Array<{ sql: string; params?: unknown[] }> = [];
  const release = vi.fn();
  const client = {
    release,
    query: vi.fn(async (sql: string, params?: unknown[]) => {
      queries.push({ sql, params });
      if (sql.includes("SELECT 1 FROM \"schema_migrations\"")) {
        return { rows: options.alreadyApplied ? [{ "?column?": 1 }] : [], rowCount: options.alreadyApplied ? 1 : 0 };
      }
      if (sql.includes("FROM information_schema.tables")) {
        return { rows: (options.presentTables ?? []).map(table_name => ({ table_name })) };
      }
      if (sql.includes("FROM \"product_panels\"")) {
        return { rows: options.tableRows?.product_panels ?? [] };
      }
      if (sql.includes("FROM \"product_projections\"")) {
        return { rows: options.tableRows?.product_projections ?? [] };
      }
      if (sql.includes("FROM \"domain_components\"")) {
        return { rows: options.tableRows?.domain_components ?? [] };
      }
      if (sql.includes("FROM \"product_object_details\"")) {
        return { rows: options.tableRows?.product_object_details ?? [] };
      }
      return { rows: [], rowCount: 0 };
    }),
  };
  return { client: client as unknown as Pick<PoolClient, "query" | "release">, queries, release };
}

describe("migrateProductObjectsToJavaStorage", () => {
  beforeEach(() => {
    loggerMocks.info.mockReset();
    loggerMocks.warn.mockReset();
    loggerMocks.debug.mockReset();
    loggerMocks.error.mockReset();
  });

  it("skips immediately on repeat startup when schema_migrations already records the version", async () => {
    const { client, queries, release } = createFakeClient({ alreadyApplied: true });
    const migrateBatch = vi.fn();

    const summary = await migrateProductObjectsToJavaStorage({
      connect: async () => client,
      migrateBatch,
    });

    expect(summary.skipped).toBe(true);
    expect(migrateBatch).not.toHaveBeenCalled();
    expect(queries.some(q => q.sql.includes("DROP TABLE"))).toBe(false);
    expect(queries.some(q => q.sql.includes("pg_advisory_unlock"))).toBe(true);
    expect(release).toHaveBeenCalledTimes(1);
  });

  it("drops legacy tables and records schema_migrations marker on fresh install with no legacy tables", async () => {
    const { client, queries, release } = createFakeClient({ presentTables: [] });
    const migrateBatch = vi.fn();

    const summary = await migrateProductObjectsToJavaStorage({
      connect: async () => client,
      migrateBatch,
    });

    expect(summary).toMatchObject({
      skipped: false,
      total: 0,
      inserted: 0,
      skippedExisting: 0,
      skippedMissingDomains: [],
      corruptedItems: [],
    });
    expect(migrateBatch).not.toHaveBeenCalled();
    const dropQuery = queries.find(q => q.sql.includes("DROP TABLE IF EXISTS"));
    expect(dropQuery?.sql).toContain('"product_panels"');
    expect(dropQuery?.sql).toContain('"product_projections"');
    expect(dropQuery?.sql).toContain('"product_object_details"');
    expect(dropQuery?.sql).toContain('"domain_components"');
    expect(dropQuery?.sql).toContain('"builtin_product_panels"');
    expect(dropQuery?.sql).toContain('"builtin_product_projections"');
    expect(dropQuery?.sql).toContain('"product_publication_outbox"');
    const markerQuery = queries.find(q => q.sql.includes('INSERT INTO "schema_migrations"'));
    expect(markerQuery?.params?.[0]).toBe(PRODUCT_STORAGE_MIGRATION_VERSION);
    expect(release).toHaveBeenCalledTimes(1);
  });

  it("migrates legacy panels, projections, components, and object details in batches, then drops old tables", async () => {
    const createdAt = new Date("2026-12-01T00:00:00.000Z");
    const updatedAt = new Date("2026-12-02T00:00:00.000Z");
    const { client, queries } = createFakeClient({
      presentTables: ["product_panels", "product_projections", "domain_components", "product_object_details"],
      tableRows: {
        product_panels: [{
          domain_id: "dom-1",
          id: "panel-1",
          owner_id: "user-1",
          definition: validPanelDefinition(),
          revision: 3,
          created_at: createdAt,
          updated_at: updatedAt,
        }, {
          domain_id: "dom-1",
          id: "builtin-product-stray-panel",
          owner_id: "user-1",
          definition: validPanelDefinition(),
          revision: 1,
          created_at: createdAt,
          updated_at: updatedAt,
        }],
        product_projections: [{
          domain_id: "dom-1",
          id: "proj-1",
          owner_id: "user-1",
          definition: validProjectionDefinition(),
          revision: 2,
          created_at: createdAt,
          updated_at: updatedAt,
        }],
        domain_components: [{
          domain_id: "dom-1",
          id: "domain-component:comp-1",
          owner_id: "user-1",
          definition: validComponentDefinition(),
          revision: 1,
          created_at: createdAt,
          updated_at: updatedAt,
        }, {
          domain_id: "dom-1",
          id: "builtin-product-stray-comp",
          owner_id: "user-1",
          definition: validComponentDefinition(),
          revision: 1,
          created_at: createdAt,
          updated_at: updatedAt,
        }],
        product_object_details: [{
          domain_id: "dom-1",
          class_name: "Order",
          panel_id: "panel-1",
          updated_by: "user-2",
          updated_at: updatedAt,
        }],
      },
    });

    const migrateBatch = vi.fn(async (items: ProductStorageMigrateItem[]) => ({
      inserted: items.length,
      skippedExisting: 0,
      skippedMissingDomains: [],
    }));

    const summary = await migrateProductObjectsToJavaStorage({
      connect: async () => client,
      migrateBatch,
    });

    expect(summary).toMatchObject({
      skipped: false,
      total: 4,
      countsByKind: { PANEL: 1, PROJECTION: 1, COMPONENT: 1, OBJECT_DETAIL: 1 },
      inserted: 4,
      skippedExisting: 0,
      skippedBuiltinPrefixCount: 2,
      corruptedItems: [],
    });
    expect(migrateBatch).toHaveBeenCalledTimes(1);
    const sent = migrateBatch.mock.calls[0]![0];
    expect(sent.find((i: any) => i.kind === "PANEL")).toMatchObject({
      id: "panel-1",
      revision: 3,
      references: [{ targetKind: "PROJECTION", targetId: "proj-1", usage: "member.projection" }],
    });
    expect(sent.find((i: any) => i.kind === "PROJECTION")).toMatchObject({
      id: "proj-1",
      revision: 2,
      references: [
        { targetKind: "COMPONENT", targetId: "@ontomato/sdk:ObjectList", usage: "projection.component" },
        { targetKind: "OBJECT_TYPE", targetId: "Order", usage: "projection.object-type" },
      ],
    });
    expect(sent.find((i: any) => i.kind === "OBJECT_DETAIL")).toMatchObject({
      id: "Order",
      ownerId: "user-2",
      definition: { panelId: "panel-1" },
      references: [
        { targetKind: "OBJECT_TYPE", targetId: "Order", usage: "object-detail.object-type" },
        { targetKind: "PANEL", targetId: "panel-1", usage: "object-detail.panel" },
      ],
    });
    expect(queries.some(q => q.sql.includes("DROP TABLE IF EXISTS"))).toBe(true);
    expect(loggerMocks.info).toHaveBeenCalledTimes(1);
  });

  it("preserves corrupted legacy rows verbatim without repairing them and logs full corruptedItems summary", async () => {
    const brokenDefinition = {
      name: "Broken Panel",
      manifest: {
        members: { slot: { target: { projectionId: "proj-9" } } },
        state: {},
      },
      // Missing required `content` and `description`/`visibility` -> Zod fails
      legacyExtraFlag: true,
    };
    const { client } = createFakeClient({
      presentTables: ["product_panels"],
      tableRows: {
        product_panels: [{
          domain_id: "dom-2",
          id: "panel-broken",
          owner_id: "user-9",
          definition: brokenDefinition,
          revision: 4,
          created_at: new Date("2026-12-01T00:00:00.000Z"),
          updated_at: new Date("2026-12-02T00:00:00.000Z"),
        }],
      },
    });
    const migrateBatch = vi.fn(async (items: ProductStorageMigrateItem[]) => ({
      inserted: items.length,
      skippedExisting: 0,
      skippedMissingDomains: [],
    }));

    const summary = await migrateProductObjectsToJavaStorage({
      connect: async () => client,
      migrateBatch,
    });

    expect(summary.corruptedItems).toHaveLength(1);
    expect(summary.corruptedItems[0]).toMatchObject({
      domainId: "dom-2",
      kind: "PANEL",
      id: "panel-broken",
    });
    expect(summary.corruptedItems[0]!.reason.length).toBeGreaterThan(0);

    const sentItem = migrateBatch.mock.calls[0]![0]![0]!;
    // Verbatim definition preserved (not repaired or fabricated)
    expect(sentItem.definition).toEqual(brokenDefinition);
    // Best-effort reference edges still extracted
    expect(sentItem.references).toEqual([
      { targetKind: "PROJECTION", targetId: "proj-9", usage: "member.projection" },
    ]);
    // Both per-row warn and summary warn logged with troubleshooting IDs/counts in message
    expect(loggerMocks.warn).toHaveBeenCalledTimes(2);
    expect(loggerMocks.warn.mock.calls[0]![0]).toContain("domainId=dom-2 kind=PANEL id=panel-broken");
    expect(loggerMocks.warn.mock.calls[1]![0]).toContain("corrupted=1");
  });

  it("aborts startup without dropping legacy tables or writing schema_migrations when Java migrate fails", async () => {
    const { client, queries, release } = createFakeClient({
      presentTables: ["product_panels"],
      tableRows: {
        product_panels: [{
          domain_id: "dom-1",
          id: "panel-1",
          owner_id: "user-1",
          definition: validPanelDefinition(),
          revision: 1,
          created_at: new Date("2026-12-01T00:00:00.000Z"),
          updated_at: new Date("2026-12-02T00:00:00.000Z"),
        }],
      },
    });

    const migrateBatch = vi.fn().mockRejectedValue(new Error("Java storage 503"));

    await expect(migrateProductObjectsToJavaStorage({
      connect: async () => client,
      migrateBatch,
    })).rejects.toThrow("Java storage 503");

    expect(queries.some(q => q.sql.includes("DROP TABLE"))).toBe(false);
    expect(queries.some(q => q.sql.includes('INSERT INTO "schema_migrations"'))).toBe(false);
    expect(queries.some(q => q.sql.includes("pg_advisory_unlock"))).toBe(true);
    expect(release).toHaveBeenCalledTimes(1);
  });
});
