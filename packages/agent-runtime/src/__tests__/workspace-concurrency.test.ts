import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import express, { type NextFunction, type Request, type Response } from "express";
import type { Server } from "node:http";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { randomUUID } from "node:crypto";
import type pg from "pg";
import { runtimeStartRunRequestSchema, type RuntimeRun } from "@ontomato/contracts/agent-runtime";
import { RuntimeError } from "../errors";
import { bindPlatformTools } from "../platform-tools";
import { AgentRuntime } from "../runtime";
import { RuntimeStore, type Scope } from "../store";
import { workspaceRouter } from "../workspace-http";
import { Workspaces } from "../workspaces";

const scope: Scope = { hostId: "host", domainId: "domain" };
const owner = "app:demo";
const workspaceId = "11111111-1111-4111-8111-111111111111";
const sessionA = "22222222-2222-4222-8222-222222222222";
const sessionB = "33333333-3333-4333-8333-333333333333";
const standaloneSession = "44444444-4444-4444-8444-444444444444";

interface WorkspaceRow {
  host_id: string;
  domain_id: string;
  id: string;
  owner_id: string;
  name: string;
  worker_uid: number;
  created_at: Date;
  updated_at: Date;
}

interface SessionRow {
  host_id: string;
  domain_id: string;
  id: string;
  workspace_id: string | null;
  active_run_id: string | null;
  latest_run_id: string | null;
  preparing_run_id: string | null;
  message_seq: number;
  engine: string | null;
  created_at: Date;
  updated_at: Date;
}

/**
 * In-memory PostgreSQL row-lock simulator modeling FOR SHARE vs FOR UPDATE NOWAIT
 * on the workspaces table so admission and whole-tree write concurrency can be verified deterministically.
 */
