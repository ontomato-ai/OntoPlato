import { afterEach, beforeEach, expect, it } from "vitest";
import express, { type NextFunction, type Request, type Response } from "express";
import type { Server } from "node:http";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { RuntimeError } from "../errors";
import { workspaceRouter } from "../workspace-http";
import { Workspaces } from "../workspaces";
import type { AgentRuntime } from "../runtime";
import type { RuntimeStore } from "../store";

const scope = { hostId: "host", domainId: "domain" };
const workspaceId = "11111111-1111-4111-8111-111111111111";
const ownRun = "22222222-2222-4222-8222-222222222222";
const otherRun = "33333333-3333-4333-8333-333333333333";
let root: string;
let server: Server;
let base: string;
let workspaces: Workspaces;
let activeRunId: string | null;
let recorded: unknown[][];
let runMessages: Array<{ message: Record<string, unknown> }>;

beforeEach(async () => {
  root = await mkdtemp(path.join(os.tmpdir(), "ontomato-run-commit-"));
  activeRunId = ownRun;
  recorded = [];
  runMessages = [{ message: { role: "user", content: "Add the stock page\nwith filters" } }];
  const store = {
    table: (name: string) => name,
    pool: {
      async query(sql: string, values: unknown[]) {
        if (sql.startsWith("SELECT")) return { rows: [{ id: workspaceId, owner_id: "app:demo", active_run_id: activeRunId }] };
        recorded.push(values);
        return { rows: [] };
      },
    },
    run: async (_scope: unknown, id: string) => ({ run: { id, sessionId: "session" } }),
    session: async () => ({ workspaceId }),
    messages: async () => runMessages,
  } as unknown as RuntimeStore;
  workspaces = new Workspaces(store, root, { development: true, python: "python3" });
  await workspaces.git(scope, workspaceId).initialize();
  const app = express();
  app.use(express.json());
  app.use("/v1/workspaces", workspaceRouter({ workspaces } as unknown as AgentRuntime, () => scope));
  app.use((error: RuntimeError, _req: Request, res: Response, _next: NextFunction) => {
    res.status(error.status).json({ code: error.code });
  });
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}/v1/workspaces/${workspaceId}/commit`;
});
afterEach(async () => {
  await new Promise<void>(resolve => server.close(() => resolve()));
  await rm(root, { recursive: true, force: true });
});

const commit = (runId: string) => fetch(base, {
  method: "POST",
  headers: { "Content-Type": "application/json", "X-Workspace-Owner-Id": "app:demo" },
  body: JSON.stringify({ runId }),
});

it("commits the holding run's changes with its message and keeps them as the run's commit", async () => {
  const git = workspaces.git(scope, workspaceId);
  const initial = await git.head();
  await writeFile(path.join(git.tree, "application.json"), "{}");

  const response = await commit(ownRun);
  expect(response.status).toBe(200);
  const { commit: head } = await response.json() as { commit: string };
  expect(head).not.toBe(initial);
  expect(head).toBe(await git.head());
  expect((await git.history(0, 1))[0]).toMatchObject({ id: head, parentIds: [initial], message: "Add the stock page" });
  expect(recorded).toEqual([[scope.hostId, scope.domainId, ownRun, JSON.stringify(head)]]);

  const unchanged = await commit(ownRun);
  expect(await unchanged.json()).toEqual({ commit: head });
  expect(recorded).toHaveLength(1);
});

it("refuses a run that does not hold the workspace without committing", async () => {
  const git = workspaces.git(scope, workspaceId);
  const initial = await git.head();
  await writeFile(path.join(git.tree, "application.json"), "{}");

  const response = await commit(otherRun);
  expect(response.status).toBe(409);
  expect(await response.json()).toEqual({ code: "WORKSPACE_BUSY" });
  activeRunId = null;
  expect((await commit(ownRun)).status).toBe(409);
  expect(await git.head()).toBe(initial);
  expect(recorded).toEqual([]);
});

it("commits a run started from a notification answer or with no input text using its text or a fixed fallback", async () => {
  const git = workspaces.git(scope, workspaceId);
  const initial = await git.head();

  runMessages = [{
    message: {
      role: "notification",
      kind: "agent-answer",
      source: { kind: "user" },
      replyTo: "44444444-4444-4444-8444-444444444444",
      content: "Execute this operation [intent=1: executed]\nsecond line",
      timestamp: 1,
    },
  }];
  await writeFile(path.join(git.tree, "panel.json"), '{"v":1}');
  const afterAnswer = await workspaces.saveSession(scope, "session", ownRun);
  expect(afterAnswer).not.toBeNull();
  expect(afterAnswer).not.toBe(initial);
  expect((await git.history(0, 1))[0]).toMatchObject({
    id: afterAnswer,
    message: "Execute this operation [intent=1: executed]",
  });

  runMessages = [];
  await writeFile(path.join(git.tree, "panel.json"), '{"v":2}');
  const afterFallback = await workspaces.saveSession(scope, "session", ownRun);
  expect(afterFallback).not.toBeNull();
  expect(afterFallback).not.toBe(afterAnswer);
  expect((await git.history(0, 1))[0]).toMatchObject({
    id: afterFallback,
    message: "Update workspace",
  });
});
