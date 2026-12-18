import { createHash } from "node:crypto";
import type { IncomingMessage } from "node:http";
import { Readable } from "node:stream";
import { describe, expect, it } from "vitest";
import { codeExecutionRequestSchema } from "@ontomato/contracts/agent-runtime-code";
import { parseMultipartStream } from "../multipart";

function baseRequest() {
  return {
    language: "python" as const,
    locale: "en",
    files: [{ path: "main.py", content: "print('ok')" }],
    entry: "main.py",
    arguments: [],
    outputPaths: [],
    environment: { values: {}, secrets: {} },
    libraries: [],
    limits: {},
  };
}

describe("code execution upload contract and streaming multipart parser", () => {
  it("rejects retired base64 encoding field on code files", () => {
    const legacy = {
      ...baseRequest(),
      files: [
        { path: "main.py", content: "print('ok')" },
        { path: "_uploads/doc/sample.pdf", content: Buffer.from("abc").toString("base64"), encoding: "base64" },
      ],
    };
    expect(codeExecutionRequestSchema.safeParse(legacy).success).toBe(false);
  });

  it("validates uploadedFiles paths under _uploads/ and rejects duplicates or collisions with text files", () => {
    const valid = {
      ...baseRequest(),
      uploadedFiles: [{ path: "_uploads/doc/sample.bin", size: 500 * 1024 * 1024 }],
    };
    expect(codeExecutionRequestSchema.safeParse(valid).success).toBe(true);

    const outsideUploads = {
      ...baseRequest(),
      uploadedFiles: [{ path: "data/sample.bin", size: 12 }],
    };
    expect(codeExecutionRequestSchema.safeParse(outsideUploads).success).toBe(false);

    const duplicate = {
      ...baseRequest(),
      uploadedFiles: [
        { path: "_uploads/doc/a.bin", size: 10 },
        { path: "_uploads/doc/a.bin", size: 20 },
      ],
    };
    expect(codeExecutionRequestSchema.safeParse(duplicate).success).toBe(false);
  });

  it("streams multipart parts accurately even when boundaries are split across tiny chunks", async () => {
    const boundary = "TestBoundary7MA4YWxkTrZu0gW";
    const binaryPayload = Buffer.alloc(128 * 1024 + 37);
    for (let i = 0; i < binaryPayload.length; i++) binaryPayload[i] = (i * 31 + 7) & 0xff;
    const expectedSha = createHash("sha256").update(binaryPayload).digest("hex");

    const metadata = JSON.stringify({ hello: "world" });
    const raw = Buffer.concat([
      Buffer.from(
        `--${boundary}\r\nContent-Disposition: form-data; name="metadata"\r\nContent-Type: application/json\r\n\r\n${metadata}\r\n`
        + `--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="_uploads/doc/blob.bin"; filename*=UTF-8''_uploads%2Fdoc%2Fblob.bin\r\nContent-Type: application/octet-stream\r\n\r\n`,
        "utf8",
      ),
      binaryPayload,
      Buffer.from(`\r\n--${boundary}--\r\n`, "utf8"),
    ]);

    // Slice into tiny 13-byte chunks so every delimiter is split across chunk boundaries.
    const chunks: Buffer[] = [];
    for (let offset = 0; offset < raw.length; offset += 13) {
      chunks.push(raw.subarray(offset, Math.min(offset + 13, raw.length)));
    }
    const stream = Readable.from(chunks) as unknown as IncomingMessage;

    let receivedMeta = "";
    let receivedFilename: string | undefined;
    let receivedBytes = 0;
    const hash = createHash("sha256");

    await parseMultipartStream(stream, `multipart/form-data; boundary=${boundary}`, (meta) => {
      if (meta.name === "metadata") {
        const parts: Buffer[] = [];
        return {
          write(c) { parts.push(Buffer.from(c)); },
          end() { receivedMeta = Buffer.concat(parts).toString("utf8"); },
        };
      }
      receivedFilename = meta.filename;
      return {
        write(c) {
          receivedBytes += c.length;
          hash.update(c);
        },
        end() {},
      };
    });

    expect(receivedMeta).toBe(metadata);
    expect(receivedFilename).toBe("_uploads/doc/blob.bin");
    expect(receivedBytes).toBe(binaryPayload.length);
    expect(hash.digest("hex")).toBe(expectedSha);
  });

  it("rejects truncated multipart stream missing closing boundary", async () => {
    const boundary = "TruncatedBoundary";
    const truncated = Buffer.from(
      `--${boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n{"a":1}`,
      "utf8",
    );
    const stream = Readable.from([truncated]) as unknown as IncomingMessage;
    await expect(
      parseMultipartStream(stream, `multipart/form-data; boundary=${boundary}`, () => ({
        write() {},
        end() {},
      })),
    ).rejects.toThrow(/closing boundary/i);
  });
});
