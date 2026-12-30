import { execFile } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { extname, join } from "node:path";
import { promisify } from "node:util";
import { z } from "zod";
import { knowledgeMediaFormat, KNOWLEDGE_FILE_MAX_BYTES } from "@ontomato/contracts/episteme";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";
import { parseKnowledgeDocument, type DocumentParseResult } from "./document-parser";
import { epistemeError } from "./errors";

const run = promisify(execFile);
const sourceDemuxers = { mp3: "mp3", wav: "wav", m4a: "mov", mp4: "mov", webm: "matroska" } as const;
const clipMs = 60_000;
const maxDurationMs = 30 * 60_000;
const configSchema = z.object({ connection: z.string().trim().min(1), model: z.string().trim().min(1) }).strict();
const probeSchema = z.object({ format: z.object({ duration: z.coerce.number().positive() }), streams: z.array(z.object({
  index: z.number().int().nonnegative(), codec_type: z.string(), disposition: z.object({ attached_pic: z.number().optional() }).optional(),
})) });

type MediaBlock = DocumentParseResult["blocks"][number];
export interface MediaParseContext { domainId: string; allowTranscription: boolean; userId?: string }

async function transcribe(wav: Buffer, context: MediaParseContext, signal: AbortSignal, locale?: string) {
  if (!context.allowTranscription) throw epistemeError(403, "PARSER_TRANSCRIPTION_RESTRICTED", locale);
  let config: z.infer<typeof configSchema> | undefined;
  try {
    const domains = JSON.parse(process.env.EPISTEME_TRANSCRIPTION_MODELS ?? "{}");
    if (domains && Object.hasOwn(domains, context.domainId)) config = configSchema.parse(domains[context.domainId]);
  } catch { /* Invalid configuration is reported without printing its contents. */ }
  if (!config) throw epistemeError(422, "PARSER_TRANSCRIPTION_NOT_CONFIGURED", locale);
  try {
    const response = await new RuntimeClient(context.domainId, undefined, context.userId).request("/v1/models/transcribe", "POST",
      { ...config, wav: wav.toString("base64") }, undefined, signal);
    return z.object({ text: z.string().max(16_000) }).parse(response).text.trim();
  } catch (error) {
    if (signal.aborted) throw epistemeError(422, "PARSER_TIMEOUT", locale);
    if (error instanceof HttpError && error.code === "MODEL_NOT_CONFIGURED")
      throw epistemeError(422, "PARSER_TRANSCRIPTION_NOT_CONFIGURED", locale);
    throw epistemeError(422, "PARSER_TRANSCRIPTION_FAILED", locale);
  }
}

