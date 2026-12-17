import { execFile } from "node:child_process";
import { mkdtemp, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { z } from "zod";
import { KNOWLEDGE_FILE_MAX_BYTES } from "@ontomato/contracts/episteme";
import { HttpError } from "../../utils/errors";
import { epistemeError } from "./errors";
import { createLogger } from "../../logging/logger";

const execute = promisify(execFile);
const logger = createLogger("knowledge-document-parser");
const parser = fileURLToPath(new URL("../../../resources/episteme/parser.py", import.meta.url));
export const documentParseResultSchema = z.object({
  parser: z.string(),
  pageCount: z.number().int().nonnegative().nullable(),
  blocks: z.array(z.object({
    text: z.string(),
    kind: z.enum(["text", "table", "image"]),
    image: z.object({ mime: z.enum(["image/png", "image/jpeg", "image/webp"]), bytes: z.string().max(2_097_152) }).optional(),
    headingPath: z.array(z.string()),
    structure: z.object({ headers: z.array(z.string()), rows: z.array(z.array(z.string())), rowLocations: z.array(z.record(z.unknown())) }).optional(),
    location: z.union([
      z.object({ kind: z.enum(["pdf", "image"]), page: z.number().int().positive(),
        bbox: z.array(z.number()).length(4), unit: z.enum(["point", "pixel"]), ocr: z.boolean(), ocrConfidence: z.number().optional() }),
      z.object({ kind: z.literal("source"), path: z.string(), page: z.number().int().positive().optional(),
        bbox: z.array(z.number()).length(4).optional(), unit: z.enum(["point", "pixel"]).optional() }),
    ]),
  })).max(100000),
});
export type DocumentParseResult = z.infer<typeof documentParseResultSchema>;

/** Files stay in a server-owned temporary directory; no user path or shell command is executed. */
export async function parseKnowledgeDocument(bytes: Uint8Array, filename: string, locale?: string): Promise<DocumentParseResult> {
  if (bytes.byteLength > KNOWLEDGE_FILE_MAX_BYTES) throw epistemeError(413, "PARSER_FILE_LIMIT", locale);
  if (!/\.(pdf|docx?|pptx?|xlsx?|md|markdown|html?|txt|png|jpe?g|tiff?|bmp|webp)$/i.test(filename)) {
    throw epistemeError(415, "PARSER_FORMAT_UNSUPPORTED", locale);
  }
  const directory = await mkdtemp(join(tmpdir(), "episteme-upload-"));
  try {
    const path = join(directory, "source" + filename.slice(filename.lastIndexOf(".")).toLowerCase());
    await writeFile(path, bytes, { mode: 0o600 });
    const { stdout } = await execute(process.env.EPISTEME_PYTHON ?? "python3", [parser, path, "--name", filename], {
      timeout: 600000, maxBuffer: 32 * 1024 * 1024,
    });
    return documentParseResultSchema.parse(JSON.parse(stdout));
  } catch (error) {
    if (error instanceof HttpError) throw error;
    let code: "PARSER_FAILED" | "PARSER_DEPENDENCY_MISSING" | "PARSER_TIMEOUT" =
      error && typeof error === "object" && "killed" in error && error.killed ? "PARSER_TIMEOUT" : "PARSER_FAILED";
    if (error && typeof error === "object" && "stdout" in error && typeof error.stdout === "string") {
      try {
        const output = JSON.parse(error.stdout) as { error?: string };
        if (output.error?.startsWith("PARSER_DEPENDENCY_MISSING")) code = "PARSER_DEPENDENCY_MISSING";
        if (output.error?.startsWith("PARSER_TIMEOUT")) code = "PARSER_TIMEOUT";
      } catch { /* Subprocess output is never returned as document content. */ }
    }
    logger.warn(`Document parser failed code=${code} bytes=${bytes.byteLength}`);
    // Environment failures must not be reported as corrupt document content.
    throw epistemeError(code === "PARSER_DEPENDENCY_MISSING" ? 503 : 422, code, locale);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
}

/** The source has already passed full-file authorization in the kernel. */
export async function previewKnowledgePage(bytes: Uint8Array, filename: string, page: number) {
  const extension = filename.slice(filename.lastIndexOf(".")).toLowerCase();
  if (![".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"].includes(extension)) throw new HttpError(415, "This source uses structured text locations");
  const directory = await mkdtemp(join(tmpdir(), "episteme-preview-"));
  try {
    const source = join(directory, `source${extension}`), target = join(directory, "page.png");
    await writeFile(source, bytes, { mode: 0o600 });
    await execute(process.env.EPISTEME_PYTHON ?? "python3", [fileURLToPath(new URL("../../../resources/episteme/preview.py", import.meta.url)), source, target, String(page)], { timeout: 120000, maxBuffer: 1024 * 1024 });
    const { readFile } = await import("node:fs/promises");
    return { bytes: await readFile(target), mime: [".jpg", ".jpeg"].includes(extension) ? "image/jpeg" : extension === ".webp" ? "image/webp" : "image/png" };
  } finally { await rm(directory, { recursive: true, force: true }); }
}
