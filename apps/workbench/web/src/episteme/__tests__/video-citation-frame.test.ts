import { describe, expect, it } from "vitest";
import { videoCitationFrame } from "../video-citation-frame";

const frame = { id: "frame-15", kind: "image", image_ref: "media-frame-15", location: { kind: "media", track: "video", startMs: 15_000, endMs: 15_001 } };

describe("video citation frame", () => {
  it("pairs a cited video description with its extracted frame at the same timestamp", () => {
    const description = { id: "text-15", kind: "text", location: JSON.stringify({ kind: "media", track: "video", startMs: 15_000, endMs: 15_001 }) };
    expect(videoCitationFrame(description, [description, frame])).toBe(frame);
  });

  it("keeps image citations on their own frame and ignores audio or another video timestamp", () => {
    expect(videoCitationFrame(frame, [frame])).toBe(frame);
    const audio = { id: "audio-15", kind: "text", location: { kind: "media", track: "audio", startMs: 15_000, endMs: 16_000 } };
    const otherFrame = { ...frame, id: "frame-30", location: { ...frame.location, startMs: 30_000, endMs: 30_001 } };
    expect(videoCitationFrame(audio, [audio, frame])).toBeUndefined();
    expect(videoCitationFrame({ ...audio, location: { kind: "media", track: "video", startMs: 15_000, endMs: 15_001 } }, [otherFrame])).toBeUndefined();
  });
});
