import { domainComponentInputSchema } from "@ontomato/contracts/domain-components";
import type {
  GovernedProductKind,
  ProductStorageMigrateItem,
  ProductStorageSkippedDomainItem,
} from "@ontomato/contracts/java-product-storage";
import { productPanelInputSchema, productProjectionInputSchema } from "@ontomato/contracts/product-panels";
import { BUILTIN_PRODUCT_ID_PREFIX } from "@ontomato/contracts/product-record-id";
import {
  extractDomainComponentReferenceEdges,
  extractObjectDetailReferenceEdges,
  extractPanelReferenceEdges,
  extractProjectionReferenceEdges,
} from "@ontomato/contracts/product-reference-edges";
import type { PoolClient } from "pg";
import { getPostgresPool, getSchemaName, qualifiedTable } from "../../infrastructure/postgres";
import { migrateStoredProducts } from "../../infrastructure/product-storage-client";
import { createLogger } from "../../logging/logger";
import { panelDefinitionProblem } from "./definition-diagnostics";
import { storedPanelAuthoringDefinition } from "./entry-dependency-compiler";

export const PRODUCT_STORAGE_MIGRATION_VERSION = "20261210-migrate-product-objects-to-java";
const PRODUCT_STORAGE_MIGRATION_NAME = "migrate governed product objects to Java unified storage";
const PRODUCT_STORAGE_MIGRATION_LOCK_KEY = "data-agent:migrate-product-objects-to-java";
const MIGRATION_BATCH_SIZE = 200;

const LEGACY_SOURCE_TABLES = [
  "product_panels",
  "product_projections",
  "product_object_details",
  "domain_components",
] as const;

const LEGACY_TABLES_TO_DROP = [
  "product_panels",
  "product_projections",
  "product_object_details",
  "domain_components",
  "builtin_product_panels",
  "builtin_product_projections",
  "product_publication_outbox",
] as const;

const logger = createLogger("migrate-to-java-storage");

export interface CorruptedMigrationItem {
  domainId: string;
  kind: GovernedProductKind;
  id: string;
  reason: string;
}

export interface ProductStorageMigrationSummary {
  skipped: boolean;
  total: number;
  countsByKind: Record<"PANEL" | "PROJECTION" | "COMPONENT" | "OBJECT_DETAIL", number>;
  inserted: number;
  skippedExisting: number;
  skippedBuiltinPrefixCount: number;
  skippedMissingDomains: ProductStorageSkippedDomainItem[];
  corruptedItems: CorruptedMigrationItem[];
}

interface LegacyProductRow {
  domain_id: string;
  id: string;
  owner_id: string;
  definition: unknown;
  revision: number;
  created_at: Date | string;
  updated_at: Date | string;
}

interface LegacyObjectDetailRow {
  domain_id: string;
  class_name: string;
  panel_id: string;
  updated_by: string;
  updated_at: Date | string;
}

function toIsoTimestamp(value: Date | string | null | undefined): string {
  if (value instanceof Date) return value.toISOString();
  if (typeof value === "string" && value.trim().length > 0) {
    const parsed = new Date(value);
    if (!Number.isNaN(parsed.getTime())) return parsed.toISOString();
  }
  return new Date().toISOString();
}

