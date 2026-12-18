import { createServer, type Server } from "node:http";
import { mkdtempSync, rmSync } from "node:fs";
import { readdir, stat, utimes, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import express from "express";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { overrideContentPaths } from "../../../content/layout";
import type { AuthenticatedRequest } from "../../../utils/request-identity";
import {
  panelUploadedBlob, panelUploadStore, panelUploadsTempDir, stagedUploadPath,
  validateTotalUploadSelection,
} from "../upload-store";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  declaredPanelUpload: vi.fn(),
}));

vi.mock("../../../infrastructure/postgres", async original => ({
  ...await original<typeof import("../../../infrastructure/postgres")>(),
  getPostgresPool: () => ({
    query: mocks.query,
    connect: async () => ({
      query: (sql: string, args?: unknown[]) =>
        ["BEGIN", "COMMIT", "ROLLBACK"].includes(sql) ? Promise.resolve({ rows: [] }) : mocks.query(sql, args),
      release: () => undefined,
    }),
  }),
  qualifiedTable: (name: string) => name,
}));

vi.mock("../direct-operations", async original => ({
  ...await original<typeof import("../direct-operations")>(),
  declaredPanelUpload: mocks.declaredPanelUpload,
}));

const owner = { domainId: "tenant-stream", userId: "alice" };
const token = "stream-test-token";
const opRef = { applicationId: "app", useId: "use-1", operationId: "run.execute" };

let tempRoot: string;
let server: Server;
let origin: string;

interface Row {
  domain_id: string;
  id: string;
  owner_id: string;
  operation: unknown;
  name: string;
  mime: string;
  size: string; // Simulate pg driver returning bigint as string
  expired: boolean;
}
const dbRows = new Map<string, Row>();

beforeAll(async () => {
  tempRoot = mkdtempSync(path.join(tmpdir(), "ontoplato-upload-stream-"));
  overrideContentPaths({ runtimeRoot: tempRoot });
  const { panelOperationsRouter } = await import("../../../api/routes/product-panels");
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req, {
      ...owner, userName: "Alice", roles: [], token, apiKey: "", locale: "en",
    } satisfies Pick<AuthenticatedRequest, "domainId" | "userId" | "userName" | "roles" | "token" | "apiKey" | "locale">);
    next();
  });
  app.use("/api", panelOperationsRouter);
  server = createServer(app);
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  const addr = server.address();
  if (!addr || typeof addr === "string") throw new Error("Missing listener");
  origin = `http://127.0.0.1:${addr.port}`;
});

afterAll(async () => {
  if (server?.listening) await new Promise<void>((resolve, reject) => server.close(err => err ? reject(err) : resolve()));
  overrideContentPaths(null);
  rmSync(tempRoot, { recursive: true, force: true });
});

beforeEach(() => {
  dbRows.clear();
  vi.clearAllMocks();
  mocks.query.mockImplementation(async (sql: string, args: unknown[] = []) => {
    if (sql.includes("DELETE FROM panel_operation_uploads") && sql.includes("expires_at <= now()")) {
      const removed: { domain_id: string; id: string }[] = [];
      for (const [id, row] of dbRows.entries()) {
        const sameOp = args.length >= 3 && row.domain_id === args[0] && row.owner_id === args[1]
          && JSON.stringify(row.operation) === JSON.stringify(args[2]);
        if (row.expired || sameOp) {
          removed.push({ domain_id: row.domain_id, id });
          dbRows.delete(id);
        }
      }
      return { rows: removed };
    }
    if (sql.startsWith("INSERT INTO panel_operation_uploads")) {
      const [domain_id, id, owner_id, operation, name, mime, size] = args;
      dbRows.set(String(id), {
        domain_id: String(domain_id),
        id: String(id),
        owner_id: String(owner_id),
        operation,
        name: String(name),
        mime: String(mime),
        size: String(size),
        expired: false,
      });
      return { rows: [] };
    }
    if (sql.startsWith("SELECT operation,name,mime,size FROM panel_operation_uploads")) {
      const [domainId, ownerId, id] = args;
      const row = dbRows.get(String(id));
      return {
        rows: row && !row.expired && row.domain_id === domainId && row.owner_id === ownerId ? [row] : [],
      };
    }
    if (sql.startsWith("SELECT domain_id, id FROM panel_operation_uploads")) {
      return { rows: [...dbRows.values()].map(r => ({ domain_id: r.domain_id, id: r.id })) };
    }
    if (sql.startsWith("DELETE FROM panel_operation_uploads WHERE domain_id=$1")) {
      const [domainId, ownerId, id] = args;
      const row = dbRows.get(String(id));
      if (row && row.domain_id === domainId && row.owner_id === ownerId) {
        dbRows.delete(String(id));
        return { rows: [{ domain_id: row.domain_id, id: row.id }] };
      }
      return { rows: [] };
    }
    throw new Error("Unexpected SQL: " + sql);
  });
});

