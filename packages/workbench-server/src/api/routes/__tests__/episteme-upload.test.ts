import express from "express";
import type { Server } from "node:http";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import { errorHandler } from "../../middleware/error-handler";
import { epistemeRouter } from "../episteme";
import * as service from "../../../services/episteme/service";

let server: Server;
let base: string;

beforeAll(async () => {
  const app = express();
  app.use((req, _res, next) => {
    Object.assign(req, { userId: "alice", domainId: "domain-a", token: "tok-1", locale: "en" });
    next();
  });
  app.use(express.json());
  app.use("/episteme", epistemeRouter);
  app.use(errorHandler);
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
});

it("answers a multipart upload refusal in the same { error: { code, message } } envelope as other knowledge routes", async () => {
  const form = new FormData();
  for (let index = 0; index < 11; index++) form.append("files", new Blob(["text"]), `file-${index}.txt`);
  form.append("metadata", JSON.stringify({ space_id: "space-a", title: "t", document_type: "manual" }));
  const response = await fetch(`${base}/episteme/upload`, { method: "POST", headers: { "Idempotency-Key": "k" }, body: form });
  expect(response.status).toBe(400);
  const body = await response.json();
  expect(body.error.code).toBe("KNOWLEDGE_UPLOAD_INVALID");
  expect(body.error.message).toMatch(/[A-Za-z]/);
});

afterEach(() => { vi.restoreAllMocks(); });

it("accepts a 200 MiB document through the multipart boundary", async () => {
  const upload = vi.spyOn(service, "uploadKnowledge").mockResolvedValue({ document_id: "doc", version_id: "v", runId: "run", state: "running" });
  const form = new FormData();
  form.append("files", new Blob([new Uint8Array(200 * 1024 * 1024)]), "large.pdf");
  form.append("metadata", JSON.stringify({ space_id: "space-a", title: "Large manual", document_type: "manual" }));
  const response = await fetch(`${base}/episteme/upload`, { method: "POST", headers: { "Idempotency-Key": "large" }, body: form });
  expect(response.status).toBe(202);
  expect(upload.mock.calls[0][1].byteLength).toBe(200 * 1024 * 1024);
}, 30000);

it("retries a failed version with its stored source and chunk settings", async () => {
  const query = vi.spyOn(service, "queryKnowledge").mockImplementation(async (_caller, kind) => kind === "document"
    ? [{ id: "doc", space_id: "space-a", state: "draft", title: "Manual" }]
    : [{ id: "v", document_id: "doc", filename: "manual.txt", processing_state: "failed", chunking_json: '{"maxLength":800}' }]);
  const upload = vi.spyOn(service, "uploadKnowledge").mockResolvedValue({ document_id: "doc", version_id: "v", runId: "retry", state: "running" });
  const originalFetch = globalThis.fetch;
  vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => String(url).endsWith('/episteme/files/v')
    ? Promise.resolve(new Response('stored source')) : originalFetch(url, init));
  const response = await fetch(`${base}/episteme/documents/doc/retry-processing`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': 'retry' }, body: JSON.stringify({ version_id: 'v' }) });
  expect(response.status).toBe(202);
  expect(upload.mock.calls[0][3]).toMatchObject({ document_id: 'doc', chunking: { maxLength: 800 }, activate: false });
  expect(new TextDecoder().decode(upload.mock.calls[0][1])).toBe('stored source');
  query.mockImplementation(async (_caller, kind) => kind === "document" ? [{ id: "doc", state: "offline" }] : [{ id: "v", document_id: "doc", processing_state: "failed", filename: "manual.txt" }]);
  const denied = await fetch(`${base}/episteme/documents/doc/retry-processing`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Idempotency-Key': 'retry-offline' }, body: JSON.stringify({ version_id: 'v' }) });
  expect(denied.status).toBe(409);
  expect(upload).toHaveBeenCalledTimes(1);
});

it("sends edited multipart bytes and the exact base snapshot through the existing version owner", async () => {
  const editor = await import("../../../services/episteme/document-editor");
  const save = vi.spyOn(editor, "saveKnowledgeEdit").mockResolvedValue({ version_id: "next", state: "pending" });
  const form = new FormData();
  form.append("file", new File(["edited"], "guide.md", { type: "text/markdown" }));
  const snapshot = { version_id: "v1", revision: 2, current_version_id: "v1" };
  form.append("base", JSON.stringify(snapshot));
  const response = await fetch(`${base}/episteme/documents/doc/edited`, { method: "POST", headers: { "Idempotency-Key": "save-edit" }, body: form });
  expect(response.status).toBe(202);
  expect(save.mock.calls[0][0]).toMatchObject({ domainId: "domain-a", userId: "alice" });
  expect(save.mock.calls[0][2]).toEqual(snapshot);
  expect(new TextDecoder().decode(save.mock.calls[0][3].bytes)).toBe("edited");
  expect(save.mock.calls[0][3].filename).toBe("guide.md");
});

it("rejects edited multipart requests that omit the base revision or attach multiple files", async () => {
  const editor = await import("../../../services/episteme/document-editor");
  const save = vi.spyOn(editor, "saveKnowledgeEdit");
  for (const multiple of [false, true]) {
    const form = new FormData(); form.append("file", new Blob(["edit"]), "guide.md");
    if (multiple) form.append("file", new Blob(["other"]), "other.md");
    form.append("base", JSON.stringify({ version_id: "v1" }));
    const response = await fetch(`${base}/episteme/documents/doc/edited`, { method: "POST", headers: { "Idempotency-Key": "save-edit" }, body: form });
    expect(response.status).toBe(400);
  }
  expect(save).not.toHaveBeenCalled();
});

it("reauthorizes cached source previews before loading bytes or invoking the renderer", async () => {
  vi.spyOn(service, "queryKnowledge").mockResolvedValue([{ id: "v", filename: "guide.pdf", file_hash: "hash" }]);
  const parser = await import("../../../services/episteme/document-parser");
  const preview = vi.spyOn(parser, "previewKnowledgePage").mockResolvedValue({ bytes: new Uint8Array([1]), mime: "image/png" });
  const originalFetch = globalThis.fetch;
  const requests: string[] = [];
  let allowed = true;
  vi.spyOn(globalThis, "fetch").mockImplementation((url, init) => {
    if (String(url).endsWith("/episteme/files/v")) {
      requests.push(init?.method ?? "GET");
      return Promise.resolve(new Response(null, { status: allowed ? 200 : 403 }));
    }
    return originalFetch(url, init);
  });
  expect((await fetch(`${base}/episteme/versions/v/source?page=1`)).status).toBe(200);
  expect(preview).toHaveBeenCalledTimes(1);
  expect(requests).toEqual(["HEAD"]);
  allowed = false;
  expect((await fetch(`${base}/episteme/versions/v/source?page=1`)).status).toBe(403);
  expect(preview).toHaveBeenCalledTimes(1);
  expect(requests).toEqual(["HEAD", "HEAD"]);
});
