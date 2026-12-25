import { afterEach, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ post: vi.fn(), query: vi.fn(), search: vi.fn(), configuration: vi.fn(), upload: vi.fn() }));
vi.mock("../service", () => ({ epistemePost: mocks.post, queryKnowledge: mocks.query, searchKnowledgeService: mocks.search,
  configuration: mocks.configuration, uploadKnowledge: mocks.upload }));
import { agentKnowledgeTools } from "../agent-tools";
const caller = { domainId: "domain", userId: "executor", credentials: { apiKey: "executor-key", headers: { "X-Ontomato-Retrieval-Caller-Id": "scope" } } };
afterEach(() => { vi.resetAllMocks(); });
it("offers no tools without readable knowledge classes", async () => {
  mocks.post.mockResolvedValue({ search: false });
  expect(await agentKnowledgeTools(caller)).toEqual([]);
});
it("limits an agent to selected scopes and fails closed after access is revoked", async () => {
  mocks.post.mockResolvedValue({ search: true, document: true });
  mocks.configuration.mockResolvedValue({ actions: {} });
  mocks.query.mockResolvedValue([{ id: "scenario", title: "Shift handover" }, { id: "unselected", title: "Other" }]);
  mocks.search.mockResolvedValue([]);
  const tools = await agentKnowledgeTools(caller, ["scenario"]);
  const list = tools.find(tool => tool.name === "list_knowledge_spaces")!;
  const search = tools.find(tool => tool.name === "search_knowledge")!;
  expect(await list.execute({})).toEqual([{ id: "scenario", title: "Shift handover" }]);
  await expect(search.execute({ space_id: "unselected", query: "handover" })).rejects.toThrow("outside the agent");
  expect(mocks.search).not.toHaveBeenCalled();
  await search.execute({ space_id: "scenario", query: "handover", mode: "keyword" });
  expect(mocks.search).toHaveBeenCalledTimes(1);
  mocks.query.mockResolvedValue([]);
  expect(await list.execute({})).toEqual([]);
  await expect(search.execute({ space_id: "scenario", query: "handover" })).rejects.toThrow("outside the agent");
  await expect(tools.find(tool => tool.name === "get_document")!.execute({ id: "outside-document" })).rejects.toThrow("outside the agent");
});
it("returns source links with evidence and checks export permission using the scoped executor", async () => {
  mocks.post.mockResolvedValue({ search: true, passage: true, document: true, objectKnowledge: true, term: true });
  mocks.configuration.mockResolvedValue({ actions: {} });
  const location = JSON.stringify({ kind: "media", track: "video", startMs: 15_000, endMs: 15_001 });
  mocks.search.mockResolvedValue([{ id: "passage/1", document_id: "doc 1", version_id: "video-v1", text: "Evidence", kind: "image", image_ref: "frame/1", location }]);
  mocks.query.mockResolvedValue([{ id: "doc 1", title: "Inspection guide" }]);
  const tools = await agentKnowledgeTools(caller);
  const search = tools.find(tool => tool.name === "search_knowledge")!;
  expect(await search.execute({ space_id: "space", query: "inspection" })).toEqual([
    { id: "passage/1", document_id: "doc 1", title: "Inspection guide", version_id: "video-v1", text: "Evidence", kind: "image", frame_available: true, location,
      source_url: "#/episteme?documentId=doc%201&passageId=passage%2F1&versionId=video-v1",
      citation: "[Inspection guide](#/episteme?documentId=doc%201&passageId=passage%2F1&versionId=video-v1)" },
  ]);
  expect(mocks.search).toHaveBeenCalledWith(caller, expect.anything());
  expect(mocks.post).toHaveBeenCalledWith(caller, "egress", { document_id: "doc 1", destination: "external" });
  expect(tools.some(tool => tool.name === "ingest_document" || tool.name === "submit_feedback")).toBe(false);
});
it("does not return evidence when export is refused", async () => {
  mocks.post.mockImplementation(async (_caller, operation) => {
    if (operation === "egress") throw new Error("forbidden");
    return { search: true };
  });
  mocks.search.mockResolvedValue([{ id: "p", document_id: "d" }]);
  mocks.configuration.mockResolvedValue({ actions: {} });
  const tool = (await agentKnowledgeTools(caller)).find(tool => tool.name === "search_knowledge")!;
  await expect(tool.execute({ space_id: "s", query: "q" })).rejects.toThrow("forbidden");
});

it("returns the current passage directory with source links when an agent reads a document", async () => {
  mocks.post.mockResolvedValue({ search: true, document: true });
  mocks.configuration.mockResolvedValue({ actions: {} });
  mocks.query.mockImplementation(async (_caller, kind) => kind === "document"
    ? [{ id: "doc-1", title: "Guide", current_version_id: "v2", current_parse_revision: 3 }]
    : kind === "version" ? [{ id: "v2", document_id: "doc-1", version_no: 2 }]
      : kind === "passage" ? [{ id: "p2", version_id: "v2", document_id: "doc-1", text: "Current evidence", parse_revision: 3 }] : []);
  const tool = (await agentKnowledgeTools(caller)).find(item => item.name === "get_document")!;

  await expect(tool.execute({ id: "doc-1" })).resolves.toMatchObject({
    document: { id: "doc-1", title: "Guide" },
    version: { id: "v2", version_no: 2 },
    passages: [{ id: "p2", text: "Current evidence", source_url: "#/episteme?documentId=doc-1&passageId=p2&versionId=v2" }],
  });
});

