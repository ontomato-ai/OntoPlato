import { afterEach, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ post: vi.fn(), query: vi.fn(), search: vi.fn() }));
vi.mock("../service", () => ({ epistemePost: mocks.post, queryKnowledge: mocks.query, searchKnowledgeService: mocks.search }));
import { agentKnowledgeTools } from "../agent-tools";
const caller = { domainId: "domain", userId: "executor", credentials: { apiKey: "executor-key", headers: { "X-Ontomato-Retrieval-Caller-Id": "scope" } } };
afterEach(() => { vi.resetAllMocks(); });
it("offers no tools without readable knowledge classes", async () => {
  mocks.post.mockResolvedValue({ search: false });
  expect(await agentKnowledgeTools(caller)).toEqual([]);
});
it("returns source links with evidence and checks export permission using the scoped executor", async () => {
  mocks.post.mockResolvedValue({ search: true, passage: true, document: true, objectKnowledge: true, term: true });
  mocks.search.mockResolvedValue([{ id: "passage/1", document_id: "doc 1", text: "Evidence" }]);
  mocks.query.mockResolvedValue([{ id: "doc 1", title: "Inspection guide" }]);
  const tools = await agentKnowledgeTools(caller);
  const search = tools.find(tool => tool.name === "search_knowledge")!;
  expect(await search.execute({ space_id: "space", query: "inspection" })).toEqual([
    { id: "passage/1", document_id: "doc 1", title: "Inspection guide", text: "Evidence", source_url: "#/episteme?documentId=doc%201&passageId=passage%2F1",
      citation: "[Inspection guide](#/episteme?documentId=doc%201&passageId=passage%2F1)" },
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
  const tool = (await agentKnowledgeTools(caller)).find(tool => tool.name === "search_knowledge")!;
  await expect(tool.execute({ space_id: "s", query: "q" })).rejects.toThrow("forbidden");
});
