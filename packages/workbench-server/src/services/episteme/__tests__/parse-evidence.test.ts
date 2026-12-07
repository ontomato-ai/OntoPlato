import { expect, it, vi } from "vitest";
vi.mock("../document-parser", () => ({ parseKnowledgeDocument: vi.fn().mockResolvedValue({ parser: "test", blocks: [] }) }));
import { parseEvidence } from "../parse-evidence";
import { knowledgeHash } from "../passages";
it("separates the parser envelope from the strict immutable version contract", async () => {
  const bytes = new TextEncoder().encode("# Knowledge\n\nA source paragraph.");
  const result = await parseEvidence(bytes, "source.md", { id: "v1", documentId: "d1", spaceId: "s1", domainId: "domain1", fileHash: knowledgeHash(bytes), parseRevision: 1, bytes: "extra", filename: "source.md" } as never);
  expect(result.passages).toHaveLength(2);
  expect(result.passages[1].text).toBe("A source paragraph.");
  expect(result.passages[1].location).toMatchObject({ kind: "text", startLine: 3 });
});
