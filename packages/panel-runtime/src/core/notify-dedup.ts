export type PanelNotifyKind = "success" | "info" | "warning" | "error";

export interface PanelNotifyMessage {
  kind: PanelNotifyKind;
  text: string;
}

export interface NotifyDeduplicatorOptions {
  /** Deduplication window in milliseconds. Defaults to 3000ms. */
  windowMs?: number;
  /** Clock function for deterministic testing. Defaults to `Date.now`. */
  now?: () => number;
}

export const DEFAULT_NOTIFY_DEDUP_WINDOW_MS = 3000;

/**
 * Wraps a panel toast emitter so repeated notifications with the same `kind` and trimmed `text` within a short time
 * window are shown only once, without relying on Element Plus `grouping` count badges.
 */
export function createNotifyDeduplicator(
  emit: (message: PanelNotifyMessage) => void,
  options: NotifyDeduplicatorOptions = {},
): (message: PanelNotifyMessage) => void {
  const windowMs = options.windowMs ?? DEFAULT_NOTIFY_DEDUP_WINDOW_MS;
  const now = options.now ?? Date.now;
  const seenAt = new Map<string, number>();

  return (message: PanelNotifyMessage) => {
    const key = `${message.kind}\0${message.text.trim()}`;
    const timestamp = now();

    for (const [entryKey, lastShown] of seenAt) {
      if (timestamp - lastShown >= windowMs) seenAt.delete(entryKey);
    }

    const previous = seenAt.get(key);
    if (previous !== undefined && timestamp - previous < windowMs) return;

    seenAt.set(key, timestamp);
    emit(message);
  };
}
