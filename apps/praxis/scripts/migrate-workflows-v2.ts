import pg from "pg";
import { compileLegacyWorkflowModel } from "../src/workflow-model.js";
import type { WorkflowDefinition } from "../src/types.js";

type Mode = "check" | "apply";

interface WorkflowRow {
  id: string;
  domain_id: string;
  name: string;
  status: string;
  version: number;
  steps: string | null;
  definition: unknown;
}

interface ActionRow {
  id: string;
  approval_mode: string | null;
}

const mode = process.argv[2] as Mode | undefined;
if (mode !== "check" && mode !== "apply") {
  console.error("Usage: tsx scripts/migrate-workflows-v2.ts check|apply [--domain=<domainId>] [--force]");
  process.exit(2);
}

const domainArg = process.argv.find((arg) => arg.startsWith("--domain="));
const domain = domainArg?.slice("--domain=".length);
const force = process.argv.includes("--force");
const connectionString = process.env.WORKFLOW_DATABASE_URL
  ?? `postgresql://${process.env.POSTGRES_USER ?? "data_agent"}:${process.env.POSTGRES_PASSWORD ?? "data_agent"}@${process.env.POSTGRES_HOST ?? "127.0.0.1"}:${process.env.POSTGRES_PORT ?? "5432"}/datarag`;

const client = new pg.Client({ connectionString });

async function main(): Promise<void> {
  await client.connect();
  try {
    if (mode === "apply") {
      await ensureSchema();
    } else if (!(await hasDefinitionColumn())) {
      throw new Error("workflow.definition does not exist; run apply to create the v2 schema");
    }

    const actions = await client.query<ActionRow>(
      "SELECT id, approval_mode FROM action",
    );
    const approvalModes = new Map(
      actions.rows.map((row) => [row.id, row.approval_mode || "auto"]),
    );
    const rows = await readWorkflows();
    const summary = new Map<string, { workflows: number; versions: number; missing: number; already: number }>();

    for (const row of rows) {
      const bucket = summary.get(row.domain_id) ?? {
        workflows: 0,
        versions: 0,
        missing: 0,
        already: 0,
      };
      summary.set(row.domain_id, bucket);
      if (row.kind === "workflow") bucket.workflows += 1;
      else bucket.versions += 1;

      if (row.definition && !force) {
        bucket.already += 1;
        continue;
      }
      if (!row.steps?.trim()) {
        bucket.missing += 1;
        console.warn(`[migrate-workflows-v2] no steps: ${row.kind} ${row.domain_id}/${row.id}@${row.version}`);
        continue;
      }

      const workflow: WorkflowDefinition = {
        id: row.id,
        name: row.name,
        version: row.version,
        steps: JSON.parse(row.steps),
      };
      const model = await compileLegacyWorkflowModel(
        workflow,
        async (ref) => {
          const approvalMode = approvalModes.get(ref.slice("action:".length)) ?? "auto";
          return {
            approvalMode:
              approvalMode === "human" || approvalMode === "twoKeys"
                ? approvalMode
                : "auto",
          };
        },
      );
      if (mode === "apply") {
        if (row.kind === "workflow") {
          await client.query(
            "UPDATE workflow SET definition = $1 WHERE id = $2 AND domain_id = $3",
            [JSON.stringify(model), row.id, row.domain_id],
          );
        } else {
          await client.query(
            "UPDATE workflow_version SET definition = $1 WHERE workflow_id = $2 AND domain_id = $3 AND version = $4",
            [JSON.stringify(model), row.id, row.domain_id, row.version],
          );
        }
      }
      console.log(JSON.stringify({
        mode,
        kind: row.kind,
        domainId: row.domain_id,
        workflowId: row.id,
        version: row.version,
        nodes: model.nodes.length,
        transitions: model.transitions.length,
      }));
    }

    for (const [domainId, counts] of summary) {
      console.log(JSON.stringify({ mode, domainId, ...counts }));
    }
    if (mode === "apply") {
      const missing = await client.query<{ workflows: string; versions: string }>(
        `SELECT
           (SELECT COUNT(*) FROM workflow WHERE definition IS NULL${domain ? " AND domain_id = $1" : ""})::text AS workflows,
           (SELECT COUNT(*) FROM workflow_version WHERE definition IS NULL${domain ? " AND domain_id = $1" : ""})::text AS versions`,
        domain ? [domain] : [],
      );
      const workflows = Number(missing.rows[0]?.workflows ?? 0);
      const versions = Number(missing.rows[0]?.versions ?? 0);
      if (workflows > 0 || versions > 0) {
        throw new Error(
          `Migration left ${workflows} workflow rows and ${versions} revision rows without definitions`,
        );
      }
    }
  } finally {
    await client.end();
  }
}

async function hasDefinitionColumn(): Promise<boolean> {
  const result = await client.query<{ exists: boolean }>(
    `SELECT EXISTS (
       SELECT 1 FROM information_schema.columns
       WHERE table_schema = 'public' AND table_name = 'workflow' AND column_name = 'definition'
     ) AS exists`,
  );
  return result.rows[0]?.exists === true;
}

async function ensureSchema(): Promise<void> {
  await client.query("ALTER TABLE workflow ADD COLUMN IF NOT EXISTS definition TEXT");
  await client.query("ALTER TABLE workflow_version ADD COLUMN IF NOT EXISTS definition TEXT");
}

async function readWorkflows(): Promise<Array<WorkflowRow & { kind: "workflow" | "version" }>> {
  const filter = domain ? " WHERE domain_id = $1" : "";
  const params = domain ? [domain] : [];
  const workflows = await client.query<WorkflowRow>(
    `SELECT id, domain_id, name, status, COALESCE(version, 0) AS version, steps, definition
     FROM workflow${filter}`,
    params,
  );
  const versions = await client.query<WorkflowRow>(
    `SELECT workflow_id AS id, domain_id, COALESCE(name, workflow_id) AS name, 'ACTIVE' AS status,
            version, steps, definition
     FROM workflow_version${filter}`,
    params,
  );
  return [
    ...workflows.rows.map((row) => ({ ...row, kind: "workflow" as const })),
    ...versions.rows.map((row) => ({ ...row, kind: "version" as const })),
  ];
}

await main();
