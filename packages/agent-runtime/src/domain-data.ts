/**
 * Single source of truth for every agent-runtime table's domain ownership.
 * Every table created in the runtime schema must appear in either RUNTIME_DOMAIN_TABLES
 * or RUNTIME_NON_DOMAIN_TABLES; the inventory guard test enforces this invariant.
 */
export interface RuntimeDomainTableSpec {
  readonly table: string;
  readonly deleteSql: (qualified: (name: string) => string) => string;
}

/** Ordered child-before-parent for foreign-key-safe deletion across all hosts of a domain. */
export const RUNTIME_DOMAIN_TABLES: readonly RuntimeDomainTableSpec[] = [
  { table: "artifact_references", deleteSql: (t) => `DELETE FROM ${t("artifact_references")} WHERE domain_id=$1` },
  { table: "artifacts", deleteSql: (t) => `DELETE FROM ${t("artifacts")} WHERE domain_id=$1` },
  { table: "events", deleteSql: (t) => `DELETE FROM ${t("events")} WHERE domain_id=$1` },
  { table: "messages", deleteSql: (t) => `DELETE FROM ${t("messages")} WHERE domain_id=$1` },
  { table: "model_calls", deleteSql: (t) => `DELETE FROM ${t("model_calls")} WHERE domain_id=$1` },
  { table: "compactions", deleteSql: (t) => `DELETE FROM ${t("compactions")} WHERE domain_id=$1` },
  { table: "runs", deleteSql: (t) => `DELETE FROM ${t("runs")} WHERE domain_id=$1` },
  { table: "sessions", deleteSql: (t) => `DELETE FROM ${t("sessions")} WHERE domain_id=$1` },
  { table: "admissions", deleteSql: (t) => `DELETE FROM ${t("admissions")} WHERE domain_id=$1` },
  { table: "code_executions", deleteSql: (t) => `DELETE FROM ${t("code_executions")} WHERE domain_id=$1` },
  { table: "workspaces", deleteSql: (t) => `DELETE FROM ${t("workspaces")} WHERE domain_id=$1` },
  { table: "mcp_services", deleteSql: (t) => `DELETE FROM ${t("mcp_services")} WHERE domain_id=$1` },
  { table: "model_migration", deleteSql: (t) => `DELETE FROM ${t("model_migration")} WHERE domain_id=$1` },
  { table: "model_settings", deleteSql: (t) => `DELETE FROM ${t("model_settings")} WHERE domain_id=$1` },
  { table: "egress_pending_questions", deleteSql: (t) => `DELETE FROM ${t("egress_pending_questions")} WHERE domain_id=$1` },
  { table: "egress_records", deleteSql: (t) => `DELETE FROM ${t("egress_records")} WHERE domain_id=$1` },
  { table: "egress_policies", deleteSql: (t) => `DELETE FROM ${t("egress_policies")} WHERE domain_id=$1` },
  {
    table: "skills",
    deleteSql: (t) =>
      `DELETE FROM ${t("skills")} WHERE identity::jsonb->'namespace'->>'kind'='domain' AND identity::jsonb->'namespace'->>'domainId'=$1`,
  },
] as const;

export const RUNTIME_NON_DOMAIN_TABLES: ReadonlySet<string> = new Set([
  "schema_migrations",
  "agent_runtime_service_log",
  "agent_runtime_service_log_cleanup",
]);
