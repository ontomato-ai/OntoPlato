import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://127.0.0.1:18087" } } }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: class {} }));
vi.mock("../../../utils/backend-client", () => ({
  backendPost: vi.fn(),
  buildBackendHeaders: (token: string) => ({ tk: token, "Content-Type": "application/json" }),
}));
vi.mock("../document-parser", () => ({ parseKnowledgeDocument: vi.fn() }));
vi.mock("../definition-scope", () => ({ resolveKnowledgeDefinitionScope: vi.fn() }));
import { knowledgeAction, epistemePost } from "../service";
import { backendPost } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";

const caller = { domainId: "demo-domain", userId: "reader", credentials: { token: "test-session" } };
afterEach(() => { vi.unstubAllGlobals(); });

function responses(response: Response) {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ workflowId: "workflow", actions: { register: "register-action" } }))
    .mockResolvedValueOnce(response);
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

describe("knowledge Action transport", () => {
  it("sends large document parameters as a JSON string while retaining identity and idempotency", async () => {
    const bytes = Buffer.alloc(3 * 1024 * 1024, 1).toString("base64");
    const fetch = responses(Response.json({ success: true, data: { result: JSON.stringify({ answer: { document_id: "doc-1" } }) } }));
    expect(await knowledgeAction(caller, "register", { space_id: "space-1", filename: "slides.pptx", bytes }, "request-1"))
      .toEqual({ document_id: "doc-1" });
    const [url, request] = fetch.mock.calls[1];
    expect(url).toBe("http://127.0.0.1:18087/action/execute");
    expect(request.headers).toMatchObject({ "Content-Type": "application/json", tk: "test-session" });
    const body = JSON.parse(request.body);
    expect(body.id).toBe("register-action");
    expect(typeof body.param).toBe("string");
    const param = JSON.parse(body.param);
    expect(param.idempotency_key).toBe("request-1");
    expect(JSON.parse(param.payload)).toMatchObject({ space_id: "space-1", bytes });
  });

  it("preserves an empty HTTP 413 response as an upload-limit error localized by caller language", async () => {
    responses(new Response(null, { status: 413 }));
    await expect(knowledgeAction(caller, "register", {}, "request-1"))
      .rejects.toMatchObject({ status: 413, code: "KNOWLEDGE_UPLOAD_LIMIT", message: expect.stringContaining("upload size") });

    responses(new Response(null, { status: 413 }));
    await expect(knowledgeAction({ ...caller, credentials: { ...caller.credentials, locale: "zh-CN" } }, "register", {}, "request-1"))
      .rejects.toMatchObject({ status: 413, code: "KNOWLEDGE_UPLOAD_LIMIT", message: "知识服务拒绝了文件大小，请检查服务上传限制" });

    responses(new Response(null, { status: 413 }));
    await expect(knowledgeAction({ ...caller, credentials: { ...caller.credentials, locale: "zh-TW" } }, "register", {}, "request-1"))
      .rejects.toMatchObject({ status: 413, code: "KNOWLEDGE_UPLOAD_LIMIT", message: "知識服務拒絕了檔案大小，請檢查服務上傳限制" });
  });

  it("preserves upstream refusal error code and localized message without inventing codes for uncoded failures", async () => {
    responses(Response.json({ success: false, code: "EPISTEME_VERSION_NOT_READY", message: "该版本尚未处理完成，暂不能发布" }));
    await expect(knowledgeAction({ ...caller, credentials: { ...caller.credentials, locale: "zh-CN" } }, "register", {}, "request-1"))
      .rejects.toMatchObject({ status: 422, code: "EPISTEME_VERSION_NOT_READY", message: "该版本尚未处理完成，暂不能发布" });

    responses(Response.json({ success: false, message: "Database timeout" }));
    const uncoded = await knowledgeAction(caller, "register", {}, "request-1").catch(err => err);
    expect(uncoded).toMatchObject({ status: 422, message: "Database timeout" });
    expect(uncoded.code).toBeUndefined();
  });

  it("localizes space permission refusals inside a successful HTTP action envelope", async () => {
    responses(Response.json({ success: false, message: '403 FORBIDDEN "Knowledge space permission denied"' }));
    await expect(knowledgeAction({ ...caller, credentials: { ...caller.credentials, locale: "zh-CN" } }, "register", {}, "request-1"))
      .rejects.toMatchObject({ status: 403, code: "KNOWLEDGE_SPACE_FORBIDDEN", message: expect.stringContaining("操作权限") });
  });

  it("preserves upstream authorization failures without requiring JSON", async () => {
    responses(new Response("Forbidden", { status: 403 }));
    await expect(knowledgeAction(caller, "register", {}, "request-1")).rejects.toMatchObject({ status: 403 });
  });

  it("reports a malformed successful response as an upstream protocol failure", async () => {
    responses(new Response(""));
    await expect(knowledgeAction(caller, "register", {}, "request-1"))
      .rejects.toMatchObject({ status: 502, code: "KNOWLEDGE_INVALID_RESPONSE" });
  });
});

it("localizes a denied knowledge class without widening access or retrying as another user", async () => {
  vi.mocked(backendPost).mockRejectedValueOnce(new HttpError(404, "Ontology class not found in the current query scope: episteme_space"));
  await expect(epistemePost({ ...caller, credentials: { ...caller.credentials, locale: "zh-CN" } }, "query", { kind: "space" }))
    .rejects.toMatchObject({ status: 404, code: "KNOWLEDGE_ACCESS_UNAVAILABLE", message: expect.stringContaining("访问权限") });
});
