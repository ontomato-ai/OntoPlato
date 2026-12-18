import { afterEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { BackendResponseError, BackendUnavailableError } from "../../../utils/backend-client";
import { migrateOwnedResourcesToJava, startOwnerAppMigration } from "../owner-app-migration";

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

  it("migrates rows via Java, deletes MIGRATED/ALREADY_MATCHED rows, and drops table only when remaining is 0", async () => {
    const { pool, queries } = fakePool({
      regclass: "public.app_builder_owned_resources",
      rows: [
        { domain_id: "d1", kind: "panel", resource_id: "p1", app_id: "app-1" },
        { domain_id: "d1", kind: "projection", resource_id: "pr1", app_id: "app-1" },
      ],
    });
    const migrate = vi.fn(async () => ({
      outcomes: [
        { kind: "PANEL" as const, id: "p1", appId: "app-1", status: "MIGRATED" as const, existingOwnerAppId: "app-1" },
        { kind: "PROJECTION" as const, id: "pr1", appId: "app-1", status: "ALREADY_MATCHED" as const, existingOwnerAppId: "app-1" },
      ],
    }));

    const summary = await migrateOwnedResourcesToJava({
      query: () => pool as never,
      migrate,
    });

    expect(summary).toEqual({ status: "retired", migrated: 1, alreadyMatched: 1, orphaned: 0 });
    expect(migrate).toHaveBeenCalledWith({
      domainId: "d1",
      items: [
        { kind: "PANEL", id: "p1", appId: "app-1" },
        { kind: "PROJECTION", id: "pr1", appId: "app-1" },
      ],
    });
    expect(queries.some(q => q.sql.startsWith("DROP TABLE"))).toBe(true);
  });

  it("retains ORPHANED rows in the legacy table and does not drop the table", async () => {
    const { pool, queries } = fakePool({
      regclass: "public.app_builder_owned_resources",
      rows: [
        { domain_id: "d1", kind: "panel", resource_id: "p1", app_id: "app-1" },
        { domain_id: "d1", kind: "panel", resource_id: "p-orphan", app_id: "app-deleted" },
      ],
    });
    const migrate = vi.fn(async () => ({
      outcomes: [
        { kind: "PANEL" as const, id: "p1", appId: "app-1", status: "MIGRATED" as const, existingOwnerAppId: "app-1" },
        { kind: "PANEL" as const, id: "p-orphan", appId: "app-deleted", status: "ORPHANED" as const, existingOwnerAppId: null },
      ],
    }));

    const summary = await migrateOwnedResourcesToJava({
      query: () => pool as never,
      migrate,
    });

    expect(summary).toEqual({
      status: "retained",
      migrated: 1,
      alreadyMatched: 0,
      orphaned: 1,
      conflicts: 0,
      remaining: 1,
    });
    const deleteCall = queries.find(q => q.sql.startsWith("DELETE FROM"));
    expect(deleteCall?.params).toEqual(["d1", ["panel"], ["p1"]]);
    expect(queries.some(q => q.sql.startsWith("DROP TABLE"))).toBe(false);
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
      status: "retained",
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

describe("startOwnerAppMigration", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("stops retrying immediately on non-transient 4xx or schema contract errors", async () => {
    vi.useFakeTimers();
    const run4xx = vi.fn(async () => {
      throw new BackendResponseError(400, JSON.stringify({ code: "INVALID_REQUEST", message: "Bad request" }));
    });
    const stop4xx = startOwnerAppMigration({ run: run4xx, retryMs: 100 });
    await vi.advanceTimersByTimeAsync(500);
    stop4xx();
    expect(run4xx).toHaveBeenCalledTimes(1);

    const runZod = vi.fn(async () => {
      throw new z.ZodError([]);
    });
    const stopZod = startOwnerAppMigration({ run: runZod, retryMs: 100 });
    await vi.advanceTimersByTimeAsync(500);
    stopZod();
    expect(runZod).toHaveBeenCalledTimes(1);
  });

  it("retries transient unavailability and 5xx errors until migration completes", async () => {
    vi.useFakeTimers();
    let attempt = 0;
    const run = vi.fn(async () => {
      attempt++;
      if (attempt === 1) throw new BackendUnavailableError("migrate-owner-apps");
      if (attempt === 2) throw new BackendResponseError(503, "Service Unavailable");
      return { status: "already_retired" as const };
    });
    const stop = startOwnerAppMigration({ run, retryMs: 100 });
    await vi.advanceTimersByTimeAsync(500);
    stop();
    expect(run).toHaveBeenCalledTimes(3);
  });
});