function createLockingDb() {
  const now = new Date("2026-12-09T00:00:00Z");
  const workspaces = new Map<string, WorkspaceRow>([
    [workspaceId, {
      host_id: scope.hostId, domain_id: scope.domainId, id: workspaceId,
      owner_id: owner, name: "Demo", worker_uid: 0, created_at: now, updated_at: now,
    }],
  ]);
  const sessions = new Map<string, SessionRow>([
    [sessionA, {
      host_id: scope.hostId, domain_id: scope.domainId, id: sessionA, workspace_id: workspaceId,
      active_run_id: null, latest_run_id: null, preparing_run_id: null, message_seq: 0,
      engine: null, created_at: now, updated_at: now,
    }],
    [sessionB, {
      host_id: scope.hostId, domain_id: scope.domainId, id: sessionB, workspace_id: workspaceId,
      active_run_id: null, latest_run_id: null, preparing_run_id: null, message_seq: 0,
      engine: null, created_at: now, updated_at: now,
    }],
    [standaloneSession, {
      host_id: scope.hostId, domain_id: scope.domainId, id: standaloneSession, workspace_id: null,
      active_run_id: null, latest_run_id: null, preparing_run_id: null, message_seq: 0,
      engine: null, created_at: now, updated_at: now,
    }],
  ]);
  const runs = new Map<string, { run: RuntimeRun; seq: number; stream_id: string }>();
  const events = new Map<string, Array<{ seq: number; envelope: unknown }>>();
  const admissions = new Map<string, { key: string; operation: string; fingerprint: string; session_id: string; deleted: boolean }>();

  let exclusiveHolder: symbol | null = null;
  const shareHolders = new Set<symbol>();
  const waiters: Array<() => void> = [];
  const hooks: {
    afterShareLock?: () => Promise<void>;
    onShareAcquire?: () => void;
  } = {};

  function notifyWaiters() {
    const pending = waiters.splice(0);
    for (const wake of pending) wake();
  }

  async function acquireShare(tx: symbol) {
    while (exclusiveHolder !== null && exclusiveHolder !== tx) {
      await new Promise<void>(resolve => waiters.push(resolve));
    }
    shareHolders.add(tx);
    hooks.onShareAcquire?.();
  }

  function acquireExclusiveNowait(tx: symbol) {
    if (exclusiveHolder !== null && exclusiveHolder !== tx) {
      throw Object.assign(new Error("could not obtain lock on row"), { code: "55P03" });
    }
    if (shareHolders.size > 0 && !(shareHolders.size === 1 && shareHolders.has(tx))) {
      throw Object.assign(new Error("could not obtain lock on row"), { code: "55P03" });
    }
    exclusiveHolder = tx;
  }

  function releaseLocks(tx: symbol) {
    if (exclusiveHolder === tx) exclusiveHolder = null;
    shareHolders.delete(tx);
    notifyWaiters();
  }

  function activeCount(wsId: string): number {
    let count = 0;
    for (const s of sessions.values()) {
      if (s.workspace_id === wsId && s.active_run_id !== null) count++;
    }
    return count;
  }

  async function runQuery(tx: symbol | null, sql: string, params: unknown[] = []): Promise<{ rows: any[]; rowCount: number }> {
    const normalized = sql.replace(/\s+/g, " ").trim();

    if (normalized.startsWith("SELECT pg_advisory_xact_lock")) {
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('SELECT id FROM "test"."workspaces"') && normalized.includes("FOR SHARE")) {
      const ws = workspaces.get(String(params[2]));
      if (!ws) return { rows: [], rowCount: 0 };
      await acquireShare(tx!);
      await hooks.afterShareLock?.();
      if (!workspaces.has(String(params[2]))) return { rows: [], rowCount: 0 };
      return { rows: [{ id: ws.id }], rowCount: 1 };
    }

    if (normalized.startsWith('SELECT * FROM "test"."workspaces"') && normalized.includes("FOR UPDATE NOWAIT")) {
      const ws = workspaces.get(String(params[2]));
      if (!ws || ws.owner_id !== params[3]) return { rows: [], rowCount: 0 };
      acquireExclusiveNowait(tx!);
      return { rows: [ws], rowCount: 1 };
    }

    if (normalized.startsWith('SELECT * FROM "test"."workspaces"')) {
      const ws = workspaces.get(String(params[2]));
      if (!ws || ws.owner_id !== params[3]) return { rows: [], rowCount: 0 };
      return { rows: [ws], rowCount: 1 };
    }

    if (normalized.startsWith("SELECT w.*,") && normalized.includes('"test"."workspaces" w')) {
      const ws = workspaces.get(String(params[2]));
      if (!ws || ws.owner_id !== params[3]) return { rows: [], rowCount: 0 };
      return { rows: [{ ...ws, active_run_count: activeCount(ws.id) }], rowCount: 1 };
    }

    if (normalized.startsWith("SELECT w.id,") && normalized.includes("unnest")) {
      const ids = params[2] as string[];
      const owners = params[3] as string[];
      const rows = ids.flatMap((id, idx) => {
        const ws = workspaces.get(id);
        if (!ws || ws.owner_id !== owners[idx]) return [];
        return [{ id: ws.id, active_run_count: activeCount(ws.id), updated_at: ws.updated_at }];
      });
      return { rows, rowCount: rows.length };
    }

    if (normalized.startsWith('SELECT 1 FROM "test"."sessions"') && normalized.includes("active_run_id IS NOT NULL")) {
      const wsId = String(params[2]);
      const busy = [...sessions.values()].some(s => s.workspace_id === wsId && s.active_run_id !== null);
      return { rows: busy ? [{ "?column?": 1 }] : [], rowCount: busy ? 1 : 0 };
    }

    if (normalized.startsWith('SELECT id FROM "test"."sessions"') && normalized.includes("workspace_id=$3")) {
      const wsId = String(params[2]);
      const rows = [...sessions.values()].filter(s => s.workspace_id === wsId).map(s => ({ id: s.id }));
      return { rows, rowCount: rows.length };
    }

    if (normalized.startsWith('SELECT * FROM "test"."sessions"')) {
      const s = sessions.get(String(params[2]));
      return { rows: s ? [s] : [], rowCount: s ? 1 : 0 };
    }

    if (normalized.startsWith('SELECT * FROM "test"."admissions"')) {
      const a = admissions.get(String(params[2]));
      return { rows: a ? [a] : [], rowCount: a ? 1 : 0 };
    }

    if (normalized.startsWith('INSERT INTO "test"."admissions"')) {
      const key = String(params[2]);
      admissions.set(key, {
        key, operation: String(params[3]), fingerprint: String(params[4]),
        session_id: String(params[5]), deleted: false,
      });
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('INSERT INTO "test"."runs"')) {
      const id = String(params[2]);
      const run = structuredClone(params[4] as RuntimeRun);
      runs.set(id, { run, seq: 2, stream_id: String(params[5]) });
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('SELECT * FROM "test"."runs"')) {
      const entry = runs.get(String(params[2]));
      return { rows: entry ? [{ run: structuredClone(entry.run), seq: String(entry.seq), stream_id: entry.stream_id }] : [], rowCount: entry ? 1 : 0 };
    }

    if (normalized.startsWith('SELECT host_id,domain_id,id FROM "test"."runs"') && normalized.includes("running")) {
      const rows = [...runs.entries()]
        .filter(([, entry]) => entry.run.status === "running")
        .map(([id]) => ({ host_id: scope.hostId, domain_id: scope.domainId, id }));
      return { rows, rowCount: rows.length };
    }

    if (normalized.startsWith('UPDATE "test"."runs" SET stream_id=$4')) {
      const entry = runs.get(String(params[2]));
      if (entry) entry.stream_id = String(params[3]);
      return { rows: [], rowCount: entry ? 1 : 0 };
    }

    if (normalized.startsWith('UPDATE "test"."runs" SET seq=$4')) {
      const entry = runs.get(String(params[2]));
      if (entry) {
        entry.seq = Number(params[3]);
        if (normalized.includes(",run=$5")) entry.run = structuredClone(params[4] as RuntimeRun);
      }
      return { rows: [], rowCount: entry ? 1 : 0 };
    }

    if (normalized.startsWith('UPDATE "test"."sessions" SET active_run_id=$4')) {
      const s = sessions.get(String(params[2]));
      if (s) {
        s.active_run_id = String(params[3]);
        s.latest_run_id = String(params[3]);
        s.preparing_run_id = null;
        s.message_seq = Math.max(s.message_seq, Number(params[4]));
        s.engine = s.engine ?? String(params[5]);
        s.updated_at = new Date();
      }
      return { rows: [], rowCount: s ? 1 : 0 };
    }

    if (normalized.startsWith('UPDATE "test"."sessions" SET message_seq=')) {
      const s = sessions.get(String(params[2]));
      if (s) {
        s.message_seq += 1;
        return { rows: [{ message_seq: String(s.message_seq), context_seq: String(s.message_seq) }], rowCount: 1 };
      }
      return { rows: [], rowCount: 0 };
    }

    if (normalized.startsWith('UPDATE "test"."sessions" SET active_run_id=NULL')) {
      const s = sessions.get(String(params[2]));
      if (s && s.active_run_id === params[3]) {
        s.active_run_id = null;
        s.updated_at = new Date();
      }
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('UPDATE "test"."sessions" SET preparing_run_id=NULL')) {
      for (const s of sessions.values()) s.preparing_run_id = null;
      return { rows: [], rowCount: sessions.size };
    }

    if (normalized.startsWith('UPDATE "test"."admissions" SET intent=')) {
      return { rows: [], rowCount: 0 };
    }

    if (normalized.startsWith('UPDATE "test"."workspaces" SET updated_at=now()')) {
      const ws = workspaces.get(String(params[2]));
      if (ws) ws.updated_at = new Date();
      return { rows: [], rowCount: ws ? 1 : 0 };
    }

    if (normalized.startsWith('DELETE FROM "test"."workspaces"')) {
      workspaces.delete(String(params[2]));
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('DELETE FROM "test"."sessions"')) {
      sessions.delete(String(params[2]));
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('INSERT INTO "test"."messages"') || normalized.startsWith('DELETE FROM "test"."messages"')) {
      return { rows: [], rowCount: 1 };
    }

    if (
      normalized.startsWith('SELECT id,run_id AS "runId",seq,context_seq,message FROM "test"."messages"')
      || normalized.startsWith('SELECT seq,context_seq,run_id FROM "test"."messages"')
    ) {
      return { rows: [], rowCount: 0 };
    }

    if (normalized.startsWith('INSERT INTO "test"."events"')) {
      const id = String(params[2]);
      const list = events.get(id) ?? [];
      list.push({ seq: Number(params[3]), envelope: params[4] });
      events.set(id, list);
      return { rows: [], rowCount: 1 };
    }

    if (normalized.startsWith('SELECT envelope FROM "test"."events"') || normalized.startsWith('SELECT e.envelope FROM "test"."events" e')) {
      const id = String(params[2]);
      const list = (events.get(id) ?? []).map(e => ({ envelope: e.envelope }));
      if (normalized.includes("tool_execution_start")) {
        return { rows: [], rowCount: 0 };
      }
      return { rows: list, rowCount: list.length };
    }

    throw new Error(`Unhandled SQL in test harness: ${normalized}`);
  }

  const pool = {
    query: (sql: string, params?: unknown[]) => runQuery(null, sql, params),
  } as unknown as pg.Pool;

  const store = Object.assign(Object.create(RuntimeStore.prototype) as RuntimeStore, {
    schema: "test",
    pool,
    async transaction<T>(fn: (c: pg.PoolClient) => Promise<T>): Promise<T> {
      const tx = Symbol("tx");
      const client = {
        query: (sql: string, params?: unknown[]) => runQuery(tx, sql, params),
      } as unknown as pg.PoolClient;
      try {
        return await fn(client);
      } finally {
        releaseLocks(tx);
      }
    },
  });

  return { store, workspaces, sessions, runs, hooks };
}

