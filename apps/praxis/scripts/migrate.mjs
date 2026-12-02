import "dotenv/config";
import crypto from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import pg from "pg";

const { Client } = pg;
const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const databaseUrl = process.env.DATABASE_URL;

if (!databaseUrl) {
  console.error("DATABASE_URL is required");
  process.exit(1);
}

/** One Ontomato domain gets one schema; the schema name is derived, never taken verbatim. */
function schemaFor(domainId) {
  const safe = String(domainId).replace(/[^A-Za-z0-9_]/g, "_");
  if (!safe) throw new Error(`Cannot derive a schema name from domain ${domainId}`);
  const plain = `ledger_${safe}`;
  if (plain.length <= 63) return plain;
  const digest = crypto.createHash("sha256").update(safe).digest("hex").slice(0, 12);
  return `ledger_${safe.slice(0, 47)}_${digest}`;
}

const args = process.argv.slice(2);
const domainFlag = args.indexOf("--domain");
const requestedDomain = domainFlag >= 0 ? args[domainFlag + 1] : null;
if (domainFlag >= 0 && !requestedDomain) {
  console.error("--domain requires a domain id");
  process.exit(1);
}

// A reader role may only ever see the five clean views. Granting it is part of onboarding a
// domain, not a manual step after it: a new domain without the grant is a broken domain.
const readerRole = process.env.ONTOPRAXIS_READER_ROLE || "ontopraxis_reader";
const readerPassword = process.env.ONTOPRAXIS_READER_PASSWORD || null;
const READER_VIEWS = [
  "workflow_run",
  "workflow_case",
  "assignment_request",
  "node_instance",
  "node_transition",
  "work_item",
  "artifact",
  "agent_execution_request",
  "agent_mailbox_item",
  "step_run",
  "approval_decision",
  "model_decision",
  "context_assembly",
];

if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(readerRole)) {
  console.error(`Invalid reader role name: ${readerRole}`);
  process.exit(1);
}

const client = new Client({ connectionString: databaseUrl });
await client.connect();

async function filesIn(dir) {
  try {
    return (await readdir(dir)).filter((name) => name.endsWith(".sql")).sort();
  } catch {
    return [];
  }
}

async function applyAll(dir, schemaName) {
  if (schemaName) await client.query(`SET search_path TO "${schemaName}"`);
  else await client.query("SET search_path TO public");

  for (const file of await filesIn(dir)) {
    const applied = await client.query(
      "SELECT 1 FROM control.schema_migration WHERE schema_name = $1 AND name = $2",
      [schemaName ?? "public", file],
    );
    if ((applied.rowCount ?? 0) > 0) {
      console.log(`skip ${schemaName ?? "public"}/${file}`);
      continue;
    }
    const sql = await readFile(path.join(dir, file), "utf8");
    await client.query("BEGIN");
    try {
      await client.query(sql);
      await client.query(
        "INSERT INTO control.schema_migration (schema_name, name) VALUES ($1,$2)",
        [schemaName ?? "public", file],
      );
      await client.query("COMMIT");
      console.log(`applied ${schemaName ?? "public"}/${file}`);
    } catch (error) {
      await client.query("ROLLBACK");
      throw error;
    }
  }
}

try {
  // The control schema must exist before anything can record progress.
  const controlSql = await readFile(path.join(root, "migrations/control/001_control.sql"), "utf8");
  await client.query(controlSql);
  console.log("applied control/001_control.sql");

  if (requestedDomain) {
    const schemaName = schemaFor(requestedDomain);
    await client.query(`CREATE SCHEMA IF NOT EXISTS "${schemaName}"`);
    await client.query(
      `INSERT INTO control.ledger_domain (domain_id, schema_name) VALUES ($1,$2)
       ON CONFLICT (domain_id) DO UPDATE SET schema_name = EXCLUDED.schema_name`,
      [requestedDomain, schemaName],
    );
    console.log(`registered ${requestedDomain} -> ${schemaName}`);
  }

  const domains = await client.query(
    "SELECT domain_id, schema_name FROM control.ledger_domain ORDER BY domain_id",
  );
  if (domains.rowCount === 0) {
    console.log("no ledger domain registered; pass --domain <id> to create one");
  }
  for (const row of domains.rows) {
    await client.query(`CREATE SCHEMA IF NOT EXISTS "${row.schema_name}"`);
    await applyAll(path.join(root, "migrations/ledger"), row.schema_name);
    // A launch without --domain only applies shared/ledger migrations. Reader credentials are
    // per-domain and are granted only when that exact domain is named.
    if (requestedDomain && String(row.domain_id) === requestedDomain) {
      await grantReader(row.schema_name);
    }
  }
} finally {
  await client.end();
}

/**
 * The read-only principal Ontomato connects with: USAGE on the schema, SELECT on the five views,
 * and nothing on the base tables. Re-running revokes anything else first, so a view added later
 * cannot silently become writable or an extra table silently become readable.
 */
async function grantReader(schemaName) {
  if (!readerPassword) {
    console.log(`skip reader grants for ${schemaName} (ONTOPRAXIS_READER_PASSWORD unset)`);
    return;
  }

  const exists = await client.query("SELECT 1 FROM pg_roles WHERE rolname = $1", [readerRole]);
  // format() parameters are untyped, so each is cast explicitly; without the casts PostgreSQL
  // rejects the statement as "could not determine data type of parameter $1".
  const statement = exists.rowCount
    ? "SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', $1::text, $2::text) AS sql"
    : "SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', $1::text, $2::text) AS sql";
  const ddl = await client.query(statement, [readerRole, readerPassword]);
  await client.query(ddl.rows[0].sql);

  const database = (await client.query("SELECT current_database() AS name")).rows[0].name;
  await client.query(`GRANT CONNECT ON DATABASE "${database}" TO "${readerRole}"`);
  await client.query(`GRANT USAGE ON SCHEMA "${schemaName}" TO "${readerRole}"`);
  await client.query(
    `REVOKE ALL ON ALL TABLES IN SCHEMA "${schemaName}" FROM "${readerRole}"`,
  );
  for (const view of READER_VIEWS) {
    await client.query(`GRANT SELECT ON "${schemaName}"."${view}" TO "${readerRole}"`);
  }
  // A security-invoker view reads its base table as the caller; the Case view needs this grant.
  await client.query(`GRANT SELECT ON "${schemaName}"."_case" TO "${readerRole}"`);
  console.log(`granted ${readerRole} SELECT on ${schemaName} views`);
}
