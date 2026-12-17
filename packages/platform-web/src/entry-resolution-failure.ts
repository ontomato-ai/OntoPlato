import { shallowRef } from "vue";
import { platformErrorBodyFromCaught, type PlatformErrorBody } from "@ontomato/contracts/error-body";

/** Entry read failures by address path. A failure belongs to the address that failed, never to the whole platform. */
const failures = shallowRef<ReadonlyMap<string, PlatformErrorBody>>(new Map());

export function noteEntryResolutionFailure(path: string, error: unknown): void {
  console.error(error);
  const next = new Map(failures.value);
  // The normalized body is kept whole: the collapsed detail and correlation id of this failure are the
  // reader's only way to tell one failure from the next when they retry.
  next.set(path, platformErrorBodyFromCaught(error, "ENTRY_RESOLUTION_FAILED"));
  failures.value = next;
}

export function clearEntryResolutionFailure(path: string): void {
  if (!failures.value.has(path)) return;
  const next = new Map(failures.value);
  next.delete(path);
  failures.value = next;
}

export function entryResolutionFailureFor(path: string): PlatformErrorBody | null {
  return failures.value.get(path) ?? null;
}

export function resetEntryResolutionFailures(): void {
  failures.value = new Map();
}
