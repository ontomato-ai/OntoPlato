import { randomUUID } from "node:crypto";
import { mkdir, chmod, readdir, rm } from "node:fs/promises";
import path from "node:path";
import type pg from "pg";
import type { RuntimeToolDeclaration } from "@ontomato/contracts/agent-runtime-messages";
import type { WorkspaceFile } from "@ontomato/contracts/workspaces";
import type { PlatformTool } from "./platform-tools";
import { RuntimeStore, digest, type Scope } from "./store";
import { allocateUid, type WorkerPolicy } from "./worker";
import { RuntimeError, missing } from "./errors";
import { WorkspaceGit } from "./workspace-git";

export const COMMIT_FILES_TOOL_NAME = "commit_files";

/** Returns the engine-neutral declaration for the workspace selective commit tool. */
export function commitFilesToolDeclaration(): RuntimeToolDeclaration {
  return {
    name: COMMIT_FILES_TOOL_NAME,
    description:
      "Commit specific files in the workspace to git history. Commit only files that you created, modified, or deleted yourself and have already verified (for example after passing checks such as panel check). Pass paths relative to the workspace source tree (inside work/, such as \"application.json\" or \"panels/main/panel.html\", without a leading \"work/\" prefix) and a concise commit message. Other files and unrelated staged changes are left untouched.",
    parameters: {
      type: "object",
      required: ["files", "message"],
      properties: {
        files: {
          type: "array",
          items: { type: "string" },
          minItems: 1,
          description: "Paths relative to the workspace source tree (created, modified, or deleted files to commit).",
        },
        message: {
          type: "string",
          minLength: 1,
          description: "Concise commit message describing what changed.",
        },
      },
      additionalProperties: false,
    },
  };
}

