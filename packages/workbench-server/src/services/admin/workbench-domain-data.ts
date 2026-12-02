import { rm } from "node:fs/promises";
import path from "node:path";
import { domainSkillsRoot } from "../../content/layout";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { qualifiedTable } from "../../infrastructure/postgres";
import { transaction } from "../../infrastructure/postgres-transaction";
import { createLogger } from "../../logging/logger";
import { toErrorMessage } from "../../utils/errors";
import { withDomainSkills } from "../skills/operations";

const logger = createLogger("workbench-domain-cleanup");

export interface WorkbenchDomainTableSpec {
  readonly table: string;
  readonly deleteSql: (qualified: (name: string) => string) => string;
}

/**
 * Single source of truth for every workbench-server table's domain ownership.
 * Ordered child-before-parent for foreign-key-safe deletion in one transaction.
 * Note: product_panel_entry_dependencies and product_bound_entry_panel_dependencies store
 * global built-in rows under domain_id = ''; deleting WHERE domain_id = $1 with a validated
 * non-empty domainId preserves those built-in rows.
 */
export const WORKBENCH_DOMAIN_TABLES: readonly WorkbenchDomainTableSpec[] = [
  {
    table: "assistant_turns",
    deleteSql: (t) =>
      `DELETE FROM ${t("assistant_turns")} WHERE session_id IN (SELECT id FROM ${t("assistant_sessions")} WHERE domain_id=$1)`,
  },
  {
    table: "assistant_feedback",
    deleteSql: (t) =>
      `DELETE FROM ${t("assistant_feedback")} WHERE session_id IN (SELECT id FROM ${t("assistant_sessions")} WHERE domain_id=$1)`,
  },
  { table: "assistant_sessions", deleteSql: (t) => `DELETE FROM ${t("assistant_sessions")} WHERE domain_id=$1` },
  {
    table: "assistant_auxiliary_sessions",
    deleteSql: (t) => `DELETE FROM ${t("assistant_auxiliary_sessions")} WHERE domain_id=$1`,
  },
  {
    table: "assistant_external_threads",
    deleteSql: (t) => `DELETE FROM ${t("assistant_external_threads")} WHERE domain_id=$1`,
  },
  { table: "assistant_agents", deleteSql: (t) => `DELETE FROM ${t("assistant_agents")} WHERE domain_id=$1` },
  { table: "user_memories", deleteSql: (t) => `DELETE FROM ${t("user_memories")} WHERE domain_id=$1` },
  {
    table: "ops_run_intents",
    deleteSql: (t) =>
      `DELETE FROM ${t("ops_run_intents")} WHERE session_id IN (SELECT id FROM ${t("ops_sessions")} WHERE domain_id=$1)`,
  },
  { table: "ops_sessions", deleteSql: (t) => `DELETE FROM ${t("ops_sessions")} WHERE domain_id=$1` },
  { table: "ops_diagnosis_settings", deleteSql: (t) => `DELETE FROM ${t("ops_diagnosis_settings")} WHERE domain_id=$1` },
  { table: "dashboards", deleteSql: (t) => `DELETE FROM ${t("dashboards")} WHERE domain_id=$1` },
  {
    table: "platform_home_preferences",
    deleteSql: (t) => `DELETE FROM ${t("platform_home_preferences")} WHERE domain_id=$1`,
  },
  {
    table: "platform_application_usage",
    deleteSql: (t) => `DELETE FROM ${t("platform_application_usage")} WHERE domain_id=$1`,
  },
  { table: "product_home", deleteSql: (t) => `DELETE FROM ${t("product_home")} WHERE domain_id=$1` },
  { table: "product_user_overlays", deleteSql: (t) => `DELETE FROM ${t("product_user_overlays")} WHERE domain_id=$1` },
  { table: "product_panels", deleteSql: (t) => `DELETE FROM ${t("product_panels")} WHERE domain_id=$1` },
  { table: "product_projections", deleteSql: (t) => `DELETE FROM ${t("product_projections")} WHERE domain_id=$1` },
  { table: "product_object_details", deleteSql: (t) => `DELETE FROM ${t("product_object_details")} WHERE domain_id=$1` },
  {
    table: "product_panel_entry_dependencies",
    deleteSql: (t) => `DELETE FROM ${t("product_panel_entry_dependencies")} WHERE domain_id=$1`,
  },
  {
    table: "product_bound_entry_panel_dependencies",
    deleteSql: (t) => `DELETE FROM ${t("product_bound_entry_panel_dependencies")} WHERE domain_id=$1`,
  },
  {
    table: "product_publication_outbox",
    deleteSql: (t) => `DELETE FROM ${t("product_publication_outbox")} WHERE domain_id=$1`,
  },
  { table: "domain_components", deleteSql: (t) => `DELETE FROM ${t("domain_components")} WHERE domain_id=$1` },
  { table: "panel_operation_intents", deleteSql: (t) => `DELETE FROM ${t("panel_operation_intents")} WHERE domain_id=$1` },
  {
    table: "panel_operation_settings",
    deleteSql: (t) => `DELETE FROM ${t("panel_operation_settings")} WHERE domain_id=$1`,
  },
  { table: "panel_operation_uploads", deleteSql: (t) => `DELETE FROM ${t("panel_operation_uploads")} WHERE domain_id=$1` },
  { table: "app_builder_releases", deleteSql: (t) => `DELETE FROM ${t("app_builder_releases")} WHERE domain_id=$1` },
  {
    table: "app_builder_owned_resources",
    deleteSql: (t) => `DELETE FROM ${t("app_builder_owned_resources")} WHERE domain_id=$1`,
  },
  { table: "app_builder_projects", deleteSql: (t) => `DELETE FROM ${t("app_builder_projects")} WHERE domain_id=$1` },
  { table: "application_assets", deleteSql: (t) => `DELETE FROM ${t("application_assets")} WHERE domain_id=$1` },
  { table: "definition_triggers", deleteSql: (t) => `DELETE FROM ${t("definition_triggers")} WHERE domain_id=$1` },
  { table: "business_definitions", deleteSql: (t) => `DELETE FROM ${t("business_definitions")} WHERE domain_id=$1` },
  {
    table: "turn_runs",
    deleteSql: (t) =>
      `DELETE FROM ${t("turn_runs")} WHERE thread_id IN (SELECT thread_id FROM ${t("thread_metadata")} WHERE domain_id=$1)`,
  },
  {
    table: "query_runs",
    deleteSql: (t) =>
      `DELETE FROM ${t("query_runs")} WHERE thread_id IN (SELECT thread_id FROM ${t("thread_metadata")} WHERE domain_id=$1)`,
  },
  {
    table: "chat_render_snapshots",
    deleteSql: (t) =>
      `DELETE FROM ${t("chat_render_snapshots")} WHERE thread_id IN (SELECT thread_id FROM ${t("thread_metadata")} WHERE domain_id=$1)`,
  },
  {
    table: "execution_events",
    deleteSql: (t) =>
      `DELETE FROM ${t("execution_events")} WHERE thread_id IN (SELECT thread_id FROM ${t("thread_metadata")} WHERE domain_id=$1)`,
  },
  {
    table: "analysis_task_turns",
    deleteSql: (t) =>
      `DELETE FROM ${t("analysis_task_turns")} WHERE task_id IN (SELECT id FROM ${t("analysis_tasks")} WHERE domain_id=$1)`,
  },
  {
    table: "analysis_task_events",
    deleteSql: (t) =>
      `DELETE FROM ${t("analysis_task_events")} WHERE task_id IN (SELECT id FROM ${t("analysis_tasks")} WHERE domain_id=$1)`,
  },
  { table: "analysis_tasks", deleteSql: (t) => `DELETE FROM ${t("analysis_tasks")} WHERE domain_id=$1` },
  {
    table: "analysis_report_hot_cards",
    deleteSql: (t) => `DELETE FROM ${t("analysis_report_hot_cards")} WHERE domain_id=$1`,
  },
  { table: "feedback_records", deleteSql: (t) => `DELETE FROM ${t("feedback_records")} WHERE domain_id=$1` },
  { table: "thread_metadata", deleteSql: (t) => `DELETE FROM ${t("thread_metadata")} WHERE domain_id=$1` },
] as const;

