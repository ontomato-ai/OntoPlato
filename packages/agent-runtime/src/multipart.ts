import type { IncomingMessage } from "node:http";
import { RuntimeError } from "./errors";

export interface MultipartPartMeta {
  readonly name: string;
  readonly filename?: string;
  readonly contentType?: string;
}

export interface MultipartPartWriter {
  write(chunk: Buffer): Promise<void> | void;
  end(): Promise<void> | void;
}

const MAX_PREAMBLE_BYTES = 4 * 1024;
const MAX_HEADER_BYTES = 16 * 1024;

export function extractMultipartBoundary(contentType: string | undefined): string {
  if (!contentType) {
    throw new RuntimeError(400, "INVALID_MULTIPART", "Missing multipart Content-Type header");
  }
  const match = /;\s*boundary=(?:"([^"]+)"|([^\s;]+))/i.exec(contentType);
  const boundary = (match?.[1] ?? match?.[2] ?? "").trim();
  if (!boundary || boundary.length > 200 || /[\r\n]/.test(boundary)) {
    throw new RuntimeError(400, "INVALID_MULTIPART", "Invalid multipart boundary");
  }
  return boundary;
}

function unescapeQuoted(value: string): string {
  return value.replace(/\\(.)/g, "$1");
}

function parsePartHeaders(raw: string): MultipartPartMeta {
  let disposition: string | undefined;
  let contentType: string | undefined;
  for (const line of raw.split("\r\n")) {
    const colon = line.indexOf(":");
    if (colon <= 0) continue;
    const key = line.slice(0, colon).trim().toLowerCase();
    const value = line.slice(colon + 1).trim();
    if (key === "content-disposition") disposition = value;
    else if (key === "content-type") contentType = value;
  }
  if (!disposition || !/^form-data\b/i.test(disposition)) {
    throw new RuntimeError(400, "INVALID_MULTIPART", "Multipart part missing form-data Content-Disposition");
  }
  const nameMatch = /;\s*name=(?:"((?:\\.|[^"\\])*)"|([^\s;]+))/i.exec(disposition);
  const name = nameMatch?.[1] !== undefined ? unescapeQuoted(nameMatch[1]) : nameMatch?.[2];
  if (!name) {
    throw new RuntimeError(400, "INVALID_MULTIPART", "Multipart part missing field name");
  }
  let filename: string | undefined;
  const extMatch = /;\s*filename\*=UTF-8''([^\s;]+)/i.exec(disposition);
  if (extMatch?.[1]) {
    try {
      filename = decodeURIComponent(extMatch[1]);
    } catch {
      throw new RuntimeError(400, "INVALID_MULTIPART", "Invalid RFC 5987 filename encoding");
    }
  } else {
    const fnMatch = /;\s*filename=(?:"((?:\\.|[^"\\])*)"|([^\s;]+))/i.exec(disposition);
    if (fnMatch?.[1] !== undefined) filename = unescapeQuoted(fnMatch[1]);
    else if (fnMatch?.[2] !== undefined) filename = fnMatch[2];
  }
  return { name, ...(filename !== undefined && { filename }), ...(contentType !== undefined && { contentType }) };
}

/**
 * Bounded streaming RFC 7578 multipart/form-data parser with constant memory overhead.
 * Delivers each part sequentially in chunked slices directly to the caller's writer.
 */
export async function parseMultipartStream(
  req: IncomingMessage,
  contentType: string | undefined,
  onPart: (meta: MultipartPartMeta) => Promise<MultipartPartWriter> | MultipartPartWriter,
): Promise<void> {
  const boundary = extractMultipartBoundary(contentType);
  const firstDelimiter = Buffer.from(`--${boundary}`);
  const nextDelimiter = Buffer.from(`\r\n--${boundary}`);
  const headerEndMarker = Buffer.from("\r\n\r\n");

  let state: "preamble" | "after_boundary" | "headers" | "body" | "done" = "preamble";
  let buffer: Buffer = Buffer.alloc(0);
  let activeWriter: MultipartPartWriter | null = null;

  for await (const rawChunk of req) {
    if (state === "done") continue;
    const chunk = Buffer.isBuffer(rawChunk) ? rawChunk : Buffer.from(rawChunk as Uint8Array);
    if (chunk.length === 0) continue;
    buffer = buffer.length === 0 ? chunk : Buffer.concat([buffer, chunk]);

    let progressed = true;
    while (progressed && state !== "done") {
      progressed = false;

      if (state === "preamble") {
        const idx = buffer.indexOf(firstDelimiter);
        if (idx === -1) {
          if (buffer.length > MAX_PREAMBLE_BYTES + firstDelimiter.length) {
            throw new RuntimeError(400, "INVALID_MULTIPART", "Multipart preamble exceeds limit");
          }
          break;
        }
        buffer = buffer.subarray(idx + firstDelimiter.length);
        state = "after_boundary";
        progressed = true;
        continue;
      }

      if (state === "after_boundary") {
        if (buffer.length < 2) break;
        if (buffer[0] === 0x2d && buffer[1] === 0x2d) {
          // Closing "--"
          buffer = Buffer.alloc(0);
          state = "done";
          progressed = true;
          continue;
        }
        if (buffer[0] === 0x0d && buffer[1] === 0x0a) {
          buffer = buffer.subarray(2);
          state = "headers";
          progressed = true;
          continue;
        }
        throw new RuntimeError(400, "INVALID_MULTIPART", "Malformed multipart boundary suffix");
      }

      if (state === "headers") {
        const idx = buffer.indexOf(headerEndMarker);
        if (idx === -1) {
          if (buffer.length > MAX_HEADER_BYTES) {
            throw new RuntimeError(400, "INVALID_MULTIPART", "Multipart part headers exceed limit");
          }
          break;
        }
        const headerText = buffer.subarray(0, idx).toString("utf8");
        buffer = buffer.subarray(idx + headerEndMarker.length);
        const meta = parsePartHeaders(headerText);
        activeWriter = await onPart(meta);
        state = "body";
        progressed = true;
        continue;
      }

      if (state === "body") {
        const idx = buffer.indexOf(nextDelimiter);
        if (idx !== -1) {
          if (idx > 0) {
            await activeWriter!.write(buffer.subarray(0, idx));
          }
          await activeWriter!.end();
          activeWriter = null;
          buffer = buffer.subarray(idx + nextDelimiter.length);
          state = "after_boundary";
          progressed = true;
          continue;
        }
        const keep = nextDelimiter.length - 1;
        if (buffer.length > keep) {
          const flushEnd = buffer.length - keep;
          await activeWriter!.write(buffer.subarray(0, flushEnd));
          buffer = buffer.subarray(flushEnd);
        }
        break;
      }
    }
  }

  if (state !== "done") {
    throw new RuntimeError(400, "UPLOAD_ABORTED", "Multipart upload ended before closing boundary");
  }
}
