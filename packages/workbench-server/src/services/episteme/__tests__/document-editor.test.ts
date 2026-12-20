import { afterEach, beforeEach, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ component: vi.fn(), config: vi.fn(), post: vi.fn(), upload: vi.fn() }));
vi.mock("../../domain-components/catalog", () => ({ readDomainComponent: mocks.component }));
vi.mock("../service", () => ({ configuration: mocks.config, epistemePost: mocks.post, uploadKnowledge: mocks.upload }));
import { documentEditContext, knowledgeEditorBinding, openKnowledgeEditor, saveKnowledgeEdit } from "../document-editor";
const caller = { domainId: "domain-a", userId: "alice", credentials: { token: "session" } };
const base = { version_id: "v1", revision: 3, current_version_id: "v1" };
const id = "domain-component:11111111-1111-4111-8111-111111111111";
const context = () => ({ document: { id: "doc", title: "Manual", space_id: "space", document_type: "manual", revision: 3, current_version_id: "v1" },
  version: { id: "v1", filename: "guide.md", chunking_json: '{"maxLength":800,"corrections":[{"ordinal":0,"text":"old correction"}]}' }, byte_length: 100 });
beforeEach(() => {
  vi.stubEnv("EPISTEME_DOCUMENT_EDITORS", JSON.stringify({ "domain-a": id }));
  mocks.config.mockResolvedValue({ actions: { register: "register" } });
  mocks.post.mockResolvedValue(context());
  mocks.component.mockResolvedValue({ domainId: "domain-a", revision: 2, source: { template: "<div />" },
    declaration: { ports: { props: ["documentFile", "mode", "exportRequest"].map(name => ({ name })), events: ["document-status", "document-exported"].map(name => ({ name })) } } });
  mocks.upload.mockResolvedValue({ version_id: "v2" });
});
afterEach(() => { vi.resetAllMocks(); vi.unstubAllEnvs(); });
it("resolves only the configured domain binding and authorized component revision", async () => {
  expect(knowledgeEditorBinding("other-domain")).toBeUndefined();
  expect(await openKnowledgeEditor(caller, "doc", "v1")).toMatchObject({ base, component: { componentId: id, revision: 2 } });
  expect(mocks.component).toHaveBeenCalledWith(caller, caller.credentials, id);
});
it("rejects missing bindings, preview identities and denied contribution rights", async () => {
  vi.stubEnv("EPISTEME_DOCUMENT_EDITORS", "{}");
  await expect(openKnowledgeEditor(caller, "doc", "v1")).rejects.toMatchObject({ status: 503 });
  await expect(documentEditContext({ ...caller, credentials: { executionKind: "preview" } }, "doc", "v1")).rejects.toMatchObject({ status: 403 });
  mocks.config.mockResolvedValue({ actions: {} });
  await expect(documentEditContext(caller, "doc", "v1")).rejects.toMatchObject({ status: 403 });
  expect(mocks.post).not.toHaveBeenCalled();
});
it("retains owner refusals and never loads the editor source for inaccessible documents", async () => {
  mocks.post.mockRejectedValue(Object.assign(new Error("Forbidden"), { status: 403 }));
  await expect(openKnowledgeEditor(caller, "hidden", "v1")).rejects.toMatchObject({ status: 403 });
  expect(mocks.component).not.toHaveBeenCalled();
});
it("rejects incompatible editor contracts and oversized or unsupported source files", async () => {
  const source = context(); source.version.filename = "manual.docx"; source.byte_length = 48 * 1024 * 1024;
  mocks.post.mockResolvedValue(source);
  await expect(openKnowledgeEditor(caller, "doc", "v1")).rejects.toMatchObject({ status: 413 });
  source.version.filename = "manual.pdf";
  await expect(openKnowledgeEditor(caller, "doc", "v1")).rejects.toMatchObject({ status: 415 });
  mocks.post.mockResolvedValue(context()); mocks.component.mockResolvedValue({ declaration: {}, source: {} });
  await expect(openKnowledgeEditor(caller, "doc", "v1")).rejects.toMatchObject({ code: "KNOWLEDGE_EDITOR_INCOMPATIBLE" });
});
it("saves a draft version with atomic owner preconditions and drops obsolete passage corrections", async () => {
  await saveKnowledgeEdit(caller, "doc", base, { filename: "guide.md", bytes: new TextEncoder().encode("new source") }, "request");
  expect(mocks.upload.mock.calls[0][3]).toMatchObject({ document_id: "doc", activate: false, edited_from_version_id: "v1", expected_document_revision: 3,
    expected_current_version_id: "v1", chunking: { maxLength: 800, corrections: [] } });
  expect(mocks.post.mock.calls[0][2]).toMatchObject({ latest_required: false });
});
it("rejects stale revisions, changed output format and excess size before ingestion", async () => {
  await expect(saveKnowledgeEdit(caller, "doc", { ...base, revision: 2 }, { filename: "guide.md", bytes: new Uint8Array([1]) }, "k")).rejects.toMatchObject({ status: 409 });
  await expect(saveKnowledgeEdit(caller, "doc", base, { filename: "guide.docx", bytes: new Uint8Array([1]) }, "k")).rejects.toMatchObject({ status: 415 });
  await expect(saveKnowledgeEdit(caller, "doc", base, { filename: "guide.md", bytes: new Uint8Array(2 * 1024 * 1024 + 1) }, "k")).rejects.toMatchObject({ status: 413 });
  expect(mocks.upload).not.toHaveBeenCalled();
});
it("reuses a receipt for identical retry bytes but gives subsequently edited content a new receipt", async () => {
  const save = (value: string) => saveKnowledgeEdit(caller, "doc", base, { filename: "guide.md", bytes: new TextEncoder().encode(value) }, "session");
  await save("first"); await save("first"); await save("second");
  expect(mocks.upload.mock.calls[0][4]).toBe(mocks.upload.mock.calls[1][4]);
  expect(mocks.upload.mock.calls[2][4]).not.toBe(mocks.upload.mock.calls[0][4]);
});
