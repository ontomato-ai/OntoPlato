import type { DocumentParseResult } from "./document-parser";

type Block = DocumentParseResult["blocks"][number];
type OcrBlock = Block & { location: Extract<Block["location"], { ocr: boolean }> };
const isOcr = (block: Block): block is OcrBlock => block.kind === "text" && "ocr" in block.location && block.location.ocr;

/** Sparse OCR emits disconnected labels and values. Reconstruct rows before chunking a page. */
export function mergeOcrBlocks(blocks: Block[], maxLength: number): Block[] {
  const result: Block[] = [];
  let pending: OcrBlock[] = [];
  function flush() {
    const rows: OcrBlock[][] = [];
    for (const block of pending.sort((a, b) => a.location.bbox[1] - b.location.bbox[1] || a.location.bbox[0] - b.location.bbox[0])) {
      const bounds = block.location.bbox;
      const row = rows.find(items => items.every(item => {
        const other = item.location.bbox;
        const overlap = Math.min(bounds[3], other[3]) - Math.max(bounds[1], other[1]);
        return overlap >= Math.min(bounds[3] - bounds[1], other[3] - other[1]) * 0.5;
      }));
      if (row) row.push(block); else rows.push([block]);
    }
    function combine(items: OcrBlock[], separator: string): OcrBlock {
      const boxes = items.map(item => item.location.bbox);
      const confidence = items.map(item => item.location.ocrConfidence).filter((value): value is number => value !== undefined);
      return { ...items[0], text: items.map(item => item.text).join(separator), location: {
        ...items[0].location,
        bbox: [Math.min(...boxes.map(b => b[0])), Math.min(...boxes.map(b => b[1])), Math.max(...boxes.map(b => b[2])), Math.max(...boxes.map(b => b[3]))],
        ...(confidence.length ? { ocrConfidence: Math.min(...confidence) } : {}),
      } };
    }
    let paragraph: OcrBlock[] = [];
    for (const row of rows) {
      const combined = combine(row.sort((a, b) => a.location.bbox[0] - b.location.bbox[0]), " ");
      if (paragraph.length && paragraph.reduce((length, item) => length + item.text.length + 1, 0) + combined.text.length > maxLength) {
        result.push(combine(paragraph, "\n")); paragraph = [];
      }
      paragraph.push(combined);
    }
    if (paragraph.length) result.push(combine(paragraph, "\n"));
    pending = [];
  }
  for (const block of blocks) {
    if (!isOcr(block)) { flush(); result.push(block); continue; }
    const previous = pending[0];
    if (previous && (previous.location.page !== block.location.page || previous.location.kind !== block.location.kind
      || previous.location.unit !== block.location.unit)) flush();
    pending.push(block);
  }
  flush();
  return result;
}
