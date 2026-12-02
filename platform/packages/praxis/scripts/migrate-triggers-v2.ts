import "dotenv/config";
import pg from "pg";

type Row = {
  id: string;
  domain_id: string;
  target_kind: string;
  target_id: string | null;
  app_id: string | null;
  form_revision: string | null;
  content: Record<string, unknown>;
};

const args = process.argv.slice(2);
const command = args.find((arg) => !arg.startsWith("--"));
if (command !== "check" && command !== "apply") {
  console.error("Usage: tsx scripts/migrate-triggers-v2.ts check|apply [--domain=<domainId>] [--force]");
  process.exit(2);
}
const domain = args.find((arg) => arg.startsWith("--domain="))?.slice("--domain=".length) ?? null;
const force = args.includes("--force");
const connectionString = process.env.WORKFLOW_DATABASE_URL
  ?? `postgresql://${process.env.POSTGRE_USER_NAME}:${encodeURIComponent(process.env.POSTGRE_PASSWORD ?? "")}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;

const client = new pg.Client({ connectionString });
await client.connect();
try {
  const rows = await client.query<Row>(
    `SELECT id,domain_id,target_kind,target_id,app_id,form_revision,content
       FROM trigger_def
      WHERE ($1::text IS NULL OR domain_id=$1)
      ORDER BY domain_id,id`,
    [domain],
  );
  const missing = rows.rows.filter((row) => force || !canonical(row.content));
  console.log(JSON.stringify({
    command,
    domain,
    triggers: rows.rowCount,
    missing: missing.length,
    ids: missing.map((row) => row.id),
  }, null, 2));
  if (command === "check" || missing.length === 0) process.exit(0);

  await client.query("BEGIN");
  for (const row of missing) {
    const content = canonical(row.content) ?? migrateContent(row);
    await client.query(
      "UPDATE trigger_def SET content=$2::jsonb,updated_at=now() WHERE id=$1",
      [row.id, JSON.stringify(content)],
    );
    const runs = await client.query<{ id: string; definition_snapshot: Record<string, unknown> }>(
      `SELECT id,definition_snapshot FROM trigger_run WHERE task_id=$1`,
      [row.id],
    );
    for (const run of runs.rows) {
      const snapshot = structuredClone(run.definition_snapshot);
      const definition = snapshot.definition;
      if (!definition || typeof definition !== "object" || Array.isArray(definition)) {
        throw new Error(`Trigger run ${run.id} has no definition snapshot`);
      }
      const target = definition as Record<string, unknown>;
      const oldContent = isRecord(target.content) ? target.content : {};
      target.content = canonical(oldContent) ?? migrateContent({
        ...row,
        target_kind: String(target.targetKind ?? row.target_kind),
        target_id: target.targetId == null ? row.target_id : String(target.targetId),
        app_id: target.appId == null ? row.app_id : String(target.appId),
        form_revision: target.formRevision == null ? row.form_revision : String(target.formRevision),
        content: oldContent,
      });
      await client.query(
        "UPDATE trigger_run SET definition_snapshot=$2::jsonb WHERE id=$1",
        [run.id, JSON.stringify(snapshot)],
      );
    }
  }
  await client.query("COMMIT");
} catch (error) {
  await client.query("ROLLBACK").catch(() => undefined);
  throw error;
} finally {
  await client.end();
}

function canonical(value: unknown): Record<string, unknown> | null {
  if (!isRecord(value) || !isRecord(value.source) || !isRecord(value.activation)) return null;
  if (typeof value.source.kind !== "string" || typeof value.activation.kind !== "string"
    || typeof value.activation.id !== "string") return null;
  return value;
}

function migrateContent(row: Row): Record<string, unknown> {
  const source = isRecord(row.content.source)
    ? structuredClone(row.content.source)
    : {
        kind: typeof row.content.mode === "string" ? row.content.mode : "schedule",
        ...(typeof row.content.queueName === "string" ? { queueName: row.content.queueName } : {}),
      };
  const id = row.target_kind === "application" ? row.app_id : row.target_id;
  if (!id) throw new Error(`Trigger ${row.id} has no target id`);
  const activation: Record<string, unknown> = { kind: row.target_kind, id };
  if (row.target_kind === "application") {
    if (!row.form_revision) throw new Error(`Trigger ${row.id} has no form revision`);
    activation.formRevision = row.form_revision;
  } else if (row.target_kind === "workflow") {
    activation.inputs = isRecord(row.content.inputs) ? row.content.inputs : {};
    if (isRecord(row.content.variables)) activation.variables = row.content.variables;
    for (const key of ["requester", "goalText"]) {
      if (typeof row.content[key] === "string") activation[key] = row.content[key];
    }
  } else if (row.target_kind === "action") {
    activation.parameters = isRecord(row.content.parameters) ? row.content.parameters : {};
    if (Array.isArray(row.content.runStartParameters)) {
      activation.runStartParameters = row.content.runStartParameters;
    }
  }
  return { source, activation };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
