import { spawnSync } from "node:child_process";

const {
  POSTGRES_HOST,
  POSTGRES_PORT,
  POSTGRES_USER,
  POSTGRES_PASSWORD,
  POSTGRES_DB,
  ONTOMATO_DOMAIN_ID,
} = process.env;

if (!process.env.DATABASE_URL) {
  const url = new URL("postgresql://postgres:5432/ontoplato");
  if (POSTGRES_HOST) url.hostname = POSTGRES_HOST;
  if (POSTGRES_PORT) url.port = POSTGRES_PORT;
  url.username = encodeURIComponent(POSTGRES_USER || "ontoplato");
  if (POSTGRES_PASSWORD !== undefined) url.password = encodeURIComponent(POSTGRES_PASSWORD);
  url.pathname = "/" + encodeURIComponent(POSTGRES_DB || "ontoplato");
  process.env.DATABASE_URL = url.href;
}

// Apply the shared control migration and any ledger migrations already registered. New domains
// are provisioned by the running internal API instead of requiring a process restart.
const migrationArgs = ["scripts/migrate.mjs"];
if (ONTOMATO_DOMAIN_ID) migrationArgs.push("--domain", ONTOMATO_DOMAIN_ID);
const migration = spawnSync(process.execPath, migrationArgs, { stdio: "inherit" });
if (migration.status !== 0) process.exit(migration.status ?? 1);

await import("./src/index.ts");