function asDefinitionObject(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function bestEffortName(definition: Record<string, unknown>): string {
  return typeof definition.name === "string" ? definition.name : "";
}

function normalizeOwnerId(ownerId: string | null | undefined): string {
  const trimmed = typeof ownerId === "string" ? ownerId.trim() : "";
  return trimmed.length > 0 ? trimmed : "system:migration";
}

function normalizeRevision(revision: number | string | null | undefined): number {
  const numeric = Number(revision);
  return Number.isInteger(numeric) && numeric >= 1 ? numeric : 1;
}

function validateAndBuildItem(
  kind: "PANEL" | "PROJECTION" | "COMPONENT",
  row: LegacyProductRow,
  corruptedItems: CorruptedMigrationItem[],
): ProductStorageMigrateItem {
  const rawObject = asDefinitionObject(row.definition);
  const definition: Record<string, unknown> = rawObject ?? { __corruptedRawDefinition: row.definition ?? null };
  let reason: string | undefined;

  if (!rawObject) {
    reason = "Stored definition is not a JSON object.";
  } else if (kind === "PANEL") {
    const parsed = productPanelInputSchema.safeParse(storedPanelAuthoringDefinition(rawObject));
    if (!parsed.success) {
      reason = panelDefinitionProblem(parsed.error, "Panel definition");
    }
  } else if (kind === "PROJECTION") {
    const parsed = productProjectionInputSchema.safeParse(rawObject);
    if (!parsed.success) {
      reason = panelDefinitionProblem(parsed.error, "Projection definition");
    }
  } else {
    const { visibility: _legacyVisibility, ...withoutVisibility } = rawObject;
    const parsed = domainComponentInputSchema.safeParse(withoutVisibility);
    if (!parsed.success) {
      reason = panelDefinitionProblem(parsed.error, "Domain component definition");
    }
  }

  if (reason !== undefined) {
    const entry: CorruptedMigrationItem = { domainId: row.domain_id, kind, id: row.id, reason };
    corruptedItems.push(entry);
    logger.warn(
      `Preserving damaged stored product record verbatim during migration to Java storage domainId=${entry.domainId} kind=${entry.kind} id=${entry.id} reason=${entry.reason}`,
    );
  }

  const references = kind === "PANEL"
    ? extractPanelReferenceEdges(definition)
    : kind === "PROJECTION"
      ? extractProjectionReferenceEdges(definition)
      : extractDomainComponentReferenceEdges(definition);

  return {
    domainId: row.domain_id,
    kind,
    id: row.id,
    ownerId: normalizeOwnerId(row.owner_id),
    name: bestEffortName(definition),
    status: "ACTIVE",
    revision: normalizeRevision(row.revision),
    definition,
    createdAt: toIsoTimestamp(row.created_at),
    updatedAt: toIsoTimestamp(row.updated_at),
    references,
  };
}

function buildObjectDetailItem(
  row: LegacyObjectDetailRow,
  corruptedItems: CorruptedMigrationItem[],
): ProductStorageMigrateItem {
  const className = typeof row.class_name === "string" ? row.class_name : "";
  const panelId = typeof row.panel_id === "string" ? row.panel_id : "";
  if (!className.trim() || !panelId.trim()) {
    const entry: CorruptedMigrationItem = {
      domainId: row.domain_id,
      kind: "OBJECT_DETAIL",
      id: className || "(empty)",
      reason: "Stored object detail mapping has an empty class_name or panel_id.",
    };
    corruptedItems.push(entry);
    logger.warn(
      `Preserving damaged object detail mapping verbatim during migration to Java storage domainId=${entry.domainId} id=${entry.id} reason=${entry.reason}`,
    );
  }
  const timestamp = toIsoTimestamp(row.updated_at);
  return {
    domainId: row.domain_id,
    kind: "OBJECT_DETAIL",
    id: className,
    ownerId: normalizeOwnerId(row.updated_by),
    name: className,
    status: "ACTIVE",
    revision: 1,
    definition: { panelId },
    createdAt: timestamp,
    updatedAt: timestamp,
    references: extractObjectDetailReferenceEdges(className, panelId),
  };
}

async function isMigrationApplied(client: Pick<PoolClient, "query">): Promise<boolean> {
  const result = await client.query(
    `SELECT 1 FROM ${qualifiedTable("schema_migrations")} WHERE version = $1 LIMIT 1`,
    [PRODUCT_STORAGE_MIGRATION_VERSION],
  );
  return (result.rowCount ?? result.rows.length) > 0;
}

async function existingLegacyTables(client: Pick<PoolClient, "query">): Promise<Set<string>> {
  const { rows } = await client.query<{ table_name: string }>(
    `SELECT table_name FROM information_schema.tables
     WHERE table_schema = $1 AND table_name = ANY($2::text[])`,
    [getSchemaName(), [...LEGACY_SOURCE_TABLES]],
  );
  return new Set(rows.map(row => row.table_name));
}

export interface MigrateProductObjectsDependencies {
  connect(): Promise<Pick<PoolClient, "query" | "release">>;
  migrateBatch(items: ProductStorageMigrateItem[]): ReturnType<typeof migrateStoredProducts>;
}

const defaultDependencies: MigrateProductObjectsDependencies = {
  connect: () => getPostgresPool().connect(),
  migrateBatch: items => migrateStoredProducts({ items }),
};

/**
 * One-time startup migration moving legacy Workbench PG product tables into Java unified storage,
 * then dropping the 6 legacy PG tables and recording the migration marker in one transaction.
 */
export async function migrateProductObjectsToJavaStorage(
  deps: MigrateProductObjectsDependencies = defaultDependencies,
): Promise<ProductStorageMigrationSummary> {
  const client = await deps.connect();
  const countsByKind: ProductStorageMigrationSummary["countsByKind"] = {
    PANEL: 0,
    PROJECTION: 0,
    COMPONENT: 0,
    OBJECT_DETAIL: 0,
  };
  const corruptedItems: CorruptedMigrationItem[] = [];
  const skippedMissingDomains: ProductStorageSkippedDomainItem[] = [];
  let inserted = 0;
  let skippedExisting = 0;
  let skippedBuiltinPrefixCount = 0;

  await client.query("SELECT pg_advisory_lock(hashtext($1::text))", [PRODUCT_STORAGE_MIGRATION_LOCK_KEY]);
  try {
    if (await isMigrationApplied(client)) {
      logger.debug(
        `Product object migration to Java storage already applied; skipping version=${PRODUCT_STORAGE_MIGRATION_VERSION}`,
      );
      return {
        skipped: true,
        total: 0,
        countsByKind,
        inserted: 0,
        skippedExisting: 0,
        skippedBuiltinPrefixCount: 0,
        skippedMissingDomains,
        corruptedItems,
      };
    }

    const present = await existingLegacyTables(client);
    const items: ProductStorageMigrateItem[] = [];

    if (present.has("product_panels")) {
      const { rows } = await client.query<LegacyProductRow>(
        `SELECT domain_id, id, owner_id, definition, revision, created_at, updated_at
         FROM ${qualifiedTable("product_panels")}
         ORDER BY domain_id, id`,
      );
      for (const row of rows) {
        if (typeof row.id === "string" && row.id.startsWith(BUILTIN_PRODUCT_ID_PREFIX)) {
          skippedBuiltinPrefixCount += 1;
          continue;
        }
        items.push(validateAndBuildItem("PANEL", row, corruptedItems));
        countsByKind.PANEL += 1;
      }
    }

    if (present.has("product_projections")) {
      const { rows } = await client.query<LegacyProductRow>(
        `SELECT domain_id, id, owner_id, definition, revision, created_at, updated_at
         FROM ${qualifiedTable("product_projections")}
         ORDER BY domain_id, id`,
      );
      for (const row of rows) {
        if (typeof row.id === "string" && row.id.startsWith(BUILTIN_PRODUCT_ID_PREFIX)) {
          skippedBuiltinPrefixCount += 1;
          continue;
        }
        items.push(validateAndBuildItem("PROJECTION", row, corruptedItems));
        countsByKind.PROJECTION += 1;
      }
    }

    if (present.has("domain_components")) {
      const { rows } = await client.query<LegacyProductRow>(
        `SELECT domain_id, id, owner_id, definition, revision, created_at, updated_at
         FROM ${qualifiedTable("domain_components")}
         ORDER BY domain_id, id`,
      );
      for (const row of rows) {
        if (typeof row.id === "string" && row.id.startsWith(BUILTIN_PRODUCT_ID_PREFIX)) {
          skippedBuiltinPrefixCount += 1;
          continue;
        }
        items.push(validateAndBuildItem("COMPONENT", row, corruptedItems));
        countsByKind.COMPONENT += 1;
      }
    }

    if (present.has("product_object_details")) {
      const { rows } = await client.query<LegacyObjectDetailRow>(
        `SELECT domain_id, class_name, panel_id, updated_by, updated_at
         FROM ${qualifiedTable("product_object_details")}
         ORDER BY domain_id, class_name`,
      );
      for (const row of rows) {
        items.push(buildObjectDetailItem(row, corruptedItems));
        countsByKind.OBJECT_DETAIL += 1;
      }
    }

    for (let offset = 0; offset < items.length; offset += MIGRATION_BATCH_SIZE) {
      const batch = items.slice(offset, offset + MIGRATION_BATCH_SIZE);
      const response = await deps.migrateBatch(batch);
      inserted += response.inserted;
      skippedExisting += response.skippedExisting;
      skippedMissingDomains.push(...response.skippedMissingDomains);
    }

    const dropList = LEGACY_TABLES_TO_DROP.map(tableName => qualifiedTable(tableName)).join(", ");
    await client.query("BEGIN");
    try {
      await client.query(`DROP TABLE IF EXISTS ${dropList}`);
      await client.query(
        `INSERT INTO ${qualifiedTable("schema_migrations")} (version, name, applied_at)
         VALUES ($1, $2, NOW()) ON CONFLICT (version) DO NOTHING`,
        [PRODUCT_STORAGE_MIGRATION_VERSION, PRODUCT_STORAGE_MIGRATION_NAME],
      );
      await client.query("COMMIT");
    } catch (error) {
      await client.query("ROLLBACK");
      throw error;
    }

    const summary: ProductStorageMigrationSummary = {
      skipped: false,
      total: items.length,
      countsByKind,
      inserted,
      skippedExisting,
      skippedBuiltinPrefixCount,
      skippedMissingDomains,
      corruptedItems,
    };

    const summaryText = `version=${PRODUCT_STORAGE_MIGRATION_VERSION} total=${summary.total} panels=${summary.countsByKind.PANEL} projections=${summary.countsByKind.PROJECTION} components=${summary.countsByKind.COMPONENT} objectDetails=${summary.countsByKind.OBJECT_DETAIL} inserted=${summary.inserted} skippedExisting=${summary.skippedExisting} skippedBuiltinPrefix=${summary.skippedBuiltinPrefixCount} skippedMissingDomains=${summary.skippedMissingDomains.length} corrupted=${summary.corruptedItems.length}`;
    if (summary.corruptedItems.length > 0) {
      logger.warn(
        `Migrated governed product objects to Java unified storage with damaged stored records preserved ${summaryText}`,
      );
    } else {
      logger.info(`Migrated governed product objects to Java unified storage ${summaryText}`);
    }
    return summary;
  } finally {
    await client.query("SELECT pg_advisory_unlock(hashtext($1::text))", [PRODUCT_STORAGE_MIGRATION_LOCK_KEY]).catch(() => {});
    client.release();
  }
}
