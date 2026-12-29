import { ensurePersonalBoardsSchema } from "./20261218-personal-boards/schema";
import { ensurePanelOperationsSchema } from "./20261118-panel-operations/schema";
import { ensurePanelOperationUploadsSchema } from "./20261122-panel-operation-uploads/schema";
import { ensureBusinessDefinitionsSchema } from "./20261119-business-definitions/schema";
import { ensureProductPanelsSchema } from "./20261118-product-panels/schema";
import { ensureAppBuilderProjectsSchema } from "./20261125-app-builder-projects/schema";
import { ensureApplicationAssetsSchema } from "./20261130-application-assets/schema";
import { ensureApplicationFilesSchema } from "./20261215-application-files/schema";
import { ensureAgentSessionStatesSchema } from "./20261218-agent-session-states/schema";
import { ensureAuditComplianceSchema } from "./20261226-audit-compliance/schema";
import { ensureWorkspacesSchema } from "./20261109-workspaces/schema";
import { ensurePlatformHomeSchema } from "./20261111-platform-home/schema";
import {
  PLATFORM_HOME_FAVORITES_NAME,
  PLATFORM_HOME_FAVORITES_V2_NAME,
  PLATFORM_HOME_FAVORITES_V2_VERSION,
  PLATFORM_HOME_FAVORITES_VERSION,
  migratePlatformHomeFavorites,
  migratePlatformHomeWorkspaceFavoritesV2,
} from "./20261125-platform-home-favorites/migration";
import { ensurePlatformEventCursorSchema } from "./20261103-platform-events/schema";
import { ensureAssistantSchema } from "./20261028-assistant/schema";
const MIGRATION_LOCK_KEY = "data-agent:postgres-business-migrations";
import { ensureAnalysisHarnessLinks } from "./20260923-analysis-harness-links/schema";
import {
  PRESENTATION_CONTRACT_NAME,
  PRESENTATION_CONTRACT_VERSION,
  ensurePresentationContractSchema,
  migratePresentationContract,
} from "./20260908-presentation-contract/migration";
import { createLogger } from "../../logging/logger.js";
import { tApp } from "../../i18n/index.js";
import { qualifiedTable } from "../postgres.js";
import type { QueryableClient } from "./helpers.js";
import {
  BUSINESS_STORAGE_V1_NAME,
  BUSINESS_STORAGE_V1_VERSION,
  migrateBusinessStorageV1,
  syncThreadMetadataLastRequestSeq,
} from "./20260625-business-storage-v1/migration.js";
import { syncAnalysisTaskArtifacts } from "./20260625-business-storage-v1/analysis-task-snapshots.js";
import { ensureBusinessStorageV1Schema } from "./20260625-business-storage-v1/schema.js";
import { ensureCoreSchemaBaseline } from "./20260827-core-schema-baseline/schema.js";
import {
  ABC_REFERENCE_STORAGE_NAME,
  ABC_REFERENCE_STORAGE_VERSION,
  migrateAbcReferenceStorage,
} from "./20260724-abc-reference-storage/migration.js";
import {
  REPORT_AUTHORITY_SPLIT_NAME,
  REPORT_AUTHORITY_SPLIT_VERSION,
  migrateReportAuthorityScheduleSplit,
} from "./20260828-report-authority-schedule-split/migration.js";
import {
  QUERY_FACT_STORAGE_TEMPLATE_NAME,
  QUERY_FACT_STORAGE_TEMPLATE_VERSION,
  migrateQueryFactStorageTemplate,
} from "./20260831-query-fact-storage-template/migration.js";
import { ensureQueryFactStorageTemplate } from "./20260831-query-fact-storage-template/schema.js";
import {
  CHAT_SNAPSHOT_FACT_RETIREMENT_NAME,
  CHAT_SNAPSHOT_FACT_RETIREMENT_VERSION,
  migrateChatSnapshotFactRetirement,
} from "./20260901-chat-snapshot-fact-retirement/migration.js";
import {
  QUERY_RUN_BACKEND_SESSIONS_NAME,
  QUERY_RUN_BACKEND_SESSIONS_VERSION,
  migrateQueryRunBackendSessions,
} from "./20260922-query-run-backend-sessions/migration.js";
import { ensureQueryRunBackendSessionsSchema } from "./20260922-query-run-backend-sessions/schema.js";

