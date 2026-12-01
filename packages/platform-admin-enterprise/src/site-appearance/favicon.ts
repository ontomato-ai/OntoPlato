const MAX_FILE_SIZE = 1024 * 1024;
const MAX_DATA_URL_LENGTH = 100_000;
const ICON_SIZE = 128;

const BITMAP_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);
const IMAGE_ELEMENT_TYPES = new Set(["image/svg+xml", "image/x-icon", "image/vnd.microsoft.icon"]);

function fileKind(file: File): "bitmap" | "element" | null {
  if (BITMAP_TYPES.has(file.type)) return "bitmap";
  if (IMAGE_ELEMENT_TYPES.has(file.type) || (!file.type && /\.ico$/i.test(file.name))) return "element";
  return null;
}

function loadImageElement(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => {
      URL.revokeObjectURL(url);
      resolve(image);
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("superAdmin.faviconReadFailed"));
    };
    image.src = url;
  });
}

function renderPng(source: CanvasImageSource): string {
  const canvas = document.createElement("canvas");
  canvas.width = ICON_SIZE;
  canvas.height = ICON_SIZE;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("superAdmin.faviconReadFailed");
  context.drawImage(source, 0, 0, ICON_SIZE, ICON_SIZE);
  const dataUrl = canvas.toDataURL("image/png");
  if (dataUrl.length > MAX_DATA_URL_LENGTH) throw new Error("superAdmin.faviconInvalid");
  return dataUrl;
}

/** Converts a square PNG/JPEG/WebP/SVG/ICO file to the stored 128×128 PNG data URL. */
export async function convertFaviconFileToDataUrl(file: File): Promise<string> {
  const kind = fileKind(file);
  if (!kind || file.size > MAX_FILE_SIZE) throw new Error("superAdmin.faviconInvalid");
  if (kind === "bitmap" && typeof createImageBitmap === "function") {
    const bitmap = await createImageBitmap(file);
    try {
      if (bitmap.width <= 0 || bitmap.height <= 0 || bitmap.width !== bitmap.height)
        throw new Error("superAdmin.faviconInvalid");
      return renderPng(bitmap);
    } finally {
      bitmap.close();
    }
  }
  const image = await loadImageElement(file);
  const width = image.naturalWidth || image.width;
  const height = image.naturalHeight || image.height;
  if (width <= 0 || height <= 0 || width !== height) throw new Error("superAdmin.faviconInvalid");
  return renderPng(image);
}
