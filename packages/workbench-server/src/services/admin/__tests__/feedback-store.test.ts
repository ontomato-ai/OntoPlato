import { beforeAll, beforeEach, expect, it, vi } from "vitest";

const { query, principalDirectory, runMessages, searchRunMessages, channelAgents } = vi.hoisted(() => ({
  query: vi.fn(), principalDirectory: vi.fn(), runMessages: vi.fn(), searchRunMessages: vi.fn(), channelAgents: vi.fn(),
}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query }),
  qualifiedTable: (name: string) => name,
}));
vi.mock("../../assistant/store", () => ({
  assistantStore: { channelAgents },
}));
vi.mock("../../identity/principal-directory", () => ({ readPrincipalDirectory: principalDirectory }));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class {
    async runMessages(ids: string[]) {
      return runMessages(ids);
    }
    async searchRunMessages(ids: string[], text: string) {
      return searchRunMessages(ids, text);
    }
  },
}));

import { countFeedback, feedbackTurnKey, listFeedback, selectFeedbackRows } from "../feedback-store";

const thread = "11111111-1111-4111-8111-111111111111";

beforeAll(() => {
});

it("uses a target that is itself a turn", () => {
  expect(feedbackTurnKey({ targetId: "turn.thread.2", threadId: thread, requestSeq: 1 })).toBe("turn.thread.2");
});

it("builds the key from the conversation and its turn number", () => {
  expect(feedbackTurnKey({ threadId: thread, requestSeq: 3 })).toBe(`turn.${thread}.3`);
});

it("is empty when the record names no turn", () => {
  expect(feedbackTurnKey({ targetId: "target", threadId: thread })).toBe("");
});

const regularAgentId = "99999999-9999-4999-8999-999999999999";

beforeEach(() => {
  query.mockReset();
  principalDirectory.mockReset();
  principalDirectory.mockResolvedValue({ options: [] });
  runMessages.mockReset();
  runMessages.mockImplementation((ids: string[]) => ids.map(runId => ({ runId, messages: [] })));
  searchRunMessages.mockReset();
  channelAgents.mockReset();
  channelAgents.mockResolvedValue([{ id: regularAgentId, kind: "regular" }]);
});

function row() {
  return {
    id: "44444444-4444-4444-8444-444444444444",
    session_id: thread,
    run_id: "22222222-2222-4222-8222-222222222222",
    target_id: "33333333-3333-4333-8333-333333333333",
    rating: "like",
    text: "",
    updated_at: "2026-11-19T08:00:00.000Z",
    owner_id: "user-1",
    domain_id: "domain-1",
    agent_id: regularAgentId,
    request_seq: 9,
    total: 1,
  };
}

it("reads every record unpaged and takes turnKey from the joined turn without joining assistant_agents", async () => {
  query.mockResolvedValue({ rows: [row()] });

  const page = await listFeedback({ domainId: "domain-1", all: true, locale: "en", viewer: {} });

  expect(page.records[0]?.turnKey).toBe(`turn.${thread}.9`);
  const [sql, params] = query.mock.calls[0] as [string, unknown[]];
  expect(sql).not.toContain("assistant_agents");
  expect(sql).toContain("t.request_seq");
  expect(sql).toContain("f.id=$9");
  expect(sql).not.toContain("LIMIT");
  expect(params).toHaveLength(13);
  expect(params[12]).toEqual([regularAgentId]);
});

it("labels every record and offers the filter choices in the request language", async () => {
  query.mockResolvedValue({ rows: [row()] });

  const page = await listFeedback({ domainId: "domain-1", all: true, locale: "en", viewer: {} });

  expect(page.records[0]).toMatchObject({
    sourceType: "qa",
    sourceTypeLabel: "Query",
    rating: "like",
    ratingLabel: "Like",
  });
  expect(page.filters).toEqual({
    sourceType: {
      label: "Source",
      options: [
        { value: "qa", label: "Query" },
        { value: "analysis_task", label: "Analysis task" },
      ],
    },
    rating: {
      label: "Rating",
      options: [
        { value: "like", label: "Like" },
        { value: "dislike", label: "Dislike" },
      ],
    },
  });
});

