import { spawnSync } from "node:child_process";

const { POSTGRES_USER, POSTGRES_PASSWORD, ONTOMATO_DOMAIN_ID } = process.env;

const url = new URL("postgresql://postgres:5432/data_agent");
url.username = POSTGRES_USER;
url.password = POSTGRES_PASSWORD;
process.env.DATABASE_URL ??= url.href;

// Apply the shared control migration and any ledger migrations already registered. New domains
// are provisioned by the running internal API instead of requiring a process restart.
const migrationArgs = ["scripts/migrate.mjs"];
if (ONTOMATO_DOMAIN_ID) migrationArgs.push("--domain", ONTOMATO_DOMAIN_ID);
const migration = spawnSync(process.execPath, migrationArgs, { stdio: "inherit" });
if (migration.status !== 0) process.exit(migration.status ?? 1);

await import("./src/index.ts");
