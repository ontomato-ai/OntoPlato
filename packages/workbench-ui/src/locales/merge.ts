type Messages = { [key: string]: string | Messages };

/** Deep-merge two locale message trees; leaves in `overlay` replace same-path leaves in `base`. */
export function mergeMessages<Base extends Messages, Overlay extends Messages>(base: Base, overlay: Overlay): Base & Overlay {
  const merged: Messages = { ...base };
  for (const [key, value] of Object.entries(overlay)) {
    const current = merged[key];
    merged[key] =
      typeof value === "string" || typeof current !== "object"
        ? value
        : mergeMessages(current, value);
  }
  return merged as Base & Overlay;
}
