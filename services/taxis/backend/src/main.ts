import pg from "pg";
import { migrate, runtimePool } from "./database.js";
import { http } from "./http.js";
import { httpAdapters, Worker } from "./worker.js";

const domain = process.env.TAXIS_DOMAIN ?? "local";
if (process.argv.includes("--migrate")) {
  const admin = new pg.Pool();
  try {
    await migrate(domain, admin);
  } finally {
    await admin.end();
  }
} else {
  const pool = runtimePool(domain);
  await pool.query("SELECT id FROM project LIMIT 0");
  const worker = new Worker(pool, domain, httpAdapters(process.env.TAXIS_EXECUTORS ?? ""));
  const server = http(pool, domain, process.env.TAXIS_BRIDGE_KEY ?? "").listen(18710);
  let stopping = false;
  async function drain() {
    try {
      await worker.due();
      for (let count = 0; count < 20 && !stopping; count++) {
        if (!(await worker.once())) break;
      }
    } catch (error) {
      console.error(
        "Worker pass failed",
        error instanceof Error && "code" in error ? error.code : "unclassified",
      );
    }
    if (!stopping) setTimeout(drain, 1000).unref();
  }
  void drain();
  for (const signal of ["SIGTERM", "SIGINT"]) {
    process.once(signal, () => {
      stopping = true;
      server.close(() => void pool.end());
    });
  }
}
