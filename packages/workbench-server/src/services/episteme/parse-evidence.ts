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
  }).map(passage => ({ text: passage.text, headingPath: passage.headingPath, location: passage.location })) : parsed.blocks;
  const passages = blocks.filter(block => block.text.trim()).map((block, ordinal) => ({
    id: `passage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
    text: block.text, heading_path: block.headingPath,
    location: "kind" in block && block.kind !== "text" ? { ...block.location, blockKind: block.kind } : block.location,
    lineage_id: `lineage_${knowledgeHash(JSON.stringify([version.id, version.parseRevision, ordinal]))}`,
  }));
  if (!passages.length) throw new HttpError(422, "No readable text was found in the document", "PARSER_EMPTY_DOCUMENT");
  return { parser_version: parsed.parser, passages };
}
