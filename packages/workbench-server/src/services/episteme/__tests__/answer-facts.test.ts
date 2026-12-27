import { beforeEach, expect, it, vi } from "vitest";
import { knowledgeAnswerRequestSchema, knowledgeAnswerSchema } from "@ontomato/contracts/episteme";

const api = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn(), action: vi.fn(), chat: vi.fn(), search: vi.fn() }));
vi.mock("../service", () => ({
  epistemePost: async () => ({ allowed: true }),
  callerHeaders: () => ({}),
  configuration: async () => ({ actions: { "save-qa": "save" } }),
  knowledgeAction: api.action,
  searchKnowledgeService: api.search,
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://127.0.0.1:18087" } } }));
vi.mock("../../../utils/backend-client", () => ({ backendPost: api.post, backendGet: api.get }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: class { request = api.chat; } }));
import { answerKnowledge } from "../answer";

const caller = { domainId: "example", userId: "reader", credentials: { locale: "en" } };
const input = knowledgeAnswerRequestSchema.parse({ space_id: "space", route: "fact", query: "List inspection records." });
const taskId = "00000000-0000-4000-8000-000000000001";
const sessionId = "00000000-0000-4000-8000-000000000002";
const datasetId = "00000000-0000-4000-8000-000000000003";
const secondId = "00000000-0000-4000-8000-000000000004";
const dataset = (count: number) => ({ columns: [{ key: "record" }], rows: Array.from({ length: count }, (_, i) => ({ record: `INSPECT-${i + 1}` })) });

beforeEach(() => {
  vi.resetAllMocks();
  api.post.mockImplementation(async (_name, _url, body) => ({ text: JSON.stringify(body.op === "start"
    ? { taskId, sessionRef: { sessionId } }
    : { status: "completed", files: [{ id: datasetId }] }) }));
  api.action.mockResolvedValue({ id: "qa-record" });
});

it.each([24, 25, 31])("preserves a dataset citation and reports display limits for %i rows", async count => {
  api.get.mockResolvedValue({ text: JSON.stringify({ payload: dataset(count) }) });
  const result = knowledgeAnswerSchema.parse(await answerKnowledge(caller, input, "ui"));
  expect(result.status).toBe(count === 24 ? "answered" : "partial");
  expect(result.sentences.length).toBe(count === 24 ? count : 1);
  const source = result.sentences.at(-1)!.citations[0];
  expect(source).toMatchObject({ kind: "fact", id: datasetId });
  expect(new URLSearchParams(source.href.split("?")[1]).get("retrievalId")).toBe(sessionId);
  expect(api.action.mock.calls[0][2]).toMatchObject({ fact_sources: [{ id: datasetId, retrieval_id: sessionId }], context: { status: result.status } });
  expect(api.chat).not.toHaveBeenCalled();
});

it("keeps an oversized cell available through its dataset without copying it into the answer", async () => {
  const payload = { columns: [{ key: "record" }], rows: [{ record: "x".repeat(24_001) }] };
  api.get.mockResolvedValue({ text: JSON.stringify({ payload }) });
  const result = await answerKnowledge(caller, input, "ui");
  expect(result.status).toBe("partial");
  expect(result.sentences[0].citations[0].id).toBe(datasetId);
  expect(result.sentences[0].text.length).toBeLessThan(1000);
});

it.each([0, 1])("marks an upstream truncated result partial even with %i available rows", async count => {
  api.get.mockResolvedValue({ text: JSON.stringify({ payload: { ...dataset(count), truncation: { truncated: true, rowLimit: 100 } } }) });
  const result = await answerKnowledge(caller, input, "ui");
  expect(result.status).toBe("partial");
  expect(result.sentences[0].citations[0].id).toBe(datasetId);
});

it("retains citations to later datasets when earlier rows consume the display budget", async () => {
  api.post.mockResolvedValueOnce({ text: JSON.stringify({ taskId, sessionRef: { sessionId } }) })
    .mockResolvedValueOnce({ text: JSON.stringify({ status: "completed", files: [{ id: datasetId }, { id: secondId }] }) });
  api.get.mockResolvedValueOnce({ text: JSON.stringify({ payload: dataset(24) }) })
    .mockResolvedValueOnce({ text: JSON.stringify({ payload: dataset(1) }) });
  const result = await answerKnowledge(caller, input, "ui");
  expect(result.status).toBe("partial");
  expect(new Set(result.sentences.flatMap(row => row.citations.map(source => source.id)))).toEqual(new Set([datasetId, secondId]));
});

it("keeps a genuine empty query result insufficient", async () => {
  api.get.mockResolvedValue({ text: JSON.stringify({ payload: dataset(0) }) });
  const result = await answerKnowledge(caller, input, "ui");
  expect(result).toMatchObject({ status: "insufficient", sentences: [] });
});
