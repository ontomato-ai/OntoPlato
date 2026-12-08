import { describe, expect, it, vi } from "vitest";
import type { AuthorizedKnowledgePassage, KnowledgeSearchHit } from "@ontomato/contracts/episteme";
import { knowledgeHash, parseKnowledgeText } from "../passages";
import { fuseKnowledgeRanks, searchKnowledge, type KnowledgeSearchPorts } from "../search";

const caller = { domainId: "domain1", principalId: "reader" };
const request = { query: "inspection", spaceId: "space1" };
function row(id: string): AuthorizedKnowledgePassage {
  const bytes = new TextEncoder().encode("Pump inspection");
  const passage = parseKnowledgeText({ bytes, format: "text", parseRevision: 1,
    version: { id: "v1", documentId: "doc1", spaceId: "space1", domainId: "domain1", mediaRef: "media1",
      versionNo: 1, fileHash: knowledgeHash(bytes) } })[0];
  return { passage: { ...passage, id }, documentState: "active", currentVersionId: "v1", currentParseRevision: 1 };
}
function setup() {
  const ports = {
    authorizeScope: vi.fn().mockResolvedValue({ handle: "authorized-scope", empty: false }),
    recall: vi.fn().mockImplementation(async channel => channel === "keyword" ? [{ passageId: "a" }, { passageId: "b" }] : [{ passageId: "b" }]),
    readAuthorized: vi.fn().mockImplementation(async (_caller, _request, _scope, ids: string[]) => ids.map(row)),
    rerank: vi.fn().mockResolvedValue(["a", "b"]),
  } satisfies KnowledgeSearchPorts;
  return ports;
}

describe("governed knowledge retrieval", () => {
  it("fuses ranks without inflating scores from duplicate index hits", () => {
    const result = fuseKnowledgeRanks([[{ passageId: "a" }, { passageId: "a" }, { passageId: "b" }], [{ passageId: "b" }]]);
    expect(result.get("a")).toBe(1 / 61);
    expect(result.get("b")).toBe(1 / 62 + 1 / 61);
  });

  it("rejects a foreign object scope before any index access", async () => {
    const ports = setup();
    await expect(searchKnowledge(caller, { ...request, scope: { kind: "object", object: { domainId: "other", className: "Pump", objectId: "1" } } }, ports))
      .rejects.toThrow("KNOWLEDGE_SCOPE_DOMAIN_MISMATCH");
    expect(ports.recall).not.toHaveBeenCalled();
  });

  it("does not broaden an empty authorized scope to an unrestricted search", async () => {
    const ports = setup();
    ports.authorizeScope.mockResolvedValue({ handle: "empty", empty: true });
    expect(await searchKnowledge(caller, request, ports)).toEqual([]);
    expect(ports.recall).not.toHaveBeenCalled();
  });

  it("removes foreign, superseded and offline facts before sending text to the reranker", async () => {
    const ports = setup();
    const rows = [row("a"), row("b"), row("other-space"), row("other-domain"), row("offline")];
    rows[1].currentVersionId = "v2";
    rows[2].passage.spaceId = "other";
    rows[3].passage.domainId = "other";
    rows[4].documentState = "offline";
    ports.recall.mockResolvedValue(rows.map(r => ({ passageId: r.passage.id })));
    ports.readAuthorized.mockResolvedValue(rows);
    ports.rerank.mockResolvedValue(["a", "a", "invented", "b"]);
    const hits = await searchKnowledge(caller, request, ports);
    expect(ports.rerank.mock.calls[0][2].map((hit: KnowledgeSearchHit) => hit.passage.id)).toEqual(["a"]);
    expect(hits.map(hit => hit.passage.id)).toEqual(["a"]);
  });

  it("drops permission revocation during reranking instead of returning previously read text", async () => {
    const ports = setup();
    ports.readAuthorized.mockResolvedValueOnce([row("a"), row("b")]).mockResolvedValueOnce([row("b")]);
    expect((await searchKnowledge(caller, request, ports)).map(hit => hit.passage.id)).toEqual(["b"]);
  });

  it("drops passages from a superseded parse of the same document version", async () => {
    const ports = setup();
    const stale = row("a");
    stale.currentParseRevision = 2;
    ports.readAuthorized.mockResolvedValue([stale, row("b")]);
    expect((await searchKnowledge(caller, request, ports)).map(hit => hit.passage.id)).toEqual(["b"]);
  });

  it("fails closed when scope authorization or one recall channel fails", async () => {
    const ports = setup();
    ports.authorizeScope.mockRejectedValueOnce(new Error("forbidden"));
    await expect(searchKnowledge(caller, request, ports)).rejects.toThrow("forbidden");
    expect(ports.recall).not.toHaveBeenCalled();
    ports.recall.mockRejectedValue(new Error("index unavailable"));
    await expect(searchKnowledge(caller, request, ports)).rejects.toThrow("index unavailable");
    expect(ports.rerank).not.toHaveBeenCalled();
  });

  it("uses only the requested channel and preserves fused order without a reranker", async () => {
    const ports = setup();
    const hits = await searchKnowledge(caller, { ...request, mode: "vector", limit: 1 }, { ...ports, rerank: undefined });
    expect(hits.map(hit => hit.passage.id)).toEqual(["b"]);
    expect(ports.recall.mock.calls.map(args => args[0])).toEqual(["vector"]);
  });
});
