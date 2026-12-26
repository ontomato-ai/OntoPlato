import { afterEach, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ post: vi.fn(), query: vi.fn(), upload: vi.fn(), configuration: vi.fn() }));
vi.mock("../service", () => ({
  epistemePost: mocks.post,
  queryKnowledge: mocks.query,
  uploadKnowledge: mocks.upload,
  configuration: mocks.configuration,
}));
import { appendAttributeDocument, linkAttributeDocument } from "../attribute-documents";

const caller = {
  domainId: "domain",
  userId: "executor",
  credentials: { apiKey: "executor-key", headers: {} },
};

afterEach(() => { vi.resetAllMocks(); });

it("appends the caller's section title and content to the bound document", async () => {
  mocks.post.mockImplementation(async (_caller, operation) => operation === "attribute-document-binding"
    ? { linked: true, object_id: "customer-1", document_id: "doc-1", space_id: "space-1" }
    : operation === "object-knowledge" ? { passages: [] }
    : operation === "document-edit-context" ? {
      document: { revision: 4, current_version_id: "v1" },
      version: { filename: "profile.md", chunking_json: { strategy: "heading" } },
    }
    : operation === "document-edit-source" ? { bytes: Buffer.from("# Profile\n").toString("base64") } : {});
  mocks.query.mockResolvedValue([{
    id: "doc-1", title: "Customer profile", space_id: "space-1", document_type: "profile",
    state: "active", current_version_id: "v1",
  }]);
  mocks.upload.mockResolvedValue({ document_id: "doc-1", version_id: "v2", state: "running" });

  await expect(appendAttributeDocument(caller, {
    class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
    section_title: "Field history", content: "- why_do: Before → After",
  }, "event-1", { background: true })).resolves.toMatchObject({ version_id: "v2" });

  const [actualCaller, bytes, filename, metadata, key, background] = mocks.upload.mock.calls[0];
  expect(actualCaller).toBe(caller);
  expect(new TextDecoder().decode(bytes)).toBe("# Profile\n\n## Field history\n\n- why_do: Before → After\n");
  expect(filename).toBe("profile.md");
  expect(metadata).toMatchObject({
    document_id: "doc-1", edited_from_version_id: "v1", expected_document_revision: 4,
    expected_current_version_id: "v1", activate: true,
  });
  expect(key).toBe("event-1");
  expect(background).toBe(true);
});

it("refuses to append when the attribute has no linked document", async () => {
  mocks.post.mockResolvedValue({ linked: false });
  mocks.upload.mockResolvedValue({});
  await expect(appendAttributeDocument(caller, {
    class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
    section_title: "Field history", content: "Changed",
  }, "event-1")).rejects.toThrow("No knowledge document is linked");
  expect(mocks.upload).not.toHaveBeenCalled();
});

it("links only through the existing attribute binding owner", async () => {
  mocks.post.mockResolvedValue({ linked: true, document_id: "doc-1", space_id: "space-1" });
  await linkAttributeDocument(caller, {
    class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
    document_id: "doc-1", space_id: "space-1",
  });
  expect(mocks.post).toHaveBeenCalledWith(caller, "attribute-document-binding", {
    class_name: "Customer", object_id: "customer-1", attribute_name: "profile",
    document_id: "doc-1", space_id: "space-1", operation: "save",
  });
});
