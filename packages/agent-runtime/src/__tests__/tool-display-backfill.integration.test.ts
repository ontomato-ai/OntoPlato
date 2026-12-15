import { randomUUID } from "node:crypto";
import pg from "pg";
import { expect, it } from "vitest";
import { codexPlugin } from "../adapters/codex";
import { piPlugin } from "../adapters/pi";
import { toolDisplay } from "../engine-turn";
import { RuntimeStore } from "../store";

const database = process.env.RUNTIME_TEST_DATABASE_URL;
if (!database) throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");

it("gives tool calls stored before displays existed theirs once, from their own session's engine", async () => {
  const schema = "tool_display_" + randomUUID().replaceAll("-", "");
  const admin = new pg.Pool({ connectionString: database });
  const store = new RuntimeStore(database, schema);
  const [host, domain] = ["host", "domain"];
  const sessions = { pi: randomUUID(), codex: randomUUID(), codexCommand: randomUUID() };
  try {
    await store.initialize();
    const legacy = async (session: keyof typeof sessions, toolName: string, args: object) => {
      const sessionId = sessions[session];
      const engine = session === "pi" ? "pi" : "codex";
      const runId = randomUUID();
      await store.pool.query(`INSERT INTO ${store.table("sessions")}(host_id,domain_id,id,engine) VALUES($1,$2,$3,$4)`,
        [host, domain, sessionId, engine]);
      await store.pool.query(`INSERT INTO ${store.table("runs")}(host_id,domain_id,id,session_id,run,stream_id) VALUES($1,$2,$3,$4,'{}',$5)`,
        [host, domain, runId, sessionId, randomUUID()]);
      const message = { role: "assistant", content: [{ type: "toolCall", id: "call", name: toolName, arguments: args }] };
      await store.pool.query(`INSERT INTO ${store.table("messages")}(host_id,domain_id,id,session_id,run_id,seq,message) VALUES($1,$2,$3,$4,$5,1,$6)`,
        [host, domain, randomUUID(), sessionId, runId, message]);
      const events = [
        { type: "message_end", messageId: randomUUID(), messageSeq: 1, contextSeq: 1, message },
        { type: "tool_execution_start", toolCallId: "call", toolName, args },
        // A stored end carries no arguments: it takes the display decided for its call.
        { type: "tool_execution_end", toolCallId: "call", toolName, isError: false, result: { content: [], details: { artifactIds: [] } } },
        // Arguments or results that merely look like tool records are left as they are.
        { type: "agent_end", messages: [message], status: "stopped", stopReason: "stop", errorMessage: null, answerMessageId: null,
          outcome: { type: "toolCall", name: "lookalike" } },
      ];
      for (const [seq, event] of events.entries())
        await store.pool.query(`INSERT INTO ${store.table("events")}(host_id,domain_id,run_id,seq,envelope) VALUES($1,$2,$3,$4,$5)`,
          [host, domain, runId, seq + 1, { sessionId, event }]);
    };
    await legacy("pi", "bash", { command: "node skills/query/run.mjs" });
    await legacy("codex", "apply_patch", { changes: [{ path: "a.md", diff: "", kind: { type: "update" } }] });
    // Earlier Codex adapters recorded the command tool under another name.
    await legacy("codexCommand", "exec_command", { command: "ls", cwd: "/workspace" });

    const plugins = { pi: piPlugin, codex: codexPlugin } as Record<string, typeof piPlugin>;
    await store.backfillToolDisplay((engine, name, args) => {
      const plugin = plugins[engine]!;
      return toolDisplay(plugin, plugin.storedToolNames?.[name] ?? name, args);
    });
    await store.backfillToolDisplay(() => { throw new Error("Already converted records are not read again"); });

    const read = async (sessionId: string) => ({
      message: (await store.pool.query(`SELECT message FROM ${store.table("messages")} WHERE session_id=$1`, [sessionId])).rows[0].message,
      events: (await store.pool.query(`SELECT envelope FROM ${store.table("events")} WHERE envelope->>'sessionId'=$1 ORDER BY seq`, [sessionId]))
        .rows.map(row => row.envelope.event),
    });
    for (const [sessionId, display] of [
      [sessions.pi, { kind: "command", command: "node skills/query/run.mjs" }],
      [sessions.codex, { kind: "file_change", paths: ["a.md"] }],
      [sessions.codexCommand, { kind: "command", command: "ls" }],
    ] as const) {
      const { message, events: [ended, start, end, agentEnd] } = await read(sessionId);
      expect(message.content[0].display).toEqual(display);
      expect(ended.message.content[0].display).toEqual(display);
      expect(start.display).toEqual(display);
      expect(end.display).toEqual(display);
      expect(agentEnd.messages[0].content[0].display).toEqual(display);
      expect(agentEnd.outcome).toEqual({ type: "toolCall", name: "lookalike" });
    }
  } finally {
    await store.close();
    await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await admin.end();
  }
});
