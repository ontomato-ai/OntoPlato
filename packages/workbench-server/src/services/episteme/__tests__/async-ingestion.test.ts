import { afterEach, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://127.0.0.1:18087" } } }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: class {} }));
vi.mock("../../../utils/backend-client", () => ({ backendPost: mocks.post, buildBackendHeaders: () => ({ tk: "test-session", "Accept-Language": "zh-CN" }) }));
vi.mock("../definition-scope", () => ({ resolveKnowledgeDefinitionScope: vi.fn() }));
import { enrichDocumentVersions, listIngestions, sortDocumentsByUpdatedDesc, uploadKnowledge } from "../service";
afterEach(() => { vi.unstubAllGlobals(); vi.resetAllMocks(); });
const caller = { domainId: "domain1", userId: "reader", credentials: { token: "test-session" } };
it("acknowledges a queued workflow without parsing or waiting for model execution", async () => {
  mocks.post.mockImplementation(async (_name: string, _url: string, body: { kind: string }) => ({ text: JSON.stringify(body.kind === "version" ? [{ parse_revision: 0 }] : [{ id: "doc1", revision: 0 }]) }));
  const fetch = vi.fn().mockImplementation(async (url: string, options: { body: string }) => {
    if (url.endsWith("/episteme/configuration")) return Response.json({ workflowId: "wf", actions: { register: "reg", "submit-parsed": "parsed" } });
    if (url.endsWith("/runs")) {
      const input = JSON.parse(options.body);
      expect(input.background).toBe(true);
      expect(JSON.parse(input.inputs.s1.payload)).toMatchObject({ parse_source: true, version_id: "ver1" });
      expect(options.body).not.toContain("base64");
      return Response.json({ id: "run1", status: "pending" }, { status: 202 });
    }
    return Response.json({ success: true, data: { result: JSON.stringify({ answer: { document_id: "doc1", version_id: "ver1" } }) } });
  });
  vi.stubGlobal("fetch", fetch);
  expect(await uploadKnowledge(caller, new Uint8Array([1,2]), "slides.pptx", { space_id: "space1" }, "key", true))
    .toMatchObject({ runId: "run1", state: "pending", version_id: "ver1" });
});
it("refuses a run whose business target does not match the readable document", async () => {
  mocks.post.mockImplementation(async (_name: string, _url: string, body: { kind: string }) => ({ text: JSON.stringify(body.kind === "version" ? [{ document_id: "doc1", run_ref: "run1" }] : [{ id: "doc1" }]) }));
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ id: "run1", actsOn: [{ targetClass: "episteme_document", targetId: "another" }] })));
  await expect(listIngestions(caller, "space1")).rejects.toMatchObject({ status: 403, code: "KNOWLEDGE_RUN_FORBIDDEN" });
});

it("sorts documents by most recently updated descending with missing timestamps last", () => {
  const ordered = sortDocumentsByUpdatedDesc([
    { id: "doc-none", title: "Legacy" },
    { id: "doc-old", updated_at: "2026-12-08T01:00:00Z" },
    { id: "doc-new", updated_at: "2026-12-09T09:00:00Z" },
    { id: "doc-mid", updated_at: "2026-12-09T03:00:00Z" },
  ]);
  expect(ordered.map(row => row.id)).toEqual(["doc-new", "doc-mid", "doc-old", "doc-none"]);
});

it("enriches per-version processing status and localized failure reason from Praxis", async () => {
  const fetch = vi.fn().mockImplementation(async (url: string) => {
    if (url.endsWith("/runs/run-processing")) {
      return Response.json({ id: "run-processing", status: "running", actsOn: [{ targetClass: "episteme_document", targetId: "doc1" }], steps: [] });
    }
    if (url.endsWith("/runs/run-failed")) {
      return Response.json({ id: "run-failed", status: "failed", error: "Document parsing failed (HTTP 422)", actsOn: [{ targetClass: "episteme_document", targetId: "doc1" }], steps: [] });
    }
    throw new Error(`Unexpected fetch: ${url}`);
  });
  vi.stubGlobal("fetch", fetch);
  const versions = await enrichDocumentVersions(
    { ...caller, credentials: { ...caller.credentials, locale: "zh-CN" } },
    "doc1",
    [
      { id: "v1", processing_state: "indexed", run_ref: "run-done" },
      { id: "v2", processing_state: "registered", run_ref: "run-processing" },
      { id: "v3", processing_state: "registered", run_ref: "run-failed" },
      { id: "v4", processing_state: "registered", run_ref: null },
    ],
  );
  expect(versions).toEqual([
    expect.objectContaining({ id: "v1", processing_status: "completed", processing_error: null }),
    expect.objectContaining({ id: "v2", processing_status: "processing", processing_error: null }),
    expect.objectContaining({ id: "v3", processing_status: "failed", processing_error: "文档解析失败，请检查文件内容或格式后重试" }),
    expect.objectContaining({ id: "v4", processing_status: "processing", processing_error: null }),
  ]);
  expect(fetch).toHaveBeenCalledTimes(2);
});