export function workspaceDirectory(root: string, scope: Scope, id: string) {
  return path.join(root, "workspaces", digest([scope, id]));
}
export class Workspaces {
  constructor(private store: RuntimeStore, private root: string, private policy: WorkerPolicy) {}
  git(scope: Scope, id: string) { return new WorkspaceGit(workspaceDirectory(this.root, scope, id)); }
  private activeRunCountSql(alias: string) {
    return `(SELECT COUNT(*)::int FROM ${this.store.table("sessions")} s WHERE s.host_id=${alias}.host_id AND s.domain_id=${alias}.domain_id AND s.workspace_id=${alias}.id AND s.active_run_id IS NOT NULL)`;
  }
  /** With `lock`, a row already locked by an admission fails with PostgreSQL 55P03, which the HTTP layer answers as WORKSPACE_BUSY. */
  async row(scope: Scope, owner: string, id: string, c: pg.Pool | pg.PoolClient = this.store.pool, lock = false) {
    const row = (await c.query(
      `SELECT * FROM ${this.store.table("workspaces")} WHERE host_id=$1 AND domain_id=$2 AND id=$3 AND owner_id=$4${lock ? " FOR UPDATE NOWAIT" : ""}`,
      [scope.hostId, scope.domainId, id, owner],
    )).rows[0];
    if (!row) missing();
    return row;
  }
  private async assertIdle(scope: Scope, id: string, c: pg.PoolClient) {
    const active = await c.query(
      `SELECT 1 FROM ${this.store.table("sessions")} WHERE host_id=$1 AND domain_id=$2 AND workspace_id=$3 AND active_run_id IS NOT NULL LIMIT 1`,
      [scope.hostId, scope.domainId, id],
    );
    if (active.rowCount) throw new RuntimeError(409, "WORKSPACE_BUSY", "Workspace has an active run");
  }
  /**
   * A runtime killed during commit_files leaves index.lock behind, and every later commit would answer "retry" forever.
   * Startup recovery runs this before serving: this process owns the schema and has started no git process yet.
   */
  async releaseStaleIndexLocks() {
    const directory = path.join(this.root, "workspaces");
    const entries = await readdir(directory, { withFileTypes: true }).catch((error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return [];
      throw error;
    });
    await Promise.all(entries.filter(entry => entry.isDirectory())
      .map(entry => new WorkspaceGit(path.join(directory, entry.name)).releaseStaleIndexLock()));
  }
  async view(scope: Scope, row: Record<string, any>) {
    return {
      id: row.id,
      name: row.name,
      activeRunCount: Number(row.active_run_count ?? 0),
      headCommit: await this.git(scope, row.id).head(),
      createdAt: row.created_at.toISOString(),
      updatedAt: row.updated_at.toISOString(),
    };
  }
  async get(scope: Scope, owner: string, id: string) {
    const row = (await this.store.pool.query(
      `SELECT w.*, ${this.activeRunCountSql("w")} AS active_run_count
       FROM ${this.store.table("workspaces")} w
       WHERE w.host_id=$1 AND w.domain_id=$2 AND w.id=$3 AND w.owner_id=$4`,
      [scope.hostId, scope.domainId, id, owner],
    )).rows[0];
    if (!row) missing();
    return this.view(scope, row);
  }
  async states(scope: Scope, workspaces: ReadonlyArray<{ id: string; owner: string }>) {
    const { rows } = await this.store.pool.query<{ id: string; active_run_count: number; updated_at: Date }>(`
      SELECT w.id, ${this.activeRunCountSql("w")} AS active_run_count, w.updated_at
      FROM unnest($3::uuid[], $4::text[]) AS requested(id, owner)
      JOIN ${this.store.table("workspaces")} w ON w.id=requested.id AND w.owner_id=requested.owner
      WHERE w.host_id=$1 AND w.domain_id=$2`,
    [scope.hostId, scope.domainId, workspaces.map(workspace => workspace.id), workspaces.map(workspace => workspace.owner)]);
    if (rows.length !== workspaces.length) missing();
    return rows.map(row => ({ id: row.id, activeRunCount: Number(row.active_run_count), updatedAt: row.updated_at.toISOString() }));
  }
  async list(scope: Scope, owner: string, offset: number, limit: number) {
    const rows = (await this.store.pool.query(
      `SELECT w.*, ${this.activeRunCountSql("w")} AS active_run_count
       FROM ${this.store.table("workspaces")} w
       WHERE w.host_id=$1 AND w.domain_id=$2 AND w.owner_id=$3
       ORDER BY w.updated_at DESC, w.id LIMIT $4 OFFSET $5`,
      [scope.hostId, scope.domainId, owner, limit, offset],
    )).rows;
    return { items: await Promise.all(rows.map(row => this.view(scope, row))) };
  }
  async create(scope: Scope, owner: string, name: string) {
    const id = randomUUID();
    await mkdir(path.join(this.root, "workspaces"), { recursive: true, mode: 0o711 });
    await chmod(path.join(this.root, "workspaces"), 0o711);
    const uid = this.policy.development ? 0 : await allocateUid(this.policy.uidStatePath!);
    const git = this.git(scope, id);
    await git.initialize();
    if (!this.policy.development) await git.own(uid);
    await this.store.pool.query(`INSERT INTO ${this.store.table("workspaces")} (host_id,domain_id,id,owner_id,name,worker_uid) VALUES($1,$2,$3,$4,$5,$6)`, [scope.hostId, scope.domainId, id, owner, name, uid]);
    return this.get(scope, owner, id);
  }
  async rename(scope: Scope, owner: string, id: string, name: string) {
    await this.row(scope, owner, id);
    await this.store.pool.query(`UPDATE ${this.store.table("workspaces")} SET name=$4,updated_at=now() WHERE host_id=$1 AND domain_id=$2 AND id=$3`, [scope.hostId, scope.domainId, id, name]);
    return this.get(scope, owner, id);
  }
  async write<T>(scope: Scope, owner: string, id: string, fn: (git: WorkspaceGit, uid: number) => Promise<T>) {
    return this.store.transaction(async c => {
      const row = await this.row(scope, owner, id, c, true);
      await this.assertIdle(scope, id, c);
      const result = await fn(this.git(scope, id), Number(row.worker_uid));
      await c.query(`UPDATE ${this.store.table("workspaces")} SET updated_at=now() WHERE host_id=$1 AND domain_id=$2 AND id=$3`, [scope.hostId, scope.domainId, id]);
      return result;
    });
  }
  async replace(scope: Scope, owner: string, id: string, files: WorkspaceFile[], message: string, baseline?: WorkspaceFile[]) {
    return this.write(scope, owner, id, async (git, uid) => {
      const worker = this.policy.development ? undefined : uid;
      if (baseline !== undefined) return git.importMerge(files, baseline, message, worker);
      await git.replace(files, worker);
      return { commit: await git.commit(message) };
    });
  }
  async writeFile(scope: Scope, owner: string, id: string, file: WorkspaceFile, message: string) {
    return this.write(scope, owner, id, async (git, uid) =>
      git.writeFile(file, message, this.policy.development ? undefined : uid));
  }
  async restore(scope: Scope, owner: string, id: string, commit: string) {
    return this.write(scope, owner, id, async (git, uid) => {
      await git.replace((await git.export(commit)).files, this.policy.development ? undefined : uid);
      return { commit: await git.commit(`Restore ${commit}`) };
    });
  }
  async delete(scope: Scope, owner: string, id: string, deleteSession: (id: string) => Promise<void>) {
    return this.store.transaction(async c => {
      await this.row(scope, owner, id, c, true);
      await this.assertIdle(scope, id, c);
      const sessions = (await c.query(`SELECT id FROM ${this.store.table("sessions")} WHERE host_id=$1 AND domain_id=$2 AND workspace_id=$3`, [scope.hostId, scope.domainId, id])).rows;
      for (const session of sessions) await deleteSession(session.id);
      await c.query(`DELETE FROM ${this.store.table("workspaces")} WHERE host_id=$1 AND domain_id=$2 AND id=$3`, [scope.hostId, scope.domainId, id]);
      await rm(this.git(scope, id).directory, { recursive: true });
      return { sessionIds: sessions.map(s => s.id as string) };
    });
  }
  /** Commits selected files on behalf of a conversation turn bound to this workspace. */
  async commitFiles(scope: Scope, workspaceId: string, files: readonly string[], message: string) {
    const commit = await this.git(scope, workspaceId).commitFiles(files, message);
    await this.store.pool.query(
      `UPDATE ${this.store.table("workspaces")} SET updated_at=now() WHERE host_id=$1 AND domain_id=$2 AND id=$3`,
      [scope.hostId, scope.domainId, workspaceId],
    );
    return { commit };
  }
  /** Builds the native commit_files platform tool bound to one workspace. */
  commitTool(scope: Scope, workspaceId: string): PlatformTool {
    return {
      declaration: commitFilesToolDeclaration(),
      label: "Commit files",
      executionMode: "sequential",
      replay: "never",
      execute: async (call) => {
        const files = call.args.files as string[];
        const message = String(call.args.message ?? "");
        const value = await this.commitFiles(scope, workspaceId, files, message);
        return {
          result: { content: [{ type: "text", text: JSON.stringify(value) }], details: {} },
          isError: false,
        };
      },
    };
  }
}
