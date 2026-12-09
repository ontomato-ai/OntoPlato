import type { GraphCanvasPoint } from "@ontomato/foundation-ui/graph/g6";

/**
 * Safely parses a personal `positions` JSON value into a map of valid finite coordinates.
 */
export function sanitizeSavedPositions(raw: unknown): Map<string, GraphCanvasPoint> {
  const result = new Map<string, GraphCanvasPoint>();
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return result;
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (
      value
      && typeof value === "object"
      && !Array.isArray(value)
      && typeof (value as { x?: unknown }).x === "number"
      && typeof (value as { y?: unknown }).y === "number"
      && Number.isFinite((value as { x: number }).x)
      && Number.isFinite((value as { y: number }).y)
    ) {
      result.set(key, {
        x: (value as { x: number }).x,
        y: (value as { y: number }).y,
      });
    }
  }
  return result;
}

/**
 * Merges saved per-person node coordinates over computed layout positions, keeping layout coordinates for new nodes.
 */
export function mergeNodePositions(
  computed: ReadonlyMap<string, GraphCanvasPoint>,
  saved: ReadonlyMap<string, GraphCanvasPoint>,
  nodeIds: readonly string[],
): Map<string, GraphCanvasPoint> {
  const merged = new Map<string, GraphCanvasPoint>();
  for (const id of nodeIds) {
    merged.set(id, saved.get(id) ?? computed.get(id) ?? { x: 0, y: 0 });
  }
  return merged;
}
