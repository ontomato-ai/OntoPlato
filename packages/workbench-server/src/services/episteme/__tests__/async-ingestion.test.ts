import { afterEach, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://127.0.0.1:18087" } } }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: class {} }));
vi.mock("../../../utils/backend-client", () => ({ backendPost: mocks.post, buildBackendHeaders: () => ({ tk: "test-session", "Accept-Language": "zh-CN" }) }));
vi.mock("../definition-scope", () => ({ resolveKnowledgeDefinitionScope: vi.fn() }));
import { uploadKnowledge, listIngestions } from "../service";
import { versionProcessingError } from "../errors";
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
  await expect(listIngestions(caller, "space1")).rejects.toMatchObject({ status: 403 });
});

it("resolves version failure messages from processing_error_code by reader locale and preserves Java-localized errors", () => {
  expect(versionProcessingError({ processing_state: "failed", processing_error_code: "PARSER_EMPTY_DOCUMENT" }, "en"))
    .toBe("No readable text was found in the document");
  expect(versionProcessingError({ processing_state: "failed", processing_error_code: "PARSER_EMPTY_DOCUMENT" }, "zh-CN"))
    .toBe("未在文档中提取到可读文本内容");
  expect(versionProcessingError({ processing_state: "failed", processing_error_code: "PARSER_EMPTY_DOCUMENT" }, "zh-TW"))
    .toBe("未在文件中擷取到可讀文字內容");
  expect(versionProcessingError({ processing_state: "failed", processing_error_code: "EPISTEME_PROCESSING_FAILED", processing_error: "文件處理失敗，請檢查文件後重試" }, "zh-TW"))
    .toBe("文件處理失敗，請檢查文件後重試");
});

it("reads v2 node progress and work item errors instead of empty legacy steps", async () => {
  mocks.post.mockImplementation(async (_name: string, _url: string, body: { kind: string }) => ({ text: JSON.stringify(body.kind === "version" ? [{ document_id: "doc1", run_ref: "run1" }] : [{ id: "doc1" }]) }));
  const run = { id: "run1", status: "running", actsOn: [{ targetClass: "episteme_document", targetId: "doc1" }], steps: [],
    nodes: [{ nodeId: "s1", status: "completed", outcome: "approved" }, { nodeId: "s2", status: "running" }, { nodeId: "s3", status: "pending" }, { nodeId: "s4", status: "pending" }], workItems: [] as { error: string }[] };
  vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => Response.json(run)));
  expect(await listIngestions(caller, "space1")).toMatchObject([{ stage: "s2", completedSteps: 1, totalSteps: 4 }]);
  run.status = "failed";
  run.nodes[1] = { nodeId: "s2", status: "completed", outcome: "rejected" };
  run.workItems.push({ error: "Extraction connection failed" });
  expect(await listIngestions(caller, "space1")).toMatchObject([{ completedSteps: 1, totalSteps: 4, error: "Extraction connection failed" }]);
});

it("reuses an edited version's queued ingestion receipt after an interrupted save acknowledgement", async () => {
  mocks.post.mockImplementation(async (_name: string, _url: string, body: { kind: string }) => ({ text: JSON.stringify(body.kind === "version"
    ? [{ id: "ver1", parse_revision: 0, run_ref: "run1" }] : [{ id: "doc1", revision: 0 }]) }));
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith("/episteme/configuration")) return Response.json({ actions: { register: "reg" } });
    if (url.endsWith("/runs/run1")) return Response.json({ id: "run1", status: "running", actsOn: [{ targetClass: "episteme_document", targetId: "doc1" }] });
    if (url.endsWith("/action/execute")) return Response.json({ success: true, data: { result: JSON.stringify({ answer: { document_id: "doc1", version_id: "ver1", duplicate: true } }) } });
    throw new Error("A retry must not enqueue another ingestion workflow");
  });
  vi.stubGlobal("fetch", fetch);
  expect(await uploadKnowledge(caller, new Uint8Array([1]), "guide.md", { edited_from_version_id: "old" }, "retry", true))
    .toMatchObject({ runId: "run1", state: "running" });
});