import {
  ANALYSIS_CONVERSATION_TURNS_VERSION,
  ANALYSIS_CONVERSATION_TURNS_NAME,
  migrateAnalysisConversationTurns,
} from "./20260911-analysis-conversation-turns/migration.js";

const logger = createLogger("postgres:migrations");

export const BUSINESS_STORAGE_ARTIFACT_SYNC_VERSION =
  "20260811_business_storage_artifact_sync_v1";
const BUSINESS_STORAGE_ARTIFACT_SYNC_NAME =
  "business storage artifact synchronization v1";

type MigrationIdentity = { version: string; name: string };
type MigrationRegistration = {
  directory: string;
  ensureSchema: (client: QueryableClient) => Promise<void>;
  migration?: MigrationIdentity & {
    run: (
      client: QueryableClient,
      migration: MigrationIdentity,
    ) => Promise<void>;
  };
};

export const POSTGRES_MIGRATION_REGISTRY: MigrationRegistration[] = [
  { directory: "20261118-panel-operations", ensureSchema: ensurePanelOperationsSchema },
  { directory: "20261122-panel-operation-uploads", ensureSchema: ensurePanelOperationUploadsSchema },
  {
    directory: "20261218-panel-operation-uploads-disk",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: "20261218_panel_operation_uploads_disk_v1",
      name: "move panel operation uploads payload from bytea to disk and widen size to bigint",
      run: async (client, migration) => {
        if (await isMigrationApplied(client, migration.version)) return;
        await inMigrationTransaction(client, async () => {
          const table = qualifiedTable("panel_operation_uploads");
          await client.query(`ALTER TABLE ${table} ALTER COLUMN size TYPE bigint`);
          await client.query(`ALTER TABLE ${table} ALTER COLUMN bytes DROP NOT NULL`);
          await client.query(`DELETE FROM ${table} WHERE bytes IS NOT NULL`);
          await recordMigration(client, migration.version, migration.name);
        });
      },
    },
  },
  { directory: "20261119-business-definitions", ensureSchema: ensureBusinessDefinitionsSchema },
  {
    directory: "20261125-retired-product-subscriptions",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: "20261125_retired_product_subscriptions_v1",
      name: "retire the legacy product subscription poller",
      run: async (client, migration) => {
        if (await isMigrationApplied(client, migration.version)) return;
        await inMigrationTransaction(client, async () => {
          await client.query(`DROP TABLE IF EXISTS ${qualifiedTable("product_subscriptions")}`);
          await recordMigration(client, migration.version, migration.name);
        });
      },
    },
  },
  { directory: "20261118-product-panels", ensureSchema: ensureProductPanelsSchema },
  { directory: "20261103-platform-events", ensureSchema: ensurePlatformEventCursorSchema },
  { directory: "20261028-assistant", ensureSchema: ensureAssistantSchema },
  { directory: "20261109-workspaces", ensureSchema: ensureWorkspacesSchema },
  { directory: "20261125-app-builder-projects", ensureSchema: ensureAppBuilderProjectsSchema },
  { directory: "20261130-application-assets", ensureSchema: ensureApplicationAssetsSchema },
  { directory: "20261215-application-files", ensureSchema: ensureApplicationFilesSchema },
  { directory: "20261218-agent-session-states", ensureSchema: ensureAgentSessionStatesSchema },
  { directory: "20261226-audit-compliance", ensureSchema: ensureAuditComplianceSchema },
  { directory: "20261111-platform-home", ensureSchema: ensurePlatformHomeSchema },
  { directory: "20261218-personal-boards", ensureSchema: ensurePersonalBoardsSchema },
  {
    directory: "20261125-platform-home-favorites",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: PLATFORM_HOME_FAVORITES_VERSION,
      name: PLATFORM_HOME_FAVORITES_NAME,
      run: async (client, migration) => {
        if (await isMigrationApplied(client, migration.version)) return;
        const result = await inMigrationTransaction(client, async () => {
          const migrated = await migratePlatformHomeFavorites(client);
          await recordMigration(client, migration.version, migration.name);
          return migrated;
        });
        logger.info(`Platform home favorites migrated version=${migration.version} migrated=${result.migrated}`);
      },
    },
  },
  {
    directory: "20261125-platform-home-favorites",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: PLATFORM_HOME_FAVORITES_V2_VERSION,
      name: PLATFORM_HOME_FAVORITES_V2_NAME,
      run: async (client, migration) => {
        if (await isMigrationApplied(client, migration.version)) return;
        const result = await inMigrationTransaction(client, async () => {
          const migrated = await migratePlatformHomeWorkspaceFavoritesV2(client);
          await recordMigration(client, migration.version, migration.name);
          return migrated;
        });
        logger.info(`Platform home workspace favorites V2 migrated version=${migration.version} migrated=${result.migrated}`);
      },
    },
  },
  {
    directory: "20260827-core-schema-baseline",
    ensureSchema: ensureCoreSchemaBaseline,
  },
  {
    directory: "20260625-business-storage-v1",
    ensureSchema: ensureBusinessStorageV1Schema,
    migration: {
      version: BUSINESS_STORAGE_V1_VERSION,
      name: BUSINESS_STORAGE_V1_NAME,
      run: runBusiness,
    },
  },
  {
    directory: "20260724-abc-reference-storage",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: ABC_REFERENCE_STORAGE_VERSION,
      name: ABC_REFERENCE_STORAGE_NAME,
      run: runAbc,
    },
  },
  {
    directory: "20260828-report-authority-schedule-split",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: REPORT_AUTHORITY_SPLIT_VERSION,
      name: REPORT_AUTHORITY_SPLIT_NAME,
      run: runReportSplit,
    },
  },
  {
    directory: "20260831-query-fact-storage-template",
    ensureSchema: ensureQueryFactStorageTemplate,
    migration: {
      version: QUERY_FACT_STORAGE_TEMPLATE_VERSION,
      name: QUERY_FACT_STORAGE_TEMPLATE_NAME,
      run: runQueryFact,
    },
  },
  {
    directory: "20260901-chat-snapshot-fact-retirement",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: CHAT_SNAPSHOT_FACT_RETIREMENT_VERSION,
      name: CHAT_SNAPSHOT_FACT_RETIREMENT_NAME,
      run: runChatRetirement,
    },
  },
  {
    directory: "20260908-presentation-contract",
    ensureSchema: ensurePresentationContractSchema,
    migration: {
      version: PRESENTATION_CONTRACT_VERSION,
      name: PRESENTATION_CONTRACT_NAME,
      run: runPresentation,
    },
  },
  {
    directory: "20260911-analysis-conversation-turns",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: ANALYSIS_CONVERSATION_TURNS_VERSION,
      name: ANALYSIS_CONVERSATION_TURNS_NAME,
      run: runAnalysisConversationTurns,
    },
  },
  {
    directory: "20260922-query-run-backend-sessions",
    ensureSchema: ensureQueryRunBackendSessionsSchema,
    migration: {
      version: QUERY_RUN_BACKEND_SESSIONS_VERSION,
      name: QUERY_RUN_BACKEND_SESSIONS_NAME,
      run: runQueryRunBackendSessions,
    },
  },
  {
    directory: "20260923-analysis-harness-links",
    ensureSchema: () => Promise.resolve(),
    migration: {
      version: "20260923_analysis_harness_links_v1",
      name: "analysis Harness references",
      run: async (client, migration) => {
        if (await isMigrationApplied(client, migration.version)) return;
        await inMigrationTransaction(client, async () => {
          await ensureAnalysisHarnessLinks(client);
          await recordMigration(client, migration.version, migration.name);
        });
      },
    },
  },
];