function makeRun(sessionId: string, runId = randomUUID()): RuntimeRun {
  const definition = runtimeStartRunRequestSchema.parse({
    language: "en",
    definition: { systemPrompt: "Build app", modelId: null, skills: [], externalMcp: [], sandbox: { limits: {} } },
    input: { role: "user", content: "Edit files", timestamp: 1 },
  }).definition;
  return {
    id: runId,
    sessionId,
    domainId: scope.domainId,
    correlationId: runId,
    language: "en",
    definition,
    status: "running",
    createdAt: new Date("2026-12-09T00:00:00Z").toISOString(),
    finishedAt: null,
    stopReason: null,
    errorMessage: null,
    answerMessageId: null,
    resolvedSkills: [],
  };
}

let root: string;
let server: Server;
let baseUrl: string;
let db: ReturnType<typeof createLockingDb>;
let workspaces: Workspaces;

beforeEach(async () => {
  root = await mkdtemp(path.join(os.tmpdir(), "ontomato-ws-conc-"));
  db = createLockingDb();
  workspaces = new Workspaces(db.store, root, { development: true, python: "python3" });
  await workspaces.git(scope, workspaceId).initialize();

  const app = express();
  app.use(express.json());
  app.use("/v1/workspaces", workspaceRouter({
    workspaces,
    deleteSession: async (sid: string) => { db.sessions.delete(sid); },
  } as unknown as AgentRuntime, () => scope));
  app.use((_req, _res, next) => next(new RuntimeError(404, "NOT_FOUND", "Not found")));
  app.use((error: unknown, _req: Request, res: Response, _next: NextFunction) => {
    const err = error instanceof RuntimeError ? error : new RuntimeError(500, "INTERNAL_ERROR", String(error));
    res.status(err.status).json({ error: { code: err.code, message: err.message } });
  });
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  baseUrl = `http://127.0.0.1:${(server.address() as { port: number }).port}/v1/workspaces`;
});

