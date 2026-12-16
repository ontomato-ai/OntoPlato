import { beforeEach, expect, it, vi } from "vitest";
import { knowledgeAnswerRequestSchema } from "@ontomato/contracts/episteme";
import { HttpError } from "../../../utils/errors";

const api = vi.hoisted(() => ({ post: vi.fn(), search: vi.fn(), query: vi.fn(), chat: vi.fn() }));
vi.mock("../service", () => ({
  epistemePost: api.post,
  searchKnowledgeService: api.search,
  queryKnowledge: api.query,
}));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class { request = api.chat; },
}));
import { answerKnowledge } from "../answer";

const caller = { domainId: "example", userId: "reader", credentials: {} };
const input = knowledgeAnswerRequestSchema.parse({ space_id: "space", route: "narrative", query: "How often should the team inspect the site?" });
const passage = { id: "rule", document_id: "document", version_id: "active", text: "Inspect the site weekly." };

beforeEach(() => {
  vi.resetAllMocks();
  api.post.mockImplementation(async (_, operation) => operation === "revalidate" ? [passage] : { allowed: true });
  api.query.mockResolvedValue([{ id: "document", title: "Inspection policy" }]);
  api.chat.mockResolvedValue({ content: '{"sentences":[{"text":"Inspect the site weekly.","evidence":[0]}]}' });
});

it("answers with a semantic match and preserves its source citation", async () => {
  api.search.mockImplementation(async (_, request) => request.mode === "hybrid" ? [passage] : []);
  const result = await answerKnowledge(caller, input, "ui", undefined, false);
  expect(result).toMatchObject({ status: "answered", effectiveRetrievalMode: "hybrid", sentences: [{ citations: [{ id: "rule", versionId: "active" }] }] });
});

it("uses keyword evidence while the selected embedding model is waiting for an index rebuild", async () => {
  api.search.mockRejectedValueOnce(new HttpError(409, "Index rebuild required", "EPISTEME_VECTOR_UNAVAILABLE")).mockResolvedValueOnce([passage]);
  const result = await answerKnowledge(caller, input, "ui", undefined, false);
  expect(result).toMatchObject({ status: "answered", effectiveRetrievalMode: "keyword" });
});

it("does not broaden retrieval or send evidence to the model after authorization is refused", async () => {
  api.search.mockRejectedValue(new HttpError(403, "Read denied"));
  await expect(answerKnowledge(caller, input, "ui", undefined, false)).rejects.toMatchObject({ status: 403 });
  expect(api.chat).not.toHaveBeenCalled();
});