export async function runPostgresBusinessMigrations(
  client: QueryableClient,
): Promise<void> {
  await client.query("SELECT pg_advisory_lock(hashtext($1::text))", [
    MIGRATION_LOCK_KEY,
  ]);
  try {
    await ensureMigrationTable(client);
    // The core table baseline lands first: business-storage-v1's column backfill depends on thread_metadata already existing.
    for (const registration of POSTGRES_MIGRATION_REGISTRY) {
      await registration.ensureSchema(client);
    }
    for (const { migration } of POSTGRES_MIGRATION_REGISTRY) {
      if (migration) await migration.run(client, migration);
    }
  } finally {
    await client.query("SELECT pg_advisory_unlock(hashtext($1::text))", [
      MIGRATION_LOCK_KEY,
    ]);
  }
}

async function runBusiness(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  const businessStorageApplied = await isMigrationApplied(
    client,
    migration.version,
  );
  if (businessStorageApplied) {
    logger.debug(`${tApp("foundation.log.migrate.businessSkip")} version=${migration.version}`);
  } else {
    const copied = await inMigrationTransaction(client, async () => {
      const result = await migrateBusinessStorageV1(client);
      await recordMigration(client, migration.version, migration.name);
      await recordMigration(
        client,
        BUSINESS_STORAGE_ARTIFACT_SYNC_VERSION,
        BUSINESS_STORAGE_ARTIFACT_SYNC_NAME,
      );
      return result;
    });
    logger.info(
      `${tApp("foundation.log.migrate.businessDone")} ${formatMigrationStats(migration.version, copied)}`,
    );
  }

  if (
    !(await isMigrationApplied(client, BUSINESS_STORAGE_ARTIFACT_SYNC_VERSION))
  ) {
    const synced = await inMigrationTransaction(client, async () => {
      const syncedThreadSequences =
        await syncThreadMetadataLastRequestSeq(client);
      const analysisTaskArtifacts = await syncAnalysisTaskArtifacts(client);
      await recordMigration(
        client,
        BUSINESS_STORAGE_ARTIFACT_SYNC_VERSION,
        BUSINESS_STORAGE_ARTIFACT_SYNC_NAME,
      );
      return { syncedThreadSequences, analysisTaskArtifacts };
    });
    logger.info(
      `${tApp("foundation.log.migrate.artifactSyncDone")} ${formatMigrationStats(BUSINESS_STORAGE_ARTIFACT_SYNC_VERSION, synced)}`,
    );
  } else {
    logger.debug(
      `${tApp("foundation.log.migrate.artifactSyncSkip")} version=${BUSINESS_STORAGE_ARTIFACT_SYNC_VERSION}`,
    );
  }
}