/** Use a fixed container demuxer, integer stream indices and private temporary files. */
export async function parseKnowledgeMedia(bytes: Uint8Array, filename: string, context: MediaParseContext, locale?: string): Promise<DocumentParseResult> {
  const format = knowledgeMediaFormat(filename);
  if (!format) throw epistemeError(415, "PARSER_FORMAT_UNSUPPORTED", locale);
  if (bytes.byteLength > KNOWLEDGE_FILE_MAX_BYTES) throw epistemeError(413, "PARSER_FILE_LIMIT", locale);
  const extension = extname(filename).slice(1).toLowerCase() as keyof typeof sourceDemuxers;
  const directory = await mkdtemp(join(tmpdir(), "episteme-media-"));
  const source = join(directory, `source.${extension}`);
  const input = ["-protocol_whitelist", "file,pipe", "-f", sourceDemuxers[extension]];
  const signal = AbortSignal.timeout(525_000);
  const ffmpeg = (args: string[], maxBuffer: number) => run(process.env.EPISTEME_FFMPEG ?? "ffmpeg",
    ["-nostdin", "-v", "error", ...args], { encoding: "buffer", maxBuffer, signal, timeout: 45_000 });
  try {
    await writeFile(source, bytes, { mode: 0o600 });
    const probe = await run(process.env.EPISTEME_FFPROBE ?? "ffprobe", ["-v", "error", ...input,
      "-show_entries", "format=duration:stream=index,codec_type:stream_disposition=attached_pic", "-of", "json", source],
    { timeout: 15_000, maxBuffer: 256_000, signal });
    const { format: { duration }, streams } = probeSchema.parse(JSON.parse(probe.stdout));
    const durationMs = Math.ceil(duration * 1000);
    if (durationMs > maxDurationMs) throw epistemeError(422, "PARSER_MEDIA_DURATION_LIMIT", locale);
    const audio = streams.find(stream => stream.codec_type === "audio");
    const video = streams.find(stream => stream.codec_type === "video" && stream.disposition?.attached_pic !== 1);
    if (format.kind === "audio" ? !audio || video : !video) throw epistemeError(422, "PARSER_FAILED", locale);
    const blocks: MediaBlock[] = [];
    if (audio) for (let startMs = 0; startMs < durationMs; startMs += clipMs) {
      const endMs = Math.min(startMs + clipMs, durationMs);
      const { stdout: pcm } = await ffmpeg(["-ss", String(startMs / 1000), ...input, "-i", source,
        "-map", `0:${audio.index}`, "-t", String((endMs - startMs) / 1000), "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"], 1_920_064);
      if (!pcm.some(byte => byte !== 0)) continue;
      const wav = Buffer.alloc(44 + pcm.length);
      wav.write("RIFF", 0); wav.writeUInt32LE(wav.length - 8, 4); wav.write("WAVEfmt ", 8);
      wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
      wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
      wav.write("data", 36); wav.writeUInt32LE(pcm.length, 40); pcm.copy(wav, 44);
      const text = await transcribe(wav, context, signal, locale);
      if (text) blocks.push({ kind: "text", text, headingPath: [], location: { kind: "media", startMs, endMs, track: "audio" } });
    }
    if (video) {
      const count = Math.min(8, Math.max(1, Math.ceil(duration / 15)));
      const imageFile = join(directory, "frame.jpg");
      for (let index = 0; index < count; index++) {
        signal.throwIfAborted();
        const startMs = Math.floor(durationMs * index / count);
        await ffmpeg(["-y", "-ss", String(startMs / 1000), ...input, "-i", source, "-map", `0:${video.index}`,
          "-frames:v", "1", "-vf", "scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2", "-q:v", "4", imageFile], 64_000);
        const frame = await readFile(imageFile);
        await rm(imageFile);
        const parsed = await parseKnowledgeDocument(frame, "frame.jpg", locale, undefined, signal);
        const image = parsed.blocks.find(block => block.kind === "image")?.image;
        const text = parsed.blocks.filter(block => block.kind === "text").map(block => block.text).join("\n").trim();
        const location = { kind: "media", startMs, endMs: Math.min(startMs + 1, durationMs), track: "video" } as const;
        if (text) blocks.push({ kind: "text", text, headingPath: [], location });
        if (image) blocks.push({ kind: "image", text: "[Image]", image, headingPath: [], location });
      }
    }
    return { parser: "media-v1", pageCount: null, blocks: blocks.sort((a, b) =>
      ("startMs" in a.location ? a.location.startMs : 0) - ("startMs" in b.location ? b.location.startMs : 0)) };
  } catch (error) {
    if (signal.aborted) throw epistemeError(422, "PARSER_TIMEOUT", locale);
    if (error instanceof HttpError) throw error;
    const failure = error as NodeJS.ErrnoException & { killed?: boolean };
    if (failure.killed) throw epistemeError(422, "PARSER_TIMEOUT", locale);
    if (failure.code === "ENOENT" && failure.syscall?.startsWith("spawn")) throw epistemeError(503, "PARSER_DEPENDENCY_MISSING", locale);
    throw epistemeError(422, "PARSER_FAILED", locale);
  } finally { await rm(directory, { recursive: true, force: true }); }
}
