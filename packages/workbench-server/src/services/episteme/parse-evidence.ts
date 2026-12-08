import { parseKnowledgeDocument } from "./document-parser";
import { knowledgeHash, parseKnowledgeText } from "./passages";
import { HttpError } from "../../utils/errors";

export async function parseEvidence(bytes: Uint8Array, filename: string, version: {
  id: string; documentId: string; spaceId: string; domainId: string; fileHash: string; parseRevision: number;
}) {
  const parsed = await parseKnowledgeDocument(bytes, filename);
  const blocks = /\.(txt|md|markdown)$/i.test(filename) ? parseKnowledgeText({ bytes,
    version: { id: version.id, documentId: version.documentId, spaceId: version.spaceId, domainId: version.domainId,
      fileHash: version.fileHash, mediaRef: version.id, versionNo: 1 },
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
  const passages = evidence.filter(block => block.text.trim()).map((block, ordinal) => ({
    id: `passage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
    text: block.text, heading_path: block.headingPath,
    kind: "kind" in block ? block.kind : "text",
    ...("image" in block && block.image ? { image: block.image } : {}),
    ...("structure" in block && block.structure ? { structure: block.structure } : {}),
    location: "kind" in block && block.kind !== "text" ? { ...block.location, blockKind: block.kind } : block.location,
    lineage_id: `lineage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
  }));
  if (!passages.length) throw new HttpError(422, "No readable text was found in the document", "PARSER_EMPTY_DOCUMENT");
  return { parser_version: parsed.parser, passages };
}