async function runAbc(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  const migrated = await inMigrationTransaction(client, async () => {
    const result = await migrateAbcReferenceStorage(client);
    await recordMigration(client, migration.version, migration.name);
    return result;
  });
  if (migrated.terminalSkips.length > 0) {
    logger.warn(
      `${tApp("foundation.log.migrate.abcTerminalSkip")} ${formatMigrationStats(migration.version, migrated)}`,
    );
  } else {
    logger.info(
      `${tApp("foundation.log.migrate.abcDone")} ${formatMigrationStats(migration.version, migrated)}`,
    );
  }
}

async function runReportSplit(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  const split = await inMigrationTransaction(client, async () => {
    const result = await migrateReportAuthorityScheduleSplit(client);
    await recordMigration(client, migration.version, migration.name);
    return result;
  });
  logger.info(
    `${tApp("foundation.log.migrate.reportSplitDone")} ${formatMigrationStats(migration.version, split)}`,
  );
}

async function runQueryFact(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  const template = await inMigrationTransaction(client, async () => {
    const result = await migrateQueryFactStorageTemplate(client);
    await recordMigration(client, migration.version, migration.name);
    return result;
  });
  logger.info(
    `${tApp("foundation.log.migrate.queryFactDone")} ${formatMigrationStats(migration.version, template)}`,
  );
}

