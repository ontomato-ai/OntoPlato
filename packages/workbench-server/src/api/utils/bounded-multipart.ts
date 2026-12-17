import multer from "multer";

export function boundedMultipartSelection(field: string, maxBytes: number, maxFiles: number, fields: number) {
  // Bound the entire multipart selection while it is being read, before resolving the owner's lower limit.
  const selectionBytes = new WeakMap<Parameters<multer.StorageEngine["_handleFile"]>[0], number>();
  const memoryUpload = multer.memoryStorage();
  const selectionStorage: multer.StorageEngine = {
    _handleFile(req, file, callback) {
      file.stream.on("data", (chunk: Buffer) => {
        const size = (selectionBytes.get(req) ?? 0) + chunk.length;
        selectionBytes.set(req, size);
        if (size > maxBytes) file.stream.destroy(new multer.MulterError("LIMIT_FILE_SIZE", file.fieldname));
      });
      memoryUpload._handleFile(req, file, callback);
    },
    _removeFile(req, file, callback) { memoryUpload._removeFile(req, file, callback); },
  };
  return multer({
    storage: selectionStorage, defParamCharset: "utf8",
    limits: { fileSize: maxBytes, files: maxFiles, fields },
  }).array(field, maxFiles);
}
