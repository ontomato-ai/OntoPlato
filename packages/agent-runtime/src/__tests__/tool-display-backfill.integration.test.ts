import { randomUUID } from "node:crypto";
import pg from "pg";
import { expect, it } from "vitest";
import { describeCodexTool } from "../adapters/codex/events";
import { describePiTool } from "../adapters/pi";
import { RuntimeStore } from "../store";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

it("gives tool calls stored before displays existed theirs once, from their own session's engine", async () => {
  const schema = "tool_display_" + randomUUID().replaceAll("-", "");
  const admin = new pg.Pool({ connectionString: database });
  const store = new RuntimeStore(database, schema);
  const [host, domain] = ["host", "domain"];
  const sessions = { pi: randomUUID(), codex: randomUUID() };
  try {
    await store.initialize();
    const legacy = async (engine: "pi" | "codex", toolName: string, args: object) => {
      const sessionId = sessions[engine];
      const runId = randomUUID();
      await store.pool.query(`INSERT INTO ${store.table("sessions")}(host_id,domain_id,id,engine) VALUES($1,$2,$3,$4)`,
        [host, domain, sessionId, engine]);
      await store.pool.query(`INSERT INTO ${store.table("runs")}(host_id,domain_id,id,session_id,run,stream_id) VALUES($1,$2,$3,$4,'{}',$5)`,
        [host, domain, runId, sessionId, randomUUID()]);
      const message = { role: "assistant", content: [{ type: "toolCall", id: "call", name: toolName, arguments: args }] };
      await store.pool.query(`INSERT INTO ${store.table("messages")}(host_id,domain_id,id,session_id,run_id,seq,message) VALUES($1,$2,$3,$4,$5,1,$6)`,
        [host, domain, randomUUID(), sessionId, runId, message]);
      const envelope = { sessionId, event: { type: "tool_execution_start", toolCallId: "call", toolName, args } };
      await store.pool.query(`INSERT INTO ${store.table("events")}(host_id,domain_id,run_id,seq,envelope) VALUES($1,$2,$3,1,$4)`,
        [host, domain, runId, envelope]);
    };
    await legacy("pi", "bash", { command: "node skills/query/run.mjs" });
    await legacy("codex", "apply_patch", { changes: [{ path: "a.md", diff: "", kind: { type: "update" } }] });

    const describers = { pi: describePiTool, codex: describeCodexTool } as Record<string, typeof describePiTool>;
    const describe = (engine: string, name: string, args: Parameters<typeof describePiTool>[1]) => describers[engine]!(name, args);
    await store.backfillToolDisplay(describe);
    await store.backfillToolDisplay(() => { throw new Error("Already converted records are not read again"); });

    const read = async (sessionId: string) => ({
      message: (await store.pool.query(`SELECT message FROM ${store.table("messages")} WHERE session_id=$1`, [sessionId])).rows[0].message,
      event: (await store.pool.query(`SELECT envelope FROM ${store.table("events")} WHERE envelope->>'sessionId'=$1`, [sessionId])).rows[0].envelope.event,
    });
    const pi = await read(sessions.pi);
    expect(pi.message.content[0].display).toEqual({ kind: "command", command: "node skills/query/run.mjs" });
    expect(pi.event.display).toEqual({ kind: "command", command: "node skills/query/run.mjs" });
    const codex = await read(sessions.codex);
    expect(codex.message.content[0].display).toEqual({ kind: "file_change", paths: ["a.md"] });
    expect(codex.event.display).toEqual({ kind: "file_change", paths: ["a.md"] });
  } finally {
    await store.close();
    await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await admin.end();
  }
});
