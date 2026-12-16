/** Prefer complete clauses while preserving source offsets and surrogate pairs. */
export function chunkEnd(text: string, start: number, maxLength: number, overlap: number) {
  let end = Math.min(start + maxLength, text.length);
  if (end === text.length) return end;
  const minimum = start + Math.max(overlap + 1, Math.floor(maxLength * 0.6));
  for (let offset = end; offset > minimum; offset--) {
    if (/[。！？!?\n]/.test(text[offset - 1]) || text[offset - 1] === "." && /\s/.test(text[offset] ?? "")) {
      end = offset;
      break;
    }
  }
  if (end < text.length && /[\uD800-\uDBFF]/.test(text[end - 1]) && /[\uDC00-\uDFFF]/.test(text[end])) end--;
  return end;
}
