export const UPLOAD_BATCH_MAX_FILES = 4
export const UPLOAD_BATCH_MAX_BYTES = 32 * 1024 * 1024

/**
 * Split queued attachments into bounded multipart batches.
 *
 * The AI attachment endpoint performs persistence and workspace materialization
 * inside the request. Sending 60+ Excel files (hundreds of MB) as one multipart
 * request makes the whole request all-or-nothing and easily exceeds a gateway or
 * browser timeout. Size and count limits keep every request recoverable while
 * allowing an individual file larger than the byte budget to form its own batch.
 */
export function partitionUploadItems(
  items = [],
  {
    maxFiles = UPLOAD_BATCH_MAX_FILES,
    maxBytes = UPLOAD_BATCH_MAX_BYTES,
  } = {},
) {
  const fileLimit = Math.max(1, Number(maxFiles) || UPLOAD_BATCH_MAX_FILES)
  const byteLimit = Math.max(1, Number(maxBytes) || UPLOAD_BATCH_MAX_BYTES)
  const batches = []
  let current = []
  let currentBytes = 0

  for (const item of items || []) {
    const size = Math.max(0, Number(item?.file?.size || 0))
    const exceedsCount = current.length >= fileLimit
    const exceedsBytes = current.length > 0 && currentBytes + size > byteLimit
    if (exceedsCount || exceedsBytes) {
      batches.push(current)
      current = []
      currentBytes = 0
    }
    current.push(item)
    currentBytes += size
  }
  if (current.length) batches.push(current)
  return batches
}
