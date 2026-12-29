import pg from "pg";
import { migrate, runtimePool } from "./database.js";
import { http } from "./http.js";
import { execute } from "./engine.js";
import { TriggerReader } from "./triggers.js";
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
  await pool.query("SELECT criterion,late_policy FROM goal LIMIT 0");
  await pool.query("SELECT review_due_at FROM taxis_effect_review_v1 LIMIT 0");
  await pool.query("SELECT can_retry FROM taxis_effect_decision_v1 LIMIT 0");
  await pool.query("SELECT assignment_id,draft_item FROM runtime_binding LIMIT 0");
  await pool.query("SELECT revision,execution_actor FROM execution_resource LIMIT 0");
  await pool.query("SELECT revision FROM execution_adapter LIMIT 0");
  const worker = new Worker(
    pool,
    domain,
    httpAdapters(process.env.TAXIS_EXECUTORS ?? "", {
      domain,
      bridgeKey: process.env.TAXIS_BRIDGE_KEY ?? "",
      platformUrl: process.env.TAXIS_PLATFORM_URL,
      platformDomain: process.env.TAXIS_PLATFORM_DOMAIN_ID,
    }),
  );
  const server = http(pool, domain, process.env.TAXIS_BRIDGE_KEY ?? "", worker.adapters.profiles).listen(
    18710,
  );
  const triggers = new TriggerReader(
    pool,
    process.env.TAXIS_TRIGGERS ?? "",
    async (actor, projectId, commandId, payload) => {
      await execute(
        pool,
        { actor, domain, system: true },
        { schemaVersion: 1, commandName: "ConsumeTrigger", projectId, commandId, payload },
      );
    },
  );
  let stopping = false;
  let reading = false;
  async function drain() {
    try {
      if (!reading) {
        reading = true;
        void triggers.due().finally(() => {
          reading = false;
        });
      }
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
