import { describe, expect, it, vi } from "vitest";
import { migrateOwnedResourcesToJava } from "../owner-app-migration";

function fakePool(handlers: {
  regclass: string | null;
  rows?: Array<{ domain_id: string; kind: "panel" | "projection"; resource_id: string; app_id: string }>;
  remainingAfterDelete?: number;
}) {
  const queries: Array<{ sql: string; params?: unknown[] }> = [];
  let deletedIds = 0;
  const rows = handlers.rows ?? [];
  const pool = {
    query: vi.fn(async (sql: string, params?: unknown[]) => {
      queries.push({ sql, params });
      if (sql.includes("to_regclass")) {
        return { rows: [{ exists: handlers.regclass }] };
      }
      if (sql.includes("SELECT domain_id, kind, resource_id, app_id")) {
        return { rows };
      }
      if (sql.startsWith("DELETE FROM")) {
        const ids = (params?.[2] as string[] | undefined) ?? [];
        deletedIds += ids.length;
        return { rows: [] };
      }
      if (sql.includes("SELECT count(*)::int AS remaining")) {
        const remaining = handlers.remainingAfterDelete ?? Math.max(0, rows.length - deletedIds);
        return { rows: [{ remaining }] };
      }
      if (sql.startsWith("DROP TABLE")) {
        return { rows: [] };
      }
      throw new Error(`Unexpected SQL: ${sql}`);
    }),
  };
  return { pool, queries };
}

describe("migrateOwnedResourcesToJava", () => {
  it("returns already_retired without calling Java when legacy table is absent", async () => {
    const { pool } = fakePool({ regclass: null });
    const migrate = vi.fn();
    const summary = await migrateOwnedResourcesToJava({
      query: () => pool as never,
      migrate,
    });
    expect(summary).toEqual({ status: "already_retired" });
    expect(migrate).not.toHaveBeenCalled();
  });

  it("migrates rows via Java, deletes resolved rows, and drops table only when remaining is 0", async () => {
    const { pool, queries } = fakePool({
      regclass: "public.app_builder_owned_resources",
      rows: [
        { domain_id: "d1", kind: "panel", resource_id: "p1", app_id: "app-1" },
        { domain_id: "d1", kind: "projection", resource_id: "pr1", app_id: "app-1" },
        { domain_id: "d1", kind: "panel", resource_id: "p-orphan", app_id: "app-deleted" },
      ],
    });
    const migrate = vi.fn(async () => ({
      outcomes: [
        { kind: "PANEL" as const, id: "p1", appId: "app-1", status: "MIGRATED" as const, existingOwnerAppId: "app-1" },
        { kind: "PROJECTION" as const, id: "pr1", appId: "app-1", status: "ALREADY_MATCHED" as const, existingOwnerAppId: "app-1" },
        { kind: "PANEL" as const, id: "p-orphan", appId: "app-deleted", status: "ORPHANED" as const, existingOwnerAppId: null },
      ],
    }));

    const summary = await migrateOwnedResourcesToJava({
      query: () => pool as never,
      migrate,
    });

    expect(summary).toEqual({ status: "retired", migrated: 1, alreadyMatched: 1, orphaned: 1 });
    expect(migrate).toHaveBeenCalledWith({
      domainId: "d1",
      items: [
        { kind: "PANEL", id: "p1", appId: "app-1" },
        { kind: "PROJECTION", id: "pr1", appId: "app-1" },
        { kind: "PANEL", id: "p-orphan", appId: "app-deleted" },
      ],
    });
    expect(queries.some(q => q.sql.startsWith("DROP TABLE"))).toBe(true);
  });

  it("retains conflicting rows and does not drop the legacy table when Java reports a conflict", async () => {
    const { pool, queries } = fakePool({
      regclass: "public.app_builder_owned_resources",
      rows: [
        { domain_id: "d1", kind: "panel", resource_id: "p1", app_id: "app-1" },
        { domain_id: "d1", kind: "panel", resource_id: "p-conflict", app_id: "app-1" },
      ],
    });
    const migrate = vi.fn(async () => ({
      outcomes: [
        { kind: "PANEL" as const, id: "p1", appId: "app-1", status: "MIGRATED" as const, existingOwnerAppId: "app-1" },
        { kind: "PANEL" as const, id: "p-conflict", appId: "app-1", status: "CONFLICT" as const, existingOwnerAppId: "app-2" },
      ],
    }));

    const summary = await migrateOwnedResourcesToJava({
      query: () => pool as never,
      migrate,
    });

    expect(summary).toEqual({
      status: "conflicts_retained",
      migrated: 1,
      alreadyMatched: 0,
      orphaned: 0,
      conflicts: 1,
      remaining: 1,
    });
    const deleteCall = queries.find(q => q.sql.startsWith("DELETE FROM"));
    expect(deleteCall?.params).toEqual(["d1", ["panel"], ["p1"]]);
    expect(queries.some(q => q.sql.startsWith("DROP TABLE"))).toBe(false);
  });
});
