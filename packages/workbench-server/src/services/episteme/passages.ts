import { createHash } from "node:crypto";
import {
  knowledgeVersionSchema,
  type KnowledgePassage,
  type KnowledgeVersion,
} from "@ontomato/contracts/episteme";

export function knowledgeHash(value: string | Uint8Array): string {
  return createHash("sha256").update(value).digest("hex");
}

export interface TextParseInput {
  version: KnowledgeVersion;
  bytes: Uint8Array;
  format: "markdown" | "text";
  parseRevision: number;
  maxPassageLength?: number;
}

/** Parse without normalizing source text, so every stored location opens the exact source slice. */
export function parseKnowledgeText(input: TextParseInput): KnowledgePassage[] {
  const version = knowledgeVersionSchema.parse(input.version);
  if (knowledgeHash(input.bytes) !== version.fileHash) throw new Error("KNOWLEDGE_FILE_HASH_MISMATCH");
  if (input.format !== "markdown" && input.format !== "text") throw new Error("KNOWLEDGE_FORMAT_UNSUPPORTED");
  const maxLength = input.maxPassageLength ?? 1600;
  if (!Number.isInteger(maxLength) || maxLength < 2 || maxLength > 16000
    || !Number.isSafeInteger(input.parseRevision) || input.parseRevision < 1) {
    throw new Error("KNOWLEDGE_PARSE_OPTIONS_INVALID");
  }
  const text = new TextDecoder("utf-8", { fatal: true }).decode(input.bytes);
  const lines = Array.from(text.matchAll(/[^\n]*(?:\n|$)/g)).filter(line => line[0].length > 0);
  const lineStarts = lines.map(line => line.index!);
  const lineAt = (offset: number) => {
    let low = 0;
    let high = lineStarts.length;
    while (low < high) {
      const middle = (low + high) >>> 1;
      if (lineStarts[middle] <= offset) low = middle + 1;
      else high = middle;
    }
    return low;
  };
  const passages: KnowledgePassage[] = [];
  const headings: string[] = [];
  let blockStart: number | undefined;
  let blockEnd = 0;
  let fence: { char: string; length: number } | undefined;

  function append(start: number, end: number) {
    while (start < end && /\s/.test(text[start])) start++;
    while (end > start && /\s/.test(text[end - 1])) end--;
    while (start < end) {
      let next = Math.min(start + maxLength, end);
      // Do not split a surrogate pair (for example an emoji) across two passages.
      if (next < end && /[\uD800-\uDBFF]/.test(text[next - 1]) && /[\uDC00-\uDFFF]/.test(text[next])) next--;
      const content = text.slice(start, next);
      const ordinal = passages.length;
      const identity = knowledgeHash(JSON.stringify([
        version.domainId, version.id, input.parseRevision, input.format, maxLength, ordinal, knowledgeHash(content),
      ]));
      passages.push({
        id: `passage_${identity}`,
        domainId: version.domainId,
        spaceId: version.spaceId,
        documentId: version.documentId,
        versionId: version.id,
        parseRevision: input.parseRevision,
        ordinal,
        lineageId: `lineage_${identity}`,
        contentHash: knowledgeHash(content),
        text: content,
        headingPath: [...headings],
        location: { kind: "text", start, end: next, startLine: lineAt(start), endLine: lineAt(next - 1) },
      });
      start = next;
    }
  }
  function flush() {
    if (blockStart !== undefined) append(blockStart, blockEnd);
    blockStart = undefined;
  }
  for (const line of lines) {
    const start = line.index!;
    const content = line[0].replace(/\r?\n$/, "");
    const delimiter = input.format === "markdown" ? /^ {0,3}(`{3,}|~{3,})(.*)$/.exec(content) : null;
    if (fence) {
      blockEnd = start + line[0].length;
      if (delimiter && delimiter[1][0] === fence.char && delimiter[1].length >= fence.length && !delimiter[2].trim()) {
        fence = undefined;
        flush();
      }
      continue;
    }
    if (delimiter) {
      flush();
      fence = { char: delimiter[1][0], length: delimiter[1].length };
      blockStart = start;
      blockEnd = start + line[0].length;
      continue;
    }
    const heading = input.format === "markdown" ? /^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$/.exec(content) : null;
    if (heading) {
      flush();
      headings.length = heading[1].length - 1;
      // Sparse heading levels are retained as empty ancestors.
      for (let i = 0; i < headings.length; i++) headings[i] ??= "";
      headings.push(heading[2]);
      append(start, start + content.length);
    } else if (!content.trim()) {
      flush();
    } else {
      blockStart ??= start;
      blockEnd = start + line[0].length;
    }
  }
  flush();
  return passages;
}
