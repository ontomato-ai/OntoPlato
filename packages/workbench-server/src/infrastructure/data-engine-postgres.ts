import pg from "pg";
import { createLogger } from "../logging/logger";

const logger = createLogger("data-engine-postgres");

let pool: pg.Pool | null = null;

/** A separate pool for the data-engine database, never the workbench database. */
export function getDataEnginePool(): pg.Pool {
  if (!pool) {
    const connectionString = (process.env.DATA_ENGINE_DATABASE_URL || "").trim();
    if (!connectionString) throw new Error("DATA_ENGINE_DATABASE_URL is not configured");
    pool = new pg.Pool({ connectionString, max: 4, idleTimeoutMillis: 30_000 });
    pool.on("error", (error) => logger.error("Data-engine PostgreSQL pool error", error));
  }
  return pool;
}

export async function closeDataEnginePool(): Promise<void> {
  if (pool) {
    await pool.end();
    pool = null;
  }
}