it("resolves an object attribute's linked document and publishes the appended version", async () => {
  mocks.post.mockImplementation(async (_caller, operation) => operation === "read-capabilities"
    ? { search: true, document: true }
    : operation === "attribute-document-binding" ? { linked: true, object_id: "pump-1", document_id: "doc-1", space_id: "space-1" }
    : operation === "object-knowledge" ? { passages: [], propertyReferences: {} }
    : operation === "document-edit-context" ? { document: { revision: 4, current_version_id: "v1" }, version: {
      filename: "guide.md", chunking_json: { strategy: "heading" },
    } } : operation === "document-edit-source" ? { bytes: Buffer.from("# Guide\n").toString("base64") } : {});
  mocks.configuration.mockResolvedValue({ actions: { register: "register", "submit-parsed": "parsed",
    "submit-extracted": "extracted", index: "index", publish: "publish" } });
  mocks.query.mockImplementation(async (_caller, kind, condition) => {
    if (kind === "space") return [{ id: "space-1", title: "Operations" }];
    if (kind === "document" && condition?.value === "doc-1") return [{ id: "doc-1", title: "Guide",
      space_id: "space-1", document_type: "manual", state: "active", current_version_id: "v1" }];
    return [];
  });
  mocks.upload.mockResolvedValue({ document_id: "doc-1", version_id: "v2", state: "completed" });
  const tool = (await agentKnowledgeTools(caller, ["space-1"])).find(item => item.name === "append_attribute_knowledge")!;
  await expect(tool.execute({ class_name: "Equipment", object_id: "pump-1",
    attribute_name: "maintenance", section_title: "Handover", content: "Check the pump.",
    idempotency_key: "run-1" })).resolves.toMatchObject({ version_id: "v2" });
  expect(mocks.upload).toHaveBeenCalledWith(caller, expect.any(Uint8Array), "guide.md", expect.objectContaining({
    document_id: "doc-1", edited_from_version_id: "v1", expected_document_revision: 4, activate: true,
  }), "run-1");
  const bytes = mocks.upload.mock.calls[0][1] as Uint8Array;
  expect(new TextDecoder().decode(bytes)).toContain("## Equipment/pump-1.maintenance · Handover\n\nCheck the pump.");
  expect(mocks.post).toHaveBeenCalledWith(caller, "attribute-document-binding", {
    operation: "get", class_name: "Equipment", object_id: "pump-1", attribute_name: "maintenance",
  });
});

it("lets an agent bind a document to an attribute only inside its selected knowledge scope", async () => {
  mocks.post.mockResolvedValue({ search: true, document: true });
  mocks.configuration.mockResolvedValue({ actions: { register: "register", "submit-parsed": "parsed",
    "submit-extracted": "extracted", index: "index", publish: "publish" } });
  mocks.query.mockResolvedValue([{ id: "space-1", title: "Operations" }]);
  const tool = (await agentKnowledgeTools(caller, ["space-1"])).find(item => item.name === "link_knowledge_document_to_attribute")!;
  await expect(tool.execute({ class_name: "Equipment", object_id: "pump-1", attribute_name: "maintenance", document_id: "doc-1", space_id: "other-space" }))
    .rejects.toThrow("outside the agent");
  expect(mocks.post).not.toHaveBeenCalledWith(caller, "attribute-document-binding", expect.anything());
  await expect(tool.execute({ class_name: "Equipment", object_id: "pump-1", attribute_name: "maintenance", document_id: "doc-1", space_id: "space-1" }))
    .resolves.toEqual({ search: true, document: true });
  expect(mocks.post).toHaveBeenCalledWith(caller, "attribute-document-binding", {
    class_name: "Equipment", object_id: "pump-1", attribute_name: "maintenance", document_id: "doc-1", space_id: "space-1", operation: "save",
  });
});

it("keeps linked documents isolated between two instances of the same business class", async () => {
  mocks.post.mockImplementation(async (_caller, operation, body) => operation === "read-capabilities"
    ? { search: true, document: true }
    : operation === "attribute-document-binding" ? { linked: true, object_id: body.object_id,
      document_id: body.object_id === "customer-a" ? "doc-a" : "doc-b", space_id: "space-1" }
    : operation === "document-edit-context" ? { document: { revision: 1, current_version_id: `v-${body.document_id}` }, version: {
      filename: "profile.md", chunking_json: {},
    } } : operation === "document-edit-source" ? { bytes: Buffer.from(`# ${body.document_id}\n`).toString("base64") } : {});
  mocks.configuration.mockResolvedValue({ actions: { register: "register", "submit-parsed": "parsed",
    "submit-extracted": "extracted", index: "index", publish: "publish" } });
  mocks.query.mockImplementation(async (_caller, kind, condition) => kind === "document"
    ? [{ id: condition.value, title: condition.value, space_id: "space-1", document_type: "profile", state: "active",
      current_version_id: `v-${condition.value}` }]
    : []);
  mocks.upload.mockImplementation(async (_caller, _bytes, _filename, metadata) => ({ document_id: metadata.document_id, version_id: `next-${metadata.document_id}` }));
  const tool = (await agentKnowledgeTools(caller)).find(item => item.name === "append_attribute_knowledge")!;
  for (const objectId of ["customer-a", "customer-b"]) {
    await tool.execute({ class_name: "Customer", object_id: objectId, attribute_name: "profile", section_title: "Call note",
      content: `Update for ${objectId}`, idempotency_key: `run-${objectId}` });
  }
  expect(mocks.upload.mock.calls.map(call => call[3].document_id)).toEqual(["doc-a", "doc-b"]);
  expect(mocks.upload.mock.calls[0][1]).not.toEqual(mocks.upload.mock.calls[1][1]);
});
