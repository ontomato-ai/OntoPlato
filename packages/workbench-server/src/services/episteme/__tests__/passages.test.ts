import { describe, expect, it } from "vitest";
import { knowledgePassageSchema, type KnowledgeVersion } from "@ontomato/contracts/episteme";
import { knowledgeHash, parseKnowledgeText } from "../passages";
import { validateKnowledgeMentions } from "../mentions";

function parse(text: string, options: { format?: "markdown" | "text"; parseRevision?: number; maxPassageLength?: number } = {}) {
  const bytes = new TextEncoder().encode(text);
  const version: KnowledgeVersion = { id: "v1", documentId: "doc1", spaceId: "space1", domainId: "domain1",
    fileHash: knowledgeHash(bytes), mediaRef: "media1", versionNo: 1 };
  return parseKnowledgeText({ bytes, version, format: "markdown", parseRevision: 1, ...options });
}

describe("knowledge text parsing", () => {
  it("preserves exact source slices and line positions across CRLF and non-ASCII text", () => {
    const text = "# 手册\r\n\r\n泵 A 的维护😀\r\n每周检查。\r\n\r\n## 注意事项\r\n关闭电源。";
    const passages = parse(text);
    expect(passages.map(p => p.headingPath)).toEqual([["手册"], ["手册"], ["手册", "注意事项"], ["手册", "注意事项"]]);
    for (const passage of passages) {
      expect(knowledgePassageSchema.safeParse(passage).success).toBe(true);
      expect(text.slice(passage.location.start, passage.location.end)).toBe(passage.text);
      expect(passage.location.startLine).toBe(text.slice(0, passage.location.start).split("\n").length);
      expect(passage.location.endLine).toBe(text.slice(0, passage.location.end - 1).split("\n").length);
    }
  });

  it("keeps heading-like text inside fenced code out of the document outline", () => {
    const passages = parse("# Manual\n\n````md\n# Not a heading\n```\n\nexample\n````\n\nAfter");
    expect(passages).toHaveLength(3);
    expect(passages[1].text).toContain("# Not a heading\n```\n\nexample");
    expect(passages[2].headingPath).toEqual(["Manual"]);
  });

  it("treats hash prefixes as content for plain text and emits no whitespace-only passages", () => {
    expect(parse("# literal\n\nparagraph", { format: "text" }).every(p => p.headingPath.length === 0)).toBe(true);
    expect(parse(" \r\n\t\n")).toEqual([]);
  });

  it("splits long content without losing source characters or breaking surrogate pairs", () => {
    const text = "AB😀中😀CD";
    const passages = parse(text, { maxPassageLength: 3 });
    expect(passages.map(p => p.text).join("")).toBe(text);
    for (const passage of passages) {
      expect(passage.text.length).toBeLessThanOrEqual(3);
      expect(passage.text).not.toMatch(/^[\uDC00-\uDFFF]|[\uD800-\uDBFF]$/);
    }
  });

  it("replays identically but gives a new parse revision distinct immutable identities", () => {
    const first = parse("# One\n\nContent");
    expect(parse("# One\n\nContent")).toEqual(first);
    const revised = parse("# One\n\nContent", { parseRevision: 2 });
    expect(revised[1].id).not.toBe(first[1].id);
    expect(revised[1].contentHash).toBe(first[1].contentHash);
  });

  it("rejects changed file bytes and malformed UTF-8 before producing passages", () => {
    const version: KnowledgeVersion = { id: "v1", documentId: "doc1", spaceId: "space1", domainId: "domain1",
      fileHash: knowledgeHash("original"), mediaRef: "media1", versionNo: 1 };
    expect(() => parseKnowledgeText({ bytes: new TextEncoder().encode("changed"), version, format: "text", parseRevision: 1 }))
      .toThrow("KNOWLEDGE_FILE_HASH_MISMATCH");
    const bytes = new Uint8Array([0xff]);
    expect(() => parseKnowledgeText({ bytes, version: { ...version, fileHash: knowledgeHash(bytes) }, format: "text", parseRevision: 1 }))
      .toThrow();
  });
});

describe("knowledge mention validation", () => {
  it("accepts only grounded spans and same-domain candidates supplied by the fact owner", () => {
    const passage = parse("Pump A requires inspection.")[0];
    const target = { domainId: "domain1", className: "Pump", objectId: "pump-a" };
    const valid = { passageId: passage.id, target, start: 0, end: 6, quote: "Pump A", confidence: 0.99 };
    const crossDomain = { ...target, domainId: "domain2" };
    const result = validateKnowledgeMentions(passage, [target, crossDomain], [valid, valid,
      { ...valid, quote: "Pump B" }, { ...valid, target: crossDomain },
      { ...valid, target: { ...target, objectId: "invented" } }, { ...valid, passageId: "other" },
      { ...valid, confidence: 2 }, { ...valid, end: 600 },
    ]);
    expect(result.accepted).toEqual([valid]);
    expect(result.rejected).toBe(7);
  });
});