export const WORKBENCH_NON_DOMAIN_TABLES: ReadonlySet<string> = new Set([
  "schema_migrations",
  "platform_event_cursor",
  "builtin_product_panels",
  "builtin_product_projections",
  "user_preferences",
  "kv_store",
  "workbench_service_log",
  "workbench_service_log_cleanup",
]);

export function assertValidDomainId(domainId: string): string {
  const trimmed = domainId.trim();
  if (!trimmed || trimmed !== domainId || /[\0/\\\r\n]/.test(trimmed) || trimmed === "." || trimmed === "..") {
    throw new Error(`Invalid domainId for cleanup: ${JSON.stringify(domainId)}`);
  }
  return trimmed;
}

export async function deleteWorkbenchDomainDatabase(domainId: string): Promise<void> {
  const id = assertValidDomainId(domainId);
  await transaction(async (client) => {
    await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [`assistant-presets:${id}`]);
    for (const spec of WORKBENCH_DOMAIN_TABLES) {
      await client.query(spec.deleteSql(qualifiedTable), [id]);
    }
  });
}

export async function deleteWorkbenchDomainFiles(domainId: string): Promise<void> {
  const id = assertValidDomainId(domainId);
  const root = path.resolve(domainSkillsRoot());
  const target = path.resolve(root, id);
  if (path.dirname(target) !== root) {
    throw new Error(`Resolved domain skills path escapes root for domainId: ${JSON.stringify(domainId)}`);
  }
  await withDomainSkills(id, async () => {
    await rm(target, { recursive: true, force: true });
  });
}

