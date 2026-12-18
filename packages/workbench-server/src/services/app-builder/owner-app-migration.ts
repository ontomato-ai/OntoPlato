import type { ProductStorageMigrateOwnerAppsItem } from "@ontomato/contracts/java-product-storage";
import { getPostgresPool as db, qualifiedTable as t } from "../../infrastructure/postgres";
import { migrateStoredProductOwnerApps } from "../../infrastructure/product-storage-client";
import { createLogger } from "../../logging/logger";
import { BackendUnavailableError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";

const logger = createLogger("app-builder:owner-app-migration");
const BATCH_SIZE = 200;
const RETRY_MS = 30_000;

interface LegacyOwnedRow {
  domain_id: string;
  kind: "panel" | "projection";
  resource_id: string;
  app_id: string;
}

export type OwnerAppMigrationSummary =
  | { status: "already_retired" }
  | { status: "retired"; migrated: number; alreadyMatched: number; orphaned: number }
  | { status: "retained"; migrated: number; alreadyMatched: number; orphaned: number; conflicts: number; remaining: number };

/**
 * Controlled one-way migration of legacy `app_builder_owned_resources` rows into Java
 * `governed_product_object.owner_app_id`.
 * - Each row is handed off to Java for same-domain & kind verification.
 * - Only `MIGRATED` and `ALREADY_MATCHED` rows are deleted from the legacy table.
 * - Any `CONFLICT` or `ORPHANED` row is retained intact; the legacy table is dropped ONLY once remaining rows === 0.
 */
export async function migrateOwnedResourcesToJava(deps?: {
  query?: typeof db;
  migrate?: typeof migrateStoredProductOwnerApps;
}): Promise<OwnerAppMigrationSummary> {
  const pool = (deps?.query ?? db)();
  const migrate = deps?.migrate ?? migrateStoredProductOwnerApps;
  const legacyTable = t("app_builder_owned_resources");

  const reg = await pool.query<{ exists: string | null }>(`SELECT to_regclass($1) AS exists`, [legacyTable]);
  if (!reg.rows[0]?.exists) {
    return { status: "already_retired" };
  }

  const { rows } = await pool.query<LegacyOwnedRow>(
    `SELECT domain_id, kind, resource_id, app_id
     FROM ${legacyTable}
     ORDER BY domain_id, kind, resource_id`,
  );

  const byDomain = new Map<string, LegacyOwnedRow[]>();
  for (const row of rows) {
    const list = byDomain.get(row.domain_id);
    if (list) list.push(row);
    else byDomain.set(row.domain_id, [row]);
  }

  let migrated = 0;
  let alreadyMatched = 0;
  let orphaned = 0;
  let conflicts = 0;

  for (const [domainId, domainRows] of byDomain) {
    for (let offset = 0; offset < domainRows.length; offset += BATCH_SIZE) {
      const slice = domainRows.slice(offset, offset + BATCH_SIZE);
      const items: ProductStorageMigrateOwnerAppsItem[] = slice.map(row => ({
        kind: row.kind === "panel" ? "PANEL" : "PROJECTION",
        id: row.resource_id,
        appId: row.app_id,
      }));
      const response = await migrate({ domainId, items });
      const resolvedRows: Array<{ kind: "panel" | "projection"; resourceId: string }> = [];
      for (const outcome of response.outcomes) {
        const legacyKind = outcome.kind === "PANEL" ? "panel" : "projection";
        if (outcome.status === "MIGRATED") {
          migrated++;
          resolvedRows.push({ kind: legacyKind, resourceId: outcome.id });
        } else if (outcome.status === "ALREADY_MATCHED") {
          alreadyMatched++;
          resolvedRows.push({ kind: legacyKind, resourceId: outcome.id });
        } else if (outcome.status === "ORPHANED") {
          orphaned++;
          logger.warn(
            `Retaining orphaned legacy app ownership row domainId=${domainId} kind=${legacyKind} id=${outcome.id} legacyAppId=${outcome.appId} reason=${outcome.reason ?? "missing_target"}`,
          );
        } else {
          conflicts++;
          logger.error(
            `Retaining conflicting legacy app ownership row domainId=${domainId} kind=${legacyKind} id=${outcome.id} legacyAppId=${outcome.appId} existingOwnerAppId=${outcome.existingOwnerAppId ?? "null"}`,
          );
        }
      }
      if (resolvedRows.length > 0) {
        const kinds = resolvedRows.map(r => r.kind);
        const ids = resolvedRows.map(r => r.resourceId);
        await pool.query(
          `DELETE FROM ${legacyTable} AS legacy
           USING unnest($2::text[], $3::text[]) AS resolved(kind, resource_id)
           WHERE legacy.domain_id = $1
             AND legacy.kind = resolved.kind
             AND legacy.resource_id = resolved.resource_id`,
          [domainId, kinds, ids],
        );
      }
    }
  }

  const remainingResult = await pool.query<{ remaining: number }>(
    `SELECT count(*)::int AS remaining FROM ${legacyTable}`,
  );
  const remaining = remainingResult.rows[0]?.remaining ?? 0;
  if (remaining === 0) {
    await pool.query(`DROP TABLE ${legacyTable}`);
    logger.info(
      `Retired app_builder_owned_resources migrated=${migrated} alreadyMatched=${alreadyMatched} orphaned=${orphaned}`,
    );
    return { status: "retired", migrated, alreadyMatched, orphaned };
  }

  logger.warn(
    `Retained app_builder_owned_resources with remaining=${remaining} conflicts=${conflicts} orphaned=${orphaned} migrated=${migrated} alreadyMatched=${alreadyMatched}`,
  );
  return { status: "retained", migrated, alreadyMatched, orphaned, conflicts, remaining };
}

function isTransientStartupError(error: unknown): boolean {
  if (error instanceof BackendUnavailableError) return true;
  if (error instanceof HttpError) return error.status === 502 || error.status === 503 || error.status === 504;
  return false;
}

let migrationTimer: ReturnType<typeof setInterval> | null = null;
let migrationInFlight = false;

function stopMigrationTimer(): void {
  if (migrationTimer) {
    clearInterval(migrationTimer);
    migrationTimer = null;
  }
}

/** Runs the one-way owner_app_id migration at startup, retrying only transient startup unavailability errors. */
export function startOwnerAppMigration(deps?: {
  run?: () => Promise<OwnerAppMigrationSummary>;
  retryMs?: number;
}): () => void {
  if (migrationTimer) return stopMigrationTimer;
  const run = deps?.run ?? (() => migrateOwnedResourcesToJava());
  const runOnce = async () => {
    if (migrationInFlight) return;
    migrationInFlight = true;
    try {
      await run();
      stopMigrationTimer();
    } catch (error) {
      const err = error instanceof Error ? error : new Error(String(error));
      if (isTransientStartupError(error)) {
        logger.warn("Owner-app migration deferred; will retry when Java product storage is reachable", err);
      } else {
        stopMigrationTimer();
        logger.error("Owner-app migration failed with non-transient error; stopping retries", err);
      }
    } finally {
      migrationInFlight = false;
    }
  };
  migrationTimer = setInterval(() => void runOnce(), deps?.retryMs ?? RETRY_MS);
  migrationTimer.unref?.();
  void runOnce();
  return stopMigrationTimer;
}
