import { expect, it, vi } from "vitest";
vi.mock("../document-parser", () => ({ parseKnowledgeDocument: vi.fn().mockResolvedValue({ parser: "test", blocks: [] }) }));
import { parseEvidence } from "../parse-evidence";
import { knowledgeHash } from "../passages";
import { parseKnowledgeDocument } from "../document-parser";

it("keeps sparse OCR field labels with their values and preserves page boundaries", async () => {
  const ocr = (text: string, page: number, bbox: number[]) => ({ text, kind: "text" as const, headingPath: [],
    location: { kind: "image" as const, page, bbox, unit: "pixel" as const, ocr: true, ocrConfidence: 90 } });
  vi.mocked(parseKnowledgeDocument).mockResolvedValueOnce({ parser: "ocr", pageCount: 2, blocks: [
    ocr("核对短语", 1, [20, 200, 120, 230]), ocr("青禾归档-1234", 1, [250, 201, 450, 231]),
    ocr("下一页", 2, [20, 20, 120, 50]),
  ] });
  const bytes = new Uint8Array([1]);
  const result = await parseEvidence(bytes, "资料交接单.png", { id: "v", documentId: "d", spaceId: "s", domainId: "domain", fileHash: knowledgeHash(bytes), parseRevision: 1 });
  const phrase = result.passages.find(p => p.text.includes("青禾归档"))!;
  expect(phrase.text).toBe("核对短语 青禾归档-1234");
  expect(phrase.retrieval_text).toContain("资料交接单");
  expect(phrase.location).toMatchObject({ page: 1, bbox: [20, 200, 450, 231] });
  expect(phrase.text).not.toContain("下一页");
});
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
it("applies upload chunk length and overlap while preserving exact source offsets", async () => {
  const source = "A".repeat(250) + "😀" + "B".repeat(280);
  const bytes = new TextEncoder().encode(source);
  const result = await parseEvidence(bytes, "source.txt", { id: "v", documentId: "d", spaceId: "s", domainId: "domain", fileHash: knowledgeHash(bytes), parseRevision: 1, chunking: { maxLength: 200, overlap: 50 } });
  expect(result.passages.length).toBeGreaterThan(2);
  for (const passage of result.passages) {
    expect(passage.text.length).toBeLessThanOrEqual(200);
    const location = passage.location as { start: number; end: number };
    expect(source.slice(location.start, location.end)).toBe(passage.text);
    expect(passage.text).not.toMatch(/^[\uDC00-\uDFFF]|[\uD800-\uDBFF]$/);
  }
  expect(result.passages[0].text.slice(-50)).toBe(result.passages[1].text.slice(0, 50));
  await expect(parseEvidence(bytes, "source.txt", { id: "v", documentId: "d", spaceId: "s", domainId: "domain", fileHash: knowledgeHash(bytes), parseRevision: 1, chunking: { maxLength: 200, overlap: 200 } })).rejects.toThrow();
});

it("keeps original text when reviewing OCR or excluding a passage", async () => {
  const source = "First source line.\n\nA value was scanned as O1.";
  const bytes = new TextEncoder().encode(source);
  const parsed = await parseEvidence(bytes, "rules.txt", {
    id: "v", documentId: "d", spaceId: "s", domainId: "domain", fileHash: knowledgeHash(bytes), parseRevision: 1,
    chunking: { corrections: [{ ordinal: 0, exclude: true }, { ordinal: 1, text: "A value was scanned as 01." }] },
  });
  expect(parsed.passages[0]).toMatchObject({ text: "First source line.", retrieval_enabled: "false" });
  expect(parsed.passages[1]).toMatchObject({ text: "A value was scanned as O1.", retrieval_text: "A value was scanned as 01.", location: { startLine: 3 } });
});

it("uses complete sentences and stores the parent without indexing a duplicate copy", async () => {
  const first = "A".repeat(150) + "。";
  const source = first + "B".repeat(155) + "。";
  const bytes = new TextEncoder().encode(source);
  const parsed = await parseEvidence(bytes, "rules.txt", {
    id: "v", documentId: "d", spaceId: "s", domainId: "domain", fileHash: knowledgeHash(bytes), parseRevision: 1,
    chunking: { strategy: "parent-child", maxLength: 200 },
  });
  const parent = parsed.passages.find(passage => passage.kind === "parent");
  expect(parent).toMatchObject({ text: source, retrieval_enabled: "false" });
  expect(parsed.passages[0]).toMatchObject({ text: first, parent_id: parent?.id });
  expect(parsed.passages[1]).toMatchObject({ parent_id: parent?.id, location: { start: first.length } });
});