export interface DomainCleanupDependencies {
  deleteRuntimeDomain(domainId: string): Promise<void>;
  deleteWorkbenchDatabase(domainId: string): Promise<void>;
  deleteWorkbenchFiles(domainId: string): Promise<void>;
}

const defaultDependencies: DomainCleanupDependencies = {
  async deleteRuntimeDomain(domainId: string) {
    await new RuntimeClient(domainId).deleteDomain(domainId);
  },
  deleteWorkbenchDatabase: deleteWorkbenchDomainDatabase,
  deleteWorkbenchFiles: deleteWorkbenchDomainFiles,
};

/**
 * Complete idempotent cleanup for one deleted domain:
 * 1. Stop active runtime runs and clear agent-runtime DB + disk first so no in-flight turn can write back;
 * 2. Delete all workbench domain tables in one transaction;
 * 3. Delete the domain's custom skills directory on disk after commit.
 * Any stage failure throws and leaves the platform event cursor unadvanced for automatic retry.
 */
export async function cleanupDeletedDomain(
  domainId: string,
  deps: DomainCleanupDependencies = defaultDependencies,
): Promise<void> {
  const id = assertValidDomainId(domainId);
  const stages: [string, () => Promise<void>][] = [
    ["agent runtime domain data", () => deps.deleteRuntimeDomain(id)],
    ["workbench domain database", () => deps.deleteWorkbenchDatabase(id)],
    ["workbench domain skills directory", () => deps.deleteWorkbenchFiles(id)],
  ];
  for (const [stage, run] of stages) {
    try {
      await run();
    } catch (error) {
      logger.error("Failed to clean up deleted domain resources", {
        domainId: id,
        stage,
        error: toErrorMessage(error),
      });
      throw error;
    }
  }
}
