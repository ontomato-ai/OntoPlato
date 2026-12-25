import { parseKnowledgeDocument } from "./document-parser";
import { knowledgeHash, parseKnowledgeText } from "./passages";
import { knowledgeChunkingSchema, knowledgeMediaFormat, type KnowledgeChunking } from "@ontomato/contracts/episteme";
import { ingestionQuality } from "./ingestion-quality";
import { chunkEnd } from "./chunk-boundaries";
import { epistemeError } from "./errors";
import { mergeOcrBlocks } from "./ocr-blocks";
import { parseKnowledgeMedia, type MediaParseContext } from "./media-parser";

export async function parseEvidence(bytes: Uint8Array, filename: string, version: {
  id: string; documentId: string; spaceId: string; domainId: string; fileHash: string; parseRevision: number; chunking?: KnowledgeChunking;
}, locale?: string, media?: Omit<MediaParseContext, "domainId">) {
  if (knowledgeHash(bytes) !== version.fileHash) throw new Error("KNOWLEDGE_FILE_HASH_MISMATCH");
  const chunking = knowledgeChunkingSchema.parse(version.chunking ?? {});
  const isMedia = knowledgeMediaFormat(filename);
  if (isMedia && !media) throw epistemeError(422, "PARSER_MEDIA_PREVIEW_UNAVAILABLE", locale);
  const parsed = isMedia ? await parseKnowledgeMedia(bytes, filename, { ...media!, domainId: version.domainId }, locale)
    : await parseKnowledgeDocument(bytes, filename, locale, { domainId: version.domainId, versionId: version.id, fileHash: version.fileHash });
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
  }) : mergeOcrBlocks(parsed.blocks, chunking.maxLength);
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
  const chunked = evidence.flatMap<(ChunkedBlock & { sourceBlock: number })>((block, sourceBlock) => {
    if (("kind" in block && block.kind && block.kind !== "text") || block.text.length <= chunking.maxLength) return [{ ...block, sourceBlock }];
    const pieces: (ChunkedBlock & { sourceBlock: number })[] = [];
    let start = 0;
    while (start < block.text.length) {
      const end = chunkEnd(block.text, start, chunking.maxLength, chunking.overlap);
      const location: ChunkedLocation = block.location.kind === "text" && "start" in block.location && "startLine" in block.location
        ? { ...block.location, chunkStart: start, chunkEnd: end,
          start: Number(block.location.start) + start, end: Number(block.location.start) + end,
          startLine: Number(block.location.startLine) + (block.text.slice(0, start).match(/\n/g)?.length ?? 0),
          endLine: Number(block.location.startLine) + (block.text.slice(0, end - 1).match(/\n/g)?.length ?? 0) }
        : { ...block.location, chunkStart: start, chunkEnd: end };
      pieces.push({ ...block, sourceBlock, text: block.text.slice(start, end), location });
      if (end === block.text.length) break;
      start = end - chunking.overlap;
      if (/[\uDC00-\uDFFF]/.test(block.text[start]) && /[\uD800-\uDBFF]/.test(block.text[start - 1])) start--;
    }
    return pieces;
  });
  const passages = chunked.filter(block => block.text.trim()).map((block, ordinal) => ({
    id: `passage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
    sourceBlock: block.sourceBlock, text: block.text, heading_path: block.headingPath,
    kind: "kind" in block ? block.kind : "text",
    ...("image" in block && block.image ? { image: block.image } : {}),
    ...("structure" in block && block.structure ? { structure: block.structure } : {}),
    location: "kind" in block && block.kind !== "text" ? { ...block.location, blockKind: block.kind } : block.location,
    lineage_id: `lineage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
  }));
  if (chunking.corrections.some(item => item.ordinal >= passages.length)) throw new Error("KNOWLEDGE_CORRECTION_OUT_OF_RANGE");
  const corrections = new Map(chunking.corrections.map(item => [item.ordinal, item]));
  const pageEdges = new Map<number, { first: number; last: number }>();
  for (const [index, passage] of passages.entries()) {
    if (passage.kind !== "text" || !("page" in passage.location) || !passage.location.page) continue;
    const page = passage.location.page;
    const edge = pageEdges.get(page);
    pageEdges.set(page, { first: edge?.first ?? index, last: index });
  }
  const edgeKeys = new Map<number, string>(), edgeCounts = new Map<string, number>();
  for (const edge of pageEdges.values()) {
    for (const [role, ordinal] of Object.entries(edge)) {
      const key = role + ":" + passages[ordinal].text.trim();
      edgeKeys.set(ordinal, key);
      edgeCounts.set(key, (edgeCounts.get(key) ?? 0) + 1);
    }
  }
  type StoredPassage = Omit<(typeof passages)[number], "sourceBlock"> & { parent_id: string; retrieval_text: string; retrieval_enabled: string };
  const childrenByBlock = new Map<number, StoredPassage[]>();
  const corrected = passages.map(({ sourceBlock, ...passage }, ordinal) => {
    const correction = corrections.get(ordinal);
    let retrievalText = correction?.text ?? passage.text;
    if (chunking.cleanWhitespace) retrievalText = retrievalText.replace(/[ \t]+/g, " ").replace(/\n{3,}/g, "\n\n");
    const repeated = chunking.removeRepeatedHeaders && passage.text.length < 120
      && (edgeCounts.get(edgeKeys.get(ordinal) ?? "") ?? 0) >= 3;
    if ("ocr" in passage.location && passage.location.ocr) {
      const title = filename.replace(/\.[^.]+$/, "");
      retrievalText = `${title}\n${retrievalText}`;
    }
    const pendingVisual = isMedia && passage.kind === "image" && passage.text === "[Image]" && !correction?.text;
    const row = { ...passage, parent_id: "", retrieval_text: pendingVisual ? "" : retrievalText,
      retrieval_enabled: correction?.exclude || repeated ? "false" : "true" };
    if (chunking.strategy === "parent-child" && row.kind === "text") {
      const children = childrenByBlock.get(sourceBlock) ?? [];
      children.push(row);
      childrenByBlock.set(sourceBlock, children);
    }
    return row;
  });
  const quality = ingestionQuality(corrected, parsed.pageCount ?? null);
  if (chunking.strategy === "parent-child") {
    for (const [sourceBlock, children] of childrenByBlock) {
      const block = evidence[sourceBlock];
      if (children.length < 2 || block.text.length > 16000 || children.some(row => row.retrieval_enabled === "false" || row.retrieval_text !== row.text)) continue;
      const parentId = `passage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, "parent", corrected.length]))}`;
      for (const child of children) child.parent_id = parentId;
      corrected.push({ ...children[0], id: parentId, text: block.text, retrieval_text: block.text,
        kind: "parent", location: block.location, parent_id: "", retrieval_enabled: "false" });
    }
  }
  if (!passages.length) throw epistemeError(422, "PARSER_EMPTY_DOCUMENT", locale);
  return { parser_version: parsed.parser, passages: corrected, quality };
}
