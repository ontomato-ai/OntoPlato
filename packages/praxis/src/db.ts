import pg from "pg";

const { Pool } = pg;

export type Db = pg.Pool;

export function createPool(connectionString: string): Db {
  return new Pool({ connectionString, max: 10 });
}
