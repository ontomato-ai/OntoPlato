import { parseKnowledgeDocument } from "./document-parser";
import { knowledgeHash, parseKnowledgeText } from "./passages";
import { knowledgeChunkingSchema, type KnowledgeChunking } from "@ontomato/contracts/episteme";
import { epistemeError } from "./errors";

export async function parseEvidence(bytes: Uint8Array, filename: string, version: {
  id: string; documentId: string; spaceId: string; domainId: string; fileHash: string; parseRevision: number; chunking?: KnowledgeChunking;
}, locale?: string) {
  const chunking = knowledgeChunkingSchema.parse(version.chunking ?? {});
  const parsed = await parseKnowledgeDocument(bytes, filename, locale);
  const blocks = /\.(txt|md|markdown)$/i.test(filename) ? parseKnowledgeText({ bytes,
    version: { id: version.id, documentId: version.documentId, spaceId: version.spaceId, domainId: version.domainId,
      fileHash: version.fileHash, mediaRef: version.id, versionNo: 1 },
    preserveBlocks: true,
    format: /\.txt$/i.test(filename) ? "text" : "markdown", parseRevision: version.parseRevision,
  }).map(passage => {
    const lines = passage.text.split("\n");
    const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map(cell => cell.trim().replace(/\\\|/g, "|"));
    const table = lines.length > 1 && cells(lines[1]).every(cell => /^:?-{3,}:?$/.test(cell)) && lines[1].includes("|");
    return { text: passage.text, headingPath: passage.headingPath, location: passage.location,
      ...(table ? { kind: "table" as const, structure: { headers: cells(lines[0]), rows: lines.slice(2).map(cells),
        rowLocations: lines.filter((_, index) => index !== 1).map((_, index) => ({ ...passage.location, startLine: passage.location.startLine + (index ? index + 1 : 0) })) } } : {}),
    };
  }) : parsed.blocks;
  const evidence = blocks.flatMap(block => {
    if (!("structure" in block) || !block.structure || !("kind" in block) || block.kind !== "table") return [block];
    const { headers, rows, rowLocations } = block.structure;
    return [block, ...rows.flatMap((row, index) => row.some(cell => cell.trim()) ? [{
      text: row.map((cell, column) => headers[column] ? `${headers[column]}: ${cell}` : cell).join(" · "),
      headingPath: block.headingPath, kind: "table_row",
      location: { ...block.location, ...(rowLocations[index + 1] ?? {}), tableRow: index + 1 },
    }] : [])];
  });
  type EvidenceBlock = (typeof evidence)[number];
  type ChunkedLocation = EvidenceBlock["location"] & { chunkStart?: number; chunkEnd?: number };
  type ChunkedBlock<T = EvidenceBlock> = T extends EvidenceBlock ? Omit<T, "location"> & { location: ChunkedLocation } : never;
  const chunked = evidence.flatMap<ChunkedBlock>(block => {
    if (("kind" in block && block.kind && block.kind !== "text") || block.text.length <= chunking.maxLength) return [block];
    const pieces: ChunkedBlock[] = [];
    let start = 0;
    while (start < block.text.length) {
      let end = Math.min(start + chunking.maxLength, block.text.length);
      if (end < block.text.length && /[\uD800-\uDBFF]/.test(block.text[end - 1]) && /[\uDC00-\uDFFF]/.test(block.text[end])) end--;
      const location: ChunkedLocation = block.location.kind === "text" && "start" in block.location && "startLine" in block.location
        ? { ...block.location, chunkStart: start, chunkEnd: end,
          start: Number(block.location.start) + start, end: Number(block.location.start) + end,
          startLine: Number(block.location.startLine) + (block.text.slice(0, start).match(/\n/g)?.length ?? 0),
          endLine: Number(block.location.startLine) + (block.text.slice(0, end - 1).match(/\n/g)?.length ?? 0) }
        : { ...block.location, chunkStart: start, chunkEnd: end };
      pieces.push({ ...block, text: block.text.slice(start, end), location });
      if (end === block.text.length) break;
      start = end - chunking.overlap;
      if (/[\uDC00-\uDFFF]/.test(block.text[start]) && /[\uD800-\uDBFF]/.test(block.text[start - 1])) start--;
    }
    return pieces;
  });
  const passages = chunked.filter(block => block.text.trim()).map((block, ordinal) => ({
    id: `passage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
    text: block.text, heading_path: block.headingPath,
    kind: "kind" in block ? block.kind : "text",
    ...("image" in block && block.image ? { image: block.image } : {}),
    ...("structure" in block && block.structure ? { structure: block.structure } : {}),
    location: "kind" in block && block.kind !== "text" ? { ...block.location, blockKind: block.kind } : block.location,
    lineage_id: `lineage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
  }));
  if (!passages.length) throw epistemeError(422, "PARSER_EMPTY_DOCUMENT", locale);
  return { parser_version: parsed.parser, passages };
}
