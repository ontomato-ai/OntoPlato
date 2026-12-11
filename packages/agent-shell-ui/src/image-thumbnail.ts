/** Shared logical side length (px) for image attachment thumbnails in both the composer and sent messages. */
export const ATTACHMENT_THUMBNAIL_SIZE = 96;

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