it("filters by one feedback id", async () => {
  query.mockResolvedValue({ rows: [row()] });

  await listFeedback({
    domainId: "domain-1",
    feedbackId: "44444444-4444-4444-8444-444444444444",
    all: true,
    locale: "en",
    viewer: {},
  });

  const [sql, params] = query.mock.calls[0] as [string, unknown[]];
  expect(sql).toContain("f.id=$9");
  expect(params[8]).toBe("44444444-4444-4444-8444-444444444444");
});

it("bounds runtime message facts by five hundred selected feedback rows", async () => {
  query.mockResolvedValue({
    rows: Array.from({ length: 501 }, (_, index) => ({
      ...row(),
      id: `feedback-${index}`,
      run_id: `run-${index}`,
      total: 501,
    })),
  });

  await listFeedback({ domainId: "domain-1", all: true, locale: "en", viewer: {} });

  expect(runMessages.mock.calls.map(([ids]) => ids.length)).toEqual([500, 1]);
});

it("matches a keyword at its owners with one filter for the list, the counts and the export", async () => {
  const candidates = "SELECT DISTINCT f.run_id";
  const questionRun = "22222222-2222-4222-8222-222222222222";
  const otherRun = "55555555-5555-4555-8555-555555555555";
  const answer = "33333333-3333-4333-8333-333333333333";
  query.mockImplementation(async (sql: string) =>
    ({ rows: sql.startsWith(candidates) ? [{ run_id: questionRun }, { run_id: otherRun }] : [] }));
  principalDirectory.mockResolvedValue({ options: [{ id: "user-2", name: "Ann", kind: "member" }] });
  searchRunMessages.mockResolvedValue({ firstUserMessageRunIds: [questionRun], messageIds: [answer] });
  const viewer = { token: "viewer" };
  const filter = { domainId: "domain-1", keyword: " ann ", rating: "like" as const, viewer };

  await selectFeedbackRows(filter);
  await countFeedback({ ...filter, by: "sourceType" });
  await listFeedback({ ...filter, all: true });

  const others = ["domain-1", null, "like", null, null, null, null, null, null, null, null, null, [regularAgentId]];
  const reads = query.mock.calls.filter(([sql]) => !sql.startsWith(candidates));
  expect(query.mock.calls.filter(([sql]) => sql.startsWith(candidates)).map(([, params]) => params))
    .toEqual([others, others, others]);
  expect(reads).toHaveLength(3);
  for (const [sql, params] of reads) {
    expect(sql).not.toContain("assistant_agents");
    expect(sql).toContain("f.text ILIKE '%'||$5||'%' OR s.owner_id=ANY($10::text[]) OR f.run_id=ANY($11::uuid[]) OR f.target_id=ANY($12::uuid[])");
    expect(params.slice(0, 13)).toEqual(["domain-1", null, "like", null, "ann", null, null, null, null, ["user-2"], [questionRun], [answer], [regularAgentId]]);
  }
  expect(principalDirectory.mock.calls).toEqual(Array(3).fill([viewer, { kind: "member", keyword: "ann", limit: 100 }]));
  expect(searchRunMessages.mock.calls).toEqual(Array(3).fill([[questionRun, otherRun], "ann"]));
});

it("asks no owner for a blank keyword", async () => {
  query.mockResolvedValue({ rows: [] });

  await countFeedback({ domainId: "domain-1", by: "rating", keyword: "  ", viewer: {} });

  expect(query.mock.calls.map(([, params]) => params)).toEqual([["domain-1", null, null, null, null, null, null, null, null, null, null, null, [regularAgentId]]]);
  expect(principalDirectory).not.toHaveBeenCalled();
  expect(searchRunMessages).not.toHaveBeenCalled();
});