afterEach(async () => {
  await new Promise<void>(resolve => server.close(() => resolve()));
  await rm(root, { recursive: true, force: true });
});

const inputMessage = { role: "user" as const, content: "Edit app", timestamp: 1 };

describe("workspace concurrent conversations and commit_files", () => {
  it("allows two sessions bound to the same workspace to run concurrently while preserving SESSION_BUSY", async () => {
    const runA = makeRun(sessionA);
    const runB = makeRun(sessionB);

    await db.store.admit(scope, runA, "fp-a", inputMessage, "pi");
    expect((await workspaces.get(scope, owner, workspaceId)).activeRunCount).toBe(1);

    // Same session still cannot run two turns concurrently.
    await expect(db.store.admit(scope, makeRun(sessionA), "fp-a2", inputMessage, "pi"))
      .rejects.toMatchObject({ status: 409, code: "SESSION_BUSY" });

    // A second session bound to the same workspace admits and runs concurrently.
    await db.store.admit(scope, runB, "fp-b", inputMessage, "pi");
    expect((await workspaces.get(scope, owner, workspaceId)).activeRunCount).toBe(2);
    expect(await workspaces.states(scope, [{ id: workspaceId, owner }])).toMatchObject([
      { id: workspaceId, activeRunCount: 2 },
    ]);
  });

  it("lets each conversation commit only its own files via commit_files and hides the tool without a workspace", async () => {
    const git = workspaces.git(scope, workspaceId);
    const initial = await git.head();

    const boundA = bindPlatformTools({ engineToolNames: [], runId: "run-a", workspaceCommitTool: workspaces.commitTool(scope, workspaceId) });
    const boundB = bindPlatformTools({ engineToolNames: [], runId: "run-b", workspaceCommitTool: workspaces.commitTool(scope, workspaceId) });
    const boundStandalone = bindPlatformTools({ engineToolNames: [], runId: "run-c" });

    expect(boundA.declarations.map(d => d.name)).toContain("commit_files");
    expect(boundStandalone.declarations.map(d => d.name)).not.toContain("commit_files");

    await mkdir(path.join(git.tree, "panels", "a"), { recursive: true });
    await mkdir(path.join(git.tree, "panels", "b"), { recursive: true });
    await writeFile(path.join(git.tree, "panels", "a", "panel.html"), "<section>A</section>");
    await writeFile(path.join(git.tree, "panels", "b", "panel.html"), "<section>B</section>");
    await writeFile(path.join(git.tree, "unrelated-staged.txt"), "staged");
    await git.git("add", "--", "unrelated-staged.txt");

    const resA = await boundA.invoke({
      toolCallId: "tc-a", toolName: "commit_files",
      args: { files: ["panels/a/panel.html"], message: "Add panel A" },
      signal: new AbortController().signal, onUpdate: () => {},
    });
    expect(resA.isError).toBe(false);
    const commitA = JSON.parse((resA.result.content[0] as { text: string }).text).commit as string;

    const resB = await boundB.invoke({
      toolCallId: "tc-b", toolName: "commit_files",
      args: { files: ["panels/b/panel.html"], message: "Add panel B" },
      signal: new AbortController().signal, onUpdate: () => {},
    });
    expect(resB.isError).toBe(false);
    const commitB = JSON.parse((resB.result.content[0] as { text: string }).text).commit as string;

    const history = await git.history(0, 10);
    expect(history.map(c => c.id)).toEqual([commitB, commitA, initial]);
    expect((await git.committedFiles(commitA)).map(f => f.path)).toEqual(["panels/a/panel.html"]);
    expect(await git.diff(commitA, commitB)).toContain("panels/b/panel.html");
    expect(await git.diff(commitA, commitB)).not.toContain("unrelated-staged.txt");

    // Tool rejects empty file list, path escape, unchanged files, and git lock cleanly with isError=true.
    for (const badArgs of [
      { files: [], message: "Empty" },
      { files: ["../outside.txt"], message: "Escape" },
      { files: ["panels/a/panel.html"], message: "Unchanged" },
    ]) {
      const err = await boundA.invoke({
        toolCallId: "tc-err", toolName: "commit_files", args: badArgs,
        signal: new AbortController().signal, onUpdate: () => {},
      });
      expect(err.isError).toBe(true);
    }
  });

  it("rejects restore, replace, importMerge, and delete while any bound conversation is active, and exposes /uncommitted without /commit", async () => {
    const git = workspaces.git(scope, workspaceId);
    const initial = await git.head();
    await writeFile(path.join(git.tree, "application.json"), '{"v":1}');
    const second = await git.commitFiles(["application.json"], "Init app");
    await writeFile(path.join(git.tree, "draft.txt"), "uncommitted");

    // Old /commit route is removed.
    const oldCommit = await fetch(`${baseUrl}/${workspaceId}/commit`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Workspace-Owner-Id": owner },
      body: JSON.stringify({ runId: randomUUID() }),
    });
    expect(oldCommit.status).toBe(404);

    // /uncommitted lists dirty files.
    const uncommitted = await fetch(`${baseUrl}/${workspaceId}/uncommitted`, {
      headers: { "X-Workspace-Owner-Id": owner },
    });
    expect(uncommitted.status).toBe(200);
    expect(await uncommitted.json()).toEqual({ files: ["draft.txt"] });

    // Start a run on sessionA -> whole-tree writes must all refuse with 409 WORKSPACE_BUSY.
    await db.store.admit(scope, makeRun(sessionA), "fp-busy", inputMessage, "pi");

    await expect(workspaces.restore(scope, owner, workspaceId, initial))
      .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY" });
    await expect(workspaces.replace(scope, owner, workspaceId, [{ path: "a.txt", content: "x", encoding: "utf8" }], "Replace"))
      .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY" });
    await expect(workspaces.replace(scope, owner, workspaceId, [{ path: "a.txt", content: "x", encoding: "utf8" }], "Sync", []))
      .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY" });
    await expect(workspaces.delete(scope, owner, workspaceId, async () => {}))
      .rejects.toMatchObject({ status: 409, code: "WORKSPACE_BUSY" });

    expect(await git.head()).toBe(second);
  });

  it("creates no commit when a turn settles or when runtime recovers running runs after restart", async () => {
    const git = workspaces.git(scope, workspaceId);
    const initial = await git.head();

    // 1. Settle a completed turn with uncommitted changes -> no commit created.
    const runA = makeRun(sessionA);
    const admitted = await db.store.admit(scope, runA, "fp-settle", inputMessage, "pi");
    await writeFile(path.join(git.tree, "uncommitted-a.txt"), "wip");

    const runtime = Object.assign(Object.create(AgentRuntime.prototype) as AgentRuntime, {
      options: { eventBufferSize: 32 },
      store: db.store,
      workspaces,
      locks: new Map(),
      waiters: new Map(),
      sessionRunSubscribers: new Map(),
      sessionEngines: { settled: async () => {} },
      channel: { nextLocked: async () => undefined, stopped: async () => {} },
    });
    const active = {
      scope, run: runA, sealed: false, pending: new Map(), subscribers: new Set(),
      frames: [], lostThrough: 0, streamId: admitted.streamId, nextSeq: admitted.seq + 1,
    };
    await (runtime as unknown as { settle: (a: unknown, r: string, f: null) => Promise<void> }).settle(active, "stop", null);

    expect(await git.head()).toBe(initial);
    expect((await db.store.run(scope, runA.id)).run.status).toBe("stopped");
    expect(await git.uncommittedFiles()).toEqual(["uncommitted-a.txt"]);
    expect((await workspaces.get(scope, owner, workspaceId)).activeRunCount).toBe(0);

    // 2. Runtime restart recovery finishes running runs without committing uncommitted files.
    const runB = makeRun(sessionB);
    await db.store.admit(scope, runB, "fp-crash", inputMessage, "pi");
    await writeFile(path.join(git.tree, "uncommitted-b.txt"), "wip-crash");

    await db.store.recover();
    expect(await git.head()).toBe(initial);
    const recovered = (await db.store.run(scope, runB.id)).run;
    expect(recovered.status).toBe("stopped");
    expect(recovered.stopReason).toBe("aborted");
    expect(await git.uncommittedFiles()).toEqual(["uncommitted-a.txt", "uncommitted-b.txt"]);
    expect((await workspaces.get(scope, owner, workspaceId)).activeRunCount).toBe(0);
  });

  it("clears an index.lock left by a killed runtime on restart so commit_files succeeds again", async () => {
    const git = workspaces.git(scope, workspaceId);
    await writeFile(path.join(git.tree, "panel.html"), "<section>After crash</section>");
    // A runtime killed while git held the index leaves this file behind.
    await writeFile(path.join(git.repository, "index.lock"), "");
    await expect(workspaces.commitFiles(scope, workspaceId, ["panel.html"], "Before recovery"))
      .rejects.toMatchObject({ status: 409, code: "COMMIT_LOCKED" });

    await workspaces.releaseStaleIndexLocks();

    const { commit } = await workspaces.commitFiles(scope, workspaceId, ["panel.html"], "After recovery");
    expect(await git.head()).toBe(commit);
    expect(await git.uncommittedFiles()).toEqual([]);
  });

  it("prevents interleaving between run admission (FOR SHARE) and whole-tree rewrite (FOR UPDATE NOWAIT)", async () => {
    const git = workspaces.git(scope, workspaceId);
    const initial = await git.head();

    // Case A: While admission holds FOR SHARE on workspaces, restore fails immediately with the row-lock error
    // (55P03) that the runtime HTTP error handler answers as 409 WORKSPACE_BUSY.
    let releaseAdmit!: () => void;
    let admitLocked!: () => void;
    const admitPaused = new Promise<void>(resolve => { admitLocked = resolve; });
    const admitGate = new Promise<void>(resolve => { releaseAdmit = resolve; });
    db.hooks.afterShareLock = async () => {
      admitLocked();
      await admitGate;
    };

    const runA = makeRun(sessionA);
    const admitPromise = db.store.admit(scope, runA, "fp-race-a", inputMessage, "pi");
    await admitPaused;

    await expect(workspaces.restore(scope, owner, workspaceId, initial))
      .rejects.toMatchObject({ code: "55P03" });

    releaseAdmit();
    await admitPromise;
    db.hooks.afterShareLock = undefined;

    // Clear active run so we can test Case B.
    await db.store.finish(scope, runA.id, "stop", null);
    expect((await workspaces.get(scope, owner, workspaceId)).activeRunCount).toBe(0);

    // Case B: While whole-tree write holds FOR UPDATE NOWAIT, admission blocks on FOR SHARE until write commits.
    const timeline: string[] = [];
    let releaseWrite!: () => void;
    let writeEntered!: () => void;
    const writeStarted = new Promise<void>(resolve => { writeEntered = resolve; });
    const writeGate = new Promise<void>(resolve => { releaseWrite = resolve; });

    db.hooks.onShareAcquire = () => { timeline.push("admit:share-acquired"); };

    const writePromise = workspaces.write(scope, owner, workspaceId, async (g) => {
      timeline.push("write:start");
      writeEntered();
      await writeGate;
      await g.replace([{ path: "synced.txt", content: "fresh", encoding: "utf8" }]);
      const commit = await g.commit("Whole-tree rewrite");
      timeline.push("write:body-done");
      return { commit };
    });
    await writeStarted;

    const runB = makeRun(sessionB);
    let admitResolved = false;
    const admitBPromise = db.store.admit(scope, runB, "fp-race-b", inputMessage, "pi").then(result => {
      admitResolved = true;
      timeline.push("admit:committed");
      return result;
    });

    // Give microtasks a chance to run: admission must remain blocked while write holds FOR UPDATE.
    await new Promise(resolve => setTimeout(resolve, 25));
    expect(admitResolved).toBe(false);
    expect(db.sessions.get(sessionB)!.active_run_id).toBeNull();

    releaseWrite();
    await writePromise;
    await admitBPromise;

    expect(timeline).toEqual([
      "write:start",
      "write:body-done",
      "admit:share-acquired",
      "admit:committed",
    ]);
    expect((await git.content("synced.txt")).toString()).toBe("fresh");
    expect(db.sessions.get(sessionB)!.active_run_id).toBe(runB.id);
    expect(vi.isMockFunction(workspaces.write)).toBe(false);
  });
});
