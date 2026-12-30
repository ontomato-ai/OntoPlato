/** Shared logical side length (px) for image attachment thumbnails in both the composer and sent messages. */
export const ATTACHMENT_THUMBNAIL_SIZE = 96;

const ATTACHMENT_THUMBNAIL_CACHE_LIMIT = 8 * 1024 * 1024;
const attachmentThumbnails = new Map<string, Blob>();
let cachedAttachmentThumbnailBytes = 0;

function attachmentThumbnailKey(sessionId: string, path: string) {
  return `${sessionId}\u0000${path}`;
}

/** A sent message reuses the thumbnail made by its composer while that thumbnail remains in the bounded page cache. */
export function cacheAttachmentThumbnail(sessionId: string, path: string, thumbnail: Blob) {
  if (thumbnail.size > ATTACHMENT_THUMBNAIL_CACHE_LIMIT) return;

  const key = attachmentThumbnailKey(sessionId, path);
  const previous = attachmentThumbnails.get(key);
  if (previous) cachedAttachmentThumbnailBytes -= previous.size;
  attachmentThumbnails.delete(key);
  attachmentThumbnails.set(key, thumbnail);
  cachedAttachmentThumbnailBytes += thumbnail.size;

  while (cachedAttachmentThumbnailBytes > ATTACHMENT_THUMBNAIL_CACHE_LIMIT) {
    const oldest = attachmentThumbnails.entries().next().value as [string, Blob] | undefined;
    if (!oldest) break;
    attachmentThumbnails.delete(oldest[0]);
    cachedAttachmentThumbnailBytes -= oldest[1].size;
  }
}

/** Returns and refreshes a recently used sent-image thumbnail. */
export function getAttachmentThumbnail(sessionId: string, path: string) {
  const key = attachmentThumbnailKey(sessionId, path);
  const thumbnail = attachmentThumbnails.get(key);
  if (thumbnail) {
    attachmentThumbnails.delete(key);
    attachmentThumbnails.set(key, thumbnail);
  }
  return thumbnail;
}

/**
 * A square cover thumbnail of an image, rendered with enough backing pixels for the screen's pixel ratio. Drawing it
 * once keeps the small card sharp without sending or keeping a second copy of the source image.
 */
export async function renderImageThumbnail(
  source: Blob,
  size = ATTACHMENT_THUMBNAIL_SIZE,
  pixelRatio = window.devicePixelRatio || 1,
): Promise<Blob> {
  const bitmap = await createImageBitmap(source);
  try {
    const side = Math.max(1, Math.round(size * pixelRatio));
    const canvas = document.createElement("canvas");
    canvas.width = side;
    canvas.height = side;
    const context = canvas.getContext("2d")!;
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    const scale = Math.max(side / bitmap.width, side / bitmap.height);
    const width = bitmap.width * scale;
    const height = bitmap.height * scale;
    context.drawImage(bitmap, (side - width) / 2, (side - height) / 2, width, height);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob((value) => (value ? resolve(value) : reject(new Error("Could not encode the image thumbnail"))), "image/png"));
  } finally {
    bitmap.close();
  }
}
