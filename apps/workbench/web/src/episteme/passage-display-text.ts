import { knowledgeMediaLocationSchema } from "@ontomato/contracts/episteme";

const cue = "(\\d{2}:[0-5]\\d:[0-5]\\d\\.\\d{3})";
const cueRange = new RegExp(`^([ \\t]*\\[)${cue}([ \\t]*-[ \\t]*)${cue}(\\])`, "gm");

function milliseconds(timecode: string) {
  const [hours, minutes, seconds, millis] = timecode.split(/[:.]/).map(Number);
  return hours! * 3_600_000 + minutes! * 60_000 + seconds! * 1_000 + millis!;
}

function timecode(ms: number) {
  const clock = [Math.floor(ms / 3_600_000), Math.floor(ms / 60_000) % 60, Math.floor(ms / 1_000) % 60];
  return `${clock.map(unit => String(unit).padStart(2, "0")).join(":")}.${String(ms % 1_000).padStart(3, "0")}`;
}

/** Display clip-relative transcription cues on the original media timeline. */
export function passageDisplayText({ text, location }: { text: string; location?: unknown }): string {
  if (typeof location === "string") {
    try { location = JSON.parse(location); } catch { return text; }
  }
  const parsed = knowledgeMediaLocationSchema.safeParse(location);
  if (!parsed.success || parsed.data.track !== "audio" || parsed.data.startMs === 0) return text;
  const { startMs, endMs } = parsed.data;
  return text.replace(cueRange, (match, opening: string, from: string, separator: string, to: string, closing: string) => {
    const start = milliseconds(from), end = milliseconds(to);
    if (start > end || end > endMs - startMs) return match;
    return `${opening}${timecode(startMs + start)}${separator}${timecode(startMs + end)}${closing}`;
  });
}
