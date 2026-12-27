import { knowledgeMediaLocationSchema } from "@ontomato/contracts/episteme";

export interface CitationPassage {
  id: string;
  kind?: string;
  image_ref?: string | null;
  location?: unknown;
}

function mediaLocation(value: unknown) {
  let location = value;
  if (typeof value === "string") {
    try { location = JSON.parse(value); } catch { return undefined; }
  }
  const parsed = knowledgeMediaLocationSchema.safeParse(location);
  return parsed.success ? parsed.data : undefined;
}

/** Returns the selected image or its extracted video frame when a citation points at frame text. */
export function videoCitationFrame(selected: CitationPassage | undefined, passages: readonly CitationPassage[]): CitationPassage | undefined {
  if (!selected) return undefined;
  if (selected.image_ref) return selected;
  const selectedLocation = mediaLocation(selected.location);
  if (!selectedLocation || selectedLocation.track !== "video") return undefined;
  return passages.find(passage => {
    if (passage.kind !== "image" || !passage.image_ref) return false;
    const location = mediaLocation(passage.location);
    return location?.track === "video" && location.startMs === selectedLocation.startMs;
  });
}
