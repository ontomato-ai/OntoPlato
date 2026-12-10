/** The most of a plain-text file the preview decodes; the rest is left to the download. */
export const TEXT_PREVIEW_LIMIT_BYTES = 1_048_576;

/**
 * The text of a plain-text file's first `limit` bytes: UTF-8 when the bytes are valid UTF-8, otherwise GB18030, the
 * encoding Chinese text files saved as GBK use. A character cut by the limit is dropped rather than read as invalid.
 */
export function decodePlainText(bytes: Uint8Array, limit = TEXT_PREVIEW_LIMIT_BYTES) {
  const head = bytes.subarray(0, limit);
  const truncated = bytes.length > limit;
  try {
    return { text: new TextDecoder("utf-8", { fatal: true }).decode(head, { stream: truncated }), truncated };
  } catch {
    return { text: new TextDecoder("gb18030").decode(head, { stream: truncated }), truncated };
  }
}
