import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ post: vi.fn(), runtime: vi.fn(), scope: vi.fn() }));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://127.0.0.1:18087" } } }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: class { request = mocks.runtime; } }));
vi.mock("../../../utils/backend-client", () => ({
  backendPost: mocks.post,
  buildBackendHeaders: () => ({ tk: "test-session" }),
}));
vi.mock("../definition-scope", () => ({ resolveKnowledgeDefinitionScope: mocks.scope }));
import { searchKnowledgeService } from "../service";
import { HttpError } from "../../../utils/errors";

const caller = { domainId: "domain1", userId: "reader", credentials: { token: "test-session" } };
const request = { query: "inspection", space_id: "space1", mode: "hybrid" };
const hits = [
  { id: "passage-a", document_id: "doc-a", text: "Inspection procedure", score: 0.5 },
  { id: "passage-b", document_id: "doc-b", text: "Inspection checklist", score: 0.4 },
  { id: "passage-c", document_id: "doc-b", text: "Inspection archive", score: 0.3 },
];

function setup(output: { order: unknown; relevance?: Record<string, number> }, current = hits) {
  mocks.runtime.mockResolvedValue(output);
  mocks.post.mockImplementation(async (name: string, _url: string, body: { passage_ids?: string[] }) => {
    let result: unknown;
    if (name === "episteme-read-capabilities") result = { term: false };
    else if (name === "episteme-search") result = hits;
    else if (name === "episteme-egress") result = { allowed: true };
    else if (name === "episteme-revalidate") result = body.passage_ids?.flatMap(id => current.filter(hit => hit.id === id).map(hit => ({ ...hit })));
    else throw new Error(`Unexpected operation ${name}`);
    return { text: JSON.stringify(result) };
  });
}

afterEach(() => { vi.resetAllMocks(); });

describe("knowledge search reranking", () => {
  it("maps request-local ranks back to evidence and preserves candidates omitted or repeated by the model", async () => {
    setup({ order: [2, 2] });
    const result = await searchKnowledgeService(caller, request);
    expect(result.map(hit => hit.id)).toEqual(["passage-c", "passage-a", "passage-b"]);
    expect(result.map(hit => hit.score)).toEqual([0.3, 0.5, 0.4]);
    const body = mocks.runtime.mock.calls[0][2];
    expect(body).toEqual({ query: "inspection", documents: hits.map(hit => hit.text) });
  });

  it.each([[ -1 ], [3], [1.5], ["1"], null] as unknown[])(
    "rejects an invalid model ranking: %s", async order => {
      setup({ order });
      await expect(searchKnowledgeService(caller, request)).rejects.toMatchObject({ status: 422, code: "RERANK_INVALID" });
    },
  );

  it("does not return evidence revoked while the model is ranking", async () => {
    setup({ order: [1, 0, 2] }, [hits[0], hits[2]]);
    expect((await searchKnowledgeService(caller, request)).map(hit => hit.id)).toEqual(["passage-a", "passage-c"]);
  });

  it("returns revalidated fused results when a source cannot be sent to the model", async () => {
    setup({ order: [0, 1, 2] }, [hits[0], hits[2]]);
    const post = mocks.post.getMockImplementation()!;
    mocks.post.mockImplementation((name: string, ...args: unknown[]) => {
      if (name === "episteme-egress") throw new HttpError(403, "Egress forbidden");
      return post(name, ...args);
    });
    expect((await searchKnowledgeService(caller, request)).map(hit => hit.id)).toEqual(["passage-a", "passage-c"]);
    expect(mocks.runtime).not.toHaveBeenCalled();
  });

  it("does not broaden a Definition that becomes empty during ranking", async () => {
    setup({ order: [0, 1, 2] });
    mocks.scope.mockResolvedValueOnce({ objects: [{ className: "Pump", objectId: "1" }] }).mockResolvedValueOnce({ objects: [] });
    expect(await searchKnowledgeService(caller, { ...request, definitionId: "definition1" })).toEqual([]);
  });

  it("keeps authorized retrieval available when no dedicated reranker is configured", async () => {
    setup({ order: [] }, [hits[0], hits[2]]);
    mocks.runtime.mockRejectedValue(new HttpError(422, "No reranker", "MODEL_NOT_CONFIGURED"));
    expect((await searchKnowledgeService(caller, { ...request, min_relevance: 0.35 })).map(hit => hit.id))
      .toEqual(["passage-a", "passage-c"]);
  });
});

it("keeps only relevant results after reranking and current permission revalidation", async () => {
  setup({ order: [2, 1, 0], relevance: { "0": 0.9, "1": 0.2, "2": 0.98 } }, [hits[0], hits[1]]);
  const result = await searchKnowledgeService(caller, { ...request, limit: 2, candidate_limit: 3, min_relevance: 0.5 });
  expect(result.map(hit => hit.id)).toEqual(["passage-a"]);
});