it("streams uploads to disk, rejects exact byte overflow mid-stream with 413 JSON, and cleans temp files", async () => {
  const limit = 1024 * 1024; // 1 MiB
  mocks.declaredPanelUpload.mockResolvedValue({ input: "/files/doc", accept: "any", maxBytes: limit });

  // Exact limit succeeds, writes to disk, and streams back via openAsBlob.
  const exact = Buffer.alloc(limit, 0x61);
  const okForm = new FormData();
  okForm.set("operation", JSON.stringify(opRef));
  okForm.set("input", "/files/doc");
  okForm.set("file", new Blob([exact]), "exact.bin");
  const okRes = await fetch(`${origin}/api/panel-operations/uploads`, { method: "POST", body: okForm });
  expect(okRes.status).toBe(200);
  const receipt = await okRes.json() as { uploadId: string; name: string; size: number; mime: string };
  expect(receipt.size).toBe(limit);
  expect(dbRows.get(receipt.uploadId)?.size).toBe(String(limit));

  const diskPath = stagedUploadPath(owner.domainId, receipt.uploadId);
  expect((await stat(diskPath)).size).toBe(limit);
  const staged = await panelUploadStore.read(owner, opRef, receipt.uploadId, "en", "/files/doc");
  expect(staged.size).toBe(limit);
  const blob = await panelUploadedBlob(staged, "en");
  expect(blob.size).toBe(limit);

  // Limit + 1 byte is rejected mid-stream with 413 JSON and leaves zero .tmp files behind.
  const tooBig = Buffer.alloc(limit + 1, 0x62);
  const badForm = new FormData();
  badForm.set("operation", JSON.stringify(opRef));
  badForm.set("input", "/files/doc");
  badForm.set("file", new Blob([tooBig]), "too-big.bin");
  const badRes = await fetch(`${origin}/api/panel-operations/uploads`, { method: "POST", body: badForm });
  expect(badRes.status).toBe(413);
  expect(await badRes.json()).toMatchObject({ error: { code: "UPLOAD_TOO_LARGE" } });
  const remainingTmp = await readdir(panelUploadsTempDir()).catch(() => []);
  expect(remainingTmp).toEqual([]);
});

it("enforces cross-slot total byte limits and shares cleanup across overwrite, remove, expiry, and domain deletion", async () => {
  const onePointFiveMiB = 1.5 * 1024 * 1024;
  expect(() => validateTotalUploadSelection(
    [
      { name: "a.bin", mime: "application/octet-stream", size: onePointFiveMiB },
      { name: "b.bin", mime: "application/octet-stream", size: onePointFiveMiB },
    ],
    2 * 1024 * 1024,
    "en",
  )).toThrow(/Total uploaded files exceed 2 MB/);
  expect(() => validateTotalUploadSelection(
    [
      { name: "a.bin", mime: "application/octet-stream", size: onePointFiveMiB },
      { name: "b.bin", mime: "application/octet-stream", size: onePointFiveMiB },
    ],
    3 * 1024 * 1024,
    "en",
  )).not.toThrow();

  // Overwrite deletes the previous disk file for the same operation + input slot.
  const first = await panelUploadStore.stage(owner, opRef, {
    name: "v1.bin", mime: "application/octet-stream", size: 4, bytes: Buffer.from("aaaa"),
  }, "/files/a");
  const firstPath = stagedUploadPath(owner.domainId, first.uploadId);
  expect((await stat(firstPath)).size).toBe(4);

  const second = await panelUploadStore.stage(owner, opRef, {
    name: "v2.bin", mime: "application/octet-stream", size: 5, bytes: Buffer.from("bbbbb"),
  }, "/files/a");
  await expect(stat(firstPath)).rejects.toMatchObject({ code: "ENOENT" });
  const secondPath = stagedUploadPath(owner.domainId, second.uploadId);
  expect((await stat(secondPath)).size).toBe(5);

  // Explicit remove deletes the disk file.
  await panelUploadStore.remove(owner, second.uploadId);
  await expect(stat(secondPath)).rejects.toMatchObject({ code: "ENOENT" });

  // purgeExpired deletes expired DB rows + disk files and stale orphan/tmp files.
  const expiring = await panelUploadStore.stage(owner, opRef, {
    name: "exp.bin", mime: "application/octet-stream", size: 3, bytes: Buffer.from("exp"),
  }, "/files/b");
  dbRows.get(expiring.uploadId)!.expired = true;
  const orphanPath = stagedUploadPath(owner.domainId, "00000000-0000-4000-8000-000000000099");
  await writeFile(orphanPath, "orphan");
  const oldTime = new Date(Date.now() - 120_000);
  await utimes(orphanPath, oldTime, oldTime);

  await panelUploadStore.purgeExpired();
  await expect(stat(stagedUploadPath(owner.domainId, expiring.uploadId))).rejects.toMatchObject({ code: "ENOENT" });
  await expect(stat(orphanPath)).rejects.toMatchObject({ code: "ENOENT" });

  // cleanupDomain removes the entire domain upload directory.
  const keep = await panelUploadStore.stage(owner, opRef, {
    name: "domain.bin", mime: "application/octet-stream", size: 6, bytes: Buffer.from("domain"),
  }, "/files/c");
  const keepPath = stagedUploadPath(owner.domainId, keep.uploadId);
  expect((await stat(keepPath)).size).toBe(6);
  await panelUploadStore.cleanupDomain(owner.domainId);
  await expect(stat(keepPath)).rejects.toMatchObject({ code: "ENOENT" });
});
