import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { randomUUID } from "node:crypto";
import pg from "pg";
import { RuntimeStore } from "../store";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

describe("persisted model call ledger and statistics", () => {
  const schema = "model_calls_" + randomUUID().replaceAll("-", "");
  const scope = { hostId: "host-a", domainId: "domain-a" };
  const sessionId = randomUUID();
  const runId = randomUUID();
  let store: RuntimeStore;

  beforeAll(async () => {
    store = new RuntimeStore(database!, schema);
    await store.initialize();
    await store.pool.query(
      `INSERT INTO ${store.table("sessions")} (host_id, domain_id, id) VALUES ($1,$2,$3)`,
      [scope.hostId, scope.domainId, sessionId],
    );
    await store.pool.query(
      `INSERT INTO ${store.table("runs")} (host_id, domain_id, id, session_id, run, stream_id)
       VALUES ($1,$2,$3,$4,$5::jsonb,$6)`,
      [scope.hostId, scope.domainId, runId, sessionId, JSON.stringify({ id: runId, sessionId }), randomUUID()],
    );
  });

  afterAll(async () => {
    await store.close();
    const pool = new pg.Pool({ connectionString: database });
    await pool.query(`DROP SCHEMA "${schema}" CASCADE`);
    await pool.end();
  });

  it("records started, completed, failed and still-running calls with usage aggregates", async () => {
    const first = randomUUID();
    const second = randomUUID();
    const third = randomUUID();
    const base = { sessionId, model: "chat-default", provider: "openai", upstream: "gpt-default", engine: "pi" };
    await store.startModelCall(scope, runId, {
      id: first,
      startedAt: "2026-12-26T08:00:00.000Z",
      ...base,
    });
    await store.finishModelCall(scope, runId, first, {
      status: "completed",
      endedAt: "2026-12-26T08:00:01.200Z",
      durationMs: 1200,
      stopReason: "stop",
      usage: { input: 100, output: 50, totalTokens: 150, cacheRead: 0, cacheWrite: 0 },
    });
    await store.startModelCall(scope, runId, {
      id: second,
      startedAt: "2026-12-27T09:00:00.000Z",
      ...base,
    });
    await store.finishModelCall(scope, runId, second, {
      status: "failed",
      endedAt: "2026-12-27T09:00:00.500Z",
      durationMs: 500,
      stopReason: "error",
      errorMessage: "upstream failed",
    });
    await store.startModelCall(scope, runId, {
      id: third,
      startedAt: "2026-12-28T10:00:00.000Z",
      ...base,
    });

    const all = await store.modelCallStats(scope, {});
    expect(all.byModel).toEqual([
      {
        model: "chat-default",
        provider: "openai",
        engine: "pi",
        calls: 3,
        failures: 1,
        aborted: 0,
        durationMs: 1700,
        inputTokens: 100,
        outputTokens: 50,
        totalTokens: 150,
      },
    ]);
    expect(all.byDay.map((row) => row.date)).toEqual(["2026-12-26", "2026-12-27", "2026-12-28"]);

    const ranged = await store.modelCallStats(scope, {
      from: "2026-12-27T00:00:00.000Z",
      to: "2026-12-27T23:59:59.999Z",
    });
    expect(ranged.byModel[0]).toMatchObject({ calls: 1, failures: 1, durationMs: 500 });
    expect(ranged.byDay).toEqual([
      { date: "2026-12-27", calls: 1, failures: 1, durationMs: 500, totalTokens: 0 },
    ]);
    expect((await store.modelCallStats({ hostId: "host-a", domainId: "domain-b" }, {})).byModel).toEqual([]);
  });
});
