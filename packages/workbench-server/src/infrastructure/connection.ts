import { initializePostgres, closePostgres } from "./postgres";
import { closeDataEnginePool } from "./data-engine-postgres.js";
let initialized = false;
export async function initializeConnection() {
  if (!initialized) {
    await initializePostgres();
    initialized = true;
  }
}
export async function closeConnection() {
  await Promise.all([closePostgres(), closeDataEnginePool()]);
  initialized = false;
}
