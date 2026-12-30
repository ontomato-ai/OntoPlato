import { afterEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ execute: vi.fn(), request: vi.fn(), image: vi.fn() }));
vi.mock("node:child_process", () => ({
  execFile: Object.assign(vi.fn(), { [Symbol.for("nodejs.util.promisify.custom")]: mocks.execute }),
}));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class { request = mocks.request; },
}));
vi.mock("../document-parser", () => ({ parseKnowledgeDocument: mocks.image }));

import { parseEvidence } from "../parse-evidence";
import { knowledgeHash } from "../passages";

const bytes = Buffer.from("fixture");
const version = { id: "version", documentId: "document", domainId: "domain", spaceId: "space", fileHash: knowledgeHash(bytes), parseRevision: 1 };
const probe = (duration: number, codec_type: string) => ({ stdout: JSON.stringify({ format: { duration }, streams: [{ index: 0, codec_type }] }) });
afterEach(() => { vi.resetAllMocks(); vi.unstubAllEnvs(); });

it("indexes transcribed chunks with their own time ranges and skips digital silence", async () => {
  vi.stubEnv("EPISTEME_TRANSCRIPTION_MODELS", '{"domain":{"connection":"speech","model":"transcribe"}}');
  mocks.execute.mockResolvedValueOnce(probe(122, "audio"))
    .mockResolvedValueOnce({ stdout: Buffer.from([10, 0]) })
    .mockResolvedValueOnce({ stdout: Buffer.from([0, 0]) })
    .mockResolvedValueOnce({ stdout: Buffer.from([17, 0]) });
  mocks.request.mockResolvedValueOnce({ text: "Opening sentence" }).mockResolvedValueOnce({ text: "Closing sentence" });
  const result = await parseEvidence(bytes, "source.wav", version, "en", { allowTranscription: true });
  expect(result.passages.map(({ retrieval_text, location }) => ({ retrieval_text, location }))).toEqual([
    { retrieval_text: "Opening sentence", location: { kind: "media", track: "audio", startMs: 0, endMs: 60000 } },
    { retrieval_text: "Closing sentence", location: { kind: "media", track: "audio", startMs: 120000, endMs: 122000 } },
  ]);
  expect(mocks.request).toHaveBeenCalledTimes(2);
});

it("refuses to send protected audio and does not transcribe a preview", async () => {
  mocks.execute.mockResolvedValueOnce(probe(1, "audio")).mockResolvedValueOnce({ stdout: Buffer.from([10, 0]) });
  await expect(parseEvidence(bytes, "source.mp3", version, "en", { allowTranscription: false }))
    .rejects.toMatchObject({ code: "PARSER_TRANSCRIPTION_RESTRICTED" });
  await expect(parseEvidence(bytes, "source.mp3", version, "en"))
    .rejects.toMatchObject({ code: "PARSER_MEDIA_PREVIEW_UNAVAILABLE" });
  expect(mocks.request).not.toHaveBeenCalled();
});

it("refuses media past the duration limit before decoding it", async () => {
  mocks.execute.mockResolvedValueOnce(probe(1801, "video"));
  await expect(parseEvidence(bytes, "source.mp4", version, "en", { allowTranscription: true }))
    .rejects.toMatchObject({ code: "PARSER_MEDIA_DURATION_LIMIT" });
  expect(mocks.execute).toHaveBeenCalledTimes(1);
});
