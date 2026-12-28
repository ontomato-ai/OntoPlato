import { readFile, readdir } from "node:fs/promises";
import pg from "pg";
import { digest, requireThat } from "./contracts.js";

export type Db = pg.PoolClient;
export async function transaction<T>(pool: pg.Pool, run: (db: Db) => Promise<T>): Promise<T> {
  const db = await pool.connect();
  try {
    await db.query("BEGIN");
    const result = await run(db);
    await db.query("COMMIT");
    return result;
  } catch (error) {
    await db.query("ROLLBACK");
    throw error;
  } finally {
    db.release();
  }
}

export function domainNames(domain: string) {
  requireThat(/^[a-z][a-z0-9_]{0,36}$/.test(domain), "INVALID_DOMAIN", 422);
  const schema = "taxis_" + domain;
  return { schema, reader: schema + "_reader", runtime: schema + "_runtime" };
}

export async function migrate(domain: string, admin: pg.Pool) {
  const { schema, reader, runtime } = domainNames(domain);
  const files = (await readdir("migrations")).filter((f) => f.endsWith(".sql")).sort();
  await transaction(admin, async (db) => {
    await db.query("SELECT pg_advisory_xact_lock(hashtext($1))", [schema]);
    await db.query(`CREATE SCHEMA IF NOT EXISTS "${schema}"`);
    await db.query(`SET LOCAL search_path TO "${schema}",pg_catalog`);
    await db.query(
      "CREATE TABLE IF NOT EXISTS schema_migration(name text PRIMARY KEY,digest text NOT NULL, applied_at timestamptz DEFAULT now())",
    );
    for (const file of files) {
      const sql = await readFile("migrations/" + file, "utf8");
      const hash = digest(sql);
      const applied = await db.query("SELECT digest FROM schema_migration WHERE name=$1", [file]);
      if (applied.rowCount) {
        requireThat(applied.rows[0].digest === hash, "MIGRATION_CHANGED", 500, file);
        continue;
      }
      await db.query(sql);
      await db.query("INSERT INTO schema_migration(name,digest) VALUES($1,$2)", [file, hash]);
    }
    for (const [role, secret] of [
      [runtime, process.env.TAXIS_RUNTIME_PASSWORD],
      [reader, process.env.TAXIS_READER_PASSWORD],
    ] as const) {
      requireThat(secret && secret.length >= 24, "MISSING_ROLE_PASSWORD", 500);
      const exists = await db.query("SELECT 1 FROM pg_roles WHERE rolname=$1", [role]);
      const ddl = await db.query(
        "SELECT format('%s ROLE %I LOGIN PASSWORD %L',$1::text,$2::text,$3::text) AS statement",
        [exists.rowCount ? "ALTER" : "CREATE", role, secret],
      );
      await db.query(ddl.rows[0].statement);
      await db.query(`ALTER ROLE "${role}" SET search_path TO "${schema}",pg_catalog`);
      await db.query(`GRANT USAGE ON SCHEMA "${schema}" TO "${role}"`);
      await db.query(`REVOKE ALL ON ALL TABLES IN SCHEMA "${schema}" FROM "${role}"`);
    }
    const objects = await db.query(
      `SELECT relname,relkind FROM pg_class WHERE relnamespace=$1::regnamespace AND relkind IN ('r','v')`,
      [schema],
    );
    await db.query(`GRANT EXECUTE ON FUNCTION inputs_valid(uuid), decision_valid(uuid) TO "${runtime}"`);
    for (const { relname, relkind } of objects.rows) {
      const table = pg.escapeIdentifier(relname);
      if (relkind === "v" && /^taxis_[a-z_]+_v1$/.test(relname)) {
        await db.query(`GRANT SELECT ON ${table} TO "${reader}", "${runtime}"`);
      } else if (relkind === "r" && relname !== "schema_migration") {
        await db.query(`GRANT SELECT,INSERT,UPDATE ON ${table} TO "${runtime}"`);
      }
    }
  });
}

export function runtimePool(domain: string) {
  return new pg.Pool({ user: domainNames(domain).runtime, password: process.env.TAXIS_RUNTIME_PASSWORD });
}