async function runChatRetirement(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  const retired = await inMigrationTransaction(client, async () => {
    const result = await migrateChatSnapshotFactRetirement(client);
    await recordMigration(client, migration.version, migration.name);
    return result;
  });
  if (retired.unrecoverableSnapshots.length > 0) {
    logger.warn(
      `${tApp("foundation.log.migrate.chatRetireDegraded")} ${formatMigrationStats(migration.version, retired)}`,
    );
  } else {
    logger.info(
      `${tApp("foundation.log.migrate.chatRetireDone")} ${formatMigrationStats(migration.version, retired)}`,
    );
  }
}

async function runPresentation(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  const result = await inMigrationTransaction(client, async () => {
    const migrated = await migratePresentationContract(client);
    await recordMigration(client, migration.version, migration.name);
    return migrated;
  });
  if (result.terminalSkips.length)
    logger.warn(
      `${tApp("foundation.log.migrate.presentationDegraded")} ${formatMigrationStats(migration.version, result)}`,
    );
  else
    logger.info(
      `${tApp("foundation.log.migrate.presentationDone")} ${formatMigrationStats(migration.version, result)}`,
    );
}

async function runAnalysisConversationTurns(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  await inMigrationTransaction(client, async () => {
    await migrateAnalysisConversationTurns(client);
    await recordMigration(client, migration.version, migration.name);
  });
}

async function runQueryRunBackendSessions(
  client: QueryableClient,
  migration: MigrationIdentity,
): Promise<void> {
  if (await isMigrationApplied(client, migration.version)) return;
  const migrated = await inMigrationTransaction(client, async () => {
    const result = await migrateQueryRunBackendSessions(client);
    await recordMigration(client, migration.version, migration.name);
    return result;
  });
  logger.info(
    `${tApp("foundation.log.migrate.backendSessionsDone")} ${formatMigrationStats(migration.version, migrated)}`,
  );
}

function formatMigrationStats(version: string, stats: object): string {
  const parts = [`version=${version}`];
  for (const [key, value] of Object.entries(stats as Record<string, unknown>)) {
    if (typeof value === "number" || typeof value === "boolean") {
      parts.push(`${key}=${value}`);
    } else if (Array.isArray(value)) {
      parts.push(`${key}Count=${value.length}`);
    }
  }
  return parts.join(" ");
}

async function ensureMigrationTable(client: QueryableClient): Promise<void> {
  await client.query(`
    CREATE TABLE IF NOT EXISTS ${qualifiedTable("schema_migrations")} (
      version TEXT PRIMARY KEY,
      name TEXT NOT NULL,
      applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
  `);
}

async function isMigrationApplied(
  client: QueryableClient,
  version: string,
): Promise<boolean> {
  const result = await client.query(
    `SELECT 1 FROM ${qualifiedTable("schema_migrations")} WHERE version = $1 LIMIT 1`,
    [version],
  );
  return (result.rowCount ?? result.rows.length) > 0;
}

async function recordMigration(
  client: QueryableClient,
  version: string,
  name: string,
): Promise<void> {
  await client.query(
    `INSERT INTO ${qualifiedTable("schema_migrations")} (version, name, applied_at)
     VALUES ($1, $2, NOW()) ON CONFLICT (version) DO NOTHING`,
    [version, name],
  );
}

async function inMigrationTransaction<T>(
  client: QueryableClient,
  run: () => Promise<T>,
): Promise<T> {
  await client.query("BEGIN");
  try {
    const result = await run();
    await client.query("COMMIT");
    return result;
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  }
}
