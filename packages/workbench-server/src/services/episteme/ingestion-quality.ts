export interface QualityPassage {
  text: string; kind?: string; location: Record<string, unknown>; ordinal?: number;
}
export interface QualityIssue {
  code: "EMPTY_PAGE" | "OCR_REVIEW" | "LOW_OCR_CONFIDENCE" | "GARBLED_TEXT" | "SHORT_PASSAGE" | "REPEATED_TEXT" | "TABLE_REVIEW";
  ordinal?: number; page?: number;
}

/** Quality findings never rewrite source evidence or declare OCR ground truth. */
export function ingestionQuality(passages: QualityPassage[], pageCount: number | null) {
  const issues: QualityIssue[] = [];
  const content = passages.filter(row => row.kind !== "parent");
  const frequency = new Map<string, number>();
  for (const row of content) frequency.set(row.text.trim(), (frequency.get(row.text.trim()) ?? 0) + 1);
  const pages = new Set(content.filter(row => row.text.trim() !== "[Image]").map(row => Number(row.location.page)).filter(Number.isFinite));
  for (let page = 1; page <= (pageCount ?? 0); page++) if (!pages.has(page)) issues.push({ code: "EMPTY_PAGE", page });
  for (const [ordinal, row] of passages.entries()) {
    if (row.kind === "parent") continue;
    const at = { ordinal, ...(row.location.page ? { page: Number(row.location.page) } : {}) };
    if (row.kind === "table" && row.location.kind === "pdf") issues.push({ code: "TABLE_REVIEW", ...at });
    if (row.location.ocr) issues.push({ code: "OCR_REVIEW", ...at });
    if (typeof row.location.ocrConfidence === "number" && row.location.ocrConfidence < 70) issues.push({ code: "LOW_OCR_CONFIDENCE", ...at });
    if ((row.text.match(/\uFFFD/g)?.length ?? 0) / Math.max(1, row.text.length) > 0.01) issues.push({ code: "GARBLED_TEXT", ...at });
    if (row.text.trim().length < 15 && row.kind !== "table_row") issues.push({ code: "SHORT_PASSAGE", ...at });
    if ((frequency.get(row.text.trim()) ?? 0) >= 3) issues.push({ code: "REPEATED_TEXT", ...at });
  }
  const characters = content.reduce((sum, row) => sum + row.text.length, 0);
  return { status: issues.length ? "review" : "ready", pageCount, coveredPages: pages.size,
    passages: content.length, characters, estimatedTokens: Math.ceil(characters / 2),
    issues: issues.slice(0, 2000), truncated: issues.length > 2000 };
}
