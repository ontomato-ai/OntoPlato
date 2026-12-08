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
it("retains Markdown table columns, empty cells and row source locations", async () => {
  const bytes = new TextEncoder().encode("# Inspection\n\n| Object | Interval |\n| --- | --- |\n| P-1 | 7 days |\n| P-2 | |\n");
  const result = await parseEvidence(bytes, "rules.md", { id: "v", documentId: "d", spaceId: "s", domainId: "domain", fileHash: knowledgeHash(bytes), parseRevision: 1 });
  expect(result.passages[1]).toMatchObject({ kind: "table", structure: { headers: ["Object", "Interval"], rows: [["P-1", "7 days"], ["P-2", ""]] } });
  expect((result.passages[1] as any).structure.rowLocations[1].startLine).toBe(5);
  expect(result.passages.filter(passage => passage.kind === "table_row")).toMatchObject([
    { text: "Object: P-1 · Interval: 7 days", location: { startLine: 5, tableRow: 1 } },
    { text: "Object: P-2 · Interval: ", location: { startLine: 6, tableRow: 2 } },
  ]);
});
